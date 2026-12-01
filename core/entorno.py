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
