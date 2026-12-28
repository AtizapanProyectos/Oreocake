"""Síntesis clínica de Groq para solicitudes manuales."""
import json
import os

from groq import APIError, Groq

from . import gemini_clinico as formato
from .texto_documental import limpiar_meet, seguimiento_paciente

MODELOS = ('openai/gpt-oss-120b', 'openai/gpt-oss-20b')

class ErrorGroq(formato.ErrorGemini):
    pass


def modelo():
    return os.getenv('HOPE_GROQ_MODELO', 'openai/gpt-oss-120b')


def _autorizado():
    return os.getenv('HOPE_GROQ_CLINICO_AUTORIZADO') == '1' and bool(os.getenv('GROQ_API_KEY', '').strip())


def configurado():
    return _autorizado() and modelo() in MODELOS


def requerir_autorizacion():
    if not _autorizado():
        raise ErrorGroq('groq_no_autorizado', 'El maestro necesita una cuenta Groq habilitada para datos clínicos.',
                        'espera_dependencia')
    if modelo() not in MODELOS:
        raise ErrorGroq('groq_modelo', 'Selecciona un modelo GPT-OSS de Groq compatible con JSON estricto.',
                        'espera_dependencia')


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
        with Groq(api_key=os.environ['GROQ_API_KEY'], timeout=105, max_retries=0) as cliente:
            respuesta = cliente.chat.completions.create(
                model=modelo(), messages=[{'role': 'system', 'content': instruccion},
                                          {'role': 'user', 'content': entrada}],
                reasoning_effort='high', include_reasoning=False, max_completion_tokens=8192,
                response_format={'type': 'json_schema', 'json_schema': {
                    'name': 'bitacora_hope', 'strict': True, 'schema': {'type': 'object', 'properties': propiedades,
                        'required': list(propiedades), 'additionalProperties': False}}},
            )
    except APIError as error:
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
