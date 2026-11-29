"""
Registro de ingreso a playa con código QR.

- Turno.ingreso_registrado_por: operador que registró el ingreso.
- Turno.token_qr: identificador aleatorio y único que va en el QR. Se agrega
  en tres pasos (patrón de Django para campos únicos): primero sin unicidad,
  después se le da un valor distinto a cada turno existente y por último se
  marca como único. No se modifica ningún otro dato de los turnos.
"""
import uuid

import django.db.models.deletion
from django.db import migrations, models


def generar_tokens(apps, schema_editor):
    Turno = apps.get_model('turnos', 'Turno')
    for turno in Turno.objects.filter(token_qr__isnull=True).only('pk'):
        Turno.objects.filter(pk=turno.pk).update(token_qr=uuid.uuid4())


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_empresa_velocidad_descarga'),
        ('turnos', '0010_orden_turnos_uniforme'),
    ]

    operations = [
        migrations.AddField(
            model_name='turno',
            name='ingreso_registrado_por',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='ingresos_registrados', to='accounts.operadoracopio',
                verbose_name='Ingreso registrado por',
            ),
        ),
        migrations.AddField(
            model_name='turno',
            name='token_qr',
            field=models.UUIDField(editable=False, null=True, verbose_name='Token del código QR'),
        ),
        migrations.RunPython(generar_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='turno',
            name='token_qr',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True,
                                   verbose_name='Token del código QR'),
        ),
    ]
