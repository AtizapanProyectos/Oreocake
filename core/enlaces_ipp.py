from datetime import datetime, timedelta
from uuid import uuid4

from django.core import signing
from django.core.mail import send_mail
from django.db import DatabaseError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from .ipp import evaluacion_completa
from .models import Cita, EnlaceIPP, EvaluacionSesionPaciente, RespuestaFormularioOrganica


APERTURAS_MAXIMAS = 2
PLAZO_DESPUES_DEL_INICIO = timedelta(hours=1)
INTERVALO_REENVIO = timedelta(minutes=5)
NAVEGADOR_SESION = 'ipp_navegador'
SALT = 'hope.ipp.enlace-previo.v1'


def version_cita(cita):
    return f'{cita.paciente_id}:{cita.fecha.isoformat()}:{cita.hora.isoformat()}'


def vigente(cita):
    if cita.estado != 'Confirmada' or cita.modalidad == 'Presencial':
        return False
    inicio = timezone.make_aware(datetime.combine(cita.fecha, cita.hora))
    return timezone.now() < inicio + PLAZO_DESPUES_DEL_INICIO


def _url(request, enlace):
    token = signing.Signer(salt=SALT).sign(str(enlace.identificador))
    return request.build_absolute_uri(reverse('formulario_previo_meet', args=[enlace.cita_id], query={'acceso': token}))


def url_formulario_cita(request, cita):
    ruta = reverse('formulario_previo_meet', args=[cita.pk])
    if not vigente(cita):
        return request.build_absolute_uri(ruta)
    with transaction.atomic():
        bloqueada = Cita.objects.select_for_update().filter(pk=cita.pk).first()
        if bloqueada is None or not vigente(bloqueada):
            return request.build_absolute_uri(ruta)
        version = version_cita(bloqueada)
        enlace, _ = EnlaceIPP.objects.get_or_create(cita=bloqueada, defaults={'version_cita': version})
        if enlace.version_cita != version:
            enlace.identificador = uuid4()
            enlace.version_cita = version
            enlace.navegadores = []
            enlace.reenviado_en = None
            enlace.save(update_fields=['identificador', 'version_cita', 'navegadores', 'reenviado_en'])
    return _url(request, enlace)


def navegador_autorizado(request, cita):
    navegador = request.session.get(NAVEGADOR_SESION)
    if not navegador or not vigente(cita):
        return False
    enlace = EnlaceIPP.objects.filter(cita=cita, version_cita=version_cita(cita)).first()
    return enlace is not None and navegador in enlace.navegadores


def _pantalla(request, mensaje, *, abrir=False, renovar=False, status=200):
    respuesta = render(request, 'enlace_ipp.html', {'mensaje': mensaje, 'abrir': abrir, 'renovar': renovar}, status=status)
    respuesta['Referrer-Policy'] = 'no-referrer'
    respuesta['X-Robots-Tag'] = 'noindex, nofollow'
    return respuesta


def pantalla_sin_enlace(request):
    return _pantalla(request, 'Abre el enlace personal de tu recordatorio o entra desde tu panel.')


def _respondido(cita):
    evaluacion = EvaluacionSesionPaciente.objects.filter(cita=cita, paciente_id=cita.paciente_id).first()
    return (
        evaluacion_completa(evaluacion)
        or (evaluacion is not None and evaluacion.version_formulario is None)
        or RespuestaFormularioOrganica.objects.filter(cita=cita, paciente_id=cita.paciente_id,
                                                      version_formulario__isnull=True).exists()
    )


@never_cache
@csrf_protect
@require_http_methods(['GET', 'HEAD', 'POST'])
def abrir_enlace(request, cita_id):
    token = request.GET.get('acceso', '')
    try:
        identificador = signing.Signer(salt=SALT).unsign(token) if len(token) <= 120 else None
    except signing.BadSignature:
        identificador = None
    if identificador is None:
        return pantalla_sin_enlace(request)

    try:
        with transaction.atomic():
            citas = Cita.objects.all()
            if request.method == 'POST':
                citas = citas.select_for_update()
            cita = citas.filter(pk=cita_id).first()
            if cita is None or not vigente(cita):
                return _pantalla(request, 'Ya terminó el plazo para responder o la cita cambió. Revisa tu recordatorio más reciente.')
            enlace = EnlaceIPP.objects.filter(cita=cita, version_cita=version_cita(cita)).first()
            if enlace is None or str(enlace.identificador) != identificador:
                return pantalla_sin_enlace(request)
            if request.user.is_authenticated and request.user.pk != cita.paciente_id:
                return _pantalla(request, 'Este enlace corresponde a otra cuenta. Puedes abrirlo en un navegador sin esa sesión.')
            if not (cita.enlace_meet or '').strip():
                return _pantalla(request, 'La sesión aún se está preparando. Vuelve a abrir tu enlace en unos minutos.')

            navegador = request.session.get(NAVEGADOR_SESION)
            if navegador in enlace.navegadores or (request.user.is_authenticated and request.user.pk == cita.paciente_id):
                return redirect('formulario_previo_meet', cita_id=cita.pk)
            if _respondido(cita):
                return _pantalla(request, 'El cuestionario ya se guardó. Puedes ver tu cita en el panel.')
            agotado = len(enlace.navegadores) >= APERTURAS_MAXIMAS
            if request.method in ('GET', 'HEAD'):
                if not navegador and request.method == 'GET':
                    request.session[NAVEGADOR_SESION] = uuid4().hex
                if agotado:
                    return _pantalla(request, 'Este enlace ya se abrió dos veces.', renovar=bool(cita.paciente.email))
                return _pantalla(request, 'Tu formulario está listo. Puedes responderlo sin iniciar sesión.', abrir=True)

            if agotado and request.POST.get('accion') == 'renovar' and cita.paciente.email:
                return _reenviar(request, enlace, cita.paciente.email)
            if agotado or not navegador or request.POST.get('accion') != 'abrir':
                return _pantalla(request, 'Vuelve a abrir el enlace desde el recordatorio.', renovar=agotado and bool(cita.paciente.email))
            enlace.navegadores = [*enlace.navegadores, navegador]
            enlace.save(update_fields=['navegadores'])
            return redirect('formulario_previo_meet', cita_id=cita.pk)
    except (DatabaseError, OSError):
        return _pantalla(request, 'Por el momento no podemos abrir o reenviar el enlace. Intenta de nuevo en unos minutos.', status=503)


def _reenviar(request, enlace, correo):
    momento = timezone.now()
    if enlace.reenviado_en and momento < enlace.reenviado_en + INTERVALO_REENVIO:
        return _pantalla(request, 'Ya se pidió un enlace nuevo recientemente. Revisa tu correo o intenta más tarde.')
    enlace.identificador = uuid4()
    enlace.navegadores = []
    enlace.reenviado_en = momento
    enviado = send_mail('Tu enlace para responder el cuestionario de HOPE',
                       f'Abre tu enlace personal para responder antes de la sesión:\n{_url(request, enlace)}',
                       None, [correo])
    if not enviado:
        return _pantalla(request, 'No se pudo enviar el enlace. Intenta nuevamente.', renovar=True, status=503)
    enlace.save(update_fields=['identificador', 'navegadores', 'reenviado_en'])
    return _pantalla(request, 'Enviamos un enlace nuevo al correo registrado para tu cita.')
