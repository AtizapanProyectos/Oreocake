"""Fondo común: los ingresos conservan su importe; el libro registra sus usos."""
import csv
import json
from datetime import date
from decimal import Decimal
from uuid import UUID

from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Cita, Donacion, FondoDonaciones, MovimientoDonaciones, UsuarioPerfil

AJUSTE_HISTORICO = 'historico-sesiones-sin-registro-300-20261214'
CERO = Decimal('0.00')


def bloquear_fondo():
    FondoDonaciones.objects.get_or_create(pk=1)
    return FondoDonaciones.objects.select_for_update().get(pk=1)


def resumen():
    recibido = Donacion.objects.filter(estado=Donacion.Estado.COMPLETADA, moneda='MXN').aggregate(total=Sum('monto'))['total'] or CERO
    totales = {fila['tipo']: fila['total'] for fila in MovimientoDonaciones.objects.values('tipo').annotate(total=Sum('importe'))}
    cargos = -(totales.get('cargo') or CERO)
    devuelto = totales.get('devolucion') or CERO
    ajustes = totales.get('ajuste') or CERO
    return {'recibido': recibido, 'utilizado': cargos, 'devuelto': devuelto, 'ajustes': ajustes,
            'neto_sesiones': cargos - devuelto, 'saldo': recibido - cargos + devuelto + ajustes}


def importe_sesion(tipo):
    if tipo not in ('individual', 'pareja', 'familiar'):
        raise ValueError('Selecciona un tipo de sesión válido.')
    return Decimal('100.00') if tipo == 'individual' else Decimal('200.00')


def snapshot(cita):
    return dict(cita_referencia=cita.pk, paciente=cita.paciente,
                nombre_paciente=getattr(cita.paciente.perfil, 'nombre', '') or cita.paciente.get_full_name() or cita.paciente.username,
                nombre_terapeuta=(cita.psicologo.usuario.get_full_name() or cita.psicologo.usuario.username) if cita.psicologo_id else '',
                fecha_cita=cita.fecha, hora_cita=cita.hora, tipo_servicio=cita.tipo_sesion, modalidad=cita.modalidad)


class ErrorFondo(Exception):
    def __init__(self, respuesta):
        self.respuesta = respuesta


def error(mensaje, estado=400, **extra):
    return JsonResponse({'status': 'error', 'message': mensaje, **extra}, status=estado)


def confirmar(request):
    """Único punto de gasto, invocado desde la confirmación de recepción."""
    from django.contrib.auth.models import User
    from .views import _guardar_cita_paciente, _respuesta_cita

    motivo = request.POST.get('motivo_donacion', '').strip()
    if not motivo or len(motivo) > 500:
        return error('Escribe el motivo del apoyo (máximo 500 caracteres).')
    try:
        clave = 'cargo-' + str(UUID(request.POST.get('clave_donacion', '')))
        importe = importe_sesion(request.POST.get('tipo_servicio'))
    except (ValueError, TypeError, AttributeError):
        return error('La solicitud no es válida. Revisa el servicio y vuelve a intentarlo.')
    campos = ('paciente_id', 'fecha', 'hora', 'tipo_servicio', 'modalidad', 'integrantes_familia', 'motivo_donacion')
    solicitud = {campo: request.POST.get(campo, '').strip() for campo in campos}
    try:
        with transaction.atomic():
            bloquear_fondo()
            previo = MovimientoDonaciones.objects.select_related('cita').filter(clave=clave).first()
            if previo:
                if previo.solicitud != solicitud or not previo.cita_id or hasattr(previo, 'devolucion'):
                    return error('Esta solicitud ya fue utilizada. Revisa la cita antes de volver a agendar.', 409)
                respuesta = _respuesta_cita(previo.cita, request)
                return respuesta_con_saldo(respuesta)
            try:
                paciente = User.objects.select_for_update().select_related('perfil').get(pk=request.POST.get('paciente_id'))
            except (User.DoesNotExist, ValueError, TypeError):
                return error('Selecciona un paciente válido.')
            perfil = getattr(paciente, 'perfil', None)
            if not perfil or perfil.es_tectum or perfil.es_beneficios or request.POST.get('es_tectum') != '0':
                return error('El apoyo con donaciones está disponible solo para pacientes HOPE.', 403)
            disponible = resumen()['saldo']
            if disponible < importe:
                mensaje = 'Lo sentimos, se ha agotado el saldo de donaciones.' if disponible <= 0 else 'El saldo de donaciones no alcanza para esta sesión.'
                return error(mensaje, 409, saldo=str(disponible), requerido=str(importe))
            respuesta = _guardar_cita_paciente(request, paciente_recepcion=paciente, pago_presencial='donacion')
            datos = json.loads(respuesta.content)
            if respuesta.status_code >= 400 or datos.get('status') != 'success':
                if respuesta.status_code < 400:
                    respuesta.status_code = 409
                raise ErrorFondo(respuesta)
            cita = Cita.objects.select_related('paciente__perfil', 'psicologo__usuario').get(pk=datos['cita_id'])
            existente = MovimientoDonaciones.objects.filter(cita=cita, tipo='cargo').first()
            if not existente:
                MovimientoDonaciones.objects.create(clave=clave, tipo='cargo', importe=-importe, cita=cita,
                    cargo_cita_referencia=cita.pk, motivo=motivo, registrado_por=request.user, solicitud=solicitud, **snapshot(cita))
            return respuesta_con_saldo(respuesta)
    except ErrorFondo as fallo:
        return fallo.respuesta
    except IntegrityError:
        return error('El horario o la solicitud acaba de registrarse. Reintenta con los mismos datos para comprobar la cita.', 409)


def respuesta_con_saldo(respuesta):
    datos = json.loads(respuesta.content)
    datos.update(saldo_donaciones=str(resumen()['saldo']), metodo_pago_presencial='Donación')
    return JsonResponse(datos)


def devolver(cita, causa):
    """Se llama dentro de una transacción y con el fondo bloqueado."""
    cargo = MovimientoDonaciones.objects.select_for_update().filter(cita_referencia=cita.pk, tipo='cargo').first()
    if not cargo or cargo.sesion_realizada or cita.estado == 'Completada':
        return
    datos = {campo: getattr(cargo, campo) for campo in (
        'paciente_id', 'nombre_paciente', 'nombre_terapeuta', 'fecha_cita', 'hora_cita', 'tipo_servicio', 'modalidad', 'cita_referencia')}
    MovimientoDonaciones.objects.get_or_create(clave='devolucion-' + str(cargo.pk), defaults={
        'tipo': 'devolucion', 'importe': -cargo.importe, 'cita': cita, 'cargo_original': cargo,
        'motivo': causa, **datos})


def validar_transicion(cita, estado):
    cargo = MovimientoDonaciones.objects.filter(cita_referencia=cita.pk, tipo='cargo').first()
    if not cargo:
        return
    if cita.estado == 'Completada' and not cargo.sesion_realizada:
        MovimientoDonaciones.objects.filter(pk=cargo.pk).update(sesion_realizada=True)
        cargo.sesion_realizada = True
    if estado != 'Cancelada' and hasattr(cargo, 'devolucion'):
        raise ValidationError('El apoyo de esta cita fue devuelto. Agenda una nueva cita para comprobar el saldo.')
    if estado == 'Cancelada':
        devolver(cita, 'Devolución automática por cancelación de la cita.')
    elif estado == 'Completada':
        MovimientoDonaciones.objects.filter(pk=cargo.pk).update(sesion_realizada=True)


def actualizar_estados(queryset, cambios, ejecutar):
    """Cubre también los cambios de estado por QuerySet.update de la agenda."""
    ids = list(MovimientoDonaciones.objects.filter(tipo='cargo', cita_id__in=queryset.values('pk')).values_list('cita_id', flat=True))
    if not ids:
        return ejecutar(**cambios)
    with transaction.atomic():
        bloquear_fondo()
        citas = list(Cita.objects.select_for_update().filter(pk__in=ids))
        if not isinstance(cambios['estado'], str):
            raise ValidationError('Actualiza estas citas con un estado explícito.')
        for cita in citas:
            validar_transicion(cita, cambios['estado'])
        return ejecutar(**cambios)


def guardar_cita(cita, ejecutar, args, kwargs):
    with transaction.atomic():
        bloquear_fondo()
        anterior = Cita.objects.select_for_update().get(pk=cita.pk)
        campos = kwargs.get('update_fields')
        if cita.metodo_pago_presencial != 'donacion':
            raise ValidationError('Conserva el método Donación en una cita apoyada por el fondo.')
        if campos is None or 'estado' in campos:
            validar_transicion(anterior, cita.estado)
        return ejecutar(*args, **kwargs)


def antes_de_eliminar(sender, instance, **kwargs):
    # El Collector de Django envuelve el borrado simple y masivo en atomic().
    if instance.metodo_pago_presencial == 'donacion':
        bloquear_fondo()
        devolver(instance, 'Devolución automática por eliminación de una cita sin realizar.')


def admin_activo(usuario):
    return usuario.is_authenticated and usuario.is_active and usuario.is_superuser


@never_cache
@user_passes_test(admin_activo, login_url='/')
@require_GET
def saldo(request):
    return JsonResponse({'status': 'success', **{k: str(v) for k, v in resumen().items()}})


def registros(request):
    vista = request.GET.get('vista', 'donaciones')
    if vista not in ('donaciones', 'sesiones', 'movimientos'):
        vista = 'donaciones'
    consulta = request.GET.get('q', '').strip()[:200]
    ingresos = Donacion.objects.select_related('usuario', 'cita').order_by('-creada', '-pk')
    movimientos = MovimientoDonaciones.objects.select_related('cita', 'registrado_por', 'cargo_original', 'devolucion').order_by('-creada', '-pk')
    if vista == 'sesiones':
        movimientos = movimientos.filter(tipo='cargo')
    if consulta:
        ingresos = ingresos.filter(Q(nombre_paypal__icontains=consulta) | Q(correo_paypal__icontains=consulta) | Q(usuario__username__icontains=consulta) | Q(usuario__first_name__icontains=consulta) | Q(folio__icontains=consulta))
        movimientos = movimientos.filter(Q(nombre_paciente__icontains=consulta) | Q(nombre_terapeuta__icontains=consulta) | Q(motivo__icontains=consulta) | Q(registrado_por__username__icontains=consulta))
    for parametro, lookup in (('desde', 'gte'), ('hasta', 'lte')):
        try:
            fecha = date.fromisoformat(request.GET.get(parametro, ''))
        except ValueError:
            continue
        ingresos = ingresos.filter(**{'creada__date__' + lookup: fecha})
        movimientos = movimientos.filter(**{'creada__date__' + lookup: fecha})
    estado = request.GET.get('estado', '')
    if estado in Donacion.Estado.values:
        ingresos = ingresos.filter(estado=estado)
    origen = request.GET.get('origen', '')
    if origen in Donacion.Origen.values:
        ingresos = ingresos.filter(origen=origen)
    tipo = request.GET.get('tipo', '')
    if tipo in MovimientoDonaciones.Tipo.values:
        movimientos = movimientos.filter(tipo=tipo)
    return vista, ingresos if vista == 'donaciones' else movimientos


@never_cache
@user_passes_test(admin_activo, login_url='/')
@require_GET
def panel(request):
    vista, filas = registros(request)
    params = request.GET.copy()
    params.pop('page', None)
    pagina = Paginator(filas, 25).get_page(request.GET.get('page'))
    return render(request, 'panel_admin_donaciones.html', {
        'resumen': resumen(), 'vista': vista, 'pagina': pagina, 'filtros': request.GET,
        'consulta': params.urlencode(), 'estados': Donacion.Estado.choices,
        'origenes': Donacion.Origen.choices, 'tipos': MovimientoDonaciones.Tipo.choices,
        'exportar_url': reverse('exportar_fondo_donaciones') + '?' + params.urlencode(),
    })


@never_cache
@user_passes_test(admin_activo, login_url='/')
@require_GET
def exportar(request):
    from django.utils import timezone
    from .admin_donaciones import _celda
    vista, filas = registros(request)
    respuesta = HttpResponse(content_type='text/csv; charset=utf-8')
    respuesta['Content-Disposition'] = f'attachment; filename="hope-{vista}.csv"'
    respuesta.write('\ufeff')
    escritor = csv.writer(respuesta)
    if vista == 'donaciones':
        escritor.writerow(['Folio', 'Donante', 'Correo', 'Importe MXN', 'Estado', 'Origen / concepto', 'Fecha CDMX', 'Orden PayPal', 'Captura PayPal'])
        for fila in filas.iterator(chunk_size=200):
            escritor.writerow([_celda(v) for v in [fila.folio, fila.donante, fila.correo_paypal, fila.monto, fila.estado,
                fila.concepto, timezone.localtime(fila.creada).isoformat(), fila.orden_paypal, fila.captura_paypal]])
    else:
        escritor.writerow(['Movimiento', 'Tipo', 'Importe MXN', 'Paciente', 'Cita', 'Servicio', 'Modalidad', 'Terapeuta', 'Motivo', 'Responsable', 'Fecha CDMX', 'Estado del apoyo'])
        for fila in filas.iterator(chunk_size=200):
            escritor.writerow([_celda(v) for v in [fila.pk, fila.get_tipo_display(), fila.importe, fila.nombre_paciente,
                fila.cita_referencia, fila.tipo_servicio, fila.modalidad, fila.nombre_terapeuta, fila.motivo,
                fila.registrado_por.get_username() if fila.registrado_por_id else 'Automático / migración',
                timezone.localtime(fila.creada).isoformat(), fila.estado_apoyo]])
    return respuesta
