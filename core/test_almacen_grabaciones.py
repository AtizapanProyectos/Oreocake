import io
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.exceptions import SuspiciousFileOperation
from django.test import SimpleTestCase, TestCase, override_settings

from hope_project.rutas_archivos import raiz_grabaciones
from .almacen_grabaciones import AlmacenGrabaciones


class AlmacenGrabacionesTests(SimpleTestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.base = Path(temporal.name)
        self.volumen = self.base / 'volumen'
        self.volumen.mkdir()
        self.raiz = self.volumen / 'grabaciones_privadas'
        ajustes = override_settings(BASE_DIR=self.base, GRABACIONES_ROOT=self.raiz,
            MEDIA_ROOT=self.base / 'media', RAILWAY_VOLUME_MOUNT_PATH=str(self.volumen),
            RAILWAY_ENVIRONMENT_ID='railway-prueba')
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        self.almacen = AlmacenGrabaciones()
        self.nombre = 'grabaciones_sesiones/2026/11/sesion.webm'

    def archivo(self, raiz, contenido=b'audio anterior'):
        ruta = raiz / self.nombre
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(contenido)
        return ruta

    def test_configuracion_usa_volumen_y_respeta_ruta_explicita(self):
        self.assertEqual(raiz_grabaciones('/app', {}), Path('/app/grabaciones_privadas'))
        entorno = {'RAILWAY_VOLUME_MOUNT_PATH':'/datos'}
        self.assertEqual(raiz_grabaciones('/app', entorno), Path('/datos/grabaciones_privadas'))
        entorno['HOPE_GRABACIONES_ROOT'] = '/datos/privado'
        self.assertEqual(raiz_grabaciones('/app', entorno), Path('/datos/privado'))

    def test_reproduce_archivo_en_cada_ruta_historica_y_exists_coincide(self):
        for raiz in [self.raiz, self.volumen, self.volumen / 'media',
                     self.base / 'grabaciones_privadas', self.base / 'media']:
            with self.subTest(raiz=raiz):
                ruta = self.archivo(raiz)
                self.assertTrue(self.almacen.exists(self.nombre))
                self.assertEqual(Path(self.almacen.ruta_existente(self.nombre)), ruta)
                with self.almacen.open(self.nombre) as audio:
                    self.assertEqual(audio.read(), b'audio anterior')
                ruta.unlink()
        self.assertFalse(self.almacen.exists(self.nombre))
        with self.assertRaises(FileNotFoundError):
            self.almacen.open(self.nombre)

    def test_archivos_anteriores_no_se_mueven_ni_sobrescriben(self):
        anterior = self.archivo(self.volumen)
        with patch('core.almacen_grabaciones.os.path.ismount', return_value=True):
            nuevo = self.almacen.save(self.nombre, ContentFile(b'audio nuevo'))
        self.assertNotEqual(nuevo, self.nombre)
        self.assertEqual(anterior.read_bytes(), b'audio anterior')
        self.assertTrue((self.raiz / nuevo).is_file())

    def test_rechaza_railway_sin_volumen_o_con_ruta_fuera_del_volumen(self):
        casos = [dict(RAILWAY_VOLUME_MOUNT_PATH=None),
                 dict(RAILWAY_VOLUME_MOUNT_PATH=str(self.base/'no-montado')),
                 dict(GRABACIONES_ROOT=self.base/'efimero'),
                 dict(GRABACIONES_ROOT=self.base/'volumen-parecido')]
        for ajustes in casos:
            with self.subTest(ajustes=ajustes), override_settings(**ajustes), \
                 patch('core.almacen_grabaciones.os.path.ismount', return_value=True):
                with self.assertRaises(OSError):
                    self.almacen.save(self.nombre, ContentFile(b'nuevo'))
        self.assertFalse(self.raiz.exists())

    def test_carpeta_normal_no_se_confunde_con_volumen_montado(self):
        with patch('core.almacen_grabaciones.os.path.ismount', return_value=False):
            with self.assertRaises(OSError):
                self.almacen.save(self.nombre, ContentFile(b'nuevo'))
        self.assertFalse(self.raiz.exists())

    def test_desarrollo_local_sigue_funcionando(self):
        with override_settings(RAILWAY_VOLUME_MOUNT_PATH=None, RAILWAY_ENVIRONMENT_ID=None):
            nombre = self.almacen.save(self.nombre, ContentFile(b'audio local'))
        with self.almacen.open(nombre) as archivo:
            self.assertEqual(archivo.read(), b'audio local')

    def test_no_admite_rutas_fuera_del_almacen(self):
        for nombre in ['../fuera.webm', str(self.base/'fuera.webm')]:
            with self.assertRaises(SuspiciousFileOperation):
                self.almacen.open(nombre)


class DiagnosticoGrabacionesTests(TestCase):
    def test_comando_de_solo_lectura_muestra_volumen_y_resumen(self):
        with tempfile.TemporaryDirectory() as ruta, override_settings(
            BASE_DIR=Path(ruta), GRABACIONES_ROOT=Path(ruta)/'privado',
            MEDIA_ROOT=Path(ruta)/'media', RAILWAY_VOLUME_MOUNT_PATH=None):
            salida = io.StringIO()
            call_command('verificar_grabaciones', stdout=salida)
            self.assertIn('Volumen montado: False', salida.getvalue())
            self.assertIn('encontrados=0 | faltantes=0 | errores=0', salida.getvalue())
            self.assertEqual(list(Path(ruta).iterdir()), [])
