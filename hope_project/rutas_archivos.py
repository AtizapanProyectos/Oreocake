"""Resolución de rutas sin cargar Django ni conectarse a la base de datos."""
import os
from pathlib import Path


def raiz_grabaciones(base_dir, entorno=None):
    entorno = os.environ if entorno is None else entorno
    explicita = entorno.get('HOPE_GRABACIONES_ROOT')
    if explicita:
        return Path(explicita)
    montaje = entorno.get('RAILWAY_VOLUME_MOUNT_PATH')
    if montaje:
        return Path(montaje) / 'grabaciones_privadas'
    return Path(base_dir) / 'grabaciones_privadas'
