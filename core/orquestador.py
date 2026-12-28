"""Persistent, bounded clinical orchestration. Never run with production in tests."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4
import hashlib
import json
import smtplib
import time
import random
import re
import unicodedata

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q, Case, When, IntegerField, OuterRef, Subquery, Exists
from django.template.loader import render_to_string
from django.utils import timezone

from .models import (Cita, EstadoFlujoSesion, HistorialClinico, ReporteClinicoPDF,
                     TrabajoProceso, EjecucionProceso, ControlOrquestador,
                     GrabacionSesion)
from . import flujo_clinico as flujo, gemini_clinico as gemini, groq_clinico as groq
from .texto_documental import apoyo_revision, distribuir_nota, limitar, limpiar_meet, seguimiento_paciente, texto_unicode

ETAPAS = ('meet', 'lectura', 'ia', 'escritura', 'ipp', 'sintesis_paciente',
          'sintesis_psicologo', 'pdf_paciente', 'pdf_psicologo', 'correo_paciente', 'correo_psicologo')
ESPERAS = (15, 60, 360, 1440)
INICIO_AUTOMATICO = date(2027, 1, 1)
DURACION_CITA = timedelta(hours=1)
ESPERA_TRAS_CIERRE = timedelta(minutes=90)
TIEMPO_HASTA_REVISION = DURACION_CITA + ESPERA_TRAS_CIERRE
MODO_AUTOMATICO = 'modo_2027'
SENAL_MAESTRO = 'senal_maestro'
VIGENCIA_SENAL = timedelta(minutes=3)


def activo():
    return getattr(settings, 'ORQUESTADOR_ACTIVO', False)


def automatico_disponible():
    return activo()


def modo_automatico():
    return automatico_disponible() and not ControlOrquestador.objects.filter(clave=MODO_AUTOMATICO, token='manual').exists()


def citas_automaticas(ahora):
    corte = timezone.localtime(ahora - TIEMPO_HASTA_REVISION, ZoneInfo('America/Mexico_City'))
    return Q(fecha__gte=INICIO_AUTOMATICO) & (
        Q(fecha__lt=corte.date()) | Q(fecha=corte.date(), hora__lte=corte.time().replace(tzinfo=None))
    )


def inicio(cita):
    return datetime.combine(cita.fecha, cita.hora, tzinfo=ZoneInfo('America/Mexico_City'))


def hora_revision(cita):
    return inicio(cita) + TIEMPO_HASTA_REVISION


def elegible(cita):
    return cita.estado in ('Confirmada', 'Completada') and cita.registro_llegada != 'No Vino'


def candidatas_automaticas():
    return Cita.objects.filter(fecha__gte=INICIO_AUTOMATICO, estado__in=['Confirmada', 'Completada'],
                               psicologo__isnull=False).exclude(registro_llegada='No Vino')


def registrar_senal_maestro(ahora):
    estado = 'groq_listo' if groq.configurado() else 'groq_pendiente'
    umbral = ahora + VIGENCIA_SENAL - timedelta(seconds=15)
    if not ControlOrquestador.objects.filter(clave=SENAL_MAESTRO, token=estado, vence__gt=umbral).exists():
        ControlOrquestador.objects.update_or_create(clave=SENAL_MAESTRO,
            defaults={'token': estado, 'vence': ahora + VIGENCIA_SENAL})


def nota_valida(cita):
    nota = getattr(cita, 'nota_clinica', None)
    return bool(nota and (nota.notas_sesion or '').strip() and not nota.pendiente_revision_audio)


def registrar(cita, usuario=None):
    with transaction.atomic():
        Cita.objects.select_for_update().get(pk=cita.pk)
        for etapa in ETAPAS:
            TrabajoProceso.objects.get_or_create(cita=cita, etapa=etapa, version=1,
                defaults={'responsable': usuario, 'manual': bool(usuario),
                          'proximo_intento': hora_revision(cita)})
    return TrabajoProceso.objects.filter(cita=cita, version=1)


@transaction.atomic
def solicitar(cita, usuario, etapa='completo'):
    trabajos = registrar(cita, usuario)
    if any(trabajo.estado == 'procesando' for trabajo in trabajos.select_for_update()):
        return False
    # Explicit requests may reopen blocked access, but never ambiguous deliveries.
    indice = len(ETAPAS)-1 if etapa == 'completo' else ETAPAS.index(etapa)
    seleccion = trabajos.filter(etapa__in=ETAPAS[:indice+1])
    seleccion.exclude(estado__in=['completado', 'procesando']).exclude(error='entrega_incierta').update(
        estado='pendiente', proximo_intento=timezone.now(), manual=True, responsable=usuario,
        intentos=0, error='', habilitado=True, mensaje='Solicitud manual registrada.')
    trabajos.filter(etapa__in=ETAPAS[indice+1:]).exclude(estado__in=['completado','procesando']).exclude(error='entrega_incierta').update(
        habilitado=False, estado='espera_dependencia', error='pausa_manual', mensaje='Etapa posterior al alcance solicitado. Solicitar flujo completo para continuar.')
    if etapa in ('completo', 'meet', 'lectura'):
        ControlOrquestador.objects.filter(clave='google', token='bloqueado').update(token='', vence=None)
    return True


def _entregas_acreditadas(cita):
    enviados = flujo._enviados(cita)
    estado = getattr(cita, 'flujo_manual', None)
    if estado and estado.datos_clinicos.get('reinicio_documental'):
        return enviados
    return enviados | set(cita.logs_envio_ipp.filter(
        resultado='Exitoso', tipo_destinatario__in=flujo.DESTINATARIOS
    ).values_list('tipo_destinatario', flat=True))


@transaction.atomic
def solicitar_documental(cita, usuario, etapa='completo', *, proveedor=None):
    cita = Cita.objects.select_for_update().get(pk=cita.pk)
    enviados = _entregas_acreditadas(cita)
    if flujo.DESTINATARIOS.issubset(enviados):
        return 'entregado'
    if cita.reporte_enviado and not enviados:
        return 'entrega_incierta'
    trabajos = registrar(cita, usuario)
    bloqueados = list(trabajos.select_for_update())
    if any(t.estado == 'procesando' for t in bloqueados):
        return 'en_curso'
    if any(t.error == 'entrega_incierta' for t in bloqueados):
        return 'entrega_incierta'
    estado, _ = EstadoFlujoSesion.objects.select_for_update().get_or_create(cita=cita)
    anterior = estado.datos_clinicos.get('proveedor_documental') or (
        'groq' if cita.fecha >= INICIO_AUTOMATICO else 'documental')
    proveedor = proveedor or anterior
    if enviados and proveedor != anterior:
        return 'proveedor_fijado'
    if not estado.datos_clinicos.get('manual_documental') or anterior != proveedor:
        estado.datos_clinicos['manual_documental'] = True
        estado.datos_clinicos['proveedor_documental'] = proveedor
        estado.save(update_fields=('datos_clinicos', 'actualizado'))
        trabajos.exclude(etapa__in=[f'correo_{tipo}' for tipo in enviados]).update(
            estado='pendiente', resultado={}, error='', intentos=0)
    solicitar(cita, usuario, etapa)
    return 'registrado'


def reconciliar(limite=100, despues=0):
    """Only database evidence; never Google, AI, PDF generation or SMTP."""
    ultimo, total = despues, 0
    for cita in flujo._base().filter(pk__gt=despues, estado__in=['Confirmada','Completada']).order_by('pk')[:limite]:
        trabajos = registrar(cita)
        enviados = _entregas_acreditadas(cita)
        if flujo.DESTINATARIOS.issubset(enviados):
            trabajos.exclude(estado='procesando').update(estado='completado',mensaje='Entregas históricas acreditadas.')
        elif cita.reporte_enviado and not enviados:
            trabajos.filter(etapa='meet').exclude(estado='procesando').update(estado='revision_manual',error='historico_ambiguo',mensaje='Marca histórica sin evidencia de entrega. Revisar.')
        ultimo, total = cita.pk, total+1
    return {'reconciliadas':total, 'ultimo_id':ultimo}


class Incidencia(Exception):
    def __init__(self, codigo, mensaje, estado='bloqueado'):
        self.codigo, self.mensaje, self.estado = codigo, mensaje, estado


def _comprobar_token(trabajo, token):
    if not TrabajoProceso.objects.filter(pk=trabajo.pk, token=token, estado='procesando', vence__gt=timezone.now()).exists():
        raise Incidencia('ejecucion_vencida', 'La ejecución perdió su reserva.', 'revision_manual')


def _leer_presencial(cita, estado, trabajo, token):
    from .transcripcion_audio import _extraer_fragmento, _transcribir

    grabacion = GrabacionSesion.objects.filter(cita=cita).first()
    if not grabacion:
        raise Incidencia('sin_grabacion', 'La cita todavía no tiene grabación presencial.', 'espera_dependencia')
    if grabacion.transcripcion.strip() and not grabacion.transcripcion_anterior:
        return grabacion.transcripcion
    if not grabacion.audio:
        raise Incidencia('sin_grabacion', 'Falta el audio de la cita.', 'espera_dependencia')
    groq.requerir_autorizacion()
    progreso = estado.datos_clinicos.get('audio_orquestador', {})
    version = grabacion.audio.name
    if progreso.get('version') != version:
        progreso = {'version': version, 'paso': 0, 'texto': ''}
    paso = progreso['paso']
    if paso >= 720:
        raise Incidencia('audio_extenso', 'La grabación excede el límite de transcripción.', 'revision_manual')
    try:
        wav, total, final = _extraer_fragmento(grabacion, paso)
    except FileNotFoundError:
        raise Incidencia('audio_no_disponible', 'El maestro no tiene acceso al audio guardado.', 'espera_dependencia') from None
    try:
        texto = _transcribir(wav, api_key=groq.clave_para_cita(cita)) if total else ''
    except Exception as exc:
        limite = groq.error_de_limite(exc)
        if limite:
            raise limite from None
        raise
    with transaction.atomic():
        vigente = GrabacionSesion.objects.select_for_update().get(pk=grabacion.pk)
        if vigente.audio.name != version:
            raise Incidencia('audio_modificado', 'Cambió la grabación. Se retomará con el audio vigente.', 'espera_dependencia')
        _comprobar_token(trabajo, token)
        if vigente.transcripcion.strip() and not vigente.transcripcion_anterior:
            return vigente.transcripcion
        progreso.update(paso=paso + 1, texto='\n'.join(filter(None, (progreso['texto'], texto))))
        if final and progreso['texto'].strip():
            vigente.asociar_transcripcion(progreso['texto'])
            vigente.save(update_fields=('transcripcion', 'transcripcion_audio', 'transcripcion_fecha'))
            estado.datos_clinicos.pop('audio_orquestador', None)
        else:
            estado.datos_clinicos['audio_orquestador'] = progreso
        estado.save(update_fields=('datos_clinicos', 'actualizado'))
    if final and not progreso['texto'].strip():
        raise Incidencia('audio_sin_texto', 'El audio no produjo una transcripción utilizable.', 'revision_manual')
    if not final:
        raise Incidencia('audio_en_curso', f'Transcripción en curso. Fragmentos leídos: {paso + 1}.', 'espera_dependencia')
    return progreso['texto']


def _clasificar_documentos(adjuntos):
    grupos = {'transcripción': [], 'notas de Gemini': []}
    for adjunto in adjuntos:
        titulo = unicodedata.normalize('NFKD', (adjunto.get('title') or '').casefold()).encode('ascii', 'ignore').decode()
        if re.search(r'\b(?:transcripcion|transcript(?:ion)?)\b', titulo):
            grupos['transcripción'].append(adjunto)
        elif re.search(r'\b(?:gemini|notas(?: de la reunion)?|meeting notes)\b', titulo):
            grupos['notas de Gemini'].append(adjunto)
    return grupos


def _documentos_de_sesion(cita, proveedor):
    grupos = _clasificar_documentos(flujo._leer_meet(cita))
    if grupos['notas de Gemini'] or (proveedor == 'groq' and grupos['transcripción']):
        return grupos
    faltante = 'las notas o la transcripción de Meet' if proveedor == 'groq' else 'las notas de Meet'
    raise Incidencia('sin_documentos', f'Esperando {faltante} de esta cita.', 'espera_dependencia')


def _datos_documentales(texto, nota, *, nota_importada=False):
    campos = {campo: texto_unicode(valor).strip() for campo, valor in
              gemini.nota_campos(None if nota_importada else nota).items()}
    bitacora = {campo: valor if valor != campos[campo] else ''
                for campo, valor in distribuir_nota(texto).items()}
    desarrollo = bitacora['notas_sesion'] or campos['notas_sesion']
    seguimiento = apoyo_revision(texto)
    apoyo = limitar(desarrollo, 700 - len(seguimiento) - 2 if seguimiento else 700)
    recomendaciones = limitar(campos['recomendaciones'], 765)
    aprendizaje = limitar(campos['aprendizaje_paciente'], 765)
    return {
        'bitacora': bitacora,
        'paciente': seguimiento_paciente(texto, campos),
        'psicologo': {'como_llegaste_hope': limitar(campos['como_llega'] or bitacora['como_llega'], 800),
                      'apoyo_ultima_sesion': '\n\n'.join(filter(None, (apoyo, seguimiento))),
                      'objetivo_tarea': aprendizaje or limitar(bitacora['aprendizaje_paciente'], 780),
                      'recomendaciones': recomendaciones or limitar(bitacora['recomendaciones'], 780)},
    }


def _etapa_clinica(cita, nota, estado, trabajo, token, proveedor):
    etapa = trabajo.etapa
    if etapa == 'meet':
        if cita.modalidad == 'Presencial':
            return {'omitido': 'Fuente presencial. Se usará Grabaciones de Sesiones.'}
        if trabajo.manual and not cita.id_evento_google and nota_valida(cita):
            return {'detalle': 'Se usará la nota guardada del psicólogo.'}
        if not cita.id_evento_google:
            raise Incidencia('sin_evento', 'Falta el evento de Google de esta cita.', 'espera_dependencia')
        grupos = _documentos_de_sesion(cita, proveedor)
        fuente = 'el documento de notas' if grupos['notas de Gemini'] else 'la transcripción'
        return {'detalle': f'Google Calendar confirmó {fuente} de esta sesión.'}
    if etapa == 'lectura':
        fuente = 'grabacion_presencial' if cita.modalidad == 'Presencial' else 'google_meet'
        detalle_documental = 'Material de esta cita leído con el acceso privado de HOPE.'
        texto_guardado = estado.datos_clinicos.get('texto_documental')
        falta_transcripcion_groq = (proveedor == 'groq' and cita.modalidad != 'Presencial'
                                    and 'transcripcion_groq' not in estado.datos_clinicos)
        if not texto_guardado or falta_transcripcion_groq:
            transcripcion = ''
            if cita.modalidad == 'Presencial':
                grabacion = GrabacionSesion.objects.filter(cita=cita).first()
                if grabacion and grabacion.transcripcion.strip() and not grabacion.transcripcion_anterior:
                    texto = grabacion.transcripcion
                elif not trabajo.manual:
                    texto = _leer_presencial(cita, estado, trabajo, token)
                elif nota_valida(cita):
                    return {'detalle': 'Se usará la nota guardada del psicólogo.'}
                else:
                    raise Incidencia('revision_audio', 'Falta una transcripción o una nota guardada del psicólogo.', 'espera_dependencia')
                detalle_documental = 'Se leyó la transcripción de la grabación presencial.'
            elif trabajo.manual and not cita.id_evento_google and nota_valida(cita):
                return {'detalle': 'Se usará la nota guardada del psicólogo.'}
            else:
                grupos = _documentos_de_sesion(cita, proveedor)
                if not grupos['notas de Gemini']:
                    texto = flujo._leer_documentos(grupos['transcripción'])
                    detalle_documental = 'Se leyó la transcripción privada de la cita.'
                elif grupos['transcripción']:
                    texto = flujo._leer_documentos(grupos['notas de Gemini'])
                    try:
                        transcripcion = flujo._leer_documentos(grupos['transcripción'])
                        detalle_documental = 'Se leyeron las notas y la transcripción privada de esta cita.'
                    except flujo.PasoBloqueado:
                        detalle_documental = 'El documento de notas se leyó. La transcripción separada no se pudo abrir.'
                else:
                    texto = flujo._leer_documentos(grupos['notas de Gemini'])
                    detalle_documental = 'Se leyó el documento privado de notas de esta cita.'
            _comprobar_token(trabajo, token)
            estado.datos_clinicos['texto_documental'] = texto[:60_000] if fuente == 'google_meet' else texto[:120_000]
            if proveedor == 'groq':
                estado.datos_clinicos['transcripcion_groq'] = transcripcion[:120_000]
            estado.save(update_fields=('datos_clinicos', 'actualizado'))
        return {'detalle': detalle_documental, 'origen': fuente}
    if etapa == 'ia':
        texto = estado.datos_clinicos.get('texto_documental', '')
        if not texto.strip() and not (trabajo.manual and nota_valida(cita)):
            raise Incidencia('sin_material', 'Esta cita todavía no tiene material de la sesión.', 'espera_dependencia')
        firma = gemini.firma_nota(nota)
        revision = estado.datos_clinicos.get('documental') or estado.datos_clinicos.get('gemini', {})
        nota_importada = revision.get('firma') == firma and (
            revision.get('nota_importada') or revision.get('estado') == 'Nota incorporada desde la fuente de la cita.')
        if proveedor == 'groq':
            transcripcion = estado.datos_clinicos.get('transcripcion_groq', '')
            datos = groq.generar(cita, texto, None if nota_importada else nota, transcripcion=transcripcion)
        else:
            nombres = (cita.paciente.get_full_name(), cita.psicologo.usuario.get_full_name())
            texto = limpiar_meet(texto, nombres)
            if not texto and not nota_valida(cita):
                raise Incidencia('sin_material', 'El documento de esta cita contiene solo encabezados y avisos de Meet.',
                                 'espera_dependencia')
            datos = _datos_documentales(texto, nota, nota_importada=nota_importada)
        _comprobar_token(trabajo, token)
        estado.datos_clinicos['documental_pendiente'] = {'firma': firma, 'datos': datos, 'nota_importada': bool(nota_importada)}
        estado.save(update_fields=('datos_clinicos', 'actualizado'))
        if proveedor == 'groq':
            return {'proveedor': 'Groq', 'modelo': groq.modelo(),
                    'detalle': f'Groq preparó la bitácora y los reportes con {groq.modelo()}.'}
        return {'detalle': 'Check-In preparado a partir del material real de la cita.'}
    with transaction.atomic():
        Cita.objects.select_for_update().get(pk=cita.pk)
        _comprobar_token(trabajo, token)
        nota = HistorialClinico.objects.select_for_update().filter(cita=cita).first()
        pendiente = estado.datos_clinicos.get('documental_pendiente')
        if not pendiente or pendiente['firma'] != gemini.firma_nota(nota):
            TrabajoProceso.objects.filter(cita=cita, version=trabajo.version, etapa='ia').update(
                estado='pendiente', proximo_intento=timezone.now(), intentos=0,
                mensaje='Se actualizará la revisión con la versión guardada de la nota.')
            return None
        datos = pendiente['datos']
        manual = bool(nota and any(gemini.nota_campos(nota).values())
                      and not (proveedor == 'groq' and pendiente.get('nota_importada')))
        if not manual:
            if not nota:
                nota = HistorialClinico(cita=cita, paciente_id=cita.paciente_id, psicologo_id=cita.psicologo_id)
            for campo, valor in datos['bitacora'].items():
                setattr(nota, campo, valor)
            nota.save()
        elif not (nota.notas_sesion or '').strip() and not datos['bitacora']['notas_sesion']:
            raise Incidencia('nota_manual', 'El profesional dejó una nota parcial sin descripción de la sesión.', 'espera_dependencia')
        complemento = {c: v for c, v in datos['bitacora'].items() if v} if manual else {}
        if proveedor == 'groq':
            resultado = ('Revisado por IA, con complemento' if complemento else
                         'Revisado por IA, sin aportes nuevos' if manual else 'Bitácora generada con Groq.')
        else:
            resultado = ('Nota del psicólogo conservada con anexo de la fuente.' if complemento else
                         'Nota del psicólogo conservada.' if manual else 'Nota incorporada desde la fuente de la cita.')
        estado.datos_clinicos['documental'] = {
            'firma': gemini.firma_nota(nota), 'estado': resultado, 'complemento': complemento,
            'paciente': datos['paciente'], 'psicologo': datos['psicologo'],
            'nota_importada': not manual or pendiente.get('nota_importada', False), 'proveedor': proveedor,
        }
        estado.datos_clinicos.pop('documental_pendiente', None)
        estado.save(update_fields=('datos_clinicos', 'actualizado'))
    return {'detalle': resultado}


def ejecutar(trabajo, token):
    from . import views
    cita = flujo._base().get(pk=trabajo.cita_id)
    if not elegible(cita):
        raise Incidencia('no_elegible', 'La cita no está disponible para procesamiento.', 'espera_dependencia')
    if not cita.psicologo_id:
        raise Incidencia('sin_profesional', 'Falta el profesional responsable.')
    nota = getattr(cita, 'nota_clinica', None)
    if nota and nota.pendiente_revision_audio:
        raise Incidencia('revision_audio', 'El profesional debe revisar la nota de audio.', 'espera_dependencia')
    etapa = trabajo.etapa
    enviados = _entregas_acreditadas(cita)
    if flujo.DESTINATARIOS.issubset(enviados):
        Cita.objects.filter(pk=cita.pk).update(reporte_enviado=True)
        return {'omitido': 'Entregas acreditadas'}
    estado, _ = EstadoFlujoSesion.objects.get_or_create(cita=cita)
    proveedor = None
    if trabajo.manual and estado.datos_clinicos.get('manual_documental'):
        proveedor = estado.datos_clinicos.get('proveedor_documental', 'documental')
    elif cita.fecha >= INICIO_AUTOMATICO:
        proveedor = 'groq'
    flujo_actual = proveedor is not None
    if etapa in ETAPAS[:4] and not flujo_actual and nota_valida(cita):
        return {'omitido': 'Nota existente conservada'}
    if etapa in ETAPAS[:4] and not flujo_actual and not nota_valida(cita):
        if not cita.id_evento_google:
            raise Incidencia('nota_manual', 'Se requiere una nota clínica del profesional.', 'revision_manual')
    if (etapa in ('meet', 'lectura') and not (flujo_actual and cita.modalidad == 'Presencial')
            and ControlOrquestador.objects.filter(clave='google', token='bloqueado').exists()):
        raise Incidencia('google_pausado', 'Conexión Google pausada. Corregir acceso y solicitar reactivación.')
    if flujo_actual and etapa in ETAPAS[:4]:
        resultado = _etapa_clinica(cita, nota, estado, trabajo, token, proveedor)
        if resultado is None:
            raise Incidencia('nota_actualizada', 'HOPE revisará de nuevo la nota actualizada.', 'espera_dependencia')
        return resultado
    if etapa == 'meet':
        if not estado.adjuntos:
            adjuntos = flujo._leer_meet(cita)
            if not adjuntos:
                raise Incidencia('sin_documentos', 'Meet todavía no tiene documentos.', 'espera_reintento')
            _comprobar_token(trabajo, token)
            estado.adjuntos = adjuntos
            estado.save(update_fields=['adjuntos', 'actualizado'])
        return {'adjuntos': len(estado.adjuntos)}
    if etapa == 'lectura':
        if not estado.texto_notas:
            texto = flujo._leer_documentos(estado.adjuntos)
            _comprobar_token(trabajo, token)
            estado.texto_notas, estado.fuente = texto, 'google_meet'
            estado.save(update_fields=['texto_notas', 'fuente', 'actualizado'])
        return {'hash': hashlib.sha256(estado.texto_notas.encode()).hexdigest()}
    if etapa == 'ia':
        if not estado.datos_clinicos:
            telemetria = {}
            datos = views._generar_bitacora_con_ia_de_texto(estado.texto_notas, cita.paciente.first_name, telemetria,
                                                          groq_api_key=groq.clave_para_cita(cita, opcional=True))
            if not isinstance(datos, dict) or not all(isinstance(datos.get(c), str) for c in flujo.CAMPOS) or not datos['notas_sesion'].strip():
                raise Incidencia('ia_invalida', 'La IA no produjo una nota válida.', 'espera_reintento')
            _comprobar_token(trabajo, token)
            estado.datos_clinicos = {c: datos[c] for c in flujo.CAMPOS}
            estado.save(update_fields=['datos_clinicos', 'actualizado'])
            return telemetria
        return {'reutilizado': True}
    if etapa == 'escritura':
        with transaction.atomic():
            Cita.objects.select_for_update().get(pk=cita.pk)
            _comprobar_token(trabajo, token)
            nota, _ = HistorialClinico.objects.select_for_update().get_or_create(cita=cita,
                defaults={'paciente': cita.paciente, 'psicologo': cita.psicologo, 'notas_sesion': ''})
            if nota.pendiente_revision_audio:
                raise Incidencia('revision_audio', 'Revise el borrador de audio.', 'espera_dependencia')
            if not estado.datos_clinicos.get('notas_sesion', '').strip():
                raise Incidencia('sin_datos', 'Faltan datos clínicos válidos.')
            for campo in flujo.CAMPOS:
                if not (getattr(nota, campo) or '').strip():
                    setattr(nota, campo, estado.datos_clinicos.get(campo, ''))
            nota.save(update_fields=list(flujo.CAMPOS))
        return {'conservado': True}
    revision = estado.datos_clinicos.get('documental') or estado.datos_clinicos.get('gemini', {})
    desarrollo_complementario = flujo_actual and revision.get('complemento', {}).get('notas_sesion')
    if not (nota_valida(cita) or desarrollo_complementario):
        raise Incidencia('nota_manual', 'Falta nota clínica válida.', 'espera_dependencia')
    tiene_ipp = bool(flujo._ipp(cita))
    if not flujo_actual and not tiene_ipp:
        raise Incidencia('ipp', 'Falta el IPP de esta sesión.', 'espera_dependencia')
    if etapa == 'ipp':
        return {'validado': tiene_ipp, 'detalle': 'IPP validado.' if tiene_ipp else 'IPP no registrado.'}
    if flujo_actual and revision.get('firma') != gemini.firma_nota(nota):
        raise Incidencia('nota_modificada', 'Cambió la nota después de preparar el reporte.', 'revision_manual')
    if etapa.startswith('correo_') and cita.reporte_enviado and not enviados:
        raise Incidencia('historico_ambiguo', 'Marca histórica sin evidencia de entrega; revisar antes de enviar.', 'revision_manual')
    huella = (gemini.firma_nota(nota) if flujo_actual else
              hashlib.sha256(json.dumps({c:getattr(nota,c) for c in flujo.CAMPOS}, sort_keys=True).encode()).hexdigest())
    destinatario = etapa.split('_', 1)[1]
    if destinatario in enviados:
        return {'omitido': 'Destinatario con entrega acreditada'}
    pdf = flujo._pdfs(cita).get(destinatario)
    if flujo_actual and pdf:
        datos_pdf = pdf.datos_ia_snapshot or {}
        if datos_pdf.get('origen_documental') != huella or datos_pdf.get('proveedor_documental', 'documental') != proveedor:
            pdf = None
    if etapa.startswith('sintesis_'):
        if flujo._archivo_disponible(pdf):
            return {'datos': pdf.datos_ia_snapshot, 'huella': huella}
        construir = views._construir_datos_checkin_paciente if destinatario == 'paciente' else views._construir_datos_checkin_psicologo
        datos = (construir(cita.paciente, cita=cita, datos_gemini=revision[destinatario],
                           ipp_no_registrado=not tiene_ipp) if flujo_actual else construir(
                               cita.paciente, cita=cita, groq_api_key=groq.clave_para_cita(cita, opcional=True)))
        if flujo_actual and not tiene_ipp:
            datos.update(ipp_valor=None, ipp_delta=None, dims=[], evolucion=[],
                         gauge_offset=None, gauge_offset_psi=None, mood_valor=None)
        if flujo_actual:
            datos['origen_documental'] = huella
            datos['proveedor_documental'] = proveedor
        # Persist only JSON-safe template data, not response objects.
        from django.core.serializers.json import DjangoJSONEncoder
        return {'datos': json.loads(json.dumps(datos, cls=DjangoJSONEncoder)), 'huella': huella}
    sintesis = TrabajoProceso.objects.get(cita=cita, etapa='sintesis_'+destinatario, version=trabajo.version).resultado
    if sintesis.get('huella') and sintesis['huella'] != huella:
        raise Incidencia('nota_modificada', 'La nota cambió después de preparar el reporte. Revisar versión.', 'revision_manual')
    if etapa.startswith('pdf_'):
        if flujo._archivo_disponible(pdf):
            return {'reporte_id': pdf.pk}
        datos = TrabajoProceso.objects.get(cita=cita, etapa='sintesis_'+destinatario, version=trabajo.version).resultado['datos']
        tectum = cita.es_tectum or getattr(getattr(cita.paciente, 'perfil', None), 'es_tectum', False)
        template = 'Pruebas/claude_pascinete.html' if destinatario == 'paciente' else 'Pruebas/claude_psioclog.html'
        html = render_to_string(template, {**datos, 'es_exportacion_pdf': True,
            'logo_base64': views._obtener_logo_base64(tectum=tectum), 'es_tectum': tectum})
        contenido = views.convertir_html_a_pdf(html)
        with transaction.atomic():
            Cita.objects.select_for_update().get(pk=cita.pk)
            _comprobar_token(trabajo, token)
            row = ReporteClinicoPDF(cita=cita, paciente=cita.paciente, psicologo=cita.psicologo,
                tipo_destinatario=destinatario, datos_ia_snapshot=datos, numero_sesion=datos.get('sesion_numero', 1))
            row.archivo_pdf.save('reporte.pdf', ContentFile(contenido))
        return {'reporte_id': row.pk}
    if not flujo._archivo_disponible(pdf):
        raise Incidencia('pdf_ausente', 'Falta el PDF; revisar almacenamiento.', 'revision_manual')
    email = cita.paciente.email if destinatario == 'paciente' else cita.psicologo.usuario.email
    if not email:
        raise Incidencia('correo_ausente', 'Falta correo del destinatario.')
    with pdf.archivo_pdf.open('rb') as archivo:
        contenido = archivo.read()
    _comprobar_token(trabajo, token)
    # Persist intent before crossing the SMTP boundary; expired attempts are never blindly replayed.
    TrabajoProceso.objects.filter(pk=trabajo.pk, token=token).update(error='entrega_incierta')
    tectum = cita.es_tectum or getattr(getattr(cita.paciente, 'perfil', None), 'es_tectum', False)
    try:
        if destinatario == 'paciente':
            views._enviar_email_reporte_paciente_con_pdf(cita.paciente, pdf.datos_ia_snapshot, contenido, 'reporte.pdf', es_tectum=tectum)
        else:
            views._enviar_email_reporte_psicologo_con_pdf(cita.psicologo, cita.paciente, pdf.datos_ia_snapshot, contenido, 'reporte.pdf', es_tectum=tectum)
    except smtplib.SMTPResponseException as exc:
        raise Incidencia('smtp_rechazo', 'El proveedor rechazó el correo.', 'espera_reintento' if 400 <= exc.smtp_code < 500 else 'bloqueado') from exc
    except Exception as exc:
        raise Incidencia('entrega_incierta', 'No se confirmó la entrega. Revisar antes de reenviar.', 'revision_manual') from exc
    with transaction.atomic():
        _comprobar_token(trabajo, token)
        ReporteClinicoPDF.objects.filter(pk=pdf.pk).update(correo_enviado=True)
        views._log_envio_ipp_seguro(cita, destinatario, 'Orquestador', 'Exitoso', 'Correo aceptado por SMTP.')
        if flujo.DESTINATARIOS.issubset(enviados | {destinatario}):
            Cita.objects.filter(pk=cita.pk).update(reporte_enviado=True)
    return {'reporte_id': pdf.pk}


def procesar(trabajo):
    token = str(uuid4())
    ahora = timezone.now()
    with transaction.atomic():
        trabajo = TrabajoProceso.objects.select_for_update().get(pk=trabajo.pk)
        if not trabajo.habilitado or trabajo.estado not in ('pendiente', 'espera_reintento', 'espera_dependencia') or trabajo.proximo_intento > ahora:
            return False
        if not trabajo.manual and (not modo_automatico() or trabajo.cita.fecha < INICIO_AUTOMATICO
                                   or hora_revision(trabajo.cita) > ahora):
            return False
        trabajo.estado, trabajo.token, trabajo.vence = 'procesando', token, ahora + timedelta(minutes=10)
        trabajo.intentos += 1
        trabajo.save()
        EjecucionProceso.objects.create(trabajo=trabajo, token=token, responsable=trabajo.responsable)
    comienzo = time.monotonic()
    resultado, codigo, mensaje, estado = {}, '', '', 'completado'
    retry_after = None
    reintentar_en = None
    try:
        resultado = ejecutar(trabajo, token)
    except Incidencia as exc:
        codigo, mensaje, estado = exc.codigo, exc.mensaje, exc.estado
    except groq.ErrorGroq as exc:
        codigo, mensaje, estado = exc.codigo, exc.mensaje, exc.estado
        reintentar_en = exc.reintentar_en
    except gemini.ErrorGemini as exc:
        codigo, mensaje, estado = exc.codigo, exc.mensaje, exc.estado
    except flujo.PasoBloqueado as exc:
        codigo = exc.codigo or ('google_acceso' if exc.estado == 'sin_permisos' else 'dependencia')
        mensaje = str(exc)[:400]
        estado = 'bloqueado' if exc.estado == 'sin_permisos' else 'espera_dependencia'
        if codigo == 'google_configuracion':
            ControlOrquestador.objects.update_or_create(clave='google', defaults={'token':'bloqueado', 'vence':None})
    except Exception as exc:
        codigo, mensaje, estado = type(exc).__name__, 'El servicio no completó la etapa. Revisar la integración.', 'espera_reintento'
        response = getattr(exc, 'response', None)
        status = getattr(response, 'status_code', None)
        if status in (400,401,404,422):
            estado = 'bloqueado'
        try:
            retry_after = max(0, int(response.headers.get('Retry-After', '0'))) if response is not None else None
        except (ValueError, TypeError):
            retry_after = None
        if codigo in ('RefreshError', 'DefaultCredentialsError', 'AuthenticationError', 'PermissionDeniedError'):
            estado = 'bloqueado'
            if trabajo.etapa in ('meet', 'lectura'):
                ControlOrquestador.objects.update_or_create(clave='google', defaults={'token':'bloqueado', 'vence':None})
    fin = timezone.now()
    if estado == 'completado':
        mensaje = resultado.get('omitido') or resultado.get('detalle') or 'Etapa completada.'
    if estado == 'espera_reintento' and not reintentar_en and trabajo.intentos >= (2 if codigo == 'ia_invalida' else 5):
        estado = 'revision_manual'
    demora = ESPERAS[min(max(trabajo.intentos-1, 0), len(ESPERAS)-1)]
    if estado == 'espera_dependencia':
        demora = 1 if codigo == 'nota_actualizada' else 60
    proximo = fin + timedelta(minutes=demora, seconds=random.uniform(0, 30))
    if codigo == 'audio_en_curso':
        proximo = fin + timedelta(seconds=5)
    if retry_after:
        proximo = max(proximo, fin+timedelta(seconds=retry_after))
    if reintentar_en:
        proximo = max(reintentar_en, fin + timedelta(seconds=1))
    with transaction.atomic():
        actual = TrabajoProceso.objects.select_for_update().get(pk=trabajo.pk)
        if actual.token != token or actual.estado != 'procesando' or not actual.vence or actual.vence <= fin:
            return False
        resolucion = int((fin-actual.incidencia_desde).total_seconds()*1000) if estado == 'completado' and actual.incidencia_desde else None
        actual.estado, actual.resultado, actual.error, actual.mensaje = estado, resultado, codigo, mensaje
        actual.vence = None
        actual.proximo_intento = proximo
        actual.incidencia_desde = None if estado == 'completado' else (actual.incidencia_desde or fin)
        actual.save()
        EjecucionProceso.objects.filter(token=token).update(fin=fin, duracion_ms=int((time.monotonic()-comienzo)*1000),
            resolucion_ms=resolucion, estado=estado, error=codigo)
    from .views import _reg_log_auto
    _reg_log_auto(cita=trabajo.cita, etapa='correo' if trabajo.etapa.startswith('correo') else 'reporte' if '_' in trabajo.etapa else trabajo.etapa,
        estado='exitoso' if estado == 'completado' else 'error', origen='manual' if trabajo.manual else 'automatico',
        detalle=mensaje or 'Etapa completada.', error_tecnico=codigo, usuario=trabajo.responsable,
        telemetria=resultado if trabajo.etapa == 'ia' else None)
    return estado == 'completado'


from .models import SolicitudLoteSesion


def correr(limite=25, segundos=240, cita_id=None):
    if not activo():
        return {'activo': False, 'etapas': 0}
    token, ahora = str(uuid4()), timezone.now()
    ControlOrquestador.objects.get_or_create(clave='maestro')
    with transaction.atomic():
        control = ControlOrquestador.objects.select_for_update().get(clave='maestro')
        if control.vence and control.vence > ahora:
            return {'ocupado': True, 'etapas': 0}
        control.token, control.vence = token, ahora + timedelta(minutes=10)
        control.save()
    total, reloj = 0, time.monotonic()
    try:
        registrar_senal_maestro(ahora)
        automatico = modo_automatico()
        if cita_id is None:
            lote = SolicitudLoteSesion.objects.select_related('cita', 'responsable').order_by(
                'cita__fecha', 'cita__hora', 'pk')[:limite]
            for solicitud in lote:
                with transaction.atomic():
                    if elegible(solicitud.cita):
                        solicitar(solicitud.cita, solicitud.responsable)
                    solicitud.delete()
        for viejo in TrabajoProceso.objects.filter(estado='procesando', vence__lte=ahora):
            incierto = viejo.error == 'entrega_incierta'
            recuperado = 'revision_manual' if incierto or viejo.intentos >= 5 else 'espera_reintento'
            TrabajoProceso.objects.filter(pk=viejo.pk, token=viejo.token).update(
                estado=recuperado, proximo_intento=ahora, vence=None)
            EjecucionProceso.objects.filter(token=viejo.token, fin__isnull=True).update(fin=ahora, estado=recuperado, error='ejecucion_interrumpida')
        if automatico and cita_id is None:
            nuevas = candidatas_automaticas().filter(citas_automaticas(ahora), trabajos_proceso__isnull=True,
                                                     reporte_enviado=False)
            for cita in nuevas.order_by('fecha', 'hora', 'pk')[:limite]:
                registrar(cita)
        orden = Case(*[When(etapa=e, then=i) for i,e in enumerate(ETAPAS)], output_field=IntegerField())
        primera = TrabajoProceso.objects.filter(cita_id=OuterRef('cita_id'), version=1).exclude(estado='completado').annotate(orden=orden).order_by('orden').values('pk')[:1]
        pendientes = TrabajoProceso.objects.filter(pk=Subquery(primera), habilitado=True)
        if not automatico:
            pendientes = pendientes.filter(manual=True)
        else:
            pendientes = pendientes.filter(Q(manual=True) | Q(cita_id__in=Cita.objects.filter(
                citas_automaticas(ahora)).values('pk')))
        pendientes = pendientes.filter(cita__estado__in=['Confirmada','Completada']).exclude(cita__registro_llegada='No Vino')
        from .models import EvaluacionSesionPaciente, RespuestaFormularioOrganica
        ipp = EvaluacionSesionPaciente.objects.filter(cita_id=OuterRef('cita_id'), paciente_id=OuterRef('cita__paciente_id')).exclude(respuestas_ipp={})
        legacy_ipp = RespuestaFormularioOrganica.objects.filter(cita_id=OuterRef('cita_id'), paciente_id=OuterRef('cita__paciente_id')).exclude(respuestas={})
        pendientes = pendientes.annotate(tiene_ipp=Exists(ipp), tiene_ipp_legacy=Exists(legacy_ipp))
        pendientes = pendientes.exclude(cita__fecha__lt=INICIO_AUTOMATICO, error='ipp', tiene_ipp=False, tiene_ipp_legacy=False).exclude(
            error='revision_audio', cita__nota_clinica__pendiente_revision_audio=True)
        if cita_id:
            pendientes = pendientes.filter(cita_id=cita_id)
        pendientes = pendientes.filter(Q(estado__in=['pendiente','espera_reintento','espera_dependencia']) |
            Q(estado__in=['revision_manual','bloqueado'], etapa__in=ETAPAS[:4],
              cita__fecha__lt=INICIO_AUTOMATICO,
              cita__nota_clinica__notas_sesion__gt='', cita__nota_clinica__pendiente_revision_audio=False)).exclude(error='historico_ambiguo')
        # Ignore blocked earlier stages so they cannot starve later appointments.
        candidatos = pendientes.filter(proximo_intento__lte=timezone.now()).order_by('-manual', 'cita__fecha', 'cita__hora', 'cita_id')
        ids = list(candidatos.values_list('cita_id', flat=True)[:limite])
        for pk in ids:
            cita = flujo._base().get(pk=pk)
            if not elegible(cita):
                continue
            if not TrabajoProceso.objects.filter(cita=cita, manual=True).exists() and not modo_automatico():
                continue
            estado_clinico = getattr(cita, 'flujo_manual', None)
            documental = bool(estado_clinico and estado_clinico.datos_clinicos.get('manual_documental'))
            if cita.fecha < INICIO_AUTOMATICO and nota_valida(cita) and not documental:
                TrabajoProceso.objects.filter(cita=cita, etapa__in=ETAPAS[:4]).exclude(estado__in=['procesando', 'completado']).update(
                    estado='completado', error='', mensaje='Nota existente conservada.')
            for etapa in ETAPAS:
                if time.monotonic()-reloj >= segundos:
                    return {'activo': True, 'etapas': total}
                if not ControlOrquestador.objects.filter(clave='maestro', token=token, vence__gt=timezone.now()).update(vence=timezone.now()+timedelta(minutes=10)):
                    return {'activo':True, 'etapas':total, 'reserva_perdida':True}
                trabajo = TrabajoProceso.objects.get(cita_id=pk, etapa=etapa, version=1)
                if trabajo.estado == 'completado':
                    continue
                registrar_senal_maestro(timezone.now())
                if not procesar(trabajo):
                    break
                total += 1
        return {'activo': True, 'etapas': total}
    finally:
        ControlOrquestador.objects.filter(clave='maestro', token=token).update(vence=None, token='')
