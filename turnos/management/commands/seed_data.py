"""
Carga datos de DEMOSTRACIÓN para SOLTAT (desarrollo, pruebas y demos). Nunca en producción.

    # Base nueva y vacía (después de migrate). Hay que escribir el nombre de la base:
    python manage.py seed_data --nueva-base-demo db.sqlite3
    # Volver a cargar los datos de demo (solo si nada cambió desde que se crearon):
    python manage.py seed_data --reset --confirmar
    # Adoptar una base existente como demo: primero revisar, después confirmar con el código:
    python manage.py seed_data --adoptar-base-existente
    python manage.py seed_data --adoptar-base-existente --confirmar XXXX-XXXX-XXXX
    # Incluir registros dudosos (solo si se revisaron uno por uno):
    python manage.py seed_data --adoptar-base-existente --incluir-registros SLT-...,cupo:7 --confirmar XXXX-XXXX-XXXX

Las reglas de protección están en turnos/proteccion_datos.py y docs/inicializacion.txt.

Usuarios de prueba (DNI/CUIT · contraseña):
    Administrador   20000000001 · admin123        (también usuario 'admin')
    Empresa Coop.   30554433221 · empresa123
    Empresa AOT     30665544332 · empresa123
    Empresa Massalin 30776655443 · empresa123
    Recorredores    20111111111 / 20111111112 / 20111111113 · recorredor123
    Operador        20222222222 · operador123
    Productores     20345678901 (nivel bueno), 20287654321 (regular),
                    20312233445 (bloqueado), 27298877663 (bueno) · productor123
"""
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import Administrador, EmpresaAcopio, OperadorAcopio, Productor, Recorredor, Usuario
from turnos import proteccion_datos as proteccion
from turnos import services
from turnos.choices import (
    CIERRE_MIN, FRANJAS_HORARIAS, INICIO_FRANJA, INTERVALO_MIN, CorteTabaco, EstadoTurno,
    HorarioPreferente, a_hora,
)
from turnos.models import Comprobante, CupoProductor, MarcaBase, OcupacionRampa, Rampa, RegistroOperador, Turno

FRANJAS = [valor for valor, _ in FRANJAS_HORARIAS]


def crear_usuario(modelo, username, password, cuit_dni, **datos):
    existente = Usuario.objects.filter(username=username).first()
    if existente:
        perfil = existente.perfil
        if 'telefono' in datos and perfil.telefono != datos['telefono']:
            perfil.telefono = datos['telefono']
            perfil.save(update_fields=['telefono'])
        return perfil
    return modelo.objects.create_user(username=username, password=password, cuit_dni=cuit_dni, **datos)


class Command(BaseCommand):
    help = 'Carga datos de demostración (nunca en producción). Ver el encabezado del archivo.'

    def add_arguments(self, parser):
        parser.add_argument('--nueva-base-demo', metavar='NOMBRE_DE_LA_BASE',
                            help='Marca una base VACÍA como demo y carga los datos. Hay que escribir su nombre exacto.')
        parser.add_argument('--reset', action='store_true',
                            help='Borra los datos de demo y los vuelve a crear (exige --confirmar).')
        parser.add_argument('--adoptar-base-existente', action='store_true',
                            help='Audita una base sin marca para adoptarla como demo (sin --confirmar no escribe nada).')
        parser.add_argument('--incluir-registros', default='',
                            help='Registros dudosos aceptados a mano, separados por coma (códigos de turno o cupo:ID).')
        parser.add_argument('--confirmar', nargs='?', const=True, default=None,
                            help='Confirma el reset, o la adopción con el código que mostró la auditoría.')
        parser.add_argument('--base', metavar='NOMBRE_DE_LA_BASE',
                            help='Nombre exacto de la base (obligatorio en PostgreSQL para adoptar).')

    def handle(self, *args, **options):
        try:
            if options['adoptar_base_existente']:
                return self._adoptar(options)
            if options['reset']:
                return self._reset(options)
            return self._cargar(options)
        except proteccion.ErrorProteccion as error:
            raise CommandError('Operación rechazada para proteger los datos. No se modificó nada.\n- '
                               + '\n- '.join(error.motivos))

    # ------------------------------------------------------------------
    # Carga en una base demo nueva (o en una demo sin datos)
    # ------------------------------------------------------------------
    def _cargar(self, options):
        nueva = options['nueva_base_demo']
        marca = proteccion.obtener_marca()
        if marca and marca.tipo == MarcaBase.PRODUCCION:
            raise proteccion.ErrorProteccion('La base está marcada como PRODUCCIÓN: seed_data nunca se ejecuta en producción.')
        if marca is None:
            if not nueva:
                if proteccion.base_vacia():
                    motivo = (f'La base no tiene marca. Para cargar datos de demo en esta base vacía use: '
                              f'seed_data --nueva-base-demo {proteccion.identificador_para_confirmar()}')
                else:
                    motivo = ('La base no tiene marca y ya tiene datos: no se puede saber si son de demostración. '
                              'Para adoptarla como demo, primero audítela con: seed_data --adoptar-base-existente')
                raise proteccion.ErrorProteccion(motivo)
            proteccion.comprobar_permiso_demo(nombre_confirmado=nueva, exigir_nombre=True)
            if not proteccion.base_vacia():
                raise proteccion.ErrorProteccion(
                    '--nueva-base-demo solo se usa en una base vacía (sin usuarios ni datos de operación). '
                    'Para una base con datos use --adoptar-base-existente.')
        else:
            proteccion.comprobar_permiso_demo()
            registros = (marca.manifiesto or {}).get('registros', {})
            if registros.get('turnos') or registros.get('cupos') or Turno.objects.exists() or CupoProductor.objects.exists():
                self.stdout.write(self.style.WARNING(
                    'La base demo ya tiene datos; no se modificó nada. Para recargarlos: seed_data --reset --confirmar'))
                return

        with transaction.atomic():
            proteccion.bloquear_escrituras()
            marca = proteccion.obtener_marca()
            if marca is None:
                if not proteccion.base_vacia():
                    raise proteccion.ErrorProteccion('La base dejó de estar vacía mientras se preparaba la carga.')
                marca = MarcaBase.objects.create(tipo=MarcaBase.DEMO, origen=MarcaBase.ORIGEN_SEED)
            elif marca.tipo != MarcaBase.DEMO:
                raise proteccion.ErrorProteccion('La base no está marcada como demo.')
            self._generar()
            self._guardar_manifiesto(marca)

    # ------------------------------------------------------------------
    # Reset: solo si cada registro coincide con el manifiesto
    # ------------------------------------------------------------------
    def _reset(self, options):
        if options['confirmar'] is not True:
            raise proteccion.ErrorProteccion('El reset borra los datos de demostración: agregue --confirmar.')
        marca = proteccion.obtener_marca()
        if marca is None or marca.tipo != MarcaBase.DEMO:
            raise proteccion.ErrorProteccion('El reset solo se permite en una base marcada como demo.')
        proteccion.comprobar_permiso_demo()
        with transaction.atomic():
            proteccion.bloquear_escrituras()
            marca = proteccion.obtener_marca()
            problemas = proteccion.problemas_para_reset(marca.manifiesto)
            if problemas:
                raise proteccion.ErrorProteccion(
                    ['No se puede garantizar que todos los datos sean de demostración:'] + problemas
                    + ['Para empezar de cero, cree una base nueva (no se ofrece forzar el borrado).'])
            guardados = marca.manifiesto['registros']
            turnos = Turno.objects.filter(pk__in=[int(k) for k in guardados['turnos']])
            cupos = CupoProductor.objects.filter(pk__in=[int(k) for k in guardados['cupos']])
            self.stdout.write(
                f'Se borran solo los datos del manifiesto: {turnos.count()} turnos (con '
                f'{OcupacionRampa.objects.filter(turno__in=turnos).count()} ocupaciones, '
                f'{RegistroOperador.objects.filter(turno__in=turnos).count()} pesajes y '
                f'{Comprobante.objects.filter(turno__in=turnos).count()} comprobantes) y {cupos.count()} cupos.')
            turnos.delete()
            cupos.delete()
            self._generar()
            self._guardar_manifiesto(marca)

    # ------------------------------------------------------------------
    # Adopción de una base existente en dos pasos
    # ------------------------------------------------------------------
    def _adoptar(self, options):
        if proteccion.obtener_marca():
            raise proteccion.ErrorProteccion('La base ya tiene una marca: no se puede adoptar.')
        proteccion.comprobar_permiso_demo(
            nombre_confirmado=options['base'], exigir_nombre=(connection.vendor != 'sqlite' or bool(options['base'])))
        incluidos = [c for c in (options['incluir_registros'] or '').split(',') if c.strip()]
        auditoria = proteccion.auditar_adopcion(incluidos)
        self._informe_adopcion(auditoria)
        codigo = options['confirmar']
        if not auditoria.adoptable:
            raise proteccion.ErrorProteccion('La base no se puede adoptar tal como está (ver el informe). No se escribió nada.')
        if not isinstance(codigo, str):
            self.stdout.write(self.style.WARNING(
                f'\nAuditoría sin cambios. Para adoptar EXACTAMENTE este estado, ejecute:\n'
                f'  python manage.py seed_data --adoptar-base-existente'
                + (f' --base {options["base"]}' if options['base'] else '')
                + (f' --incluir-registros {",".join(auditoria.incluidos)}' if auditoria.incluidos else '')
                + f' --confirmar {auditoria.codigo}'))
            return

        with transaction.atomic():
            proteccion.bloquear_escrituras()
            if proteccion.obtener_marca():
                raise proteccion.ErrorProteccion('Otra operación marcó la base mientras tanto.')
            # Se repite la auditoría con las escrituras bloqueadas: si algo cambió, el código no coincide.
            final = proteccion.auditar_adopcion(incluidos)
            if final.codigo != codigo.strip().upper() or not final.adoptable:
                raise proteccion.ErrorProteccion(
                    f'La base cambió desde la auditoría o el código no corresponde (código actual: {final.codigo}). '
                    'Vuelva a auditar antes de confirmar.')
            MarcaBase.objects.create(
                tipo=MarcaBase.DEMO, origen=MarcaBase.ORIGEN_ADOPCION, codigo_confirmacion=final.codigo,
                manifiesto=proteccion.armar_manifiesto(final.registros),
            )
            # La adopción solo agrega la marca: ningún otro registro puede haber cambiado.
            if not proteccion.comparar(final.registros, proteccion.leer_registros()).vacia():
                raise proteccion.ErrorProteccion('Se detectó un cambio en los datos durante la adopción: se deshizo todo.')
        self.stdout.write(self.style.SUCCESS(
            f'Base adoptada como demostración (código {final.codigo}). Solo se creó la marca: '
            f'ningún registro existente se modificó ni se eliminó.'))

    def _informe_adopcion(self, a):
        r = a.resumen
        self.stdout.write(self.style.MIGRATE_HEADING('Auditoría para adoptar la base como demostración (solo lectura)'))
        self.stdout.write(
            f'  Usuarios {r["usuarios"]} · empresas {r["empresas"]} · recorredores {r["recorredores"]} · '
            f'rampas {r["rampas"]} · cupos {r["cupos"]}\n'
            f'  Turnos {r["turnos"]} · ingresos {r["ingresos"]} · pesajes {r["pesajes"]} · '
            f'comprobantes {r["comprobantes"]} · ocupaciones {r["ocupaciones"]} · permisos de usuarios {r["permisos_usuarios"]}')
        self.stdout.write('  Usuarios: ' + ', '.join(
            f'{u["username"]} ({"/".join(u["tipos"]) or "sin perfil"})' for u in a.registros['usuarios'].values()))
        if a.bloqueantes:
            self.stdout.write(self.style.ERROR(f'\nBLOQUEANTES ({len(a.bloqueantes)}): impiden la adopción'))
            for motivo in a.bloqueantes:
                self.stdout.write(f'  - {motivo}')
        if a.dudosos:
            self.stdout.write(self.style.WARNING(
                f'\nREGISTROS DUDOSOS ({len(a.dudosos)}): solo se incorporan si se nombran en --incluir-registros'))
            for d in a.dudosos:
                estado = 'INCLUIDO a mano' if d['clave'] in a.incluidos else 'NO incluido'
                self.stdout.write(f'  - [{estado}] {d["descripcion"]}')
                for linea in d['detalle']:
                    self.stdout.write(f'      {linea}')
        for clave in a.no_reconocidos:
            self.stdout.write(self.style.ERROR(f'  - {clave!r} no es un registro dudoso de esta base.'))
        if not (a.bloqueantes or a.dudosos):
            self.stdout.write(self.style.SUCCESS('\nTodos los registros se identifican como datos de demostración.'))
        self.stdout.write(f'\nCódigo de esta auditoría: {a.codigo}')

    def _guardar_manifiesto(self, marca):
        marca.manifiesto = proteccion.armar_manifiesto(proteccion.leer_registros())
        marca.save(update_fields=['manifiesto', 'actualizada_el'])

    # ------------------------------------------------------------------
    # Generación de los datos de demostración (sin cambios)
    # ------------------------------------------------------------------
    def _generar(self):
        random.seed(2026)

        crear_usuario(Administrador, 'admin', 'admin123', '20000000001', first_name='Administrador',
                      email='admin@soltat.com.ar')

        empresas = [
            crear_usuario(EmpresaAcopio, 'cooperativa', 'empresa123', '30554433221',
                          nombre='Cooperativa de Tabacaleros de Jujuy', telefono='+54 9 3885 72-5204',
                          capacidad_diaria_kg=250_000, capacidad_franja_kg=40_000),
            crear_usuario(EmpresaAcopio, 'allianceone', 'empresa123', '30665544332',
                          nombre='Alliance One Tobacco Argentina', telefono='+54 9 3885 72-5204',
                          capacidad_diaria_kg=220_000, capacidad_franja_kg=35_000),
            crear_usuario(EmpresaAcopio, 'massalin', 'empresa123', '30776655443',
                          nombre='Massalin Particulares', telefono='+54 9 3885 72-5204',
                          capacidad_diaria_kg=200_000, capacidad_franja_kg=30_000),
        ]
        coop, alliance, massalin = empresas

        # Rampas de descarga: Massalin 1-2 y Alliance One 3-5 con prioridad a la
        # mañana; la Cooperativa usa las 5 con prioridad a la tarde.
        for empresa, horario in ((coop, HorarioPreferente.TARDE), (alliance, HorarioPreferente.MANANA),
                                 (massalin, HorarioPreferente.MANANA)):
            empresa.horario_preferente = horario
            # Velocidad de descarga: capacidad de 2 h / 2 (Coop 20.000, AOT 17.500, Massalin 15.000 kg/h).
            empresa.velocidad_descarga_kg_hora = empresa.capacidad_franja_kg // 2
            empresa.save(update_fields=['horario_preferente', 'velocidad_descarga_kg_hora'])
        for numero in range(1, 6):
            rampa, _ = Rampa.objects.get_or_create(numero=numero)
            rampa.empresas.set([coop, massalin] if numero <= 2 else [coop, alliance])

        recorredores = [
            crear_usuario(Recorredor, f'recorredor{i}', 'recorredor123', f'2011111111{i}',
                          first_name=nombre, last_name=apellido, telefono='+54 9 3883 10-1134',
                          empresa_asignada=empresa)
            for i, (nombre, apellido, empresa) in enumerate([
                ('Marcos', 'Quispe', coop), ('Lucía', 'Fernández', alliance), ('Diego', 'Cruz', massalin),
            ], start=1)
        ]
        rec_coop, rec_alliance, rec_massalin = recorredores

        operador = crear_usuario(OperadorAcopio, 'operador', 'operador123', '20222222222',
                                 first_name='Operador', last_name='Garita Perico', telefono='+54 9 3885 72-5204')

        productores = [
            crear_usuario(Productor, uname, 'productor123', cuit, first_name=nombre, last_name=apellido,
                          telefono=tel, email=f'{uname}@soltat.com.ar')
            for uname, cuit, nombre, apellido, tel in [
                ('productor', '20345678901', 'Juan', 'Pérez (Finca La Tabacalera)', '+54 9 3885 31-3935'),
                ('productor2', '20287654321', 'Rosa', 'Mamani (Valle de Los Perales)', '+54 9 3887 55-7021'),
                ('productor3', '20312233445', 'Carlos', 'Gutiérrez (San Isidro)', ''),
                ('productor4', '27298877663', 'Ana', 'Ríos (Finca El Ceibal)', ''),
            ]
        ]
        bueno, regular, bloqueado, bueno2 = productores

        if CupoProductor.objects.exists():
            self.stdout.write(self.style.WARNING('Ya hay cupos y turnos cargados. Use --reset para recrearlos.'))
            return

        # Cupos de temporada
        for p in productores:
            CupoProductor.objects.create(productor=p, recorredor=rec_coop, cupo_maximo=300_000)
        CupoProductor.objects.create(productor=bueno, recorredor=rec_alliance, cupo_maximo=150_000)
        CupoProductor.objects.create(productor=regular, recorredor=rec_alliance, cupo_maximo=120_000)
        CupoProductor.objects.create(productor=bueno2, recorredor=rec_massalin, cupo_maximo=100_000)

        hoy = timezone.localdate()

        def turno(productor, empresa, recorredor, dias, franja, kilos, corte, estado, kilos_reales=None,
                  precio=None, arribo_min=None, espera_min=None):
            fecha = hoy + timedelta(days=dias)
            pendiente = estado == EstadoTurno.PENDIENTE
            t = Turno.objects.create(
                codigo=services.generar_codigo_turno(fecha), productor=productor, empresa=empresa,
                recorredor=None if pendiente else recorredor,
                kilos_estimados=kilos, patente_vehiculo=f'AE{random.randint(100, 999)}JY',
                # Las solicitudes pendientes no tienen fecha, franja ni rampa hasta que se confirman.
                fecha_entrega=None if pendiente else fecha, estado=estado, corte_tabaco=corte,
                fue_confirmado=not pendiente and bool(recorredor),
            )
            if not pendiente:
                # Horario según los kilos, desde el inicio de la franja indicada (o el
                # primer bloque libre después). Los cancelados no reservan rampa.
                duracion = services.duracion_turno(empresa, kilos)
                inicio = INICIO_FRANJA[franja] * 60
                ocupadas = services.rampas_ocupadas(fecha)
                for comienzo in range(inicio, CIERRE_MIN - duracion + 1, INTERVALO_MIN):
                    libre = next((r for r in services._rampas_de(empresa)
                                  if not any(m in ocupadas.get(r.pk, {})
                                             for m in range(comienzo, comienzo + duracion, INTERVALO_MIN))), None)
                    if libre:
                        if estado == EstadoTurno.CANCELADO:
                            t.hora_inicio, t.hora_fin = a_hora(comienzo), a_hora(comienzo + duracion)
                            t.duracion_min, t.franja_horaria = duracion, franja
                            t.save()
                        else:
                            services.reservar_bloque(t, comienzo, comienzo + duracion, libre)
                        break
            inicio = t.inicio_franja
            if estado in (EstadoTurno.EN_PLAYA, EstadoTurno.DESCARGADO):
                t.hora_arribo_playa = inicio + timedelta(minutes=arribo_min if arribo_min is not None else random.randint(-20, 60))
            if estado == EstadoTurno.DESCARGADO:
                t.hora_descarga = t.hora_arribo_playa + timedelta(minutes=espera_min or random.randint(35, 150))
                t.kilos_reales = kilos_reales or int(kilos * random.uniform(0.94, 1.04))
                RegistroOperador.objects.create(turno=t, operador=operador, peso_acordado=kilos,
                                                peso_real=t.kilos_reales, corte_tabaco=corte)
                # El comprobante se emite en la báscula, con peso real, precio y corte.
                services.emitir_comprobante(t, t.kilos_reales, precio or Decimal('3.40'), corte)
            t.save()
            return t

        D, C, P, E, X = (EstadoTurno.DESCARGADO, EstadoTurno.CONFIRMADO, EstadoTurno.PENDIENTE,
                         EstadoTurno.EN_PLAYA, EstadoTurno.CANCELADO)
        B, M, S = CorteTabaco.BAJERA, CorteTabaco.MEDIANA, CorteTabaco.SUPERIOR

        # Historial: entregas cumplidas
        for dias in (-58, -45, -33, -21, -12, -4):
            turno(bueno, coop, rec_coop, dias, random.choice(FRANJAS), random.randint(12, 30) * 1000,
                  random.choice([B, M, S]), D, precio=Decimal('3.40'))
        for dias in (-50, -26, -9):
            turno(bueno, alliance, rec_alliance, dias, random.choice(FRANJAS), random.randint(10, 20) * 1000, M, D)
        for dias in (-55, -40, -28, -16, -7):
            turno(regular, coop, rec_coop, dias, random.choice(FRANJAS), random.randint(8, 18) * 1000, B, D)
        for dias in (-44, -30, -18, -6):
            turno(bueno2, coop, rec_coop, dias, random.choice(FRANJAS), random.randint(15, 25) * 1000, S, D)
        for dias in (-60, -48):
            turno(bloqueado, coop, rec_coop, dias, random.choice(FRANJAS), 15_000, M, D)

        # Incumplimientos
        turno(regular, coop, rec_coop, -3, '10:00 - 12:00', 14_000, B, C)            # no se presentó
        turno(bloqueado, coop, rec_coop, -20, '08:00 - 10:00', 20_000, M, D,
              kilos_reales=14_000)                                                    # desvío del 30 %
        turno(bloqueado, coop, rec_coop, -10, '14:00 - 16:00', 18_000, M, X)           # canceló confirmado
        turno(bloqueado, coop, rec_coop, -5, '06:00 - 08:00', 16_000, M, C)            # no se presentó

        # Hoy: trabajo para el operador
        turno(bueno, coop, rec_coop, 0, '06:00 - 08:00', 22_000, S, D, precio=Decimal('3.60'))
        turno(bueno2, coop, rec_coop, 0, '08:00 - 10:00', 18_000, M, E, arribo_min=5)
        turno(regular, alliance, rec_alliance, 0, '08:00 - 10:00', 12_000, B, E, arribo_min=25)
        turno(bueno, alliance, rec_alliance, 0, '12:00 - 14:00', 16_000, M, C)
        turno(bueno2, massalin, rec_massalin, 0, '14:00 - 16:00', 20_000, S, C)
        turno(regular, coop, rec_coop, 0, '16:00 - 18:00', 10_000, B, C)

        # Próximos días: confirmados y solicitudes pendientes para los recorredores
        turno(bueno, coop, rec_coop, 1, '06:00 - 08:00', 25_000, M, C)
        turno(bueno2, coop, rec_coop, 2, '08:00 - 10:00', 18_000, S, C)
        turno(bueno, coop, rec_coop, 3, '06:00 - 08:00', 20_000, S, P)
        turno(regular, coop, rec_coop, 3, '12:00 - 14:00', 9_000, B, P)
        turno(regular, alliance, rec_alliance, 4, '12:00 - 14:00', 11_000, M, P)
        turno(bueno2, massalin, rec_massalin, 5, '06:00 - 08:00', 15_000, S, P)

        coop.corte_solicitado = CorteTabaco.SUPERIOR
        coop.save(update_fields=['corte_solicitado'])

        self.stdout.write(self.style.SUCCESS(
            f'Datos cargados: {Turno.objects.count()} turnos, {CupoProductor.objects.count()} cupos, '
            f'{Usuario.objects.count()} usuarios.'
        ))
        for p in productores:
            nivel = services.evaluar_cumplimiento(p)
            self.stdout.write(f'  {p.cuit_dni} {p.get_nombre_completo()}: {nivel["nivel_display"]}')
