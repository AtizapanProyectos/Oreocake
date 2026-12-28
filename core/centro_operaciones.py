from datetime import date
import logging
from uuid import uuid4
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q, Exists, OuterRef, Case, When, IntegerField, Subquery, Prefetch, Value, CharField
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from .flujo_clinico import solo_admin, _ipp
from .models import (Cita, TrabajoProceso, EjecucionProceso, EstadoFlujoSesion, ControlOrquestador,
                     LogEnvioReporteIPP, ReporteClinicoPDF)
from .models import SolicitudLoteSesion
from . import orquestador as motor
from . import gemini_clinico as gemini, groq_clinico as groq, prueba_orquestador as pruebas

LABELS = {'sin_solicitud': 'Sin solicitud', 'pendiente': 'Solicitud registrada',
          'espera_dependencia': 'En preparación', 'espera_reintento': 'Reintento programado',
          'procesando': 'Ejecuciones en curso', 'completado': 'Completadas',
          'bloqueado': 'Con incidencia', 'revision_manual': 'Requieren intervención'}
ETIQUETAS = {'meet':'Fuente de la sesión', 'lectura':'Material de la sesión', 'ia':'Preparación de bitácora',
             'escritura':'Registro en expediente', 'ipp':'Disponibilidad del IPP',
             'sintesis_paciente':'Síntesis para paciente', 'sintesis_psicologo':'Síntesis clínica',
             'pdf_paciente':'PDF para paciente', 'pdf_psicologo':'PDF para profesional',
             'correo_paciente':'Entrega al paciente', 'correo_psicologo':'Entrega al profesional'}

ACCIONES = {
    'google_acceso': 'Verificar la cuenta HOPE, permisos de Drive y autorización OAuth. Después solicitar lectura.',
    'google_pausado': 'Corregir la conexión central y solicitar reactivación de Meet.',
    'nota_manual': 'Solicitar al profesional la nota clínica en el expediente.',
    'revision_audio': 'Revisar y aprobar la nota de audio desde el expediente.',
    'ipp': 'Completar el IPP vinculado a esta sesión.',
    'correo_ausente': 'Corregir el correo del destinatario y solicitar la etapa.',
    'entrega_incierta': 'Contrastar con el proveedor SMTP antes de autorizar cualquier reenvío.',
    'historico_ambiguo': 'Verificar entregas históricas; no reenviar sin evidencia.',
    'nota_modificada': 'Revisar cambios clínicos antes de preparar una nueva versión.',
    'sin_documentos': 'HOPE volverá a buscar las notas y la transcripción en el evento de la cita.',
    'sin_grabacion': 'Vincular el audio de la cita en Grabaciones de Sesiones.',
    'gemini_clinico_no_disponible': 'El flujo real espera una integración autorizada para este uso.',
    'groq_no_autorizado': 'Verifica la autorización y la clave de Groq en el servicio maestro.',
    'groq_clave_ausente': 'Restaura en el maestro la variable asignada a esta cita.',
    'groq_limite': 'El maestro retomará esta cita al terminar la espera indicada por Groq.',
    'groq_modelo': 'Configura en el servicio maestro un modelo GPT-OSS de Groq compatible.',
    'sin_evento': 'Vincular el evento de esta cita o guardar la nota del psicólogo.',
}


def filtrar(params):
    qs = Cita.objects.filter(estado__in=['Confirmada', 'Completada'])
    orden = Case(*[When(etapa=e, then=i) for i,e in enumerate(motor.ETAPAS)], output_field=IntegerField())
    abiertos = TrabajoProceso.objects.filter(cita_id=OuterRef('pk')).exclude(estado='completado').annotate(orden=orden).order_by('orden')
    qs = qs.annotate(estado_proceso=Subquery(abiertos.values('estado')[:1]),
        tiene_trabajos=Exists(TrabajoProceso.objects.filter(cita_id=OuterRef('pk'))),
        manual_proceso=Subquery(abiertos.values('manual')[:1]),
        error_proceso=Subquery(abiertos.values('error')[:1]))
    qs = qs.annotate(estado_visual=Case(
        When(modalidad='Presencial', registro_llegada='No Vino', then=Value('revision_manual')),
        When(tiene_trabajos=True, estado_proceso__isnull=True, then=Value('completado')),
        When(estado_proceso='pendiente', manual_proceso=False, fecha__lt=motor.INICIO_AUTOMATICO, then=Value('sin_solicitud')),
        default=Coalesce('estado_proceso',Value('sin_solicitud')),output_field=CharField()))
    for key, lookup in [('fecha','fecha'), ('desde','fecha__gte'), ('hasta','fecha__lte'), ('creada','fecha_creacion__date')]:
        if params.get(key):
            qs = qs.filter(**{lookup: date.fromisoformat(params[key])})
    if params.get('desde') and params.get('hasta') and params['desde'] > params['hasta']:
        raise ValueError('El rango de fechas es inválido.')
    for key, lookup in [('cita','pk'), ('servicio','tipo_sesion'), ('modalidad','modalidad')]:
        if params.get(key):
            qs = qs.filter(**{lookup: params[key]})
    for key, rel in [('paciente','paciente'), ('psicologo','psicologo__usuario')]:
        if params.get(key):
            value = params[key]
            qs = qs.filter(Q(**{rel+'__first_name__icontains':value}) | Q(**{rel+'__last_name__icontains':value}) | Q(**{rel+'__email__icontains':value}))
    org = params.get('org')
    if org == 'hope':
        qs = qs.filter(es_tectum=False, es_beneficios=False)
    elif org == 'tectum':
        qs = qs.filter(Q(es_tectum=True) | Q(es_beneficios=True))
    elif org == 'tectum_inhouse':
        qs = qs.filter(es_tectum=True, es_beneficios=False)
    elif org == 'tectum_beneficios':
        qs = qs.filter(es_beneficios=True)
    if params.get('estado') in LABELS:
        qs = qs.filter(estado_visual=params['estado'])
    return qs.order_by('-manual_proceso', 'fecha', 'hora', 'pk')


def fila(cita):
    trabajos = {t.etapa: t for t in cita.trabajos_proceso.all()}
    pendiente = next((trabajos[e] for e in motor.ETAPAS if e in trabajos and trabajos[e].estado != 'completado'), None)
    estado = pendiente.estado if pendiente else 'completado' if trabajos else 'sin_solicitud'
    if pendiente and estado == 'pendiente' and not pendiente.manual and cita.fecha < motor.INICIO_AUTOMATICO:
        estado = 'sin_solicitud'
    edad = max(0, int((timezone.now()-motor.inicio(cita)).total_seconds()/3600))
    no_vino = cita.modalidad == 'Presencial' and cita.registro_llegada == 'No Vino'
    if no_vino:
        estado = 'revision_manual'
    return {'id': cita.pk, 'paciente': cita.paciente.get_full_name() or cita.paciente.username,
        'profesional': cita.psicologo.usuario.get_full_name() or cita.psicologo.usuario.username if cita.psicologo else 'Sin asignar',
        'organizacion': 'TECTUM Beneficios' if cita.es_beneficios else 'TECTUM In-House' if cita.es_tectum else 'HOPE',
        'servicio': cita.get_tipo_sesion_display(), 'modalidad': cita.modalidad, 'asistencia': cita.registro_llegada,
        'confirmacion': 'Enviada' if cita.correo_confirmacion_enviado else 'Sin evidencia de envío',
        'fecha': f'{cita.fecha} {cita.hora:%H:%M}', 'creada': timezone.localtime(cita.fecha_creacion).isoformat(),
        'estado': estado, 'estado_label': 'Lista para el maestro' if estado == 'pendiente' and not pendiente.manual else LABELS[estado],
        'edad': edad, 'dias': (timezone.localdate() - cita.fecha).days, 'prioridad': 'Alta' if edad >=48 or estado in ('bloqueado','revision_manual') else 'Normal',
        'actualizado': max((t.actualizado.isoformat() for t in trabajos.values()), default=None),
        'siguiente': 'Revisar inasistencia' if no_vino else 'Selecciona una acción' if estado == 'sin_solicitud' else ETIQUETAS[pendiente.etapa] if pendiente else 'Entregas completas',
        'mensaje': pendiente.mensaje if pendiente else '', 'elegible': motor.elegible(cita),
        'pasos': [{'etapa':e, 'etiqueta':ETIQUETAS[e], 'estado':trabajos[e].estado if e in trabajos else 'pendiente',
                   'estado_label':LABELS[trabajos[e].estado] if e in trabajos and (trabajos[e].manual or trabajos[e].estado != 'pendiente') else 'Pendiente',
                   'intentos': trabajos[e].intentos if e in trabajos else 0,
                   'error': trabajos[e].error if e in trabajos else '',
                   'accion': ACCIONES.get(trabajos[e].error, 'Revisar la integración y el historial de esta etapa.') if e in trabajos and trabajos[e].error else '',
                   'impacto': 'Esta sesión espera; las demás continúan.' if e in trabajos and trabajos[e].error else '',
                   'mensaje': trabajos[e].mensaje if e in trabajos else '',
                   'proximo': trabajos[e].proximo_intento.isoformat() if e in trabajos and trabajos[e].habilitado
                   and trabajos[e].estado in ('espera_reintento', 'espera_dependencia') and trabajos[e].intentos else None} for e in motor.ETAPAS]}


@solo_admin
def panel(request):
    return render(request, 'centro_operaciones.html', {'estados': LABELS, 'etapas': ETIQUETAS,
                   'activo': motor.activo(), 'automatico_disponible': motor.automatico_disponible()})


@never_cache
@solo_admin
@require_POST
def probar_bitacora_gemini(request):
    try:
        respuesta = gemini.generar_demostracion()
    except gemini.ErrorGemini as exc:
        return JsonResponse({'mensaje': exc.mensaje}, status=409 if exc.codigo == 'gemini_configuracion' else 502)
    return JsonResponse({'transcripcion': gemini.CASO_ACADEMICO['material_sesion'], **respuesta})


@never_cache
@solo_admin
@require_GET
def citas_de_prueba(request):
    ahora = timezone.localtime()
    citas = Cita.objects.filter(estado__in=['Confirmada', 'Completada'], psicologo__isnull=False).filter(
        Q(fecha__lt=ahora.date()) | Q(fecha=ahora.date(), hora__lte=ahora.time()),
    ).exclude(registro_llegada='No Vino').select_related('paciente', 'psicologo__usuario').order_by('-fecha', '-hora', '-pk')[:30]
    return JsonResponse({'citas': [
        {'id': cita.pk, 'fecha': cita.fecha.isoformat(), 'hora': cita.hora.strftime('%H:%M'),
         'modalidad': cita.modalidad, 'paciente': cita.paciente.get_full_name() or cita.paciente.username,
         'psicologo': cita.psicologo.usuario.get_full_name()
         or cita.psicologo.usuario.username} for cita in citas
    ]})


def _evidencia_envios():
    reinicio = EstadoFlujoSesion.objects.filter(cita_id=OuterRef('pk'), datos_clinicos__has_key='reinicio_documental')
    evidencia = {}
    for tipo in ('paciente', 'psicologo'):
        reportes = ReporteClinicoPDF.objects.filter(cita_id=OuterRef('pk'), tipo_destinatario=tipo, correo_enviado=True)
        logs = LogEnvioReporteIPP.objects.filter(cita_id=OuterRef('pk'), tipo_destinatario=tipo, resultado='Exitoso')
        evidencia['envio_' + tipo] = Exists(reportes) | (Exists(logs) & ~Exists(reinicio))
    return evidencia


def _actividad_automatica(ahora, modo):
    senal = ControlOrquestador.objects.filter(pk=motor.SENAL_MAESTRO).first()
    pausa_groq = ControlOrquestador.objects.filter(pk=groq.ROTACION, vence__gt=ahora).values_list('vence', flat=True).first()
    pasos = TrabajoProceso.objects.filter(cita_id=OuterRef('pk'), version=1)
    orden = Case(*[When(etapa=etapa, then=i) for i, etapa in enumerate(motor.ETAPAS)], output_field=IntegerField())
    abiertos = pasos.exclude(estado='completado').order_by(orden)
    citas = motor.candidatas_automaticas().exclude(Exists(pasos.filter(manual=True))).annotate(
        fase=Subquery(abiertos.values('etapa')[:1]), situacion=Subquery(abiertos.values('estado')[:1]),
        reintento=Subquery(abiertos.values('proximo_intento')[:1]), explicacion=Subquery(abiertos.values('mensaje')[:1]),
        **_evidencia_envios(),
    )
    en_hora = motor.citas_automaticas(ahora)
    citas = citas.annotate(grupo=Case(
        When(envio_paciente=True, envio_psicologo=True, then=Value('entregadas')),
        When(situacion='procesando', then=Value('en_curso')),
        When(Q(situacion__in=['bloqueado', 'revision_manual']) | Q(reporte_enviado=True), then=Value('error')),
        When(situacion__in=['espera_dependencia', 'espera_reintento'], then=Value('espera_material')),
        When(en_hora, then=Value('en_cola')),
        default=Value('espera_hora'), output_field=CharField(),
    ))
    ordenes = {'en_curso': ('fecha', 'hora', 'pk'), 'en_cola': ('fecha', 'hora', 'pk'),
               'espera_hora': ('fecha', 'hora', 'pk'), 'espera_material': ('reintento', 'pk'),
               'entregadas': ('-fecha', '-hora', '-pk'), 'error': ('-fecha', '-hora', '-pk')}
    conteos = {grupo: total for grupo, total in citas.values('grupo').annotate(total=Count('pk')).values_list('grupo', 'total')}
    grupos = {}
    for grupo, ordenar in ordenes.items():
        muestras = []
        if conteos.get(grupo):
            for cita in citas.filter(grupo=grupo).only('fecha', 'hora', 'reporte_enviado').order_by(*ordenar)[:4]:
                mensaje = cita.explicacion or ''
                if grupo == 'error' and cita.reporte_enviado and not mensaje:
                    mensaje = 'La cita tiene una entrega previa por verificar.'
                muestras.append({'id': cita.pk, 'etapa': ETIQUETAS.get(cita.fase, ''), 'mensaje': mensaje,
                    'proximo': motor.hora_revision(cita) if grupo == 'espera_hora' else cita.reintento if grupo == 'espera_material' else None})
        grupos[grupo] = {'total': conteos.get(grupo, 0), 'citas': muestras}
    conectado = bool(senal and senal.vence and senal.vence > ahora)
    if grupos['en_curso']['total'] and conectado:
        estado = 'procesando'
    elif not modo:
        estado = 'manual'
    elif not conectado:
        estado = 'sin_senal'
    elif senal.token != 'groq_listo':
        estado = 'sin_groq'
    elif pausa_groq:
        estado = 'groq_en_espera'
    else:
        estado = 'esperando'
    return {'estado': estado, 'grupos': grupos, 'groq_reanuda': pausa_groq,
            'senal': senal.vence - motor.VIGENCIA_SENAL if senal and senal.vence else None}


@never_cache
@solo_admin
@require_POST
def simular_cita(request, cita_id):
    etapa = request.POST.get('paso', 'inicio')
    if etapa != 'inicio' and etapa not in dict(pruebas.ETAPAS):
        return JsonResponse({'mensaje': 'Ese paso de prueba no existe.'}, status=400)
    relaciones = {'fuente': 'grabacion_sesion', 'material': 'grabacion_sesion',
                  'escritura': 'nota_clinica', 'ipp': 'evaluacion_servicio'}
    citas = Cita.objects.filter(pk=cita_id)
    if etapa in relaciones:
        citas = citas.select_related(relaciones[etapa])
    cita = citas.first()
    if not cita:
        return JsonResponse({'mensaje': 'La cita ya no está disponible.'}, status=404)
    if not motor.elegible(cita) or not cita.psicologo_id or motor.inicio(cita) > timezone.now():
        return JsonResponse({'mensaje': 'Elige una cita reciente que ya haya empezado.'}, status=409)
    try:
        return JsonResponse(pruebas.ejecutar(request, cita, etapa))
    except pruebas.ERRORES_DE_PRUEBA:
        return JsonResponse({'mensaje': 'La prueba venció o cambió. Inicia una prueba nueva.'}, status=400)
    except Exception as exc:
        referencia = uuid4().hex[:10]
        logging.getLogger(__name__).error('Prueba del orquestador referencia=%s etapa=%s tipo=%s',
                                          referencia, etapa, type(exc).__name__)
        return JsonResponse({'mensaje': f'El servidor tuvo un error en esta etapa. Referencia {referencia}.'}, status=500)


@never_cache
@solo_admin
def datos(request):
    try:
        qs = filtrar(request.GET)
        pagina = Paginator(qs.select_related('paciente','psicologo__usuario').prefetch_related(
            Prefetch('trabajos_proceso', queryset=TrabajoProceso.objects.defer('resultado'))), 24).get_page(request.GET.get('page'))
        ejecuciones = EjecucionProceso.objects.filter(trabajo__cita__in=qs, fin__date=timezone.localdate())
        terminadas = ejecuciones.count()
        exitos = ejecuciones.filter(estado='completado').count()
        medidas = ejecuciones.aggregate(duracion=Avg('duracion_ms'), resolucion=Avg('resolucion_ms'))
        ahora = timezone.now()
        automatico = motor.modo_automatico()
        control = ControlOrquestador.objects.filter(clave='maestro', vence__gt=ahora).exists()
        ultimo_intento = EjecucionProceso.objects.order_by('-pk').values_list('inicio', flat=True).first()
        conteo = qs.annotate(**_evidencia_envios())
        enviada = Q(envio_paciente=True, envio_psicologo=True)
        problema = (Q(estado_visual__in=['bloqueado', 'revision_manual', 'espera_reintento']) |
                    (Q(estado_visual='espera_dependencia') & ~Q(error_proceso__in=['', 'pausa_manual'])))
        estados = conteo.aggregate(enviadas=Count('pk', filter=enviada), problemas=Count('pk', filter=~enviada & problema), total=Count('pk'))
        estados['faltan'] = estados['total'] - estados['enviadas'] - estados['problemas']
        return JsonResponse({'filas':[fila(c) for c in pagina], 'total':pagina.paginator.count, 'pagina':pagina.number,
            'paginas':pagina.paginator.num_pages, 'actualizado':timezone.localtime().isoformat(), 'activo':motor.activo(),
            'capacidad':1, 'ejecucion_activa':control,
            'ultimo_intento':ultimo_intento,
            'modo':'automatico' if automatico else 'manual', 'resumen_citas':estados,
            'actividad_automatica': _actividad_automatica(ahora, automatico),
            'kpi': {'ejecuciones':terminadas, 'exitos':exitos, 'incidencias':terminadas-exitos,
                'tasa':round(100*exitos/terminadas,1) if terminadas else None, **medidas},
            'servicios':list(qs.values('tipo_sesion').annotate(total=Count('pk')).order_by('-total')),
            'organizaciones':list(qs.values('es_tectum','es_beneficios').annotate(total=Count('pk')).order_by('-total')),
            'profesionales':list(qs.filter(modalidad='Presencial').values('psicologo__usuario__first_name','registro_llegada').annotate(total=Count('pk')).order_by('-total')[:20])})
    except (ValueError, TypeError):
        return JsonResponse({'mensaje':'Revise los filtros de fecha e identificador.'},status=400)


@never_cache
@solo_admin
def historial(request, cita_id):
    cita = get_object_or_404(Cita.objects.select_related('paciente', 'psicologo__usuario', 'evaluacion_servicio', 'flujo_manual').prefetch_related(
        'respuestas_formulario_organico', Prefetch('trabajos_proceso', queryset=TrabajoProceso.objects.defer('resultado'))), pk=cita_id)
    eventos = EjecucionProceso.objects.filter(trabajo__cita_id=cita_id).select_related('responsable','trabajo')
    estado = getattr(cita, 'flujo_manual', None)
    reinicio = estado.datos_clinicos.get('reinicio_documental') if estado else None
    if reinicio:
        eventos = eventos.filter(inicio__gte=parse_datetime(reinicio['fecha']))
    eventos = eventos.order_by('-inicio')[:100]
    ipp = {'respondido': bool(_ipp(cita)), 'url': reverse('ipp_cita_paciente', args=[cita.pk]) if motor.elegible(cita) else None}
    return JsonResponse({'fila':fila(cita), 'ipp':ipp, 'eventos':[{'etapa': ETIQUETAS[e.trabajo.etapa], 'estado':LABELS[e.estado], 'error':e.error,
        'inicio':e.inicio.isoformat(), 'duracion_ms':e.duracion_ms,
        'responsable':e.responsable.get_username() if e.responsable else 'Programación automática'} for e in eventos]})


@never_cache
@solo_admin
@require_POST
def ejecutar_cita_real(request, cita_id):
    if not motor.activo():
        return JsonResponse({'mensaje': 'El maestro de HOPE está apagado.'}, status=409)
    alcance = request.POST.get('tipo', 'completo')
    proveedor = request.POST.get('proveedor') or None
    if proveedor not in (None, 'documental', 'groq'):
        return JsonResponse({'mensaje': 'Para citas reales elige procesamiento documental o Groq.'}, status=400)
    if alcance not in ('completo', 'pdf_psicologo'):
        return JsonResponse({'mensaje': 'Alcance de ejecución inválido.'}, status=400)
    cita = Cita.objects.filter(pk=cita_id).first()
    if not cita or not motor.elegible(cita) or not cita.psicologo_id:
        return JsonResponse({'mensaje': 'La cita debe estar confirmada o completada, con psicólogo y sin inasistencia.'}, status=409)
    if motor.inicio(cita) + motor.DURACION_CITA > timezone.now():
        return JsonResponse({'mensaje': 'La cita todavía está dentro de su horario programado.'}, status=409)
    estado = motor.solicitar_documental(cita, request.user, alcance, proveedor=proveedor)
    mensajes = {
        'registrado': (202, 'Cita registrada. El maestro ejecutará las etapas reales.'),
        'entregado': (200, 'Ambas entregas ya están acreditadas.'),
        'en_curso': (200, 'Esta cita ya tiene una etapa en ejecución.'),
        'entrega_incierta': (409, 'Existe un envío anterior sin confirmación. Revisa su estado antes de solicitar otro.'),
        'proveedor_fijado': (409, 'Ya hay una entrega registrada. Continúa con el mismo proveedor para el destinatario pendiente.'),
    }
    codigo, mensaje = mensajes[estado]
    return JsonResponse({'estado': estado, 'mensaje': mensaje}, status=codigo)


@solo_admin
@require_POST
def cambiar_modo(request):
    modo = request.POST.get('modo')
    if modo not in ('manual', 'automatico'):
        return JsonResponse({'mensaje': 'Modo inválido.'}, status=400)
    if not motor.activo():
        return JsonResponse({'mensaje': 'El motor está desactivado.'}, status=409)
    if modo == 'automatico' and not motor.automatico_disponible():
        return JsonResponse({'mensaje': 'El envío clínico automático está desactivado.'}, status=409)
    ControlOrquestador.objects.update_or_create(clave=motor.MODO_AUTOMATICO, defaults={'token': modo})
    return JsonResponse({'modo': modo})


@solo_admin
@require_POST
def solicitar(request, cita_id=None):
    if not motor.activo():
        return JsonResponse({'mensaje':'El motor está desactivado.'}, status=409)
    if cita_id is None:
        if request.POST.get('alcance') != 'filtrado' or request.POST.get('org', '') not in (
                '', 'hope', 'tectum', 'tectum_inhouse', 'tectum_beneficios'):
            return JsonResponse({'mensaje':'Selecciona el conjunto de citas.'}, status=400)
        ahora = timezone.localtime()
        try:
            citas = filtrar(request.POST).filter(Q(fecha__lt=ahora.date()) |
                Q(fecha=ahora.date(), hora__lte=ahora.time())).exclude(
                modalidad='Presencial', registro_llegada='No Vino').exclude(
                estado_visual__in=['completado', 'procesando']).order_by()
            ids = list(citas.values_list('pk', flat=True))
        except (ValueError, TypeError):
            return JsonResponse({'mensaje':'Filtros inválidos.'}, status=400)
        SolicitudLoteSesion.objects.bulk_create(
            [SolicitudLoteSesion(cita_id=pk, responsable=request.user) for pk in ids],
            batch_size=500, ignore_conflicts=True)
        return JsonResponse({'mensaje':f'{len(ids)} citas seleccionadas para el maestro.'}, status=202)
    etapa = request.POST.get('tipo') or 'completo'
    etapa = {'reporte':'pdf_psicologo', 'correo':'correo_psicologo',
             'paciente':'correo_paciente', 'psicologo':'correo_psicologo'}.get(etapa, etapa)
    if request.POST.get('solo_generar') in ('true','True','1'):
        etapa = 'pdf_psicologo'
    if etapa not in ('completo', *motor.ETAPAS):
        return JsonResponse({'mensaje':'Etapa inválida.'},status=400)
    cita = get_object_or_404(Cita, pk=cita_id)
    if not motor.elegible(cita):
        return JsonResponse({'mensaje':'La cita debe estar confirmada o completada y sin inasistencia registrada.'}, status=409)
    if not motor.solicitar(cita, request.user, etapa):
        return JsonResponse({'mensaje':'La cita ya tiene una etapa en ejecución.'}, status=409)
    return JsonResponse({'status':'success', 'mensaje':'Solicitud registrada. El maestro la atenderá en cuanto esté libre.'}, status=202)
