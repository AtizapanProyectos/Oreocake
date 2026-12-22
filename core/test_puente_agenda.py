from datetime import date, time
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from core.models import Cita, PerfilPsicologo, UsuarioPerfil


class PuenteAgendaTest(TestCase):
    @patch.dict('os.environ', {'HOPE_PUENTE_AGENDA': '1'})
    def test_panel_temporal(self):
        hoy = date(2026, 12, 18)
        usuarios = {}
        for pk, nombre in [(20, 'msanchez'), (30, 'yrivera'), (40, 'otro')]:
            correo = f'psi.{nombre}@espaciohope.com'
            usuarios[pk] = User.objects.create_user(correo, email=correo, first_name=nombre)
            doc = PerfilPsicologo.objects.create(pk=pk, usuario=usuarios[pk], cedula_profesional=str(pk))
            paciente = User.objects.create_user(f'pac{pk}', first_name=f'Paciente{pk}')
            UsuarioPerfil.objects.create(usuario=paciente, nombre=paciente.first_name, psicologo_asignado=doc)
            Cita.objects.create(psicologo=doc, paciente=paciente, fecha=hoy, hora=time(11),
                                enlace_meet=f'https://example.org/privado{pk}')

        def revisar(pk, ids, fecha=hoy):
            self.client.force_login(usuarios[pk])
            with patch('core.views.timezone.now', return_value=timezone.make_aware(
                    timezone.datetime.combine(fecha, time(10)))):
                response = self.client.get('/panel-doctor/')
            self.assertEqual(response.status_code, 200)
            self.assertEqual({p['usuario'].username for p in response.context['pacientes_data']},
                             {f'pac{i}' for i in ids})
            if fecha == hoy:
                self.assertEqual({c.psicologo_id for c in response.context['citas_hoy']}, ids)
            for i in usuarios:
                if i in ids and fecha == hoy:
                    self.assertContains(response, f'privado{i}')
                elif i not in ids:
                    self.assertNotContains(response, f'privado{i}')
        revisar(20, {20})
        revisar(30, {20, 30})
        revisar(40, {40})
        revisar(30, {30}, date(2027, 1, 1))
        with patch.dict('os.environ', {'HOPE_PUENTE_AGENDA': '0'}):
            revisar(30, {30})
        User.objects.filter(pk=usuarios[30].pk).update(email='otra@example.org')
        revisar(30, {30})

    @patch.dict('os.environ', {'HOPE_PUENTE_AGENDA': '1'})
    @patch('django.utils.timezone.now', return_value=timezone.make_aware(timezone.datetime(2026, 12, 22, 15)))
    def test_cobertura_clinica_y_horarios(self, reloj):
        from core.models import EsquemaHorarioPsicologo, HistorialClinico, EventoAuditoria
        from core.views import obtener_slots_psicologo_para_dia
        dia = timezone.localdate()
        docs = {}
        for pk, nombre in [(20, 'msanchez'), (30, 'yrivera')]:
            correo = f'psi.{nombre}@espaciohope.com'
            u = User.objects.create_user(correo, email=correo, first_name=nombre)
            docs[pk] = PerfilPsicologo.objects.create(pk=pk, usuario=u, cedula_profesional=str(pk),
                                                     modalidad_atencion='Mixto')
            EsquemaHorarioPsicologo.objects.create(psicologo=docs[pk], fecha_inicio=dia, fecha_fin=dia,
                                                  hora_inicio=time(14), hora_fin=time(19))
        paciente = User.objects.create_user('paciente')
        UsuarioPerfil.objects.create(usuario=paciente, nombre='P', psicologo_asignado=docs[20])
        cita = Cita.objects.create(paciente=paciente, psicologo=docs[20], fecha=dia, hora=time(16))
        propio = User.objects.create_user('propio')
        UsuarioPerfil.objects.create(usuario=propio, nombre='Y', psicologo_asignado=docs[30])
        otra = Cita.objects.create(paciente=propio, psicologo=docs[30], fecha=dia, hora=time(17))
        self.assertNotIn('04:00 PM', obtener_slots_psicologo_para_dia(docs[30], dia))
        self.assertIn('05:00 PM', obtener_slots_psicologo_para_dia(docs[20], dia))
        self.client.force_login(docs[20].usuario)
        self.assertEqual(self.client.post(f'/sesiones/{otra.pk}/iniciar-meet/').status_code, 404)
        self.assertEqual(self.client.post('/guardar-expediente-global/', {'paciente_id': propio.pk}).status_code, 403)
        self.client.force_login(docs[30].usuario)
        with patch('core.meet_sesiones.asegurar_meet', return_value='https://meet.google.com/prueba'):
            self.assertEqual(self.client.post(f'/sesiones/{cita.pk}/iniciar-meet/').status_code, 302)
        self.assertEqual(self.client.get(f'/paciente/{paciente.pk}/').status_code, 200)
        respuesta = self.client.post('/guardar-expediente-global/', {
            'paciente_id': paciente.pk, 'recomendaciones_generales': 'Seguimiento'})
        self.assertEqual(respuesta.json()['status'], 'success')
        expediente = self.client.get('/obtener-expediente/', {'paciente_id': paciente.pk})
        self.assertEqual(expediente.json()['data']['recomendaciones'], 'Seguimiento')
        datos = {'paciente_id': paciente.pk, 'cita_id': cita.pk, 'notas_sesion': 'Prueba'}
        respuesta = self.client.post('/guardar-historial/', datos)
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        nota = HistorialClinico.objects.get(cita=cita)
        self.assertEqual(nota.psicologo_id, 20)
        datos.update(historial_id=nota.pk, notas_sesion='CorrecciÃ³n')
        self.assertEqual(self.client.post('/guardar-historial/', datos).status_code, 200)
        nota.refresh_from_db()
        self.assertEqual(nota.notas_sesion, 'CorrecciÃ³n')
        self.assertTrue(EventoAuditoria.objects.filter(usuario=docs[30].usuario, accion='puente.editar_nota').exists())
        with patch.dict('os.environ', {'HOPE_PUENTE_AGENDA': '0'}):
            self.assertEqual(self.client.post('/guardar-historial/', datos).status_code, 403)
            self.assertIn('04:00 PM', obtener_slots_psicologo_para_dia(docs[30], dia))
