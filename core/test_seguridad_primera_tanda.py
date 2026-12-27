from datetime import time, timedelta
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Cita, EnlaceIPP, PerfilPsicologo, TratamientoPaciente, UsuarioPerfil


class SeguridadPrimeraTandaTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin-prueba')
        self.paciente = User.objects.create_user('paciente-prueba', email='paciente@example.test')
        self.perfil = UsuarioPerfil.objects.create(
            usuario=self.paciente, nombre='Paciente de prueba', historia_clinica='Motivo ficticio',
        )
        self.otro = User.objects.create_user('otro-paciente-prueba')
        self.doctor = User.objects.create_user('doctor-prueba')
        self.psicologo = PerfilPsicologo.objects.create(usuario=self.doctor, cedula_profesional='seguridad-1')
        self.cita = Cita.objects.create(
            paciente=self.paciente, psicologo=self.psicologo, fecha=timezone.localdate() + timedelta(days=1),
            hora=time(10), estado='Confirmada', enlace_meet='https://meet.google.com/solo-pruebas',
        )

    def test_paneles_censo_y_agenda_requieren_administracion(self):
        rutas = [reverse(nombre) for nombre in ('reporte_crecimiento_sesiones', 'exportar_usuarios_reporte',
                                                'api_usuarios_reporte', 'api_stats', 'citas_hoy')]
        for usuario in (None, self.paciente, self.doctor):
            self.client.logout()
            if usuario:
                self.client.force_login(usuario)
            for ruta in rutas:
                self.assertEqual(self.client.get(ruta).status_code, 302, ruta)
        self.client.force_login(self.admin)
        for ruta in rutas:
            self.assertEqual(self.client.get(ruta).status_code, 200, ruta)
        self.assertContains(self.client.get(reverse('exportar_usuarios_reporte')), 'Motivo ficticio')
        filas = self.client.get(reverse('api_usuarios_reporte')).json()['usuarios']
        fila = next(fila for fila in filas if fila['id'] == self.paciente.pk)
        self.assertEqual(fila['motivo'], 'Motivo ficticio')

    def test_guardado_exige_permiso_vigente_y_csrf(self):
        datos = {'paciente_id': self.paciente.pk, 'historia_clinica': 'Cambio autorizado',
                 'recomendaciones_generales': 'Recomendación de prueba'}
        ruta = reverse('guardar_expediente_global')
        tratamiento = TratamientoPaciente.objects.create(
            paciente=self.paciente, tipo_servicio='individual', psicologo_asignado=self.psicologo, activo=False,
        )
        for usuario in (self.paciente, self.otro, self.doctor):
            self.client.force_login(usuario)
            self.assertEqual(self.client.post(ruta, datos).status_code, 403)
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.historia_clinica, 'Motivo ficticio')
        tratamiento.activo = True
        tratamiento.save(update_fields=['activo'])
        seguro = Client(enforce_csrf_checks=True)
        seguro.force_login(self.doctor)
        self.assertEqual(seguro.post(ruta, datos).status_code, 403)
        self.assertEqual(self.client.post(ruta, datos).json()['status'], 'success')
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.historia_clinica, 'Cambio autorizado')
        self.assertEqual(self.perfil.recommendaciones_generales, 'Recomendación de prueba')

    @patch.dict('os.environ', {'HOPE_RECORDATORIOS_TOKEN': 'credencial-solo-pruebas'})
    def test_agenda_del_bot_entrega_enlace_limitado(self):
        ruta = reverse('api_citas_hoy')
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.get(ruta, HTTP_AUTHORIZATION='Bearer incorrecto').status_code, 403)
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.client.logout()
        headers = {'HTTP_AUTHORIZATION': 'Bearer credencial-solo-pruebas'}
        self.assertEqual(self.client.get(reverse('api_stats'), **headers).status_code, 302)
        agenda = self.client.get(ruta, {'fecha_recordatorios': 'manana'}, **headers).json()
        self.assertEqual(len(agenda), 1)
        self.assertEqual(agenda[0]['link_meet'], self.cita.enlace_meet)
        self.assertIn('acceso=', agenda[0]['link_sesion'])
        self.assertEqual(self.client.get(ruta, {'fecha_recordatorios': 'manana'}, **headers).json(), agenda)

    def invitacion(self):
        self.client.force_login(self.admin)
        return self.client.get(reverse('api_citas_hoy'), {'fecha_recordatorios': 'manana'}).json()[0]['link_sesion']

    def test_dos_aperturas_recargas_y_reenvio_al_correo_registrado(self):
        enlace = self.invitacion()
        ruta = reverse('formulario_previo_meet', args=[self.cita.pk])
        self.assertEqual(Client().head(enlace).status_code, 200)
        self.assertEqual(Client().get(enlace).status_code, 200)
        self.assertEqual(EnlaceIPP.objects.get(cita=self.cita).navegadores, [])
        for _ in range(2):
            navegador = Client()
            self.assertContains(navegador.get(enlace), 'Abrir cuestionario')
            self.assertRedirects(navegador.post(enlace, {'accion': 'abrir'}), ruta)
            self.assertContains(navegador.get(ruta), 'Pregunta 8 de 8')
            self.assertRedirects(navegador.get(enlace), ruta)
        tercero = Client()
        self.assertContains(tercero.get(enlace), 'ya se abrió dos veces')
        self.assertContains(tercero.post(enlace, {'accion': 'abrir'}), 'Enviar otro enlace')
        self.assertContains(tercero.post(enlace, {'accion': 'renovar', 'correo': 'otro@example.test'}), 'Enviamos')
        self.assertEqual(mail.outbox[0].to, ['paciente@example.test'])
        nuevo = mail.outbox[0].body.splitlines()[-1]
        self.assertContains(tercero.get(nuevo), 'Abrir cuestionario')
        self.assertNotContains(tercero.get(enlace), 'Abrir cuestionario')
        self.assertEqual(EnlaceIPP.objects.get(cita=self.cita).navegadores, [])

    def test_enlace_vencido_o_cancelado_y_acceso_del_psicologo(self):
        enlace = self.invitacion()
        otro = Client()
        otro.force_login(self.otro)
        self.assertContains(otro.get(enlace), 'corresponde a otra cuenta')
        self.client.force_login(self.doctor)
        self.assertRedirects(self.client.get(urlsplit(enlace).path), self.cita.enlace_meet, fetch_redirect_response=False)
        futuro = timezone.now() + timedelta(days=3)
        with patch('core.enlaces_ipp.timezone.now', return_value=futuro):
            self.assertContains(Client().get(enlace), 'Ya terminó el plazo')
        self.cita.estado = 'Cancelada'
        self.cita.save(update_fields=['estado'])
        self.assertContains(Client().get(enlace), 'Ya terminó el plazo')
