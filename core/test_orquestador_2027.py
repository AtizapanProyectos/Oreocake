from datetime import date, datetime, time, timedelta
from importlib import import_module
from types import SimpleNamespace
import base64
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.apps import apps
from django.core import mail
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from . import gemini_clinico as gemini, groq_clinico as groq, orquestador as motor
from .models import (Cita, ControlOrquestador, EsquemaHorarioPsicologo, EstadoFlujoSesion,
                     GrabacionSesion, HistorialClinico, HorarioPersonalizadoDia, PerfilPsicologo,
                     LogEnvioReporteIPP, ReporteClinicoPDF, RespuestaFormularioOrganica, TrabajoProceso)
from .views import obtener_slots_psicologo_para_dia, psicologo_atiende_modalidad


@override_settings(ORQUESTADOR_ACTIVO=True)
class Orquestador2027Tests(TestCase):
    def setUp(self):
        self.inicio = datetime(2027, 1, 2, 8, tzinfo=ZoneInfo('America/Mexico_City'))
        self.admin = User.objects.create_superuser('admin')
        self.paciente = User.objects.create_user('paciente', email='p@example.test')
        self.doctor = PerfilPsicologo.objects.create(
            usuario=User.objects.create_user('profesional', email='d@example.test'),
            cedula_profesional='ficticio-2027', modalidad_atencion='Mixto',
        )
        self.cita = Cita.objects.create(paciente=self.paciente, psicologo=self.doctor, fecha=self.inicio.date(),
                                        hora=time(8), modalidad='Presencial', estado='Completada')
        self.client.force_login(self.admin)

    def respuesta(self, desarrollo='Nota respaldada por la sesión de prueba.'):
        return gemini.validar({
            'bitacora': {c: desarrollo if c == 'notas_sesion' else '' for c in gemini.CAMPOS},
            'paciente': {'objetivo_tarea': 'Anotar la situación acordada.', 'recomendaciones': ''},
            'psicologo': {c: desarrollo for c in gemini.CAMPOS_PSICOLOGO},
        }, con_nota=not desarrollo)

    def test_corte_y_revision_a_las_diez_y_media(self):
        vieja = Cita.objects.create(paciente=self.paciente, fecha=date(2026, 12, 31), hora=time(8))
        self.assertEqual(motor.hora_revision(self.cita), self.inicio.replace(hour=10, minute=30))
        self.assertFalse(Cita.objects.filter(motor.citas_automaticas(self.inicio.replace(hour=10, minute=29))).exists())
        elegibles = Cita.objects.filter(motor.citas_automaticas(self.inicio.replace(hour=10, minute=30)))
        self.assertEqual(list(elegibles), [self.cita])
        self.assertTrue(motor.modo_automatico())
        motor.registrar(vieja)
        with patch('core.orquestador.timezone.now', return_value=self.inicio.replace(hour=10, minute=29)):
            motor.correr()
        self.assertFalse(TrabajoProceso.objects.filter(cita=self.cita).exists())
        with patch('core.orquestador.timezone.now', return_value=self.inicio.replace(hour=10, minute=30)):
            motor.correr()
        self.assertFalse(TrabajoProceso.objects.filter(cita=vieja, intentos__gt=0).exists())
        self.assertEqual(TrabajoProceso.objects.get(cita=self.cita, etapa='lectura').error, 'sin_grabacion')

    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-ficticio')
    @patch('core.views._obtener_logo_base64', return_value='')
    @patch('core.flujo_clinico._leer_meet')
    def test_presencial_con_nota_y_sin_ipp_envia_dos_sin_duplicar(self, meet, logo, pdf):
        nota = HistorialClinico.objects.create(cita=self.cita, paciente=self.paciente,
            psicologo=self.doctor, notas_sesion='Nota original del profesional.')
        GrabacionSesion.objects.create(cita=self.cita, psicologo=self.doctor,
                                        transcripcion='Transcripción ficticia de una sesión presencial.')
        with patch('core.orquestador.timezone.now', return_value=self.inicio.replace(hour=10, minute=30)), \
                patch('core.groq_clinico.generar', return_value=self.respuesta('')) as ia:
            motor.correr()
            motor.correr()
        meet.assert_not_called()
        ia.assert_called_once()
        nota.refresh_from_db()
        self.assertEqual(nota.notas_sesion, 'Nota original del profesional.')
        self.assertEqual(EstadoFlujoSesion.objects.get(cita=self.cita).datos_clinicos['documental']['estado'],
                         'Revisado por IA, sin aportes nuevos')
        self.assertEqual(ReporteClinicoPDF.objects.filter(cita=self.cita, correo_enviado=True).count(), 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(pdf.call_count, 2)
        for llamada in pdf.call_args_list:
            self.assertIn('IPP no registrado', llamada.args[0])
            self.assertNotIn('id="ippValue"', llamada.args[0])
        for reporte in ReporteClinicoPDF.objects.filter(cita=self.cita):
            self.assertIsNone(reporte.datos_ia_snapshot['ipp_valor'])

    @patch.dict('os.environ', {'HOPE_GROQ_CLINICO_AUTORIZADO': '1', 'GROQ_API_KEY': 'prueba-local',
                               'HOPE_GROQ_MODELO': 'openai/gpt-oss-120b'})
    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-ficticio')
    @patch('core.views._obtener_logo_base64', return_value='')
    @patch('core.transcripcion_audio._transcribir', side_effect=['Primer fragmento.', 'Segundo fragmento.'])
    @patch('core.transcripcion_audio._extraer_fragmento', side_effect=[(b'wav', 2, False), (b'wav', 2, True)])
    def test_automatico_reanuda_audio_y_muestra_la_cita_en_proceso(self, extraer, transcribir, logo, pdf):
        grabacion = GrabacionSesion.objects.create(cita=self.cita, psicologo=self.doctor, audio='ficticio.wav')
        ahora = motor.hora_revision(self.cita)

        def sintetizar(cita, texto, nota, *, transcripcion):
            self.assertEqual(texto, 'Primer fragmento.\nSegundo fragmento.')
            actividad = self.client.get(reverse('orquestacion_datos')).json()['actividad_automatica']
            self.assertEqual(actividad['estado'], 'procesando')
            self.assertEqual(actividad['grupos']['en_curso']['citas'][0]['id'], cita.pk)
            return self.respuesta()

        with patch('core.orquestador.timezone.now', return_value=ahora), \
                patch('core.groq_clinico.generar') as ia:
            motor.correr()
            ia.assert_not_called()
        self.assertEqual(TrabajoProceso.objects.get(cita=self.cita, etapa='lectura').error, 'audio_en_curso')
        with patch('core.orquestador.timezone.now', return_value=ahora + timedelta(seconds=6)), \
                patch('core.groq_clinico.generar', side_effect=sintetizar) as ia:
            motor.correr()
            motor.correr()
            ia.assert_called_once()
        grabacion.refresh_from_db()
        self.assertEqual(grabacion.transcripcion, 'Primer fragmento.\nSegundo fragmento.')
        self.assertEqual([llamada.args[1] for llamada in extraer.call_args_list], [0, 1])
        self.assertEqual(transcribir.call_count, 2)
        self.assertEqual([llamada.kwargs['api_key'] for llamada in transcribir.call_args_list], ['prueba-local'] * 2)
        self.assertEqual(len(mail.outbox), 2)

    @patch.dict('os.environ', {'GROQ_API_KEY': 'ficticia-1', 'GROQ_API_KEY_2': 'ficticia-2', 'GROQ_API_KEY_3': 'ficticia-3'})
    def test_rotacion_persiste_por_cita_y_salta_claves_no_configuradas(self):
        citas = [self.cita] + [Cita.objects.create(paciente=self.paciente,
            fecha=self.cita.fecha, hora=time(hora)) for hora in range(9, 14)]
        self.assertEqual([groq.clave_para_cita(cita) for cita in citas[:4]],
                         ['ficticia-1', 'ficticia-2', 'ficticia-3', 'ficticia-1'])
        self.assertEqual(groq.clave_para_cita(citas[1]), 'ficticia-2')
        asignaciones = dict(ControlOrquestador.objects.filter(clave__startswith='groq_cita_').values_list('clave', 'token'))
        self.assertEqual(asignaciones, {f'groq_cita_{cita.pk}': str(turno) for cita, turno in zip(citas, (1, 2, 3, 1))})
        with patch.dict('os.environ', {'GROQ_API_KEY_2': '', 'GROQ_API_KEY_3': ''}):
            self.assertEqual(groq.clave_para_cita(citas[4]), 'ficticia-1')
            with self.assertRaises(groq.ErrorGroq) as error:
                groq.clave_para_cita(citas[1])
            self.assertEqual(error.exception.codigo, 'groq_clave_ausente')
        self.assertEqual(groq.clave_para_cita(citas[5]), 'ficticia-2')

    @patch.dict('os.environ', {'GROQ_API_KEY': 'ficticia-1', 'GROQ_API_KEY_2': 'ficticia-2', 'GROQ_API_KEY_3': '',
                               'HOPE_GROQ_CLINICO_AUTORIZADO': '1', 'HOPE_GROQ_MODELO': 'openai/gpt-oss-120b'})
    @patch('core.groq_clinico.Groq')
    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-ficticio')
    @patch('core.views._obtener_logo_base64', return_value='')
    def test_limite_de_org_pausa_manual_y_automatico_sin_rotar_clave(self, logo, pdf, cliente):
        import httpx
        from groq import RateLimitError

        self.cita.modalidad, self.cita.id_evento_google = 'En línea', 'evento-automatico'
        self.cita.save(update_fields=['modalidad', 'id_evento_google'])
        manual = Cita.objects.create(paciente=self.paciente, psicologo=self.doctor, fecha=date(2026, 12, 27),
                                     hora=time(8), modalidad='En línea', id_evento_google='evento-manual')
        ahora = motor.hora_revision(self.cita)
        respuesta = SimpleNamespace(choices=[
            SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(self.respuesta())))])
        http = httpx.Response(429, headers={'Retry-After': '120'}, request=httpx.Request('POST', 'https://example.test'))
        llamada = cliente.return_value.__enter__.return_value.chat.completions.create
        llamada.side_effect = [RateLimitError('Carga de prueba', response=http, body=None), respuesta, respuesta]
        with patch('core.flujo_clinico._leer_meet', return_value=[{'title': 'Notas de Gemini', 'fileId': 'notas-prueba'}]), \
                patch('core.flujo_clinico._leer_documentos', return_value='Texto ficticio.'), \
                patch('core.orquestador.timezone.now') as reloj:
            reloj.return_value = ahora
            motor.solicitar_documental(manual, self.admin, proveedor='groq')
            motor.correr()
            self.assertEqual(llamada.call_count, 1)
            estados = TrabajoProceso.objects.filter(cita__in=[manual, self.cita], etapa='ia')
            self.assertEqual(list(estados.values_list('error', flat=True)), ['groq_limite', 'groq_limite'])
            self.assertEqual(set(estados.values_list('proximo_intento', flat=True)), {ahora + timedelta(seconds=120)})
            actividad = self.client.get(reverse('orquestacion_datos')).json()['actividad_automatica']
            self.assertEqual(actividad['estado'], 'groq_en_espera')
            reloj.return_value += timedelta(seconds=119)
            motor.correr()
            self.assertEqual(llamada.call_count, 1)
            reloj.return_value += timedelta(seconds=1)
            motor.correr()
        self.assertEqual([registro.kwargs['api_key'] for registro in cliente.call_args_list],
                         ['ficticia-1', 'ficticia-1', 'ficticia-2'])
        self.assertEqual(ReporteClinicoPDF.objects.filter(cita__in=[manual, self.cita], correo_enviado=True).count(), 4)

    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-ficticio')
    @patch('core.views._obtener_logo_base64', return_value='')
    @patch('core.flujo_clinico._leer_documentos', return_value='Contenido ficticio de Meet.')
    def test_citas_simultaneas_esperan_sus_documentos_por_separado(self, documentos, logo, pdf):
        self.cita.modalidad, self.cita.id_evento_google = 'En línea', 'evento-a'
        self.cita.save(update_fields=('modalidad', 'id_evento_google'))
        otra = Cita.objects.create(
            fecha=self.cita.fecha, hora=self.cita.hora, modalidad='En línea', id_evento_google='evento-b',
            paciente=User.objects.create_user('otra-persona', email='p2@example.test'),
            psicologo=PerfilPsicologo.objects.create(usuario=User.objects.create_user('otro-doctor', email='d2@example.test'),
                                                    cedula_profesional='ficticio-2'),
        )
        notas = {'title': 'Notas de Gemini', 'fileUrl': 'https://docs.google.com/document/d/notas/edit'}
        transcripcion = {'title': 'Transcripción', 'fileUrl': 'https://docs.google.com/document/d/texto/edit'}
        momento = motor.hora_revision(self.cita)
        with patch('core.orquestador.timezone.now', return_value=momento), \
                patch('core.flujo_clinico._leer_meet',
                      side_effect=lambda cita: [notas, transcripcion] if cita.pk == self.cita.pk else []), \
                patch('core.groq_clinico.generar', return_value=self.respuesta()) as ia:
            motor.correr()
            datos = self.client.get(reverse('orquestacion_datos')).json()['actividad_automatica']['grupos']
        ia.assert_called_once()
        self.assertEqual(documentos.call_count, 2)
        self.assertTrue(ReporteClinicoPDF.objects.filter(cita=self.cita, correo_enviado=True).exists())
        self.assertFalse(ReporteClinicoPDF.objects.filter(cita=otra).exists())
        trabajo = TrabajoProceso.objects.get(cita=otra, etapa='meet')
        self.assertEqual(trabajo.error, 'sin_documentos')
        self.assertGreater(trabajo.proximo_intento, momento)
        self.assertEqual(datos['entregadas']['citas'][0]['id'], self.cita.pk)
        self.assertEqual(datos['espera_material']['citas'][0]['id'], otra.pk)

    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-ficticio')
    @patch('core.views._obtener_logo_base64', return_value='')
    def test_nota_del_psicologo_guardada_durante_la_consulta_de_groq(self, logo, pdf):
        GrabacionSesion.objects.create(cita=self.cita, psicologo=self.doctor,
                                       transcripcion='Transcripción ficticia.')
        momento = motor.hora_revision(self.cita)

        def redactar(cita, texto, nota, *, transcripcion):
            self.assertIsNone(nota)
            HistorialClinico.objects.create(cita=cita, paciente=cita.paciente, psicologo=cita.psicologo,
                                           notas_sesion='Texto escrito por el psicólogo.')
            return self.respuesta()

        with patch('core.orquestador.timezone.now', return_value=momento), \
                patch('core.groq_clinico.generar', side_effect=redactar):
            motor.correr()
        self.assertFalse(ReporteClinicoPDF.objects.exists())
        self.assertEqual(TrabajoProceso.objects.get(cita=self.cita, etapa='escritura').error, 'nota_actualizada')
        with patch('core.orquestador.timezone.now', return_value=momento + timedelta(minutes=2)), \
                patch('core.groq_clinico.generar', return_value=self.respuesta('Complemento con evidencia.')) as ia:
            motor.correr()
        self.assertEqual(ia.call_args.args[2].notas_sesion, 'Texto escrito por el psicólogo.')
        nota = HistorialClinico.objects.get(cita=self.cita)
        self.assertEqual(nota.notas_sesion, 'Texto escrito por el psicólogo.')
        revision = EstadoFlujoSesion.objects.get(cita=self.cita).datos_clinicos['documental']
        self.assertEqual(revision['complemento']['notas_sesion'], 'Complemento con evidencia.')
        self.assertEqual(ReporteClinicoPDF.objects.filter(cita=self.cita, correo_enviado=True).count(), 2)

    def test_lista_reciente_y_simulacion_sin_escrituras(self):
        url = reverse('orquestacion_citas_prueba')
        simular = reverse('orquestacion_simular_cita', args=[self.cita.pk])
        panel = self.client.get(reverse('panel_admin_automatizacion_notas'))
        self.assertContains(panel, 'Procesar una cita')
        self.assertContains(panel, url)
        with patch('core.centro_operaciones.timezone.now', return_value=self.inicio + timedelta(days=1)), \
                patch('core.gemini_clinico._llamar') as externo:
            self.assertEqual(self.client.get(url).json()['citas'][0]['id'], self.cita.pk)
            self.assertEqual(self.client.get(simular).status_code, 405)
            inicio = self.client.post(simular, {'paso': 'inicio'})
            resultado = self.client.post(simular, {'paso': 'ipp'})
        self.assertEqual(len(inicio.json()['etapas']), 8)
        self.assertEqual(resultado.status_code, 200)
        self.assertIn('IPP no registrado', resultado.json()['mensaje'])
        externo.assert_not_called()
        self.assertFalse(TrabajoProceso.objects.exists())
        self.assertFalse(EstadoFlujoSesion.objects.exists())
        self.assertFalse(ReporteClinicoPDF.objects.exists())
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_selector_sigue_visible_con_el_maestro_apagado(self):
        with self.settings(ORQUESTADOR_ACTIVO=False):
            panel = self.client.get(reverse('panel_admin_automatizacion_notas'))
        self.assertContains(panel, 'Envío clínico automático desactivado.')
        self.assertContains(panel, 'Procesar una cita')
        self.assertContains(panel, reverse('orquestacion_citas_prueba'))
        self.assertContains(panel, 'js/pruebas_orquestador.js')

    def test_pausar_el_modo_automatico_detiene_trabajos_programados(self):
        from .views import procesar_citas_pendientes_de_reporte

        motor.registrar(self.cita)
        self.assertEqual(self.client.post(reverse('orquestacion_modo'), {'modo': 'manual'}).status_code, 200)
        self.assertEqual(self.client.get(reverse('procesar_reportes_citas_manual')).status_code, 405)
        momento = motor.hora_revision(self.cita) + timedelta(minutes=1)
        with patch('core.orquestador.timezone.now', return_value=momento), \
                patch('core.orquestador.ejecutar') as ejecutar:
            self.assertFalse(motor.modo_automatico())
            self.assertEqual(motor.correr()['etapas'], 0)
            self.assertEqual(procesar_citas_pendientes_de_reporte(), 0)
        ejecutar.assert_not_called()
        self.assertFalse(TrabajoProceso.objects.filter(cita=self.cita, intentos__gt=0).exists())
        self.assertEqual(len(mail.outbox), 0)

    @patch.dict('os.environ', {'HOPE_GEMINI_API_KEY': 'clave-demo', 'HOPE_GEMINI_MODELO': 'gemini-prueba',
                               'HOPE_GEMINI_CLINICO_AUTORIZADO': '1'})
    @patch('core.gemini_clinico.requests.post')
    def test_la_prueba_gemini_solo_envia_el_ejercicio_fijo(self, enviar):
        nota = HistorialClinico.objects.create(cita=self.cita, paciente=self.paciente, psicologo=self.doctor,
                                               notas_sesion='TEXTO_PRIVADO_EXPEDIENTE')
        GrabacionSesion.objects.create(cita=self.cita, psicologo=self.doctor,
                                       transcripcion='TEXTO_PRIVADO_TRANSCRIPCION')
        enviar.return_value.json.return_value = {'candidates': [{
            'finishReason': 'STOP', 'content': {'parts': [{'text': json.dumps(self.respuesta())}]},
        }]}
        with patch('core.centro_operaciones.timezone.now', return_value=self.inicio + timedelta(days=1)):
            respuesta = self.client.post(reverse('orquestacion_simular_cita', args=[self.cita.pk]),
                                          {'paso':'ia', 'gemini_demo': '1'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertIn('ejercicio universitario ficticio', respuesta.json()['mensaje'])
        llamada = enviar.call_args.kwargs['json']
        self.assertEqual(json.loads(llamada['contents'][0]['parts'][0]['text']), gemini.CASO_ACADEMICO)
        self.assertIn('ejercicio universitario ficticio', llamada['systemInstruction']['parts'][0]['text'])
        self.assertNotIn('TEXTO_PRIVADO', json.dumps(llamada))
        nota.refresh_from_db()
        self.assertEqual(nota.notas_sesion, 'TEXTO_PRIVADO_EXPEDIENTE')
        self.assertFalse(TrabajoProceso.objects.exists())
        self.assertFalse(ReporteClinicoPDF.objects.exists())
        self.assertEqual(len(mail.outbox), 0)
        enviar.reset_mock()
        for invocar in (lambda: gemini.generar(self.cita, 'Texto de sesión', nota),
                        lambda: gemini.transcribir(b'audio')):
            with self.assertRaises(gemini.ErrorGemini) as error:
                invocar()
            self.assertEqual(error.exception.codigo, 'gemini_clinico_no_disponible')
        enviar.assert_not_called()

    @patch.dict('os.environ', {'HOPE_GEMINI_API_KEY': 'clave-prueba', 'HOPE_GEMINI_MODELO': 'gemini-prueba'})
    @patch('core.gemini_clinico.requests.post')
    def test_gemini_de_prueba_informa_la_bitacora_sin_usar_ni_guardar_datos_de_citas(self, enviar):
        url = reverse('orquestacion_prueba_gemini')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.post(url).status_code, 403)
        enviar.assert_not_called()

        self.client.force_login(self.admin)
        datos = self.respuesta()
        datos['bitacora'] = {campo: 'Apartado ficticio — revisión' for campo in gemini.CAMPOS}
        enviar.return_value.json.return_value = {'candidates': [{
            'finishReason': 'STOP', 'content': {'parts': [{'text': json.dumps(datos)}]},
        }]}
        respuesta = self.client.post(url, {'cita': self.cita.pk, 'texto': 'NO_ENVIAR_A_GEMINI'})
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(respuesta.json()['bitacora'], datos['bitacora'])
        self.assertEqual(respuesta.json()['transcripcion'], gemini.CASO_ACADEMICO['material_sesion'])
        self.assertEqual(json.loads(enviar.call_args.kwargs['json']['contents'][0]['parts'][0]['text']),
                         gemini.CASO_ACADEMICO)
        self.assertFalse(HistorialClinico.objects.exists())
        self.assertFalse(EstadoFlujoSesion.objects.exists())
        self.assertFalse(TrabajoProceso.objects.exists())
        self.assertFalse(mail.outbox)

    @patch.dict('os.environ', {'HOPE_GROQ_CLINICO_AUTORIZADO': '1', 'GROQ_API_KEY': 'solo-pruebas',
                               'HOPE_GROQ_MODELO': 'openai/gpt-oss-120b'})
    @patch('core.groq_clinico.Groq')
    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-prueba-groq')
    @patch('core.views._obtener_logo_base64', return_value='')
    def test_groq_completa_las_etapas_reales_con_el_modelo_elegido(self, logo, pdf, cliente):
        self.cita.modalidad = 'En línea'
        self.cita.id_evento_google = 'evento-groq'
        self.cita.save(update_fields=['modalidad', 'id_evento_google'])
        nota = self.respuesta()
        nota['bitacora'] = {campo: f'Contenido registrado para {campo}.' for campo in gemini.CAMPOS}
        nota['bitacora']['recomendaciones'] += '\n\n\n\nMantener el acuerdo de la sesión.'
        nota['paciente']['recomendaciones'] = 'Texto sugerido por la IA que queda fuera de la versión del paciente.'
        completions = cliente.return_value.__enter__.return_value.chat.completions
        completions.create.return_value.choices = [
            SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content=json.dumps(nota))),
        ]
        cita_real = reverse('orquestacion_ejecutar_real', args=[self.cita.pk])
        notas = {'title': 'Notas de Gemini', 'fileId': 'notas'}
        transcripcion = {'title': 'Transcripción', 'fileId': 'transcripcion'}
        with patch('core.orquestador.timezone.now', return_value=motor.hora_revision(self.cita)), \
                patch('core.flujo_clinico._leer_meet', return_value=[notas, transcripcion]), \
                patch('core.flujo_clinico._leer_documentos', side_effect=[
                    'dic 27, 2026\nSesión HOPE: Ejemplo\nNotas ficticias.\nRevisa las notas de Gemini para asegurarte.',
                    'Transcripción ficticia. Acordaron anotar las emociones del día.']):
            self.assertEqual(self.client.post(cita_real, {'proveedor': 'gemini'}).status_code, 400)
            self.assertEqual(self.client.post(cita_real, {'proveedor': 'groq'}).status_code, 202)
            motor.correr()
        argumentos = completions.create.call_args.kwargs
        self.assertEqual(argumentos['model'], 'openai/gpt-oss-120b')
        self.assertEqual(argumentos['reasoning_effort'], 'high')
        self.assertFalse(argumentos['include_reasoning'])
        self.assertTrue(argumentos['response_format']['json_schema']['strict'])
        self.assertIn('Transcripción ficticia', argumentos['messages'][1]['content'])
        self.assertNotIn('Revisa las notas de Gemini', argumentos['messages'][1]['content'])
        guardada = HistorialClinico.objects.get(cita=self.cita)
        self.assertEqual(guardada.como_llega, nota['bitacora']['como_llega'])
        self.assertEqual(guardada.recomendaciones, nota['bitacora']['recomendaciones'].replace('\n\n\n\n', '\n\n'))
        self.assertEqual(ReporteClinicoPDF.objects.filter(cita=self.cita, correo_enviado=True).count(), 2)
        self.assertNotIn(nota['paciente']['recomendaciones'], pdf.call_args_list[0].args[0])
        self.assertIn('el registro de emociones', pdf.call_args_list[0].args[0])
        self.assertIn('qué fue fácil o difícil', pdf.call_args_list[0].args[0])
        self.assertEqual(len(mail.outbox), 2)

    @patch.dict('os.environ', {'GROQ_API_KEY': 'solo-pruebas', 'HOPE_GROQ_CLINICO_AUTORIZADO': '0'})
    @patch('core.groq_clinico.Groq')
    def test_groq_no_recibe_material_clinico_sin_habilitacion(self, cliente):
        from . import groq_clinico

        with self.assertRaises(groq_clinico.ErrorGroq) as error:
            groq_clinico.generar(self.cita, 'Material que queda dentro de HOPE.', None)
        self.assertEqual(error.exception.codigo, 'groq_no_autorizado')
        cliente.assert_not_called()

    @patch('core.views._obtener_logo_base64', return_value='')
    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-prueba-ficticia')
    def test_prueba_genera_pdfs_y_smtp_solo_a_la_cuenta_administradora(self, convertir, logo):
        self.admin.email = 'admin@example.test'
        self.admin.save(update_fields=('email',))
        url = reverse('orquestacion_simular_cita', args=[self.cita.pk])
        adjuntos = {}
        with patch('core.centro_operaciones.timezone.now', return_value=self.inicio + timedelta(days=1)):
            for tipo in ('paciente', 'psicologo'):
                respuesta = self.client.post(url, {'paso': 'pdf_' + tipo}).json()
                self.assertEqual(respuesta['estado'], 'ok')
                adjuntos['pdf_' + tipo] = respuesta['pdf']
                adjuntos['firma_' + tipo] = respuesta['firma']
            prueba = self.client.post(url, {'paso': 'correo', **adjuntos})
            self.assertEqual(prueba.json()['estado'], 'ok')
            self.assertEqual(len(mail.outbox), 0)
            alterados = {**adjuntos, 'pdf_paciente': base64.b64encode(b'%PDF-cambiado').decode()}
            rechazo = self.client.post(url, {'paso': 'correo', 'enviar_demo': '1', **alterados})
            self.assertEqual(rechazo.json()['estado'], 'error')
            self.assertEqual(len(mail.outbox), 0)
            envio = self.client.post(url, {'paso': 'correo', 'enviar_demo': '1', **adjuntos})
        self.assertEqual(envio.json()['estado'], 'ok')
        self.assertEqual(convertir.call_count, 2)
        self.assertIn('Paciente ficticio', convertir.call_args.args[0])
        self.assertEqual([msg.to for msg in mail.outbox], [['admin@example.test'], ['admin@example.test']])
        self.assertTrue(all('[PRUEBA HOPE]' in msg.subject for msg in mail.outbox))
        self.assertFalse(ReporteClinicoPDF.objects.exists())

    def test_prueba_rechaza_csrf_con_mensaje_json(self):
        from django.test import Client

        admin = Client(enforce_csrf_checks=True)
        admin.force_login(self.admin)
        respuesta = admin.post(reverse('orquestacion_simular_cita', args=[self.cita.pk]), {'paso': 'inicio'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json()['codigo'], 'csrf')

    @patch('core.views.convertir_html_a_pdf', return_value=b'%PDF-documental')
    @patch('core.views._obtener_logo_base64', return_value='')
    @patch('core.flujo_clinico._leer_documentos', return_value='Resumen\nTexto reservado para el psicólogo.\nDetalles\nDocumento de prueba.')
    def test_ejecucion_real_de_2026_usa_documento_sin_transcripcion_ni_ipp(self, leer, logo, convertir):
        self.cita.fecha = date(2026, 12, 27)
        self.cita.modalidad = 'En línea'
        self.cita.id_evento_google = 'evento-notas'
        self.cita.save()
        adjunto = {'title': 'Notas de Gemini', 'fileId': 'documento-privado'}
        url = reverse('orquestacion_ejecutar_real', args=[self.cita.pk])
        momento = motor.hora_revision(self.cita) + timedelta(minutes=1)
        with patch('core.orquestador.timezone.now', return_value=momento), \
                patch('core.flujo_clinico._leer_meet', return_value=[adjunto]), \
                patch('core.gemini_clinico._llamar') as gemini_externo, \
                patch('core.views._generar_bitacora_con_ia_de_texto') as groq_externo:
            self.assertEqual(self.client.post(url).status_code, 202)
            motor.correr()
            self.assertEqual(self.client.post(url).json()['estado'], 'entregado')
            motor.correr()
        leer.assert_called_once_with([adjunto])
        gemini_externo.assert_not_called()
        groq_externo.assert_not_called()
        nota = HistorialClinico.objects.get(cita=self.cita)
        self.assertEqual(nota.notas_sesion, 'Texto reservado para el psicólogo.')
        self.assertEqual(ReporteClinicoPDF.objects.filter(cita=self.cita, correo_enviado=True).count(), 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('IPP no registrado', convertir.call_args_list[0].args[0])
        self.assertNotIn('Texto reservado para el psicólogo.', convertir.call_args_list[0].args[0])
        self.assertIn('Texto reservado para el psicólogo.', convertir.call_args_list[1].args[0])
        self.assertTrue(motor.modo_automatico())

    def test_ejecucion_real_respeta_horario_y_permisos(self):
        url = reverse('orquestacion_ejecutar_real', args=[self.cita.pk])
        with patch('core.orquestador.timezone.now', return_value=self.inicio + timedelta(minutes=29)):
            self.assertEqual(self.client.post(url).status_code, 409)
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(TrabajoProceso.objects.exists())

    def test_lectura_drive_forza_utf8_y_conserva_los_cuatro_apartados(self):
        from requests import Response
        from .flujo_clinico import _leer_documentos

        texto = ('¿Cómo llega el paciente?\nAl inicio describió preocupación.\n'
                 'Notas privadas del desarrollo\nRegistró el contexto de sus emociones.\n'
                 '¿Qué se llevó de la sesión?\nIdentificó una situación concreta.\n'
                 'Cierre y recomendaciones\nAl cierre acordaron el seguimiento.\n'
                 'Próximos pasos\nPersona Ejemplo Ficticia\n* Revisar el registro.\n\n\n'
                 '¿Quieres ver más? Ver las notas completas\n\n\n'
                 'Revisa las notas de Gemini para asegurarte de que sean precisas.\n'
                 'dic 27, 2026\nSesión HOPE: Ejemplo\nInvitado ejemplo@example.com\n'
                 'Archivos adjuntos Sesión HOPE: Ejemplo\nRegistros de la reunión Transcripción')
        respuesta = Response()
        respuesta.status_code = 200
        respuesta.headers['Content-Type'] = 'text/plain'
        respuesta.encoding = 'ISO-8859-1'
        respuesta._content = texto.encode('utf-8')
        with patch('core.flujo_clinico._credenciales'), \
                patch('google.auth.transport.requests.AuthorizedSession') as sesion:
            sesion.return_value.__enter__.return_value.get.return_value = respuesta
            leido = _leer_documentos([{'title': 'Notas de Gemini', 'fileId': 'notas'}])
        self.assertEqual(leido, texto)
        almacenado = texto.encode('utf-8').decode('latin-1')
        datos = motor._datos_documentales(almacenado, None)
        self.assertIn('describió preocupación', datos['bitacora']['como_llega'])
        self.assertIn('sus emociones', datos['bitacora']['notas_sesion'])
        self.assertIn('Identificó', datos['bitacora']['aprendizaje_paciente'])
        self.assertIn('acordaron el seguimiento', datos['bitacora']['como_se_va'])
        self.assertIn('por confirmar', datos['bitacora']['recomendaciones'])
        self.assertIn('\n\nPara revisión profesional', datos['psicologo']['apoyo_ultima_sesion'])
        recomendacion = datos['bitacora']['recomendaciones']
        self.assertIn('* Revisar el registro.', recomendacion)
        for pie in ('Persona Ejemplo Ficticia', '¿Quieres ver más?', 'Revisa las notas', 'Archivos adjuntos'):
            self.assertNotIn(pie, recomendacion)
        self.assertIn('próxima consulta', datos['paciente']['recomendaciones'])
        self.assertIn('una pregunta', datos['paciente']['objetivo_tarea'])
        self.assertLessEqual(len(datos['psicologo']['apoyo_ultima_sesion']), 700)

    def test_reinicio_3130_archiva_la_importacion_sin_borrar_fuentes_ni_ipp(self):
        reiniciar = import_module('core.migrations.0096_reiniciar_documental_3130').reiniciar
        cita = Cita.objects.create(pk=3130, paciente=self.paciente, psicologo=self.doctor,
            fecha=date(2026, 12, 27), hora=time(14), modalidad='En línea', reporte_enviado=True,
            id_evento_google='evento-original')
        nota = HistorialClinico.objects.create(cita=cita, paciente=self.paciente, psicologo=self.doctor,
                                               notas_sesion='Registro importado.')
        firma = gemini.firma_nota(nota)
        resto = {'manual_documental': True, 'texto_documental': 'Notas de fuente.',
                 'documental': {'firma': firma, 'estado': 'Nota incorporada desde la fuente de la cita.'}}
        estado = EstadoFlujoSesion.objects.create(cita=cita, datos_clinicos=resto,
            adjuntos=[{'fileId': 'notas-originales'}])
        ipp = RespuestaFormularioOrganica.objects.create(cita=cita, paciente=self.paciente,
                                                          respuestas={'ipp_1': 'siempre'}, puntaje=5)
        reporte = ReporteClinicoPDF.objects.create(cita=cita, paciente=self.paciente, psicologo=self.doctor,
            tipo_destinatario='paciente', archivo_pdf='archivo-anterior.pdf', correo_enviado=True,
            datos_ia_snapshot={'origen_documental': firma})
        log = LogEnvioReporteIPP.objects.create(cita=cita, resultado='Exitoso', tipo_destinatario='paciente')
        trabajos = motor.registrar(cita, self.admin)
        trabajos.update(estado='completado')
        nota.notas_sesion = 'Texto editado por el profesional.'
        nota.save(update_fields=['notas_sesion'])
        editor = SimpleNamespace(connection=connection)
        reiniciar(apps, editor)
        self.assertTrue(HistorialClinico.objects.filter(pk=nota.pk).exists())
        nota.notas_sesion = 'Registro importado.'
        nota.save(update_fields=['notas_sesion'])
        reiniciar(apps, editor)
        reiniciar(apps, editor)
        self.assertFalse(HistorialClinico.objects.filter(pk=nota.pk).exists())
        self.assertFalse(ReporteClinicoPDF.objects.filter(pk=reporte.pk).exists())
        self.assertTrue(RespuestaFormularioOrganica.objects.filter(pk=ipp.pk).exists())
        self.assertTrue(LogEnvioReporteIPP.objects.filter(pk=log.pk).exists())
        cita.refresh_from_db()
        self.assertFalse(cita.reporte_enviado)
        self.assertEqual(cita.id_evento_google, 'evento-original')
        self.assertEqual(motor._entregas_acreditadas(cita), set())
        self.assertFalse(trabajos.filter(habilitado=True).exists())
        estado.refresh_from_db()
        self.assertEqual(estado.datos_clinicos['texto_documental'], 'Notas de fuente.')
        self.assertEqual(estado.adjuntos, [{'fileId': 'notas-originales'}])
        self.assertEqual(estado.datos_clinicos['reinicio_documental']['reportes'][0]['archivo'], 'archivo-anterior.pdf')

        segundo_reinicio = import_module('core.migrations.0097_reprocesar_checkin_3130').reiniciar
        nota_groq = HistorialClinico.objects.create(cita=cita, paciente=self.paciente, psicologo=self.doctor,
                                                   notas_sesion='Registro generado con Groq.')
        firma = gemini.firma_nota(nota_groq)
        estado.datos_clinicos['documental'] = {'firma': firma, 'estado': 'Bitácora generada con Groq.'}
        estado.datos_clinicos['proveedor_documental'] = 'groq'
        estado.save(update_fields=['datos_clinicos'])
        nuevo = ReporteClinicoPDF.objects.create(cita=cita, paciente=self.paciente, psicologo=self.doctor,
            tipo_destinatario='paciente', archivo_pdf='archivo-groq.pdf', correo_enviado=True,
            datos_ia_snapshot={'origen_documental': firma, 'proveedor_documental': 'groq'})
        trabajos.filter(etapa='correo_paciente').update(error='entrega_incierta')
        segundo_reinicio(apps, editor)
        self.assertTrue(HistorialClinico.objects.filter(pk=nota_groq.pk).exists())
        trabajos.filter(etapa='correo_paciente').update(error='')
        segundo_reinicio(apps, editor)
        segundo_reinicio(apps, editor)
        estado.refresh_from_db()
        self.assertEqual(len(estado.datos_clinicos['historial_reinicios_documentales']), 1)
        self.assertEqual(estado.datos_clinicos['reinicio_documental']['reportes'][0]['archivo'], 'archivo-groq.pdf')
        self.assertEqual(estado.datos_clinicos['texto_documental'], 'Notas de fuente.')
        self.assertEqual(estado.datos_clinicos['proveedor_documental'], 'groq')
        self.assertEqual(estado.adjuntos, [{'fileId': 'notas-originales'}])
        self.assertFalse(ReporteClinicoPDF.objects.filter(pk=nuevo.pk).exists())
        self.assertFalse(HistorialClinico.objects.filter(pk=nota_groq.pk).exists())
        self.assertTrue(RespuestaFormularioOrganica.objects.filter(pk=ipp.pk).exists())
        self.assertFalse(trabajos.filter(habilitado=True).exists())

    def test_comida_en_bloque_personalizado_y_modalidad_inicial(self):
        dia = self.inicio.date() + timedelta(days=14)
        esquema = EsquemaHorarioPsicologo.objects.create(psicologo=self.doctor, fecha_inicio=dia, fecha_fin=dia,
            hora_inicio=time(13), hora_fin=time(17), hora_comida_inicio=time(14), hora_comida_fin=time(15, 30))
        HorarioPersonalizadoDia.objects.create(esquema=esquema, dia_semana=dia.weekday(),
            hora_inicio=time(13, 30), hora_fin=time(17), tipo_sesion='individual')
        with patch('core.views.timezone.now', return_value=self.inicio + timedelta(days=2)):
            horas = obtener_slots_psicologo_para_dia(self.doctor, dia, modalidad='Presencial', paciente=self.paciente)
            self.assertNotIn('01:30 PM', horas)
            self.assertIn('03:30 PM', horas)
            Cita.objects.create(paciente=self.paciente, psicologo=self.doctor, fecha=self.cita.fecha-timedelta(days=1),
                                hora=time(10), modalidad='En línea', estado='Completada')
            self.assertFalse(psicologo_atiende_modalidad(self.doctor, 'Presencial', self.paciente))
            self.assertTrue(psicologo_atiende_modalidad(self.doctor, 'Presencial', self.paciente, tipo_sesion='pareja'))
