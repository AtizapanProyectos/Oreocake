"""Síntesis clínica de Groq para solicitudes manuales."""
import json
import os

from groq import APIError, Groq

from . import gemini_clinico as formato


class ErrorGroq(formato.ErrorGemini):
    pass


def modelo():
    return os.getenv('HOPE_GROQ_MODELO', 'openai/gpt-oss-120b')


def generar(cita, material, nota):
    if os.getenv('HOPE_GROQ_CLINICO_AUTORIZADO') != '1' or not os.getenv('GROQ_API_KEY'):
        raise ErrorGroq('groq_no_autorizado', 'El maestro necesita una cuenta Groq habilitada para datos clínicos.')
    if modelo() not in ('openai/gpt-oss-120b', 'openai/gpt-oss-20b'):
        raise ErrorGroq('groq_modelo', 'Selecciona un modelo GPT-OSS de Groq compatible con JSON estricto.')
    contexto = formato.contexto(cita, material, nota)
    entrada = json.dumps(contexto, ensure_ascii=False)
    if len(entrada) > 350_000:
        raise ErrorGroq('material_extenso', 'Esta sesión requiere revisión por la extensión del material.')
    propiedades = {clave: {**formato.esquema(campos), 'additionalProperties': False}
                   for clave, campos in (('bitacora', formato.CAMPOS), ('paciente', formato.CAMPOS_PACIENTE),
                                         ('psicologo', formato.CAMPOS_PSICOLOGO))}
    instruccion = formato.INSTRUCCION + (
        ' En notas_sesion documenta los hechos y la secuencia de la sesión. En apoyo_ultima_sesion relaciona '
        'los hechos con la formulación cognitivo-conductual y distingue qué tendría que confirmar un profesional. '
        'En el reporte del paciente incluye únicamente aprendizajes y tareas acordados, sin notas privadas.'
    )
    try:
        with Groq(api_key=os.environ['GROQ_API_KEY'], timeout=60, max_retries=0) as cliente:
            respuesta = cliente.chat.completions.create(
                model=modelo(), messages=[{'role': 'system', 'content': instruccion},
                                          {'role': 'user', 'content': entrada}],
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
        datos = formato.validar(json.loads(opcion.message.content), 'nota_profesional_misma_cita' in contexto)
    except (ValueError, TypeError, AttributeError, formato.ErrorGemini):
        raise ErrorGroq('ia_invalida', 'Groq no devolvió una bitácora estructurada completa.', 'espera_reintento') from None
    campos = formato.nota_campos(nota)
    datos['paciente'] = {'objetivo_tarea': campos['aprendizaje_paciente'],
                         'recomendaciones': campos['recomendaciones']}
    return datos
