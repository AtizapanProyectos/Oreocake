from django.db import migrations, models
from django.utils import timezone


def publicar_las_primeras_menciones(apps, schema_editor):
    menciones = apps.get_model('core', 'MencionMedios').objects.using(schema_editor.connection.alias)
    # El administrador pidió mostrar las tres menciones iniciales. Si la colección cambió,
    # se conserva el estado de cada entrada y se publica mediante la acción del admin.
    primeras = list(menciones.order_by('pk').values_list('pk', flat=True)[:4])
    if primeras == [1, 2, 3]:
        menciones.filter(pk__in=primeras, publicado=False, fecha_publicacion__lte=timezone.localdate()).update(publicado=True)


class Migration(migrations.Migration):
    dependencies = [('core', '0098_mencion_medios')]

    operations = [
        migrations.AlterField(
            model_name='mencionmedios', name='publicado',
            field=models.BooleanField(default=True, help_text='Desmarca esta casilla para guardar un borrador.'),
        ),
        migrations.RunPython(publicar_las_primeras_menciones, migrations.RunPython.noop),
    ]
