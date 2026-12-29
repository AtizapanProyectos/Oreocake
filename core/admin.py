from django import forms
from django.contrib import admin
from django.utils import timezone
from import_export.admin import ImportExportModelAdmin
from django.db.models import Count, Q
from django.db import transaction
from django.core.exceptions import ValidationError
from . import bloqueos_agenda
from .models import *
from . import admin_donaciones  # Registro de consulta y exportación de donativos.


@admin.register(PlanMensual)
class PlanMensualAdmin(admin.ModelAdmin):
    list_display = ('id', 'paciente', 'tipo_servicio', 'modalidad', 'monto', 'origen', 'estado', 'creado', 'vence')
    list_filter = ('estado', 'origen', 'tipo_servicio', 'modalidad')
    search_fields = ('paciente__username', 'paciente__email', 'referencia')
    readonly_fields = tuple(field.name for field in PlanMensual._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

# =================================================================
# 1. FORMULARIOS (Python lo lee primero y ya sabe qué es)
# =================================================================
class EsquemaHorarioForm(forms.ModelForm):
    DIAS_SEMANA_CHOICES = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'),
        (3, 'Jueves'), (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]
    
    dias_descanso_checkboxes = forms.MultipleChoiceField(
        choices=DIAS_SEMANA_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Días de descanso fijos",
        help_text="Selecciona los días en que el psicólogo NO dará consultas."
    )

    class Meta:
        model = EsquemaHorarioPsicologo
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.dias_descanso:
            self.fields['dias_descanso_checkboxes'].initial = [str(d) for d in self.instance.dias_descanso]

    def save(self, commit=True):
        instance = super().save(commit=False)
        dias_seleccionados = self.cleaned_data.get('dias_descanso_checkboxes', [])
        instance.dias_descanso = [int(d) for d in dias_seleccionados]
        if commit:
            instance.save()
        return instance


# =================================================================
# 2. INLINES (Usan los formularios que ya se cargaron arriba)
# =================================================================
class EsquemaHorarioInline(admin.StackedInline):
    model = EsquemaHorarioPsicologo
    form = EsquemaHorarioForm
    extra = 0
    
    fieldsets = (
        (None, {
            'fields': (('fecha_inicio', 'fecha_fin'), 'activo')
        }),
        ('Jornada y Comida', {
            'fields': (('hora_inicio', 'hora_fin'), ('hora_comida_inicio', 'hora_comida_fin'))
        }),
        ('Descansos', {
            'fields': ('dias_descanso_checkboxes',)
        }),
    )

class DiaLibreInline(admin.TabularInline):
    model = DiaLibrePsicologo
    extra = 0

# 🔥 NUEVO INLINE: Para los días personalizados
class HorarioPersonalizadoDiaInline(admin.TabularInline):
    model = HorarioPersonalizadoDia
    extra = 0
    fields = ('dia_semana', 'hora_inicio', 'hora_fin', 'tipo_sesion')


# =================================================================
# 3. MODEL ADMINS (El registro final del panel)
# =================================================================
@admin.register(PerfilPsicologo)
class PerfilPsicologoAdmin(ImportExportModelAdmin):
    inlines = [EsquemaHorarioInline, DiaLibreInline] 
    list_display = ('usuario', 'cedula_profesional', 'especialidad', 'genero', 'modalidad_atencion', 'esta_activo')
    search_fields = ('usuario__first_name', 'usuario__last_name', 'cedula_profesional')
    list_filter = ('genero', 'modalidad_atencion', 'esta_activo')
    list_per_page = 20

# 🔥 NUEVO ADMIN: Para poder editar los esquemas y meterle las excepciones por día
@admin.register(EsquemaHorarioPsicologo)
class EsquemaHorarioPsicologoAdmin(admin.ModelAdmin):
    form = EsquemaHorarioForm
    inlines = [HorarioPersonalizadoDiaInline]
    list_display = ('psicologo', 'fecha_inicio', 'fecha_fin', 'activo')
    list_filter = ('psicologo', 'activo')
    search_fields = ('psicologo__usuario__first_name', 'psicologo__usuario__last_name')


# =================================================================
# 4. REGISTRO DEL RESTO DE TUS MODELOS
# =================================================================
# Si tenías clases de configuración personalizadas para estos modelos, 
# puedes pegarlas aquí abajo sin problema. Si no, con esto quedan registrados:
@admin.register(UsuarioPerfil)
class UsuarioPerfilAdmin(ImportExportModelAdmin):
    # 🔥 CAMBIO AQUÍ: Cambiamos 'nombre' por 'usuario'
    list_display = ('usuario', 'telefono', 'es_psicologo', 'es_padre')
    
    # 🔥 CAMBIO AQUÍ: También optimizamos la búsqueda para incluir el username
    search_fields = ('usuario__username', 'usuario__email', 'nombre', 'telefono')
    
    list_filter = ('es_psicologo', 'es_padre')

    # 🔥 IMPORTANTE: Añade esto para optimizar el rendimiento. 
    # Sin esto, si tienes 100 usuarios, Django hará 100 consultas extras a la base de datos.
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('usuario')

@admin.register(ContactoVenezuela)
class ContactoVenezuelaAdmin(ImportExportModelAdmin):
    list_display = ('nombre', 'correo', 'celular', 'lugar_vivienda')
    search_fields = ('nombre', 'correo', 'celular')
    list_filter = ('horario_preferencia',)

    
class ReservasInactivasFilter(admin.SimpleListFilter):
    title = 'reservas canceladas sin asignar'
    parameter_name = 'reservas_inactivas'

    def lookups(self, request, model_admin):
        return (('todas', 'Incluir reservas canceladas'), ('solo', 'Solo reservas canceladas'))

    def choices(self, changelist):
        for indice, choice in enumerate(super().choices(changelist)):
            if indice == 0:
                choice['display'] = 'Ocultar reservas canceladas'
            yield choice

    def queryset(self, request, queryset):
        # Mantener visibles citas clínicas y pagos cuyo resultado necesita revisión.
        inactivas = Q(estado='Cancelada', psicologo__isnull=True) & (
            Q(pago_paypal__captura_iniciada=False, pago_paypal__captura__isnull=True) |
            Q(plan_mensual__estado__in=['cancelado', 'expirado'])
        )
        if self.value() == 'todas':
            return queryset
        if self.value() == 'solo':
            return queryset.filter(inactivas)
        # Un filtro explícito de estado debe seguir mostrando todas sus citas.
        if request.GET.get('estado__exact'):
            return queryset
        return queryset.exclude(inactivas)


class CitaDonacionAdminForm(forms.ModelForm):
    class Meta:
        model = Cita
        fields = '__all__'

    def clean(self):
        datos = super().clean()
        if self.instance.pk:
            cargo = MovimientoDonaciones.objects.filter(tipo='cargo', cita_referencia=self.instance.pk).first()
            if not cargo and datos.get('metodo_pago_presencial') == 'donacion':
                raise forms.ValidationError('Agenda los apoyos desde recepción para registrar el descuento del fondo.')
            if cargo:
                if datos.get('metodo_pago_presencial') != 'donacion':
                    raise forms.ValidationError('Conserva el método Donación en esta cita apoyada por el fondo.')
                if hasattr(cargo, 'devolucion') and datos.get('estado') != 'Cancelada':
                    raise forms.ValidationError('El apoyo ya fue devuelto. Agenda una nueva cita para validar saldo y horario.')
        elif datos.get('metodo_pago_presencial') == 'donacion':
            raise forms.ValidationError('Agenda los apoyos desde recepción para registrar el descuento del fondo.')
        return datos


@admin.register(Cita)
class CitaAdmin(admin.ModelAdmin):
    form = CitaDonacionAdminForm
    # 1. Mostramos los campos directamente en vez de evaluar el pesado __str__
    list_display = ('id', 'paciente', 'psicologo', 'fecha', 'hora', 'estado', 'modalidad', 'metodo_pago_presencial')
    
    # 2. 🔥 ESTA ES LA MAGIA: Trae todas las relaciones en 1 sola consulta SQL (Adiós N+1)
    list_select_related = ('paciente', 'psicologo', 'psicologo__usuario')
    
    # 3. Paginación estricta para que no cargue miles de registros de golpe y sature la RAM
    list_per_page = 25
    
    # Extras útiles para que el panel quede funcional
    list_filter = (ReservasInactivasFilter, 'estado', 'modalidad', 'tipo_sesion', 'fecha')
    search_fields = ('paciente__first_name', 'paciente__username', 'psicologo__usuario__first_name')

admin.site.register(HistorialClinico)
admin.site.register(CuestionarioRegistro)
admin.site.register(DiaFestivo)
admin.site.register(Taller)
admin.site.register(InscripcionTaller)
admin.site.register(NotificacionSistema)
admin.site.register(MetricaDiaria)
admin.site.register(EventoAuditoria)
admin.site.register(PreferenciasUsuario)
admin.site.register(MensajeChat)
@admin.register(ArticuloPrensa)
class ArticuloPrensaAdmin(admin.ModelAdmin):
    list_display = ('titulo', 'fecha_publicacion', 'publicado')
    list_filter = ('fecha_publicacion', 'publicado')


@admin.register(MencionMedios)
class MencionMediosAdmin(admin.ModelAdmin):
    list_display = ('titulo', 'medio', 'fecha_publicacion', 'visibilidad')
    list_filter = ('publicado', 'fecha_publicacion')
    search_fields = ('titulo', 'medio')
    prepopulated_fields = {'slug': ('titulo',)}
    actions = ['publicar_menciones']

    @admin.display(description='En la portada')
    def visibilidad(self, mencion):
        if not mencion.publicado:
            return 'Borrador'
        return 'Programada' if mencion.fecha_publicacion > timezone.localdate() else 'Visible'

    @admin.action(description='Marcar las menciones seleccionadas como publicadas', permissions=['change'])
    def publicar_menciones(self, request, queryset):
        cantidad = queryset.filter(publicado=False).update(publicado=True)
        self.message_user(request, f'{cantidad} menciones marcadas como publicadas. Se respeta su fecha de publicación.')


admin.site.register(RegistroTallerPublico)



@admin.register(RespuestaFormularioOrganica)
class RespuestaFormularioOrganicaAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'cita', 'puntaje', 'fecha_respuesta')
    list_filter = ('fecha_respuesta',)
    search_fields = ('paciente__first_name', 'paciente__username', 'paciente__email')
    # 🔥 OPTIMIZADO: Evita el N+1 al cargar la lista
    list_select_related = ('paciente', 'cita') 
    readonly_fields = ('fecha_respuesta',)

@admin.register(ContactoPais)
class ContactoPaisAdmin(ImportExportModelAdmin):
    list_display = ('nombre', 'correo', 'celular', 'country', 'form_type', 'fecha_registro')
    list_filter = ('country', 'form_type', 'fecha_registro')
    search_fields = ('nombre', 'correo', 'celular')
    readonly_fields = ('fecha_registro',)

@admin.register(TratamientoPaciente)
class TratamientoPacienteAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'tipo_servicio', 'psicologo_asignado', 'activo', 'fecha_creacion')
    list_filter = ('tipo_servicio', 'activo', 'fecha_creacion')
    search_fields = ('paciente__first_name', 'paciente__username', 'paciente__email', 'psicologo_asignado__usuario__first_name')
    list_select_related = ('paciente', 'psicologo_asignado', 'psicologo_asignado__usuario')
    list_per_page = 25

@admin.register(EvaluacionSesionPaciente)
class EvaluacionSesionPacienteAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'psicologo', 'tipo_proceso', 'cita', 'ipt', 'promedio_satisfaccion', 'fecha_respuesta')
    list_filter = ('tipo_proceso', 'psicologo', 'fecha_respuesta')
    search_fields = ('paciente__first_name', 'paciente__username', 'paciente__email', 'psicologo__usuario__first_name', 'psicologo__usuario__last_name')
    list_select_related = ('paciente', 'psicologo', 'psicologo__usuario', 'cita', 'tratamiento')
    readonly_fields = ('fecha_respuesta', 'puntaje_bruto_ipp', 'ipt', 'promedio_satisfaccion')
    list_per_page = 25

@admin.register(ReporteClinicoPDF)
class ReporteClinicoPDFAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'tipo_destinatario', 'numero_sesion', 'psicologo', 'correo_enviado', 'fecha_generacion', 'archivo_pdf')
    list_filter = ('tipo_destinatario', 'correo_enviado', 'fecha_generacion', 'psicologo')
    search_fields = ('paciente__first_name', 'paciente__username', 'paciente__email', 'psicologo__usuario__first_name')
    list_select_related = ('paciente', 'psicologo', 'psicologo__usuario', 'cita', 'tratamiento')
    readonly_fields = ('fecha_generacion',)
    list_per_page = 25

@admin.register(ConsentimientoInformado)
class ConsentimientoInformadoAdmin(admin.ModelAdmin):
    list_display = ('paciente', 'nombre_firmante', 'acepta_telepsicologia', 'ip_registro', 'fecha_firma', 'archivo_pdf')
    list_filter = ('acepta_telepsicologia', 'fecha_firma')
    search_fields = ('nombre_firmante', 'paciente__first_name', 'paciente__email', 'ip_registro')
    readonly_fields = ('fecha_firma', 'ip_registro', 'user_agent')
    list_per_page = 25


@admin.register(DocumentoRepositorioClinico)
class DocumentoRepositorioClinicoAdmin(admin.ModelAdmin):
    list_display = ('titulo', 'categoria', 'paciente', 'psicologo', 'es_institucional', 'fecha_documento', 'archivo', 'fecha_creacion')
    list_filter = ('categoria', 'es_institucional', 'fecha_documento', 'psicologo')
    search_fields = ('titulo', 'descripcion', 'contenido_extraido', 'paciente__first_name', 'paciente__last_name', 'paciente__email', 'psicologo__usuario__first_name')
    list_select_related = ('paciente', 'psicologo', 'psicologo__usuario')
    readonly_fields = ('fecha_creacion', 'fecha_actualizacion')
    list_per_page = 25


# ==========================================
# RESPUESTAS DE ENCUESTAS (INSIGHTS)
# ==========================================
@admin.register(EncuestaRespuesta)
class EncuestaRespuestaAdmin(ImportExportModelAdmin):
    list_display = ('id', 'p1_hoy', 'p2_emocion_semana', 'p3_saturacion', 'p4_rebasado_accion', 'p5_dificultad', 'p6_acudir_ayuda', 'fecha_creacion')
    search_fields = ('p1_hoy', 'p2_emocion_semana', 'p4_rebasado_accion', 'p8_freno_ayuda')
    list_filter = ('p1_hoy', 'p2_emocion_semana', 'p3_saturacion', 'p5_dificultad', 'p6_acudir_ayuda', 'fecha_creacion')
    readonly_fields = ('fecha_creacion',)


# ==========================================
# RESPUESTAS ENCUESTA FINAL (NUBE DE PALABRAS)
# ==========================================
@admin.register(EncuestaFinalRespuesta)
class EncuestaFinalRespuestaAdmin(ImportExportModelAdmin):
    list_display = ('id', 'palabra_label', 'palabra_id', 'ip_origen', 'fecha_creacion')
    search_fields = ('palabra_label', 'palabra_id', 'ip_origen')
    list_filter = ('palabra_id', 'fecha_creacion')
    readonly_fields = ('fecha_creacion',)


# ==========================================
# 🔥 NUEVO: REGLAS DE CO-VISIÓN (bloqueo quincenal)
# ==========================================
class BloqueoAgendaForm(forms.ModelForm):
    version_actual = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = BloqueoAgendaPsicologo
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            from .agenda_recepcion import version
            self.fields['version_actual'].initial = version(bloqueos_agenda.ficha(self.instance))

    def clean(self):
        datos = super().clean()
        from .agenda_recepcion import version
        if self.instance.pk and datos.get('version_actual') != version(bloqueos_agenda.ficha(self.instance)):
            raise ValidationError('El bloqueo cambió. Vuelve a abrirlo antes de guardar.')
        if self.instance.grupo and datos.get('psicologo') and datos['psicologo'].pk != self.instance.psicologo_id:
            raise ValidationError('Cambia el psicólogo del conjunto completo desde la agenda de recepción.')
        if datos.get('psicologo') and datos.get('fecha'):
            valores = {f: datos.get(f) for f in ('psicologo','fecha','fecha_fin','dia_completo','hora_inicio','hora_fin','categoria','motivo','activo')}
            candidato = BloqueoAgendaPsicologo(**valores)
            candidato.clean()
            if candidato.activo and candidato.categoria != 'vacaciones' and bloqueos_agenda.conflictos([candidato], solo_futuras=False):
                raise ValidationError('El bloqueo afecta citas o reservas. Reagéndalas primero; las vacaciones sí permiten guardarlas como pendientes.')
        return datos


@admin.register(BloqueoAgendaPsicologo)
class BloqueoAgendaPsicologoAdmin(admin.ModelAdmin):
    form = BloqueoAgendaForm
    list_display = ('psicologo', 'categoria', 'fecha', 'fecha_fin', 'dia_completo', 'hora_inicio', 'hora_fin', 'motivo', 'activo')
    list_filter = ('categoria', 'activo', 'dia_completo', 'fecha', 'psicologo')
    search_fields = ('psicologo__usuario__username', 'psicologo__usuario__email', 'motivo')
    list_select_related = ('psicologo__usuario',)
    readonly_fields = ('grupo',)
    actions = ('desactivar_conjuntos',)
    date_hierarchy = 'fecha'
    autocomplete_fields = ('psicologo',)

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        if request.method != 'POST':
            return super().changeform_view(request, object_id, form_url, extra_context)
        with transaction.atomic():
            ids = set()
            if object_id and str(object_id).isdigit():
                ids.update(BloqueoAgendaPsicologo.objects.filter(pk=object_id).values_list('psicologo_id', flat=True))
            if request.POST.get('psicologo', '').isdigit():
                ids.add(int(request.POST['psicologo']))
            list(PerfilPsicologo.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
            return super().changeform_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        anterior = BloqueoAgendaPsicologo.objects.filter(pk=obj.pk).first() if change else None
        antes = bloqueos_agenda.ficha(anterior) if anterior else None
        super().save_model(request, obj, form, change)
        EventoAuditoria.objects.create(usuario=request.user, accion='agenda.admin_bloqueo', detalles={
            'psicologo_id': obj.psicologo_id, 'bloqueo_id': obj.pk, 'antes': antes,
            'despues': bloqueos_agenda.ficha(obj), 'motivo': obj.motivo})
        if obj.categoria == 'vacaciones' and obj.activo:
            pendientes = bloqueos_agenda.conflictos([obj])
            if pendientes:
                self.message_user(request, f'Vacaciones guardadas. Hay {len(pendientes)} citas o reservas pendientes de resolver desde recepción.', level='WARNING')

    @admin.action(description='Desactivar los periodos y sus conjuntos completos')
    def desactivar_conjuntos(self, request, queryset):
        referencias = list(queryset.values('pk', 'psicologo_id', 'grupo'))
        grupos = {r['grupo'] for r in referencias if r['grupo']}
        with transaction.atomic():
            objetivo = BloqueoAgendaPsicologo.objects.filter(Q(pk__in=[r['pk'] for r in referencias]) | Q(grupo__in=grupos))
            ids = list(objetivo.values_list('psicologo_id', flat=True))
            list(PerfilPsicologo.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
            for bloque in objetivo.select_for_update().order_by('pk'):
                antes = bloqueos_agenda.ficha(bloque)
                bloque.activo = False
                bloque.save(update_fields=['activo'])
                EventoAuditoria.objects.create(usuario=request.user, accion='agenda.admin_desactivar_bloqueo', detalles={
                    'psicologo_id': bloque.psicologo_id, 'bloqueo_id': bloque.pk,
                    'antes': antes, 'despues': bloqueos_agenda.ficha(bloque), 'motivo': 'Desactivación administrativa'})
        self.message_user(request, 'Periodos desactivados; se conserva su historial.')

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReglaCoVision)
class ReglaCoVisionAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'get_dia_semana_display', 'hora_inicio', 'duracion_minutos', 'fecha_ancla', 'cada_n_dias', 'activo')
    list_filter = ('activo', 'dia_semana')
    search_fields = ('nombre',)
    list_editable = ('activo',)


# ==========================================
# BITÁCORA DE ENVÍOS DE REPORTE IPP (SOLO LECTURA)
# ==========================================
@admin.register(LogEnvioReporteIPP)
class LogEnvioReporteIPPAdmin(admin.ModelAdmin):
    list_display = ('id', 'fecha', 'cita', 'tipo_destinatario', 'accion', 'resultado', 'usuario')
    list_filter = ('resultado', 'tipo_destinatario', 'fecha')
    search_fields = ('detalle', 'cita__id', 'cita__paciente__email')
    list_select_related = ('cita', 'usuario')
    readonly_fields = ('cita', 'usuario', 'tipo_destinatario', 'accion', 'resultado', 'detalle', 'fecha')
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Borrado permitido SOLO para superusuarios (cuestionario/perfil asignadopermiso)
        return request.user.is_superuser


# ==========================================
# BITÁCORA DE AUTOMATIZACIÓN DE NOTAS CLÍNICAS (28/10/2026)
# ==========================================
@admin.register(LogAutomatizacionNotas)
class LogAutomatizacionNotasAdmin(admin.ModelAdmin):
    list_display = ('id', 'fecha', 'cita', 'etapa', 'estado', 'servicio', 'organizacion', 'origen', 'intento', 'usuario')
    list_filter = ('etapa', 'estado', 'servicio', 'organizacion', 'origen', 'fecha')
    search_fields = ('detalle', 'error_tecnico', 'cita__id', 'cita__paciente__email')
    list_select_related = ('cita', 'usuario')
    readonly_fields = ('cita', 'usuario', 'etapa', 'estado', 'servicio', 'organizacion', 'origen',
                       'intento', 'detalle', 'error_tecnico', 'stack_trace', 'accion_sugerida',
                       'fuente_datos', 'duracion_ms', 'modelo_ia', 'tokens_prompt', 'tokens_respuesta',
                       'ip', 'fecha')
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Borrado permitido SOLO para superusuarios
        return request.user.is_superuser


# ==========================================
# FLAGS DE TRANSFERENCIA CON COMPROBANTE (3/11/2026)
# ==========================================
@admin.register(ConfigTransferencia)
class ConfigTransferenciaAdmin(admin.ModelAdmin):
    """Singleton del rollout gradual. El staff lo edita aquí sin deploys."""
    list_display = ('activo', 'porcentaje_pacientes', 'fecha_actualizacion')

@admin.register(ComprobanteTransferencia)
class ComprobanteTransferenciaAdmin(admin.ModelAdmin):
    """
    Cola de revisión diferida del payo por transferencia: los comprobantes se
    agendaron automáticamente; el staff marca Verificado / Revisar y, si hay
    un problema, contacta al paciente (la cita NUNCA se cancela automática).
    """
    list_display = ('id', 'fecha_subida', 'cita', 'usuario', 'estado', 'get_paciente_nombre')
    list_filter = ('estado', 'fecha_subida')
    search_fields = ('notas', 'cita__id', 'usuario__username', 'usuario__email')
    list_select_related = ('cita', 'usuario', 'cita__psicologo__usuario')
    list_editable = ('estado',)
    list_per_page = 25
    readonly_fields = ('cita', 'usuario', 'imagen', 'huella_archivo', 'fecha_subida')

    fieldsets = (
        ('Comprobante', {'fields': ('cita', 'usuario', 'imagen', 'fecha_subida', 'huella_archivo')}),
        ('Revisión', {
            'fields': ('estado', 'notas'),
            # Revisión HUMANA e indulgente por diseño: la validez del pago se
            # confirma con el paciente; la cita nunca se cancela automática.
            'description': 'La foto puede ser borrosa, recortada o incluir datos personales: NO se exige re-subida por calidad. Si algo no cuadra (monto, montaje, duplicado), marca "Revisar", deja la nota y CONTACTA al paciente por WhatsApp. La cita sigue viva hasta que se resuelva.',
        }),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('usuario', 'cita')

    def get_paciente_nombre(self, obj):
        if obj.usuario:
            return (obj.usuario.first_name or obj.usuario.username).title()
        return '—'
    get_paciente_nombre.short_description = 'Nombre'

    def has_add_permission(self, request):
        # Los comprobantes SOLO nacen del flujo del paciente
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


# ==========================================
# GRABACIONES DE SESIONES PRESENCIALES (5/11/2026)
# ==========================================
@admin.register(GrabacionSesion)
class GrabacionSesionAdmin(admin.ModelAdmin):
    """Grabaciones presenciales con corrección de texto para superusuarios."""
    list_display = ('id', 'cita', 'fecha_subida', 'duracion_legible', 'formato', 'tamanio_mb', 'psicologo')
    list_filter = ('formato', 'fecha_subida')
    search_fields = ('cita__id', 'cita__paciente__email', 'cita__paciente__first_name')
    list_select_related = ('cita', 'psicologo__usuario')
    readonly_fields = ('cita', 'psicologo', 'descarga_audio', 'formato', 'duracion_segundos',
                       'tamanio_bytes', 'fecha_subida', 'estado', 'intento_iniciado', 'texto_transcripcion')
    def get_fields(self, request, obj=None):
        if not self.has_change_permission(request, obj):
            return self.readonly_fields
        return tuple('transcripcion' if field == 'texto_transcripcion' else field
                     for field in self.readonly_fields)

    def save_model(self, request, obj, form, change):
        if change and 'transcripcion' in form.changed_data:
            obj.asociar_transcripcion(obj.transcripcion)
            obj.save(update_fields=['transcripcion', 'transcripcion_audio', 'transcripcion_fecha'])
        else:
            super().save_model(request, obj, form, change)

    @admin.display(description='Audio')
    def descarga_audio(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html
        if not obj.audio:
            return 'Sin archivo de audio en HOPE Web.'
        return format_html('<a href="{}">Descargar audio</a>', reverse('audio_grabacion_sesion', args=[obj.cita_id]))

    @admin.display(description='Transcripción')
    def texto_transcripcion(self, obj):
        from django.utils.html import format_html

        texto = obj.transcripcion or ''
        if not texto.strip():
            return 'Todavía no hay una transcripción guardada para esta cita.'
        return format_html(
            '<div style="white-space:pre-wrap;overflow-wrap:anywhere;max-width:80ch">{}</div>',
            texto,
        )

    list_per_page = 50

    def tamanio_mb(self, obj):
        try:
            return f"{round(obj.tamanio_bytes / (1024 * 1024), 1)} MB"
        except Exception:
            return '—'
    tamanio_mb.short_description = 'Tamaño'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        # Borrado permitido SOLO para superusuarios
        return request.user.is_active and request.user.is_superuser

@admin.register(PagoCitaPayPal)
class PagoCitaPayPalAdmin(admin.ModelAdmin):
    list_display = ('cita', 'monto', 'orden', 'captura', 'vence', 'captura_iniciada')
    list_filter = ('captura_iniciada',)
    list_select_related = ('cita',)
    search_fields = ('orden', 'captura', '=cita__id')
    readonly_fields = list_display

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
