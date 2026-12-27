from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0094_enlace_ipp')]

    operations = [
        migrations.CreateModel(
            name='LimiteAcceso',
            fields=[
                ('clave', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('intentos', models.PositiveSmallIntegerField(default=0)),
                ('vence', models.DateTimeField(db_index=True)),
            ],
        ),
    ]
