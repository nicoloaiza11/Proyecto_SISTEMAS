"""
Controles de configuración de SOLTAT (se ven con `python manage.py check`
y al iniciar el servidor). Avisan si SOLTAT_URL_PUBLICA, la dirección que va
dentro del código QR del comprobante, está mal configurada para producción.
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Warning, register

AYUDA = ('Configure SOLTAT_URL_PUBLICA en el .env con el dominio público del sistema, '
         'con https:// y sin ruta ni barra final. Ej.: SOLTAT_URL_PUBLICA=https://soltat.com.ar')


@register()
def revisar_url_publica(app_configs, **kwargs):
    valor = (getattr(settings, 'SOLTAT_URL_PUBLICA', '') or '').strip()
    avisos = []
    if valor:
        con_esquema = valor if '://' in valor else 'https://' + valor.lstrip('/')
        partes = urlsplit(con_esquema)
        if partes.scheme not in ('http', 'https') or not partes.netloc:
            avisos.append(Warning(
                f'SOLTAT_URL_PUBLICA no es una dirección válida ({valor!r}); el QR usará la dirección de cada petición.',
                hint=AYUDA, id='soltat.W001',
            ))
            return avisos
        if '://' not in valor:
            avisos.append(Warning(
                f'SOLTAT_URL_PUBLICA no indica el esquema ({valor!r}); se asume https://.',
                hint=AYUDA, id='soltat.W002',
            ))
        if partes.path.strip('/') or partes.query or partes.fragment:
            avisos.append(Warning(
                f'SOLTAT_URL_PUBLICA incluye una ruta ({valor!r}); se usa solo el dominio para no duplicar rutas.',
                hint=AYUDA, id='soltat.W003',
            ))
        if not settings.DEBUG and partes.scheme != 'https':
            avisos.append(Warning(
                'SOLTAT_URL_PUBLICA no usa https://: la cámara del celular no puede leer el QR desde un sitio sin HTTPS.',
                hint=AYUDA, id='soltat.W004',
            ))
    elif not settings.DEBUG:
        avisos.append(Warning(
            'SOLTAT_URL_PUBLICA no está configurada: los QR usarán la dirección con la que se abra cada comprobante.',
            hint=AYUDA, id='soltat.W005',
        ))
    return avisos


@register()
def revisar_entorno(app_configs, **kwargs):
    """Avisa si con PostgreSQL no se definió SOLTAT_ENTORNO (nunca se asume uno)."""
    if getattr(settings, 'SOLTAT_ENTORNO', None) == 'indeterminado':
        return [Warning(
            'SOLTAT_ENTORNO no está definido y la base es PostgreSQL: el entorno es indeterminado '
            'y seed_data no se ejecutará.',
            hint='Defina SOLTAT_ENTORNO en el .env: produccion, pruebas, demo o desarrollo.',
            id='soltat.W006',
        )]
    return []
