"""
Avisos por WhatsApp:
1. Envío automático mediante WhatsApp Cloud API Oficial de Meta (Graph API),
   registrado, gratuito (capa de desarrollo/pruebas de Meta) y seguro (HTTPS + Bearer Token).
2. Enlace de respaldo wa.me para apertura directa en WhatsApp Web / App.
"""
import json
import logging
import os
import re
from urllib import request as urllib_request
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from django.conf import settings

logger = logging.getLogger(__name__)

# Números oficiales configurados para la simulación por rol en SOLTAT
NUMEROS_PRODUCTORES = (
    '+54 9 3885 31-3935',
    '+54 9 3887 55-7021',
)
NUMERO_RECORREDOR = '+54 9 3883 10-1134'
NUMERO_EMPRESA = '+54 9 3885 72-5204'


def normalizar_telefono(telefono: str) -> str:
    """Deja solo los dígitos (formato internacional E.164 sin '+')."""
    return re.sub(r'\D', '', telefono or '')


def _variantes_telefono_argentina(telefono_norm: str) -> list[str]:
    """
    Devuelve las variantes posibles para números móviles de Argentina en Meta Cloud API.
    En Meta for Developers, según cómo se haya registrado el número en la lista de pruebas,
    la plataforma puede esperarlo con el prefijo móvil '549...' (13 dígitos) o sin el 9 ('54...').
    """
    if not telefono_norm:
        return []
    variantes = [telefono_norm]
    if telefono_norm.startswith('549') and len(telefono_norm) == 13:
        variantes.append('54' + telefono_norm[3:])
    elif telefono_norm.startswith('54') and not telefono_norm.startswith('549') and len(telefono_norm) == 12:
        variantes.append('549' + telefono_norm[2:])
    return variantes


def _leer_env_local() -> dict:
    """Lee el archivo .env en caliente para tomar cambios de token sin reiniciar el servidor."""
    valores = {}
    try:
        env_path = settings.BASE_DIR / '.env'
        if env_path.exists():
            for raw_line in env_path.read_text(encoding='utf-8').splitlines():
                line = raw_line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    valores[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return valores


def _obtener_credenciales() -> tuple[str, str, str, bool, int]:
    """Obtiene las credenciales de Meta WhatsApp Cloud API desde settings, entorno o .env en caliente."""
    env_local = _leer_env_local()
    phone_id = (
        getattr(settings, 'WHATSAPP_PHONE_NUMBER_ID', '')
        or os.environ.get('WHATSAPP_PHONE_NUMBER_ID', '')
        or env_local.get('WHATSAPP_PHONE_NUMBER_ID', '')
    ).strip()
    token = (
        getattr(settings, 'WHATSAPP_ACCESS_TOKEN', '')
        or os.environ.get('WHATSAPP_ACCESS_TOKEN', '')
        or env_local.get('WHATSAPP_ACCESS_TOKEN', '')
    ).strip()
    version = (
        getattr(settings, 'WHATSAPP_API_VERSION', '')
        or os.environ.get('WHATSAPP_API_VERSION', '')
        or env_local.get('WHATSAPP_API_VERSION', 'v21.0')
    ).strip() or 'v21.0'
    auto_send = getattr(settings, 'WHATSAPP_AUTO_SEND', True)
    timeout = int(getattr(settings, 'WHATSAPP_TIMEOUT', 5) or 5)
    return phone_id, token, version, auto_send, timeout


def api_configurada() -> bool:
    """Devuelve True si WHATSAPP_PHONE_NUMBER_ID y WHATSAPP_ACCESS_TOKEN están configurados."""
    phone_id, token, _, auto_send, _ = _obtener_credenciales()
    return bool(auto_send and phone_id and token)


def _construir_payloads(destino: str, mensaje: str) -> list[dict]:
    """
    Construye el payload oficial de Meta WhatsApp Cloud API con el mensaje
    100% personalizado de SOLTAT.
    """
    env_local = _leer_env_local()
    tpl_name = (
        getattr(settings, 'WHATSAPP_TEMPLATE_NAME', '')
        or os.environ.get('WHATSAPP_TEMPLATE_NAME', '')
        or env_local.get('WHATSAPP_TEMPLATE_NAME', '')
    ).strip()
    tpl_lang = (
        getattr(settings, 'WHATSAPP_TEMPLATE_LANG', '')
        or os.environ.get('WHATSAPP_TEMPLATE_LANG', '')
        or env_local.get('WHATSAPP_TEMPLATE_LANG', 'es_AR')
    ).strip() or 'es_AR'

    payload_texto = {
        'messaging_product': 'whatsapp',
        'recipient_type': 'individual',
        'to': destino,
        'type': 'text',
        'text': {'preview_url': False, 'body': mensaje},
    }

    if not tpl_name:
        return [payload_texto]

    return [
        {
            'messaging_product': 'whatsapp',
            'to': destino,
            'type': 'template',
            'template': {
                'name': tpl_name,
                'language': {'code': tpl_lang},
                'components': [
                    {
                        'type': 'body',
                        'parameters': [{'type': 'text', 'text': mensaje}],
                    }
                ],
            },
        },
        payload_texto,
    ]


def enviar_whatsapp_api(telefono: str, mensaje: str) -> dict:
    """
    Envía un mensaje automático a través de WhatsApp Cloud API Oficial de Meta.
    Endpoint: POST https://graph.facebook.com/{version}/{phone_number_id}/messages

    Nunca lanza excepciones no controladas para no interrumpir la operación del sistema.
    """
    telefono_norm = normalizar_telefono(telefono)
    if not telefono_norm:
        return {
            'enviado': False,
            'estado': 'sin_telefono',
            'detalle': 'El destinatario no tiene número de teléfono registrado.',
            'message_id': None,
            'telefono_destino': None,
        }

    phone_id, token, version, auto_send, timeout = _obtener_credenciales()
    if not auto_send or not phone_id or not token:
        return {
            'enviado': False,
            'estado': 'no_configurado',
            'detalle': (
                'Pendiente de configurar credenciales de Meta Cloud API '
                '(WHATSAPP_PHONE_NUMBER_ID y WHATSAPP_ACCESS_TOKEN en .env).'
            ),
            'message_id': None,
            'telefono_destino': telefono_norm,
        }

    url = f'https://graph.facebook.com/{version}/{phone_id}/messages'
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }

    variantes = _variantes_telefono_argentina(telefono_norm)
    ultimo_error = ''

    for idx, destino in enumerate(variantes):
        payloads = _construir_payloads(destino, mensaje)
        cambiar_variante = False

        for p_idx, payload in enumerate(payloads):
            data_bytes = json.dumps(payload).encode('utf-8')
            req = urllib_request.Request(url, data=data_bytes, headers=headers, method='POST')

            try:
                with urllib_request.urlopen(req, timeout=timeout) as resp:
                    resp_body = resp.read().decode('utf-8', errors='replace')
                    resp_data = json.loads(resp_body) if resp_body else {}
                    messages_list = resp_data.get('messages') or []
                    msg_id = messages_list[0].get('id') if messages_list else None
                    logger.info('WhatsApp Cloud API: mensaje enviado a %s (id=%s)', destino, msg_id)
                    return {
                        'enviado': True,
                        'estado': 'enviado',
                        'detalle': 'Enviado automáticamente vía WhatsApp Cloud API (Meta).',
                        'message_id': msg_id,
                        'telefono_destino': destino,
                    }
            except HTTPError as exc:
                err_code = exc.code
                err_msg = str(exc)
                try:
                    err_raw = exc.read().decode('utf-8', errors='replace')
                    err_json = json.loads(err_raw)
                    meta_err = err_json.get('error', {})
                    err_code = meta_err.get('code', exc.code)
                    err_msg = meta_err.get('message', err_raw)
                except Exception:
                    pass

                ultimo_error = f'Meta API ({err_code}): {err_msg}'
                # Error de número no permitido (131030 / 100): probar siguiente variante argentina (549 vs 54)
                if idx + 1 < len(variantes) and err_code in (131030, 100):
                    cambiar_variante = True
                    break
                if p_idx + 1 < len(payloads) and err_code in (131047, 131026, 132000, 132001, 132012):
                    continue
                logger.warning('WhatsApp Cloud API: fallo HTTP al enviar a %s — %s', destino, ultimo_error)
                break
            except (URLError, OSError, ValueError) as exc:
                ultimo_error = f'Error de red al conectar con Meta Cloud API: {exc}'
                logger.warning('WhatsApp Cloud API: %s', ultimo_error)
                break

        if not cambiar_variante:
            break

    return {
        'enviado': False,
        'estado': 'error',
        'detalle': ultimo_error or 'No se pudo completar el envío automático.',
        'message_id': None,
        'telefono_destino': telefono_norm,
    }


def armar_aviso(destinatario, mensaje: str, enviar_automatico: bool = True) -> dict:
    """
    Arma un aviso para un usuario, intenta el despacho automático mediante
    WhatsApp Cloud API de Meta (si está activa) y genera el enlace wa.me de respaldo.
    """
    raw_tel = getattr(destinatario, 'telefono', '') or ''
    telefono = normalizar_telefono(raw_tel)

    if enviar_automatico:
        resultado_api = enviar_whatsapp_api(raw_tel, mensaje)
    else:
        resultado_api = {
            'enviado': False,
            'estado': 'no_configurado' if not api_configurada() else 'omitido',
            'detalle': 'Envío automático omitido.',
            'message_id': None,
            'telefono_destino': telefono or None,
        }

    return {
        'destinatario': destinatario.get_nombre_completo(),
        'telefono': raw_tel,
        'telefono_normalizado': telefono,
        'mensaje': mensaje,
        'url': f'https://wa.me/{telefono}?text={quote(mensaje)}' if telefono else None,
        'enviado_automatico': resultado_api['enviado'],
        'estado_api': resultado_api['estado'],
        'detalle_api': resultado_api['detalle'],
        'message_id': resultado_api['message_id'],
    }
