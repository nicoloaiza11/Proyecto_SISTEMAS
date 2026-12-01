"""
Inicialización de una base de PRODUCCIÓN de SOLTAT (sin datos de demostración).

    python manage.py inicializar_soltat marcar-produccion --base NOMBRE_DE_LA_BASE

Es el primer paso después de `migrate` en el servidor definitivo: marca la base
como producción de forma permanente. Desde ese momento seed_data se niega a
ejecutarse en ella, aunque SOLTAT_ENTORNO o DEBUG estén mal configurados.

Próximos subcomandos (pendientes de implementar): admin, configurar y verificar.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Usuario
from core.entorno import PRODUCCION
from turnos import proteccion_datos as proteccion
from turnos.models import MarcaBase


class Command(BaseCommand):
    help = 'Inicializa una base de producción. Subcomando disponible: marcar-produccion.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='accion', required=True, metavar='ACCION')
        marcar = sub.add_parser('marcar-produccion', help='Marca la base como producción (permanente).')
        marcar.add_argument('--base', required=True, metavar='NOMBRE_DE_LA_BASE',
                            help='Nombre exacto de la base (o del archivo, en SQLite).')

    def handle(self, *args, **options):
        try:
            if options['accion'] == 'marcar-produccion':
                return self._marcar_produccion(options['base'])
        except proteccion.ErrorProteccion as error:
            raise CommandError('Operación rechazada. No se modificó nada.\n- ' + '\n- '.join(error.motivos))
        raise CommandError(f'Acción desconocida: {options["accion"]}')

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
