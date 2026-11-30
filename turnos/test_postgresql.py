"""
Compatibilidad con PostgreSQL sin servidor: se compila el SQL con el backend de
PostgreSQL (sin abrir conexiones) y se simulan los errores de bloqueo de psycopg.
"""
import psycopg.errors
from django.db import OperationalError
from django.db.backends.postgresql.base import DatabaseWrapper
from django.test import SimpleTestCase

from accounts.models import EmpresaAcopio
from turnos import services
from turnos.models import Rampa, Turno


def postgres_sin_conexion():
    """Backend de PostgreSQL que compila consultas pero nunca se conecta."""
    pg = DatabaseWrapper({
        'ENGINE': 'django.db.backends.postgresql', 'NAME': 'sin_conexion', 'USER': '', 'PASSWORD': '',
        'HOST': '', 'PORT': '', 'OPTIONS': {}, 'TIME_ZONE': None, 'CONN_MAX_AGE': 0,
        'CONN_HEALTH_CHECKS': False, 'AUTOCOMMIT': True, 'ATOMIC_REQUESTS': False, 'TEST': {},
    }, alias='postgres_sin_conexion')

    def prohibido(*args, **kwargs):
        raise AssertionError('La prueba intentó conectarse a PostgreSQL')

    pg.ensure_connection = prohibido
    pg.connect = prohibido
    pg.get_autocommit = lambda: False   # como dentro de transaction.atomic()
    pg.__dict__['pg_version'] = 180000  # PostgreSQL 18
    return pg


def sql_postgres(queryset):
    sql, _ = queryset.query.get_compiler(connection=postgres_sin_conexion()).as_sql()
    return sql


class ConsultasConBloqueoEnPostgresTests(SimpleTestCase):

    def test_ingreso_bloquea_solo_la_fila_del_turno(self):
        sql = sql_postgres(services.turno_bloqueado_para_ingreso(1))
        # La relación ingreso_registrado_por puede ser nula: se une con LEFT OUTER JOIN...
        self.assertIn('LEFT OUTER JOIN', sql)
        # ...y por eso el bloqueo se limita a la tabla del turno (si no, PostgreSQL lo rechaza).
        self.assertTrue(sql.rstrip().endswith('FOR UPDATE OF "turnos_turno"'), sql)

    def test_la_consulta_anterior_era_incompatible(self):
        """Documenta el bloqueante: FOR UPDATE sin OF sobre un LEFT OUTER JOIN."""
        anterior = Turno.objects.select_for_update().select_related('ingreso_registrado_por').filter(pk=1)
        sql = sql_postgres(anterior)
        self.assertIn('LEFT OUTER JOIN', sql)
        self.assertTrue(sql.rstrip().endswith('FOR UPDATE'), sql)

    def test_los_demas_bloqueos_no_usan_joins_opcionales(self):
        """Empresa (herencia: INNER JOIN) y rampas: FOR UPDATE es válido en PostgreSQL."""
        for qs in (EmpresaAcopio.objects.select_for_update().filter(pk=1),
                   Rampa.objects.select_for_update().all(),
                   Turno.objects.select_for_update().filter(pk=1)):
            with self.subTest(modelo=qs.model.__name__):
                sql = sql_postgres(qs)
                self.assertNotIn('LEFT OUTER JOIN', sql)
                self.assertIn('FOR UPDATE', sql)


def error_de_django(causa):
    """OperationalError de Django tal como lo genera al envolver un error del driver."""
    try:
        try:
            raise causa
        except Exception as original:
            raise OperationalError(str(original)) from original
    except OperationalError as envuelto:
        return envuelto


class BloqueosPostgresTests(SimpleTestCase):

    def test_reconoce_los_bloqueos_de_postgres_por_sqlstate(self):
        for clase in (psycopg.errors.DeadlockDetected, psycopg.errors.LockNotAvailable,
                      psycopg.errors.SerializationFailure):
            with self.subTest(error=clase.__name__):
                # Mensaje genérico: lo reconoce por el código, no por el texto.
                self.assertTrue(services._es_bloqueo(error_de_django(clase('error de concurrencia'))))

    def test_reconoce_los_mensajes_de_bloqueo(self):
        for mensaje in ('database is locked', 'database table is locked',
                        'deadlock detected', 'canceling statement due to lock timeout',
                        'could not obtain lock on row in relation "turnos_turno"',
                        'could not serialize access due to concurrent update'):
            with self.subTest(mensaje=mensaje):
                self.assertTrue(services._es_bloqueo(OperationalError(mensaje)))

    def test_otros_errores_no_se_confunden_con_bloqueos(self):
        for error in (error_de_django(psycopg.errors.UndefinedTable('relation "x" does not exist')),
                      error_de_django(psycopg.errors.AdminShutdown('terminating connection')),
                      OperationalError('connection failed: server closed the connection')):
            with self.subTest(error=str(error)):
                self.assertFalse(services._es_bloqueo(error))

    def test_sin_bloqueos_convierte_el_deadlock_en_aviso(self):
        @services.sin_bloqueos
        def reserva():
            raise error_de_django(psycopg.errors.DeadlockDetected('deadlock detected'))

        with self.assertLogs('turnos.services', 'WARNING'), self.assertRaises(services.AgendaOcupadaError) as ctx:
            reserva()
        self.assertIn('Intente nuevamente', str(ctx.exception))

    def test_sin_bloqueos_no_oculta_otros_errores(self):
        @services.sin_bloqueos
        def reserva():
            raise error_de_django(psycopg.errors.AdminShutdown('terminating connection'))

        with self.assertRaises(OperationalError):
            reserva()
