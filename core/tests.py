"""Pruebas de la configuración de la base de datos (core/base_datos.py). No abren conexiones."""
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from core.base_datos import configuracion_base_datos

BASE = Path('/proyecto')


def config(**entorno):
    return configuracion_base_datos(entorno, BASE)['default']


class ConfiguracionBaseDatosTests(SimpleTestCase):

    def test_por_defecto_usa_sqlite_como_antes(self):
        db = config()
        self.assertEqual(db['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(db['NAME'], BASE / 'db.sqlite3')
        self.assertEqual(db['OPTIONS'], {'transaction_mode': 'IMMEDIATE', 'timeout': 20})
        self.assertTrue(db['TEST']['NAME'].endswith('soltat_test.sqlite3'))

    def test_sqlite_explicito_y_variables_postgres_ignoradas(self):
        db = config(DB_ENGINE='sqlite', POSTGRES_DB='otra', POSTGRES_HOST='servidor')
        self.assertEqual(db['ENGINE'], 'django.db.backends.sqlite3')

    def test_postgres_con_variables_oficiales(self):
        db = config(
            DB_ENGINE='postgres', POSTGRES_DB='soltat', POSTGRES_USER='soltat_app',
            POSTGRES_PASSWORD='secreta', POSTGRES_HOST='db.servidor.local', POSTGRES_PORT='5433',
        )
        self.assertEqual(db['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(
            (db['NAME'], db['USER'], db['PASSWORD'], db['HOST'], db['PORT']),
            ('soltat', 'soltat_app', 'secreta', 'db.servidor.local', '5433'),
        )
        self.assertEqual(db['TEST']['NAME'], 'test_soltat')

    def test_acepta_postgresql_y_mayusculas(self):
        self.assertEqual(config(DB_ENGINE=' PostgreSQL ')['ENGINE'], 'django.db.backends.postgresql')

    def test_nombres_anteriores_db_siguen_funcionando(self):
        db = config(DB_ENGINE='postgres', DB_NAME='vieja', DB_USER='u', DB_PASSWORD='p',
                    DB_HOST='h', DB_PORT='6000')
        self.assertEqual((db['NAME'], db['USER'], db['PASSWORD'], db['HOST'], db['PORT']),
                         ('vieja', 'u', 'p', 'h', '6000'))

    def test_postgres_tiene_prioridad_sobre_db(self):
        db = config(DB_ENGINE='postgres', POSTGRES_DB='nueva', DB_NAME='vieja',
                    POSTGRES_HOST='', DB_HOST='respaldo')
        self.assertEqual(db['NAME'], 'nueva')
        self.assertEqual(db['HOST'], 'respaldo')  # POSTGRES_HOST vacío: usa el nombre anterior

    def test_valores_por_defecto_de_postgres(self):
        db = config(DB_ENGINE='postgres')
        self.assertEqual((db['NAME'], db['USER'], db['PASSWORD'], db['HOST'], db['PORT']),
                         ('soltat_db', 'postgres', '', 'localhost', '5432'))
        self.assertEqual(db['CONN_MAX_AGE'], 60)
        self.assertTrue(db['CONN_HEALTH_CHECKS'])
        self.assertEqual(db['OPTIONS'], {
            'sslmode': 'prefer', 'connect_timeout': 10, 'options': '-c lock_timeout=20000',
        })

    def test_opciones_de_servidor_centralizado(self):
        db = config(DB_ENGINE='postgres', POSTGRES_SSLMODE='REQUIRE', POSTGRES_CONNECT_TIMEOUT='5',
                    POSTGRES_CONN_MAX_AGE='0', POSTGRES_LOCK_TIMEOUT_MS='0', POSTGRES_TEST_DB='prueba_soltat')
        self.assertEqual(db['OPTIONS'], {'sslmode': 'require', 'connect_timeout': 5})
        self.assertEqual(db['CONN_MAX_AGE'], 0)
        self.assertEqual(db['TEST']['NAME'], 'prueba_soltat')

    def test_valores_invalidos_dan_error_claro(self):
        casos = [
            {'DB_ENGINE': 'mysql'},
            {'DB_ENGINE': 'postgres', 'POSTGRES_SSLMODE': 'siempre'},
            {'DB_ENGINE': 'postgres', 'POSTGRES_CONNECT_TIMEOUT': 'diez'},
            {'DB_ENGINE': 'postgres', 'POSTGRES_CONN_MAX_AGE': '-1'},
        ]
        for entorno in casos:
            with self.subTest(entorno=entorno), self.assertRaises(ImproperlyConfigured):
                config(**entorno)

    def test_la_base_de_tests_no_puede_ser_la_base_real(self):
        """Si coincidieran, los tests borrarían la base real y se la trataría como base de test."""
        for entorno in ({'POSTGRES_DB': 'soltat', 'POSTGRES_TEST_DB': 'soltat'},
                        {'POSTGRES_DB': 'soltat', 'POSTGRES_TEST_DB': ' soltat '},
                        {'DB_NAME': 'vieja', 'POSTGRES_TEST_DB': 'vieja'}):
            with self.subTest(entorno=entorno), self.assertRaisesMessage(ImproperlyConfigured, 'POSTGRES_TEST_DB'):
                config(DB_ENGINE='postgres', **entorno)
        self.assertEqual(config(DB_ENGINE='postgres', POSTGRES_DB='soltat', POSTGRES_TEST_DB='')['TEST']['NAME'],
                         'test_soltat')

    def test_env_example_usa_los_mismos_nombres_que_el_codigo(self):
        ejemplo = (Path(__file__).resolve().parent.parent / '.env.example').read_text(encoding='utf-8')
        claves = {linea.split('=', 1)[0].strip() for linea in ejemplo.splitlines()
                  if '=' in linea and not linea.lstrip().startswith('#')}
        for nombre in ('DB_ENGINE', 'POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD',
                       'POSTGRES_HOST', 'POSTGRES_PORT', 'POSTGRES_SSLMODE'):
            self.assertIn(nombre, claves)
        self.assertFalse(claves & {'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_HOST', 'DB_PORT'},
                         'El ejemplo no debe usar los nombres anteriores')
        # Con el ejemplo tal cual, el proyecto sigue en SQLite.
        entorno = {k: '' for k in claves}
        entorno['DB_ENGINE'] = 'sqlite'
        self.assertEqual(config(**entorno)['ENGINE'], 'django.db.backends.sqlite3')


class ConfiguracionProduccionTests(SimpleTestCase):
    """SOLTAT_ENTORNO=produccion: DEBUG, SECRET_KEY, hosts, CSRF y contraseñas obligatorios."""

    CORRECTA = {
        'DJANGO_SECRET_KEY': 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0u1V2w3X4y5Z6',
        'DJANGO_ALLOWED_HOSTS': 'soltat.prueba.test, www.soltat.prueba.test',
        'DJANGO_CSRF_TRUSTED_ORIGINS': 'https://soltat.prueba.test',
    }

    def test_configuracion_completa(self):
        from core.entorno import configuracion_produccion
        valores = configuracion_produccion(self.CORRECTA)
        self.assertFalse(valores['DEBUG'])
        self.assertEqual(valores['ALLOWED_HOSTS'], ['soltat.prueba.test', 'www.soltat.prueba.test'])
        self.assertEqual(valores['CSRF_TRUSTED_ORIGINS'], ['https://soltat.prueba.test'])
        self.assertTrue(valores['SESSION_COOKIE_SECURE'] and valores['CSRF_COOKIE_SECURE'])
        minimo = [v for v in valores['AUTH_PASSWORD_VALIDATORS'] if v['NAME'].endswith('MinimumLengthValidator')]
        self.assertEqual(minimo[0]['OPTIONS']['min_length'], 10)
        self.assertNotIn('SECURE_PROXY_SSL_HEADER', valores)
        con_proxy = configuracion_produccion({**self.CORRECTA, 'DJANGO_DETRAS_DE_PROXY_HTTPS': 'True'})
        self.assertEqual(con_proxy['SECURE_PROXY_SSL_HEADER'], ('HTTP_X_FORWARDED_PROTO', 'https'))

    def test_configuraciones_inseguras_no_arrancan(self):
        from core.entorno import CLAVE_POR_DEFECTO, configuracion_produccion
        casos = {
            'sin nada': ({}, ['DJANGO_SECRET_KEY', 'DJANGO_ALLOWED_HOSTS', 'DJANGO_CSRF_TRUSTED_ORIGINS']),
            'debug activo': ({'DJANGO_DEBUG': 'True'}, ['DJANGO_DEBUG']),
            'clave por defecto': ({'DJANGO_SECRET_KEY': CLAVE_POR_DEFECTO}, ['DJANGO_SECRET_KEY']),
            'clave corta': ({'DJANGO_SECRET_KEY': 'corta'}, ['DJANGO_SECRET_KEY']),
            'hosts con asterisco': ({'DJANGO_ALLOWED_HOSTS': '*'}, ['DJANGO_ALLOWED_HOSTS']),
            'origen sin https': ({'DJANGO_CSRF_TRUSTED_ORIGINS': 'http://soltat.prueba.test'}, ['https://']),
        }
        for nombre, (cambios, esperados) in casos.items():
            with self.subTest(caso=nombre):
                entorno = {} if nombre == 'sin nada' else {**self.CORRECTA, **cambios}
                with self.assertRaises(ImproperlyConfigured) as ctx:
                    configuracion_produccion(entorno)
                for texto in esperados:
                    self.assertIn(texto, str(ctx.exception))

    def test_desarrollo_no_cambia(self):
        from django.conf import settings
        # SQLite sin variable -> desarrollo; PostgreSQL sin variable -> indeterminado. Nunca producción.
        self.assertIn(settings.SOLTAT_ENTORNO, ('desarrollo', 'indeterminado'))
        self.assertIn('*', settings.ALLOWED_HOSTS)  # el runner de tests agrega 'testserver'
        self.assertFalse(getattr(settings, 'SESSION_COOKIE_SECURE', False))
