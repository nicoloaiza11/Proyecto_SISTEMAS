"""
Punto de entrada WSGI para despliegue en producción (Render / Docker).
Envuelve la aplicación WSGI de SOLTAT con WhiteNoise para servir /static/
con DEBUG=False sin modificar core/settings.py.
"""
from pathlib import Path

from whitenoise import WhiteNoise

from core.wsgi import application as django_application

BASE_DIR = Path(__file__).resolve().parent
application = WhiteNoise(django_application, root=str(BASE_DIR / 'staticfiles'), prefix='static/')
