import json
from datetime import date, datetime, time, timedelta
from importlib import import_module
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase, SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from .enlaces_ipp import url_formulario_cita
from .ipp import (IDS_COMPLETOS, IDS_INICIALES, VERSION_INICIAL, VERSION_SEGUIMIENTO,
                  es_primera_sesion, indice_ipp_nuevo)
from .models import Cita, EvaluacionSesionPaciente, PerfilPsicologo, RespuestaFormularioOrganica, UsuarioPerfil
from .panel_bienestar_tectum import construir_ipp_tectum
from .views import calcular_ipt, _construir_datos_checkin_paciente, _construir_datos_checkin_psicologo


class IPPPrimeraSesionTests(TestCase):
    def setUp(self):
        self.paciente = User.objects.create_user('paciente-ipp')
        UsuarioPerfil.objects.create(usuario=self.paciente, nombre='Paciente IPP', es_tectum=True)
        self.doctor = User.objects.create_user('doctor-ipp')
        self.psicologo = PerfilPsicologo.objects.create(usuario=self.doctor, cedula_profesional='ipp')
        self.cita = Cita.objects.create(
            paciente=self.paciente, psicologo=self.psicologo,
            fecha=date(2026, 11, 28), hora=time(10), es_tectum=True,
            enlace_meet='https://meet.google.com/prueba-ipp',
        )
        self.client.force_login(self.paciente)

    def url(self, solo_ipp=False):
        return reverse('ipp_cita_paciente' if solo_ipp else 'formulario_previo_meet', args=[self.cita.pk])

    def datos(self, inicial=True, valor='siempre'):
        return {i: valor for i in (IDS_INICIALES if inicial else IDS_COMPLETOS)}

    def anterior(self, **cambios):
        return Cita.objects.create(**{
            'paciente': self.paciente, 'psicologo': self.psicologo,
            'fecha': self.cita.fecha - timedelta(days=7), 'hora': self.cita.hora,
            **cambios,
        })

    def test_primera_vez_oculta_preguntas_y_toda_evaluacion_del_servicio(self):
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, 'Pregunta 8 de 8')
        for identificador in IDS_INICIALES:
            self.assertContains(respuesta, f'name="{identificador}"')
        for identificador in ('ipp_6', 'ipp_7', 'ipp_8', 'ipp_9', 'sat_1', 'sat_2', 'sat_3', 'comentarios_satisfaccion'):
            self.assertNotContains(respuesta, f'name="{identificador}"')
        self.assertNotContains(respuesta, 'Tu experiencia en Espacio HOPE')

    def test_inicial_guarda_solo_ocho_respuestas_e_ignora_campos_ocultos(self):
        datos = {**self.datos(), 'ipp_6': 'nunca', 'sat_1': 5, 'sat_2': 5, 'sat_3': 5,
                 'comentarios_satisfaccion': 'No se debe guardar'}
        respuesta = self.client.post(self.url(), datos)
        self.assertEqual(respuesta.json()['redirect_url'], self.cita.enlace_meet)
        self.assertEqual(respuesta.json()['ipt'], 100)
        evaluacion = EvaluacionSesionPaciente.objects.get(cita=self.cita)
        antiguo = RespuestaFormularioOrganica.objects.get(cita=self.cita)
        self.assertEqual(evaluacion.respuestas_ipp, self.datos())
        self.assertEqual(antiguo.respuestas, self.datos())
        self.assertEqual((evaluacion.puntaje_bruto_ipp, antiguo.puntaje), (40, 40))
        for registro in (evaluacion, antiguo):
            self.assertEqual(registro.version_formulario, VERSION_INICIAL)
            self.assertEqual(registro.numero_reactivos_ipp, 8)
        for campo in ('satisfaccion_atencion', 'sentirse_escuchado_respetado', 'avance_hacia_objetivos',
                      'promedio_satisfaccion', 'comentarios'):
            self.assertIsNone(getattr(evaluacion, campo))

    def test_en_linea_con_invitacion_conserva_csrf_y_redireccion(self):
        self.cita.fecha = timezone.localdate() + timedelta(days=1)
        self.cita.save(update_fields=['fecha'])
        enlace = url_formulario_cita(RequestFactory().get('/'), self.cita)
        anonimo = Client(enforce_csrf_checks=True)
        self.assertEqual(anonimo.post(self.url(), self.datos()).status_code, 403)
        self.assertContains(anonimo.get(enlace), 'Abrir cuestionario')
        apertura = anonimo.post(enlace, {'accion': 'abrir', 'csrfmiddlewaretoken': anonimo.cookies['csrftoken'].value})
        self.assertRedirects(apertura, self.url())
        respuesta = anonimo.post(self.url(), self.datos(), HTTP_X_CSRFTOKEN=anonimo.cookies['csrftoken'].value)
        self.assertEqual(respuesta.json()['redirect_url'], self.cita.enlace_meet)
        self.assertNotIn(SESSION_KEY, anonimo.session)

    def test_enlace_personal_permite_apertura_y_respuesta_durante_todo_el_dia(self):
        principio = timezone.make_aware(datetime.combine(self.cita.fecha, time(0)))
        fin_del_dia = principio + timedelta(hours=23, minutes=59)
        anonimo = Client(enforce_csrf_checks=True)
        with patch('core.enlaces_ipp.timezone.now', return_value=principio):
            enlace = url_formulario_cita(RequestFactory().get('/'), self.cita)
            self.assertContains(anonimo.get(enlace), 'Abrir cuestionario')

        self.cita.estado = 'Completada'
        self.cita.save(update_fields=['estado'])
        with patch('core.enlaces_ipp.timezone.now', return_value=fin_del_dia):
            self.assertContains(anonimo.get(enlace), 'Abrir cuestionario')
            csrf = anonimo.cookies['csrftoken'].value
            apertura = anonimo.post(enlace, {'accion': 'abrir'}, HTTP_X_CSRFTOKEN=csrf)
            self.assertRedirects(apertura, self.url())
            respuesta = anonimo.post(self.url(), self.datos(), HTTP_X_CSRFTOKEN=csrf)
            self.assertEqual(respuesta.json()['status'], 'success')
        self.assertTrue(EvaluacionSesionPaciente.objects.filter(cita=self.cita, paciente=self.paciente).exists())

    def test_enlace_personal_y_navegador_autorizado_vencen_al_dia_siguiente(self):
        principio = timezone.make_aware(datetime.combine(self.cita.fecha, time(0)))
        siguiente = principio + timedelta(days=1)
        anonimo = Client()
        with patch('core.enlaces_ipp.timezone.now', return_value=siguiente - timedelta(minutes=1)):
            enlace = url_formulario_cita(RequestFactory().get('/'), self.cita)
            anonimo.get(enlace)
            self.assertRedirects(anonimo.post(enlace, {'accion': 'abrir'}), self.url())
        with patch('core.enlaces_ipp.timezone.now', return_value=siguiente):
            self.assertContains(anonimo.get(enlace), 'Ya terminó el plazo')
            self.assertEqual(anonimo.post(self.url(), self.datos()).status_code, 403)
        self.assertFalse(EvaluacionSesionPaciente.objects.filter(cita=self.cita).exists())

    def test_limites_y_punto_medio_de_ambas_versiones(self):
        for n in (8, 12):
            for valor, esperado in ((n, 0), (n * 3, 50), (n * 5, 100)):
                self.assertEqual(calcular_ipt(valor, n), esperado)
        self.assertEqual(calcular_ipt(36), 50)
        for valor, esperado in (('nunca', 0), ('algunas_veces', 50), ('siempre', 100)):
            with self.subTest(valor=valor):
                nueva = Cita.objects.create(
                    paciente=self.paciente, psicologo=self.psicologo,
                    fecha=self.cita.fecha - timedelta(days=30), hora=time(8, esperado // 2),
                    modalidad='Presencial',
                )
                # Las demás citas se dejan futuras respecto de esta y no alteran el modo inicial.
                respuesta = self.client.post(reverse('ipp_cita_paciente', args=[nueva.pk]), self.datos(valor=valor))
                self.assertEqual(respuesta.json()['ipt'], esperado)
                nueva.delete()

    def test_seguimiento_exige_satisfaccion_sin_preseleccion(self):
        self.anterior()
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, 'Pregunta 12 de 12')
        self.assertContains(respuesta, 'name="sat_1"')
        self.assertNotContains(respuesta, 'checked')
        for datos in (self.datos(inicial=False),
                      {**self.datos(inicial=False), 'sat_1': 6, 'sat_2': 2, 'sat_3': 3}):
            self.assertEqual(self.client.post(self.url(), datos).status_code, 400)
        self.assertFalse(EvaluacionSesionPaciente.objects.exists())
        self.assertFalse(RespuestaFormularioOrganica.objects.exists())
        datos = {**self.datos(inicial=False), 'sat_1': 2, 'sat_2': 3, 'sat_3': 4,
                 'comentarios_satisfaccion': ' Comentario real '}
        self.assertEqual(self.client.post(self.url(), datos).json()['ipt'], 100)
        evaluacion = EvaluacionSesionPaciente.objects.get(cita=self.cita)
        self.assertEqual(evaluacion.version_formulario, VERSION_SEGUIMIENTO)
        self.assertEqual(evaluacion.numero_reactivos_ipp, 12)
        self.assertEqual(evaluacion.promedio_satisfaccion, 3)
        self.assertEqual(evaluacion.comentarios, 'Comentario real')

    def test_antecedentes_y_cambio_de_servicio_o_terapeuta(self):
        for estado, llegada, cuenta in (
            ('Confirmada', 'No registrado', True), ('Completada', 'Vino', True),
            ('Confirmada', 'No Vino', False), ('Completada', 'No Vino', False),
            ('Pendiente', 'Vino', False), ('Cancelada', 'Vino', False),
        ):
            with self.subTest(estado=estado, llegada=llegada):
                anterior = self.anterior(estado=estado, registro_llegada=llegada, psicologo=None, tipo_sesion='pareja')
                self.assertEqual(es_primera_sesion(self.cita), not cuenta)
                anterior.delete()
        futura = self.anterior(fecha=self.cita.fecha + timedelta(days=1))
        self.assertTrue(es_primera_sesion(self.cita))
        futura.delete()
        misma_fecha = self.anterior(fecha=self.cita.fecha, hora=time(9))
        self.assertFalse(es_primera_sesion(self.cita))
        misma_fecha.delete()
        self.anterior(fecha=self.cita.fecha, hora=time(11))
        self.assertTrue(es_primera_sesion(self.cita))

    def test_invalidos_no_guardan_y_fallo_segundo_modelo_revierte_primero(self):
        for cambios in ({'ipp_1': ''}, {'ipp_2': 'invalido'}):
            self.assertEqual(self.client.post(self.url(), {**self.datos(), **cambios}).status_code, 400)
        with patch.object(EvaluacionSesionPaciente.objects, 'update_or_create', side_effect=RuntimeError('simulado')):
            self.assertEqual(self.client.post(self.url(), self.datos()).status_code, 500)
        self.assertFalse(EvaluacionSesionPaciente.objects.exists())
        self.assertFalse(RespuestaFormularioOrganica.objects.exists())

    def test_presencial_completada_y_liga_ipp_usan_excepcion_y_destinos_actuales(self):
        self.cita.modalidad = 'Presencial'
        self.cita.estado = 'Completada'
        self.cita.save(update_fields=['modalidad', 'estado'])
        self.assertEqual(self.client.post(self.url(), self.datos()).json()['redirect_url'], reverse('panel_tectum'))
        self.assertContains(self.client.get(self.url(solo_ipp=True)), 'ya está registrado')

    def test_reenvio_y_cambio_posterior_del_historial_no_modifican_evaluacion(self):
        self.client.post(self.url(), self.datos())
        antes = self.snapshot()
        self.anterior()
        for solo_ipp in (False, True):
            self.assertEqual(self.client.post(self.url(solo_ipp), self.datos(valor='nunca')).json()['status'], 'success')
        self.assertEqual(self.snapshot(), antes)

    def snapshot(self):
        return (list(EvaluacionSesionPaciente.objects.values()), list(RespuestaFormularioOrganica.objects.values()))

    def test_historicos_integrales_y_legacy_solamente_permanecen_intactos(self):
        for integral in (False, True):
            with self.subTest(integral=integral):
                antiguo = RespuestaFormularioOrganica.objects.create(
                    paciente=self.paciente, cita=self.cita, respuestas={'ipp_1': 'nunca'}, puntaje=17,
                )
                if integral:
                    EvaluacionSesionPaciente.objects.create(
                        paciente=self.paciente, cita=self.cita, psicologo=self.psicologo,
                        respuestas_ipp=self.datos(inicial=False), puntaje_bruto_ipp=60, ipt=99,
                        satisfaccion_atencion=5, sentirse_escuchado_respetado=4, avance_hacia_objetivos=3,
                        promedio_satisfaccion=4, comentarios='Histórico intacto',
                    )
                antes = self.snapshot()
                for solo_ipp in (False, True):
                    self.client.get(self.url(solo_ipp))
                    self.assertEqual(self.client.post(self.url(solo_ipp), self.datos()).json()['status'], 'success')
                self.assertEqual(self.snapshot(), antes)
                self.assertIsNone(indice_ipp_nuevo(antiguo))
                EvaluacionSesionPaciente.objects.all().delete()
                antiguo.delete()

    def test_legacy_nuevo_sin_integral_no_permite_saltar_formulario(self):
        self.anterior()
        RespuestaFormularioOrganica.objects.create(
            paciente=self.paciente, cita=self.cita, respuestas=self.datos(inicial=False), puntaje=60,
            version_formulario=VERSION_SEGUIMIENTO, numero_reactivos_ipp=12,
        )
        for solo_ipp in (False, True):
            respuesta = self.client.get(self.url(solo_ipp))
            self.assertContains(respuesta, 'name="sat_1"')
            self.assertEqual(self.client.post(self.url(solo_ipp), {}).status_code, 400)

    def test_evaluacion_nueva_incompleta_no_permite_saltar_satisfaccion(self):
        self.anterior()
        EvaluacionSesionPaciente.objects.create(
            paciente=self.paciente, cita=self.cita, psicologo=self.psicologo,
            respuestas_ipp=self.datos(inicial=False), puntaje_bruto_ipp=60, ipt=100,
            version_formulario=VERSION_SEGUIMIENTO, numero_reactivos_ipp=12,
        )
        self.assertContains(self.client.get(self.url()), 'name="sat_1"')
        self.assertEqual(self.client.post(self.url(), self.datos(inicial=False)).status_code, 400)
        completa = {**self.datos(inicial=False), 'sat_1': 1, 'sat_2': 2, 'sat_3': 3}
        self.assertEqual(self.client.post(self.url(), completa).json()['status'], 'success')
        self.assertRedirects(self.client.get(self.url()), self.cita.enlace_meet, fetch_redirect_response=False)

    def test_panel_tectum_normaliza_nuevos_y_conserva_historicos(self):
        self.client.post(self.url(), self.datos(valor='nunca'))
        antiguo_cita = self.anterior(es_tectum=True)
        RespuestaFormularioOrganica.objects.create(
            paciente=self.paciente, cita=antiguo_cita, respuestas={'ipp_1': 'siempre'}, puntaje=36,
        )
        resumen = construir_ipp_tectum(2026, 11)
        self.assertEqual(resumen['evaluaciones'], 2)
        self.assertEqual(resumen['promedio'], 0)
        self.assertEqual(resumen['cambio_medio'], -50)

    def test_grafica_y_checkin_normalizan_solo_registros_nuevos(self):
        self.client.post(self.url(), self.datos(valor='nunca'))
        antes = self.snapshot()
        for construir in (_construir_datos_checkin_paciente, _construir_datos_checkin_psicologo):
            self.assertEqual(construir(self.paciente, self.cita)['ipp_valor'], 0)
        self.assertEqual(self.snapshot(), antes)
        historica = self.anterior()
        RespuestaFormularioOrganica.objects.create(
            paciente=self.paciente, cita=historica, respuestas={'ipp_1': 'siempre'}, puntaje=36,
        )
        self.client.force_login(self.doctor)
        respuesta = self.client.get(reverse('detalle_paciente', args=[self.paciente.pk]))
        # El registro nuevo usa 8 reactivos; el histórico conserva la fórmula previa de esta gráfica.
        self.assertEqual(json.loads(respuesta.context['ipp_data']), [0, 65])
        # El fallback del Check-In también reconoce la versión, sin reescribir nada.
        EvaluacionSesionPaciente.objects.all().delete()
        for construir in (_construir_datos_checkin_paciente, _construir_datos_checkin_psicologo):
            self.assertEqual(construir(self.paciente, self.cita)['evolucion'][0]['valor'], 0)

    def test_reporte_excluye_nueva_sin_satisfaccion_y_conserva_historica(self):
        self.client.post(self.url(), self.datos())
        admin = User.objects.create_superuser('admin-ipp')
        self.client.force_login(admin)
        url = reverse('reporte_crecimiento_sesiones')
        respuesta = self.client.get(url, {'filtro': 'historico'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['total_evaluaciones'], 0)
        self.assertIsNone(respuesta.context['promedio_satisfaccion_general'])
        self.assertContains(respuesta, 'Sin encuestas vinculadas a sesiones de este periodo')
        anterior = self.anterior()
        EvaluacionSesionPaciente.objects.create(
            paciente=self.paciente, cita=anterior, psicologo=self.psicologo,
            respuestas_ipp=self.datos(inicial=False), puntaje_bruto_ipp=36, ipt=50,
            satisfaccion_atencion=2, sentirse_escuchado_respetado=3, avance_hacia_objetivos=4,
            promedio_satisfaccion=3, comentarios='Comentario anterior',
        )
        antes = self.snapshot()
        respuesta = self.client.get(url, {'filtro': 'historico'})
        self.assertEqual(respuesta.context['total_evaluaciones'], 1)
        self.assertEqual(respuesta.context['promedio_satisfaccion_general'], 3)
        self.assertContains(respuesta, 'Comentario anterior')
        self.assertEqual(self.snapshot(), antes)


class MigracionIPPSoloEsquemaTests(SimpleTestCase):
    def test_no_incluye_operaciones_de_datos_ni_valores_predeterminados(self):
        from django.db.migrations.operations.fields import AddField, AlterField
        migracion = import_module('core.migrations.0089_ipp_primera_sesion').Migration
        self.assertEqual(len(migracion.operations), 8)
        for operacion in migracion.operations:
            self.assertIsInstance(operacion, (AddField, AlterField))
            self.assertTrue(operacion.field.null)
            self.assertFalse(operacion.field.has_default())
