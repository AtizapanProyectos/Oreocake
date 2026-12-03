"""Creación recuperable de reuniones por cita, sin enviar avisos al paciente."""
import hashlib
import logging

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_POST

from .models import Cita


def asegurar_meet(cita_id):
    from .views import generar_link_meet

    with transaction.atomic():
        cita = Cita.objects.select_for_update().select_related('paciente', 'psicologo__usuario').get(pk=cita_id)
        if cita.estado != 'Confirmada' or not cita.psicologo_id:
            return cita.enlace_meet or ''
        if cita.modalidad == 'Presencial' and cita.registro_llegada == 'No Vino':
            return ''
        if cita.enlace_meet and cita.id_evento_google:
            return cita.enlace_meet
        # Google acepta IDs base32hex. La misma cita recupera su evento aun
        # cuando una respuesta de creación se pierde antes de persistirla.
        clave = f'{settings.SECRET_KEY}:cita:{cita.pk}'.encode()
        evento = cita.id_evento_google or hashlib.sha256(clave).hexdigest()
        try:
            datos = generar_link_meet(
                cita.fecha, cita.hora, cita.paciente.first_name,
                cita.psicologo.usuario.first_name, cita.paciente.email,
                cita.psicologo.usuario.email, evento_id=evento,
            )
        except Exception:
            logging.getLogger(__name__).warning('Meet pendiente para cita %s', cita.pk)
            return ''
        if not datos or not datos.get('link') or not datos.get('id_evento'):
            return ''
        cita.enlace_meet, cita.id_evento_google = datos['link'], datos['id_evento']
        cita.save(update_fields=['enlace_meet', 'id_evento_google'])
        return cita.enlace_meet


@require_POST
def iniciar_meet(request, cita_id):
    cita = Cita.objects.select_related('psicologo').filter(pk=cita_id).first()
    if not cita or not request.user.is_authenticated or not (
        request.user.is_superuser or (cita.psicologo_id and cita.psicologo.usuario_id == request.user.pk)
    ):
        raise Http404
    if cita.estado != 'Confirmada' or (cita.modalidad == 'Presencial' and cita.registro_llegada == 'No Vino'):
        return HttpResponse('Esta cita no está disponible para iniciar Meet.', status=409)
    enlace = asegurar_meet(cita.pk)
    if not enlace:
        return HttpResponse('No pudimos preparar Meet. Tu cita sigue confirmada. Cierra esta pestaña y vuelve a pulsar Iniciar Meet para reintentar.', status=503)
    return HttpResponseRedirect(enlace)
