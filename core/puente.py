"""Cobertura unilateral hasta el 31/12/2026. HOPE_PUENTE_AGENDA=0 la desactiva."""
import os
from datetime import date, datetime, timedelta

from django.utils import timezone

from .models import (Cita, EventoAuditoria, PerfilPsicologo, TratamientoPaciente,
                     UsuarioPerfil)

YAZMIN = 30
MICHELLE = 20
CUENTAS = {YAZMIN: 'psi.yrivera@espaciohope.com', MICHELLE: 'psi.msanchez@espaciohope.com'}


def profesionales(perfil, hoy=None):
    if not perfil:
        return []
    propios = [perfil.pk]
    if (perfil.pk != YAZMIN or (hoy or timezone.localdate()) > date(2026, 12, 31)
            or os.getenv('HOPE_PUENTE_AGENDA', '1') != '1'):
        return propios
    perfiles = PerfilPsicologo.objects.filter(pk__in=CUENTAS, usuario__is_active=True).select_related('usuario')
    validos = {p.pk: (p.usuario.email or p.usuario.username).strip().lower() for p in perfiles}
    return [YAZMIN, MICHELLE] if validos == CUENTAS else propios


def ids(usuario):
    return profesionales(getattr(usuario, 'perfil_psicologo', None))


def atiende(usuario, cita):
    return cita.psicologo_id in ids(usuario)


def vinculado(paciente, equipo):
    return (TratamientoPaciente.objects.filter(paciente=paciente, psicologo_asignado_id__in=equipo).exists()
            or Cita.objects.filter(paciente=paciente, psicologo_id__in=equipo).exists()
            or UsuarioPerfil.objects.filter(usuario=paciente, psicologo_asignado_id__in=equipo).exists())


def registrar(usuario, accion, paciente, **datos):
    if len(ids(usuario)) == 2:
        EventoAuditoria.objects.create(usuario=usuario, accion='puente.' + accion,
                                       detalles={'paciente_id': paciente.pk, **datos})


def agregar_ocupacion(perfil, desde, hasta, intervalos):
    if MICHELLE not in profesionales(perfil)[1:]:
        return
    citas = Cita.objects.filter(psicologo_id=MICHELLE, fecha__range=(desde - timedelta(days=1),
                                hasta + timedelta(days=1))).exclude(estado__in=['Cancelada', 'No asistió'])
    for fecha, hora in citas.values_list('fecha', 'hora'):
        inicio = datetime.combine(fecha, hora)
        fin = inicio + timedelta(hours=1)
        intervalos.setdefault(fecha, []).append((inicio, fin))
        if fin.date() != fecha:
            intervalos.setdefault(fin.date(), []).append((inicio, fin))
