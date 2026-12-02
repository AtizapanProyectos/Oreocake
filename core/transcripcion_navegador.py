"""Análisis de texto por peticiones acotadas, sin consumidor de audio."""
import json
import logging
import os
import re
from hashlib import sha256
from pathlib import Path
from textwrap import wrap
from uuid import uuid4

from django.core.files.base import ContentFile
from django.db import transaction
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.cache import never_cache

from .analisis_grabacion import CAMPOS, _solicitar, _texto
from .models import AnalisisGrabacionClinica, Cita, GrabacionSesion, HistorialClinico


def error_proveedor(exc, mensaje):
    """Distingue cuotas del proveedor sin exponer texto clínico ni secretos."""
    if getattr(exc, 'status_code', None) == 429:
        try:
            segundos = int(float(exc.response.headers.get('retry-after', '60')))
        except (AttributeError, TypeError, ValueError, OverflowError):
            segundos = 60
        segundos = max(5, min(segundos, 86400))
        respuesta = JsonResponse({'mensaje': 'El servicio de IA alcanzó su límite de uso. '
                                 'El audio y el texto guardados se conservan. '
                                 f'Reintenta después de {segundos} segundos.',
                                 'reintentar_en': segundos}, status=429)
        respuesta['Retry-After'] = str(segundos)
        return respuesta
    return JsonResponse({'mensaje': mensaje}, status=502)


@require_POST
@never_cache
def transcribir_fragmento(request, cita_id):
    from .views import _cita_grabacion_autorizada
    cita = _cita_grabacion_autorizada(request, cita_id)
    if cita.estado not in ('Confirmada', 'Completada'):
        return JsonResponse({'mensaje': 'Cita no disponible.'}, status=409)
    audio = request.FILES.get('audio')
    if not audio or not 0 < audio.size <= 8 * 1024 * 1024:
        return JsonResponse({'mensaje': 'Envía un fragmento de hasta 8 MB.'}, status=400)
    formatos = {'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'm4a', 'audio/wav': 'wav'}
    extension = formatos.get((audio.content_type or '').split(';')[0])
    if not extension:
        return JsonResponse({'mensaje': 'Formato de audio no compatible.'}, status=400)
    if not os.environ.get('GROQ_API_KEY'):
        return JsonResponse({'mensaje': 'Falta configurar GROQ_API_KEY.'}, status=503)
    try:
        from groq import Groq
        resultado = Groq(api_key=os.environ['GROQ_API_KEY'], timeout=20, max_retries=0).audio.transcriptions.create(
            file=('fragmento.' + extension, audio.read()), model='whisper-large-v3-turbo',
            language='es', response_format='json', temperature=0,
        )
        return JsonResponse({'texto': resultado.text})
    except Exception as exc:
        logging.getLogger(__name__).warning('Transcripción remota falló (%s)', type(exc).__name__)
        return error_proveedor(exc, 'No se pudo transcribir el fragmento. Reintenta; el audio se conserva.')


# Indicadores para seleccionar pasajes literales, sin asignar hablantes ni inferir respuestas.
PISTAS = (
    r'cómo (?:lleg|te sient)|al inicio|estado inicial|me siento',
    r'mencion|refier|coment|ejercicio|trabaj|interven|habl|dificultad',
    r'qué te llev|aprend|me llevo|me di cuenta|me quedo',
    r'cómo te vas|se va|al cierre|al final|termin|desped',
    r'recomiend|recomend|acord|tarea|próxima|practic|siguiente sesión',
)
PATRONES = tuple(re.compile(pista, re.IGNORECASE) for pista in PISTAS)


def version_audio(grabacion):
    return grabacion.audio.name if grabacion and grabacion.audio else '__sin_audio__'


def revision_texto(texto):
    return sha256(texto.encode('utf-8')).hexdigest()


def texto_del_expediente(cita, grabacion):
    """Busca solo fuentes vinculadas a esta cita y este paciente."""
    if grabacion and grabacion.transcripcion.strip():
        return grabacion.transcripcion, 'grabacion', grabacion.transcripcion_anterior
    historial = HistorialClinico.objects.filter(cita=cita, paciente_id=cita.paciente_id).first()
    if not historial or not historial.transcripcion_meet:
        return '', '', False
    archivo = historial.transcripcion_meet
    with archivo.open('rb') as contenido:
        datos = contenido.read()
    extension = Path(archivo.name).suffix.lower()
    if extension == '.pdf':
        from django.core.cache import cache
        from .documentos_clinicos import leer_pdf
        clave = 'transcripcion-pdf:' + sha256(datos).hexdigest()
        texto = cache.get(clave)
        if texto is None:
            texto = leer_pdf(datos)
            cache.set(clave, texto, 600)
    elif extension == '.docx':
        from io import BytesIO
        from docx import Document
        texto = '\n'.join(parrafo.text for parrafo in Document(BytesIO(datos)).paragraphs)
    elif extension == '.txt':
        texto = datos.decode('utf-16' if datos.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
    else:
        raise ValueError('Formato de transcripción no compatible')
    if not texto.strip():
        raise ValueError('El archivo vinculado no contiene texto extraíble')
    return texto, 'bitacora', False


def seleccionar_evidencia(texto, limite=9000):
    """Combina indicios de cada campo con muestras distribuidas cronológicamente."""
    partes = list(dict.fromkeys(
        pasaje for parte in re.split(r'\n+|(?<=[.!?])\s+', texto)
        for pasaje in wrap(parte.strip(), width=420, break_on_hyphens=False)
    ))
    evidencia = '\n'.join(partes)
    if len(evidencia) <= limite:
        return evidencia

    indices = set()
    for patron in PATRONES:
        coincidencias = [i for i, parte in enumerate(partes) if patron.search(parte)]
        if coincidencias:
            for i in coincidencias[:2] + coincidencias[-2:]:
                indices.update((i, min(i + 1, len(partes) - 1)))
    indices.update(i * (len(partes) - 1) // 7 for i in range(8))
    por_parte = (limite - len(indices)) // len(indices)
    return '\n'.join(partes[i][:por_parte] for i in sorted(indices))


def _generar_notas(cliente, evidencia):
    instruccion = (
        'Devuelve JSON con cinco campos de texto: como_llega (estado inicial), notas_sesion '
        '(temas y trabajo clínico), aprendizaje_paciente (qué se lleva), como_se_va (cierre), '
        'recomendaciones (acuerdos y tareas). Los pasajes pueden ser discontinuos. No atribuyas '
        'respuestas a partir de preguntas solas. Deja vacío lo desconocido.'
    )
    for limite in (2400, 3600):
        try:
            datos = json.loads(_solicitar(
                cliente, instruccion, evidencia, limite,
                reasoning_effort='low', response_format={'type': 'json_object'},
            ))
            if isinstance(datos, dict):
                notas = {campo: _texto(datos.get(campo), 4000) for campo in CAMPOS}
                if any(notas.values()):
                    return notas
        except ValueError:
            continue
    raise ValueError('Sin notas clínicas utilizables')


@require_http_methods(['GET', 'POST'])
@never_cache
def notas_desde_texto(request, cita_id):
    from .views import _cita_grabacion_autorizada
    cita = _cita_grabacion_autorizada(request, cita_id)
    if request.method == 'GET':
        grabacion = GrabacionSesion.objects.filter(cita=cita).first()
        if request.GET.get('expediente') == '1':
            try:
                texto, fuente, anterior = texto_del_expediente(cita, grabacion)
            except Exception as error:
                logging.getLogger(__name__).warning('No se pudo leer la transcripción de cita %s (%s)', cita.pk, type(error).__name__)
                return JsonResponse({'mensaje': 'La bitácora tiene una transcripción vinculada, pero no pudimos leer su archivo. Reintenta o revisa el adjunto de esta sesión.'}, status=422)
            historial = HistorialClinico.objects.filter(cita=cita, paciente_id=cita.paciente_id).first()
            borrador = AnalisisGrabacionClinica.objects.filter(
                grabacion=grabacion, archivo_origen=grabacion.audio.name,
                estado=AnalisisGrabacionClinica.Estado.LISTO,
            ).first() if grabacion else None
            return JsonResponse({
                'transcripcion': texto, 'fuente': fuente, 'anterior': anterior,
                'version_audio': version_audio(grabacion),
                'revision': revision_texto(texto),
                'notas': borrador.notas if borrador else {},
                'historial_id': historial.pk if historial else None,
            })
        if not grabacion or not grabacion.transcripcion.strip() or grabacion.transcripcion_anterior:
            return JsonResponse({'mensaje': 'No hay texto guardado para el audio actual.'}, status=404)
        return JsonResponse({
            'transcripcion': grabacion.transcripcion,
            'version_audio': grabacion.audio.name,
        })
    if cita.estado not in ('Confirmada', 'Completada'):
        return JsonResponse({'mensaje': 'La cita no admite procesamiento.'}, status=409)
    try:
        datos = json.loads(request.body)
        accion = datos.get('accion')
        texto = datos.get('texto', '')
        if accion not in ('guardar', 'generar', 'fragmento', 'finalizar'):
            raise ValueError()
        if accion in ('fragmento', 'finalizar') and (
            not isinstance(texto, str) or not 1 <= len(texto.strip()) <= 10000
        ):
            raise ValueError()
        transcripcion = datos.get('transcripcion', '')
        if accion in ('guardar', 'finalizar') and (
            not isinstance(transcripcion, str) or not transcripcion.strip() or len(transcripcion) > 500000
        ):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({'mensaje': 'Texto inválido o demasiado largo.'}, status=400)

    version = datos.get('version_audio')
    if accion == 'guardar':
        with transaction.atomic():
            cita, actual = _bloquear_grabacion(request, cita_id)
            if not version or version != version_audio(actual) or not _admite_notas(cita):
                return _grabacion_cambio()
            if 'revision' in datos:
                try:
                    vigente, _, _ = texto_del_expediente(cita, actual)
                except Exception as error:
                    logging.getLogger(__name__).warning('No se pudo comprobar la transcripción de cita %s (%s)', cita.pk, type(error).__name__)
                    return JsonResponse({'mensaje': 'No pudimos comprobar el texto vinculado. Recarga e intenta de nuevo.'}, status=409)
                if datos['revision'] != revision_texto(vigente):
                    return _grabacion_cambio()
            if actual is None:
                actual = GrabacionSesion.objects.create(cita=cita, psicologo=cita.psicologo)
            actual.asociar_transcripcion(transcripcion.strip())
            actual.save(update_fields=['transcripcion', 'transcripcion_audio', 'transcripcion_fecha'])
        return JsonResponse({'mensaje': 'Transcripción guardada en el expediente.',
                             'revision': revision_texto(actual.transcripcion)})

    grabacion = GrabacionSesion.objects.filter(cita=cita).first()
    if not grabacion or not version or version != version_audio(grabacion):
        return _grabacion_cambio()
    texto_guardado = grabacion.transcripcion
    if 'revision' in datos and datos['revision'] != revision_texto(texto_guardado):
        return _grabacion_cambio()
    if accion == 'generar':
        if not texto_guardado.strip() or grabacion.transcripcion_anterior:
            return JsonResponse({'mensaje': 'Guarda la transcripción del audio actual antes de generar las notas.'}, status=409)
        transcripcion = texto_guardado
        texto = seleccionar_evidencia(transcripcion)
    if not os.environ.get('GROQ_API_KEY'):
        return JsonResponse({'mensaje': 'Falta configurar GROQ_API_KEY en el servidor.'}, status=503)
    try:
        from groq import Groq
        cliente = Groq(api_key=os.environ['GROQ_API_KEY'], timeout=12, max_retries=0)
        # Compatibilidad con páginas de la grabadora abiertas antes de esta versión.
        if accion == 'fragmento':
            evidencia = _solicitar(cliente, 'Resume la evidencia explícita de los cinco apartados en '
                                   'hasta 200 palabras, sin inventar datos.', texto, 1400, reasoning_effort='low')
            return JsonResponse({'evidencia': evidencia})
        notas = _generar_notas(cliente, texto)
    except Exception as exc:
        logging.getLogger(__name__).warning('Análisis de notas falló (%s, etapa %s)', type(exc).__name__, accion)
        return error_proveedor(exc, 'No se obtuvo un borrador válido. El análisis no cambió la transcripción. Puedes reintentar.')

    archivo_nuevo = None
    try:
        with transaction.atomic():
            cita, actual = _bloquear_grabacion(request, cita_id)
            if (not actual or version_audio(actual) != version or actual.transcripcion != texto_guardado
                    or not _admite_notas(cita)):
                return _grabacion_cambio()

            historial, _ = HistorialClinico.objects.select_for_update().get_or_create(
                cita=cita,
                defaults={'paciente_id': cita.paciente_id, 'psicologo_id': cita.psicologo_id,
                          'pendiente_revision_audio': True, **notas},
            )
            # Una bitácora existente conserva su texto y cualquier adjunto previo.
            if (historial.psicologo_id == cita.psicologo_id and historial.paciente_id == cita.paciente_id
                    and not historial.transcripcion_meet):
                campo = historial.transcripcion_meet
                campo.save(f'presencial-{uuid4().hex}.txt', ContentFile(transcripcion.strip().encode('utf-8-sig')), save=False)
                archivo_nuevo = campo
                historial.save(update_fields=['transcripcion_meet'])

            if accion == 'finalizar':
                actual.asociar_transcripcion(transcripcion.strip())
            actual.estado = GrabacionSesion.Estado.COMPLETADA
            actual.intento_iniciado = None
            actual.save(update_fields=[
                'transcripcion', 'transcripcion_audio', 'transcripcion_fecha', 'estado', 'intento_iniciado',
            ])
            AnalisisGrabacionClinica.objects.update_or_create(grabacion=actual, defaults={
                'archivo_origen': actual.audio.name, 'estado': AnalisisGrabacionClinica.Estado.LISTO,
                'notas': notas, 'progreso': {'porcentaje': None, 'nivel': '', 'compromiso': '', 'evolucion': ''},
            })
    except Http404:
        raise
    except Exception as exc:
        if archivo_nuevo is not None:
            try:
                archivo_nuevo.delete(save=False)
            except OSError:
                logging.getLogger(__name__).warning('No se pudo limpiar el adjunto de transcripción')
        logging.getLogger(__name__).warning('Falló el guardado del borrador clínico (%s)', type(exc).__name__)
        return JsonResponse({'mensaje': 'No se pudo guardar el borrador. Puedes reintentar con el texto guardado.'}, status=500)
    return JsonResponse({'notas': notas, 'historial_id': historial.pk,
                         'mensaje': 'Borrador guardado. Revisa las notas en el expediente.'})


def _admite_notas(cita):
    return cita.modalidad == 'Presencial' and cita.estado in ('Confirmada', 'Completada')


def _grabacion_cambio():
    return JsonResponse({'mensaje': 'La grabación o su texto cambiaron. Recarga el texto guardado antes de continuar.'}, status=409)


def _bloquear_grabacion(request, cita_id):
    # Mismo orden de bloqueo que el reemplazo de audio.
    cita = Cita.objects.select_for_update().filter(pk=cita_id).first()
    if not cita or not (request.user.is_superuser or
                        (cita.psicologo_id and cita.psicologo.usuario_id == request.user.id)):
        raise Http404
    return cita, GrabacionSesion.objects.select_for_update().filter(cita=cita).first()
