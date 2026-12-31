from datetime import date, time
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
        casos = (
            ('individual', 'En línea', None, 131, 11, 400, 0),
            ('individual', 'Presencial', None, 163, 13, 550, 30),
            ('pareja', 'En línea', None, 257, 17, 1011, 51),
            ('familiar', 'Presencial', 3, 383, 23, 1515, 75),
        )
        for servicio, modalidad, integrantes, sesion, comision, paquete, comision_plan in casos:
            with self.subTest(servicio=servicio, modalidad=modalidad, integrantes=integrantes):
                cotizacion = self.client.get(reverse('calcular_precio_sesion'), {
                    'tipo_sesion': servicio, 'modalidad': modalidad, 'integrantes_familia': integrantes or '',
                }).json()
                self.assertEqual(cotizacion['total'], sesion)
                self.assertEqual(cotizacion['subtotal'], sesion - comision)
                self.assertEqual(cotizacion['comision'], comision)
                plan = _configuracion(dict(tipo_servicio=servicio, modalidad=modalidad,
                                           integrantes_familia=integrantes))[-1]
                self.assertEqual(plan, {'subtotal': paquete - comision_plan, 'comision': comision_plan, 'total': paquete})
        self.assertEqual(calcular_precio_sesion('individual', convenio='beneficios')['total'], 110)

    @patch('core.tarifas_hope.timezone.localdate', return_value=date(2026, 12, 31))
    def test_tarifas_previas_al_corte(self, hoy):
        for modalidad, subtotal, comision, total in (('En línea', 120, 11, 131), ('Presencial', 150, 13, 163)):
            with self.subTest(modalidad=modalidad):
                cotizacion = calcular_precio_sesion('individual', convenio='hope', modalidad=modalidad)
                self.assertEqual((cotizacion['subtotal'], cotizacion['comision'], cotizacion['total']),
                                 (subtotal, comision, total))
        self.assertEqual(_configuracion({'modalidad': 'En línea'})[-1]['total'], 440)
        self.assertEqual(_configuracion({'modalidad': 'Presencial'})[-1]['total'], 550)
        self.assertEqual(calcular_precio_sesion('pareja', convenio='hope')['total'], 257)

    def test_tarifa_familiar_por_integrante_en_ambas_modalidades(self):
        for modalidad in ('En línea', 'Presencial'):
            for integrantes, total in ((2, 257), (3, 383), (4, 508), (5, 634), (6, 760)):
                with self.subTest(modalidad=modalidad, integrantes=integrantes):
                    cotizacion = calcular_precio_sesion('familiar', integrantes, convenio='hope', modalidad=modalidad)
                    self.assertEqual(cotizacion['subtotal'], 120 * integrantes)
                    self.assertEqual(cotizacion['total'], total)

    def test_sesion_grupal_requiere_confirmacion_del_personal(self):
        paciente = User.objects.create_user('paciente-grupal')
        self.client.force_login(paciente)
        sesion = Taller.objects.create(nombre='Sesión grupal', descripcion='Ejemplo ficticio.',
            tipo=Taller.TIPO_SESION_GRUPAL_HOPE, fecha=date(2027, 1, 3), hora=time(10))
        respuesta = self.client.post(reverse('inscribir_taller'), {'taller_id': sesion.pk})
        self.assertEqual(respuesta.status_code, 409)
        self.assertFalse(InscripcionTaller.objects.filter(taller=sesion).exists())
