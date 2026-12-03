import os
from pathlib import Path

from django.conf import settings
from django.core.files.storage import FileSystemStorage, default_storage
from django.urls import reverse
from django.utils.deconstruct import deconstructible


@deconstructible
class AlmacenGrabaciones(FileSystemStorage):
    def __init__(self):
        super().__init__(file_permissions_mode=0o600, directory_permissions_mode=0o700)

    @property
    def location(self):
        return os.path.abspath(settings.GRABACIONES_ROOT)

    def raices_lectura(self):
        """Rutas conocidas, sin mover archivos ni cambiar los nombres de la BD."""
        rutas = [Path(self.location)]
        montaje = getattr(settings, 'RAILWAY_VOLUME_MOUNT_PATH', None)
        if montaje and Path(montaje).is_absolute():
            rutas.extend([Path(montaje) / 'grabaciones_privadas', Path(montaje), Path(montaje) / 'media'])
        rutas.append(Path(settings.BASE_DIR) / 'grabaciones_privadas')
        unicas = []
        for ruta in rutas:
            ruta = ruta.resolve()
            if ruta not in unicas:
                unicas.append(ruta)
        return unicas

    def ruta_existente(self, name):
        for raiz in self.raices_lectura():
            almacen = FileSystemStorage(location=raiz)
            if almacen.exists(name):
                return almacen.path(name)
        if default_storage.exists(name):
            return default_storage.path(name)
        return None

    def exists(self, name):
        return self.ruta_existente(name) is not None

    def _save(self, name, content):
        montaje = getattr(settings, 'RAILWAY_VOLUME_MOUNT_PATH', None)
        en_railway = getattr(settings, 'RAILWAY_ENVIRONMENT_ID', None)
        if en_railway or montaje:
            if not montaje or not Path(montaje).is_absolute() or not Path(montaje).is_dir():
                raise OSError('El volumen de grabaciones no está disponible. No se guardará en disco efímero.')
            volumen = Path(montaje).resolve()
            destino = Path(self.location).resolve()
            if not destino.is_relative_to(volumen) or not os.path.ismount(volumen):
                raise OSError('La ruta de grabaciones no pertenece a un volumen montado. Revisa HOPE_GRABACIONES_ROOT.')
        return super()._save(name, content)

    def _open(self, name, mode="rb"):
        # Solo resolver rutas alternativas para lectura, nunca para escribir.
        if mode not in ('rb', 'r'):
            return super()._open(name, mode)
        for raiz in self.raices_lectura():
            try:
                return FileSystemStorage(location=raiz).open(name, mode)
            except FileNotFoundError:
                continue
        return default_storage.open(name, mode)

    def delete(self, name):
        # Borrar únicamente la copia que se leería, si existe.
        for raiz in self.raices_lectura():
            almacen = FileSystemStorage(location=raiz)
            if almacen.exists(name):
                almacen.delete(name)
                return
        default_storage.delete(name)

    def url(self, name):
        raise NotImplementedError("La descarga requiere autorización.")


class AlmacenClinico(FileSystemStorage):
    """Archivos privados del historial, separados del almacén multimedia general."""

    def __init__(self):
        super().__init__(file_permissions_mode=0o600, directory_permissions_mode=0o700)

    @property
    def location(self):
        montaje = getattr(settings, 'RAILWAY_VOLUME_MOUNT_PATH', None)
        if montaje:
            return str(Path(montaje).resolve() / 'notas_clinicas')
        base = getattr(settings, 'GRABACIONES_ROOT', settings.BASE_DIR / 'grabaciones_privadas')
        return str(Path(base).resolve() / 'notas_clinicas')

    def _save(self, name, content):
        montaje = getattr(settings, 'RAILWAY_VOLUME_MOUNT_PATH', None)
        en_railway = getattr(settings, 'RAILWAY_ENVIRONMENT_ID', None)
        if (en_railway or montaje) and (
            not montaje or not Path(montaje).is_absolute() or not Path(montaje).is_dir()
        ):
            raise OSError('No está disponible el volumen de archivos clínicos en Railway.')
        return super()._save(name, content)


@deconstructible
class AlmacenAdjuntosClinicos(AlmacenClinico):
    def _open(self, name, mode='rb'):
        try:
            return super()._open(name, mode)
        except FileNotFoundError:
            return default_storage.open(name, mode)

    def url(self, name):
        return reverse('descargar_adjunto_historial', args=[name])


@deconstructible
class AlmacenTranscripciones(AlmacenClinico):
    def _open(self, name, mode='rb'):
        try:
            return super()._open(name, mode)
        except FileNotFoundError:
            return almacen_grabaciones.open(name, mode)

    def url(self, name):
        return reverse('descargar_transcripcion_historial', args=[name])


almacen_grabaciones = AlmacenGrabaciones()
almacen_adjuntos_clinicos = AlmacenAdjuntosClinicos()
almacen_transcripciones = AlmacenTranscripciones()
