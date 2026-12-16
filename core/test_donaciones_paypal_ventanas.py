"""Cobertura de las entradas de donacion; usar settings_flujo_test (SQLite)."""
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from .models import UsuarioPerfil


@override_settings(
    PAYPAL_CLIENT_ID='cliente-de-prueba',
    SECURE_CROSS_ORIGIN_OPENER_POLICY='same-origin',
    SECURE_SSL_REDIRECT=False,
    MIDDLEWARE=['django.middleware.security.SecurityMiddleware', *settings.MIDDLEWARE],
)
class DonacionesPayPalVentanasTests(TestCase):
    def test_todas_las_paginas_publicas_permiten_el_checkout(self):
        for ruta, plantilla in (
            ('/', 'inicio.html'),
            ('/donaciones/', 'donaciones.html'),
            ('/donar/', 'donaciones.html'),
            ('/donaciones-venezuela/', 'donaciones_venezuela.html'),
            ('/colombia/', 'landing_colombia.html'),
        ):
            with self.subTest(ruta=ruta):
                response = self.client.get(ruta)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, plantilla)
                self.assertContains(response, 'hope-donaciones-config')
                self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin-allow-popups')

    def test_los_tres_paneles_permiten_la_donacion_posterior_a_la_cita(self):
        usuario = User.objects.create_user('donante-panel', email='donante@example.test')
        UsuarioPerfil.objects.create(usuario=usuario, nombre='Donante')
        for ruta, plantilla in (
            ('/panel/', 'panel_generico.html'),
            ('/panel-tectum/', 'tectum/panel-tectum.html'),
            ('/panel-beneficios/', 'tectum_beneficios/panel-beneficios.html'),
        ):
            with self.subTest(ruta=ruta):
                cliente = Client()
                cliente.force_login(usuario)
                with patch('core.views._es_colaborador_tectum', return_value=True):
                    response = cliente.get(ruta)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, plantilla)
                self.assertContains(response, 'donar-terapia-confirmacion')
                self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin-allow-popups')

    def test_redireccion_sin_sesion_conserva_la_politica_predeterminada(self):
        response = self.client.get('/panel/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin')
