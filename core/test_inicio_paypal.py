"""Regresion de PayPal en el inicio; ejecutar solo con settings_flujo_test."""
from unittest.mock import patch

from django.http import HttpResponse
from django.middleware.security import SecurityMiddleware
from django.test import RequestFactory, SimpleTestCase, override_settings

from . import views


@override_settings(
    ALLOWED_HOSTS=['testserver', 'tectuminhause.espaciohope.com', 'tectumbeneficios.espaciohope.com'],
    PAYPAL_CLIENT_ID='cliente-de-prueba',
    SECURE_CROSS_ORIGIN_OPENER_POLICY='same-origin',
    SECURE_SSL_REDIRECT=False,
)
class InicioPayPalTests(SimpleTestCase):
    def test_inicio_conserva_la_ventana_paypal_con_security_middleware(self):
        request = RequestFactory().get('/')
        with patch.object(views.ArticuloPrensa.objects, 'filter', return_value=[]), \
                patch.object(views, 'render', return_value=HttpResponse('inicio')) as render:
            response = SecurityMiddleware(views.inicio)(request)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], 'inicio.html')
        self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin-allow-popups')

    def test_otras_paginas_conservan_la_politica_predeterminada(self):
        response = SecurityMiddleware(lambda request: HttpResponse('otra pagina'))(
            RequestFactory().get('/otra-pagina/')
        )
        self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin')

    def test_inicio_delega_los_tenants_sin_modificar_sus_respuestas(self):
        for host, nombre_vista in (
            ('tectuminhause.espaciohope.com', 'inicio_tectum'),
            ('tectumbeneficios.espaciohope.com', 'inicio_tectum_beneficios'),
        ):
            with self.subTest(host=host):
                request = RequestFactory().get('/', HTTP_HOST=host)
                with patch.object(views, nombre_vista, return_value=HttpResponse('tenant')) as tenant:
                    response = SecurityMiddleware(views.inicio)(request)
                tenant.assert_called_once_with(request)
                self.assertEqual(response['Cross-Origin-Opener-Policy'], 'same-origin')
