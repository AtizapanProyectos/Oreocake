import json
from datetime import time, timedelta
from unittest.mock import patch
from unittest import skipUnless
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction, connection, close_old_connections
from django.test import Client, TestCase, TransactionTestCase, RequestFactory
from django.urls import reverse

from . import agenda_recepcion as agenda
from .admin import BloqueoAgendaForm
from .models import BloqueoAgendaPsicologo, Cita, EventoAuditoria, OperacionAgenda, PagoCitaPayPal
from .test_agenda_recepcion import AgendaRecepcionTests as BaseAgenda
from .views import obtener_slots_psicologo


class VacacionesAgendaTests(TestCase):
    setUp = BaseAgenda.setUp
    doctor = BaseAgenda.doctor
    crear_cita = BaseAgenda.crear_cita
    post = BaseAgenda.post
    reagendo = BaseAgenda.reagendo

    def guardar(self, **extra):
        return self.post({'accion': 'bloqueo', 'psicologo': self.origen.pk,
            'categoria': 'vacaciones', 'tramos': [self.tramo()], **extra})

    def tramo(self, **extra):
        return {'fecha': str(self.fecha), 'fecha_fin': str(self.fecha+timedelta(days=2)),
                'dia_completo': True, **extra}

    def datos(self, dia=None):
        return self.client.get(reverse('recepcion_agenda_datos'), {
            'psicologo': self.origen.pk, 'desde': str(dia or self.fecha),
            'hasta': str(dia or self.fecha)}).json()['psicologos'][0]

    def test_periodo_inclusivo_guarda_citas_y_bloquea_todos_los_servicios(self):
        self.cita.enlace_meet = 'https://meet.google.com/existente'
        self.cita.save()
        with patch('django.core.mail.EmailMessage.send') as correo:
            respuesta = self.guardar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        correo.assert_not_called()
        self.assertEqual(respuesta.json()['resultado']['citas_pendientes'][0]['id'], self.cita.pk)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.hora, time(10))
        self.assertEqual(self.cita.enlace_meet, 'https://meet.google.com/existente')
        for servicio in ('individual', 'pareja', 'familiar'):
            for modalidad in ('Presencial', 'En línea'):
                dias = obtener_slots_psicologo(self.origen, self.fecha, self.fecha+timedelta(days=3), servicio, modalidad)
                self.assertFalse(dias.get(str(self.fecha)))
                self.assertFalse(dias.get(str(self.fecha+timedelta(days=2))))
                self.assertTrue(dias.get(str(self.fecha+timedelta(days=3))))
        self.assertTrue(self.datos()['citas'][0]['vacaciones_pendientes'])
        self.assertEqual(len(self.datos(self.fecha+timedelta(days=1))['bloqueos']), 1)

    def test_franja_repetida_y_solapamiento_parcial(self):
        r = self.guardar(tramos=[self.tramo(dia_completo=False, hora_inicio='10:30', hora_fin='11:30')])
        self.assertEqual(r.status_code, 200, r.content)
        for dia in (self.fecha, self.fecha+timedelta(days=2)):
            horas = obtener_slots_psicologo(self.origen, dia, dia).get(str(dia), [])
            self.assertNotIn('10:00 AM', horas)
            self.assertNotIn('11:00 AM', horas)
            self.assertIn('12:00 PM', horas)

    def test_fechas_discontinuas_edicion_conjunta_y_desactivacion(self):
        r = self.guardar(tramos=[self.tramo(fecha_fin=None), self.tramo(fecha=str(self.fecha+timedelta(days=4)), fecha_fin=None, dia_completo=False, hora_inicio='14:00', hora_fin='15:00')])
        self.assertEqual(r.status_code, 200, r.content)
        b = r.json()['resultado']
        self.assertEqual(len(b['tramos']), 2)
        self.assertEqual(len({t['grupo'] for t in b['tramos']}), 1)
        self.assertTrue(b['grupo'])
        # El día intermedio no está bloqueado.
        self.assertTrue(self.datos(self.fecha+timedelta(days=1))['libres']['Presencial'][str(self.fecha+timedelta(days=1))])
        # Desde un día que solo muestra una fila se obtiene el conjunto completo.
        detalle = self.datos()['bloqueos'][0]
        self.assertEqual(len(detalle['tramos']), 2)
        detalle['tramos'][1]['hora_fin'] = '16:00'
        editada = self.guardar(id=b['id'], version_grupo=b['version_grupo'], tramos=detalle['tramos'])
        self.assertEqual(editada.status_code, 200, editada.content)
        actual = editada.json()['resultado']
        self.assertEqual(self.guardar(id=b['id'], version_grupo=b['version_grupo'], tramos=detalle['tramos']).status_code, 409)
        r = self.post({'accion':'eliminar_bloqueo','psicologo':self.origen.pk,'id':actual['id'],'version_grupo':actual['version_grupo']})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(BloqueoAgendaPsicologo.objects.filter(activo=True).exists())
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(), 2)
        self.assertFalse(self.datos()['citas'][0]['vacaciones_pendientes'])
        self.assertEqual(EventoAuditoria.objects.count(), 3)

    def test_quitar_fecha_conserva_fila_inactiva_y_su_version(self):
        r = self.guardar(tramos=[self.tramo(fecha_fin=None), self.tramo(fecha=str(self.fecha+timedelta(days=4)), fecha_fin=None)])
        b = r.json()['resultado']
        r = self.guardar(id=b['id'], version_grupo=b['version_grupo'], tramos=b['tramos'][1:])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(), 2)
        self.assertEqual(BloqueoAgendaPsicologo.objects.filter(activo=True).count(), 1)

    def test_no_puede_editar_fila_ajena_en_un_conjunto(self):
        b = BloqueoAgendaPsicologo.objects.create(psicologo=self.destino, fecha=self.fecha, hora_inicio=time(14), hora_fin=time(15), motivo='Bloqueo externo')
        self.assertEqual(self.guardar(tramos=[self.tramo(id=b.pk)]).status_code, 409)
        b.refresh_from_db()
        self.assertEqual(b.psicologo_id, self.destino.pk)
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(), 1)

    def test_restaurar_fecha_con_horario_reutiliza_la_fila_historica(self):
        primero=self.tramo(fecha_fin=None,dia_completo=False,hora_inicio='14:00',hora_fin='15:00')
        segundo={**primero,'fecha':str(self.fecha+timedelta(days=4))}
        b=self.guardar(tramos=[primero,segundo]).json()['resultado']
        r=self.guardar(id=b['id'],version_grupo=b['version_grupo'],tramos=b['tramos'][1:])
        self.assertEqual(r.status_code,200,r.content)
        actual=r.json()['resultado']
        r=self.guardar(id=actual['id'],version_grupo=actual['version_grupo'],tramos=[*actual['tramos'],primero])
        self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(),2)
        self.assertEqual(BloqueoAgendaPsicologo.objects.filter(activo=True).count(),2)

    def test_permutar_fechas_de_un_conjunto_no_choca_con_unicidad(self):
        primero=self.tramo(fecha_fin=None,dia_completo=False,hora_inicio='14:00',hora_fin='15:00')
        segundo={**primero,'fecha':str(self.fecha+timedelta(days=4))}
        b=self.guardar(tramos=[primero,segundo]).json()['resultado']
        tramos=b['tramos']
        tramos[0]['fecha'],tramos[1]['fecha']=tramos[1]['fecha'],tramos[0]['fecha']
        r=self.guardar(id=b['id'],version_grupo=b['version_grupo'],tramos=tramos)
        self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(),2)

    def test_solicitud_repetida_no_duplica_fechas_ni_auditoria(self):
        datos = {'clave':str(uuid4()), 'tramos':[self.tramo(),self.tramo(fecha=str(self.fecha+timedelta(days=5)),fecha_fin=None)]}
        primero, segundo = self.guardar(**datos), self.guardar(**datos)
        self.assertEqual(primero.status_code, 200, primero.content)
        self.assertEqual(primero.json(), segundo.json())
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(), 2)
        self.assertEqual(EventoAuditoria.objects.count(), 1)

    def test_preview_es_solo_lectura_e_incluye_reservas(self):
        reserva = self.crear_cita(hora=time(12), estado='Pendiente')
        antes = (OperacionAgenda.objects.count(), EventoAuditoria.objects.count())
        r = self.client.post(reverse('recepcion_agenda_previsualizar_bloqueo'), json.dumps({'psicologo':self.origen.pk,'categoria':'vacaciones','motivo':'Vacaciones de diciembre','tramos':[self.tramo()]}), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual({c['id'] for c in r.json()['citas_pendientes']}, {self.cita.pk,reserva.pk})
        self.assertFalse(BloqueoAgendaPsicologo.objects.exists())
        self.assertEqual(antes, (OperacionAgenda.objects.count(), EventoAuditoria.objects.count()))

    def test_cita_trasladada_fuera_del_periodo_deja_de_ser_pendiente(self):
        self.guardar()
        self.assertEqual(self.post(self.reagendo('11:00')).status_code, 409)
        self.cita.fecha += timedelta(days=5)
        self.cita.save(update_fields=['fecha'])
        self.assertFalse(self.datos(self.cita.fecha)['citas'][0]['vacaciones_pendientes'])

    def test_bloqueo_ordinario_con_conflictos_se_rechaza_atomicamente(self):
        r = self.guardar(categoria='bloqueo')
        self.assertEqual(r.status_code, 409, r.content)
        self.assertFalse(BloqueoAgendaPsicologo.objects.exists())
        self.assertFalse(OperacionAgenda.objects.exists())

    def test_valida_intervalos_e_impide_lotes_parciales(self):
        casos = [self.tramo(fecha_fin=str(self.fecha-timedelta(days=1))),
                 self.tramo(dia_completo=False,hora_inicio='11:00',hora_fin='10:00'),
                 self.tramo(dia_completo=False,hora_inicio='11:00'),self.tramo(dia_completo='false')]
        for tramo in casos:
            r = self.guardar(tramos=[self.tramo(),tramo])
            self.assertEqual(r.status_code, 400, r.content)
            self.assertFalse(BloqueoAgendaPsicologo.objects.exists())
        self.assertEqual(self.guardar(tramos=[]).status_code,400)
        self.assertEqual(self.guardar(tramos=[self.tramo(),self.tramo()]).status_code,400)

    def test_restricciones_bd_y_compatibilidad_historica(self):
        antiguo = BloqueoAgendaPsicologo.objects.create(psicologo=self.origen,fecha=self.fecha,hora_inicio=time(14),hora_fin=time(15),motivo='Co-Visión')
        self.assertEqual(antiguo.categoria,'bloqueo')
        self.assertFalse(antiguo.dia_completo)
        self.assertIsNone(antiguo.fecha_fin)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BloqueoAgendaPsicologo.objects.create(psicologo=self.origen,fecha=self.fecha,motivo='Sin horas')
        with self.assertRaises(IntegrityError), transaction.atomic():
            BloqueoAgendaPsicologo.objects.create(psicologo=self.origen,fecha=self.fecha,fecha_fin=self.fecha-timedelta(days=1),dia_completo=True,motivo='Fechas inválidas')

    def test_permisos_y_csrf(self):
        for usuario in (None,self.paciente,self.origen.usuario):
            self.client.logout()
            if usuario:self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse('recepcion_agenda_bloqueos'),{'psicologo':self.origen.pk}).status_code,403)
            self.assertEqual(self.guardar().status_code,403)
            self.assertEqual(self.client.post(reverse('recepcion_agenda_previsualizar_bloqueo'),'{}',content_type='application/json').status_code,403)
        cliente=Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        self.assertEqual(self.post({'accion':'bloqueo'},client=cliente).status_code,403)

    def test_listado_intersecta_periodos_que_empiezan_antes_y_pagina(self):
        self.guardar()
        r=self.client.get(reverse('recepcion_agenda_bloqueos'),{'psicologo':self.origen.pk,'desde':str(self.fecha+timedelta(days=1)),'hasta':str(self.fecha+timedelta(days=5))})
        self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(len(r.json()['bloqueos']),1)
        self.assertFalse(r.json()['hay_mas'])

    def test_calendario_doctor_dia_completo_tiene_fin_exclusivo(self):
        self.guardar()
        self.client.force_login(self.origen.usuario)
        r=self.client.get(reverse('panel_doctor'))
        eventos=json.loads(r.context['eventos_calendario_json'])
        vacaciones=next(e for e in eventos if e['title']=='Vacaciones')
        self.assertTrue(vacaciones['allDay'])
        self.assertEqual(vacaciones['end'],str(self.fecha+timedelta(days=3)))

    def test_formulario_admin_preserva_version_y_permite_vacaciones(self):
        r=self.guardar()
        b=BloqueoAgendaPsicologo.objects.get()
        datos={**agenda.bloque_ficha(b),'psicologo':self.origen.pk,'dia_completo':True,
               'hora_inicio':'','hora_fin':'','version_actual':r.json()['resultado']['version']}
        form=BloqueoAgendaForm(data=datos,instance=b)
        self.assertTrue(form.is_valid(),form.errors)
        b.motivo='Modificado en otra ventana'
        b.save()
        form=BloqueoAgendaForm(data=datos,instance=b)
        self.assertFalse(form.is_valid())

    def test_admin_guarda_y_desactiva_conjunto_en_la_seccion_existente(self):
        r=self.guardar(tramos=[self.tramo(fecha_fin=None),self.tramo(fecha=str(self.fecha+timedelta(days=4)),fecha_fin=None)])
        b=BloqueoAgendaPsicologo.objects.get(pk=r.json()['resultado']['id'])
        url=reverse('admin:core_bloqueoagendapsicologo_change',args=[b.pk])
        pagina=self.client.get(url)
        self.assertEqual(pagina.status_code,200)
        version=pagina.context['adminform'].form['version_actual'].value()
        datos={'psicologo':self.origen.pk,'fecha':str(self.fecha),'fecha_fin':'','dia_completo':'on',
            'categoria':'vacaciones','motivo':'Vacaciones ajustadas desde administración','activo':'on','version_actual':version,'_save':'Guardar'}
        r=self.client.post(url,datos)
        self.assertEqual(r.status_code,302,r.content[:300])
        b.refresh_from_db()
        self.assertEqual(b.motivo,datos['motivo'])
        # La edición administrativa invalida la versión del conjunto en recepción.
        self.assertEqual(self.guardar(id=b.pk,version_grupo='anterior',tramos=[self.tramo(id=b.pk)]).status_code,409)
        r=self.client.post(reverse('admin:core_bloqueoagendapsicologo_changelist'),{
            'action':'desactivar_conjuntos','_selected_action':[b.pk],'index':'0'})
        self.assertEqual(r.status_code,302)
        self.assertFalse(BloqueoAgendaPsicologo.objects.filter(activo=True).exists())

    def test_modelo_detecta_sesion_que_cruza_medianoche(self):
        b=BloqueoAgendaPsicologo(psicologo=self.origen,fecha=self.fecha+timedelta(days=1),dia_completo=True)
        self.assertTrue(b.solapa(self.fecha,time(23,30)))
        self.assertFalse(b.solapa(self.fecha,time(23)))

    def test_listado_no_repite_conjuntos_y_no_recorta_las_fechas(self):
        r=self.guardar(tramos=[self.tramo(fecha_fin=None),self.tramo(fecha=str(self.fecha+timedelta(days=4)),fecha_fin=None)])
        self.assertEqual(r.status_code,200,r.content)
        r=self.client.get(reverse('recepcion_agenda_bloqueos'),{'psicologo':self.origen.pk,'desde':str(self.fecha),'hasta':str(self.fecha+timedelta(days=5))})
        self.assertEqual(len(r.json()['bloqueos']),1)
        self.assertEqual(len(r.json()['bloqueos'][0]['tramos']),2)

    def test_pendientes_no_incluyen_completadas_canceladas_ni_reservas_vencidas(self):
        from django.utils import timezone
        completada=self.crear_cita(hora=time(12),estado='Completada')
        cancelada=self.crear_cita(hora=time(13),estado='Cancelada')
        vencida=self.crear_cita(hora=time(14),estado='Pendiente')
        PagoCitaPayPal.objects.create(cita=vencida,monto='200.00',vence=timezone.now()-timedelta(minutes=5))
        r=self.guardar()
        self.assertEqual(r.status_code,200,r.content)
        self.assertEqual([c['id'] for c in r.json()['resultado']['citas_pendientes']],[self.cita.pk])
        por_id={c['id']:c for c in self.datos()['citas']}
        self.assertFalse(por_id[completada.pk]['vacaciones_pendientes'])
        self.assertFalse(por_id[vencida.pk]['vacaciones_pendientes'])


@skipUnless(connection.vendor == 'mysql', 'Requiere MySQL local desechable; nunca Railway.')
class ConcurrenciaVacacionesTests(TransactionTestCase):
    setUp = BaseAgenda.setUp
    doctor = BaseAgenda.doctor
    crear_cita = BaseAgenda.crear_cita
    post = BaseAgenda.post
    reagendo = BaseAgenda.reagendo

    def paralelas(self, datos):
        from django.contrib.auth.models import User
        operadores=[self.admin,User.objects.create_superuser('segunda-direccion')]
        barrera=Barrier(2)
        def ejecutar(par):
            usuario,data=par
            close_old_connections()
            try:
                request=RequestFactory().post('/recep-59/agenda/ejecutar/',json.dumps({
                    'clave':str(uuid4()),'motivo':'Cambio concurrente de vacaciones',**data}),content_type='application/json')
                request.user=usuario
                barrera.wait(timeout=10)
                return agenda.ejecutar(request).status_code
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(ejecutar,zip(operadores,datos)))

    def test_dos_ediciones_del_conjunto_no_se_sobrescriben(self):
        datos={'accion':'bloqueo','psicologo':self.origen.pk,'categoria':'vacaciones','tramos':[
            {'fecha':str(self.fecha),'dia_completo':True},
            {'fecha':str(self.fecha+timedelta(days=4)),'dia_completo':True}]}
        r=self.post(datos)
        self.assertEqual(r.status_code,200,r.content)
        b=r.json()['resultado']
        primera={**datos,'id':b['id'],'version_grupo':b['version_grupo'],'tramos':b['tramos']}
        segunda={**primera,'tramos':[dict(t) for t in b['tramos']]}
        segunda['tramos'][0]['fecha_fin']=str(self.fecha+timedelta(days=1))
        self.assertEqual(sorted(self.paralelas([primera,segunda])),[200,409])
        self.assertEqual(BloqueoAgendaPsicologo.objects.count(),2)

    def test_vacaciones_y_reagendacion_serializan_el_horario(self):
        vacaciones={'accion':'bloqueo','psicologo':self.origen.pk,'categoria':'vacaciones',
            'tramos':[{'fecha':str(self.fecha),'hora_inicio':'14:00','hora_fin':'15:00','dia_completo':False}]}
        estados=self.paralelas([vacaciones,self.reagendo('14:00')])
        self.assertEqual(estados[0],200)
        self.assertIn(estados[1],(200,409))
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.hora,time(14) if estados[1]==200 else time(10))
        self.assertNotIn('02:00 PM',obtener_slots_psicologo(self.origen,self.fecha,self.fecha).get(str(self.fecha),[]))
