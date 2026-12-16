"""Solo estado: auto_now_add y default se aplican en Python, no en la BD.

La columna DATE y su índice ya existen. No necesitan DDL ni recalcular fechas.
"""
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [('core', '0092_ajuste_historico_donaciones')]

    operations = [migrations.SeparateDatabaseAndState(
        database_operations=[],
        state_operations=[
            migrations.AlterField(
                model_name='articuloprensa',
                name='fecha_publicacion',
                field=models.DateField(db_index=True, default=django.utils.timezone.localdate),
            ),
            migrations.AlterModelOptions(
                name='articuloprensa',
                options={'ordering': ['-fecha_publicacion', '-pk']},
            ),
        ],
    )]
