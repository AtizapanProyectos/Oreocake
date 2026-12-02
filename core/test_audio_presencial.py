import io
import tempfile
import wave
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Cita, GrabacionSesion, HistorialClinico, PerfilPsicologo
from .transcripcion_audio import CLAVE, _extraer_fragmento


class LimiteProveedor(Exception):
    status_code = 429
    response = SimpleNamespace(headers={'retry-after': '120'})


@patch.dict('os.environ', {'GROQ_API_KEY': 'solo-pruebas'})
class AudioPresencialTests(TestCase):
    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        ajustes = override_settings(GRABACIONES_ROOT=carpeta.name)
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        self.doctor = User.objects.create_user('doctor-audio')
        self.psicologo = PerfilPsicologo.objects.create(usuario=self.doctor, cedula_profesional='audio-test')
        self.paciente = User.objects.create_user('paciente-audio')
        ayer = timezone.localtime() - timedelta(days=1)
        self.cita = Cita.objects.create(paciente=self.paciente, psicologo=self.psicologo,
                                       fecha=ayer.date(), hora=ayer.time(), modalidad='Presencial')
        self.grabacion = GrabacionSesion.objects.create(cita=self.cita, psicologo=self.psicologo,
            audio=ContentFile(b'0123456789' * 220000, name='sesion.wav'), formato='wav')
        self.url = reverse('transcribir_audio_guardado', args=[self.cita.pk])
        self.audio = reverse('audio_grabacion_sesion', args=[self.cita.pk])
        self.client.force_login(self.doctor)

    def paso(self, paso=0, **datos):
        return self.client.post(self.url, {'version_audio': self.grabacion.audio.name,
            'paso': paso, **datos}, content_type='application/json')

    def test_reproduccion_parcial_sufijo_y_limite_por_respuesta(self):
        respuesta = self.client.get(self.audio, HTTP_RANGE='bytes=3-7')
        self.assertEqual(respuesta.status_code, 206)
        self.assertEqual(respuesta['Content-Range'], 'bytes 3-7/2200000')
        self.assertEqual(b''.join(respuesta.streaming_content), b'34567')
        respuesta = self.client.get(self.audio, HTTP_RANGE='bytes=-3')
        self.assertEqual(b''.join(respuesta.streaming_content), b'789')
        respuesta = self.client.get(self.audio, HTTP_RANGE='bytes=0-')
        self.assertEqual(respuesta.status_code, 206)
        self.assertEqual(len(b''.join(respuesta.streaming_content)), 1024 * 1024)
        self.assertIn('private', respuesta['Cache-Control'])

    def test_audio_completo_cierre_y_rangos_invalidos(self):
        respuesta = self.client.get(self.audio)
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(hasattr(respuesta, 'file_to_stream'))  # No usa sendfile.
        self.assertEqual(len(b''.join(respuesta.streaming_content)), 2200000)
        respuesta.close()
        for rango in ('bytes=2200000-', 'bytes=9-2', 'bytes=-0', 'bytes=0-1,8-9', 'bytes=-'):
            respuesta = self.client.get(self.audio, HTTP_RANGE=rango)
            self.assertEqual(respuesta.status_code, 416, rango)
            self.assertEqual(respuesta['Content-Range'], 'bytes */2200000')

    @patch('core.transcripcion_audio._transcribir', return_value='Texto completo de la sesión')
    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    def test_audio_aisla_permisos_csrf_y_version(self, extraer, transcribir):
        seguro = Client(enforce_csrf_checks=True)
        seguro.force_login(self.doctor)
        self.assertEqual(seguro.post(self.url, {}, content_type='application/json').status_code, 403)
        self.assertEqual(self.paso(version_audio='antigua').status_code, 409)
        for valor in (-1, 720, '0', True):
            self.assertEqual(self.paso(paso=valor).status_code, 400)
        self.client.force_login(self.paciente)
        for url in (self.url, self.audio):
            self.assertEqual(self.client.get(url).status_code, 404)
        extraer.assert_not_called()
        transcribir.assert_not_called()

    @patch('core.transcripcion_audio._transcribir', side_effect=['Inicio de la sesión.', LimiteProveedor(), 'Cierre de la sesión.'])
    @patch('core.transcripcion_audio._extraer_fragmento', side_effect=[(b'wav', 1920000, False), (b'wav', 100, True), (b'wav', 100, True)])
    def test_reanuda_tras_cuota_sin_duplicar_y_guarda_antes_de_generar_notas(self, extraer, transcribir):
        primero = self.paso().json()
        self.assertEqual((primero['paso'], primero['completa']), (1, False))
        self.assertEqual(self.paso().json()['paso'], 1)  # respuesta perdida: no repite Groq
        self.assertEqual(transcribir.call_count, 1)
        self.assertEqual(self.client.get(self.url).json()['paso'], 1)
        error = self.paso(1)
        self.assertEqual(error.status_code, 429)
        self.assertEqual(error['Retry-After'], '120')
        self.grabacion.refresh_from_db()
        self.assertIsNone(self.grabacion.intento_iniciado)
        self.assertEqual(self.grabacion.notas_generadas[CLAVE]['paso'], 1)
        final = self.paso(1).json()
        self.assertTrue(final['completa'])
        self.assertTrue(final['guardada'])
        self.assertEqual(final['transcripcion'], 'Inicio de la sesión.\nCierre de la sesión.')
        self.assertEqual(self.paso(1).json(), final)
        self.grabacion.refresh_from_db()
        self.assertEqual(self.grabacion.transcripcion_audio, self.grabacion.audio.name)
        self.assertFalse(HistorialClinico.objects.filter(cita=self.cita).exists())

    @patch('core.transcripcion_audio._transcribir', return_value='Transcripción recuperada')
    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    def test_conserva_texto_y_notas_manuales(self, extraer, transcribir):
        self.grabacion.asociar_transcripcion('Corrección manual')
        self.grabacion.save()
        nota = HistorialClinico.objects.create(cita=self.cita, paciente=self.paciente,
            psicologo=self.psicologo, notas_sesion='Bitácora del terapeuta')
        respuesta = self.paso().json()
        self.assertFalse(respuesta['guardada'])
        self.assertEqual(respuesta['transcripcion'], 'Transcripción recuperada')
        self.grabacion.refresh_from_db()
        nota.refresh_from_db()
        self.assertEqual(self.grabacion.transcripcion, 'Corrección manual')
        self.assertEqual(nota.notas_sesion, 'Bitácora del terapeuta')

    @patch('core.transcripcion_audio._transcribir', return_value='Relato de la sesión presencial')
    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    @patch('core.transcripcion_navegador._solicitar', return_value='{"notas_sesion":"Borrador para revisión clínica"}')
    def test_audio_recuperado_llega_al_borrador_y_no_completa_la_cita(self, solicitar, extraer, transcribir):
        self.assertEqual(self.paso().status_code, 200)
        texto_url = reverse('notas_texto_grabacion', args=[self.cita.pk])
        datos = self.client.get(texto_url + '?expediente=1').json()
        self.assertEqual(datos['transcripcion'], 'Relato de la sesión presencial')
        respuesta = self.client.post(texto_url, {'accion':'generar',
            'version_audio':datos['version_audio'], 'revision':datos['revision']}, content_type='application/json')
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        nota = HistorialClinico.objects.get(cita=self.cita)
        self.assertEqual(nota.notas_sesion, 'Borrador para revisión clínica')
        self.assertTrue(nota.pendiente_revision_audio)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, 'Confirmada')
        self.assertFalse(self.cita.reporte_enviado)

    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    def test_reemplazo_de_audio_descarta_respuesta_y_progreso_anterior(self, extraer):
        def reemplazar(wav):
            GrabacionSesion.objects.filter(pk=self.grabacion.pk).update(audio='nuevo.wav', intento_iniciado=None)
            return 'Texto del audio anterior'
        with patch('core.transcripcion_audio._transcribir', side_effect=reemplazar):
            self.assertEqual(self.paso().status_code, 409)
        self.assertEqual(self.client.get(self.url).json()['paso'], 0)
        self.grabacion.refresh_from_db()
        self.assertEqual(self.grabacion.transcripcion, '')

    def test_grabadora_y_expediente_ofrecen_recuperacion_con_audio_sin_texto(self):
        # El mismo snippet que carga panel_doctor.html, sin depender de su worktree.
        from django.template.loader import render_to_string
        contenido = render_to_string('snippets/grabadora_sesion.html', {'cita':self.cita})
        self.assertIn('Transcribir audio guardado', contenido)
        self.assertIn('preload="none"', contenido)
        self.assertIn(self.url, contenido)
        contenido = render_to_string('snippets/analisis_grabacion_clinica.html', {'cita':self.cita})
        self.assertIn('data-texto-audio', contenido)
        self.assertIn(self.url, contenido)

    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    def test_rechaza_resultado_si_otro_usuario_cambia_el_texto(self, extraer):
        def cambiar(wav):
            GrabacionSesion.objects.filter(pk=self.grabacion.pk).update(transcripcion='Corrección concurrente')
            return 'Respuesta anterior'
        with patch('core.transcripcion_audio._transcribir', side_effect=cambiar):
            self.assertEqual(self.paso().status_code, 409)
        self.grabacion.refresh_from_db()
        self.assertEqual(self.grabacion.transcripcion, 'Corrección concurrente')
        self.assertIsNone(self.grabacion.intento_iniciado)

    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'wav', 100, True))
    def test_reserva_impide_dos_llamadas_y_permite_recuperar_proceso_interrumpido(self, extraer):
        self.grabacion.intento_iniciado = timezone.now()
        self.grabacion.save()
        self.assertEqual(self.paso().status_code, 409)
        extraer.assert_not_called()
        GrabacionSesion.objects.filter(pk=self.grabacion.pk).update(intento_iniciado=timezone.now()-timedelta(minutes=2))
        with patch('core.transcripcion_audio._transcribir', return_value='Texto recuperado'):
            self.assertEqual(self.paso().status_code, 200)

    @patch('core.transcripcion_audio._transcribir')
    @patch('core.transcripcion_audio._extraer_fragmento', return_value=(b'', 0, True))
    def test_sin_audio_reconocible_no_crea_notas(self, extraer, transcribir):
        self.assertEqual(self.paso().status_code, 422)
        transcribir.assert_not_called()
        self.grabacion.refresh_from_db()
        self.assertEqual(self.grabacion.transcripcion, '')

    @patch('core.transcripcion_audio._extraer_fragmento', side_effect=RuntimeError('ffmpeg_no_disponible'))
    def test_dependencia_faltante_no_deja_spinner_ni_reserva(self, extraer):
        respuesta = self.paso()
        self.assertEqual(respuesta.status_code, 503)
        self.assertIn('Contacta a administración', respuesta.json()['mensaje'])
        self.grabacion.refresh_from_db()
        self.assertIsNone(self.grabacion.intento_iniciado)

    @patch('core.transcripcion_audio.shutil.which', return_value='/bin/ffmpeg')
    @patch('core.transcripcion_audio.subprocess.run', return_value=SimpleNamespace(stdout=b'\0' * 32000))
    def test_conversion_usa_archivo_privado_y_tiempo_acotado(self, ejecutar, which):
        wav, cantidad, fin = _extraer_fragmento(self.grabacion, 2)
        self.assertEqual(cantidad, 32000)
        self.assertTrue(fin)
        with wave.open(io.BytesIO(wav), 'rb') as audio:
            self.assertEqual((audio.getnchannels(), audio.getframerate(), audio.getnframes()), (1, 16000, 16000))
        args, opciones = ejecutar.call_args
        self.assertIn('120', args[0])
        self.assertEqual(opciones['timeout'], 10)
        self.assertNotIn('shell', opciones)

    @patch('groq.Groq')
    def test_cuota_en_fragmentos_y_notas_devuelve_error_explicito(self, groq):
        from django.core.files.uploadedfile import SimpleUploadedFile
        groq.return_value.audio.transcriptions.create.side_effect = LimiteProveedor()
        respuesta = self.client.post(reverse('transcribir_fragmento', args=[self.cita.pk]),
            {'audio': SimpleUploadedFile('fragmento.webm', b'audio', content_type='audio/webm')})
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(respuesta.json()['reintentar_en'], 120)
        self.grabacion.asociar_transcripcion('Texto para notas')
        self.grabacion.save()
        with patch('core.transcripcion_navegador._solicitar', side_effect=LimiteProveedor()):
            respuesta = self.client.post(reverse('notas_texto_grabacion', args=[self.cita.pk]),
                {'accion':'generar', 'version_audio':self.grabacion.audio.name}, content_type='application/json')
        self.assertEqual(respuesta.status_code, 429)
        self.assertFalse(HistorialClinico.objects.filter(cita=self.cita).exists())
