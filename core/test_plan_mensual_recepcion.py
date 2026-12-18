from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(PAYPAL_CLIENT_ID='prueba', PAYPAL_CLIENT_SECRET='simulado', PAYPAL_MODE='sandbox')
class PlanMensualRecepcionTests(TestCase):
    def test_agendador_ofrece_plan_administrativo_en_ambas_modalidades(self):
        self.client.force_login(User.objects.create_superuser('recepcion-plan'))
        for modalidad in ('online', 'presencial'):
            with self.subTest(modalidad=modalidad):
                respuesta = self.client.get(reverse('recepcion_agendar_cita'), {'modalidad': modalidad})
                self.assertContains(respuesta, 'Plan mensual · 4 citas')
                self.assertContains(respuesta, 'Elegir las 4 fechas del paciente')
                self.assertContains(respuesta, 'sin generar un cobro')
                self.assertContains(respuesta, 'id="pm-dialog"', count=1)
                self.assertContains(respuesta, 'data-admin="true"')
                self.assertContains(respuesta, reverse('recepcion_plan_reservar'))
                self.assertContains(respuesta, 'js/plan_mensual.js', count=1)
                self.assertNotContains(respuesta, 'id="pm-paypal-botones"')

    def test_paciente_no_puede_abrir_agendador_de_recepcion(self):
        self.client.force_login(User.objects.create_user('paciente-plan'))
        respuesta = self.client.get(reverse('recepcion_agendar_cita'))
        self.assertEqual(respuesta.status_code, 302)
