"""
Comando de prueba para verificar el envío automático de mensajes vía
WhatsApp Cloud API Oficial de Meta a los números registrados en SOLTAT.

Uso:
    python manage.py probar_whatsapp
    python manage.py probar_whatsapp --telefono "+54 9 3885 31-3935"
"""
from django.core.management.base import BaseCommand

from turnos.whatsapp import (
    NUMERO_EMPRESA,
    NUMERO_RECORREDOR,
    NUMEROS_PRODUCTORES,
    api_configurada,
    enviar_whatsapp_api,
)


class Command(BaseCommand):
    help = 'Envía un mensaje de prueba usando WhatsApp Cloud API Oficial de Meta.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--telefono',
            type=str,
            default='',
            help='Teléfono específico al que enviar la prueba (opcional).',
        )

    def handle(self, *args, **options):
        if not api_configurada():
            self.stdout.write(self.style.WARNING(
                'WhatsApp Cloud API no tiene credenciales activas en .env '
                '(WHATSAPP_PHONE_NUMBER_ID y WHATSAPP_ACCESS_TOKEN).'
            ))
            return

        tel_especifico = (options.get('telefono') or '').strip()
        if tel_especifico:
            destinos = [('Prueba directa', tel_especifico)]
        else:
            destinos = [
                ('Productor 1 (Juan Pérez)', NUMEROS_PRODUCTORES[0]),
                ('Productor 2 (Rosa Mamani)', NUMEROS_PRODUCTORES[1]),
                ('Recorredor (Marcos Quispe)', NUMERO_RECORREDOR),
                ('Empresa (Cooperativa de Tabacaleros)', NUMERO_EMPRESA),
            ]

        for etiqueta, tel in destinos:
            mensaje = f'SOLTAT · Mensaje de verificación automática para {etiqueta}.'
            res = enviar_whatsapp_api(tel, mensaje)
            if res['enviado']:
                self.stdout.write(self.style.SUCCESS(
                    f'[OK] {etiqueta} ({tel}) -> ID: {res["message_id"]}'
                ))
            else:
                self.stdout.write(self.style.ERROR(
                    f'[FALLÓ] {etiqueta} ({tel}) -> {res["detalle"]}'
                ))
