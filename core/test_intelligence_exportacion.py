import csv
from datetime import time, timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Cita, UsuarioPerfil


class IntelligenceExportacionTelefonosTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('direccion-exportacion')
        self.client.force_login(self.admin)
        self.ruta = reverse('api_intelligence_exportar')
        self.telefonos = {
            'Con prefijo': '+52 1 56 1199 2220',
            'Con ceros': '005611992220',
            'Sin telefono': '',
        }
        for nombre, telefono in self.telefonos.items():
            usuario = User.objects.create_user(nombre)
            UsuarioPerfil.objects.create(
                usuario=usuario, nombre=nombre, telefono=telefono or None,
                telefono_emergencia='5550000000',
            )
        usuario = User.objects.create_user('activo-exportacion')
        UsuarioPerfil.objects.create(
            usuario=usuario, nombre='Paciente activo', telefono='+525611992221',
        )
        Cita.objects.create(
            paciente=usuario, fecha=timezone.localdate() + timedelta(days=1),
            hora=time(12),
        )

    def test_exporta_el_telefono_del_perfil_en_csv_y_excel(self):
        for formato in ('csv', 'excel'):
            for vista in ('nuevos', 'activos', 'atencion', 'programados'):
                with self.subTest(formato=formato, vista=vista):
                    respuesta = self.client.get(self.ruta, {'vista': vista, 'formato': formato})
                    self.assertEqual(respuesta.status_code, 200)
                    contenido = respuesta.content.decode('utf-8-sig')
                    if formato == 'excel':
                        self.assertTrue(contenido.startswith('sep=,\r\n'))
                        contenido = contenido.split('\r\n', 1)[1]
                    filas = list(csv.DictReader(StringIO(contenido)))
                    self.assertTrue(filas)
                    self.assertIn('Telefono', filas[0])
                    nombre_columna = 'Paciente' if vista == 'programados' else 'Nombre'
                    por_nombre = {fila[nombre_columna]: fila['Telefono'] for fila in filas}
                    if vista in ('nuevos', 'atencion'):
                        for nombre, telefono in self.telefonos.items():
                            self.assertEqual(por_nombre[nombre], telefono)
                    if vista in ('nuevos', 'activos', 'programados'):
                        self.assertEqual(por_nombre['Paciente activo'], '+525611992221')

    def test_exportacion_de_contactos_sigue_restringida_a_administracion(self):
        self.client.force_login(User.objects.create_user('sin-permisos-exportacion'))
        respuesta = self.client.get(self.ruta, {'vista': 'nuevos'})
        self.assertEqual(respuesta.status_code, 302)
