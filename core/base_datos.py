"""
Configuración de la base de datos de SOLTAT a partir de variables de entorno.

Motor (DB_ENGINE):
    sqlite (por defecto)      -> db.sqlite3 en la carpeta del proyecto.
    postgres / postgresql     -> servidor PostgreSQL con las variables POSTGRES_*.

Variables de PostgreSQL (nombres oficiales, los mismos que usa la imagen
oficial de PostgreSQL):
    POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD, POSTGRES_HOST, POSTGRES_PORT

Opcionales:
    POSTGRES_SSLMODE          disable | allow | prefer (defecto) | require | verify-ca | verify-full
    POSTGRES_CONNECT_TIMEOUT  segundos para conectar (defecto 10)
    POSTGRES_CONN_MAX_AGE     segundos que se reutiliza una conexión (defecto 60; 0 = una por pedido)
    POSTGRES_LOCK_TIMEOUT_MS  espera máxima por un bloqueo de filas, en ms (defecto 20000,
                              igual que el timeout de SQLite; 0 = sin límite)
    POSTGRES_TEST_DB          nombre de la base que crean los tests (defecto test_<POSTGRES_DB>)

Compatibilidad: si falta una variable POSTGRES_*, se usa la versión anterior
DB_NAME / DB_USER / DB_PASSWORD / DB_HOST / DB_PORT. POSTGRES_* tiene prioridad.

Este módulo no abre ninguna conexión: solo arma el diccionario DATABASES.
"""
import os
import tempfile

from django.core.exceptions import ImproperlyConfigured

MOTORES_SQLITE = ('sqlite', 'sqlite3')
MOTORES_POSTGRES = ('postgres', 'postgresql')

# Nombre oficial -> nombre anterior (solo como respaldo)
NOMBRES_ANTERIORES = {
    'POSTGRES_DB': 'DB_NAME',
    'POSTGRES_USER': 'DB_USER',
    'POSTGRES_PASSWORD': 'DB_PASSWORD',
    'POSTGRES_HOST': 'DB_HOST',
    'POSTGRES_PORT': 'DB_PORT',
}

SSLMODES = ('disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full')


def _valor(entorno, nombre, defecto=''):
    """Valor de POSTGRES_* o, si falta o está vacío, de su nombre anterior DB_*."""
    valor = (entorno.get(nombre) or '').strip()
    if not valor and nombre in NOMBRES_ANTERIORES:
        valor = (entorno.get(NOMBRES_ANTERIORES[nombre]) or '').strip()
    return valor or defecto


def _entero(entorno, nombre, defecto):
    texto = (entorno.get(nombre) or '').strip()
    if not texto:
        return defecto
    try:
        numero = int(texto)
    except ValueError:
        raise ImproperlyConfigured(f'{nombre} debe ser un número entero (valor recibido: {texto!r}).')
    if numero < 0:
        raise ImproperlyConfigured(f'{nombre} no puede ser negativo (valor recibido: {numero}).')
    return numero


def configuracion_sqlite(base_dir):
    return {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': base_dir / 'db.sqlite3',
        'OPTIONS': {
            # Cada transacción toma el bloqueo de escritura al empezar: las
            # reservas simultáneas se atienden de a una (sin superar la
            # capacidad diaria) y esperan hasta 20 s en vez de fallar.
            'transaction_mode': 'IMMEDIATE',
            'timeout': 20,
        },
        # Los tests usan una base en archivo (no en memoria) para poder
        # probar reservas simultáneas desde varios hilos.
        'TEST': {'NAME': os.path.join(tempfile.gettempdir(), 'soltat_test.sqlite3')},
    }


def configuracion_postgres(entorno):
    nombre = _valor(entorno, 'POSTGRES_DB', 'soltat_db')
    sslmode = (entorno.get('POSTGRES_SSLMODE') or 'prefer').strip().lower()
    if sslmode not in SSLMODES:
        raise ImproperlyConfigured(
            f'POSTGRES_SSLMODE={sslmode!r} no es válido. Use uno de: {", ".join(SSLMODES)}.'
        )
    opciones = {
        'sslmode': sslmode,
        'connect_timeout': _entero(entorno, 'POSTGRES_CONNECT_TIMEOUT', 10),
    }
    nombre_test = (entorno.get('POSTGRES_TEST_DB') or '').strip() or f'test_{nombre}'
    if nombre_test == nombre:
        # Los tests crean y BORRAN su base: nunca puede ser la base real. Además,
        # turnos.proteccion_datos trata la base de test como permitida para datos demo.
        raise ImproperlyConfigured(
            f'POSTGRES_TEST_DB no puede ser igual a POSTGRES_DB ({nombre!r}): '
            'los tests crean y borran esa base. Use otro nombre (por defecto test_<POSTGRES_DB>).'
        )
    lock_timeout = _entero(entorno, 'POSTGRES_LOCK_TIMEOUT_MS', 20_000)
    if lock_timeout:
        # Pasado este tiempo PostgreSQL corta la espera con el error 55P03
        # (lock_not_available), que turnos.services convierte en un aviso.
        opciones['options'] = f'-c lock_timeout={lock_timeout}'
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': nombre,
        'USER': _valor(entorno, 'POSTGRES_USER', 'postgres'),
        'PASSWORD': _valor(entorno, 'POSTGRES_PASSWORD', ''),
        'HOST': _valor(entorno, 'POSTGRES_HOST', 'localhost'),
        'PORT': _valor(entorno, 'POSTGRES_PORT', '5432'),
        'CONN_MAX_AGE': _entero(entorno, 'POSTGRES_CONN_MAX_AGE', 60),
        # Con conexiones reutilizadas, verifica que sigan vivas antes de usarlas.
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': opciones,
        'TEST': {'NAME': nombre_test},
    }


def configuracion_base_datos(entorno, base_dir):
    """Devuelve el diccionario DATABASES según DB_ENGINE (por defecto, SQLite)."""
    motor = (entorno.get('DB_ENGINE') or 'sqlite').strip().lower()
    if motor in MOTORES_SQLITE:
        return {'default': configuracion_sqlite(base_dir)}
    if motor in MOTORES_POSTGRES:
        return {'default': configuracion_postgres(entorno)}
    raise ImproperlyConfigured(
        f'DB_ENGINE={motor!r} no es válido. Use "sqlite" (por defecto) o "postgres".'
    )
