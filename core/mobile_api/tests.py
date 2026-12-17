from copy import deepcopy
from datetime import time, timedelta
from uuid import uuid4
from unittest.mock import patch
import json
import os
from cryptography.fernet import Fernet
from django.db import connection

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.models import Cita, GrabacionSesion, PerfilPsicologo
from .views import digest


class MobileAdapterTests(TestCase):
    def setUp(self):
        self.storage_key = Fernet.generate_key()
        self.enterContext(patch.dict(os.environ, HOPE_MOBILE_RECORDING_ENABLED='1', HOPE_MOBILE_UPLOAD_ENABLED='1', HOPE_TRANSCRIPT_KEYS=self.storage_key.decode('ascii')))
        cache.clear()
        self.user = User.objects.create_user('presencial', email='presencial@example.test', password='clave-de-prueba')
        self.therapist = PerfilPsicologo.objects.create(usuario=self.user, cedula_profesional='mobile-1', modalidad_atencion='Presencial', esta_activo=False)
        self.other = User.objects.create_user('mixto', password='clave-de-prueba')
        self.other_therapist = PerfilPsicologo.objects.create(usuario=self.other, cedula_profesional='mobile-2', modalidad_atencion='Mixto')
        self.online = User.objects.create_user('online', password='clave-de-prueba')
        PerfilPsicologo.objects.create(usuario=self.online, cedula_profesional='mobile-3', modalidad_atencion='En línea')
        self.patient = User.objects.create_user('paciente', password='clave-de-prueba')
        self.appointment = Cita.objects.create(psicologo=self.therapist, paciente=self.patient, fecha=timezone.localdate(), hora=time(9), modalidad='Presencial')
        self.url = f'/appointments/{self.appointment.pk}/transcript/'
        self.client.force_login(self.user)

    def payload(self):
        samples = 16000 * 61 * 60
        return {'recording_id': str(uuid4()), 'revision': digest(''), 'audio_version': '__sin_audio__',
                'reviewed': True, 'sample_rate': 16000, 'total_samples': samples,
                'transcript': '  Inicio completo.\n' + 'Texto sin resumen. ' * 10000 + '\nÚltima palabra.  ',
                'chunks': [{'index': 0, 'start_sample': 0, 'end_sample': samples, 'state': 'transcribed', 'text': 'Texto íntegro del tramo.'}]}

    def post(self, payload):
        return self.client.post(self.url, payload, content_type='application/json')

    def test_same_credentials_email_and_username_restrict_modality(self):
        for identifier in (self.user.username, self.user.email):
            client = Client()
            response = client.post('/login/', {'identifier': identifier, 'password': 'clave-de-prueba'}, content_type='application/json')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(int(client.session['_auth_user_id']), self.user.pk)
        for user in (self.patient, self.online):
            response = Client().post('/login/', {'identifier': user.username, 'password': 'clave-de-prueba'}, content_type='application/json')
            self.assertEqual(response.status_code, 401)
        self.assertEqual(Client().post('/login/', {'identifier': self.other.username, 'password': 'clave-de-prueba'}, content_type='application/json').status_code, 200)

    def test_csrf_required_on_login_and_upload(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post('/login/', {}, content_type='application/json').status_code, 403)
        session = client.get('/session/').json()
        response = client.post('/login/', {'identifier': self.user.username, 'password': 'clave-de-prueba'}, content_type='application/json', HTTP_X_CSRFTOKEN=session['csrf_token'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(client.post(self.url, self.payload(), content_type='application/json').status_code, 403)

    def test_session_and_ownership_revalidated_every_request(self):
        self.assertTrue(self.client.get('/session/').json()['authenticated'])
        self.assertEqual(Client().get('/agenda/').status_code, 401)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.post(self.payload()).status_code, 404)
        self.client.force_login(self.user)
        self.therapist.modalidad_atencion = 'En línea'
        self.therapist.save(update_fields=['modalidad_atencion'])
        self.assertEqual(self.client.get('/agenda/').status_code, 403)
        self.assertEqual(self.post(self.payload()).status_code, 403)

    def test_61_minutes_keeps_full_text_without_audio_or_clinical_mutations(self):
        payload = self.payload()
        response = self.post(payload)
        self.assertEqual(response.status_code, 200, response.content)
        recording = GrabacionSesion.objects.get(cita=self.appointment)
        self.assertEqual(recording.transcripcion, payload['transcript'])
        self.assertEqual(recording.duracion_segundos, 3660)
        self.assertFalse(recording.audio)
        self.assertFalse(recording.transcripcion_anterior)
        encrypted_chunks = recording.notas_generadas['_mobile_chunks_encrypted']
        self.assertEqual(json.loads(Fernet(self.storage_key).decrypt(encrypted_chunks.encode('ascii'))), payload['chunks'])
        self.assertNotIn('_mobile_chunks', recording.notas_generadas)
        with connection.cursor() as cursor:
            cursor.execute('SELECT transcripcion FROM core_grabacionsesion WHERE id = %s', [recording.pk])
            raw = cursor.fetchone()[0]
        self.assertTrue(raw.startswith('hope:fernet:v1:'))
        self.assertNotIn('Última palabra', raw)
        self.assertEqual(self.client.get(self.url).json()['transcript'], payload['transcript'])
        self.assertEqual(response.json()['text_sha256'], digest(payload['transcript']))
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.estado, 'Confirmada')

    def test_upload_without_encryption_leaves_recording_pending(self):
        with patch.dict(os.environ, HOPE_TRANSCRIPT_KEYS=''):
            self.assertEqual(self.post(self.payload()).status_code, 503)
        self.assertFalse(GrabacionSesion.objects.filter(cita=self.appointment).exists())

    def test_beta_agenda_works_with_clinical_recording_disabled(self):
        with patch.dict(os.environ, HOPE_MOBILE_RECORDING_ENABLED='0', HOPE_MOBILE_UPLOAD_ENABLED='0'):
            self.assertFalse(self.client.get('/session/').json()['clinical_recording'])
            agenda = self.client.get('/agenda/').json()
            self.assertFalse(agenda['clinical_recording'])
            self.assertEqual([item['id'] for item in agenda['appointments']], [self.appointment.pk])
            self.assertEqual(self.post(self.payload()).status_code, 503)
        self.assertFalse(GrabacionSesion.objects.filter(cita=self.appointment).exists())

    def test_upload_switch_is_independent_of_recording_and_rejects_audio_payload(self):
        with patch.dict(os.environ, HOPE_MOBILE_RECORDING_ENABLED='0', HOPE_MOBILE_UPLOAD_ENABLED='1'):
            state = self.client.get('/session/').json()
            self.assertFalse(state['clinical_recording'])
            self.assertTrue(state['transcript_upload'])
            payload = self.payload()
            self.assertEqual(self.post(dict(payload, audio='fake-audio')).status_code, 400)
            self.assertFalse(GrabacionSesion.objects.filter(cita=self.appointment).exists())
            self.assertEqual(self.post(payload).status_code, 200)
            self.assertFalse(GrabacionSesion.objects.get(cita=self.appointment).audio)

    def test_clinical_gemini_requires_approved_key_appointment_and_recording_permission(self):
        target = f'/appointments/{self.appointment.pk}/gemini-authorization/'
        approved = digest('approved-test-key')
        data = {'key_fingerprint': approved}
        with patch.dict(os.environ, HOPE_CLINICAL_GEMINI_KEY_SHA256=''):
            self.assertEqual(self.client.post(target, data, content_type='application/json').status_code, 503)
        with patch.dict(os.environ, HOPE_CLINICAL_GEMINI_KEY_SHA256=approved):
            self.assertTrue(self.client.post(target, data, content_type='application/json').json()['authorized'])
            self.assertEqual(self.client.post(target, {'key_fingerprint': digest('other')}, content_type='application/json').status_code, 403)
            self.client.force_login(self.other)
            self.assertEqual(self.client.post(target, data, content_type='application/json').status_code, 404)

    def test_lost_reply_retry_idempotent_and_conflicting_update_rejected(self):
        payload = self.payload()
        first = self.post(payload)
        second = self.post(payload)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(GrabacionSesion.objects.count(), 1)
        payload['transcript'] += ' Cambio'
        self.assertEqual(self.post(payload).status_code, 409)
        fresh = self.payload()
        self.assertEqual(self.post(fresh).status_code, 409)

    def test_preserves_existing_audio_notes_and_rejects_audio_revision_conflict(self):
        recording = GrabacionSesion.objects.create(cita=self.appointment, psicologo=self.therapist,
            audio='grabaciones_sesiones/archivo-existente.wav', transcripcion='Anterior',
            duracion_segundos=100, notas_generadas={'notas_sesion': 'Conservar'})
        payload = self.payload()
        self.assertEqual(self.post(payload).status_code, 409)
        payload['revision'] = digest('Anterior')
        payload['audio_version'] = recording.audio.name
        self.assertEqual(self.post(payload).status_code, 200)
        recording.refresh_from_db()
        self.assertEqual(recording.audio.name, 'grabaciones_sesiones/archivo-existente.wav')
        self.assertEqual(recording.notas_generadas['notas_sesion'], 'Conservar')
        self.assertEqual(recording.duracion_segundos, 100)

    def test_reviewed_correction_requires_current_revision_and_preserves_idempotency(self):
        payload = self.payload()
        first = self.post(payload).json()
        payload['transcript'] += '\nCorrección revisada.'
        payload['revision'] = first['text_sha256']
        response = self.post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.post(payload).json(), response.json())
        self.assertEqual(GrabacionSesion.objects.get(cita=self.appointment).transcripcion, payload['transcript'])

    def test_incomplete_coverage_and_unreviewed_results_never_saved(self):
        cases = []
        payload = self.payload(); payload['chunks'][0]['end_sample'] -= 1; cases.append(payload)
        payload = self.payload(); payload['chunks'][0]['start_sample'] = 1; cases.append(payload)
        payload = self.payload(); payload['chunks'][0]['state'] = 'failed'; cases.append(payload)
        payload = self.payload(); payload['reviewed'] = False; cases.append(payload)
        payload = self.payload(); payload['total_samples'] = True; cases.append(payload)
        payload = self.payload(); payload['transcript'] = 'a' * 500001; cases.append(payload)
        for payload in cases:
            self.assertEqual(self.post(payload).status_code, 400)
        self.assertFalse(GrabacionSesion.objects.exists())

    def test_agenda_only_owned_presential_confirmed_or_completed(self):
        for therapist, modality, state, hour in [
            (self.other_therapist, 'Presencial', 'Confirmada', 10),
            (self.therapist, 'En línea', 'Confirmada', 11),
            (self.therapist, 'Presencial', 'Cancelada', 12),
        ]:
            Cita.objects.create(psicologo=therapist, paciente=self.patient, fecha=timezone.localdate(), hora=time(hour), modalidad=modality, estado=state)
        data = self.client.get('/agenda/').json()['appointments']
        self.assertEqual([item['id'] for item in data], [self.appointment.pk])
        self.assertEqual(self.client.get('/agenda/?from=2026-01-01&to=2026-12-31').status_code, 400)

    def test_failed_auth_rate_limited_and_does_not_replace_existing_identity(self):
        for _ in range(15):
            self.assertEqual(self.client.post('/login/', {'identifier': self.user.username, 'password': 'incorrecta'}, content_type='application/json').status_code, 401)
        self.assertEqual(self.client.post('/login/', {'identifier': self.user.username, 'password': 'clave-de-prueba'}, content_type='application/json').status_code, 429)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

    @override_settings(ROOT_URLCONF='hope_project.urls')
    def test_additive_route_registered_without_replacing_web_login(self):
        from django.urls import resolve
        self.assertEqual(resolve('/login-ajax/').url_name, 'login_usuario')
        self.assertEqual(resolve('/api/mobile/v1/session/').url_name, 'hope_mobile_session')
        self.assertEqual(self.client.get('/api/mobile/v1/session/').status_code, 200)
