"""Archiva y reinicia la última ejecución automática de la cita de prueba #3130."""
from datetime import date, time
import hashlib
import json

from django.db import migrations
from django.utils import timezone


CAMPOS = ('como_llega', 'notas_sesion', 'aprendizaje_paciente', 'como_se_va', 'recomendaciones')
OPERACION = 'depuracion_meet_3130'


def reiniciar(apps, schema_editor):
    db = schema_editor.connection.alias
    Cita = apps.get_model('core', 'Cita')
    Estado = apps.get_model('core', 'EstadoFlujoSesion')
    Trabajo = apps.get_model('core', 'TrabajoProceso')
    Historial = apps.get_model('core', 'HistorialClinico')
    Reporte = apps.get_model('core', 'ReporteClinicoPDF')
    cita = Cita.objects.using(db).select_for_update().filter(
        pk=3130, fecha=date(2026, 12, 27), hora=time(14), modalidad='En línea',
        estado__in=('Confirmada', 'Completada'),
    ).first()
    if not cita:
        return
    estado = Estado.objects.using(db).select_for_update().filter(cita=cita).first()
    if not estado or not estado.datos_clinicos.get('manual_documental'):
        return
    datos = estado.datos_clinicos
    previo = datos.get('reinicio_documental') or {}
    if previo.get('operacion') == OPERACION:
        return
    revision = datos.get('documental') or {}
    if revision.get('estado') not in ('Nota incorporada desde la fuente de la cita.', 'Bitácora generada con Groq.'):
        return

    trabajos = Trabajo.objects.using(db).filter(cita=cita, version=1)
    if any(t.estado == 'procesando' or t.error == 'entrega_incierta' for t in trabajos.select_for_update()):
        return
    nota = Historial.objects.using(db).select_for_update().filter(cita=cita).first()
    if not nota or nota.archivo_adjunto or nota.transcripcion_meet or nota.diagnostico_temporal:
        return
    contenido = {'id': nota.pk, 'campos': {c: getattr(nota, c) or '' for c in CAMPOS},
                 'pendiente': nota.pendiente_revision_audio}
    firma = hashlib.sha256(json.dumps(contenido, sort_keys=True).encode()).hexdigest()
    if firma != revision.get('firma'):
        return

    reportes = Reporte.objects.using(db).filter(cita=cita)
    exportados = list(reportes.select_for_update())
    if any((pdf.datos_ia_snapshot or {}).get('origen_documental') != firma for pdf in exportados):
        return

    ahora = timezone.now()
    if previo:
        datos.setdefault('historial_reinicios_documentales', []).append(previo)
    datos['reinicio_documental'] = {
        'operacion': OPERACION, 'fecha': ahora.isoformat(),
        'nota': {**contenido, 'fecha_registro': nota.fecha_registro.isoformat()},
        'revision': revision,
        'reportes': [
            {'id': pdf.pk, 'archivo': pdf.archivo_pdf.name, 'destinatario': pdf.tipo_destinatario,
             'enviado': pdf.correo_enviado, 'generacion': pdf.fecha_generacion.isoformat(),
             'numero_sesion': pdf.numero_sesion, 'tratamiento_id': pdf.tratamiento_id,
             'datos': pdf.datos_ia_snapshot} for pdf in exportados
        ],
    }
    for clave in ('documental', 'documental_pendiente', 'gemini', 'gemini_pendiente'):
        datos.pop(clave, None)
    estado.save(using=db, update_fields=('datos_clinicos', 'actualizado'))
    nota.delete(using=db)
    reportes.filter(pk__in=[pdf.pk for pdf in exportados]).delete()
    trabajos.update(estado='pendiente', resultado={}, error='', intentos=0, manual=False,
                    proximo_intento=ahora, habilitado=False, token='', vence=None,
                    incidencia_desde=None, responsable_id=None,
                    mensaje='Ejecución reiniciada. Pendiente de una nueva solicitud.')
    Cita.objects.using(db).filter(pk=cita.pk).update(reporte_enviado=False)


class Migration(migrations.Migration):
    dependencies = [('core', '0096_reiniciar_documental_3130')]
    operations = [migrations.RunPython(reiniciar, migrations.RunPython.noop, atomic=True)]
