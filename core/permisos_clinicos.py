from django.contrib.auth.models import User
from django.db.models import Exists, OuterRef, Q

from .models import DocumentoRepositorioClinico, TratamientoPaciente


def pacientes_asignados(psicologo):
    individual_explicito = TratamientoPaciente.objects.filter(
        paciente_id=OuterRef('pk'), tipo_servicio='individual',
    )
    return User.objects.alias(individual_explicito=Exists(individual_explicito)).filter(
        Q(tratamientos__psicologo_asignado=psicologo, tratamientos__activo=True)
        | Q(individual_explicito=False, perfil__psicologo_asignado=psicologo)
    ).distinct()


def administra_repositorio(usuario):
    return usuario.is_authenticated and (usuario.is_superuser or usuario.is_staff)


def documentos_visibles(usuario):
    documentos = DocumentoRepositorioClinico.objects.all()
    if administra_repositorio(usuario):
        return documentos
    psicologo = getattr(usuario, 'perfil_psicologo', None)
    if psicologo is None:
        return documentos.none()
    return documentos.filter(
        Q(es_institucional=True, paciente__isnull=True)
        | Q(paciente__in=pacientes_asignados(psicologo))
    )
