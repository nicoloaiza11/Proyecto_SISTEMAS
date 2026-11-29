"""
Código QR del comprobante para registrar el ingreso a playa.

El QR contiene solo una dirección con el token aleatorio del turno
(Turno.token_qr): no lleva el código del turno ni datos del productor. Esa
dirección abre la pantalla de verificación del operador, que exige iniciar
sesión como operador; escanearla no registra nada por sí sola.
"""
import logging
from urllib.parse import urlsplit

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.urls import reverse

logger = logging.getLogger(__name__)

# Lector de QR para la pantalla del operador (html5-qrcode). Se carga desde el
# CDN con verificación de integridad (SRI): si el archivo del CDN cambiara, el
# navegador no lo ejecuta. Si el CDN no responde (redes que lo bloquean), se
# usa la copia local static/vendor/html5-qrcode.min.js, si existe.
LECTOR_QR_VERSION = '2.3.8'
LECTOR_QR_CDN = f'https://cdn.jsdelivr.net/npm/html5-qrcode@{LECTOR_QR_VERSION}/html5-qrcode.min.js'
LECTOR_QR_INTEGRIDAD = 'sha384-c9d8RFSL+u3exBOJ4Yp3HUJXS4znl9f+z66d1y54ig+ea249SpqR+w1wyvXz/lk+'
LECTOR_QR_LOCAL = 'vendor/html5-qrcode.min.js'


def libreria_lector() -> dict:
    """Datos para cargar html5-qrcode en la pantalla de escaneo."""
    return {
        'cdn': LECTOR_QR_CDN,
        'integridad': LECTOR_QR_INTEGRIDAD,
        'local': static(LECTOR_QR_LOCAL) if finders.find(LECTOR_QR_LOCAL) else '',
    }


def normalizar_url_publica(valor: str) -> str:
    """
    Deja SOLTAT_URL_PUBLICA como 'esquema://dominio[:puerto]':
    - sin barra final;
    - si falta el esquema, asume https:// (ej. 'soltat.com.ar');
    - descarta cualquier ruta, porque reverse() ya agrega el prefijo de la
      aplicación (evita rutas duplicadas como /soltat/soltat/operador/...).
    Devuelve '' si el valor está vacío o no tiene un dominio válido.
    """
    valor = (valor or '').strip()
    if not valor:
        return ''
    if '://' not in valor:
        valor = 'https://' + valor.lstrip('/')
    partes = urlsplit(valor)
    if partes.scheme not in ('http', 'https') or not partes.netloc:
        return ''
    return f'{partes.scheme}://{partes.netloc}'


def url_publica_base(request=None) -> str:
    """
    Dirección base del sistema para armar el enlace del QR. En producción se
    configura con SOLTAT_URL_PUBLICA (ej. https://soltat.com.ar) para que el QR
    no dependa de la dirección desde la que se abrió el comprobante (por
    ejemplo localhost). Si no está configurada (desarrollo local), se usa la
    dirección de la petición.
    """
    base = normalizar_url_publica(getattr(settings, 'SOLTAT_URL_PUBLICA', ''))
    if base:
        return base
    if getattr(settings, 'SOLTAT_URL_PUBLICA', ''):
        logger.warning('SOLTAT_URL_PUBLICA no es una dirección válida: %r', settings.SOLTAT_URL_PUBLICA)
    if request is not None:
        return request.build_absolute_uri('/').rstrip('/')
    return ''


def url_verificacion(turno, request=None) -> str:
    """Enlace que va dentro del QR: pantalla de verificación del ingreso."""
    return url_publica_base(request) + reverse('turnos:verificar_ingreso', args=[turno.token_qr])


def qr_svg(contenido: str) -> str:
    """Devuelve el QR como SVG (texto), listo para incrustar en la página e imprimir."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(contenido)
    qr.make(fit=True)
    imagen = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    svg = imagen.to_string(encoding='unicode')
    # Tamaño adaptable al recuadro que lo contiene.
    return svg.replace('<svg ', '<svg role="img" aria-label="Código QR del turno" class="qr-svg" ', 1)
