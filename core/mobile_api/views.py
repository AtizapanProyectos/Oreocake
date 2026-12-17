"""Sesiones Django y transcripciones de texto para el cliente móvil nativo."""
import hashlib
import hmac
import re
import json
import os
from datetime import date, timedelta
from functools import wraps
from uuid import UUID

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from core.models import Cita, GrabacionSesion, PerfilPsicologo
from core.cifrado_transcripcion import transcript_keyring

MODALITIES = ('Presencial', 'Mixto')
STATES = ('Confirmada', 'Completada')
MAX_TEXT = 500_000
MAX_BODY = 2_000_000


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def transcript_upload_enabled():
    if os.environ.get('HOPE_MOBILE_UPLOAD_ENABLED') != '1':
        return False
    return has_transcript_key()


def approved_gemini_fingerprints():
    return tuple(item.strip().lower() for item in os.environ.get('HOPE_CLINICAL_GEMINI_KEY_SHA256', '').split(',')
                 if re.fullmatch(r'[a-fA-F0-9]{64}', item.strip()))


def clinical_gemini_enabled():
    return clinical_recording_enabled() and bool(approved_gemini_fingerprints())


def clinical_recording_enabled():
    return os.environ.get('HOPE_MOBILE_RECORDING_ENABLED') == '1' and has_transcript_key()


def has_transcript_key():
    try:
        return transcript_keyring() is not None
    except ValueError:
        return False


def error(message, status=400):
    return JsonResponse({'error': message}, status=status)


def profile(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return None
    return PerfilPsicologo.objects.filter(usuario=request.user, modalidad_atencion__in=MODALITIES).first()


def restricted(view):
    @wraps(view)
    @never_cache
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return error('Inicia sesión con tu cuenta HOPE.', 401)
        request.mobile_profile = profile(request)
        if request.mobile_profile is None:
            return error('Acceso exclusivo para psicólogos presenciales y mixtos.', 403)
        return view(request, *args, **kwargs)
    return wrapped


def user_data(user, therapist):
    return {'id': user.pk, 'therapist_id': therapist.pk, 'name': user.get_full_name() or user.get_username(),
            'modality': therapist.modalidad_atencion}


def body(request):
    if not request.content_type == 'application/json' or len(request.body) > MAX_BODY:
        raise ValueError('Envía JSON dentro del límite permitido.')
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError('Formato inválido.')
    return data


@require_http_methods(['GET'])
@never_cache
@ensure_csrf_cookie
def session(request):
    therapist = profile(request)
    data = {'csrf_token': get_token(request), 'authenticated': therapist is not None,
            'api_version': 1, 'retention_hours': 72, 'clinical_recording': clinical_recording_enabled(),
            'transcript_upload': transcript_upload_enabled(),
            'clinical_gemini': clinical_gemini_enabled()}
    if therapist:
        data['user'] = user_data(request.user, therapist)
    return JsonResponse(data)


@require_POST
@never_cache
@csrf_protect
@sensitive_post_parameters('password')
@sensitive_variables('password', 'data')
def sign_in(request):
    try:
        data = body(request)
        identifier, password = data.get('identifier'), data.get('password')
        if not isinstance(identifier, str) or not 1 <= len(identifier.strip()) <= 254:
            raise ValueError()
        if not isinstance(password, str) or not 1 <= len(password) <= 4096:
            raise ValueError()
    except (ValueError, TypeError, UnicodeDecodeError):
        return error('Ingresa tu usuario o correo y contraseña HOPE.')
    # No trusted proxy headers: clients cannot forge a new limiter IP.
    key = 'mobile:login:' + digest(request.META.get('REMOTE_ADDR', ''))
    cache.add(key, 0, 900)
    if cache.get(key, 0) >= 15:
        return error('Demasiados intentos. Espera 15 minutos.', 429)
    User = get_user_model()
    candidate = User.objects.filter(Q(username__iexact=identifier.strip()) | Q(email__iexact=identifier.strip())).first()
    authenticated = authenticate(request, username=candidate.get_username() if candidate else identifier.strip(), password=password)
    therapist = PerfilPsicologo.objects.filter(usuario=authenticated, modalidad_atencion__in=MODALITIES).first() if authenticated and authenticated.is_active else None
    if therapist is None:
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, 900)
        return error('Credenciales o acceso no válidos para HOPE Psicólogos.', 401)
    # Same Django user, password hashes, authentication backends and session middleware.
    # The existing web login view is not called or modified.
    login(request, authenticated)
    return JsonResponse({'user': user_data(authenticated, therapist), 'csrf_token': get_token(request)})


@require_POST
@never_cache
@csrf_protect
def sign_out(request):
    logout(request)
    return JsonResponse({'signed_out': True})


def authorized_appointments(request):
    return Cita.objects.filter(psicologo=request.mobile_profile, modalidad='Presencial', estado__in=STATES)


def recording_for(appointment):
    try:
        return appointment.grabacion_sesion
    except GrabacionSesion.DoesNotExist:
        return None


def revision_data(recording):
    return {'revision': digest(recording.transcripcion if recording else ''),
            'audio_version': recording.audio.name if recording and recording.audio else '__sin_audio__'}


@require_http_methods(['GET'])
@restricted
def agenda(request):
    try:
        start = date.fromisoformat(request.GET.get('from', timezone.localdate().isoformat()))
        end = date.fromisoformat(request.GET.get('to', (start + timedelta(days=30)).isoformat()))
        if not 0 <= (end - start).days <= 93:
            raise ValueError()
    except (ValueError, TypeError):
        return error('Rango de fechas inválido; máximo 93 días.')
    appointments = authorized_appointments(request).filter(fecha__range=(start, end)).select_related('paciente', 'grabacion_sesion').order_by('fecha', 'hora')
    return JsonResponse({'clinical_recording': clinical_recording_enabled(),
                         'transcript_upload': transcript_upload_enabled(),
                         'clinical_gemini': clinical_gemini_enabled(), 'appointments': [
        {'id': item.pk, 'name': item.paciente.get_full_name() or item.paciente.get_username(),
         'date': item.fecha.isoformat(), 'time': item.hora.strftime('%H:%M'), 'service': item.tipo_sesion,
         'state': item.estado, **revision_data(recording_for(item))}
        for item in appointments
    ]})


@require_POST
@csrf_protect
@restricted
@sensitive_variables('data', 'candidate')
def authorize_clinical_gemini(request, appointment_id):
    if not authorized_appointments(request).filter(pk=appointment_id).exists():
        return error('Cita no disponible para este acceso.', 404)
    if not clinical_gemini_enabled():
        return error('Gemini clínico todavía no está habilitado en HOPE.', 503)
    try:
        data = body(request)
        candidate = data.get('key_fingerprint')
        if set(data) != {'key_fingerprint'} or not isinstance(candidate, str) or not re.fullmatch(r'[a-f0-9]{64}', candidate):
            return error('Identificador de clave inválido.')
    except (ValueError, UnicodeDecodeError):
        return error('Identificador de clave inválido.')
    if not any(hmac.compare_digest(candidate, allowed) for allowed in approved_gemini_fingerprints()):
        return error('Esta clave no pertenece a los proyectos de Gemini aprobados por HOPE.', 403)
    return JsonResponse({'authorized': True})


def validate_snapshot(data):
    if set(data) != {'recording_id','revision','audio_version','reviewed','sample_rate','total_samples','transcript','chunks'}:
        raise ValueError('La API acepta solo la transcripción revisada y sus metadatos de cobertura.')
    rid = str(UUID(data['recording_id']))
    total, rate, chunks, text = data['total_samples'], data['sample_rate'], data['chunks'], data['transcript']
    if type(total) is not int or not 0 < total <= 16000 * 60 * 60 * 12 or type(rate) is not int or rate != 16000:
        raise ValueError('Duración inválida.')
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError('Transcripción vacía o demasiado larga; no se truncará.')
    if data.get('reviewed') is not True or not isinstance(chunks, list) or not 0 < len(chunks) <= 2000:
        raise ValueError('Revisa la transcripción completa.')
    position = 0
    for index, item in enumerate(chunks):
        if not isinstance(item, dict) or type(item.get('index')) is not int or item['index'] != index:
            raise ValueError('Orden de tramos inválido.')
        if set(item) != {'index', 'start_sample', 'end_sample', 'state', 'text'}:
            raise ValueError('Metadatos de tramo inválidos.')
        if type(item.get('start_sample')) is not int or type(item.get('end_sample')) is not int:
            raise ValueError('Cobertura inválida.')
        if item['start_sample'] != position or not position < item['end_sample'] <= total:
            raise ValueError('Hay tramos faltantes o solapados.')
        if item.get('state') not in ('transcribed', 'reviewed_silence', 'reviewed_unintelligible'):
            raise ValueError('Hay tramos que requieren revisión.')
        if not isinstance(item.get('text'), str) or len(item['text']) > MAX_TEXT:
            raise ValueError('Texto de tramo inválido.')
        position = item['end_sample']
    if position != total:
        raise ValueError('Falta procesar el final de la grabación.')
    if sum(len(item['text']) for item in chunks) > MAX_TEXT:
        raise ValueError('El texto de los tramos supera el límite; se conserva localmente.')
    for key in ('revision', 'audio_version'):
        if not isinstance(data.get(key), str):
            raise ValueError('Falta la versión del expediente.')
    return rid, digest(canonical({'recording_id': rid, 'total_samples': total, 'sample_rate': rate,
                                 'chunks': chunks, 'transcript': text})), digest(canonical(chunks))


@require_http_methods(['GET', 'POST'])
@csrf_protect
@restricted
def transcript(request, appointment_id):
    if request.method == 'GET':
        appointment = authorized_appointments(request).filter(pk=appointment_id).select_related('grabacion_sesion').first()
        if appointment is None:
            return error('Cita no disponible para este acceso.', 404)
        recording = recording_for(appointment)
        return JsonResponse({'transcript': recording.transcripcion if recording else '', **revision_data(recording)})
    if not transcript_upload_enabled():
        return error('La subida de texto todavía no está habilitada en HOPE Web. El texto permanece en tu dispositivo.', 503)
    try:
        data = body(request)
        recording_id, payload_hash, coverage_hash = validate_snapshot(data)
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeDecodeError) as exc:
        return error(str(exc) or 'Transcripción inválida.')
    try:
        keyring = transcript_keyring()
    except ValueError:
        keyring = None
    if keyring is None:
        return error('El cifrado de HOPE Web aún no está configurado. El texto permanece en tu dispositivo.', 503)
    with transaction.atomic():
        # Match reservation lock order: therapist, appointment, one-to-one recording.
        therapist = PerfilPsicologo.objects.select_for_update().get(pk=request.mobile_profile.pk)
        if therapist.modalidad_atencion not in MODALITIES:
            return error('Tu modalidad de atención cambió.', 403)
        appointment = authorized_appointments(request).select_for_update().filter(pk=appointment_id).first()
        if appointment is None:
            return error('Cita no disponible para este acceso.', 404)
        recording = GrabacionSesion.objects.select_for_update().filter(cita=appointment).first()
        previous = recording.notas_generadas.get('_mobile_text', {}) if recording and isinstance(recording.notas_generadas, dict) else {}
        if previous.get('recording_id') == recording_id and previous.get('payload_sha256') == payload_hash:
            if digest(recording.transcripcion) != previous.get('text_sha256'):
                return error('El texto cambió desde la sincronización anterior.', 409)
            return JsonResponse(previous)
        versions = revision_data(recording)
        if data['revision'] != versions['revision'] or data['audio_version'] != versions['audio_version']:
            return error('El expediente cambió. Recupera el texto antes de reemplazarlo.', 409)
        if recording is None:
            recording = GrabacionSesion(cita=appointment, psicologo=therapist, audio='')
        receipt = {'recording_id': recording_id, 'payload_sha256': payload_hash, 'coverage_sha256': coverage_hash,
                   'text_sha256': digest(data['transcript']), 'total_samples': data['total_samples'],
                   'synced_at': timezone.now().isoformat(), 'appointment_id': appointment.pk,
                   'therapist_id': therapist.pk, 'stored': True}
        metadata = dict(recording.notas_generadas or {})
        metadata['_mobile_text'] = receipt
        # Keep the raw chunk text protected too. The receipt stays queryable.
        metadata.pop('_mobile_chunks', None)
        metadata['_mobile_chunks_encrypted'] = keyring.encrypt(canonical(data['chunks']).encode('utf8')).decode('ascii')
        recording.notas_generadas = metadata
        recording.asociar_transcripcion(data['transcript'])
        if not recording.audio:
            recording.duracion_segundos = (data['total_samples'] + 15999) // 16000
        recording.save()
    return JsonResponse(receipt)
