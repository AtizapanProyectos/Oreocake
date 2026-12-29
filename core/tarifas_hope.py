from datetime import date

from django.utils import timezone


VIGENCIA_TARIFAS = date(2027, 1, 1)
TARIFAS_INDIVIDUALES = {
    'En línea': {'sesion': 120, 'paquete': 400},
    'Presencial': {'sesion': 150, 'paquete': 520},
}
PRECIO_POR_PERSONA = 120
PRECIO_SESION_GRUPAL = 70


def tarifas_individuales_vigentes():
    if timezone.localdate() >= VIGENCIA_TARIFAS:
        return TARIFAS_INDIVIDUALES
    return {}


def precio_por_persona_vigente():
    return PRECIO_POR_PERSONA if tarifas_individuales_vigentes() else None
