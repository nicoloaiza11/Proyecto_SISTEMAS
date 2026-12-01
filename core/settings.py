"""
Django settings for SOLTAT project.
Sistema de Optimización Logística y Turnos de Acopio Tabacalero.
"""

from pathlib import Path
import os

from core.base_datos import configuracion_base_datos
from core.entorno import bases_demo_permitidas, configuracion_produccion, resolver_entorno

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Carga ligera de variables de entorno desde archivo .env local (sin dependencias externas)
ENV_FILE = BASE_DIR / '.env'
if ENV_FILE.exists():
    for raw_line in ENV_FILE.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if line and not line.startswith('#') and '=' in line:
            k, v = line.split('=', 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

# SECURITY WARNING: keep the secret key used in production secret!
# Vacía o sin definir = clave de desarrollo. En producción es obligatoria una propia (core/entorno.py).
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or \
    'django-insecure-soltat-acopio-tabacalero-2026-secret-key-production-ready'

# SECURITY WARNING: don't run with debug turned on in production!
# Vacío o sin definir = True (desarrollo, como siempre). En producción se fuerza False.
DEBUG = (os.environ.get('DJANGO_DEBUG') or 'True') == 'True'

ALLOWED_HOSTS = ['*']

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    # Aplicaciones de SOLTAT
    'accounts.apps.AccountsConfig',
    'turnos.apps.TurnosConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

# Database
# Por defecto SQLite (db.sqlite3). Para PostgreSQL: DB_ENGINE=postgres y las
# variables POSTGRES_* en el archivo .env (ver .env.example y core/base_datos.py).
DB_ENGINE = (os.environ.get('DB_ENGINE') or 'sqlite').strip().lower()
DATABASES = configuracion_base_datos(os.environ, BASE_DIR)

# Entorno: desarrollo | pruebas | demo | produccion (ver core/entorno.py).
# Sin la variable, con SQLite se asume desarrollo (como hasta ahora); con
# PostgreSQL queda indeterminado y seed_data se niega a ejecutarse.
SOLTAT_ENTORNO = resolver_entorno(os.environ, DB_ENGINE)
# Bases PostgreSQL autorizadas para cargar datos de demostración (separadas por coma).
SOLTAT_BASES_DEMO = bases_demo_permitidas(os.environ)

# Modelo de Usuario Personalizado
AUTH_USER_MODEL = 'accounts.Usuario'

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 6},
    },
]

# Redirecciones de autenticación
LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'login_redirect'
LOGOUT_REDIRECT_URL = 'login'

# Internationalization
LANGUAGE_CODE = 'es-ar'
TIME_ZONE = 'America/Argentina/Buenos_Aires'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# Dirección pública del sistema (para el código QR del comprobante)
# ---------------------------------------------------------------------------
# En producción: SOLTAT_URL_PUBLICA=https://dominio-del-sistema (solo el dominio,
# con https://). Si falta el esquema se asume https:// y si trae una ruta se usa
# solo el dominio. Si está vacía (desarrollo local), el QR usa la dirección con
# la que se abrió el comprobante. `python manage.py check` avisa si está mal.
SOLTAT_URL_PUBLICA = os.environ.get('SOLTAT_URL_PUBLICA', '').strip()

# ---------------------------------------------------------------------------
# WhatsApp Cloud API Oficial de Meta (Envío automático de notificaciones)
# ---------------------------------------------------------------------------
WHATSAPP_PHONE_NUMBER_ID = os.environ.get('WHATSAPP_PHONE_NUMBER_ID', '').strip()
WHATSAPP_ACCESS_TOKEN = os.environ.get('WHATSAPP_ACCESS_TOKEN', '').strip()
WHATSAPP_API_VERSION = os.environ.get('WHATSAPP_API_VERSION', 'v21.0').strip() or 'v21.0'
WHATSAPP_AUTO_SEND = os.environ.get('WHATSAPP_AUTO_SEND', 'True').lower() in ('true', '1', 'yes')
WHATSAPP_TIMEOUT = int(os.environ.get('WHATSAPP_TIMEOUT', '5') or 5)
# Plantilla opcional en Meta para enviar avisos sin que el destinatario inicie conversación
WHATSAPP_TEMPLATE_NAME = os.environ.get('WHATSAPP_TEMPLATE_NAME', '').strip()
WHATSAPP_TEMPLATE_LANG = os.environ.get('WHATSAPP_TEMPLATE_LANG', 'es_AR').strip() or 'es_AR'




# ---------------------------------------------------------------------------
# Producción: DEBUG, SECRET_KEY, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, cookies
# seguras y contraseñas fuertes son obligatorios (ver core/entorno.py). En los
# demás entornos no cambia nada.
# ---------------------------------------------------------------------------
if SOLTAT_ENTORNO == 'produccion':
    globals().update(configuracion_produccion(os.environ))
