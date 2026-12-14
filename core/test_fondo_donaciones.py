import importlib
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .fondo_donaciones import resumen
from .models import Cita, Donacion, EsquemaHorarioPsicologo, FondoDonaciones, MovimientoDonaciones, PerfilPsicologo, UsuarioPerfil


@override_settings(PAYPAL_CLIENT_ID='prueba', PAYPAL_CLIENT_SECRET='simulado', PAYPAL_MODE='sandbox')
class FondoDonacionesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin-fondo')
        self.paciente = User.objects.create_user('paciente-fondo', email='paciente@example.test')
        UsuarioPerfil.objects.create(usuario=self.paciente, nombre='Paciente apoyado')
        self.doctor = PerfilPsicologo.objects.create(usuario=User.objects.create_user('doctor-fondo'), cedula_profesional='fondo', modalidad_atencion='Mixto', atiende_pareja=True, atiende_familiar=True)
        self.fecha = timezone.localdate() + timedelta(days=3)
        EsquemaHorarioPsicologo.objects.create(psicologo=self.doctor, fecha_inicio=self.fecha, fecha_fin=self.fecha + timedelta(days=30), hora_inicio='09:00', hora_fin='17:00')
        self.donacion('1000.00')
        self.client.force_login(self.admin)
        self.datos = dict(paciente_id=self.paciente.pk, fecha=str(self.fecha), hora='10:00', tipo_servicio='individual', modalidad='Presencial', es_tectum='0', metodo_pago_presencial='donacion', motivo_donacion='Apoyo para dar continuidad al proceso', clave_donacion=str(uuid4()))
        self.notificar = patch('core.views._notificar_cita_paciente').start()
        self.addCleanup(patch.stopall)

    def donacion(self, importe, **otros):
        return Donacion.objects.create(propietario=uuid4(), monto=importe, origen='inicio', estado='Completada', **otros)

    def reservar(self, **otros):
        return self.client.post(reverse('recepcion_confirmar_cita'), {**self.datos, **otros})

    def cargo(self):
        self.assertEqual(self.reservar().status_code, 200)
        return MovimientoDonaciones.objects.get(tipo='cargo')

    def test_recibe_todos_los_origenes_excluye_no_completadas_y_otras_monedas(self):
        for origen in ('venezuela', 'colombia', 'post_cita', 'donaciones'):
            d = self.donacion('10')
            d.origen = origen
            d.save()
        for estado in ('Pendiente', 'Cancelada'):
            d = self.donacion('500')
            d.estado = estado
            d.save()
        self.donacion('500', moneda='USD')
        self.assertEqual(resumen()['saldo'], Decimal('1040'))

    def test_descuentos_fijos_sin_comisiones(self):
        for indice, (tipo, integrantes, importe) in enumerate((('individual', '', '100'), ('pareja', '', '200'), ('familiar', '2', '200'), ('familiar', '6', '200'))):
            with self.subTest(tipo=tipo, integrantes=integrantes):
                respuesta = self.reservar(tipo_servicio=tipo, integrantes_familia=integrantes, hora=f'{10 + indice}:00', clave_donacion=str(uuid4()))
                self.assertEqual(respuesta.status_code, 200, respuesta.content)
                cita = Cita.objects.get(pk=respuesta.json()['cita_id'])
                cargo = cita.movimientos_donaciones.get(tipo='cargo')
                self.assertEqual(cargo.importe, -Decimal(importe))
                self.assertEqual(cita.metodo_pago_presencial, 'donacion')
                self.assertEqual(cita.estado, 'Confirmada')
                self.assertEqual(cargo.registrado_por, self.admin)
                self.assertEqual(cargo.nombre_paciente, 'Paciente apoyado')
        self.assertEqual(resumen()['saldo'], Decimal('300'))

    def test_saldo_exacto_y_reintento_no_descuenta_dos_veces(self):
        Donacion.objects.update(monto='100')
        with self.captureOnCommitCallbacks(execute=True):
            primero = self.reservar()
            segundo = self.reservar()
        self.assertEqual(primero.status_code, 200)
        self.assertEqual(primero.json()['cita_id'], segundo.json()['cita_id'])
        self.assertEqual(resumen()['saldo'], Decimal('0'))
        self.assertEqual(Cita.objects.count(), 1)
        self.assertEqual(MovimientoDonaciones.objects.filter(tipo='cargo').count(), 1)
        self.assertEqual(self.notificar.call_count, 1)

    def test_misma_clave_con_datos_distintos_se_rechaza(self):
        self.cargo()
        self.assertEqual(self.reservar(hora='11:00').status_code, 409)
        self.assertEqual(Cita.objects.count(), 1)

    def test_saldo_insuficiente_y_agotado_no_crea_cita(self):
        for saldo in ('50', '0'):
            Donacion.objects.update(monto=saldo)
            respuesta = self.reservar()
            self.assertEqual(respuesta.status_code, 409)
            self.assertFalse(Cita.objects.exists())
            self.assertFalse(MovimientoDonaciones.objects.exists())
        self.assertIn('agotado', respuesta.json()['message'])

    def test_fondo_no_permite_gasto_acumulado_excesivo(self):
        Donacion.objects.update(monto='100')
        self.cargo()
        self.assertEqual(self.reservar(hora='11:00', clave_donacion=str(uuid4())).status_code, 409)
        self.assertEqual(resumen()['saldo'], Decimal('0'))

    def test_motivo_clave_y_servicio_obligatorios(self):
        for cambios in ({'motivo_donacion': ''}, {'motivo_donacion': 'x'*501}, {'clave_donacion': 'invalida'}, {'tipo_servicio': 'inventado'}):
            self.assertEqual(self.reservar(**cambios).status_code, 400)
        self.assertFalse(Cita.objects.exists())

    def test_importe_enviado_por_cliente_no_decide_el_cargo(self):
        self.reservar(monto='0.01', importe='1')
        self.assertEqual(MovimientoDonaciones.objects.get().importe, Decimal('-100'))

    def test_tectum_y_beneficios_no_reciben_apoyo(self):
        for campo in ('es_tectum', 'es_beneficios'):
            UsuarioPerfil.objects.filter(usuario=self.paciente).update(**{campo: True})
            self.assertEqual(self.reservar().status_code, 403)
            UsuarioPerfil.objects.filter(usuario=self.paciente).update(**{campo: False})
        self.assertFalse(Cita.objects.exists())

    def test_horario_ocupado_no_descuenta(self):
        Cita.objects.create(paciente=User.objects.create_user('otro'), psicologo=self.doctor, fecha=self.fecha, hora='10:00')
        respuesta = self.reservar()
        self.assertEqual(respuesta.status_code, 409)
        self.assertFalse(MovimientoDonaciones.objects.exists())
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_error_al_archivar_cargo_revierte_cita_y_asignacion(self):
        with patch('core.fondo_donaciones.MovimientoDonaciones.objects.create', side_effect=RuntimeError('error simulado')):
            with self.assertRaises(RuntimeError):
                self.reservar()
        self.assertFalse(Cita.objects.exists())
        self.paciente.perfil.refresh_from_db()
        self.assertIsNone(self.paciente.perfil.psicologo_asignado_id)
        self.assertFalse(self.paciente.tratamientos.exists())

    def test_cancelar_y_borrar_devuelve_una_sola_vez(self):
        cargo = self.cargo()
        Cita.objects.filter(pk=cargo.cita_id).update(estado='Cancelada')
        Cita.objects.get(pk=cargo.cita_id).delete()
        cargo.refresh_from_db()
        self.assertIsNone(cargo.cita_id)
        self.assertEqual(cargo.nombre_paciente, 'Paciente apoyado')
        self.assertEqual(MovimientoDonaciones.objects.filter(tipo='devolucion').count(), 1)
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_eliminar_directamente_y_por_lote_conserva_historial(self):
        cargo = self.cargo()
        referencia = cargo.cita_id
        Cita.objects.filter(pk=referencia).delete()
        cargo.refresh_from_db()
        self.assertIsNone(cargo.cita_id)
        self.assertEqual(cargo.cita_referencia, referencia)
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_sesion_completada_no_devuelve_aunque_despues_se_cancele(self):
        cargo = self.cargo()
        cita = cargo.cita
        cita.estado = 'Completada'
        cita.save(update_fields=['estado'])
        Cita.objects.filter(pk=cita.pk).update(estado='Cancelada')
        cita.delete()
        cargo.refresh_from_db()
        self.assertTrue(cargo.sesion_realizada)
        self.assertEqual(resumen()['saldo'], Decimal('900'))
        self.assertFalse(MovimientoDonaciones.objects.filter(tipo='devolucion').exists())

    def test_no_reactiva_cita_con_apoyo_devuelto(self):
        cita = self.cargo().cita
        cita.estado = 'Cancelada'
        cita.save()
        cita.estado = 'Confirmada'
        with self.assertRaises(ValidationError):
            cita.save()
        with self.assertRaises(ValidationError):
            Cita.objects.filter(pk=cita.pk).update(estado='Confirmada')

    def test_reintento_cancelado_no_reactiva(self):
        cita = self.cargo().cita
        Cita.objects.filter(pk=cita.pk).update(estado='Cancelada')
        self.assertEqual(self.reservar().status_code, 409)

    def test_admin_borra_y_devuelve(self):
        cargo = self.cargo()
        respuesta = self.client.post(reverse('admin:core_cita_delete', args=[cargo.cita_id]), {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_panel_y_csv_solo_superusuarios(self):
        rutas = ('panel_fondo_donaciones', 'exportar_fondo_donaciones', 'saldo_fondo_donaciones')
        for usuario in (None, self.paciente, User.objects.create_user('staff-fondo', is_staff=True)):
            self.client.logout()
            if usuario:
                self.client.force_login(usuario)
            for ruta in rutas:
                self.assertEqual(self.client.get(reverse(ruta)).status_code, 302)

    def test_panel_detalles_y_exportacion_sin_alterar_saldo(self):
        self.cargo()
        for vista in ('donaciones', 'sesiones', 'movimientos'):
            respuesta = self.client.get(reverse('panel_fondo_donaciones'), {'vista': vista})
            self.assertEqual(respuesta.status_code, 200)
            self.assertEqual(respuesta.context['resumen']['saldo'], Decimal('900'))
            csv = self.client.get(reverse('exportar_fondo_donaciones'), {'vista': vista})
            self.assertEqual(csv.status_code, 200)
            self.assertIn('text/csv', csv['Content-Type'])
        filtrada = self.client.get(reverse('panel_fondo_donaciones'), {'q': 'noexiste'})
        self.assertEqual(filtrada.context['resumen']['saldo'], Decimal('900'))

    def test_panel_escapa_contenido_y_csv_formula(self):
        cargo = self.cargo()
        cargo.motivo = '=HYPERLINK("ejemplo") <script>alert(1)</script>'
        cargo.save()
        respuesta = self.client.get(reverse('panel_fondo_donaciones'), {'vista': 'movimientos'})
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        csv = self.client.get(reverse('exportar_fondo_donaciones'), {'vista': 'movimientos'})
        self.assertIn("'=HYPERLINK", csv.content.decode('utf-8-sig'))

    def test_migracion_ajuste_solo_una_vez_sin_datos_clinicos(self):
        migracion = importlib.import_module('core.migrations.0092_ajuste_historico_donaciones')
        migracion.registrar_ajuste(apps, None)
        migracion.registrar_ajuste(apps, None)
        ajuste = MovimientoDonaciones.objects.get(tipo='ajuste')
        self.assertEqual(ajuste.importe, Decimal('-300'))
        self.assertIsNone(ajuste.cita_id)
        self.assertIsNone(ajuste.paciente_id)
        self.assertFalse(ajuste.nombre_terapeuta)
        self.assertEqual(resumen()['saldo'], Decimal('700'))
        self.assertFalse(Cita.objects.exists())

    def test_eliminar_paciente_conserva_nombres_y_devuelve(self):
        cargo = self.cargo()
        self.paciente.delete()
        cargo.refresh_from_db()
        self.assertIsNone(cargo.paciente_id)
        self.assertIsNone(cargo.cita_id)
        self.assertEqual(cargo.nombre_paciente, 'Paciente apoyado')
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_eliminar_terapeuta_no_pierde_el_movimiento(self):
        cargo = self.cargo()
        self.doctor.delete()
        cargo.refresh_from_db()
        self.assertIsNone(cargo.cita_id)
        self.assertEqual(resumen()['saldo'], Decimal('1000'))

    def test_saldo_negativo_se_conserva_y_bloquea_apoyo(self):
        Donacion.objects.update(monto='50')
        MovimientoDonaciones.objects.create(tipo='ajuste', clave='prueba-historico', importe='-300', motivo='Ajuste de prueba')
        self.assertEqual(resumen()['saldo'], Decimal('-250'))
        self.assertEqual(self.reservar().status_code, 409)
        respuesta = self.client.get(reverse('panel_fondo_donaciones'))
        self.assertContains(respuesta, 'saldo negativo')
