"""
Inicialización de una base de PRODUCCIÓN de SOLTAT (sin datos de demostración).
Orden (ver docs/inicializacion.txt):

    python manage.py migrate
    python manage.py inicializar_soltat marcar-produccion --base NOMBRE_DE_LA_BASE
    python manage.py inicializar_soltat admin --usuario U --cuit 20XXXXXXXXX --email E
    python manage.py inicializar_soltat configurar --archivo config_inicial.json [--actualizar]
    python manage.py inicializar_soltat verificar

La contraseña del administrador se escribe de forma oculta (o se toma de
SOLTAT_ADMIN_PASSWORD con --clave-desde-entorno): nunca va en archivos.
"""
import getpass
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Usuario
from core.entorno import PRODUCCION
from turnos import inicializacion
from turnos import proteccion_datos as proteccion
from turnos.models import MarcaBase


class Command(BaseCommand):
    help = 'Inicializa una base de producción: marcar-produccion, admin, configurar, verificar.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='accion', required=True, metavar='ACCION')
        marcar = sub.add_parser('marcar-produccion', help='Marca la base como producción (permanente).')
        marcar.add_argument('--base', required=True, metavar='NOMBRE_DE_LA_BASE',
                            help='Nombre exacto de la base (o del archivo, en SQLite).')

        admin = sub.add_parser('admin', help='Crea el administrador real con su perfil.')
        admin.add_argument('--usuario', default=os.environ.get('SOLTAT_ADMIN_USUARIO', ''))
        admin.add_argument('--cuit', default=os.environ.get('SOLTAT_ADMIN_CUIT', ''), help='CUIT/DNI sin guiones.')
        admin.add_argument('--email', default=os.environ.get('SOLTAT_ADMIN_EMAIL', ''))
        admin.add_argument('--nombre', default='')
        admin.add_argument('--apellido', default='')
        admin.add_argument('--clave-desde-entorno', action='store_true',
                           help='Toma la contraseña de SOLTAT_ADMIN_PASSWORD en lugar de pedirla.')
        admin.add_argument('--cambiar-clave', action='store_true',
                           help='Si el administrador ya existe, le cambia la contraseña.')

        conf = sub.add_parser('configurar', help='Empresas, capacidades, velocidades, horarios y rampas.')
        conf.add_argument('--archivo', required=True, help='JSON con la configuración (ver config_inicial.ejemplo.json).')
        conf.add_argument('--actualizar', action='store_true',
                          help='Aplica cambios sobre empresas o repartos que ya existen.')

        sub.add_parser('verificar', help='Comprueba (sin escribir) que la instalación esté lista para operar.')

    def handle(self, *args, **options):
        accion = options['accion']
        try:
            if accion == 'marcar-produccion':
                return self._marcar_produccion(options['base'])
            if accion == 'admin':
                return self._admin(options)
            if accion == 'configurar':
                return self._configurar(options)
            if accion == 'verificar':
                return self._verificar()
        except proteccion.ErrorProteccion as error:
            raise CommandError('Operación rechazada. No se modificó nada.\n- ' + '\n- '.join(error.motivos))
        raise CommandError(f'Acción desconocida: {accion}')

    # ------------------------------------------------------------------
    def _marcar_produccion(self, nombre):
        motivos = []
        if settings.SOLTAT_ENTORNO != PRODUCCION and not proteccion.es_base_de_test():
            motivos.append(f'SOLTAT_ENTORNO es {settings.SOLTAT_ENTORNO!r}: para marcar producción debe ser "produccion".')
        if nombre != proteccion.identificador_para_confirmar():
            motivos.append(f'El nombre no coincide con la base actual ({proteccion.identificador_para_confirmar()!r}).')
        if motivos:
            raise proteccion.ErrorProteccion(motivos)

        with transaction.atomic():
            proteccion.bloquear_escrituras()
            marca = proteccion.obtener_marca()
            if marca and marca.tipo == MarcaBase.PRODUCCION:
                self.stdout.write('La base ya estaba marcada como producción. No se modificó nada.')
                return
            if marca and marca.tipo == MarcaBase.DEMO:
                raise proteccion.ErrorProteccion(
                    'La base está marcada como DEMO y nunca puede pasar a producción: cree una base nueva.')
            demo = sorted(u for u, c in Usuario.objects.values_list('username', 'cuit_dni')
                          if any(u == d[0] or c == d[1] for d in proteccion.USUARIOS_DEMO))
            if demo:
                raise proteccion.ErrorProteccion(
                    f'La base contiene usuarios de demostración ({", ".join(demo)}): use una base limpia.')
            MarcaBase.objects.create(tipo=MarcaBase.PRODUCCION, origen=MarcaBase.ORIGEN_INICIALIZACION)
        self.stdout.write(self.style.SUCCESS(
            'Base marcada como PRODUCCIÓN. seed_data ya no podrá ejecutarse en ella.'))

    # ------------------------------------------------------------------
    def _admin(self, options):
        inicializacion.exigir_base_produccion()
        errores = inicializacion.validar_datos_admin(options['usuario'], options['cuit'], options['email'])
        if errores:
            raise proteccion.ErrorProteccion(errores)
        if options['clave_desde_entorno']:
            clave = os.environ.get('SOLTAT_ADMIN_PASSWORD', '')
            if not clave:
                raise proteccion.ErrorProteccion('SOLTAT_ADMIN_PASSWORD está vacía.')
        else:
            clave = getpass.getpass('Contraseña del administrador: ')
            if clave != getpass.getpass('Repetir contraseña: '):
                raise proteccion.ErrorProteccion('Las contraseñas no coinciden.')
        resultado = inicializacion.crear_administrador(
            options['usuario'], options['cuit'], options['email'], clave,
            nombre=options['nombre'], apellido=options['apellido'], cambiar_clave=options['cambiar_clave'])
        mensajes = {
            'creado': f'Administrador {options["usuario"]!r} creado con su perfil.',
            'sin cambios': f'El administrador {options["usuario"]!r} ya existía: no se modificó nada '
                           '(use --cambiar-clave para cambiar su contraseña).',
            'clave actualizada': f'Contraseña del administrador {options["usuario"]!r} actualizada.',
        }
        self.stdout.write(self.style.SUCCESS(mensajes[resultado]))

    # ------------------------------------------------------------------
    def _configurar(self, options):
        datos = inicializacion.leer_archivo(options['archivo'])
        resumen = inicializacion.configurar(datos, actualizar=options['actualizar'])
        if resumen['acciones']:
            self.stdout.write(self.style.SUCCESS('Configuración aplicada:'))
            for accion in resumen['acciones']:
                self.stdout.write(f'  - {accion}')
        else:
            self.stdout.write('Sin cambios: la base ya tenía esta configuración.')
        for aviso in resumen['avisos']:
            self.stdout.write(self.style.WARNING(f'  Aviso: {aviso}'))

    # ------------------------------------------------------------------
    def _verificar(self):
        errores, avisos, _ = inicializacion.verificar_instalacion()
        for aviso in avisos:
            self.stdout.write(self.style.WARNING(f'  Aviso: {aviso}'))
        if errores:
            for error in errores:
                self.stdout.write(self.style.ERROR(f'  Falta: {error}'))
            raise CommandError(f'La instalación NO está lista para operar ({len(errores)} pendiente(s)).')
        self.stdout.write(self.style.SUCCESS('La instalación está lista para operar.'))
