from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        from django.db.models.signals import pre_delete
        from .models import Cita
        from .fondo_donaciones import antes_de_eliminar
        pre_delete.connect(antes_de_eliminar, sender=Cita, dispatch_uid='devolver_fondo_al_eliminar_cita')
