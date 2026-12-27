from datetime import datetime, time, timedelta
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlsafe_base64_encode

from .models import (Cita, ConsentimientoInformado, DocumentoRepositorioClinico, PerfilPsicologo,
                     ReporteClinicoPDF, RespuestaFormularioOrganica, TratamientoPaciente)


class SeguridadClinicaTests(TestCase):
    def setUp(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(GRABACIONES_ROOT=carpeta, RAILWAY_VOLUME_MOUNT_PATH=None))
        self.paciente = User.objects.create_user('paciente')
        self.otro = User.objects.create_user('otro')
        self.medico = User.objects.create_user('terapeuta')
        self.psicologo = PerfilPsicologo.objects.create(usuario=self.medico, cedula_profesional='seguridad-2')
        self.tratamiento = TratamientoPaciente.objects.create(
            paciente=self.paciente, psicologo_asignado=self.psicologo, tipo_servicio='individual',
        )

    def test_descargas_de_consentimiento_repositorio_y_pdf_legacy(self):
        consentimiento = ConsentimientoInformado.objects.create(
            paciente=self.paciente, nombre_firmante='Firma ficticia', archivo_pdf=ContentFile(b'PDF', name='ficticio.pdf'),
        )
        doc = DocumentoRepositorioClinico.objects.create(
            paciente=self.paciente, psicologo=self.psicologo, titulo='Archivo ficticio', categoria='otros',
            archivo=ContentFile(b'TEXTO', name='ficticio.txt'),
        )
        cita = Cita.objects.create(paciente=self.paciente, psicologo=self.psicologo, fecha=timezone.localdate(), hora=time(10))
        nombre = default_storage.save('reportes_sesiones/historico.pdf', ContentFile(b'PDF antiguo'))
        ReporteClinicoPDF.objects.create(cita=cita, paciente=self.paciente, psicologo=self.psicologo,
                                         tipo_destinatario='paciente', archivo_pdf=nombre)
        ruta_pdf = reverse('descargar_reporte_pdf_cita', args=[cita.pk, 'paciente'])
        for ruta in (consentimiento.archivo_pdf.url, doc.archivo.url, default_storage.url(nombre)):
            self.assertEqual(self.client.get(ruta).status_code, 404)
        self.client.force_login(self.paciente)
        self._descarga(consentimiento.archivo_pdf.url, b'PDF')
        self.assertEqual(self.client.get(doc.archivo.url).status_code, 404)
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(consentimiento.archivo_pdf.url).status_code, 404)
        self.client.force_login(self.medico)
        self._descarga(doc.archivo.url, b'TEXTO')
        self.tratamiento.activo = False
        self.tratamiento.save(update_fields=['activo'])
        self.assertEqual(self.client.get(doc.archivo.url).status_code, 404)
        self.client.force_login(User.objects.create_superuser('direccion'))
        self.assertEqual(self.client.get(default_storage.url(nombre)).status_code, 404)
        self._descarga(ruta_pdf, b'PDF antiguo')

    def _descarga(self, ruta, contenido):
        respuesta = self.client.get(ruta)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn('private', respuesta['Cache-Control'])
        self.assertEqual(b''.join(respuesta.streaming_content), contenido)
        respuesta.close()

    @patch('core.views.Groq')
    def test_ipp_exige_asignacion_y_limita_el_servicio(self, groq):
        for hora, servicio, puntaje in ((9, 'individual', 30), (10, 'pareja', 40)):
            cita = Cita.objects.create(paciente=self.paciente, psicologo=self.psicologo, fecha=timezone.localdate(),
                                       hora=time(hora), tipo_sesion=servicio)
            RespuestaFormularioOrganica.objects.create(cita=cita, paciente=self.paciente, puntaje=puntaje)
        self.client.force_login(self.medico)
        ruta = reverse('analizar_grafica_ipp', args=[self.paciente.pk])
        self.assertEqual(self.client.get(ruta).status_code, 405)
        seguro = Client(enforce_csrf_checks=True)
        seguro.force_login(self.medico)
        self.assertEqual(seguro.post(ruta).status_code, 403)
        self.assertEqual(self.client.post(reverse('analizar_grafica_ipp', args=[self.otro.pk])).status_code, 403)
        groq.assert_not_called()
        crear = groq.return_value.chat.completions.create
        crear.return_value = self._respuesta_ia('<h3 title="Ejemplo">Progreso</h3><a href="/">Texto</a>')
        respuesta = self.client.post(ruta).json()
        self.assertEqual(respuesta['analisis'], '<h3>Progreso</h3>Texto')
        prompt = crear.call_args.kwargs['messages'][0]['content']
        self.assertIn('50% de Bienestar', prompt)
        self.assertNotIn('75% de Bienestar', prompt)
        self.tratamiento.activo = False
        self.tratamiento.save(update_fields=['activo'])
        self.assertEqual(self.client.post(ruta).status_code, 403)

    @patch.dict('os.environ', {'GROQ_API_KEY': 'solo-pruebas'})
    @patch('core.views.Groq')
    def test_repositorio_sin_asignaciones_no_envia_consentimientos_ajenos(self, groq):
        self.tratamiento.delete()
        ConsentimientoInformado.objects.create(paciente=self.paciente, nombre_firmante='Firma privada ficticia')
        DocumentoRepositorioClinico.objects.create(es_institucional=True, titulo='Formato institucional', categoria='otros')
        crear = groq.return_value.chat.completions.create
        crear.return_value = self._respuesta_ia('<p>Formato disponible.</p>')
        self.client.force_login(self.medico)
        ruta = reverse('consultar_repositorio_groq')
        consulta = {'consulta': 'consentimiento'}
        self.assertEqual(self.client.post(ruta, {**consulta, 'paciente_id': str(self.paciente.pk)},
                                          content_type='application/json').status_code, 403)
        groq.assert_not_called()
        self.assertEqual(self.client.post(ruta, consulta, content_type='application/json').status_code, 200)
        prompt = crear.call_args.kwargs['messages'][1]['content']
        self.assertIn('Formato institucional', prompt)
        self.assertNotIn('Firma privada ficticia', prompt)

    @staticmethod
    def _respuesta_ia(texto):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=texto))])


class SeguridadAccesoTests(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user('cuenta', email='cuenta@example.test', password='ClaveInicial-79Nopal')

    def test_login_requiere_csrf_y_comparte_limite_por_cuenta(self):
        ruta = reverse('login_usuario')
        datos = {'login_email': self.usuario.email, 'login_password': 'Incorrecta'}
        seguro = Client(enforce_csrf_checks=True)
        self.assertEqual(seguro.post(ruta, datos).status_code, 403)
        profesional = reverse('admindoc_login')
        for _ in range(15):
            self.assertEqual(self.client.post(ruta, datos).json()['error_type'], 'invalid')
        respuesta = self.client.post(profesional, {**datos, 'login_email': 'CUENTA', 'login_password': 'ClaveInicial-79Nopal'})
        self.assertEqual(respuesta.status_code, 429)
        ahora = timezone.now()
        with patch('core.acceso_cuentas.timezone.now', return_value=ahora + timedelta(minutes=16)):
            self.assertEqual(self.client.post(ruta, {**datos, 'login_password': 'ClaveInicial-79Nopal'}).json()['status'], 'success')

    def test_recuperacion_valida_contrasena_y_token_de_un_solo_uso(self):
        solicitar = reverse('solicitar_recuperacion')
        seguro = Client(enforce_csrf_checks=True)
        self.assertEqual(seguro.post(solicitar, {'email': self.usuario.email}).status_code, 403)
        self.assertEqual(self.client.post(solicitar, {'email': self.usuario.email}).json(), {'status': 'success'})
        self.assertEqual(mail.outbox[0].to, [self.usuario.email])
        url = next(linea for linea in mail.outbox[0].body.splitlines() if linea.startswith('http'))
        ruta = urlsplit(url).path
        confirmacion = self.client.get(ruta)
        self.assertIn('set-password', confirmacion['Location'])
        self.assertEqual(confirmacion['Referrer-Policy'], 'no-referrer')
        formulario = confirmacion['Location']
        fail = self.client.post(formulario, {'new_password1': '12345', 'new_password2': '12345'})
        self.assertTrue(fail.context['form'].errors)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.check_password('ClaveInicial-79Nopal'))
        datos = {'new_password1': 'Papel-Coral-81Rio', 'new_password2': 'Papel-Coral-81Rio'}
        self.assertEqual(self.client.post(formulario, datos).status_code, 302)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.check_password(datos['new_password1']))
        self.assertFalse(self.client.get(ruta).context['validlink'])

    def test_token_de_recuperacion_expira_en_quince_minutos(self):
        inicio = datetime(2026, 1, 1, 10)
        with patch.object(default_token_generator, '_now', return_value=inicio):
            token = default_token_generator.make_token(self.usuario)
        ruta = reverse('resetear_password_form', args=[urlsafe_base64_encode(str(self.usuario.pk).encode()), token])
        with patch.object(default_token_generator, '_now', return_value=inicio + timedelta(minutes=14)):
            self.assertEqual(self.client.get(ruta).status_code, 302)
        with patch.object(default_token_generator, '_now', return_value=inicio + timedelta(minutes=16)):
            self.assertFalse(Client().get(ruta).context['validlink'])
