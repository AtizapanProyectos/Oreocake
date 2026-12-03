from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .views import _correo_sospechoso


class RegistroCorreoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.datos = {
            'nombre': 'Paciente', 'email': 'romeroconcepcion434@gmail.com',
            'password': 'Clave-de-prueba', 'telefono': '5512345678',
            'flujo_elegido': 'individual', 'respuestas_json': '{}',
        }

    def test_recepcion_registra_correo_reportado_y_conserva_sesion(self):
        admin = User.objects.create_superuser('recepcion', password='Clave-staff')
        self.client.force_login(admin)
        respuesta = self.client.post(reverse('registro_usuario'), {
            **self.datos, 'origen': 'recepcion',
        })
        self.assertEqual(respuesta.json()['status'], 'success', respuesta.content)
        self.assertEqual(respuesta.json()['redirect_url'], reverse('panel_recepcion'))
        self.assertEqual(int(self.client.session['_auth_user_id']), admin.pk)
        paciente = User.objects.get(email=self.datos['email'])
        self.assertEqual(paciente.perfil.telefono, self.datos['telefono'])
        self.assertTrue(paciente.check_password(self.datos['password']))

    def test_registro_publico_admite_nombre_largo_con_numeros(self):
        respuesta = self.client.post(reverse('registro_usuario'), self.datos)
        self.assertEqual(respuesta.json()['status'], 'success', respuesta.content)
        paciente = User.objects.get(email=self.datos['email'])
        self.assertEqual(int(self.client.session['_auth_user_id']), paciente.pk)

    def test_dominios_desechables_siguen_bloqueados(self):
        for correo in ('persona@mailinator.com', 'persona@sub.mailinator.com'):
            with self.subTest(correo=correo):
                self.assertTrue(_correo_sospechoso(correo))
                respuesta = self.client.post(reverse('registro_usuario'), {
                    **self.datos, 'email': correo,
                })
                self.assertEqual(respuesta.json()['status'], 'error')
        self.assertFalse(User.objects.exists())

    def test_honeypot_y_limite_de_registros_siguen_activos(self):
        respuesta = self.client.post(reverse('registro_usuario'), {
            **self.datos, 'website': 'bot',
        })
        self.assertEqual(respuesta.json()['status'], 'error')
        cache.set('registro:intentos:127.0.0.1', 8)
        respuesta = self.client.post(reverse('registro_usuario'), self.datos)
        self.assertEqual(respuesta.status_code, 429)
        self.assertFalse(User.objects.exists())
