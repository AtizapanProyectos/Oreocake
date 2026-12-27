import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0093_prensa_fecha_publicacion_editable')]

    operations = [
        migrations.CreateModel(
            name='EnlaceIPP',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('identificador', models.UUIDField(default=uuid.uuid4, editable=False)),
                ('version_cita', models.CharField(max_length=80)),
                ('navegadores', models.JSONField(default=list)),
                ('reenviado_en', models.DateTimeField(blank=True, null=True)),
                ('cita', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                            related_name='enlace_ipp', to='core.cita')),
            ],
        ),
    ]
