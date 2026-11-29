"""Reglas de formularios nuevos; los registros sin versión son históricos."""

VERSION_INICIAL = 'inicial_8'
VERSION_SEGUIMIENTO = 'seguimiento_12'
IDS_COMPLETOS = tuple(f'ipp_{i}' for i in range(1, 13))
IDS_INICIALES = tuple(i for i in IDS_COMPLETOS if i not in {'ipp_6', 'ipp_7', 'ipp_8', 'ipp_9'})
PUNTOS = {'nunca': 1, 'casi_nunca': 2, 'algunas_veces': 3, 'casi_siempre': 4, 'siempre': 5}


def normalizar_ipp(puntaje, numero_reactivos=12, precision=None):
    valor = (puntaje - numero_reactivos) * 100 / (4 * numero_reactivos)
    return round(valor) if precision is None else round(valor, precision)


def indice_ipp_nuevo(registro, precision=None):
    """None conserva la fórmula anterior de cada consumidor para históricos."""
    if registro.version_formulario not in (VERSION_INICIAL, VERSION_SEGUIMIENTO):
        return None
    if registro.numero_reactivos_ipp not in (8, 12):
        return None
    return normalizar_ipp(registro.puntaje, registro.numero_reactivos_ipp, precision)


def evaluacion_completa(evaluacion):
    if evaluacion is None:
        return False
    if evaluacion.version_formulario not in (VERSION_INICIAL, VERSION_SEGUIMIENTO):
        return False
    inicial = evaluacion.version_formulario == VERSION_INICIAL
    ids = IDS_INICIALES if inicial else IDS_COMPLETOS
    respuestas = evaluacion.respuestas_ipp
    if not isinstance(respuestas, dict) or any(respuestas.get(i) not in PUNTOS for i in ids):
        return False
    if evaluacion.numero_reactivos_ipp != len(ids):
        return False
    puntaje = sum(PUNTOS[respuestas[i]] for i in ids)
    if evaluacion.puntaje_bruto_ipp != puntaje or evaluacion.ipt != normalizar_ipp(puntaje, len(ids)):
        return False
    if inicial:
        return True
    valores = (evaluacion.satisfaccion_atencion, evaluacion.sentirse_escuchado_respetado,
               evaluacion.avance_hacia_objetivos)
    return (all(v is not None and 1 <= v <= 5 for v in valores)
            and evaluacion.promedio_satisfaccion == round(sum(valores) / 3, 2))


def es_primera_sesion(cita):
    from django.db.models import Q
    from .models import Cita

    anteriores = Q(fecha__lt=cita.fecha) | Q(fecha=cita.fecha, hora__lt=cita.hora)
    return not Cita.objects.filter(
        anteriores, paciente_id=cita.paciente_id, estado__in=('Confirmada', 'Completada'),
    ).exclude(pk=cita.pk).exclude(registro_llegada='No Vino').exists()
