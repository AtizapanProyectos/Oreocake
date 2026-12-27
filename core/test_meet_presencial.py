"""Solo ejecutar con --settings=hope_project.settings_flujo_test."""
from datetime import time, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import flujo_clinico as flujo, orquestador as motor
from .meet_sesiones import asegurar_meet
from .models import Cita, PerfilPsicologo, UsuarioPerfil, HistorialClinico, EstadoFlujoSesion


@override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
                            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class MeetPresencialTests(TestCase):
    def setUp(self):
        self.paciente = User.objects.create_user('paciente', email='p@example.test')
        UsuarioPerfil.objects.create(usuario=self.paciente, nombre='Paciente')
        self.doctor = PerfilPsicologo.objects.create(usuario=User.objects.create_user('doctor'), cedula_profesional='TEST')
        self.admin = User.objects.create_superuser('admin')
        self.cita = Cita.objects.create(paciente=self.paciente, psicologo=self.doctor, modalidad='Presencial',
                                       fecha=timezone.localdate()+timedelta(days=1), hora=time(10))
        self.datos = {'link': 'https://meet.google.com/prueba', 'id_evento': 'evento'}

    @patch('core.views.generar_link_meet')
    def test_creacion_reutiliza_y_no_envia_correo(self, crear):
        crear.return_value = self.datos
        with patch('core.views.send_mail') as correo:
            self.assertEqual(asegurar_meet(self.cita.pk), self.datos['link'])
            asegurar_meet(self.cita.pk)
        crear.assert_called_once()
        correo.assert_not_called()
        self.assertTrue(crear.call_args.kwargs['evento_id'])

    @patch('core.views.generar_link_meet')
    def test_fallo_y_reintento_identico(self, crear):
        crear.side_effect = [None, self.datos]
        self.assertEqual(asegurar_meet(self.cita.pk), '')
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, 'Confirmada')
        asegurar_meet(self.cita.pk)
        self.assertEqual(crear.call_args_list[0], crear.call_args_list[1])

    def test_permisos_metodo_y_csrf(self):
        url = reverse('iniciar_meet_sesion', args=[self.cita.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.doctor.usuario)
        with patch('core.views.generar_link_meet', return_value=self.datos):
            self.assertEqual(self.client.post(url).url, self.datos['link'])
        from django.test import Client
        seguro = Client(enforce_csrf_checks=True)
        seguro.force_login(self.admin)
        self.assertEqual(seguro.post(url).status_code, 403)

    def test_cancelada_no_crea(self):
        self.cita.estado = 'Cancelada'; self.cita.save()
        with patch('core.views.generar_link_meet') as crear:
            asegurar_meet(self.cita.pk)
        crear.assert_not_called()

    @patch('core.views._enviar_correo_pase_admision', return_value=1)
    @patch('core.views.generar_link_meet')
    def test_confirmacion_prepara_meet_y_conserva_pase(self, crear, pase):
        from django.test import RequestFactory
        from .views import _notificar_cita_paciente
        crear.return_value = self.datos
        _notificar_cita_paciente(self.cita, RequestFactory().get('/'))
        crear.assert_called_once(); pase.assert_called_once()
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.enlace_meet, self.datos['link'])

    @patch('core.views._enviar_correo_pase_admision', return_value=1)
    @patch('core.views.generar_link_meet')
    def test_admin_y_recepcion_confirmadas_crean_meet(self, crear, pase):
        from .models import EsquemaHorarioPsicologo
        crear.return_value = self.datos
        self.doctor.modalidad_atencion = 'Mixto'; self.doctor.save()
        EsquemaHorarioPsicologo.objects.create(psicologo=self.doctor, fecha_inicio=self.cita.fecha,
                                              fecha_fin=self.cita.fecha, hora_inicio=time(9), hora_fin=time(17))
        self.client.force_login(self.admin)
        for hora, ruta in [('11:00', 'admin_guardar_cita_paciente'), ('12:00', 'recepcion_confirmar_cita')]:
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = self.client.post(reverse(ruta), {
                    'paciente_id': self.paciente.pk, 'fecha': self.cita.fecha.isoformat(), 'hora': hora,
                    'modalidad': 'Presencial', 'tipo_servicio': 'individual', 'es_tectum': '0',
                    **({'metodo_pago_presencial': 'efectivo'} if ruta == 'recepcion_confirmar_cita' else {}),
                })
            self.assertEqual(respuesta.json()['status'], 'success', respuesta.content)
            self.assertTrue(Cita.objects.get(hora=hora).enlace_meet)
        self.assertEqual(crear.call_count, 2)

    @patch('core.views._enviar_correo_pase_admision', return_value=1)
    def test_reagendar_presencial_actualiza_mismo_evento(self, pase):
        from .models import EsquemaHorarioPsicologo
        self.cita.id_evento_google = 'original'; self.cita.enlace_meet = self.datos['link']; self.cita.save()
        EsquemaHorarioPsicologo.objects.create(psicologo=self.doctor, fecha_inicio=self.cita.fecha,
                                              fecha_fin=self.cita.fecha, hora_inicio=time(9), hora_fin=time(17))
        self.doctor.modalidad_atencion = 'Mixto'; self.doctor.save()
        self.client.force_login(self.paciente)
        with patch('core.views._servicio_calendar') as servicio:
            respuesta = self.client.post(reverse('reagendar_cita'), {
                'cita_id': self.cita.pk, 'fecha': self.cita.fecha.isoformat(), 'hora': '14:00'})
        self.assertEqual(respuesta.json()['status'], 'success')
        self.assertEqual(servicio.return_value.events.return_value.patch.call_args.kwargs['eventId'], 'original')
        self.cita.refresh_from_db(); self.assertEqual(self.cita.modalidad, 'Presencial')

    @patch('core.views.generar_link_meet')
    def test_comando_preview_ejecucion_y_pasadas(self, crear):
        crear.return_value = self.datos
        pasada = Cita.objects.create(paciente=self.paciente, psicologo=self.doctor, modalidad='Presencial',
                                    fecha=timezone.localdate()-timedelta(days=1), hora=time(10))
        call_command('preparar_meet_presenciales', stdout=StringIO())
        crear.assert_not_called()
        call_command('preparar_meet_presenciales', ejecutar=True, stdout=StringIO())
        call_command('preparar_meet_presenciales', ejecutar=True, stdout=StringIO())
        crear.assert_called_once()
        pasada.refresh_from_db(); self.assertFalse(pasada.enlace_meet)

    @patch('core.views.generar_link_meet')
    def test_comando_respeta_fecha_inicial(self, crear):
        salida = StringIO()
        call_command('preparar_meet_presenciales', desde=self.cita.fecha+timedelta(days=1),
                     ejecutar=True, stdout=salida)
        crear.assert_not_called()
        self.assertIn('Citas pendientes: 0', salida.getvalue())

    @patch('core.views._servicio_calendar')
    def test_recupera_evento_google_existente(self, servicio):
        from .views import generar_link_meet
        servicio.return_value.events.return_value.get.return_value.execute.return_value = {'id': 'existente', 'hangoutLink': self.datos['link']}
        datos = generar_link_meet(self.cita.fecha, self.cita.hora, 'P', 'D', '', '', evento_id='existente')
        self.assertEqual(datos['id_evento'], 'existente')
        servicio.return_value.events.return_value.insert.assert_not_called()

    def test_api_conserva_modalidad_y_enlaces_separados(self):
        self.cita.fecha = timezone.localdate(); self.cita.enlace_meet = self.datos['link']; self.cita.save()
        self.client.force_login(self.admin)
        datos = self.client.get(reverse('api_citas_hoy')).json()[0]
        self.assertEqual(datos['modalidad'], 'Presencial')
        self.assertEqual(datos['link_meet'], self.datos['link'])
        self.assertIn('/sesion-previa/', datos['link_sesion'])

    def test_ipp_presencial_no_redirige_a_meet(self):
        self.cita.enlace_meet = self.datos['link']; self.cita.save()
        self.client.force_login(self.paciente)
        respuesta = self.client.get(reverse('formulario_previo_meet', args=[self.cita.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, self.datos['link'])

    def pasada(self):
        self.cita.fecha = timezone.localdate()-timedelta(days=1)
        self.cita.id_evento_google = 'evento'; self.cita.save()

    @override_settings(ORQUESTADOR_ACTIVO=True)
    def test_orquestador_procesa_meet_y_espera_ipp(self):
        self.pasada()
        notas = {campo: 'Contenido' for campo in flujo.CAMPOS}
        motor.solicitar(self.cita, self.admin)
        with patch('core.flujo_clinico._leer_meet', return_value=[{'fileUrl': 'documento'}]), \
             patch('core.flujo_clinico._leer_documentos', return_value='Texto clínico'), \
             patch('core.views._generar_bitacora_con_ia_de_texto', return_value=notas):
            motor.correr()
        self.assertEqual(HistorialClinico.objects.get(cita=self.cita).notas_sesion, 'Contenido')
        self.assertFalse(self.cita.reportes_pdf.exists())

    def test_directo_no_reporta_sin_ipp(self):
        from .views import _procesar_reporte_de_una_cita_detallado
        self.pasada()
        HistorialClinico.objects.create(cita=self.cita, paciente=self.paciente, psicologo=self.doctor, notas_sesion='Nota')
        with patch('core.views._construir_datos_checkin_paciente') as ia:
            ok, mensaje, _ = _procesar_reporte_de_una_cita_detallado(self.cita.pk)
        self.assertFalse(ok); self.assertIn('IPP', mensaje); ia.assert_not_called()

    def test_borrador_audio_e_inasistencia_se_conservan(self):
        from .views import generar_bitacora_automatica_meet
        self.pasada()
        nota = HistorialClinico.objects.create(cita=self.cita, paciente=self.paciente, psicologo=self.doctor,
                                               notas_sesion='Borrador', pendiente_revision_audio=True)
        with patch('core.views._generar_bitacora_con_ia_de_texto') as ia:
            self.assertFalse(generar_bitacora_automatica_meet(self.cita.pk)[0])
        ia.assert_not_called(); nota.refresh_from_db(); self.assertEqual(nota.notas_sesion, 'Borrador')
        self.cita.registro_llegada = 'No Vino'; self.cita.save()
        with self.assertRaises(flujo.PasoBloqueado):
            flujo._prerrequisitos(self.cita, 'meet')

    def test_directo_presencial_lee_documentos_y_guarda_sin_ipp(self):
        from .views import generar_bitacora_automatica_meet
        self.pasada()
        notas = {campo: 'Contenido clínico' for campo in flujo.CAMPOS}
        with patch.dict('os.environ', {'GOOGLE_TOKEN_JSON': '{}'}), \
             patch('google.oauth2.credentials.Credentials.from_authorized_user_info'), \
             patch('googleapiclient.discovery.build') as google, \
             patch('core.views._extraer_texto_de_google_doc', return_value='Texto de Gemini') as leer, \
             patch('core.views._generar_bitacora_con_ia_de_texto', return_value=notas):
            consulta = google.return_value.events.return_value.get.return_value.execute
            consulta.return_value = {'attachments': []}
            self.assertFalse(generar_bitacora_automatica_meet(self.cita.pk)[0])
            self.assertFalse(HistorialClinico.objects.filter(cita=self.cita).exists())
            consulta.return_value = {'attachments': [{'fileUrl': 'https://docs.google.com/document/d/prueba', 'title': 'Notas'}]}
            self.assertTrue(generar_bitacora_automatica_meet(self.cita.pk)[0])
            self.assertEqual(google.return_value.events.return_value.get.call_args.kwargs['eventId'], 'evento')
            leer.assert_called_once()
            self.assertTrue(generar_bitacora_automatica_meet(self.cita.pk)[0])
            leer.assert_called_once()
        nota = HistorialClinico.objects.get(cita=self.cita)
        self.assertEqual(nota.notas_sesion, 'Contenido clínico')
        self.assertFalse(nota.pendiente_revision_audio)

    def test_botones_agenda_y_expediente(self):
        self.cita.fecha = timezone.localdate(); self.cita.hora = time(23, 59); self.cita.save()
        self.client.force_login(self.doctor.usuario)
        url = reverse('iniciar_meet_sesion', args=[self.cita.pk])
        self.assertContains(self.client.get(reverse('panel_doctor')), url)
        self.assertContains(self.client.get(reverse('detalle_paciente', args=[self.paciente.pk])), url)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('panel_admin')), 'm-meet-presencial')
        self.assertContains(self.client.get(reverse('detalle_paciente', args=[self.paciente.pk])), url)

    @patch('core.views._enviar_correo_pase_admision', return_value=1)
    @patch('core.views.generar_link_meet')
    def test_plan_confirmado_prepara_cuatro_meet(self, crear, pase):
        from django.test import RequestFactory
        from .models import PlanMensual
        from .planes_mensuales import _confirmar
        crear.return_value = self.datos
        plan = PlanMensual.objects.create(paciente=self.paciente, creado_por=self.admin,
            tipo_servicio='individual', modalidad='Presencial', monto=440, origen='admin',
            vence=timezone.now()+timedelta(minutes=15))
        for semana in range(4):
            Cita.objects.create(paciente=self.paciente, psicologo=self.doctor,
                fecha=self.cita.fecha+timedelta(days=7*semana), hora=time(11),
                modalidad='Presencial', estado='Pendiente', plan_mensual=plan)
        with self.captureOnCommitCallbacks(execute=True):
            _confirmar(plan, RequestFactory().get('/'))
        self.assertEqual(crear.call_count, 4)
        self.assertEqual(plan.citas.exclude(enlace_meet=self.datos['link']).count(), 0)
