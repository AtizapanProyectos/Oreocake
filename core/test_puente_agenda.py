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
                if i != pk:
                    self.assertNotContains(response, f'privado{i}')
        revisar(20, {20, 30})
        revisar(30, {20, 30})
        revisar(40, {40})
        revisar(20, {20}, date(2027, 1, 1))
        with patch.dict('os.environ', {'HOPE_PUENTE_AGENDA': '0'}):
            revisar(30, {30})
        User.objects.filter(pk=usuarios[30].pk).update(email='otra@example.org')
        revisar(20, {20})
