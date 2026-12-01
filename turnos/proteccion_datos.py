"""
Protección de datos de SOLTAT frente a los datos de demostración (seed_data).

Reglas (ver docs/inicializacion.txt):
  1. Cada base lleva una marca (turnos.MarcaBase): 'demo' o 'produccion'.
     Una base de producción nunca ejecuta seed_data, cualquiera sea el entorno.
  2. Solo se crea una marca 'demo' en una base vacía, en un entorno de
     desarrollo/pruebas/demo, con DEBUG (o en una base de test), en una base
     autorizada y, en PostgreSQL, escribiendo el nombre exacto de la base.
  3. El manifiesto guarda TODOS los registros de demostración (usuarios, empresas,
     recorredores, rampas y su reparto, cupos, turnos, ocupaciones, pesajes,
     comprobantes y permisos de usuarios) con sus campos. Antes de un reset se
     compara registro por registro: cualquier alta, baja o modificación impide
     borrar. Única excepción: la cancelación automática por ausencia que hace el
     propio sistema (comprobada campo por campo).
  4. La adopción de una base existente es en dos pasos: auditoría sin escribir
     y confirmación con el código de esa auditoría. Los registros dudosos nunca
     se incorporan solos: hay que nombrarlos uno por uno.
  5. Comparar y escribir ocurre dentro de una transacción que bloquea las
     escrituras de otros procesos (SQLite: BEGIN IMMEDIATE; PostgreSQL: LOCK TABLE).
"""
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.db import connection
from django.utils import timezone

from accounts.models import Administrador, EmpresaAcopio, OperadorAcopio, Productor, Recorredor, Usuario
from core.entorno import ENTORNOS_CON_DATOS_DEMO
from turnos.choices import EstadoTurno
from turnos.models import Comprobante, CupoProductor, MarcaBase, OcupacionRampa, Rampa, RegistroOperador, Turno

VERSION_MANIFIESTO = 1


class ErrorProteccion(Exception):
    """La operación se negó para proteger los datos. Nada se modificó."""

    def __init__(self, motivos):
        self.motivos = [motivos] if isinstance(motivos, str) else list(motivos)
        super().__init__('\n'.join(self.motivos))


# ---------------------------------------------------------------------------
# Datos de demostración conocidos (los que crea seed_data)
# ---------------------------------------------------------------------------
# (username, cuit_dni, tipo)
USUARIOS_DEMO = {
    ('admin', '20000000001', 'administrador'),
    ('cooperativa', '30554433221', 'empresaacopio'),
    ('allianceone', '30665544332', 'empresaacopio'),
    ('massalin', '30776655443', 'empresaacopio'),
    ('recorredor1', '20111111111', 'recorredor'),
    ('recorredor2', '20111111112', 'recorredor'),
    ('recorredor3', '20111111113', 'recorredor'),
    ('operador', '20222222222', 'operadoracopio'),
    ('productor', '20345678901', 'productor'),
    ('productor2', '20287654321', 'productor'),
    ('productor3', '20312233445', 'productor'),
    ('productor4', '27298877663', 'productor'),
}
EMPRESAS_DEMO = {
    'cooperativa': 'Cooperativa de Tabacaleros de Jujuy',
    'allianceone': 'Alliance One Tobacco Argentina',
    'massalin': 'Massalin Particulares',
}
RECORREDORES_DEMO = {'recorredor1': 'cooperativa', 'recorredor2': 'allianceone', 'recorredor3': 'massalin'}
REPARTO_RAMPAS_DEMO = {
    1: {'cooperativa', 'massalin'}, 2: {'cooperativa', 'massalin'},
    3: {'cooperativa', 'allianceone'}, 4: {'cooperativa', 'allianceone'}, 5: {'cooperativa', 'allianceone'},
}
# (productor, recorredor, kilos)
CUPOS_DEMO = Counter({
    ('productor', 'recorredor1', 300_000): 1, ('productor2', 'recorredor1', 300_000): 1,
    ('productor3', 'recorredor1', 300_000): 1, ('productor4', 'recorredor1', 300_000): 1,
    ('productor', 'recorredor2', 150_000): 1, ('productor2', 'recorredor2', 120_000): 1,
    ('productor4', 'recorredor3', 100_000): 1,
})
# seed_data genera patentes AE###JY
PATRON_PATENTE_DEMO = re.compile(r'AE\d{3}JY')

TIPOS_USUARIO = (
    ('productor', Productor), ('recorredor', Recorredor), ('operadoracopio', OperadorAcopio),
    ('empresaacopio', EmpresaAcopio), ('administrador', Administrador),
)


# ---------------------------------------------------------------------------
# Identidad de la base y permisos para datos de demostración
# ---------------------------------------------------------------------------
def nombre_base():
    return str(connection.settings_dict['NAME'])


def es_base_de_test():
    """True durante los tests de Django (la conexión apunta a la base temporal de test)."""
    nombre_test = (connection.settings_dict.get('TEST') or {}).get('NAME')
    return bool(nombre_test) and str(nombre_test) == nombre_base()


def identificador_para_confirmar():
    """Lo que hay que escribir para confirmar la base: el archivo (SQLite) o el nombre (PostgreSQL)."""
    if connection.vendor == 'sqlite':
        return Path(nombre_base()).name
    return nombre_base()


def base_permitida_para_demo():
    if es_base_de_test():
        return True
    if connection.vendor == 'sqlite':
        try:
            return Path(nombre_base()).resolve() == (Path(settings.BASE_DIR) / 'db.sqlite3').resolve()
        except OSError:
            return False
    return nombre_base() in tuple(getattr(settings, 'SOLTAT_BASES_DEMO', ()))


def obtener_marca():
    return MarcaBase.objects.first()


def comprobar_permiso_demo(nombre_confirmado=None, exigir_nombre=False):
    """
    Lanza ErrorProteccion con TODOS los motivos si la base no puede recibir datos
    de demostración. No escribe nada.
    """
    motivos = []
    marca = obtener_marca()
    if marca and marca.tipo == MarcaBase.PRODUCCION:
        motivos.append('La base está marcada como PRODUCCIÓN: seed_data nunca se ejecuta en producción.')
    entorno = getattr(settings, 'SOLTAT_ENTORNO', None)
    if entorno not in ENTORNOS_CON_DATOS_DEMO:
        motivos.append(f'El entorno es {entorno!r}: los datos de demostración solo se permiten en '
                       f'{", ".join(ENTORNOS_CON_DATOS_DEMO)} (variable SOLTAT_ENTORNO).')
    if not (settings.DEBUG or es_base_de_test()):
        motivos.append('DEBUG está desactivado: los datos de demostración requieren DJANGO_DEBUG=True.')
    if not base_permitida_para_demo():
        motivos.append(f'La base {nombre_base()!r} no está autorizada para datos de demostración '
                       '(SQLite: solo db.sqlite3 del proyecto; PostgreSQL: listarla en SOLTAT_BASES_DEMO).')
    if exigir_nombre:
        esperado = identificador_para_confirmar()
        if connection.vendor != 'sqlite' or nombre_confirmado is not None:
            if nombre_confirmado != esperado:
                motivos.append(f'Para confirmar hay que escribir el nombre exacto de la base: {esperado!r}.')
    if motivos:
        raise ErrorProteccion(motivos)


# ---------------------------------------------------------------------------
# Bloqueo de escrituras concurrentes
# ---------------------------------------------------------------------------
# Gancho solo para pruebas: se llama justo después de tomar el bloqueo.
_despues_de_bloquear = None


def tablas_protegidas():
    modelos = [Usuario, Productor, Recorredor, OperadorAcopio, EmpresaAcopio, Administrador,
               CupoProductor, Rampa, Turno, OcupacionRampa, RegistroOperador, Comprobante, MarcaBase]
    tablas = [m._meta.db_table for m in modelos]
    tablas += [Rampa.empresas.through._meta.db_table,
               Usuario.groups.through._meta.db_table, Usuario.user_permissions.through._meta.db_table]
    return tablas


def bloquear_escrituras():
    """
    Debe llamarse dentro de transaction.atomic(). Impide que otro proceso escriba
    en las tablas protegidas hasta que termine la transacción.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('bloquear_escrituras() debe usarse dentro de transaction.atomic().')
    if connection.vendor == 'postgresql':
        tablas = ', '.join(connection.ops.quote_name(t) for t in tablas_protegidas())
        with connection.cursor() as cursor:
            # SHARE ROW EXCLUSIVE: permite leer, bloquea INSERT/UPDATE/DELETE de otros
            # y otra operación igual (dos adopciones no corren a la vez).
            cursor.execute(f'LOCK TABLE {tablas} IN SHARE ROW EXCLUSIVE MODE')
    elif connection.vendor == 'sqlite':
        # Con transaction_mode IMMEDIATE la transacción ya tomó el bloqueo de
        # escritura de toda la base al empezar (core/base_datos.py).
        if (connection.settings_dict.get('OPTIONS') or {}).get('transaction_mode') != 'IMMEDIATE':
            raise ErrorProteccion('SQLite debe usar transaction_mode IMMEDIATE para bloquear escrituras concurrentes.')
    else:
        raise ErrorProteccion(f'Motor de base de datos no soportado: {connection.vendor}.')
    if _despues_de_bloquear:
        _despues_de_bloquear()


# ---------------------------------------------------------------------------
# Lectura canónica de los registros (base del manifiesto)
# ---------------------------------------------------------------------------
def _valor(v):
    if isinstance(v, datetime):
        if timezone.is_aware(v):
            v = v.astimezone(dt_timezone.utc)
        return v.isoformat()
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return format(v.quantize(Decimal('0.01')), 'f')
    if isinstance(v, UUID):
        return v.hex
    return v


def _campos(obj, nombres):
    return {n: _valor(getattr(obj, n)) for n in nombres}


def _campos_locales(modelo, excluir=()):
    return [f.attname for f in modelo._meta.local_concrete_fields
            if not f.primary_key and f.attname not in excluir]


def _tipos_por_usuario():
    tipos = {}
    for nombre, modelo in TIPOS_USUARIO:
        for pk in modelo.objects.values_list('pk', flat=True):
            tipos.setdefault(pk, []).append(nombre)
    return tipos


# Campos que se dejan fuera del manifiesto a propósito: los cambia el sistema
# solo (clima) o no son datos de operación (último ingreso, clave, convocatoria).
EXCLUIDOS_TURNO = ('clima_datos', 'clima_actualizado_el')
CAMPOS_USUARIO = ('username', 'cuit_dni', 'first_name', 'last_name', 'email', 'telefono',
                  'is_active', 'is_staff', 'is_superuser')


def leer_registros():
    """Todos los registros protegidos, en forma canónica: {tabla: {id: {campo: valor}}}."""
    tipos = _tipos_por_usuario()
    registros = {
        'usuarios': {
            str(u.pk): {**_campos(u, CAMPOS_USUARIO), 'tipos': sorted(tipos.get(u.pk, []))}
            for u in Usuario.objects.order_by('pk')
        },
        'empresas': {
            str(e.pk): _campos(e, _campos_locales(EmpresaAcopio, ('usuario_ptr_id', 'corte_solicitado')))
            for e in EmpresaAcopio.objects.order_by('pk')
        },
        'recorredores': {
            str(r.pk): _campos(r, ['empresa_asignada_id']) for r in Recorredor.objects.order_by('pk')
        },
        'rampas': {
            str(r.pk): {**_campos(r, _campos_locales(Rampa)),
                        'empresas': sorted(r.empresas.values_list('pk', flat=True))}
            for r in Rampa.objects.order_by('pk')
        },
        'cupos': {
            str(c.pk): _campos(c, _campos_locales(CupoProductor)) for c in CupoProductor.objects.order_by('pk')
        },
        'turnos': {
            str(t.pk): _campos(t, _campos_locales(Turno, EXCLUIDOS_TURNO)) for t in Turno.objects.order_by('pk')
        },
        'ocupaciones': {
            str(o.pk): _campos(o, _campos_locales(OcupacionRampa)) for o in OcupacionRampa.objects.order_by('pk')
        },
        'pesajes': {
            str(r.pk): _campos(r, _campos_locales(RegistroOperador)) for r in RegistroOperador.objects.order_by('pk')
        },
        'comprobantes': {
            str(c.pk): _campos(c, _campos_locales(Comprobante)) for c in Comprobante.objects.order_by('pk')
        },
        'permisos_usuarios': {},
    }
    for prefijo, through in (('grupo', Usuario.groups.through), ('permiso', Usuario.user_permissions.through)):
        for fila in through.objects.order_by('pk').values():
            registros['permisos_usuarios'][f'{prefijo}-{fila["id"]}'] = {k: v for k, v in fila.items() if k != 'id'}
    return registros


def _json(datos):
    return json.dumps(datos, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def huella(datos):
    return hashlib.sha256(_json(datos).encode('utf-8')).hexdigest()


def armar_manifiesto(registros):
    return {'version': VERSION_MANIFIESTO, 'registros': registros, 'huella': huella(registros)}


# ---------------------------------------------------------------------------
# Comparación registro por registro
# ---------------------------------------------------------------------------
@dataclass
class Diferencias:
    altas: dict = field(default_factory=dict)          # tabla -> [ids]
    bajas: dict = field(default_factory=dict)          # tabla -> [ids]
    modificaciones: dict = field(default_factory=dict)  # tabla -> {id: [campos]}

    def vacia(self):
        return not (self.altas or self.bajas or self.modificaciones)


def comparar(guardados, actuales):
    """Diferencias exactas entre dos lecturas: no depende de las cantidades."""
    dif = Diferencias()
    for tabla in sorted(set(guardados) | set(actuales)):
        antes, ahora = guardados.get(tabla, {}), actuales.get(tabla, {})
        altas = sorted(set(ahora) - set(antes), key=str)
        bajas = sorted(set(antes) - set(ahora), key=str)
        cambios = {}
        for clave in set(antes) & set(ahora):
            if antes[clave] != ahora[clave]:
                cambios[clave] = sorted(k for k in set(antes[clave]) | set(ahora[clave])
                                        if antes[clave].get(k) != ahora[clave].get(k))
        if altas:
            dif.altas[tabla] = altas
        if bajas:
            dif.bajas[tabla] = bajas
        if cambios:
            dif.modificaciones[tabla] = cambios
    return dif


def _ausencia_automatica(antes, ahora, hoy):
    """True si el único cambio del turno es la cancelación automática por ausencia."""
    if antes.get('estado') != EstadoTurno.CONFIRMADO or ahora.get('estado') != EstadoTurno.CANCELADO:
        return False
    if not (ahora.get('cancelado_por_ausencia') and not antes.get('cancelado_por_ausencia')):
        return False
    if not (antes.get('fue_confirmado') and ahora.get('fue_confirmado')):
        return False
    fecha = antes.get('fecha_entrega')
    if not fecha or date.fromisoformat(fecha) >= hoy:
        return False
    if ahora.get('hora_arribo_playa') or ahora.get('hora_descarga') or ahora.get('kilos_reales') is not None:
        return False
    restantes = {k: v for k, v in ahora.items() if k not in ('estado', 'cancelado_por_ausencia')}
    return restantes == {k: v for k, v in antes.items() if k not in ('estado', 'cancelado_por_ausencia')}


def problemas_para_reset(manifiesto, actuales=None, hoy=None):
    """
    Lista de motivos por los que NO se puede borrar (vacía = el reset es seguro).
    Toda alta, baja o modificación es un motivo, salvo la ausencia automática.
    """
    if not manifiesto or manifiesto.get('version') != VERSION_MANIFIESTO:
        return ['La marca no tiene un manifiesto válido: no se puede comprobar qué datos son de demostración.']
    guardados = manifiesto.get('registros') or {}
    if huella(guardados) != manifiesto.get('huella'):
        return ['El manifiesto fue alterado (su huella no coincide): no se puede confiar en él.']
    actuales = leer_registros() if actuales is None else actuales
    hoy = hoy or timezone.localdate()
    dif = comparar(guardados, actuales)

    tolerados = set()
    for clave in list(dif.modificaciones.get('turnos', {})):
        if _ausencia_automatica(guardados['turnos'][clave], actuales['turnos'][clave], hoy):
            tolerados.add(int(clave))
            del dif.modificaciones['turnos'][clave]
    if not dif.modificaciones.get('turnos'):
        dif.modificaciones.pop('turnos', None)
    # Al cancelar por ausencia el sistema libera sus ocupaciones: solo esas bajas se aceptan.
    bajas_ocup = [c for c in dif.bajas.get('ocupaciones', [])
                  if guardados['ocupaciones'][c]['turno_id'] not in tolerados]
    if bajas_ocup:
        dif.bajas['ocupaciones'] = bajas_ocup
    else:
        dif.bajas.pop('ocupaciones', None)

    motivos = []
    for tabla, ids in dif.altas.items():
        motivos.append(f'{tabla}: {len(ids)} registro(s) nuevo(s) que no son de demostración (ids {", ".join(map(str, ids[:10]))}).')
    for tabla, ids in dif.bajas.items():
        motivos.append(f'{tabla}: {len(ids)} registro(s) de demostración borrado(s) (ids {", ".join(map(str, ids[:10]))}).')
    for tabla, cambios in dif.modificaciones.items():
        detalle = '; '.join(f'id {k}: {", ".join(v)}' for k, v in list(cambios.items())[:10])
        motivos.append(f'{tabla}: {len(cambios)} registro(s) modificado(s) ({detalle}).')
    return motivos


# ---------------------------------------------------------------------------
# Auditoría para adoptar una base existente
# ---------------------------------------------------------------------------
@dataclass
class Auditoria:
    registros: dict
    resumen: dict
    bloqueantes: list
    dudosos: list            # [{'clave', 'tipo', 'descripcion', 'detalle': [...]}]
    incluidos: list
    no_reconocidos: list     # claves pedidas en --incluir-registros que no son dudosas
    codigo: str

    @property
    def dudosos_sin_incluir(self):
        return [d for d in self.dudosos if d['clave'] not in self.incluidos]

    @property
    def adoptable(self):
        return not (self.bloqueantes or self.dudosos_sin_incluir or self.no_reconocidos)


def codigo_confirmacion(registros, incluidos):
    base = huella({'registros': registros, 'incluidos': sorted(incluidos)})[:12].upper()
    return f'{base[:4]}-{base[4:8]}-{base[8:]}'


def _reglas_de_consistencia(turnos, usuarios):
    motivos = []
    registros_por_turno = {r.turno_id: r for r in RegistroOperador.objects.all()}
    comprobantes_por_turno = {c.turno_id: c for c in Comprobante.objects.all()}
    ocupaciones = list(OcupacionRampa.objects.all())
    ocupaciones_por_turno = Counter(o.turno_id for o in ocupaciones)
    habilitadas = {(r.pk, e) for r in Rampa.objects.prefetch_related('empresas') for e in r.empresas.values_list('pk', flat=True)}
    empresas_con_cupo = {(c.productor_id, c.recorredor.empresa_asignada_id)
                         for c in CupoProductor.objects.select_related('recorredor')}
    por_id = {t.pk: t for t in turnos}
    for t in turnos:
        reg, comp = registros_por_turno.get(t.pk), comprobantes_por_turno.get(t.pk)
        if t.estado == EstadoTurno.DESCARGADO:
            if not reg or not comp:
                motivos.append(f'Turno {t.codigo}: descargado sin pesaje o sin comprobante.')
            elif not (t.kilos_reales == reg.peso_real == comp.peso_real):
                motivos.append(f'Turno {t.codigo}: kilos reales, pesaje y comprobante no coinciden.')
            elif comp.codigo_turno != t.codigo or comp.empresa_id != t.empresa_id or comp.fecha_entrega != t.fecha_entrega:
                motivos.append(f'Turno {t.codigo}: el comprobante no coincide con el turno (código, empresa o fecha).')
        elif reg or comp:
            motivos.append(f'Turno {t.codigo}: tiene pesaje o comprobante sin estar descargado.')
        if t.estado in (EstadoTurno.EN_PLAYA, EstadoTurno.DESCARGADO) and not t.hora_arribo_playa:
            motivos.append(f'Turno {t.codigo}: en playa o descargado sin hora de ingreso.')
        if (t.estado in (EstadoTurno.CONFIRMADO, EstadoTurno.EN_PLAYA, EstadoTurno.DESCARGADO)
                and t.rampa_id and t.fecha_entrega and not ocupaciones_por_turno.get(t.pk)):
            motivos.append(f'Turno {t.codigo}: activo con rampa pero sin ocupaciones.')
        if t.rampa_id and (t.rampa_id, t.empresa_id) not in habilitadas:
            motivos.append(f'Turno {t.codigo}: su rampa no está habilitada para su empresa.')
        if (t.productor_id, t.empresa_id) not in empresas_con_cupo:
            motivos.append(f'Turno {t.codigo}: el productor no tiene cupo con esa empresa.')
    for o in ocupaciones:
        t = por_id.get(o.turno_id)
        if t is None or t.estado == EstadoTurno.CANCELADO or t.rampa_id != o.rampa_id or t.fecha_entrega != o.fecha:
            motivos.append(f'Ocupación {o.pk}: no corresponde a un turno activo en esa rampa y fecha.')
    return motivos


def auditar_adopcion(incluidos=()):
    """Auditoría de SOLO LECTURA de una base sin marca. No escribe nada."""
    incluidos = sorted({c.strip() for c in incluidos if c and c.strip()})
    registros = leer_registros()
    bloqueantes, dudosos = [], []

    if obtener_marca():
        bloqueantes.append('La base ya tiene una marca: no se puede adoptar.')

    # Usuarios: exactamente los de seed_data, con su CUIT y su tipo.
    nombre_por_id = {}
    for pk, u in registros['usuarios'].items():
        nombre_por_id[int(pk)] = u['username']
        if len(u['tipos']) != 1:
            bloqueantes.append(f'Usuario {u["username"]!r}: tiene {len(u["tipos"])} perfiles (debe tener exactamente uno).')
        elif (u['username'], u['cuit_dni'], u['tipos'][0]) not in USUARIOS_DEMO:
            bloqueantes.append(f'Usuario {u["username"]!r} (CUIT/DNI {u["cuit_dni"]}, {u["tipos"][0]}) no es un usuario de demostración.')
    for pk, e in registros['empresas'].items():
        usuario = nombre_por_id.get(int(pk))
        if EMPRESAS_DEMO.get(usuario) != e['nombre']:
            bloqueantes.append(f'Empresa {e["nombre"]!r}: no coincide con la empresa de demostración del usuario {usuario!r}.')
    for pk, r in registros['recorredores'].items():
        usuario = nombre_por_id.get(int(pk))
        if RECORREDORES_DEMO.get(usuario) != nombre_por_id.get(r['empresa_asignada_id']):
            bloqueantes.append(f'Recorredor {usuario!r}: no está asignado a su empresa de demostración.')
    for r in registros['rampas'].values():
        empresas = {nombre_por_id.get(e) for e in r['empresas']}
        if REPARTO_RAMPAS_DEMO.get(r['numero']) != empresas:
            bloqueantes.append(f'Rampa {r["numero"]}: su reparto de empresas no es el de demostración.')
    if registros['permisos_usuarios']:
        bloqueantes.append(f'Hay {len(registros["permisos_usuarios"])} permiso(s) o grupo(s) asignados a usuarios: '
                           'no los crea seed_data.')

    turnos = list(Turno.objects.select_related('productor', 'empresa').order_by('pk'))
    bloqueantes += _reglas_de_consistencia(turnos, nombre_por_id)

    # Cupos: los de seed_data (productor, recorredor, kilos); el resto, dudoso.
    disponibles = Counter(CUPOS_DEMO)
    for pk, c in registros['cupos'].items():
        clave = (nombre_por_id.get(c['productor_id']), nombre_por_id.get(c['recorredor_id']), c['cupo_maximo'])
        if disponibles[clave] > 0:
            disponibles[clave] -= 1
        else:
            dudosos.append({
                'clave': f'cupo:{pk}', 'tipo': 'cupo',
                'descripcion': f'Cupo {pk}: {clave[0]} con {clave[1]} por {clave[2]:,} kg no lo crea seed_data.',
                'detalle': [],
            })

    # Turnos: los que no siguen el patrón de seed_data quedan dudosos, con detalle.
    pesajes = set(RegistroOperador.objects.values_list('turno_id', flat=True))
    comprobantes = set(Comprobante.objects.values_list('turno_id', flat=True))
    ocupaciones = Counter(OcupacionRampa.objects.values_list('turno_id', flat=True))
    for t in turnos:
        if PATRON_PATENTE_DEMO.fullmatch(t.patente_vehiculo or ''):
            continue
        detalle = [
            f'estado {t.get_estado_display()}, fecha {t.fecha_entrega or "sin fecha"}, '
            f'{t.kilos_estimados:,} kg, corte {t.get_corte_tabaco_display()}',
            f'productor {t.productor.username}, empresa {t.empresa.username}, patente {t.patente_vehiculo or "(vacía)"!r}',
            f'ingreso: {"sí" if t.hora_arribo_playa else "no"}, pesaje: {"sí" if t.pk in pesajes else "no"}, '
            f'comprobante: {"sí" if t.pk in comprobantes else "no"}, ocupaciones: {ocupaciones.get(t.pk, 0)}',
        ]
        if t.estado == EstadoTurno.PENDIENTE and t.fecha_entrega:
            detalle.append('anomalía: está pendiente pero tiene fecha (seed_data no genera pendientes con fecha)')
        dudosos.append({
            'clave': t.codigo, 'tipo': 'turno',
            'descripcion': f'Turno {t.codigo}: no fue generado por seed_data (patente fuera del patrón AE###JY).',
            'detalle': detalle,
        })

    claves_dudosas = {d['clave'] for d in dudosos}
    no_reconocidos = [c for c in incluidos if c not in claves_dudosas]
    resumen = {tabla: len(filas) for tabla, filas in registros.items()}
    resumen['ingresos'] = sum(1 for t in registros['turnos'].values() if t['hora_arribo_playa'])
    return Auditoria(
        registros=registros, resumen=resumen, bloqueantes=bloqueantes, dudosos=dudosos,
        incluidos=incluidos, no_reconocidos=no_reconocidos,
        codigo=codigo_confirmacion(registros, incluidos),
    )


def base_vacia():
    """Sin usuarios ni datos de operación (las rampas creadas por la migración 0007, sin empresas, se aceptan)."""
    if any(m.objects.exists() for m in (Usuario, CupoProductor, Turno, OcupacionRampa, RegistroOperador, Comprobante)):
        return False
    return not Rampa.empresas.through.objects.exists()
