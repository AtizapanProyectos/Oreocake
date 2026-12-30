"""Checkout público de los talleres con precio fijo."""
import logging
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from .models import PagoTallerPayPal, RegistroTallerPublico
from .pagos_paypal import ErrorPayPal, capturar_checkout, crear_orden_checkout, variables_paypal_invalidas

TALLERES_PAGO = {
    'adolescentes': ('Mejorando la relación con mi hijo adolescente', Decimal('110.00')),
    'pareja': ('Solucionando el conflicto en la pareja', Decimal('110.00')),
}
SESION = 'taller_paypal_propietario'
VIGENCIA = timedelta(minutes=30)
logger = logging.getLogger(__name__)


class ErrorTaller(Exception):
    def __init__(self, mensaje, status=400):
        self.mensaje, self.status = mensaje, status


def es_taller_de_pago(nombre):
    return bool(slug_taller_de_pago(nombre))


def slug_taller_de_pago(nombre):
    normalizado = ' '.join(nombre.split()).casefold()
    return next((slug for slug, (taller, _) in TALLERES_PAGO.items() if normalizado == taller.casefold()), None)


def _error(mensaje, status):
    return JsonResponse({'status': 'error', 'message': mensaje}, status=status)


def _respuesta(pago):
    return JsonResponse({
        'status': 'success', 'orden': pago.orden, 'completado': bool(pago.captura),
        'procesando': pago.captura_iniciada and not pago.captura,
    })


def _limitar(propietario):
    clave = f'taller-paypal:{propietario}'
    if cache.add(clave, 1, 3600):
        return
    try:
        cantidad = cache.incr(clave)
    except ValueError:
        cache.add(clave, 1, 3600)
        return
    if cantidad > 30:
        raise ErrorTaller('Espera un momento antes de volver a abrir PayPal.', 429)


@never_cache
@csrf_protect
@require_POST
def crear_orden(request, taller):
    if taller not in TALLERES_PAGO:
        return _error('No encontramos ese taller.', 404)
    if list(variables_paypal_invalidas()):
        return _error('PayPal no está disponible por el momento.', 503)
    titulo, monto = TALLERES_PAGO[taller]
    nombre = request.POST.get('nombre', '').strip()
    telefono = request.POST.get('telefono', '').strip()
    correo = request.POST.get('correo', '').strip().casefold()
    try:
        if not 1 <= len(nombre) <= 100 or not 1 <= len(telefono) <= 20 or len(correo) > 120:
            raise ValidationError('Datos inválidos.')
        validate_email(correo)
    except ValidationError:
        return _error('Revisa tu nombre, teléfono y correo para continuar.', 400)
    propietario = request.session.get(SESION)
    if not propietario:
        propietario = str(uuid4())
        request.session[SESION] = propietario

    try:
        _limitar(propietario)
        with transaction.atomic():
            ahora = timezone.now()
            pago, nuevo = PagoTallerPayPal.objects.select_for_update().get_or_create(
                taller=taller, correo=correo,
                defaults={'propietario': propietario, 'nombre': nombre, 'telefono': telefono,
                          'monto': monto, 'vence': ahora + VIGENCIA},
            )
            if not nuevo and pago.captura and str(pago.propietario) == propietario:
                return _respuesta(pago)
            if RegistroTallerPublico.objects.filter(correo__iexact=correo, taller_seleccionado=titulo).exists():
                raise ErrorTaller('Ya existe un registro con este correo para este taller.', 409)
            if not nuevo and (pago.captura or pago.captura_iniciada or pago.vence > ahora):
                if str(pago.propietario) != propietario:
                    raise ErrorTaller('Ya hay una solicitud para este correo. Retómala en la sesión donde la iniciaste.', 409)
                if pago.captura_iniciada:
                    return _respuesta(pago)
            if not nuevo and pago.vence <= ahora:
                pago.clave, pago.orden = uuid4(), None
                pago.propietario, pago.monto, pago.vence = propietario, monto, ahora + VIGENCIA
            pago.nombre, pago.telefono = nombre, telefono
            pago.save()
            clave = pago.clave

        with transaction.atomic():
            pago = PagoTallerPayPal.objects.select_for_update().get(pk=pago.pk)
            if pago.clave != clave or pago.vence <= timezone.now():
                raise ErrorTaller('Esta solicitud venció. Vuelve a abrir PayPal.', 409)
            if not pago.orden:
                pago.orden = crear_orden_checkout(
                    'tal', pago.clave.hex[:20], f'taller-{pago.clave}', pago.monto,
                    permitir_tarjetas=True, descripcion=f'Taller: {titulo}',
                )
                pago.save(update_fields=['orden'])
            return _respuesta(pago)
    except ErrorTaller as error:
        return _error(error.mensaje, error.status)
    except ErrorPayPal:
        return _error('No se pudo abrir PayPal. Retoma la misma inscripción para reintentar.', 502)
    except IntegrityError:
        return _error('Ya hay una solicitud para este taller. Retómala antes de volver a pagar.', 409)


@never_cache
@csrf_protect
@require_POST
def capturar_orden(request, taller):
    from .views import _registrar_taller_publico

    propietario = request.session.get(SESION)
    orden = request.POST.get('orden')
    if taller not in TALLERES_PAGO or not propietario or not orden:
        return _error('No encontramos esa orden en tu sesión.', 404)
    titulo, _ = TALLERES_PAGO[taller]
    try:
        with transaction.atomic():
            pago = PagoTallerPayPal.objects.select_for_update().filter(
                taller=taller, propietario=propietario, orden=orden,
            ).first()
            if pago is None:
                return _error('No encontramos esa orden en tu sesión.', 404)
            if pago.captura:
                return _respuesta(pago)
            if not pago.captura_iniciada:
                if pago.vence <= timezone.now():
                    return _error('La orden venció. Vuelve a abrir PayPal.', 409)
                if RegistroTallerPublico.objects.filter(
                        correo__iexact=pago.correo, taller_seleccionado=titulo).exists():
                    return _error('Ya existe un registro para este taller y correo.', 409)
                pago.captura_iniciada = True
                pago.save(update_fields=['captura_iniciada'])

        with transaction.atomic():
            pago = PagoTallerPayPal.objects.select_for_update().get(pk=pago.pk)
            if pago.captura:
                return _respuesta(pago)
            if not pago.captura_iniciada or pago.orden != orden:
                return _error('El pago cambió de estado. Consulta tu inscripción.', 409)
            try:
                pago.captura, _ = capturar_checkout(
                    'tal', pago.clave.hex[:20], orden, f'taller-{pago.clave}', pago.monto,
                    solo_consultar=pago.vence <= timezone.now(),
                )
            except ErrorPayPal as error:
                if error.detalle in ('INSTRUMENT_DECLINED', 'ORDER_NOT_APPROVED'):
                    pago.captura_iniciada = False
                    pago.save(update_fields=['captura_iniciada'])
                    return JsonResponse({
                        'status': 'error', 'message': 'PayPal pidió elegir otro medio de pago.',
                        'reintentar_metodo': error.detalle == 'INSTRUMENT_DECLINED',
                    }, status=409)
                logger.warning('Captura PayPal por conciliar: taller=%s orden=%s', pago.pk, orden)
                return _error(f'No pudimos verificar la orden {orden}. Retoma tu inscripción antes de volver a pagar.', 502)
            _registrar_taller_publico(pago.nombre, pago.telefono, pago.correo, titulo)
            pago.save(update_fields=['captura'])
            return _respuesta(pago)
    except IntegrityError:
        return _error('No se pudo guardar la inscripción. Retoma la misma orden antes de volver a pagar.', 409)
