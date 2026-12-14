from decimal import Decimal
from django.db import migrations


def registrar_ajuste(apps, schema_editor):
    alias = schema_editor.connection.alias if schema_editor else 'default'
    apps.get_model('core', 'FondoDonaciones').objects.using(alias).get_or_create(pk=1)
    apps.get_model('core', 'MovimientoDonaciones').objects.using(alias).get_or_create(
        clave='historico-sesiones-sin-registro-300-20261214',
        defaults={'tipo': 'ajuste', 'importe': Decimal('-300.00'),
                  'motivo': 'Ajuste histórico por sesiones apoyadas sin registro individual.'})


class Migration(migrations.Migration):
    dependencies = [('core', '0091_fondo_donaciones')]
    operations = [migrations.RunPython(registrar_ajuste, reverse_code=migrations.RunPython.noop)]
