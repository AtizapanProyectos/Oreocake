from pathlib import PurePosixPath

from django.http import FileResponse, Http404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .models import ComprobanteTransferencia, ConsentimientoInformado
from .permisos_clinicos import documentos_visibles


@never_cache
@require_safe
def descargar_media_clinica(request, nombre):
    usuario = request.user
    if not usuario.is_authenticated:
        raise Http404
    carpeta = PurePosixPath(nombre).parts[0]
    if carpeta == 'consentimientos':
        registros = ConsentimientoInformado.objects.filter(archivo_pdf=nombre)
        if not usuario.is_superuser:
            registros = registros.filter(paciente=usuario)
        registro = registros.first()
        archivo = registro.archivo_pdf if registro else None
    elif carpeta == 'repositorio_clinico':
        registro = documentos_visibles(usuario).filter(archivo=nombre).first()
        archivo = registro.archivo if registro else None
    else:
        registros = ComprobanteTransferencia.objects.filter(imagen=nombre)
        if not usuario.is_superuser and not usuario.has_perm('core.view_comprobantetransferencia'):
            registros = registros.filter(cita__paciente=usuario)
        registro = registros.first()
        archivo = registro.imagen if registro else None
    if not archivo:
        raise Http404
    try:
        respuesta = FileResponse(archivo.open('rb'), as_attachment=True, filename=PurePosixPath(nombre).name)
    except (FileNotFoundError, OSError):
        raise Http404 from None
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta
