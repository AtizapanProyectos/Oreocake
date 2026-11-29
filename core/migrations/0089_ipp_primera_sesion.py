"""Solo esquema: conserva respuestas, calificaciones y fechas históricas."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0088_agenda_recepcion')]

    operations = [
        migrations.AddField(
            model_name=nombre,
            name='version_formulario',
            field=models.CharField(blank=True, editable=False, max_length=20, null=True),
        )
        for nombre in ('respuestaformularioorganica', 'evaluacionsesionpaciente')
    ] + [
        migrations.AddField(
            model_name=nombre,
            name='numero_reactivos_ipp',
            field=models.PositiveSmallIntegerField(blank=True, editable=False, null=True),
        )
        for nombre in ('respuestaformularioorganica', 'evaluacionsesionpaciente')
    ] + [
        migrations.AlterField(
            model_name='evaluacionsesionpaciente',
            name=nombre,
            field=clase(blank=True, null=True, verbose_name=etiqueta),
        )
        for nombre, clase, etiqueta in (
            ('satisfaccion_atencion', models.PositiveSmallIntegerField,
             '1. Satisfacción con la atención del terapeuta (1-5)'),
            ('sentirse_escuchado_respetado', models.PositiveSmallIntegerField,
             '2. Sentirse escuchado, comprendido y respetado (1-5)'),
            ('avance_hacia_objetivos', models.PositiveSmallIntegerField,
             '3. Avance hacia los objetivos de terapia (1-5)'),
            ('promedio_satisfaccion', models.FloatField,
             'Promedio de Satisfacción (1-5)'),
        )
    ]
