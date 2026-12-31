from datetime import date, time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import InscripcionTaller, Taller
from .planes_mensuales import _configuracion
from .views import calcular_precio_sesion


class TarifasHopeTests(TestCase):
    @patch('core.tarifas_hope.timezone.localdate', return_value=date(2027, 1, 1))
    def test_tarifas_de_citas_y_paquetes_2027(self, hoy):
        casos = [('individual', 'En línea', None, 131, 400),
                 ('individual', 'Presencial', None, 131, 520),
                 ('pareja', 'En línea', None, 240, 960),
                 ('familiar', 'Presencial', 3, 360, 1440)]
        for servicio, modalidad, integrantes, sesion, paquete in casos:
            with self.subTest(servicio=servicio, modalidad=modalidad, integrantes=integrantes):
                cotizacion = self.client.get(reverse('calcular_precio_sesion'), {
                    'tipo_sesion': servicio, 'modalidad': modalidad, 'integrantes_familia': integrantes or '',
                }).json()
                self.assertEqual(cotizacion['total'], sesion)
                self.assertEqual(cotizacion['comision'], 0)
                self.assertEqual(_configuracion(dict(tipo_servicio=servicio, modalidad=modalidad,
                                                     integrantes_familia=integrantes))[-1], Decimal(paquete))
        self.assertEqual(calcular_precio_sesion('individual', convenio='beneficios')['total'], 110)

    @patch('core.tarifas_hope.timezone.localdate', return_value=date(2026, 12, 31))
    def test_tarifas_previas_al_corte(self, hoy):
        for modalidad in ('En línea', 'Presencial'):
            with self.subTest(modalidad=modalidad):
                self.assertEqual(calcular_precio_sesion('individual', convenio='hope', modalidad=modalidad)['total'], 131)
                self.assertEqual(_configuracion({'modalidad': modalidad})[-1], Decimal(440))
        self.assertEqual(calcular_precio_sesion('pareja', convenio='hope')['total'], 215)

    def test_sesion_grupal_requiere_confirmacion_del_personal(self):
        paciente = User.objects.create_user('paciente-grupal')
        self.client.force_login(paciente)
        sesion = Taller.objects.create(nombre='Sesión grupal', descripcion='Ejemplo ficticio.',
            tipo=Taller.TIPO_SESION_GRUPAL_HOPE, fecha=date(2027, 1, 3), hora=time(10))
        respuesta = self.client.post(reverse('inscribir_taller'), {'taller_id': sesion.pk})
        self.assertEqual(respuesta.status_code, 409)
        self.assertFalse(InscripcionTaller.objects.filter(taller=sesion).exists())
