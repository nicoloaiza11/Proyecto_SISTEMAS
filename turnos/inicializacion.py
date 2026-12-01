"""
Inicialización de una base de PRODUCCIÓN de SOLTAT (lógica de inicializar_soltat).

    admin       crea el Administrador real con su perfil (clave validada, nunca en archivos)
    configurar  empresas, capacidades, velocidades, horarios y reparto de las 5 rampas desde un JSON
    verificar   comprueba (solo lectura) que la instalación esté lista para operar

Reglas comunes:
  - admin y configurar solo corren en una base marcada como producción.
  - Todo se valida antes de escribir; si algo falta o dice PENDIENTE, no se crea nada.
  - Se pueden repetir: lo que ya está igual no se toca; lo distinto se informa y
    solo se cambia con --actualizar. Nunca se borran empresas ni rampas.
"""
import json
import re

from django.conf import settings
from django.contrib.auth.password_validation import get_password_validators, validate_password
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accounts.models import (
    CAPACIDAD_DIARIA_MAX_KG, CAPACIDAD_DIARIA_MIN_KG, Administrador, EmpresaAcopio, OperadorAcopio,
    Productor, Recorredor, Usuario,
)
from core.entorno import CLAVE_POR_DEFECTO, PRODUCCION, VALIDADORES_PRODUCCION
from turnos import proteccion_datos as proteccion
from turnos.choices import CANTIDAD_RAMPAS, HorarioPreferente
from turnos.models import CupoProductor, MarcaBase, Rampa

ErrorInicializacion = proteccion.ErrorProteccion
PENDIENTE = 'PENDIENTE'
VELOCIDAD_MINIMA_KG_HORA = 1_000
NUMEROS_RAMPA = list(range(1, CANTIDAD_RAMPAS + 1))   # el acopio tiene 5 rampas: 1 a 5
USUARIOS_DEMO = {u for u, _, _ in proteccion.USUARIOS_DEMO}
CUITS_DEMO = {c for _, c, _ in proteccion.USUARIOS_DEMO}
PATRON_USUARIO = re.compile(r'^[\w.@+-]{1,150}$')


def exigir_base_produccion():
    marca = proteccion.obtener_marca()
    if marca is None or marca.tipo != MarcaBase.PRODUCCION:
        raise ErrorInicializacion(
            'La base no está marcada como producción. Primero: '
            'inicializar_soltat marcar-produccion --base <nombre de la base>.')


def _es_pendiente(valor):
    return isinstance(valor, str) and valor.strip().upper() == PENDIENTE


# ---------------------------------------------------------------------------
# admin
# ---------------------------------------------------------------------------
def validar_datos_admin(usuario, cuit, email):
    errores = []
    if not usuario or _es_pendiente(usuario) or not PATRON_USUARIO.match(usuario):
        errores.append('Usuario inválido: letras, números y . @ + - _ (sin espacios).')
    elif usuario in USUARIOS_DEMO:
        errores.append(f'{usuario!r} es un usuario de demostración: use uno real.')
    if not cuit or not re.fullmatch(r'\d{7,11}', cuit):
        errores.append('CUIT/DNI inválido: solo números (7 a 11 dígitos), sin guiones.')
    elif cuit in CUITS_DEMO:
        errores.append(f'{cuit} es un CUIT/DNI de demostración: use el real.')
    try:
        EmailValidator()(email or '')
    except ValidationError:
        errores.append('Email inválido u omitido.')
    return errores


def crear_administrador(usuario, cuit, email, clave, nombre='', apellido='', cambiar_clave=False):
    """
    Crea el Administrador (Usuario + perfil Administrador en la misma operación).
    Devuelve 'creado', 'sin cambios' o 'clave actualizada'. Ante cualquier
    conflicto lanza ErrorInicializacion sin escribir nada.
    """
    exigir_base_produccion()
    errores = validar_datos_admin(usuario, cuit, email)
    if errores:
        raise ErrorInicializacion(errores)
    with transaction.atomic():
        proteccion.bloquear_escrituras()
        por_usuario = Usuario.objects.filter(username=usuario).first()
        por_cuit = Usuario.objects.filter(cuit_dni=cuit).first()
        if por_usuario and por_cuit and por_usuario.pk != por_cuit.pk:
            raise ErrorInicializacion('El usuario y el CUIT/DNI pertenecen a dos personas distintas: no se modificó nada.')
        existente = por_usuario or por_cuit
        if existente:
            if existente.tipo != 'administrador':
                raise ErrorInicializacion(
                    f'Ya existe {existente.username!r} como {existente.tipo_display}: no se convierte en administrador. '
                    'Revise el usuario en /admin.')
            if existente.username != usuario or existente.cuit_dni != cuit:
                raise ErrorInicializacion('Ya existe un administrador con ese usuario o CUIT/DNI pero con otros datos.')
            if not cambiar_clave:
                return 'sin cambios'
            admin = existente.perfil
            _validar_clave(clave, admin)
            admin.set_password(clave)
            admin.save(update_fields=['password'])
            return 'clave actualizada'
        admin = Administrador(username=usuario, cuit_dni=cuit, email=email, first_name=nombre, last_name=apellido)
        _validar_clave(clave, admin)
        admin.set_password(clave)
        admin.full_clean()
        admin.save()
        return 'creado'


def _validar_clave(clave, usuario):
    try:
        validate_password(clave or '', user=usuario, password_validators=get_password_validators(VALIDADORES_PRODUCCION))
    except ValidationError as error:
        raise ErrorInicializacion([f'Contraseña rechazada: {m}' for m in error.messages])


# ---------------------------------------------------------------------------
# configurar
# ---------------------------------------------------------------------------
CAMPOS_EMPRESA = ('usuario', 'cuit', 'nombre', 'email', 'telefono', 'capacidad_diaria_kg',
                  'velocidad_descarga_kg_hora', 'horario_preferente', 'rampas')


def leer_archivo(ruta):
    try:
        with open(ruta, encoding='utf-8') as archivo:
            return json.load(archivo)
    except FileNotFoundError:
        raise ErrorInicializacion(f'No existe el archivo {ruta}.')
    except json.JSONDecodeError as error:
        raise ErrorInicializacion(f'El archivo {ruta} no es un JSON válido: {error}.')


def validar_configuracion(datos):
    """Revisa TODO el archivo y devuelve (configuración normalizada, errores). No escribe nada."""
    errores = []
    if not isinstance(datos, dict):
        return None, ['El archivo debe ser un objeto JSON con la lista "empresas".']
    if 'cantidad_rampas' in datos and datos['cantidad_rampas'] != CANTIDAD_RAMPAS:
        errores.append(f'cantidad_rampas: el acopio tiene {CANTIDAD_RAMPAS} rampas (1 a {CANTIDAD_RAMPAS}); '
                       'no se configura otra cantidad.')

    empresas = datos.get('empresas')
    if not isinstance(empresas, list) or not empresas:
        errores.append('empresas: debe ser una lista con al menos una empresa.')
        empresas = []

    normalizadas, vistos = [], {'usuario': set(), 'cuit': set(), 'nombre': set()}
    for i, e in enumerate(empresas, start=1):
        if not isinstance(e, dict):
            errores.append(f'empresas[{i}]: debe ser un objeto.')
            continue
        nombre_ref = e.get('nombre') if isinstance(e.get('nombre'), str) and not _es_pendiente(e.get('nombre')) else f'empresa {i}'
        pref = f'empresas[{i}] ({nombre_ref})'
        faltan = [c for c in CAMPOS_EMPRESA if c not in e]
        if faltan:
            errores.append(f'{pref}: faltan los campos {", ".join(faltan)}.')
            continue
        pendientes = [c for c in CAMPOS_EMPRESA if _es_pendiente(e[c])]
        if pendientes:
            errores.append(f'{pref}: PENDIENTE en {", ".join(pendientes)}.')
            continue
        usuario, cuit, nombre = str(e['usuario']).strip(), str(e['cuit']).strip(), str(e['nombre']).strip()
        email, telefono = str(e['email'] or '').strip(), str(e['telefono'] or '').strip()
        if not PATRON_USUARIO.match(usuario) or usuario in USUARIOS_DEMO:
            errores.append(f'{pref}: usuario inválido o de demostración ({usuario!r}).')
        if not re.fullmatch(r'\d{11}', cuit) or cuit in CUITS_DEMO:
            errores.append(f'{pref}: CUIT inválido (11 dígitos, sin guiones) o de demostración.')
        if not nombre or len(nombre) > 150:
            errores.append(f'{pref}: nombre vacío o demasiado largo.')
        if email:
            try:
                EmailValidator()(email)
            except ValidationError:
                errores.append(f'{pref}: email inválido.')
        capacidad, velocidad = e['capacidad_diaria_kg'], e['velocidad_descarga_kg_hora']
        if not isinstance(capacidad, int) or isinstance(capacidad, bool) or not CAPACIDAD_DIARIA_MIN_KG <= capacidad <= CAPACIDAD_DIARIA_MAX_KG:
            errores.append(f'{pref}: capacidad_diaria_kg debe ser un entero entre {CAPACIDAD_DIARIA_MIN_KG} y {CAPACIDAD_DIARIA_MAX_KG}.')
        if not isinstance(velocidad, int) or isinstance(velocidad, bool) or velocidad < VELOCIDAD_MINIMA_KG_HORA:
            errores.append(f'{pref}: velocidad_descarga_kg_hora debe ser un entero de al menos {VELOCIDAD_MINIMA_KG_HORA}.')
        horario = e['horario_preferente']
        if horario not in HorarioPreferente.values:
            errores.append(f'{pref}: horario_preferente debe ser {" o ".join(HorarioPreferente.values)}.')
        rampas = e['rampas']
        if (not isinstance(rampas, list) or not rampas or len(set(map(str, rampas))) != len(rampas)
                or not all(isinstance(r, int) and not isinstance(r, bool) for r in rampas)):
            errores.append(f'{pref}: rampas debe ser una lista de números de rampa, sin repetir.')
            rampas = []
        elif any(r not in NUMEROS_RAMPA for r in rampas):
            errores.append(f'{pref}: hay rampas fuera de 1..{CANTIDAD_RAMPAS} (el acopio tiene {CANTIDAD_RAMPAS} rampas).')
        for campo, valor in (('usuario', usuario), ('cuit', cuit), ('nombre', nombre.lower())):
            if valor in vistos[campo]:
                errores.append(f'{pref}: {campo} repetido en el archivo.')
            vistos[campo].add(valor)
        normalizadas.append({
            'usuario': usuario, 'cuit': cuit, 'nombre': nombre, 'email': email, 'telefono': telefono,
            'capacidad_diaria_kg': capacidad, 'velocidad_descarga_kg_hora': velocidad,
            'horario_preferente': horario, 'rampas': sorted(rampas),
        })
    return {'empresas': normalizadas}, errores


def _planificar(config):
    """Compara con la base. Devuelve (acciones, diferencias, conflictos, avisos). No escribe."""
    acciones, diferencias, conflictos, avisos = [], [], [], []
    existentes = set(Rampa.objects.values_list('numero', flat=True))
    acciones += [f'crear rampa {n}' for n in NUMEROS_RAMPA if n not in existentes]
    for e in config['empresas']:
        por_cuit = Usuario.objects.filter(cuit_dni=e['cuit']).first()
        por_usuario = Usuario.objects.filter(username=e['usuario']).first()
        if por_cuit and por_cuit.tipo != 'empresaacopio':
            conflictos.append(f'{e["nombre"]}: el CUIT {e["cuit"]} ya es de un {por_cuit.tipo_display}.')
            continue
        if por_usuario and (not por_cuit or por_usuario.pk != por_cuit.pk):
            conflictos.append(f'{e["nombre"]}: el usuario {e["usuario"]!r} ya existe con otro CUIT.')
            continue
        mismo_nombre = EmpresaAcopio.objects.filter(nombre__iexact=e['nombre']).exclude(cuit_dni=e['cuit']).first()
        if mismo_nombre:
            conflictos.append(f'{e["nombre"]}: ya existe otra empresa con ese nombre (CUIT {mismo_nombre.cuit_dni}).')
            continue
        if not por_cuit:
            acciones.append(f'crear empresa {e["nombre"]} (sin clave: definirla después en /admin)')
            acciones += [f'habilitar {e["nombre"]} en la rampa {n}' for n in e['rampas']]
            continue
        empresa = por_cuit.perfil
        for campo, actual, nuevo in (
            ('nombre', empresa.nombre, e['nombre']), ('email', empresa.email, e['email']),
            ('telefono', empresa.telefono, e['telefono']),
            ('capacidad_diaria_kg', empresa.capacidad_diaria_kg, e['capacidad_diaria_kg']),
            ('velocidad_descarga_kg_hora', empresa.velocidad_descarga_kg_hora, e['velocidad_descarga_kg_hora']),
            ('horario_preferente', empresa.horario_preferente, e['horario_preferente']),
        ):
            if actual != nuevo:
                diferencias.append(f'{e["nombre"]}: {campo} {actual!r} -> {nuevo!r}')
        if empresa.username != e['usuario']:
            conflictos.append(f'{e["nombre"]}: el CUIT ya está registrado con el usuario {empresa.username!r}.')
        actuales = set(empresa.rampas.values_list('numero', flat=True))
        for n in sorted(set(e['rampas']) - actuales):
            diferencias.append(f'{e["nombre"]}: habilitar rampa {n}')
        for n in sorted(actuales - set(e['rampas'])):
            diferencias.append(f'{e["nombre"]}: quitar rampa {n}')
    return acciones, diferencias, conflictos, avisos


def configurar(datos, actualizar=False):
    """
    Valida todo y aplica en una sola transacción. Devuelve un resumen. Si hay
    errores, PENDIENTE, conflictos o diferencias sin --actualizar, no escribe nada.
    """
    exigir_base_produccion()
    config, errores = validar_configuracion(datos)
    if errores:
        raise ErrorInicializacion(['Configuración incompleta o inválida (no se creó nada):'] + errores)
    with transaction.atomic():
        proteccion.bloquear_escrituras()
        acciones, diferencias, conflictos, avisos = _planificar(config)
        if conflictos:
            raise ErrorInicializacion(['Conflictos con datos existentes (no se modificó nada):'] + conflictos)
        if diferencias and not actualizar:
            raise ErrorInicializacion(
                ['La base ya tiene otra configuración (no se modificó nada). Para aplicarla use --actualizar:']
                + diferencias)
        for n in NUMEROS_RAMPA:
            Rampa.objects.get_or_create(numero=n)
        for e in config['empresas']:
            empresa = EmpresaAcopio.objects.filter(cuit_dni=e['cuit']).first()
            if empresa is None:
                empresa = EmpresaAcopio(username=e['usuario'], cuit_dni=e['cuit'])
                empresa.set_unusable_password()
            for campo in ('nombre', 'email', 'telefono', 'capacidad_diaria_kg',
                          'velocidad_descarga_kg_hora', 'horario_preferente'):
                setattr(empresa, campo, e[campo])
            empresa.full_clean()
            empresa.save()
            deseadas = set(e['rampas'])
            for rampa in Rampa.objects.filter(numero__in=deseadas):
                rampa.empresas.add(empresa)
            for rampa in empresa.rampas.exclude(numero__in=deseadas):
                rampa.empresas.remove(empresa)
    return {'acciones': acciones + diferencias, 'avisos': avisos}


# ---------------------------------------------------------------------------
# verificar (solo lectura)
# ---------------------------------------------------------------------------
def verificar_instalacion():
    """Devuelve (errores, avisos, datos). Errores = la instalación NO está lista para operar."""
    errores, avisos, datos = [], [], {}

    ejecutor = MigrationExecutor(connection)
    pendientes = ejecutor.migration_plan(ejecutor.loader.graph.leaf_nodes())
    if pendientes:
        errores.append(f'Hay {len(pendientes)} migración(es) sin aplicar: ejecute migrate.')

    marca = proteccion.obtener_marca()
    if marca is None or marca.tipo != MarcaBase.PRODUCCION:
        errores.append('La base no está marcada como producción (inicializar_soltat marcar-produccion).')

    if settings.SOLTAT_ENTORNO != PRODUCCION:
        errores.append(f'SOLTAT_ENTORNO es {settings.SOLTAT_ENTORNO!r}: debe ser "produccion".')
    if settings.DEBUG:
        errores.append('DEBUG está activado.')
    if settings.SECRET_KEY == CLAVE_POR_DEFECTO or settings.SECRET_KEY.startswith('django-insecure'):
        errores.append('SECRET_KEY es la clave por defecto.')
    if not settings.ALLOWED_HOSTS or '*' in settings.ALLOWED_HOSTS:
        errores.append('ALLOWED_HOSTS no está configurado (o usa "*").')
    if not getattr(settings, 'CSRF_TRUSTED_ORIGINS', None):
        errores.append('CSRF_TRUSTED_ORIGINS no está configurado.')
    if not settings.SOLTAT_URL_PUBLICA:
        avisos.append('SOLTAT_URL_PUBLICA vacía: los QR usarán la dirección de cada petición.')
    if not (settings.WHATSAPP_PHONE_NUMBER_ID and settings.WHATSAPP_ACCESS_TOKEN):
        avisos.append('WhatsApp Cloud API sin configurar: los avisos se envían con enlaces manuales.')

    if pendientes:
        return errores, avisos, datos   # sin tablas completas no se puede seguir revisando

    usuarios = list(Usuario.objects.all())
    demo = sorted(u.username for u in usuarios if u.username in USUARIOS_DEMO or u.cuit_dni in CUITS_DEMO)
    if demo:
        errores.append(f'Hay usuarios de demostración: {", ".join(demo)}.')
    sin_perfil = sorted(u.username for u in usuarios if u.tipo is None)
    if sin_perfil:
        errores.append(f'Usuarios sin perfil (no pueden operar): {", ".join(sin_perfil)}.')

    admins = [a for a in Administrador.objects.all() if a.is_active and a.has_usable_password()]
    if not admins:
        errores.append('No hay un Administrador activo con contraseña (inicializar_soltat admin).')

    rampas = list(Rampa.objects.prefetch_related('empresas').order_by('numero'))
    datos['rampas'] = [r.numero for r in rampas]
    if datos['rampas'] != NUMEROS_RAMPA:
        errores.append(f'Las rampas deben ser exactamente {NUMEROS_RAMPA[0]} a {NUMEROS_RAMPA[-1]} '
                       f'(hay: {datos["rampas"] or "ninguna"}): ejecute inicializar_soltat configurar.')
    for r in rampas:
        if r.activa and not r.empresas.exists():
            avisos.append(f'La rampa {r.numero} está activa pero no tiene empresas.')

    empresas = list(EmpresaAcopio.objects.filter(activa=True))
    datos['empresas'] = [e.nombre for e in empresas]
    if not empresas:
        errores.append('No hay empresas activas (inicializar_soltat configurar).')
    for e in empresas:
        if not re.fullmatch(r'\d{11}', e.cuit_dni or ''):
            errores.append(f'{e.nombre}: CUIT inválido.')
        if not CAPACIDAD_DIARIA_MIN_KG <= e.capacidad_diaria_kg <= CAPACIDAD_DIARIA_MAX_KG:
            errores.append(f'{e.nombre}: capacidad diaria fuera de rango.')
        if e.velocidad_descarga_kg_hora < VELOCIDAD_MINIMA_KG_HORA:
            errores.append(f'{e.nombre}: velocidad de descarga inválida.')
        if not e.rampas.filter(activa=True).exists():
            errores.append(f'{e.nombre}: no tiene rampas activas.')
        if not Recorredor.objects.filter(empresa_asignada=e, is_active=True).exists():
            errores.append(f'{e.nombre}: no tiene recorredor activo (crearlo en /admin).')
        if not e.has_usable_password():
            errores.append(f'{e.nombre}: no tiene contraseña de acceso (definirla en /admin).')
        if not e.telefono:
            avisos.append(f'{e.nombre}: sin teléfono de WhatsApp.')
    if not OperadorAcopio.objects.filter(is_active=True).exclude(password__startswith='!').exists():
        errores.append('No hay un operador de garita activo con contraseña (crearlo en /admin).')

    productores = Productor.objects.filter(is_active=True)
    con_cupo = set(CupoProductor.objects.values_list('productor_id', flat=True))
    sin_cupo = [p for p in productores if p.pk not in con_cupo]
    if not productores.exists():
        avisos.append('Todavía no hay productores cargados.')
    elif sin_cupo:
        avisos.append(f'{len(sin_cupo)} productor(es) sin cupo de temporada: no podrán pedir turnos.')
    return errores, avisos, datos
