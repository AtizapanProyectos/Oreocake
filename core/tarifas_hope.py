from datetime import date
from decimal import Decimal
from math import ceil

from django.utils import timezone


VIGENCIA_TARIFAS = date(2027, 1, 1)
PRECIO_INDIVIDUAL_HOPE = {'En línea': 120, 'Presencial': 150}
PRECIO_PRESENCIAL_DENTRO_DEL_PLAN = 130
PRECIO_POR_PERSONA = 120
PRECIO_SESION_GRUPAL = 70
SESIONES_POR_PLAN = 4

# Tarifa comercial nacional estándar en MXN, incluido el IVA de la comisión.
_FACTOR_IVA = Decimal('1.16')
COMISION_FIJA_CON_IVA = Decimal('4.00') * _FACTOR_IVA
PROPORCION_NETA = 1 - Decimal('0.0395') * _FACTOR_IVA


def desglose_precio_hope(subtotal):
    total = ceil((subtotal + COMISION_FIJA_CON_IVA) / PROPORCION_NETA)
    return {'subtotal': subtotal, 'comision': total - subtotal, 'total': total}


def cotizar_plan_mensual_hope(servicio, modalidad, integrantes=None):
    if servicio == 'individual':
        if modalidad == 'En línea':
            total = 400 if timezone.localdate() >= VIGENCIA_TARIFAS else 440
            return {'subtotal': total, 'comision': 0, 'total': total}
        subtotal = PRECIO_PRESENCIAL_DENTRO_DEL_PLAN * SESIONES_POR_PLAN
    else:
        personas = (integrantes or 2) if servicio == 'familiar' else 2
        subtotal = PRECIO_POR_PERSONA * personas * SESIONES_POR_PLAN
    return desglose_precio_hope(subtotal)


def precios_planes_hope():
    return {
        'individuales': {
            modalidad: cotizar_plan_mensual_hope('individual', modalidad)
            for modalidad in PRECIO_INDIVIDUAL_HOPE
        },
        'individual_presencial_por_sesion': PRECIO_PRESENCIAL_DENTRO_DEL_PLAN,
        'pareja': cotizar_plan_mensual_hope('pareja', 'En línea'),
    }
