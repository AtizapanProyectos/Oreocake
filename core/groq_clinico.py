"""Síntesis clínica de Groq y credenciales del maestro."""
from datetime import timedelta
import json
import os

from django.db import transaction
from django.utils import timezone
from groq import APIError, Groq

from . import gemini_clinico as formato
from .models import ControlOrquestador
from .texto_documental import limpiar_meet, seguimiento_paciente

MODELOS = ('openai/gpt-oss-120b', 'openai/gpt-oss-20b')
VARIABLES_GROQ = ('GROQ_API_KEY', 'GROQ_API_KEY_2', 'GROQ_API_KEY_3')
ROTACION = 'groq_rotacion'


class ErrorGroq(formato.ErrorGemini):
    def __init__(self, codigo, mensaje, estado='bloqueado', *, reintentar_en=None):
        super().__init__(codigo, mensaje, estado)
        self.reintentar_en = reintentar_en


def modelo():
    return os.getenv('HOPE_GROQ_MODELO', 'openai/gpt-oss-120b')


def _claves():
    return {turno: clave for turno, variable in enumerate(VARIABLES_GROQ, 1)
            if (clave := os.getenv(variable, '').strip())}


def configurado():
    return os.getenv('HOPE_GROQ_CLINICO_AUTORIZADO') == '1' and bool(_claves()) and modelo() in MODELOS


def requerir_autorizacion():
    if os.getenv('HOPE_GROQ_CLINICO_AUTORIZADO') != '1' or not _claves():
        raise ErrorGroq('groq_no_autorizado', 'El maestro necesita una cuenta Groq habilitada para datos clínicos.',
                        'espera_dependencia')
    if modelo() not in MODELOS:
        raise ErrorGroq('groq_modelo', 'Selecciona un modelo GPT-OSS de Groq compatible con JSON estricto.',
                        'espera_dependencia')


def _pausa_de_groq(hasta):
    return ErrorGroq('groq_limite', 'Groq alcanzó un límite de la organización. La cita queda en espera.',
                     'espera_reintento', reintentar_en=hasta)


def error_de_limite(error):
    if getattr(error, 'status_code', None) != 429:
        return None
    respuesta = getattr(error, 'response', None)
    try:
        segundos = max(1, int(respuesta.headers.get('Retry-After', '60'))) if respuesta is not None else 60
    except (OverflowError, ValueError, TypeError):
        segundos = 60
    ahora = timezone.now()
    try:
        hasta = ahora + timedelta(seconds=segundos)
    except OverflowError:
        hasta = ahora + timedelta(seconds=60)
    with transaction.atomic():
        control, _ = ControlOrquestador.objects.select_for_update().get_or_create(clave=ROTACION)
        if control.vence and control.vence > hasta:
            hasta = control.vence
        control.vence = hasta
        control.save(update_fields=['vence'])
    return _pausa_de_groq(hasta)


def clave_para_cita(cita, *, opcional=False):
    claves = _claves()
    if not claves and opcional:
        return None
    if not claves:
        raise ErrorGroq('groq_no_autorizado', 'Faltan las credenciales de Groq en el maestro.', 'espera_dependencia')
    asignacion = f'groq_cita_{cita.pk}'
    with transaction.atomic():
        control, _ = ControlOrquestador.objects.select_for_update().get_or_create(clave=ROTACION)
        if control.vence and control.vence > timezone.now():
            raise _pausa_de_groq(control.vence)
        existente = ControlOrquestador.objects.filter(clave=asignacion).values_list('token', flat=True).first()
        if existente:
            turno = int(existente)
            if turno not in claves:
                raise ErrorGroq('groq_clave_ausente', f'Restaura {VARIABLES_GROQ[turno - 1]} en el maestro para continuar esta cita.',
                                'espera_dependencia')
        else:
            ultimo = int(control.token or 0)
            turno = next((disponible for disponible in claves if disponible > ultimo), next(iter(claves)))
            ControlOrquestador.objects.create(clave=asignacion, token=str(turno))
            control.token = str(turno)
            control.save(update_fields=['token'])
    return claves[turno]


def generar(cita, material, nota, *, transcripcion=''):
    requerir_autorizacion()
    nombres = (cita.paciente.get_full_name(), cita.psicologo.usuario.get_full_name())
    material = limpiar_meet(material, nombres)
    transcripcion = limpiar_meet(transcripcion, nombres)
    if not (material or transcripcion or any(formato.nota_campos(nota).values())):
        raise ErrorGroq('sin_material', 'No hay contenido de esta sesión después de limpiar el documento.', 'espera_dependencia')
    contexto = formato.contexto(cita, material, nota)
    if transcripcion:
        contexto['transcripcion_sesion'] = transcripcion
    entrada = json.dumps(contexto, ensure_ascii=False)
    if len(entrada) > 350_000:
        raise ErrorGroq('material_extenso', 'Esta sesión requiere revisión por la extensión del material.')
    propiedades = {clave: {**formato.esquema(campos), 'additionalProperties': False}
                   for clave, campos in (('bitacora', formato.CAMPOS), ('paciente', formato.CAMPOS_PACIENTE),
                                         ('psicologo', formato.CAMPOS_PSICOLOGO))}
    instruccion = formato.INSTRUCCION + (
        '\nTrabaja con el criterio de un profesional experimentado en TCC. Quita encabezados de Meet, avisos, '
        'listas de asistentes y pies. Usa párrafos breves. Separa con una línea en blanco diferentes apartados. '
        'En como_llega describe el motivo y estado de esta cita. En notas_sesion resume hechos, intervención y '
        'respuesta observable. En aprendizaje_paciente registra lo que la persona identificó o se llevó. '
        'En como_se_va describe cómo terminó esta cita. En recomendaciones de la bitácora recoge solo los acuerdos '
        'de la sesión. Las propuestas nuevas van exclusivamente en la versión del psicólogo.\n'
        'En apoyo_ultima_sesion formula en hasta 650 caracteres una hipótesis TCC vinculando la situación, '
        'el pensamiento, la emoción y la conducta que la fuente sustente. Explica qué podría mantener el problema '
        'y qué dato permitiría confirmar, corregir o descartar esa hipótesis. Si hay otra explicación plausible '
        'respaldada por la sesión, menciónala. No enumeres síntomas sin relacionarlos.\n'
        'En recomendaciones del psicólogo escribe hasta dos propuestas concretas, hasta 700 caracteres en total. '
        'Para cada una indica la herramienta TCC, el hecho de la sesión que la justifica y cómo valorar su efecto '
        'o adecuación. Presenta las propuestas como opciones profesionales, sin inventar acuerdos ni diagnosticar. '
        'En objetivo_tarea separa los acuerdos de las tareas aún por confirmar. En las recomendaciones del '
        'paciente incluye solo acciones acordadas en sesión.'
    )
    if 'nota_profesional_misma_cita' in contexto:
        instruccion += (' En bitacora devuelve exclusivamente el complemento respaldado por el material actual. '
                        'Si un campo ya está cubierto en la nota profesional, déjalo vacío. Usa la nota y '
                        'el complemento para redactar el reporte profesional.')
    try:
        with Groq(api_key=clave_para_cita(cita), timeout=105, max_retries=0) as cliente:
            respuesta = cliente.chat.completions.create(
                model=modelo(), messages=[{'role': 'system', 'content': instruccion},
                                          {'role': 'user', 'content': entrada}],
                reasoning_effort='high', include_reasoning=False, max_completion_tokens=8192,
                response_format={'type': 'json_schema', 'json_schema': {
                    'name': 'bitacora_hope', 'strict': True, 'schema': {'type': 'object', 'properties': propiedades,
                        'required': list(propiedades), 'additionalProperties': False}}},
            )
    except APIError as error:
        limite = error_de_limite(error)
        if limite:
            raise limite from None
        estado = 'bloqueado' if getattr(error, 'status_code', None) in (400, 401, 403, 404) else 'espera_reintento'
        raise ErrorGroq('groq_servicio', 'Groq no completó la síntesis clínica. Revisa la integración.', estado) from None
    try:
        opcion, *_ = respuesta.choices
        if opcion.finish_reason != 'stop':
            raise ValueError
        con_nota = 'nota_profesional_misma_cita' in contexto
        datos = formato.validar(json.loads(opcion.message.content), con_nota)
        datos = {grupo: {campo: limpiar_meet(valor, nombres) for campo, valor in campos.items()}
                 for grupo, campos in datos.items()}
        datos = formato.validar(datos, con_nota)
    except (ValueError, TypeError, AttributeError, formato.ErrorGemini):
        raise ErrorGroq('ia_invalida', 'Groq no devolvió una bitácora estructurada completa.', 'espera_reintento') from None
    anterior = formato.nota_campos(nota)
    if con_nota:
        datos['bitacora'] = {campo: '' if valor == limpiar_meet(anterior[campo], nombres) else valor
                             for campo, valor in datos['bitacora'].items()}
    datos['paciente'] = seguimiento_paciente('\n\n'.join(filter(None, (transcripcion, material))), anterior)
    return datos
