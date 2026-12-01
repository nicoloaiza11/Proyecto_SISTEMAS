"""
Entorno de ejecución de SOLTAT (variable SOLTAT_ENTORNO).

    desarrollo | pruebas | demo | produccion

Si la variable no está definida:
    - con SQLite (el caso de siempre, sin archivo .env) se asume 'desarrollo';
    - con PostgreSQL el entorno queda 'indeterminado': nunca se asume nada y
      seed_data se niega a ejecutarse (manage.py check lo avisa).

El entorno es solo una de las protecciones: una base marcada como producción
(turnos.MarcaBase) nunca ejecuta seed_data, aunque el entorno esté mal configurado.
"""
from django.core.exceptions import ImproperlyConfigured

DESARROLLO = 'desarrollo'
PRUEBAS = 'pruebas'
DEMO = 'demo'
PRODUCCION = 'produccion'
INDETERMINADO = 'indeterminado'

ENTORNOS = (DESARROLLO, PRUEBAS, DEMO, PRODUCCION)
ENTORNOS_CON_DATOS_DEMO = (DESARROLLO, PRUEBAS, DEMO)


def resolver_entorno(entorno, motor):
    """Devuelve el entorno a partir de las variables de entorno y del motor ('sqlite' o 'postgres')."""
    valor = (entorno.get('SOLTAT_ENTORNO') or '').strip().lower()
    if not valor:
        return DESARROLLO if motor in ('sqlite', 'sqlite3') else INDETERMINADO
    if valor not in ENTORNOS:
        raise ImproperlyConfigured(
            f'SOLTAT_ENTORNO={valor!r} no es válido. Use uno de: {", ".join(ENTORNOS)}.'
        )
    return valor


def bases_demo_permitidas(entorno):
    """Nombres de bases PostgreSQL autorizadas para datos de demostración (SOLTAT_BASES_DEMO, separadas por coma)."""
    texto = entorno.get('SOLTAT_BASES_DEMO') or ''
    return tuple(nombre.strip() for nombre in texto.split(',') if nombre.strip())


# ---------------------------------------------------------------------------
# Configuración obligatoria de producción (SOLTAT_ENTORNO=produccion)
# ---------------------------------------------------------------------------
# Clave que trae settings.py por defecto: nunca sirve para producción.
CLAVE_POR_DEFECTO = 'django-insecure-soltat-acopio-tabacalero-2026-secret-key-production-ready'

# Reglas de contraseña de producción (también las usa inicializar_soltat admin).
VALIDADORES_PRODUCCION = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


def _lista(texto):
    return [parte.strip() for parte in (texto or '').split(',') if parte.strip()]


def configuracion_produccion(entorno):
    """
    Valores de settings obligatorios en producción. Si falta algo, el sistema
    no arranca (ImproperlyConfigured con TODOS los problemas).
    """
    errores = []
    debug = (entorno.get('DJANGO_DEBUG') or '').strip()
    if debug and debug != 'False':
        errores.append('DJANGO_DEBUG debe ser False (o no definirse) en producción.')
    clave = (entorno.get('DJANGO_SECRET_KEY') or '').strip()
    if (not clave or clave == CLAVE_POR_DEFECTO or clave.startswith('django-insecure')
            or len(clave) < 50 or len(set(clave)) < 5):
        errores.append('DJANGO_SECRET_KEY debe ser una clave propia y aleatoria de al menos 50 caracteres.')
    hosts = _lista(entorno.get('DJANGO_ALLOWED_HOSTS'))
    if not hosts or '*' in hosts:
        errores.append('DJANGO_ALLOWED_HOSTS debe listar los dominios del sistema (sin "*"), separados por coma.')
    origenes = _lista(entorno.get('DJANGO_CSRF_TRUSTED_ORIGINS'))
    if not origenes:
        errores.append('DJANGO_CSRF_TRUSTED_ORIGINS debe listar las direcciones https:// del sistema, separadas por coma.')
    errores += [f'DJANGO_CSRF_TRUSTED_ORIGINS: {o!r} debe empezar con https://.' for o in origenes
                if not o.startswith('https://')]
    if errores:
        raise ImproperlyConfigured('Configuración de producción incompleta:\n- ' + '\n- '.join(errores))
    valores = {
        'DEBUG': False,
        'SECRET_KEY': clave,
        'ALLOWED_HOSTS': hosts,
        'CSRF_TRUSTED_ORIGINS': origenes,
        'SESSION_COOKIE_SECURE': True,
        'CSRF_COOKIE_SECURE': True,
        'SESSION_COOKIE_HTTPONLY': True,
        'AUTH_PASSWORD_VALIDATORS': VALIDADORES_PRODUCCION,
    }
    # Detrás de un proxy que termina HTTPS (nginx, Render, etc.).
    if (entorno.get('DJANGO_DETRAS_DE_PROXY_HTTPS') or '').strip() == 'True':
        valores['SECURE_PROXY_SSL_HEADER'] = ('HTTP_X_FORWARDED_PROTO', 'https')
    return valores
