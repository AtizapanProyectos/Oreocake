from .meet_sesiones import iniciar_meet
from django.urls import include, path
from . import views
from . import agenda_recepcion
from . import pacientes_recepcion
from . import flujo_clinico, centro_operaciones
from . import codigos_qr
from . import planes_mensuales
from . import donaciones, fondo_donaciones
from . import talleres_paypal
from .transcripcion_navegador import notas_desde_texto, transcribir_fragmento
from .transcripcion_audio import transcribir_audio_guardado
from .reportes import reporte_crecimiento_sesiones_view
from .acceso_bienestar_tectum import panel_bienestar_tectum_login, panel_bienestar_tectum_logout
from .panel_bienestar_tectum import (
    panel_bienestar_tectum_view,
    panel_bienestar_tectum_sentimiento_view,
)


urlpatterns = [
    path('api/mobile/v1/', include('core.mobile_api.urls')),
    path('sesiones/<int:cita_id>/iniciar-meet/', iniciar_meet, name='iniciar_meet_sesion'),
    path('recep-59/pacientes/', pacientes_recepcion.panel, name='recepcion_pacientes'),
    path('recep-59/pacientes/datos/', pacientes_recepcion.listado, name='recepcion_pacientes_datos'),
    path('recep-59/pacientes/candidatos/', pacientes_recepcion.candidatos, name='recepcion_pacientes_candidatos'),
    path('recep-59/pacientes/disponibilidad/', pacientes_recepcion.disponibilidad, name='recepcion_pacientes_disponibilidad'),
    path('recep-59/pacientes/<int:pk>/', pacientes_recepcion.detalle, name='recepcion_pacientes_detalle'),
    path('recep-59/agenda/calendario/', agenda_recepcion.calendario, name='recepcion_calendario'),
    path('recep-59/plan/disponibilidad/', agenda_recepcion.autorizado(planes_mensuales.disponibilidad), {'recepcion': True}, name='recepcion_plan_disponibilidad'),
    path('recep-59/plan/reservar/', agenda_recepcion.autorizado(planes_mensuales.reservar), {'recepcion': True}, name='recepcion_plan_reservar'),
    path('recep-59/agenda/', agenda_recepcion.panel, name='recepcion_agenda'),
    path('recep-59/agenda/datos/', agenda_recepcion.datos, name='recepcion_agenda_datos'),
    path('recep-59/agenda/bloqueos/', agenda_recepcion.bloqueos, name='recepcion_agenda_bloqueos'),
    path('recep-59/agenda/bloqueos/previsualizar/', agenda_recepcion.previsualizar_bloqueo, name='recepcion_agenda_previsualizar_bloqueo'),
    path('recep-59/agenda/disponibilidad/', agenda_recepcion.disponibilidad, name='recepcion_agenda_disponibilidad'),
    path('recep-59/agenda/candidatos/', agenda_recepcion.candidatos, name='recepcion_agenda_candidatos'),
    path('recep-59/agenda/ejecutar/', agenda_recepcion.ejecutar, name='recepcion_agenda_ejecutar'),
    path('recep-59/agenda/historial/', agenda_recepcion.historial, name='recepcion_agenda_historial'),
    path('recep-59/agenda/sincronizacion/<int:pk>/', agenda_recepcion.reintentar, name='recepcion_agenda_reintentar'),
    path('panel-admin/api/orquestacion/', centro_operaciones.datos, name='orquestacion_datos'),
    path('panel-admin/api/orquestacion/pruebas/', centro_operaciones.citas_de_prueba, name='orquestacion_citas_prueba'),
    path('panel-admin/api/orquestacion/pruebas/gemini/', centro_operaciones.probar_bitacora_gemini, name='orquestacion_prueba_gemini'),
    path('panel-admin/api/orquestacion/pruebas/<int:cita_id>/', centro_operaciones.simular_cita, name='orquestacion_simular_cita'),
    path('panel-admin/api/orquestacion/ejecutar/<int:cita_id>/', centro_operaciones.ejecutar_cita_real, name='orquestacion_ejecutar_real'),
    path('panel-admin/api/orquestacion/lote/', centro_operaciones.solicitar, name='orquestacion_lote'),
    path('panel-admin/api/orquestacion/modo/', centro_operaciones.cambiar_modo, name='orquestacion_modo'),
    path('panel-admin/api/orquestacion/<int:cita_id>/', centro_operaciones.historial, name='orquestacion_historial'),

    path('api/donaciones/iniciar/', donaciones.iniciar, name='donacion_iniciar'),
    path('api/donaciones/estado/', donaciones.estado, name='donacion_estado'),
    path('api/donaciones/actualizar/', donaciones.actualizar, name='donacion_actualizar'),
    path('api/planes-mensuales/disponibilidad/', planes_mensuales.disponibilidad, name='plan_mensual_disponibilidad'),
    path('api/planes-mensuales/reservar/', planes_mensuales.reservar, name='plan_mensual_reservar'),
    path('api/planes-mensuales/estado/', planes_mensuales.estado, name='plan_mensual_estado'),
    path('api/planes-mensuales/actualizar/', planes_mensuales.actualizar, name='plan_mensual_actualizar'),
    path('api/transcribir-fragmento/<int:cita_id>/', transcribir_fragmento, name='transcribir_fragmento'),
    path('', views.inicio, name='inicio'),
    path('tectum/', views.inicio_tectum, name='inicio_tectum'),
    path('convenio-tectum/', views.inicio_tectum, name='convenio_tectum'),
    path('tectum-beneficios/', views.inicio_tectum_beneficios, name='inicio_tectum_beneficios'),
    path('convenio-beneficios/', views.inicio_tectum_beneficios, name='convenio_beneficios'),
    path('login/', views.modulo_informativo, name='modulo_informativo'),
    path('informativo/', views.modulo_informativo, name='informativo'),
    path('registro-ajax/', views.registrar_usuario, name='registro_usuario'),
    path('activar/<uidb64>/<token>/', views.activar_cuenta, name='activar_cuenta'),
    path('login-ajax/', views.login_usuario, name='login_usuario'),
    path('panel/', views.panel_generico, name='panel_generico'),
    path('panel-tectum/', views.panel_generico, name='panel_tectum'),
    path('panel-beneficios/', views.panel_generico, name='panel_beneficios'),
    path('guardar-cita/', views.guardar_cita_ajax, name='guardar_cita'), # <-- AGREGA ESTA LÍNEA
    path('api/tectum/verificar-correo/', views.enviar_verificacion_tectum, name='enviar_verificacion_tectum'),
    path('tectum/verificar-correo/<str:token>/', views.verificar_correo_tectum, name='verificar_correo_tectum'),
    path('api/paypal/citas/orden/', views.crear_orden_cita_paypal, name='crear_orden_cita_paypal'),
    path('api/paypal/citas/cancelar/', views.cancelar_reserva_paypal, name='cancelar_reserva_paypal'),
    path('api/paypal/citas/captura/', views.capturar_orden_cita_paypal, name='capturar_orden_cita_paypal'),
    path('api/paypal/talleres/<slug:taller>/orden/', talleres_paypal.crear_orden, name='crear_orden_taller_paypal'),
    path('api/paypal/talleres/<slug:taller>/captura/', talleres_paypal.capturar_orden, name='capturar_orden_taller_paypal'),
    path('disponibilidad-por-tipo/', views.obtener_disponibilidad_por_tipo_ajax, name='disponibilidad_por_tipo'), # NUEVO: filtra por individual/pareja/familiar
    path('calcular-precio-sesion/', views.calcular_precio_sesion_ajax, name='calcular_precio_sesion'), # NUEVO: precio en tiempo real
    path('panel-doctor/', views.panel_doctor, name='panel_doctor'),
    path('guardar-historial/', views.guardar_historial_ajax, name='guardar_historial'),
    path('paciente/<int:paciente_id>/', views.detalle_paciente, name='detalle_paciente'),
    path('panel-admin/', views.panel_admin, name='panel_admin'),
    path('panel-admin/donaciones/', fondo_donaciones.panel, name='panel_fondo_donaciones'),
    path('panel-admin/donaciones/exportar/', fondo_donaciones.exportar, name='exportar_fondo_donaciones'),
    path('recep-59/donaciones/saldo/', fondo_donaciones.saldo, name='saldo_fondo_donaciones'),
    path('panel-admin/codigos-qr/', codigos_qr.panel, name='panel_codigos_qr'),
    path('panel-admin/codigos-qr/estadisticas/', codigos_qr.estadisticas, name='estadisticas_codigos_qr'),
    path('panel-admin/codigos-qr/<uuid:codigo>/imagen/', codigos_qr.imagen, name='imagen_codigo_qr'),
    path('panel-admin/codigos-qr/<uuid:codigo>/estado/', codigos_qr.cambiar_estado, name='estado_codigo_qr'),
    path('qr/<uuid:codigo>/', codigos_qr.abrir, name='qr_hope_escaneo'),
    path('qr/<uuid:codigo>/directo/', codigos_qr.abrir, {'directo': True}, name='qr_hope_directo'),
    path('inscribir-taller/', views.inscribir_taller_ajax, name='inscribir_taller'),
    path('enviar-mood/', views.enviar_mood_ajax, name='enviar_mood'),
    path('panel-doctor/', views.panel_doctor, name='panel_doctor'),
    path('guardar-historial/', views.guardar_historial_ajax, name='guardar_historial'),
    path('obtener-expediente/', views.obtener_expediente_ajax, name='obtener_expediente'), # NUEVO
    path('guardar-expediente-global/', views.guardar_expediente_global_ajax, name='guardar_expediente_global'), # NUEVO
    path('procesar-archivo-ia/', views.procesar_archivo_ia, name='procesar_archivo_ia'),
    path('check-meet-notes/<int:cita_id>/', views.check_meet_notes, name='check_meet_notes'),
    path('generar-bitacora-meet-ia/<int:cita_id>/', views.api_generar_bitacora_automatica_meet, name='generar_bitacora_meet_ia'),
    path('admin/procesar-bitacoras-historicas-meet/', views.api_procesar_bitacoras_historicas_meet, name='procesar_bitacoras_historicas_meet'),
    path('admindoc/', views.admindoc_login, name='admindoc_login'),
    path('obtener-bitacora/<int:historial_id>/', views.obtener_bitacora, name='obtener_bitacora'),
    path('generar-sintesis/<int:paciente_id>/', views.generar_sintesis_ajax, name='generar_sintesis'),
    path('logout/', views.logout_usuario, name='logout_usuario'),
    path('solicitar-recuperacion/', views.solicitar_recuperacion, name='solicitar_recuperacion'),
    path('reset/<uidb64>/<token>/', views.resetear_password_form, name='resetear_password_form'),
    path('sesion-individual/', views.sesion_individual, name='sesion_individual'),
    path('sesion-pareja/', views.sesion_pareja, name='sesion_pareja'),
    path('sesion-familia/', views.sesion_familia, name='sesion_familia'),
    path('co-vision/', views.covision, name='covision'),
    path('registro-rapido/', views.registro_rapido_ajax, name='registro_rapido'),
    path('guardar_cita_ajax/', views.guardar_cita_ajax, name='guardar_cita_ajax'),
    path('guardar-expediente-completo/', views.guardar_expediente_completo, name='guardar_expediente_completo'),
    path('api/admin/pacientes/', views.api_pacientes_paginados, name='api_pacientes'),
    path('api/admin/stats/', views.api_stats, name='api_stats'),
    path('api/chat/enviar/', views.enviar_mensaje_chat, name='enviar_mensaje_chat'),
    path('api/chat/historial/<int:usuario_id>/', views.obtener_mensajes_chat, name='obtener_mensajes_chat'),
    path('api/chat/contactos/', views.obtener_contactos_chat, name='obtener_contactos_chat'),
    path('blog/<slug:slug>/', views.detalle_prensa, name='detalle_prensa'),
    path('hope-en-los-medios/<slug:slug>/', views.detalle_mencion_medios, name='detalle_mencion_medios'),
    path('talleres/', views.talleres_view, name='talleres'),
    path('api/registrar-taller/', views.procesar_registro_taller, name='registrar_taller_ajax'),
    path('reagendar-cita/', views.reagendar_cita_ajax, name='reagendar_cita'),
    path('sesion-previa/<int:cita_id>/', views.formulario_previo_meet, name='formulario_previo_meet'),
    path('sesiones/<int:cita_id>/ipp/', views.formulario_previo_meet, {'solo_ipp': True}, name='ipp_cita_paciente'),
    path('grabacion-sesion/<int:cita_id>/', views.grabacion_sesion, name='grabacion_sesion'),
    path('api/guardar-consentimiento/', views.guardar_consentimiento_ajax, name='guardar_consentimiento_ajax'),

#Pruebas y produccion
# Agrega estas líneas dentro de tu `urlpatterns` en urls.py
# (junto a las demás rutas de panel-admin / admin):

    path('panel-admin/agendar-cita/', views.panel_admin_agendar_cita, name='panel_admin_agendar_cita'),
    path('admin/buscar-pacientes/', views.admin_buscar_pacientes_ajax, name='admin_buscar_pacientes'),
    path('admin/disponibilidad-paciente/', views.admin_disponibilidad_ajax, name='admin_disponibilidad_paciente'),
    path('admin/guardar-cita-paciente/', views.admin_guardar_cita_ajax, name='admin_guardar_cita_paciente'),
#Conatcto venezuela
    path('venezuela/', views.formulario_venezuela, name='formulario_venezuela'),
    path('donaciones/', views.donaciones_view, name='donaciones'),
    path('donar/', views.donaciones_view, name='donar'),
    path('donaciones-venezuela/', views.donaciones_venezuela, name='donaciones_venezuela'),

#Contacto colombia
    path('colombia/', views.landing_colombia, name='landing_colombia'),
    path('colombia/formulario/', views.formulario_colombia, name='formulario_colombia'),
    path('citas-hoy/', views.citas_hoy_view, name='citas_hoy'),
    path('api/citas-hoy/', views.api_citas_hoy, name='api_citas_hoy'),


    path('analizar-grafica-ipp/<int:paciente_id>/', views.analizar_grafica_ipp_ajax, name='analizar_grafica_ipp'),
    path('report/', views.renderizar_imagen, name='ver_imagen'),
    path('report2/', views.renderizar_pasciente, name='ver_imagen'),


    path('buscar-mis-pacientes/', views.buscar_mis_pacientes_ajax, name='buscar_mis_pacientes'),
    path('generar-reporte-checkin/', views.generar_reporte_checkin_ajax, name='generar_reporte_checkin'),
    path('generar-reporte-checkin-psicologo/', views.generar_reporte_checkin_psicologo_ajax, name='generar_reporte_checkin_psicologo'),
    path('talleres/mejorando-relacion-hijo-adolescente/', views.taller_detalle_adolescente, name='taller_detalle_adolescente'),
    path('taller/procesar-registro/', views.procesar_registro_taller, name='procesar_registro_taller'),
    path('talleres/pareja/', views.taller_detalle_pareja, name='taller_detalle_pareja'),

    # URLs para el Chat IA de Administración
    path('panel-admin/hope-ai/', views.panel_admin_chat, name='panel_admin_chat'),
    path('api/admin/chat-ai/ask/', views.api_chat_ia_ask, name='api_chat_ia_ask'),

    path('admin/procesar-reportes-citas/', views.procesar_reportes_citas_manual, name='procesar_reportes_citas_manual'),
    path('panel-admin/reporte-crecimiento-sesiones/', reporte_crecimiento_sesiones_view, name='reporte_crecimiento_sesiones'),
    path('panel-admin/reporte-crecimiento-sesiones/exportar/', views.exportar_usuarios_reporte_view, name='exportar_usuarios_reporte'),
    path('panel-admin/reporte-crecimiento-sesiones/api-usuarios/', views.api_usuarios_reporte_view, name='api_usuarios_reporte'),

    # URLs para el Gestor Visual de Reportes Clínicos en PDF
    path('panel-admin/enviar-reporte-cita/', views.panel_gestor_envio_reporte_view, name='gestor_envio_reporte_cita'),
    path('panel-admin/api/info-reporte-cita/<int:cita_id>/', views.api_info_reporte_cita, name='api_info_reporte_cita'),
    path('panel-admin/api/ejecutar-envio-reporte/<int:cita_id>/', views.api_ejecutar_envio_reporte, name='api_ejecutar_envio_reporte'),
    path('panel-admin/descargar-reporte-pdf/<int:cita_id>/<str:tipo>/', views.descargar_reporte_pdf_cita, name='descargar_reporte_pdf_cita'),

    # URLs para el Monitor de Envío de Reportes IPP (solo observación + reenvío manual)
    path('panel-admin/ipp-email-monitor/', views.panel_admin_ipp_email_monitor_view, name='panel_admin_ipp_email_monitor'),
    path('panel-admin/api/reintentar-envio-ipp/<int:cita_id>/', views.api_reintentar_envio_ipp, name='api_reintentar_envio_ipp'),

    # URLs para el Panel de Monitoreo de Automatización de Notas Clínicas (28/10/2026)
    path('panel-admin/automatizacion-notas/', flujo_clinico.panel, name='panel_admin_automatizacion_notas'),
    path('panel-admin/api/reintento-automatizacion/<int:cita_id>/', flujo_clinico.reintento, name='api_reintento_automatizacion'),
    path('panel-admin/api/lote-automatizacion/', flujo_clinico.preparar_lote, name='api_lote_automatizacion'),

    # 🎫 PASE DE ACCESO PRESENCIAL (31/10/2026)
    # Descarga protegida (solo el paciente dueño o admin) del pase en PDF.
    path('panel/pase-admision/<int:cita_id>/', views.descargar_pase_admision, name='descargar_pase_admision'),
    # Verificación pública del QR: recibe SOLO el código aleatorio de la cita,
    # nunca datos personales. La cita real se valida contra la BD.
    path('pase/verificar/<str:codigo>/', views.verificar_pase, name='verificar_pase'),

    # Repositorio Clínico Global para Psicólogos
    path('repositorio-clinico/', views.repositorio_clinico_view, name='repositorio_clinico'),
    path('api/repositorio-clinico/subir/', views.subir_documento_repositorio_ajax, name='subir_documento_repositorio'),
    path('api/repositorio-clinico/consultar/', views.consultar_repositorio_groq_ajax, name='consultar_repositorio_groq'),
    path('api/repositorio-clinico/eliminar/<int:doc_id>/', views.eliminar_documento_repositorio_ajax, name='eliminar_documento_repositorio'),

    # Panel de Sentimientos y Comunidad (Tradicional)
    path('sentimientos/', views.panel_sentimientos_view, name='panel_sentimientos'),
    path('sentimiento/', views.panel_sentimientos_view),

    # Panel Metodológico de Evolución Clínica (Basado en PDF de 13 Diapositivas)
    path('sentimientos-metodologia/', views.panel_sentimientos_metodologia_view, name='panel_sentimientos_metodologia'),
    path('reporte-metodologico/', views.panel_sentimientos_metodologia_view, name='reporte_metodologico'),

    # Rutas para el Cuestionario e Insights en Vivo
    path('encuestas/', views.encuestas_view, name='encuestas'),
    path('encuestas/guardar/', views.guardar_encuesta_ajax, name='guardar_encuesta_ajax'),
    path('insights-encuesta/', views.insights_encuesta_view, name='insights_encuesta'),
    path('api/encuestas/stats/', views.api_encuestas_stats, name='api_encuestas_stats'),
    path('api/encuestas/guardar/', views.guardar_encuesta_ajax, name='api_guardar_encuesta'),

    # Rutas para la Encuesta Final y Nube de Palabras en Vivo
    path('encuesta-final/', views.encuesta_final_view, name='encuesta_final'),
    path('encuesta-final/guardar/', views.guardar_encuesta_final_ajax, name='guardar_encuesta_final_ajax'),
    path('insights-final/', views.insights_final_view, name='insights_final'),
    path('nube-palabras/', views.insights_final_view, name='nube_palabras'),
    path('api/encuesta-final/stats/', views.api_encuesta_final_stats, name='api_encuesta_final_stats'),
    path('api/encuesta-final/guardar/', views.guardar_encuesta_final_ajax, name='api_guardar_encuesta_final'),

    # Landing Page de Redes Sociales y Enlaces Oficiales HOPE
    path('redes-sociales/', views.redes_sociales_view, name='redes_sociales'),
    path('redes/', views.redes_sociales_view, name='redes'),
    path('links/', views.redes_sociales_view, name='links'),

    # Encuesta de Salud Mental TECTUM (In-House)
    path('encuesta-tectum/', views.encuesta_tectum, name='encuesta_tectum'),
    path('encuesta/', views.encuesta_tectum, name='encuesta_tectum_alias'),

    # INTELLIGENCE CENTER (30/10/2026) - Panel de análisis para Dirección
    path('panel-admin/intelligence/', views.panel_admin_intelligence, name='panel_admin_intelligence'),
    path('panel-admin/api/intelligence/kpis/', views.api_intelligence_kpis, name='api_intelligence_kpis'),
    path('panel-admin/api/intelligence/feed/', views.api_intelligence_feed, name='api_intelligence_feed'),
    path('panel-admin/api/intelligence/pacientes/', views.api_intelligence_pacientes, name='api_intelligence_pacientes'),
    path('panel-admin/api/intelligence/psicologos/', views.api_intelligence_psicologos, name='api_intelligence_psicologos'),
    path('panel-admin/api/intelligence/horarios/', views.api_intelligence_horarios, name='api_intelligence_horarios'),
    path('panel-admin/api/intelligence/insights/', views.api_intelligence_insights, name='api_intelligence_insights'),
    path('panel-admin/api/intelligence/exportar/', views.api_intelligence_exportar, name='api_intelligence_exportar'),

    # DISTRIBUCIÓN & SIMULADOR DE REASIGNACIÓN (30/10/2026) - solo análisis
    path('panel-admin/distribucion/', views.panel_admin_distribucion, name='panel_admin_distribucion'),
    path('panel-admin/api/intelligence/distribucion/', views.api_intelligence_distribucion, name='api_intelligence_distribucion'),
    path('panel-admin/api/intelligence/paciente-detalle/', views.api_intelligence_paciente_detalle, name='api_intelligence_paciente_detalle'),
    path('panel-admin/api/intelligence/compatibilidad/', views.api_intelligence_compatibilidad, name='api_intelligence_compatibilidad'),
    path('panel-admin/api/intelligence/sugerencias/', views.api_intelligence_sugerencias, name='api_intelligence_sugerencias'),
    path('panel-admin/api/intelligence/sugerencias-masivas/', views.api_intelligence_sugerencias_masivas, name='api_intelligence_sugerencias_masivas'),
    path('panel-admin/api/intelligence/reasignar/', views.api_intelligence_reasignar, name='api_intelligence_reasignar'),

    # 🪑 RECEPCIÓN HOPE PRESENCIAL (01/11/2026) — solo superusuarios
    # Panel del escritorio de recepción física — URL DISFRAZADA (02/11/2026):
    # corre bajo /recep-59/ (no cuelga de /panel-admin/). Los `name` no cambian,
    # así que reverse() y todos los enlaces internos siguen funcionando.
    # Todas las vistas exigen superusuario (@user_passes_test(es_admin)).
    # El acceso sin sesión redirige a '/' (login_url) — entrada oculta por diseño.
    path('recep-59/', views.panel_recepcion, name='panel_recepcion'),
    path('recep-59/agregar-paciente/', views.recepcion_agregar_paciente, name='recepcion_agregar_paciente'),
    path('recep-59/agendar/', views.recepcion_agendar_cita, name='recepcion_agendar_cita'),
    path('recep-59/paypal/<int:pago_id>/conciliar/', views.recepcion_conciliar_paypal_manual, name='recepcion_conciliar_paypal_manual'),
    path('recep-59/agendar/confirmar/', views.admin_guardar_cita_ajax, {'recepcion': True}, name='recepcion_confirmar_cita'),
    path('recep-59/agendar-online/', views.recepcion_agendar_online, name='recepcion_agendar_online'),
    path('recep-59/agendar-presencial/', views.recepcion_agendar_presencial, name='recepcion_agendar_presencial'),
    path('recep-59/citas/', views.recepcion_citas, name='recepcion_citas'),
    # 🪑 Registro de llegada (Vino/No Vino) — escritura en Cita (POST/CSRF)
    path('recep-59/api/registrar-llegada/', views.api_recepcion_registrar_llegada, name='api_recepcion_registrar_llegada'),

    # 💳 3/11/2026 — Pasarela de pagos en recepción (antes de agendar):
    # comprobante (reutiliza subir_comprobante_transferencia_ajax) · y las
    # dos utilidades de la recepción para vigilar/liberar citas 'Pendiente'.

    # 3/11/2026 — Transferencia con comprobante (reserva automática del wizard HOPE)
    # POST con header X-CSRFToken; controlado por el flag ConfigTransferencia (admin Django)
    path('api/subir-comprobante-transferencia/', views.subir_comprobante_transferencia_ajax, name='subir_comprobante_transferencia'),

    # 🎙 GRABACIONES DE SESIONES PRESENCIALES (5/11/2026) — función experimental
    # e INDEPENDIENTE del IPP. POST con FormData (audio + duracion_segundos) y
    # header X-CSRFToken; el audio queda archivado en `GrabacionSesion`
    # (tabla hija de Citas, solo para citas 'Presencial').
    path('api/estado-grabacion-sesion/<int:cita_id>/', views.estado_grabacion_sesion, name='estado_grabacion_sesion'),
    path('api/notas-texto-grabacion/<int:cita_id>/', notas_desde_texto, name='notas_texto_grabacion'),
    path('api/transcribir-audio-guardado/<int:cita_id>/', transcribir_audio_guardado, name='transcribir_audio_guardado'),
    path('adjunto-historial/<path:nombre>/', views.descargar_adjunto_historial, name='descargar_adjunto_historial'),
    path('transcripcion-historial/<path:nombre>/', views.descargar_transcripcion_historial, name='descargar_transcripcion_historial'),
    path('transcripcion-presencial/<int:cita_id>/', views.descargar_transcripcion_presencial, name='descargar_transcripcion_presencial'),
    path('audio-grabacion-sesion/<int:cita_id>/', views.audio_grabacion_sesion, name='audio_grabacion_sesion'),
    path('api/guardar-grabacion-sesion/<int:cita_id>/', views.api_guardar_grabacion_sesion, name='api_guardar_grabacion_sesion'),

    # Panel TECTUM de bienestar emocional (5/11/2026). Solo superusuario.
    # No modifica vistas existentes: la lectura vive en core/panel_bienestar_tectum.py.
    path('panel-admin/tectum-bienestar/', panel_bienestar_tectum_view, name='panel_bienestar_tectum'),
    path('panel-admin/tectum-bienestar/sentimiento/', panel_bienestar_tectum_sentimiento_view, name='panel_bienestar_tectum_sentimiento'),
    path('panel-admin/tectum-bienestar/login/', panel_bienestar_tectum_login, name='panel_bienestar_tectum_login'),
    path('panel-admin/tectum-bienestar/logout/', panel_bienestar_tectum_logout, name='panel_bienestar_tectum_logout'),
]

