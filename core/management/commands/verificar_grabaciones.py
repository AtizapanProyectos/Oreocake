"""Diagnóstico de solo lectura del almacenamiento de grabaciones y del texto."""
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from core.models import GrabacionSesion


def _punto_montaje(ruta):
    actual = Path(ruta).absolute()
    while True:
        try:
            if os.path.ismount(actual):
                return actual
        except OSError:
            return None
        if actual.parent == actual:
            return None
        actual = actual.parent


class Command(BaseCommand):
    help = (
        "Muestra (sin escribir nada) dónde se guardan las grabaciones, si la "
        "ruta está en un volumen persistente y si los audios de la BD existen."
    )

    def handle(self, *args, **options):
        configurada = os.environ.get("HOPE_GRABACIONES_ROOT")
        raiz = Path(str(settings.GRABACIONES_ROOT))
        volumen = getattr(settings, 'RAILWAY_VOLUME_MOUNT_PATH', None)
        almacen = GrabacionSesion._meta.get_field('audio').storage

        self.stdout.write("== Almacenamiento de grabaciones ==")
        self.stdout.write(f"HOPE_GRABACIONES_ROOT: {configurada or '(no definido)'}")
        self.stdout.write(f"Ruta efectiva: {raiz}")
        self.stdout.write(f"RAILWAY_VOLUME_MOUNT_PATH: {volumen or '(no definido)'}")
        self.stdout.write(f"Volumen montado: {bool(volumen and os.path.ismount(volumen))}")
        self.stdout.write(
            f"Existe: {raiz.exists()} | Escribible: {os.access(raiz, os.W_OK)}"
        )
        montaje = _punto_montaje(raiz)
        self.stdout.write(
            f"Punto de montaje detectado: {montaje or 'ninguno (disco efímero del contenedor)'}"
        )
        if not volumen or not raiz.resolve().is_relative_to(Path(volumen).resolve()):
            self.stdout.write(self.style.WARNING(
                "La ruta de grabaciones no está dentro del volumen configurado. "
                "En Railway, guardar en el disco del contenedor no garantiza persistencia."
            ))
        self.stdout.write('Rutas privadas comprobadas (sin mover ni modificar archivos):')
        for ruta in almacen.raices_lectura():
            self.stdout.write(f"  {ruta} | existe={ruta.is_dir()}")
        self.stdout.write(f"  {settings.MEDIA_ROOT} | compatibilidad multimedia anterior")

        if raiz.exists():
            archivos = 0
            bytes_totales = 0
            for ruta in raiz.rglob("*"):
                if "_modelos_whisper" in ruta.parts:
                    continue
                try:
                    if ruta.is_file():
                        archivos += 1
                        bytes_totales += ruta.stat().st_size
                except OSError:
                    continue
            self.stdout.write(
                f"Audios/documentos en disco: {archivos} ({bytes_totales / (1024 * 1024):.1f} MB)"
            )
            try:
                hijos = sorted(p.name for p in raiz.iterdir())[:25]
                self.stdout.write("Contenido de primer nivel: " + (", ".join(hijos) or "(vacío)"))
            except OSError as error:
                self.stdout.write(f"No se pudo listar el contenido: {error}")

        self.stdout.write("")
        self.stdout.write("== Base de datos ==")
        total = GrabacionSesion.objects.count()
        self.stdout.write(f"Filas GrabacionSesion: {total}")
        encontrados = 0
        faltantes = 0
        errores = 0
        for indice, grabacion in enumerate(GrabacionSesion.objects.only('cita_id', 'audio', 'estado').order_by('-fecha_subida').iterator()):
            try:
                ruta = almacen.ruta_existente(grabacion.audio.name) if grabacion.audio.name else None
                encontrados += bool(ruta)
                faltantes += not bool(ruta)
                resultado = f'OK | {ruta}' if ruta else f'FALTA | {grabacion.audio.name}'
            except OSError as error:
                errores += 1
                resultado = f'ERROR DE LECTURA | {type(error).__name__}'
            if indice < 10:
                self.stdout.write(f"  cita {grabacion.cita_id}: {grabacion.get_estado_display()} | audio={resultado}")
        self.stdout.write(f"Comprobadas todas las filas: encontrados={encontrados} | faltantes={faltantes} | errores={errores}")
        if faltantes:
            self.stdout.write(self.style.WARNING(
                'FALTA significa que no se encontró en las rutas comprobadas; no demuestra que no exista en otro volumen o respaldo.'
            ))

        self.stdout.write("")
        self.stdout.write("== Transcripción en vivo ==")
        clave = "configurada" if os.environ.get("GROQ_API_KEY") else "no configurada"
        self.stdout.write(f"GROQ_API_KEY: {clave}")
