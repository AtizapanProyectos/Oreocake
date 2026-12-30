from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PagoTallerPayPal, RegistroTallerPublico, Taller
from .pagos_paypal import ErrorPayPal


@override_settings(PAYPAL_CLIENT_ID='prueba', PAYPAL_CLIENT_SECRET='simulado', PAYPAL_MODE='sandbox')
class TalleresPayPalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.datos = {'nombre': 'Persona de prueba', 'telefono': '5500000000',
                      'correo': 'pago@example.test', 'monto': '0.01'}

    def respuesta_paypal(self, pago, monto='110.00'):
        return {'id': pago.orden, 'status': 'COMPLETED', 'purchase_units': [{
            'reference_id': f'taller-{pago.clave}', 'payments': {'captures': [{
                'id': f'CAPTURA{pago.pk}', 'status': 'COMPLETED',
                'amount': {'currency_code': 'MXN', 'value': monto},
            }]},
        }]}

    def crear(self, taller='adolescentes'):
        return self.client.post(reverse('crear_orden_taller_paypal', args=[taller]), self.datos)

    def capturar(self, orden, taller='adolescentes', cliente=None):
        return (cliente or self.client).post(reverse('capturar_orden_taller_paypal', args=[taller]), {'orden': orden})

    def test_ambos_talleres_cobran_importe_servidor_inscriben_una_vez_y_sin_duplicados(self):
        for taller in ('adolescentes', 'pareja'):
            with self.subTest(taller=taller):
                orden = 'ORDEN' + taller.upper()
                with patch('core.pagos_paypal._orden', return_value={'id': orden}) as paypal:
                    self.assertEqual(self.crear(taller).json()['orden'], orden)
                    self.assertEqual(self.crear(taller).json()['orden'], orden)
                self.assertEqual(paypal.call_count, 1)
                self.assertEqual(paypal.call_args.args[2]['purchase_units'][0]['amount']['value'], '110.00')
                pago = PagoTallerPayPal.objects.get(taller=taller)
                with patch('core.pagos_paypal._orden', return_value=self.respuesta_paypal(pago)) as paypal:
                    self.assertTrue(self.capturar(orden, taller).json()['completado'])
                    self.assertTrue(self.capturar(orden, taller).json()['completado'])
                paypal.assert_called_once()
        self.assertEqual(RegistroTallerPublico.objects.count(), 2)

    def test_pago_incierto_conserva_la_orden_y_se_recupera_sin_repetir_cargo(self):
        with patch('core.pagos_paypal._orden', return_value={'id': 'ORDEN1'}):
            self.assertEqual(self.crear().status_code, 200)
        with patch('core.pagos_paypal._orden', side_effect=ErrorPayPal()):
            self.assertEqual(self.capturar('ORDEN1').status_code, 502)
        self.assertFalse(RegistroTallerPublico.objects.exists())
        self.assertTrue(self.crear().json()['procesando'])
        self.assertEqual(self.capturar('ORDEN1', cliente=Client()).status_code, 404)
        pago = PagoTallerPayPal.objects.get()
        with patch('core.pagos_paypal._orden', side_effect=ErrorPayPal('ORDER_ALREADY_CAPTURED')), \
                patch('core.pagos_paypal._consultar_orden', return_value=self.respuesta_paypal(pago)):
            self.assertTrue(self.capturar('ORDEN1').json()['completado'])
        self.assertEqual(RegistroTallerPublico.objects.count(), 1)

    def test_importe_distinto_no_confirma_ni_inscribe(self):
        with patch('core.pagos_paypal._orden', return_value={'id': 'ORDEN1'}):
            self.crear()
        pago = PagoTallerPayPal.objects.get()
        with patch('core.pagos_paypal._orden', return_value=self.respuesta_paypal(pago, '0.01')):
            self.assertEqual(self.capturar('ORDEN1').status_code, 502)
        self.assertFalse(RegistroTallerPublico.objects.exists())

    def test_el_registro_publico_exige_pago_solo_para_talleres_pagos(self):
        url = reverse('procesar_registro_taller')
        self.assertEqual(self.client.post(url, {
            **self.datos, 'taller_seleccionado': 'Mejorando la relación con mi hijo adolescente',
            'paypal_order_id': 'ORDENFALSA',
        }).status_code, 409)
        self.assertFalse(RegistroTallerPublico.objects.exists())
        self.assertEqual(self.client.post(url, {
            **self.datos, 'taller_seleccionado': 'Un taller gratuito',
        }).json()['status'], 'success')

    def test_el_panel_envia_al_checkout_antes_de_dar_acceso_al_taller(self):
        self.client.force_login(User.objects.create_user('paciente'))
        taller = Taller.objects.create(
            nombre='Solucionando el conflicto en la pareja', tipo='pareja', fecha=timezone.localdate(), hora='11:00',
        )
        respuesta = self.client.post(reverse('inscribir_taller'), {'taller_id': taller.pk})
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta.json()['registro_url'], reverse('taller_detalle_pareja'))
        self.assertFalse(taller.inscripciones.exists())

    def test_los_detalles_cargan_el_checkout_verificado_y_exigen_csrf(self):
        for detalle, taller in (('taller_detalle_adolescente', 'adolescentes'), ('taller_detalle_pareja', 'pareja')):
            with self.subTest(taller=taller):
                client = Client(enforce_csrf_checks=True)
                url = reverse('crear_orden_taller_paypal', args=[taller])
                self.assertEqual(client.post(url, self.datos).status_code, 403)
                pagina = client.get(reverse(detalle))
                self.assertContains(pagina, 'js/taller_paypal.js')
                self.assertContains(pagina, url)
                self.assertContains(pagina, reverse('capturar_orden_taller_paypal', args=[taller]))
                self.assertNotContains(pagina, '.order.create(')
