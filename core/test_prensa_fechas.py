from datetime import date
from importlib import import_module
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.db import connection, models
from django.db.migrations.state import ProjectState
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .models import ArticuloPrensa
from .views import inicio, inicio_tectum, inicio_tectum_beneficios


class PrensaFechasTests(TestCase):
    def crear(self, titulo, fecha=None, publicado=True):
        datos = dict(titulo=titulo, slug=titulo, resumen='Resumen', contenido='Contenido', publicado=publicado)
        if fecha is not None:
            datos['fecha_publicacion'] = fecha
        return ArticuloPrensa.objects.create(**datos)

    def test_nueva_nota_fecha_elegida_y_fecha_actual_por_defecto(self):
        elegida = date(2020, 3, 4)
        nota = self.crear('fecha-elegida', elegida)
        nota.refresh_from_db()
        self.assertEqual(nota.fecha_publicacion, elegida)
        self.assertEqual(self.crear('fecha-actual').fecha_publicacion, timezone.localdate())

    def test_admin_permite_crear_editar_y_filtrar_por_fecha(self):
        admin = User.objects.create_superuser('admin-prensa')
        self.client.force_login(admin)
        datos = dict(titulo='Nota de prensa', slug='nota-prensa', resumen='Resumen', contenido='Contenido',
                     fecha_publicacion='2020-03-04', publicado='on')
        agregar = reverse('admin:core_articuloprensa_add')
        self.assertContains(self.client.get(agregar), 'name="fecha_publicacion"')
        self.assertEqual(self.client.post(agregar, datos).status_code, 302)
        nota = ArticuloPrensa.objects.get(slug='nota-prensa')
        self.assertEqual(nota.fecha_publicacion, date(2020, 3, 4))
        datos['fecha_publicacion'] = '2021-06-07'
        editar = reverse('admin:core_articuloprensa_change', args=[nota.pk])
        self.assertEqual(self.client.post(editar, datos).status_code, 302)
        nota.refresh_from_db()
        self.assertEqual(nota.fecha_publicacion, date(2021, 6, 7))
        listado = self.client.get(reverse('admin:core_articuloprensa_changelist'),
                                  {'fecha_publicacion__gte': '2021-01-01'})
        self.assertEqual(list(listado.context['cl'].queryset), [nota])
        self.assertContains(listado, 'Fecha publicacion')

    @override_settings(PAYPAL_CLIENT_ID='solo-pruebas')
    def test_inicios_ordenan_antes_de_limitar_y_excluyen_no_publicadas(self):
        # Crear primero las fechas más recientes prueba que manda la fecha,
        # no el orden de inserción. La última publicación tiene fecha futura.
        fechas = [date(2099, 1, 1), date(2024, 5, 1), date(2024, 5, 1),
                  date(2024, 4, 1), date(2024, 3, 1), date(2024, 2, 1),
                  date(2024, 1, 1), date(2023, 1, 1)]
        notas = [self.crear(f'nota-{i}', fecha) for i, fecha in enumerate(fechas)]
        self.crear('oculta', date(2100, 1, 1), publicado=False)
        esperadas = [notas[i].pk for i in (0, 2, 1, 3, 4, 5)]
        for vista in (inicio, inicio_tectum, inicio_tectum_beneficios):
            with self.subTest(vista=vista.__name__):
                request = RequestFactory().get('/')
                request.session = {}
                with patch('core.views.render', return_value=HttpResponse()) as render:
                    vista(request)
                articulos = render.call_args.args[2]['articulos_prensa']
                self.assertEqual([articulo.pk for articulo in articulos], esperadas)


class PrensaMigracionTests(TransactionTestCase):
    def test_migracion_conserva_fechas_sin_actualizar_filas(self):
        estado = ProjectState.from_apps(apps)
        estado.alter_field('core', 'articuloprensa', 'fecha_publicacion',
                           models.DateField(auto_now_add=True, db_index=True), preserve_default=True)
        estado.models['core', 'articuloprensa'].options['ordering'] = ['-fecha_publicacion']
        anterior = estado.apps.get_model('core', 'ArticuloPrensa')
        nota = anterior.objects.create(titulo='Histórica', slug='historica', resumen='Resumen', contenido='Contenido')
        anterior.objects.filter(pk=nota.pk).update(fecha_publicacion=date(2018, 1, 2))
        migracion = import_module('core.migrations.0093_prensa_fecha_publicacion_editable').Migration('0093', 'core')
        with CaptureQueriesContext(connection) as consultas:
            with connection.schema_editor() as editor:
                final = migracion.apply(estado, editor)
        self.assertEqual(ArticuloPrensa.objects.get(pk=nota.pk).fecha_publicacion, date(2018, 1, 2))
        campo = final.apps.get_model('core', 'ArticuloPrensa')._meta.get_field('fecha_publicacion')
        self.assertTrue(campo.editable)
        self.assertTrue(campo.db_index)
        self.assertFalse(campo.auto_now_add)
        self.assertFalse(any(c['sql'].lstrip().upper().startswith(
            ('ALTER ', 'CREATE ', 'DROP ', 'UPDATE ', 'INSERT ', 'DELETE ')) for c in consultas))
