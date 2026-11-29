"""
Django settings for SOLTAT project.
Sistema de Optimización Logística y Turnos de Acopio Tabacalero.
"""

from pathlib import Path
import os
import tempfile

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
SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-soltat-acopio-tabacalero-2026-secret-key-production-ready'
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get('DJANGO_DEBUG', 'True') == 'True'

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
# Cambia DB_ENGINE=postgres en el archivo .env para conectar directamente con tu servidor PostgreSQL 18 (pgAdmin 4)
DB_ENGINE = os.environ.get('DB_ENGINE', 'sqlite').lower()

if DB_ENGINE in ('postgres', 'postgresql'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('POSTGRES_DB', 'soltat_db'),
            'USER': os.environ.get('POSTGRES_USER', 'postgres'),
            'PASSWORD': os.environ.get('POSTGRES_PASSWORD', ''),
            'HOST': os.environ.get('POSTGRES_HOST', 'localhost'),
            'PORT': os.environ.get('POSTGRES_PORT', '5432'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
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
    }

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



