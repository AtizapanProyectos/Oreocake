"""Recupera audio archivado en pasos reanudables, sin una petición de una hora."""
import io
import json
import logging
import os
import shutil
import subprocess
import wave
from datetime import timedelta

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import GrabacionSesion
from .transcripcion_navegador import (
    _admite_notas, _bloquear_grabacion, error_proveedor, revision_texto, version_audio,
)

SEGUNDOS = 60
BYTES_SEGUNDO = 16000 * 2
CLAVE = '_transcripcion_audio'
logger = logging.getLogger(__name__)


def _progreso(grabacion):
    datos = grabacion.notas_generadas.get(CLAVE, {})
    return datos if datos.get('version') == version_audio(grabacion) else {}


def _respuesta(grabacion):
    datos = _progreso(grabacion)
    completa = datos.get('completa', False)
    texto = datos.get('texto', '') if completa else ''
    return JsonResponse({
        'version_audio': version_audio(grabacion), 'paso': datos.get('paso', 0),
        'segundos': datos.get('paso', 0) * SEGUNDOS,
        'completa': completa, 'transcripcion': texto,
        'guardada': completa and texto == grabacion.transcripcion and not grabacion.transcripcion_anterior,
        'revision': revision_texto(grabacion.transcripcion),
    })


def _extraer_fragmento(grabacion, paso):
    ejecutable = shutil.which('ffmpeg')
    if not ejecutable:
        raise RuntimeError('ffmpeg_no_disponible')
    # Se abre mediante el almacén: conserva el fallback de grabaciones antiguas.
    with grabacion.audio.open('rb') as archivo:
        resultado = subprocess.run([
            ejecutable, '-nostdin', '-hide_banner', '-loglevel', 'error',
            '-ss', str(paso * SEGUNDOS), '-i', str(archivo.file.name),
            '-t', str(SEGUNDOS), '-vn', '-ac', '1', '-ar', '16000',
            '-threads', '1', '-f', 's16le', 'pipe:1',
        ], capture_output=True, timeout=10, check=True)
    pcm = resultado.stdout
    if len(pcm) > SEGUNDOS * BYTES_SEGUNDO:
        raise ValueError('fragmento_demasiado_grande')
    salida = io.BytesIO()
    with wave.open(salida, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    return salida.getvalue(), len(pcm), len(pcm) < SEGUNDOS * BYTES_SEGUNDO


def _transcribir(wav, *, api_key=None):
    from groq import Groq
    with Groq(api_key=api_key or os.environ['GROQ_API_KEY'], timeout=20, max_retries=0) as cliente:
        resultado = cliente.audio.transcriptions.create(
            file=('fragmento.wav', wav), model='whisper-large-v3-turbo',
            language='es', response_format='json', temperature=0,
        )
    if not isinstance(resultado.text, str):
        raise ValueError('respuesta_sin_texto')
    return resultado.text.strip()


@require_http_methods(['GET', 'POST'])
@never_cache
def transcribir_audio_guardado(request, cita_id):
    from .views import _cita_grabacion_autorizada
    cita = _cita_grabacion_autorizada(request, cita_id)
    if not _admite_notas(cita):
        return JsonResponse({'mensaje': 'La cita no admite procesamiento.'}, status=409)
    grabacion = GrabacionSesion.objects.filter(cita=cita).first()
    if not grabacion or not grabacion.audio:
        return JsonResponse({'mensaje': 'Esta sesión no tiene audio guardado.'}, status=404)
    if request.method == 'GET':
        return _respuesta(grabacion)
    try:
        datos = json.loads(request.body)
        version = datos['version_audio']
        paso = datos['paso']
        if not isinstance(version, str) or type(paso) is not int or not 0 <= paso < 720:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return JsonResponse({'mensaje': 'Paso de transcripción inválido.'}, status=400)
    if not os.environ.get('GROQ_API_KEY'):
        return JsonResponse({'mensaje': 'Falta configurar GROQ_API_KEY en el servidor.'}, status=503)

    # Reservar solamente este paso; no mantener bloqueos mientras se usa FFmpeg/Groq.
    token = timezone.now()
    with transaction.atomic():
        cita, grabacion = _bloquear_grabacion(request, cita_id)
        if not grabacion or version_audio(grabacion) != version or not _admite_notas(cita):
            return JsonResponse({'mensaje': 'La grabación cambió. Recarga la sesión.'}, status=409)
        progreso = _progreso(grabacion)
        if progreso.get('completa'):
            return _respuesta(grabacion)
        if paso != progreso.get('paso', 0):
            return _respuesta(grabacion)  # Reintento de un paso cuya respuesta se perdió.
        if grabacion.intento_iniciado and grabacion.intento_iniciado > token - timedelta(seconds=60):
            return JsonResponse({'mensaje': 'Ya hay un paso de esta grabación en curso. Reintenta en un minuto.'}, status=409)
        grabacion.intento_iniciado = token
        grabacion.estado = GrabacionSesion.Estado.TRANSCRIBIENDO
        grabacion.save(update_fields=['intento_iniciado', 'estado'])
        texto_inicial = grabacion.transcripcion

    try:
        wav, cantidad, fin = _extraer_fragmento(grabacion, paso)
        texto = _transcribir(wav) if cantidad else ''
        acumulado = '\n'.join(p for p in (progreso.get('texto', ''), texto) if p)
        if len(acumulado) > 500000:
            raise ValueError('texto_demasiado_largo')
    except Exception as exc:
        GrabacionSesion.objects.filter(pk=grabacion.pk, audio=version, intento_iniciado=token).update(
            intento_iniciado=None, estado=GrabacionSesion.Estado.ERROR)
        logger.warning('Transcripción de audio falló (cita=%s, paso=%s, error=%s)', cita_id, paso, type(exc).__name__)
        if isinstance(exc, FileNotFoundError):
            return JsonResponse({'mensaje': 'El archivo de audio no está disponible en el almacenamiento.'}, status=404)
        if isinstance(exc, RuntimeError) and str(exc) == 'ffmpeg_no_disponible':
            return JsonResponse({'mensaje': 'La recuperación de audios guardados aún no está disponible en el servidor. '
                                 'Contacta a administración; el archivo se conserva.'}, status=503)
        return error_proveedor(exc, 'No se pudo transcribir este paso. El audio y los pasos anteriores se conservan; puedes reintentar.')

    with transaction.atomic():
        cita, actual = _bloquear_grabacion(request, cita_id)
        if (not actual or version_audio(actual) != version or actual.intento_iniciado != token
                or actual.transcripcion != texto_inicial or not _admite_notas(cita)):
            GrabacionSesion.objects.filter(pk=grabacion.pk, audio=version, intento_iniciado=token).update(
                intento_iniciado=None, estado=GrabacionSesion.Estado.ARCHIVADA)
            return JsonResponse({'mensaje': 'La grabación o el texto cambiaron. Se conserva la versión más reciente.'}, status=409)
        nuevo = {'version': version, 'paso': paso + 1, 'texto': acumulado, 'completa': fin}
        actual.notas_generadas = {**actual.notas_generadas, CLAVE: nuevo}
        actual.intento_iniciado = None
        actual.estado = GrabacionSesion.Estado.ARCHIVADA
        campos = ['notas_generadas', 'intento_iniciado', 'estado']
        # Una transcripción vigente revisada se conserva hasta un guardado explícito.
        if fin and acumulado.strip() and (not texto_inicial.strip() or actual.transcripcion_anterior):
            actual.asociar_transcripcion(acumulado)
            campos += ['transcripcion', 'transcripcion_audio', 'transcripcion_fecha']
        actual.save(update_fields=campos)
    if fin and not acumulado.strip():
        return JsonResponse({'mensaje': 'No se reconoció voz en este audio. Revisa la grabación o agrega el texto manualmente.'}, status=422)
    return _respuesta(actual)
