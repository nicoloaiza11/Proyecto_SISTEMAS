from django.apps import AppConfig


class TurnosConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'turnos'
    verbose_name = 'Gestión Logística y Turnos de Acopio'

    def ready(self):
        from . import checks  # noqa: F401 - registra los controles de configuración

