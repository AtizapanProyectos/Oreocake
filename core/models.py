import calendar
from datetime import date, datetime, time, timedelta
from uuid import uuid4

from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils import timezone

from .cifrado_transcripcion import TranscriptTextField
from .almacen_grabaciones import almacen_adjuntos_clinicos, almacen_grabaciones, almacen_transcripciones
from .almacen_reportes import almacen_reportes


class CodigoQRHope(models.Model):
    class Color(models.TextChoices):
        MORADO = 'morado', 'Morado HOPE'
        PETROLEO = 'petroleo', 'Verde petróleo'
        NEGRO = 'negro', 'Negro'

    codigo = models.UUIDField(default=uuid4, unique=True, editable=False)
    nombre = models.CharField(max_length=120)
    destino = models.URLField(max_length=2048)
    color = models.CharField(max_length=12, choices=Color.choices, default=Color.MORADO)
    escaneos = models.PositiveBigIntegerField(default=0)
    visitas_directas = models.PositiveBigIntegerField(default=0)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-creado', '-pk']

    def __str__(self):
        return self.nombre


def _sumar_meses(fecha, meses):
    """Suma 'meses' meses a una fecha, sin depender de librerías externas
    (dateutil). Ajusta automáticamente al último día del mes si hace falta
    (ej. 31 de enero + 1 mes -> 28/29 de febrero)."""
    mes_index = fecha.month - 1 + meses
    anio = fecha.year + mes_index // 12
    mes = mes_index % 12 + 1
    dia = min(fecha.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)

# ==========================================
# 1. PERFIL DEL PSICÓLOGO (DOCTORES)
# ==========================================
class PerfilPsicologo(models.Model):
    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil_psicologo')
    cedula_profesional = models.CharField(max_length=50, unique=True, verbose_name="Cédula Profesional")
    genero = models.CharField(max_length=20, choices=[('Hombre', 'Hombre'), ('Mujer', 'Mujer')], verbose_name="Género", db_index=True)
    especialidad = models.CharField(max_length=150, blank=True, null=True, verbose_name="Especialidad")
    telefono = models.CharField(max_length=20, blank=True, null=True, verbose_name="Número de Teléfono")
    esta_activo = models.BooleanField(default=True, verbose_name="Aceptando nuevos pacientes", db_index=True)
    foto = models.ImageField(upload_to='fotos_doctores/', blank=True, null=True, verbose_name="Foto de Perfil")
    cv_breve = models.TextField(blank=True, null=True, verbose_name="Breve CV o Enfoque Clínico")

    # Modalidades de atención habilitadas por psicólogo
    atiende_individual = models.BooleanField(default=True, verbose_name="Atiende Terapia Individual", db_index=True) # 🔥 OPTIMIZADO
    atiende_pareja = models.BooleanField(default=False, verbose_name="Atiende Terapia de Pareja", db_index=True) # 🔥 OPTIMIZADO
    atiende_familiar = models.BooleanField(default=False, verbose_name="Atiende Terapia Familiar", db_index=True) # 🔥 OPTIMIZADO

    # 🏢 MODALIDAD DE ATENCIÓN (En línea / Presencial / Mixto)
    # El default 'En línea' es compatible con los registros existentes: todos los
    # psicólogos ya capturados conservan exactamente el comportamiento y oferta
    # que tenían antes de la modalidad presencial (ningún dato cambia).
    MODALIDAD_CHOICE = [
        ('En línea', 'En Línea'),
        ('Presencial', 'Presencial'),
        ('Mixto', 'Mixto (Presencial y En Línea)'),
    ]
    modalidad_atencion = models.CharField(
        max_length=20,
        choices=MODALIDAD_CHOICE,
        default='En línea',
        verbose_name="Modalidad de Atención",
        db_index=True,
        help_text="Psicólogos Presencial o Mixto aparecen en las búsquedas de sesiones presenciales. "
                  "Psicólogos En línea solo aparecen en sesiones en línea."
    )

    class Meta:
        indexes = [
            # Filtro combinado crucial para la búsqueda global de disponibilidad por estado, género y modalidad
            models.Index(fields=['esta_activo', 'genero']),
            models.Index(fields=['esta_activo', 'atiende_individual']),
            models.Index(fields=['esta_activo', 'atiende_pareja']),
            models.Index(fields=['esta_activo', 'atiende_familiar']),
        ]

    def __str__(self):
        try:
            # Usamos hasattr para evitar el crash del OneToOneField
            if hasattr(self, 'usuario') and self.usuario:
                nombre = self.usuario.first_name if self.usuario.first_name else self.usuario.username
            else:
                nombre = "Sin Usuario"
        except Exception:
            nombre = f"ID: {self.pk}"
        return f"Psicólogo/a: {nombre} ({self.genero})"

    def esquema_vigente(self, fecha=None):
        """
        Devuelve el EsquemaHorarioPsicologo vigente para este psicólogo en la
        fecha indicada (hoy por defecto), o None si no tiene uno configurado.
        """
        from django.utils import timezone
        fecha = fecha or timezone.localdate()
        
        # Busca si ya precargamos los esquemas (para evitar doble consulta)
        esquemas = getattr(self, '_esquemas_rango', None)
        if esquemas is not None:
            for esquema in esquemas:
                if esquema.fecha_inicio <= fecha <= esquema.fecha_fin:
                    return esquema
            return None
            
        # Si no están precargados, hace la consulta a la base de datos
        return self.esquemas_horarios.filter(
            activo=True, fecha_inicio__lte=fecha, fecha_fin__gte=fecha
        ).order_by('-fecha_inicio').first()


class EsquemaHorarioPsicologo(models.Model):
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.CASCADE, related_name='esquemas_horarios')
    fecha_inicio = models.DateField(default=timezone.localdate, db_index=True)
    fecha_fin = models.DateField(db_index=True)
    
    # Jornada base
    hora_inicio = models.TimeField(verbose_name="Inicio Jornada")
    hora_fin = models.TimeField(verbose_name="Fin Jornada")
    
    # 🔥 HORA DE COMIDA (Opcional pero completamente integrada)
    hora_comida_inicio = models.TimeField(null=True, blank=True, verbose_name="Inicio Comida")
    hora_comida_fin = models.TimeField(null=True, blank=True, verbose_name="Fin Comida")
    
    dias_descanso = models.JSONField(default=list, help_text="Ej: [0, 1] para Lunes y Martes")
    activo = models.BooleanField(default=True, db_index=True)

    class Meta:
        verbose_name = "Esquema de Horario"
        verbose_name_plural = "Esquemas de Horarios"

    def clean(self):
        # Validación extra: Si pones inicio de comida, debes poner fin de comida
        if bool(self.hora_comida_inicio) != bool(self.hora_comida_fin):
            raise ValidationError("Si defines una hora de comida, debes rellenar tanto el inicio como el fin.")
            
        if self.hora_comida_inicio and self.hora_comida_fin:
            if self.hora_comida_inicio >= self.hora_comida_fin:
                raise ValidationError({"hora_comida_fin": "El fin de la comida debe ser posterior al inicio."})
            if self.hora_comida_inicio < self.hora_inicio or self.hora_comida_fin > self.hora_fin:
                raise ValidationError("La hora de comida debe estar dentro del rango de la jornada laboral.")


    def horario_para_dia(self, dia, tipo_sesion="individual"):
        """
        Devuelve una LISTA de bloques (dicts con hora_inicio, hora_fin,
        hora_comida_inicio, hora_comida_fin) válidos para el 'tipo_sesion'
        pedido en el día de semana de 'dia'.

        - Si el día tiene bloques personalizados (HorarioPersonalizadoDia),
        SOLO se devuelven los que coinciden con tipo_sesion. Si ninguno
        coincide, se devuelve lista vacía (ese día no atiende ese tipo).
        - Si el día NO tiene ningún bloque personalizado, se usa la jornada
        normal completa del esquema (comportamiento de siempre, con comida).
        """
        cache = getattr(self, '_dias_personalizados_cache', None)
        if cache is None:
            cache = {}
            for bloque in self.dias_personalizados.all():
                cache.setdefault(bloque.dia_semana, []).append(bloque)
            self._dias_personalizados_cache = cache

        bloques_dia = cache.get(dia.weekday())

        if bloques_dia:
            return [
                {
                    'hora_inicio': b.hora_inicio,
                    'hora_fin': b.hora_fin,
                    'hora_comida_inicio': self.hora_comida_inicio,
                    'hora_comida_fin': self.hora_comida_fin,
                }
                for b in bloques_dia if b.tipo_sesion == tipo_sesion
            ]

        return [{
            'hora_inicio': self.hora_inicio,
            'hora_fin': self.hora_fin,
            'hora_comida_inicio': self.hora_comida_inicio,
            'hora_comida_fin': self.hora_comida_fin,
        }]

class HorarioPersonalizadoDia(models.Model):
    """
    Bloque de horario para UN día de la semana dentro de un EsquemaHorarioPsicologo.
    Un mismo día puede tener VARIOS bloques (no contiguos), cada uno con su
    propio tipo de sesión — así se modela el patrón real del PDF (ej. miércoles
    con tramos de Pareja y de Familiar intercalados).
    Si un día de semana no tiene ningún bloque aquí, se usa la jornada completa
    normal del EsquemaHorarioPsicologo (comportamiento de siempre).
    """
    DIAS_SEMANA = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'),
        (3, 'Jueves'), (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]
    # Mismos choices que Cita.tipo_sesion, para que casen 1 a 1
    TIPO_SESION_CHOICES = [
        ('individual', 'Individual'),
        ('pareja', 'En Pareja'),
        ('familiar', 'Terapia Familiar'),
    ]

    esquema = models.ForeignKey(
        EsquemaHorarioPsicologo, on_delete=models.CASCADE,
        related_name='dias_personalizados'
    )
    dia_semana = models.PositiveSmallIntegerField(
        choices=DIAS_SEMANA, verbose_name="Día de la semana"
    )
    hora_inicio = models.TimeField(verbose_name="Inicio del bloque")
    hora_fin = models.TimeField(verbose_name="Fin del bloque")
    tipo_sesion = models.CharField(
        max_length=20, choices=TIPO_SESION_CHOICES, default='individual',
        verbose_name="Tipo de sesión en este bloque"
    )

    class Meta:
        # 🔥 Ya NO es unique por (esquema, dia_semana) — ahora puede haber
        # varios bloques el mismo día. Sólo evitamos duplicar el mismo
        # bloque exacto dos veces.
        unique_together = ['esquema', 'dia_semana', 'hora_inicio']
        ordering = ['dia_semana', 'hora_inicio']
        verbose_name = "Bloque de horario personalizado"
        verbose_name_plural = "Bloques de horario personalizado"

    def clean(self):
        if self.hora_inicio and self.hora_fin and self.hora_inicio >= self.hora_fin:
            raise ValidationError({'hora_fin': 'Debe ser posterior a la hora de inicio.'})

        # Evita que dos bloques del mismo día se traslapen entre sí
        if self.esquema_id and self.hora_inicio and self.hora_fin:
            hermanos = HorarioPersonalizadoDia.objects.filter(
                esquema_id=self.esquema_id, dia_semana=self.dia_semana
            ).exclude(pk=self.pk)
            for otro in hermanos:
                if self.hora_inicio < otro.hora_fin and otro.hora_inicio < self.hora_fin:
                    raise ValidationError(
                        f"Este bloque se traslapa con otro ya existente "
                        f"({otro.hora_inicio}-{otro.hora_fin}, {otro.get_tipo_sesion_display()})."
                    )

    def __str__(self):
        return f"{self.esquema} - {self.get_dia_semana_display()} {self.hora_inicio}-{self.hora_fin} ({self.get_tipo_sesion_display()})"
# ==========================================
# 2. PERFIL DEL PACIENTE
# ==========================================
class UsuarioPerfil(models.Model):
    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil', null=True, blank=True)
    nombre = models.CharField(max_length=100, db_index=True) # 🔥 OPTIMIZADO: Para búsquedas por nombre en el admin
    es_psicologo = models.BooleanField(default=False, db_index=True) # 🔥 OPTIMIZADO: Filtro frecuente en list_filter
    telefono = models.CharField(max_length=20, blank=True, null=True, db_index=True) # 🔥 OPTIMIZADO: search_fields frecuente
    telefono_emergencia = models.CharField(max_length=20, blank=True, null=True, verbose_name="Teléfono de Emergencia")
    es_padre = models.BooleanField(default=False, verbose_name="¿Es padre/madre de familia?")
    es_tectum = models.BooleanField(default=False, db_index=True, verbose_name="Convenio TECTUM In-House")
    correo_tectum_verificado = models.EmailField(blank=True)
    es_beneficios = models.BooleanField(default=False, db_index=True, verbose_name="Convenio TECTUM Beneficios")  # añadido 28/10/2026 (monitoreo automatización)
    psicologo_asignado = models.ForeignKey(PerfilPsicologo, on_delete=models.SET_NULL, null=True, blank=True, related_name='pacientes_asignados', verbose_name="Psicólogo Asignado")

    historia_clinica = models.TextField(blank=True, null=True, verbose_name="1. Cómo llega el paciente (Historia Clínica)")
    focos_rojos = models.TextField(blank=True, null=True, verbose_name="🚨 Focos Rojos / Alertas")
    recommendaciones_generales = models.TextField(blank=True, null=True, verbose_name="4. Recomendaciones Generales")
    notas_alta = models.TextField(blank=True, null=True, verbose_name="3. Cómo se va (El Alta)")

    def __str__(self):
        return str(self.usuario) if self.usuario else "Usuario sin nombre"

# ==========================================
# 2.1 TRATAMIENTOS Y SERVICIOS POR PACIENTE (MULTISERVICIO)
# ==========================================
class TratamientoPaciente(models.Model):
    TIPO_CHOICES = [
        ('individual', 'Terapia Individual'),
        ('pareja', 'Terapia de Pareja'),
        ('familiar', 'Terapia Familiar'),
    ]
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tratamientos', verbose_name="Paciente")
    tipo_servicio = models.CharField(max_length=20, choices=TIPO_CHOICES, db_index=True, verbose_name="Modalidad de Servicio")
    psicologo_asignado = models.ForeignKey(
        PerfilPsicologo, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tratamientos_asignados', verbose_name="Psicólogo Asignado"
    )

    # Historia clínica y notas clínicas específicas por modalidad de tratamiento
    historia_clinica = models.TextField(blank=True, null=True, verbose_name="1. Cómo llega el paciente (Historia Clínica de esta modalidad)")
    focos_rojos = models.TextField(blank=True, null=True, verbose_name="🚨 Focos Rojos / Alertas")
    recommendaciones_generales = models.TextField(blank=True, null=True, verbose_name="4. Recomendaciones Generales")
    notas_alta = models.TextField(blank=True, null=True, verbose_name="3. Cómo se va (El Alta)")

    activo = models.BooleanField(default=True, db_index=True, verbose_name="Tratamiento Activo")
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['paciente', 'tipo_servicio']
        verbose_name = "Tratamiento por Servicio"
        verbose_name_plural = "Tratamientos por Servicio"
        indexes = [
            models.Index(fields=['paciente', 'tipo_servicio']),
            models.Index(fields=['psicologo_asignado', 'activo']),
        ]

    def __str__(self):
        doc_nombre = "Sin asignar"
        if self.psicologo_asignado and hasattr(self.psicologo_asignado, 'usuario') and self.psicologo_asignado.usuario:
            doc_nombre = self.psicologo_asignado.usuario.first_name or self.psicologo_asignado.usuario.username
        paciente_nombre = self.paciente.first_name or self.paciente.username if self.paciente else "Desconocido"
        return f"{paciente_nombre} - {self.get_tipo_servicio_display()} (Dr(a). {doc_nombre})"

# ==========================================
# 3. CITAS
# ==========================================
class CitaQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if 'estado' in kwargs:
            from .fondo_donaciones import actualizar_estados
            return actualizar_estados(self, kwargs, super().update)
        return super().update(**kwargs)


class Cita(models.Model):
    objects = CitaQuerySet.as_manager()

    def save(self, *args, **kwargs):
        if self.pk and MovimientoDonaciones.objects.filter(cita_referencia=self.pk, tipo='cargo').exists():
            from .fondo_donaciones import guardar_cita
            return guardar_cita(self, super().save, args, kwargs)
        return super().save(*args, **kwargs)

    plan_mensual = models.ForeignKey(
        'PlanMensual', on_delete=models.PROTECT, null=True, blank=True, related_name='citas',
    )
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='citas_como_paciente')
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.CASCADE, related_name='citas_agendadas', null=True)
    fecha = models.DateField(verbose_name='Fecha de la sesión', db_index=True) # 🔥 OPTIMIZADO
    hora = models.TimeField(verbose_name='Hora de la sesión')
    correo_confirmacion_enviado = models.BooleanField(null=True, blank=True)
    reporte_enviado = models.BooleanField(default=False)
    motivo = models.CharField(max_length=150, verbose_name='Motivo de consulta', default='Primera sesión')
    estado_animo = models.CharField(max_length=50, blank=True, null=True, verbose_name='Estado de ánimo')
    estado = models.CharField(max_length=50, default='Confirmada', choices=[
        ('Pendiente', 'Pendiente'), ('Confirmada', 'Confirmada'), ('Completada', 'Completada'), ('Cancelada', 'Cancelada'),
    ], db_index=True) # 🔥 OPTIMIZADO
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    enlace_meet = models.URLField(blank=True, null=True)
    id_evento_google = models.CharField(max_length=200, blank=True, null=True, db_index=True) # 200 * 4 = 800 bytes (¡Seguro!) 🔥 OPTIMIZADO: Búsquedas API Google Calendar
    modalidad = models.CharField(max_length=50, default='En línea', choices=[('En línea', 'En línea'), ('Presencial', 'Presencial')])
    tipo_sesion = models.CharField(max_length=50, default='individual', choices=[
        ('individual', 'Individual'),
        ('pareja', 'En Pareja'),
        ('familiar', 'Terapia Familiar'),
    ])
    integrantes_familia = models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="Número de integrantes (Terapia Familiar)")
    es_tectum = models.BooleanField(default=False, db_index=True, verbose_name="Cita Convenio TECTUM")
    es_beneficios = models.BooleanField(default=False, db_index=True, verbose_name="Cita Convenio TECTUM Beneficios")  # añadido 28/10/2026 (monitoreo automatización)
    # 🎫 Código único de verificación del Pase de Acceso presencial (31/10/2026).
    # Token aleatorio guardado en BD; es lo ÚNICO que viaja dentro del QR, de modo
    # que el código no expone datos personales del paciente. Nullable para no
    # afectar citas históricas (en línea) que no necesitan pase.
    codigo_pase = models.CharField(max_length=64, blank=True, null=True, unique=True, db_index=True, verbose_name="Código de verificación del pase")
    # 🪑 Recepción presencial (01/11/2026): registro de llegada del paciente.
    # La recepción lo marca desde el panel (/recep-59/) o al
    # escanear el QR del pase (verificar_pase siendo superusuario). No altera
    # el campo estado (Confirmada/Completada); es SOLO el estatus de llegada:
    # 'No registrado' aún no pasa por recepción, 'Vino' entrada confirmada,
    # 'No Vino' inasistencia confirmada por recepción.
    registro_llegada = models.CharField(max_length=20, default='No registrado', choices=[
        ('No registrado', 'No registrado'), ('Vino', 'Vino'), ('No Vino', 'No Vino'),
    ], db_index=True, verbose_name="Registro de llegada en recepción")
    fecha_registro_llegada = models.DateTimeField(blank=True, null=True, verbose_name="Fecha en que se registró la llegada")
    class MetodoPagoPresencial(models.TextChoices):
        SITIO_WEB = 'sitio_web', 'Sitio web'
        EFECTIVO = 'efectivo', 'Pago con efectivo'
        CLIP = 'clip_presencial', 'Pago con Clip (presencial)'
        DONACION = 'donacion', 'Donación'

    metodo_pago_presencial = models.CharField(
        max_length=16, choices=MetodoPagoPresencial.choices,
        default=MetodoPagoPresencial.SITIO_WEB,
    )

    class Meta:
        unique_together = [['psicologo', 'fecha', 'hora']]
        indexes = [
            models.Index(fields=['fecha', 'estado']),
            models.Index(fields=['psicologo', 'fecha', 'estado']),
            models.Index(fields=['paciente', 'estado']), # 🔥 OPTIMIZADO: Historial del paciente rápido
            # Intelligence Center (30/10/2026): secuencias por paciente y curva de horarios
            models.Index(fields=['paciente', 'fecha']),
            models.Index(fields=['fecha', 'hora']),
        ]

    def __str__(self):
        try:
            # Verificamos de forma segura que exista el psicólogo y su usuario
            if self.psicologo and hasattr(self.psicologo, 'usuario') and self.psicologo.usuario:
                nombre_psicologo = self.psicologo.usuario.first_name if self.psicologo.usuario.first_name else self.psicologo.usuario.username
            else:
                nombre_psicologo = "Sin asignar"
        except Exception:
            nombre_psicologo = "Sin asignar"
            
        try:
            nombre_paciente = self.paciente.first_name if self.paciente else "Desconocido"
        except Exception:
            nombre_paciente = "Desconocido"
            
        fecha_str = self.fecha.strftime('%d/%m') if self.fecha else "Sin fecha"
        return f"Cita: {nombre_paciente} con {nombre_psicologo} el {fecha_str}"

# ==========================================
# 4. HISTORIAL CLÍNICO
# ==========================================
class LimiteAcceso(models.Model):
    clave = models.CharField(max_length=64, primary_key=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    vence = models.DateTimeField(db_index=True)


class EnlaceIPP(models.Model):
    cita = models.OneToOneField(Cita, on_delete=models.CASCADE, related_name='enlace_ipp')
    identificador = models.UUIDField(default=uuid4, editable=False)
    version_cita = models.CharField(max_length=80)
    navegadores = models.JSONField(default=list)
    reenviado_en = models.DateTimeField(null=True, blank=True)


class HistorialClinico(models.Model):
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='historiales_clinicos')
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.SET_NULL, null=True, related_name='notas_creadas')
    cita = models.OneToOneField(Cita, on_delete=models.SET_NULL, null=True, blank=True, related_name='nota_clinica')
    como_llega = models.TextField(blank=True, null=True, verbose_name="1. ¿Cómo llega el paciente?")
    notas_sesion = models.TextField(verbose_name="2. Notas privadas del desarrollo")
    aprendizaje_paciente = models.TextField(blank=True, null=True, verbose_name="3. ¿Qué te llevas de esta sesión?")
    como_se_va = models.TextField(blank=True, null=True, verbose_name="4. Cierre y Alta de sesión")
    recomendaciones = models.TextField(blank=True, null=True, verbose_name="5. Recomendaciones generales")
    archivo_adjunto = models.FileField(
        upload_to='adjuntos/', storage=almacen_adjuntos_clinicos,
        blank=True, null=True, verbose_name="Documento Escaneado o Foto",
    )
    pendiente_revision_audio = models.BooleanField(default=False)
    transcripcion_meet = models.FileField(
        upload_to='transcripciones/', storage=almacen_transcripciones,
        blank=True, null=True, verbose_name="Transcripción de Meet",
    )
    diagnostico_temporal = models.CharField(max_length=250, blank=True, null=True)
    fecha_registro = models.DateTimeField(auto_now_add=True, db_index=True) # 🔥 OPTIMIZADO: list_filter rápido

    def __str__(self):
        fecha_str = self.fecha_registro.strftime('%d/%m/%Y') if self.fecha_registro else "Borrador"
        try:
            paciente_str = self.paciente.first_name if self.paciente else "Sin paciente"
        except Exception:
            paciente_str = "Sin paciente"
        return f"Sesión de {paciente_str} - {fecha_str}"

# ==========================================
# 5. CUESTIONARIO Y EXTRAS
# ==========================================
class CuestionarioRegistro(models.Model):
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='cuestionarios')
    flujo_elegido = models.CharField(max_length=50, verbose_name="Tipo de Terapia", db_index=True) # 🔥 OPTIMIZADO
    respuestas = models.JSONField(verbose_name="Respuestas", default=dict)
    fecha_completado = models.DateTimeField(auto_now_add=True, db_index=True) # 🔥 OPTIMIZADO

    class Meta:
        indexes = [
            models.Index(fields=['paciente', 'flujo_elegido']),
            models.Index(fields=['paciente', 'fecha_completado']),
        ]

    def __str__(self):
        paciente_str = self.paciente.first_name if self.paciente else "Desconocido"
        return f"Cuestionario: {paciente_str} ({self.flujo_elegido})"

# Retrocompatibilidad transparente: permite que paciente.cuestionario_inicial siga funcionando
if not hasattr(User, 'cuestionario_inicial'):
    def _get_cuestionario_inicial(self):
        return self.cuestionarios.order_by('-fecha_completado').first() if hasattr(self, 'cuestionarios') else None
    User.add_to_class('cuestionario_inicial', property(_get_cuestionario_inicial))

class ConsentimientoInformado(models.Model):
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='consentimientos')
    nombre_firmante = models.CharField(max_length=200, verbose_name="Nombre del firmante")
    acepta_telepsicologia = models.BooleanField(default=True, verbose_name="Acepta telepsicología")
    declaracion_consentimiento = models.BooleanField(default=True, verbose_name="Declaración aceptada")
    firma_base64 = models.TextField(verbose_name="Firma en Base64")
    archivo_pdf = models.FileField(upload_to='consentimientos/', blank=True, null=True, verbose_name="Archivo PDF")
    ip_registro = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP de registro")
    user_agent = models.TextField(blank=True, null=True, verbose_name="Navegador o dispositivo")
    fecha_firma = models.DateTimeField(auto_now_add=True, verbose_name="Fecha y hora de firma", db_index=True)
    version = models.CharField(max_length=20, default="1.0", verbose_name="Versión del documento")

    class Meta:
        verbose_name = "Consentimiento Informado"
        verbose_name_plural = "Consentimientos Informados"
        ordering = ['-fecha_firma']
        indexes = [
            models.Index(fields=['paciente', 'fecha_firma']),
        ]

    def __str__(self):
        nombre = self.nombre_firmante or (self.paciente.first_name if self.paciente else 'Consultante')
        fecha = self.fecha_firma.strftime('%d/%m/%Y %H:%M') if self.fecha_firma else ''
        return f"Consentimiento: {nombre} ({fecha})"

class DiaFestivo(models.Model):
    fecha = models.DateField(unique=True, verbose_name="Día bloqueado")
    motivo = models.CharField(max_length=150, blank=True, null=True)

    def __str__(self):
        fecha_str = self.fecha.strftime('%d/%m/%Y') if self.fecha else "Sin fecha"
        return f"{fecha_str} - {self.motivo}"

# ==========================================
# 6. TALLERES Y GRUPOS
# ==========================================
class Taller(models.Model):
    TIPO_SESION_GRUPAL_HOPE = 'sesion_grupal_hope'
    TIPO_CHOICES = [
        ('padres', 'Taller para Padres de Familia'),
        ('pareja', 'Taller para Parejas'),
        ('grupal', 'Taller Grupal'),
        (TIPO_SESION_GRUPAL_HOPE, 'Sesión grupal HOPE'),
        ('autoestima', 'Taller de Autoestima'),
        ('profesional', 'Eco-visión'),
    ]
    nombre = models.CharField(max_length=200, verbose_name="Nombre del Programa", db_index=True) # 🔥 OPTIMIZADO
    descripcion = models.TextField(verbose_name="Descripción Breve")
    tipo = models.CharField(max_length=50, choices=TIPO_CHOICES, verbose_name="Categoría", db_index=True) # 🔥 OPTIMIZADO
    fecha = models.DateField(verbose_name="Fecha", db_index=True) # 🔥 OPTIMIZADO
    hora = models.TimeField(verbose_name="Hora")
    cupo_maximo = models.PositiveIntegerField(default=20, verbose_name="Cupo Máximo")
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.SET_NULL, null=True, blank=True, related_name='talleres_impartidos')
    enlace_meet = models.URLField(blank=True, null=True, verbose_name="Enlace de Google Meet")
    
    @property
    def cupos_disponibles(self):
        return max(0, self.cupo_maximo - self.inscripciones.count())

    def __str__(self):
        return f"{self.nombre} ({self.get_tipo_display()})"

class InscripcionTaller(models.Model):
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='talleres_inscritos')
    taller = models.ForeignKey(Taller, on_delete=models.CASCADE, related_name='inscripciones')
    fecha_inscripcion = models.DateTimeField(auto_now_add=True, db_index=True) # 🔥 OPTIMIZADO
    
    class Meta:
        unique_together = ('paciente', 'taller')

    def __str__(self):
        try:
            paciente_str = self.paciente.first_name if self.paciente else "Desconocido"
        except Exception:
            paciente_str = "Desconocido"
        try:
            taller_str = self.taller.nombre if self.taller else "Taller vacío"
        except Exception:
            taller_str = "Taller vacío"
        return f"Inscripción: {paciente_str} a {taller_str}"

# ==========================================
# 7. HORARIOS Y DÍAS LIBRES
# ==========================================
class DiaLibrePsicologo(models.Model):
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.CASCADE, related_name='dias_libres')
    fecha = models.DateField(verbose_name="Día libre")
    motivo = models.CharField(max_length=200, blank=True, null=True, verbose_name="Motivo (Opcional)")

    class Meta:
        unique_together = ['psicologo', 'fecha']
        verbose_name = "Día Libre"
        verbose_name_plural = "Días Libres"

    def __str__(self):
        return f"{self.psicologo} - {self.fecha.strftime('%d/%m/%Y')}"

class BloqueoAgendaPsicologo(models.Model):
    psicologo = models.ForeignKey(
        PerfilPsicologo, on_delete=models.CASCADE, related_name='bloqueos_agenda',
    )
    fecha = models.DateField(db_index=True)
    fecha_fin = models.DateField(null=True, blank=True, help_text='Último día incluido; vacío indica una sola fecha.')
    dia_completo = models.BooleanField(default=False)
    categoria = models.CharField(max_length=12, choices=[('bloqueo', 'Bloqueo'), ('vacaciones', 'Vacaciones')], default='bloqueo')
    grupo = models.UUIDField(null=True, blank=True, db_index=True, editable=False)
    hora_inicio = models.TimeField(null=True, blank=True)
    hora_fin = models.TimeField(null=True, blank=True)
    motivo = models.CharField(max_length=150)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ['fecha', 'hora_inicio', 'psicologo_id']
        verbose_name = 'Bloqueo de agenda por psicólogo'
        verbose_name_plural = 'Bloqueos de agenda por psicólogo'
        constraints = [
            models.CheckConstraint(condition=(models.Q(dia_completo=True, hora_inicio__isnull=True, hora_fin__isnull=True) | models.Q(dia_completo=False, hora_inicio__isnull=False, hora_fin__isnull=False, hora_fin__gt=models.F('hora_inicio'))), name='bloqueo_agenda_horas_validas'),
            models.CheckConstraint(condition=models.Q(fecha_fin__isnull=True) | models.Q(fecha_fin__gte=models.F('fecha')), name='bloqueo_agenda_fechas_validas'),
            models.UniqueConstraint(fields=['psicologo', 'fecha', 'hora_inicio', 'hora_fin', 'motivo'], name='bloqueo_agenda_unico'),
        ]

    def clean(self):
        if self.fecha and self.fecha_fin and self.fecha_fin < self.fecha:
            raise ValidationError({'fecha_fin': 'La fecha final no puede ser anterior al inicio.'})
        if self.dia_completo:
            self.hora_inicio = self.hora_fin = None
        elif not self.hora_inicio or not self.hora_fin:
            raise ValidationError('Indica ambas horas o selecciona día completo.')
        elif self.hora_fin <= self.hora_inicio:
            raise ValidationError({'hora_fin': 'El fin debe ser posterior al inicio, dentro del mismo día.'})

    @classmethod
    def en_rango(cls, desde, hasta):
        return cls.objects.filter(fecha__lte=hasta).filter(
            models.Q(fecha_fin__gte=desde) | models.Q(fecha_fin__isnull=True, fecha__gte=desde))

    def ventanas(self, desde, hasta):
        """Intervalos semiabiertos, recortados a la consulta; nunca usa 23:59 como fin."""
        dia = max(self.fecha, desde)
        ultimo = min(self.fecha_fin or self.fecha, hasta)
        while dia <= ultimo:
            inicio = datetime.combine(dia, time.min if self.dia_completo else self.hora_inicio)
            fin = datetime.combine(dia + timedelta(days=1), time.min) if self.dia_completo else datetime.combine(dia, self.hora_fin)
            yield inicio, fin
            dia += timedelta(days=1)

    def solapa(self, fecha, hora):
        inicio = datetime.combine(fecha, hora)
        fin = inicio + timedelta(hours=1)
        return self.activo and any(inicio < b and fin > a for a, b in self.ventanas(fecha, fin.date()))

    def __str__(self):
        fechas = str(self.fecha) + (f'–{self.fecha_fin}' if self.fecha_fin else '')
        horas = 'Día completo' if self.dia_completo else f'{self.hora_inicio:%H:%M}–{self.hora_fin:%H:%M}'
        return f'{self.psicologo} · {fechas} · {horas}'


class ReglaCoVision(models.Model):
    """
    🔥 NUEVO: Regla de bloqueo quincenal para las sesiones de Co-Visión
    (reunión entre psicólogos). Cada regla representa UNA de las dos sesiones
    del ciclo quincenal: martes 8:00 am y miércoles 7:00 pm, con duración de
    hora y media.

    La ocurrencia se calcula desde 'fecha_ancla' avanzando de 'cada_n_dias' en
    'cada_n_dias' días; la fecha resultante se ajusta SIEMPRE al 'dia_semana'
    de la regla (el martes/miércoles de esa semana). Así, aunque el ciclo
    quincenal recorra los días de la semana, las sesiones caen siempre en
    martes y miércoles.
    """
    DIAS_SEMANA = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'),
        (3, 'Jueves'), (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]

    nombre = models.CharField(max_length=100, default='Co-Visión')
    dia_semana = models.PositiveSmallIntegerField(
        choices=DIAS_SEMANA, verbose_name="Día de la semana de la sesión"
    )
    hora_inicio = models.TimeField(verbose_name="Hora de inicio")
    duracion_minutos = models.PositiveSmallIntegerField(
        default=90,
        verbose_name="Duración en minutos",
        help_text="Dura 1.5 horas: se bloquean todos los slots de 1 h que se solapen con la sesión."
    )
    fecha_ancla = models.DateField(
        verbose_name="Fecha ancla",
        help_text="Primera ocurrencia real de esta sesión (ej. martes 27/10/2026 a las 8:00 am)."
    )
    cada_n_dias = models.PositiveSmallIntegerField(
        default=15,
        verbose_name="Repetir cada N días",
        help_text="Ciclo quincenal: 15 días desde la fecha ancla."
    )
    activo = models.BooleanField(default=True, db_index=True)

    class Meta:
        verbose_name = "Regla de Co-Visión"
        verbose_name_plural = "Reglas de Co-Visión"
        ordering = ['dia_semana', 'hora_inicio']

    def __str__(self):
        return (
            f"{self.nombre} · {self.get_dia_semana_display()} "
            f"{self.hora_inicio.strftime('%H:%M')} (cada {self.cada_n_dias} días)"
        )

    def _ajustar_a_dia_semana(self, fecha):
        """
        Retrocede hasta 6 días sobre 'fecha' hasta caer en el día de semana de
        la regla. Con esto el ciclo quincenal (que recorre los días de la
        semana) siempre aterriza en el martes/miércoles correspondiente.
        """
        from datetime import timedelta
        for i in range(7):
            candidata = fecha - timedelta(days=i)
            if candidata.weekday() == self.dia_semana:
                return candidata
        return fecha

    def fecha_ocurrencia(self, numero=0):
        """Fecha de la ocurrencia 'numero' de la regla (0 = la fecha ancla)."""
        from datetime import timedelta
        paso = max(1, self.cada_n_dias)
        return self._ajustar_a_dia_semana(self.fecha_ancla + timedelta(days=paso * numero))

    def slots_bloqueados(self, fecha):
        """
        Lista de horas (datetime.time) de slots de 1 h que esta regla bloquea
        en 'fecha': todas las que se solapen con la sesión de 1.5 h.
        """
        from datetime import datetime, timedelta
        inicio = datetime.combine(fecha, self.hora_inicio)
        fin = inicio + timedelta(minutes=self.duracion_minutos)
        horas = []
        slot = inicio
        while slot < fin:
            horas.append(slot.time())
            slot += timedelta(hours=1)
        return horas


class HorarioFijoPsicologo(models.Model):
    """
    Horario de trabajo de un psicólogo, vigente durante un periodo de tiempo
    (por defecto 3 meses desde que se crea — su "caducidad"). Cuando el
    periodo termina, deja de generar citas disponibles automáticamente hasta
    que se le cargue (o se renueve) un horario nuevo. Los registros viejos
    NO se borran: quedan como historial de horarios pasados.

    Nada aquí se calcula a partir del nombre del psicólogo: las horas de
    inicio/fin/comida y los días de descanso se capturan explícitamente al
    dar de alta el registro (en el admin).
    """
    DIAS_SEMANA = [
        (0, 'Lunes'), (1, 'Martes'), (2, 'Miércoles'),
        (3, 'Jueves'), (4, 'Viernes'), (5, 'Sábado'), (6, 'Domingo'),
    ]

    # 🔥 "Caducidad" del horario: si no se especifica fecha_fin, se calcula
    # automáticamente a partir de fecha_inicio + DURACION_DEFAULT_MESES.
    DURACION_DEFAULT_MESES = 3

    psicologo = models.ForeignKey(
        PerfilPsicologo, on_delete=models.CASCADE, related_name='horarios_fijos',
        verbose_name="Psicólogo/a"
    )

    hora_inicio = models.TimeField(verbose_name="Hora de inicio de jornada", null=True, blank=True)
    hora_fin = models.TimeField(verbose_name="Hora de fin de jornada", null=True, blank=True)
    hora_comida_inicio = models.TimeField(verbose_name="Inicio de comida", null=True, blank=True)
    hora_comida_fin = models.TimeField(verbose_name="Fin de comida", null=True, blank=True)

    # Lista de enteros 0-6 (ver DIAS_SEMANA). JSONField en vez de dos campos
    # fijos para permitir 1, 2 o más días de descanso según cada psicólogo.
    dias_descanso = models.JSONField(
        default=list, verbose_name="Días de descanso fijos",
        help_text="Días de la semana en que el psicólogo NO atiende (ej. Lunes y Martes)."
    )

    fecha_inicio = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Vigente desde")
    fecha_fin = models.DateField(
        blank=True, null=True, db_index=True, verbose_name="Vigente hasta (caducidad)",
        help_text="Si se deja en blanco, se calcula automáticamente a 3 meses de la fecha de inicio."
    )
    activo = models.BooleanField(default=True, db_index=True, verbose_name="Activo")

    class Meta:
        verbose_name = "Horario Fijo"
        verbose_name_plural = "Horarios Fijos"
        ordering = ['-fecha_inicio']
        indexes = [
            models.Index(fields=['psicologo', 'activo', 'fecha_inicio', 'fecha_fin']),
        ]

    def _calcular_fecha_fin_default(self):
        base = self.fecha_inicio or timezone.localdate()
        return _sumar_meses(base, self.DURACION_DEFAULT_MESES)

    def clean(self):
        errores = {}

        if self.hora_inicio and self.hora_fin and self.hora_inicio >= self.hora_fin:
            errores['hora_fin'] = "La hora de fin debe ser posterior a la hora de inicio."

        if self.hora_comida_inicio and self.hora_comida_fin and self.hora_comida_inicio >= self.hora_comida_fin:
            errores['hora_comida_fin'] = "La hora de fin de comida debe ser posterior a la de inicio."

        if not isinstance(self.dias_descanso, list) or not all(
            isinstance(d, int) and 0 <= d <= 6 for d in self.dias_descanso
        ):
            errores['dias_descanso'] = "Debe ser una lista de días 0 (Lunes) a 6 (Domingo)."

        fecha_fin_efectiva = self.fecha_fin or self._calcular_fecha_fin_default()
        if self.fecha_inicio and fecha_fin_efectiva <= self.fecha_inicio:
            errores['fecha_fin'] = "La fecha de fin (caducidad) debe ser posterior a la fecha de inicio."

        # Evita traslapes con otro horario activo del mismo psicólogo.
        if self.psicologo_id and self.fecha_inicio:
            otros = HorarioFijoPsicologo.objects.filter(
                psicologo_id=self.psicologo_id, activo=True
            ).exclude(pk=self.pk)
            for otro in otros:
                otro_fin = otro.fecha_fin or otro._calcular_fecha_fin_default()
                if self.fecha_inicio <= otro_fin and otro.fecha_inicio <= fecha_fin_efectiva:
                    errores['fecha_inicio'] = (
                        f"Se traslapa con un horario ya existente de este psicólogo "
                        f"({otro.fecha_inicio} a {otro_fin})."
                    )
                    break

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        if not self.fecha_inicio:
            self.fecha_inicio = timezone.localdate()
        if not self.fecha_fin:
            self.fecha_fin = self._calcular_fecha_fin_default()
        super().save(*args, **kwargs)

    def esta_vigente(self, fecha=None):
        fecha = fecha or timezone.localdate()
        return bool(self.activo and self.fecha_inicio <= fecha <= (self.fecha_fin or fecha))

    def dias_descanso_display(self):
        nombres = dict(self.DIAS_SEMANA)
        return ", ".join(nombres.get(d, "?") for d in sorted(self.dias_descanso or []))
    dias_descanso_display.short_description = "Días de descanso"

    def __str__(self):
        return f"Horario de {self.psicologo} ({self.fecha_inicio} a {self.fecha_fin})"

# ==========================================
# OTROS MODELOS
# ==========================================
class NotificacionSistema(models.Model):
    TIPO_CHOICES = [('nueva_cita', 'Nueva cita'), ('cancelacion', 'Cita cancelada'), ('foco_rojo', 'Foco rojo'), ('recordatorio', 'Recordatorio')]
    tipo = models.CharField(max_length=50, choices=TIPO_CHOICES, db_index=True) # 🔥 OPTIMIZADO
    titulo = models.CharField(max_length=200)
    mensaje = models.TextField()
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True) # 🔥 OPTIMIZADO: Para ordenar por más reciente
    leida = models.BooleanField(default=False, db_index=True) # 🔥 OPTIMIZADO: Panel de pendientes rápido
    destinatarios = models.ManyToManyField(User, related_name='notificaciones_recibidas', blank=True)

    class Meta:
        ordering = ['-fecha_creacion']
        indexes = [
            models.Index(fields=['leida', 'fecha_creacion']), # 🔥 Combo letal para contadores de no leídas
        ]

    def __str__(self):
        fecha = self.fecha_creacion.strftime('%d/%m %H:%M') if self.fecha_creacion else "Ahora"
        return f"{self.tipo} - {fecha}"

class MetricaDiaria(models.Model):
    fecha = models.DateField(unique=True)
    nuevos_pacientes_semana = models.PositiveIntegerField(default=0)
    citas_completadas_mes = models.PositiveIntegerField(default=0)
    citas_canceladas_mes = models.PositiveIntegerField(default=0)
    talleres_activos = models.PositiveIntegerField(default=0)
    focos_rojos_activos = models.PositiveIntegerField(default=0)
    def __str__(self): return f"Métrica {self.fecha}"

class OperacionAgenda(models.Model):
    clave = models.UUIDField(default=uuid4, unique=True, editable=False)
    usuario = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    accion = models.CharField(max_length=30)
    solicitud = models.JSONField(default=dict)
    resultado = models.JSONField(default=dict)
    creada = models.DateTimeField(auto_now_add=True)


class SincronizacionAgenda(models.Model):
    operacion = models.ForeignKey(OperacionAgenda, on_delete=models.PROTECT, related_name='sincronizaciones')
    cita = models.ForeignKey('Cita', on_delete=models.CASCADE, related_name='sincronizaciones_agenda')
    estado = models.CharField(max_length=20, default='pendiente', db_index=True)
    calendario_listo = models.BooleanField(default=False)
    correo_iniciado = models.BooleanField(default=False)
    intentos = models.PositiveIntegerField(default=0)
    mensaje = models.CharField(max_length=400, blank=True)
    proximo_intento = models.DateTimeField(default=timezone.now)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['operacion', 'cita'], name='agenda_sync_operacion_cita')]


class EventoAuditoria(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    accion = models.CharField(max_length=100, db_index=True) # 🔥 OPTIMIZADO
    detalles = models.JSONField(default=dict)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True) # 🔥 OPTIMIZADO

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            # Intelligence Center (30/10/2026): feed por tipo de evento
            models.Index(fields=['accion', 'timestamp']),
        ]

    def __str__(self): 
        usr = self.usuario.username if self.usuario else "Sistema"
        return f"{self.timestamp} - {usr} - {self.accion}"

class PreferenciasUsuario(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='preferencias_notif')
    notificaciones_activadas = models.BooleanField(default=False, db_index=True) # 🔥 OPTIMIZADO
    ultima_conexion = models.DateTimeField(auto_now=True)
    def __str__(self): return f"{self.user.username} - Notif: {self.notificaciones_activadas}"

class MensajeChat(models.Model):
    remitente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mensajes_enviados')
    destinatario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mensajes_recibidos')
    contenido = models.TextField(verbose_name="Contenido del mensaje")
    fecha_envio = models.DateTimeField(auto_now_add=True, verbose_name="Fecha y hora de envío", db_index=True) # 🔥 OPTIMIZADO
    leido = models.BooleanField(default=False, verbose_name="¿Fue leído?", db_index=True) # 🔥 OPTIMIZADO

    class Meta:
        ordering = ['fecha_envio']
        indexes = [
            models.Index(fields=['remitente', 'destinatario']),
            models.Index(fields=['destinatario', 'leido']), # 🔥 Crucial para cargar alertas de "mensajes nuevos" por usuario
            models.Index(fields=['destinatario', 'fecha_envio']), # 🔥 Para ordenar y recuperar hilos rápido
        ]

    def __str__(self):
        try:
            rem = self.remitente.first_name if self.remitente else "Desconocido"
        except Exception:
            rem = "Desconocido"
        try:
            dest = self.destinatario.first_name if self.destinatario else "Desconocido"
        except Exception:
            dest = "Desconocido"
        estado = "Leído" if self.leido else "No leído"
        return f"De {rem} para {dest} ({estado})"

class ArticuloPrensa(models.Model):
    titulo = models.CharField(max_length=150, verbose_name="Título del Artículo", db_index=True)
    slug = models.SlugField(unique=True, max_length=150)
    resumen = models.TextField()
    contenido = models.TextField()
    imagen = models.ImageField(upload_to='prensa/', blank=True, null=True)
    imagen_url_externa = models.URLField(blank=True, null=True)
    fecha_publicacion = models.DateField(default=timezone.localdate, db_index=True)
    publicado = models.BooleanField(default=True, db_index=True)

    class Meta: 
        ordering = ['-fecha_publicacion', '-pk']
        indexes = [
            models.Index(fields=['publicado', 'fecha_publicacion']),
        ]
        
    def __str__(self): return self.titulo

    # 🔥 AGREGAR ESTO: Método para renderizar la ruta correcta
    def get_imagen(self):
        # 1. Prioriza la imagen subida localmente (tu volumen en Docker)
        if self.imagen:
            return self.imagen.url
        # 2. Si no hay archivo físico, usa la URL externa
        elif self.imagen_url_externa:
            return self.imagen_url_externa
        # 3. Fallback: Si no tiene ninguna, muestra una imagen por defecto para no romper el diseño
        return '/static/img/default-blog.jpg'

class MencionMedios(models.Model):
    titulo = models.CharField('Título', max_length=150)
    slug = models.SlugField(unique=True, max_length=150)
    medio = models.CharField('Nombre del medio', max_length=120)
    resumen = models.TextField()
    contenido = models.TextField(blank=True, help_text='Texto para la página de HOPE. Puede quedar vacío si agregas el enlace original.')
    url_original = models.URLField('Enlace a la publicación original', blank=True)
    imagen = models.ImageField(upload_to='medios_hope/', blank=True)
    imagen_url_externa = models.URLField(blank=True)
    logo_medio = models.ImageField('Logo del medio', upload_to='medios_hope/logos/', blank=True,
                                  help_text='Opcional. Se muestra sobre la imagen de la noticia.')
    fecha_publicacion = models.DateField(default=timezone.localdate)
    publicado = models.BooleanField(default=True, help_text='Desmarca esta casilla para guardar un borrador.')

    class Meta:
        verbose_name = 'mención en medios'
        verbose_name_plural = 'HOPE en los medios'
        ordering = ['-fecha_publicacion', '-pk']
        indexes = [models.Index(fields=['publicado', 'fecha_publicacion'], name='medios_hope_publicacion_idx')]

    def __str__(self):
        return self.titulo

    def get_imagen(self):
        return self.imagen.url if self.imagen else self.imagen_url_externa


class RegistroTallerPublico(models.Model):
    nombre = models.CharField(max_length=100, db_index=True)
    telefono = models.CharField(max_length=20, db_index=True)
    correo = models.EmailField(max_length=120) # 120 * 4 = 480 bytes
    taller_seleccionado = models.CharField(max_length=120) # 120 * 4 = 480 bytes
    fecha_registro = models.DateTimeField(auto_now_add=True, db_index=True)
    
    class Meta:
        unique_together = ['correo', 'taller_seleccionado'] # 👈 Ahora la suma de bytes es totalmente segura
        verbose_name = "Registro de Taller"
        verbose_name_plural = "Registros de Talleres"
        indexes = [
            models.Index(fields=['taller_seleccionado', 'fecha_registro']),
        ]
        
    def __str__(self): return f"{self.nombre} - {self.taller_seleccionado}"


class RespuestaFormularioOrganica(models.Model):
    """
    🔥 NUEVO: Formulario breve ("orgánico") que el paciente debe responder
    ANTES de poder entrar a su sesión de Google Meet.

    Guarda quién respondió, en qué CITA lo respondió (nunca "en general" —
    así nunca hay riesgo de mezclar el formulario de una sesión con el link
    de Meet de otra) y el puntaje calculado a partir de las respuestas.

    La combinación única (paciente, cita) es la pieza clave de seguridridad
    ante concurrencia: aunque el paciente abra dos pestañas o dé doble clic,
    la base de datos jamás permite dos registros para la misma cita, y la
    vista siempre valida `paciente=request.user` + `cita_id`, así que un
    usuario nunca puede ver ni disparar el formulario/enlace de otro.
    """
    paciente = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='respuestas_formulario_organico',
        verbose_name="Paciente"
    )
    cita = models.ForeignKey(
        Cita, on_delete=models.CASCADE, related_name='respuestas_formulario_organico',
        verbose_name="Sesión (Cita)"
    )
    respuestas = models.JSONField(default=dict, verbose_name="Respuestas del formulario")
    puntaje = models.PositiveSmallIntegerField(default=0, verbose_name="Puntaje calculado")
    # NULL distingue los históricos: nunca se completa ni recalcula su contenido.
    version_formulario = models.CharField(max_length=20, null=True, blank=True, editable=False)
    numero_reactivos_ipp = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    fecha_respuesta = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        unique_together = ['paciente', 'cita']
        verbose_name = "Respuesta de Formulario Orgánico"
        verbose_name_plural = "Respuestas de Formulario Orgánico"
        indexes = [
            models.Index(fields=['paciente', 'cita']),
        ]

    def __str__(self):
        try:
            nombre = self.paciente.first_name or self.paciente.username
        except Exception:
            nombre = "Paciente"
        return f"Formulario de {nombre} - Cita #{self.cita_id} (puntaje {self.puntaje})"


# ==========================================
# 2.2 EVALUACIÓN INTEGRAL DE SESIÓN (IPP + SATISFACCIÓN)
# ==========================================
class EvaluacionSesionPaciente(models.Model):
    """
    Evaluación integral de la sesión contestada por el paciente previo a su Meet:
    1. Índice de Progreso Psicológico (IPP - 12 reactivos)
    2. Evaluación del Servicio HOPE (3 preguntas de satisfacción en escala 1-5)

    Queda estrictamente asociada a la Cita correspondiente, al Paciente, al
    Psicólogo que brindó la atención y a la Modalidad/Tratamiento del paciente.
    """
    cita = models.OneToOneField(
        Cita, on_delete=models.CASCADE,
        related_name='evaluacion_servicio',
        verbose_name="Sesión / Cita"
    )
    paciente = models.ForeignKey(
        User, on_delete=models.CASCADE,
        related_name='evaluaciones_sesion',
        verbose_name="Paciente"
    )
    psicologo = models.ForeignKey(
        PerfilPsicologo, on_delete=models.CASCADE,
        related_name='evaluaciones_recibidas',
        verbose_name="Psicólogo que atendió"
    )
    tratamiento = models.ForeignKey(
        TratamientoPaciente, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='evaluaciones_tratamiento',
        verbose_name="Tratamiento del Paciente"
    )
    tipo_proceso = models.CharField(
        max_length=20,
        choices=TratamientoPaciente.TIPO_CHOICES,
        default='individual',
        verbose_name="Modalidad de Servicio / Terapia"
    )

    # --- Bloque 1: Índice de Progreso Psicológico (IPP) ---
    respuestas_ipp = models.JSONField(default=dict, verbose_name="Respuestas del IPP")
    puntaje_bruto_ipp = models.PositiveSmallIntegerField(default=0, verbose_name="Puntaje Bruto IPP (12-60)")
    ipt = models.FloatField(default=0.0, verbose_name="Índice de Progreso Terapéutico IPT (0-100%)")
    version_formulario = models.CharField(max_length=20, null=True, blank=True, editable=False)
    numero_reactivos_ipp = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)

    # --- Bloque 2: Evaluación del Servicio HOPE (Escala 1 al 5) ---
    # 1. En general, ¿qué tan satisfecho(a) estás con la atención que has recibido por parte de tu terapeuta?
    satisfaccion_atencion = models.PositiveSmallIntegerField(
        null=True, blank=True,
        verbose_name="1. Satisfacción con la atención del terapeuta (1-5)"
    )
    # 2. Mi terapeuta me hace sentir escuchado(a), comprendido(a) y tratado(a) con respeto durante las sesiones.
    sentirse_escuchado_respetado = models.PositiveSmallIntegerField(
        null=True, blank=True,
        verbose_name="2. Sentirse escuchado, comprendido y respetado (1-5)"
    )
    # 3. Considero que mi proceso terapéutico me ha ayudado a avanzar hacia los objetivos por los que inicié terapia.
    avance_hacia_objetivos = models.PositiveSmallIntegerField(
        null=True, blank=True,
        verbose_name="3. Avance hacia los objetivos de terapia (1-5)"
    )
    promedio_satisfaccion = models.FloatField(
        null=True, blank=True,
        verbose_name="Promedio de Satisfacción (1-5)"
    )
    comentarios = models.TextField(
        blank=True, null=True,
        verbose_name="Comentarios adicionales del paciente (opcional)"
    )

    fecha_respuesta = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Evaluación de Sesión del Paciente"
        verbose_name_plural = "Evaluaciones de Sesiones de Pacientes"
        ordering = ['-fecha_respuesta']
        indexes = [
            models.Index(fields=['paciente', 'psicologo']),
            models.Index(fields=['tipo_proceso', 'fecha_respuesta']),
        ]

    def __str__(self):
        try:
            nombre = self.paciente.first_name or self.paciente.username
        except Exception:
            nombre = "Paciente"
        satisfaccion = f'{self.promedio_satisfaccion}/5' if self.promedio_satisfaccion is not None else 'Sin evaluación'
        return f"Evaluación de {nombre} - Cita #{self.cita_id} (IPT: {self.ipt}%, Sat: {satisfaccion})"


class ContactoVenezuela(models.Model):
    nombre = models.CharField(max_length=200, verbose_name="Nombre completo")
    correo = models.EmailField(verbose_name="Correo electrónico")
    celular = models.CharField(max_length=50, verbose_name="Número de celular")
    lugar_vivienda = models.CharField(max_length=200, verbose_name="Lugar de vivienda", blank=True, null=True)
    horario_preferencia = models.CharField(max_length=100, verbose_name="Horario de preferencia", blank=True, null=True)
    fecha_registro = models.DateTimeField(default=timezone.now, verbose_name="Fecha de registro")

    def __str__(self):
        return f"{self.nombre} - {self.correo}"

    class Meta:
        verbose_name = "Contacto Venezuela"
        verbose_name_plural = "Contactos Venezuela"
        ordering = ['-fecha_registro']


# ==========================================
# 🌎 MODELO CENTRALIZADO — CONTACTOS POR PAÍS
# ==========================================
# Modelo genérico y reutilizable para las landings de "comunidad" por país
# (Colombia, y cualquier país que se agregue después). ContactoVenezuela se
# deja intacto para no romper nada de lo que ya está en producción, pero
# todo formulario nuevo (Colombia en adelante) debe usar este modelo.
class ContactoPais(models.Model):

    class Pais(models.TextChoices):
        COLOMBIA = 'colombia', 'Colombia'
        VENEZUELA = 'venezuela', 'Venezuela'
        OTRO = 'otro', 'Otro'

    class TipoFormulario(models.TextChoices):
        FAMILIA = 'familia', 'Únete a nuestra familia'
        DONACION = 'donacion', 'Donación'
        CONTACTO = 'contacto', 'Contacto general'

    # Identificador del país de origen del registro.
    country = models.CharField(
        max_length=30,
        choices=Pais.choices,
        verbose_name="País de origen",
        db_index=True,
    )
    # Permite reutilizar el mismo modelo para distintos formularios/flujos
    # dentro de un mismo país (ej. "familia" vs "donación" vs "contacto").
    form_type = models.CharField(
        max_length=30,
        choices=TipoFormulario.choices,
        default=TipoFormulario.FAMILIA,
        verbose_name="Tipo de formulario",
        db_index=True,
    )

    nombre = models.CharField(max_length=200, verbose_name="Nombre completo")
    correo = models.EmailField(verbose_name="Correo electrónico")
    celular = models.CharField(max_length=50, verbose_name="Número de celular")
    lugar_vivienda = models.CharField(max_length=200, verbose_name="Ciudad / lugar de vivienda", blank=True, null=True)
    horario_preferencia = models.CharField(max_length=100, verbose_name="Horario de preferencia", blank=True, null=True)
    mensaje = models.TextField(verbose_name="Mensaje adicional", blank=True, null=True)

    fecha_registro = models.DateTimeField(default=timezone.now, verbose_name="Fecha de registro")

    def __str__(self):
        return f"[{self.get_country_display()}] {self.nombre} - {self.correo}"

    class Meta:
        verbose_name = "Contacto por país"
        verbose_name_plural = "Contactos por país"
        ordering = ['-fecha_registro']

# ==========================================
# 11. REPORTES CLÍNICOS EN PDF (ALMACENAMIENTO Y TRAZABILIDAD)
# ==========================================
class ReporteClinicoPDF(models.Model):
    TIPO_DESTINATARIO = [
        ('paciente', 'Versión Paciente (Check-in / Tareas / Progreso)'),
        ('psicologo', 'Versión Psicólogo (Expediente Clínico / Evolución)'),
    ]

    cita = models.ForeignKey(Cita, on_delete=models.CASCADE, related_name='reportes_pdf', verbose_name="Cita asociada")
    paciente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reportes_clinicos_pdf', verbose_name="Paciente")
    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.CASCADE, related_name='reportes_emitidos_pdf', verbose_name="Psicólogo tratante")
    tratamiento = models.ForeignKey(TratamientoPaciente, on_delete=models.SET_NULL, null=True, blank=True, related_name='reportes_pdf', verbose_name="Tratamiento / Modalidad")

    tipo_destinatario = models.CharField(max_length=20, choices=TIPO_DESTINATARIO, verbose_name="Tipo de Reporte", db_index=True)
    numero_sesion = models.PositiveIntegerField(default=1, verbose_name="Número de sesión")

    archivo_pdf = models.FileField(upload_to='reportes_sesiones/%Y/%m/', storage=almacen_reportes, verbose_name="Archivo PDF generado")
    datos_ia_snapshot = models.JSONField(default=dict, blank=True, verbose_name="Resumen de datos clínicos e IA")

    correo_enviado = models.BooleanField(default=False, verbose_name="¿Enviado por correo?")
    fecha_generacion = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Fecha de generación")

    class Meta:
        verbose_name = "Reporte Clínico en PDF"
        verbose_name_plural = "Reportes Clínicos en PDF"
        ordering = ['-fecha_generacion']
        indexes = [
            models.Index(fields=['paciente', 'tipo_destinatario']),
            models.Index(fields=['cita', 'tipo_destinatario']),
        ]

    def __str__(self):
        paciente_nom = self.paciente.first_name or self.paciente.username if self.paciente else "Sin paciente"
        return f"Reporte {self.tipo_destinatario} - Sesión #{self.numero_sesion} ({paciente_nom})"


# ==========================================
# 12. REPOSITORIO GLOBAL CLÍNICO (DOCUMENTOS Y EXPEDIENTES)
# ==========================================
class DocumentoRepositorioClinico(models.Model):
    CATEGORIAS_CHOICES = [
        ('consentimiento', 'Consentimiento informado'),
        ('pruebas_psicometricas', 'Pruebas psicométricas aplicadas'),
        ('ejercicios_sesion', 'Ejercicios realizados en sesiones'),
        ('tareas_consultante', 'Tareas entregadas por los consultantes'),
        ('notas_clinicas', 'Notas clínicas importantes del consultante'),
        ('procesos_procedimientos', 'Llenado de procesos y procedimientos (cuando aplique)'),
        ('otros', 'Otros'),
    ]

    psicologo = models.ForeignKey(PerfilPsicologo, on_delete=models.SET_NULL, null=True, blank=True, related_name='documentos_repositorio', verbose_name="Psicólogo Responsable")
    paciente = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='documentos_clinicos_repositorio', verbose_name="Consultante Asociado")
    categoria = models.CharField(max_length=50, choices=CATEGORIAS_CHOICES, db_index=True, verbose_name="Categoría del Documento")
    titulo = models.CharField(max_length=255, verbose_name="Título del Documento o Nota")
    descripcion = models.TextField(blank=True, null=True, verbose_name="Descripción u Observaciones Clínicas")
    archivo = models.FileField(upload_to='repositorio_clinico/%Y/%m/', blank=True, null=True, verbose_name="Archivo Adjunto")
    contenido_extraido = models.TextField(blank=True, null=True, verbose_name="Texto Extraído para Búsqueda")
    fecha_documento = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Fecha del Documento")
    es_institucional = models.BooleanField(default=False, db_index=True, verbose_name="¿Es formato/proceso institucional general?")
    
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Fecha de Carga")
    fecha_actualizacion = models.DateTimeField(auto_now=True, verbose_name="Última Actualización")

    class Meta:
        verbose_name = "Documento del Repositorio Clínico"
        verbose_name_plural = "Documentos del Repositorio Clínico"
        ordering = ['-fecha_documento', '-fecha_creacion']
        indexes = [
            models.Index(fields=['categoria', 'fecha_documento']),
            models.Index(fields=['paciente', 'categoria']),
            models.Index(fields=['psicologo', 'categoria']),
        ]

    def __str__(self):
        destinatario = f"Consultante: {self.paciente.first_name} {self.paciente.last_name}".strip() if self.paciente else "Institucional"
        return f"[{self.get_categoria_display()}] {self.titulo} - {destinatario}"

    @property
    def extension_archivo(self):
        if self.archivo and '.' in self.archivo.name:
            return self.archivo.name.rsplit('.', 1)[-1].lower()
        return ''

    @property
    def tamano_archivo_mb(self):
        if self.archivo:
            try:
                return round(self.archivo.size / (1024 * 1024), 2)
            except Exception:
                return None
        return None


# ==========================================
# ENCUESTAS EN VIVO (INSIGHTS)
# ==========================================
class EncuestaRespuesta(models.Model):
    fecha_creacion = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de respuesta")
    
    # P1: Cómo te sientes HOY en una palabra
    p1_hoy = models.CharField(max_length=80, verbose_name="1. Cómo te sientes hoy")
    
    # P2: Emoción con más fuerza en la última semana
    p2_emocion_semana = models.CharField(max_length=100, verbose_name="2. Emoción última semana")
    p2_otra = models.CharField(max_length=150, blank=True, null=True, verbose_name="2. Otra emoción")
    
    # P3: Nivel de saturación (0 al 10)
    p3_saturacion = models.IntegerField(verbose_name="3. Nivel de saturación (0-10)")
    
    # P4: Qué haces primero al sentirte rebasado/a
    p4_rebasado_accion = models.CharField(max_length=100, verbose_name="4. Acción al sentirse rebasado/a")
    p4_otra = models.CharField(max_length=150, blank=True, null=True, verbose_name="4. Otra acción")
    
    # P5: Dificultad para dormir, concentrarse o disfrutar
    p5_dificultad = models.CharField(max_length=100, verbose_name="5. Dificultad dormir/concentrarse/disfrutar")
    
    # P6: Si supieras con quién acudir por ayuda emocional
    p6_acudir_ayuda = models.CharField(max_length=100, verbose_name="6. Sabrías con quién acudir")
    
    # P7: Uso de IA, redes o internet para entenderse/diagnosticarse
    p7_uso_ia_redes = models.CharField(max_length=100, verbose_name="7. Uso de IA / internet para entenderse")
    
    # P8: Qué frena más para pedir ayuda profesional
    p8_freno_ayuda = models.CharField(max_length=100, verbose_name="8. Freno para pedir ayuda profesional")
    p8_otra = models.CharField(max_length=150, blank=True, null=True, verbose_name="8. Otro freno")

    ip_origen = models.GenericIPAddressField(blank=True, null=True, verbose_name="IP del votante")

    class Meta:
        verbose_name = "Respuesta de Encuesta"
        verbose_name_plural = "Respuestas de Encuestas"
        ordering = ['-fecha_creacion']

    def __str__(self):
        return f"Encuesta #{self.id} ({self.p1_hoy}) - {self.fecha_creacion.strftime('%d/%m/%Y %H:%M')}"

    def to_dict(self):
        q2_val = self.p2_otra.strip() if (self.p2_emocion_semana == 'Otra' and self.p2_otra) else self.p2_emocion_semana
        q4_val = self.p4_otra.strip() if (self.p4_rebasado_accion == 'Otra' and self.p4_otra) else self.p4_rebasado_accion
        q8_val = self.p8_otra.strip() if (self.p8_freno_ayuda == 'Otra' and self.p8_otra) else self.p8_freno_ayuda
        return {
            'id': self.id,
            'ts': int(self.fecha_creacion.timestamp() * 1000) if self.fecha_creacion else 0,
            'fecha': self.fecha_creacion.strftime('%d/%m/%Y %H:%M') if self.fecha_creacion else '',
            'answers': {
                'q1': self.p1_hoy,
                'q2': q2_val,
                'q3': self.p3_saturacion,
                'q4': q4_val,
                'q5': self.p5_dificultad,
                'q6': self.p6_acudir_ayuda,
                'q7': self.p7_uso_ia_redes,
                'q8': q8_val,
            }
        }


# ==========================================
# ENCUESTA FINAL - NUBE DE PALABRAS EN VIVO
# ==========================================
class EncuestaFinalRespuesta(models.Model):
    fecha_creacion = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de respuesta")
    palabra_id = models.CharField(max_length=50, verbose_name="ID de la acción/palabra")
    palabra_label = models.CharField(max_length=150, verbose_name="Acción concreta elegida")
    ip_origen = models.GenericIPAddressField(blank=True, null=True, verbose_name="IP del votante")

    class Meta:
        verbose_name = "Respuesta Encuesta Final (Nube de Palabras)"
        verbose_name_plural = "Respuestas Encuesta Final (Nube de Palabras)"
        ordering = ['-fecha_creacion']

    def __str__(self):
        return f"Acción: {self.palabra_label} ({self.fecha_creacion.strftime('%d/%m/%Y %H:%M')})"

    def to_dict(self):
        return {
            'id': self.id,
            'word_id': self.palabra_id,
            'label': self.palabra_label,
            'ts': int(self.fecha_creacion.timestamp() * 1000) if self.fecha_creacion else 0,
            'fecha': self.fecha_creacion.strftime('%d/%m/%Y %H:%M') if self.fecha_creacion else '',
        }


# ==========================================
# ENCUESTA CLÍNICA DE SALUD GENERAL TECTUM (GHQ-30)
# ==========================================
class EncuestaTectum(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='encuestas_tectum', verbose_name="Usuario registrado (opcional)")
    nombre = models.CharField(max_length=200, verbose_name="Nombre completo del colaborador")
    correo = models.EmailField(verbose_name="Correo electrónico")
    empresa = models.CharField(max_length=150, default="TECTUM In-House", verbose_name="Empresa")
    area_departamento = models.CharField(max_length=150, blank=True, null=True, verbose_name="Área o Departamento")
    puesto = models.CharField(max_length=150, blank=True, null=True, verbose_name="Puesto")
    
    # Respuestas de las 30 preguntas estructuradas en formato JSON
    respuestas = models.JSONField(default=dict, verbose_name="Respuestas del cuestionario (30 preguntas)")
    
    # Evaluación y métricas de salud general (GHQ-30)
    puntuacion_total = models.IntegerField(default=0, verbose_name="Puntuación total (GHQ)")
    nivel_riesgo = models.CharField(max_length=50, default="Normal / Favorable", verbose_name="Nivel de riesgo detectado")
    alerta_critica = models.BooleanField(default=False, verbose_name="Alerta crítica (ideación/riesgo)")
    
    ip_origen = models.GenericIPAddressField(blank=True, null=True, verbose_name="IP de origen")
    fecha_creacion = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de realización")

    class Meta:
        verbose_name = "Encuesta de Salud Mental TECTUM"
        verbose_name_plural = "Encuestas de Salud Mental TECTUM"
        ordering = ['-fecha_creacion']

    def __str__(self):
        return f"Encuesta TECTUM #{self.id} - {self.nombre} ({self.nivel_riesgo}) - {self.fecha_creacion.strftime('%d/%m/%Y')}"


# ==========================================
# BITÁCORA DE ENVÍOS DE REPORTE IPP (MONITOREO ADMIN)
# Módulo exclusivamente de observación, auditoría y reenvío manual.
# NO modifica la lógica del pipeline de reportes (_procesar_reporte_de_una_cita_detallado):
# solo anota intentos de envío para trazabilidad.
# ==========================================
class LogEnvioReporteIPP(models.Model):
    """Bitácora de intentos de envío del reporte IPP por sesión.

    Cada fila corresponde a un intento (o evento relevante) del despacho
    del correo con PDF adjunto a un destinatario (paciente o psicólogo)
    para una Cita. La evidencia de éxito verificable vive siempre en
    ReporteClinicoPDF.correo_enviado, no en esta tabla.
    """

    TIPO_DESTINATARIO_CHOICES = [
        ('paciente', 'Paciente (Check-In)'),
        ('psicologo', 'Psicólogo (Clínico / Evolución)'),
        ('general', 'General de la sesión (ambos destinatarios)'),
    ]
    RESULTADO_CHOICES = [
        ('Exitoso', 'Exitoso'),
        ('Error', 'Error'),
        ('Advertencia', 'Advertencia'),
        ('Omitido', 'Omitido'),
    ]

    cita = models.ForeignKey(
        'Cita',
        on_delete=models.CASCADE,
        related_name='logs_envio_ipp',
        verbose_name="Sesión (Cita)",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='acciones_envio_ipp',
        verbose_name="Usuario que ejecutó la acción",
    )
    tipo_destinatario = models.CharField(
        max_length=20,
        choices=TIPO_DESTINATARIO_CHOICES,
        default='general',
        verbose_name="Destinatario",
    )
    accion = models.CharField(max_length=100, verbose_name="Acción realizada")
    resultado = models.CharField(max_length=50, choices=RESULTADO_CHOICES, default='Exitoso', verbose_name="Resultado")
    detalle = models.TextField(blank=True, null=True, verbose_name="Detalle técnico")
    fecha = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Fecha/Hora del intento")

    class Meta:
        verbose_name = "Log de Envío de Reporte IPP"
        verbose_name_plural = "Logs de Envío de Reporte IPP"
        ordering = ['-fecha']
        indexes = [
            models.Index(fields=['cita', 'fecha']),
            models.Index(fields=['resultado', 'fecha']),
        ]

    def __str__(self):
        return f"[{self.fecha.strftime('%d/%m/%Y %H:%M')}] Cita #{self.cita_id} · {self.accion} · {self.resultado}"


class TrabajoProceso(models.Model):
    cita = models.ForeignKey(Cita, on_delete=models.CASCADE, related_name='trabajos_proceso')
    etapa = models.CharField(max_length=30)
    version = models.PositiveIntegerField(default=1)
    estado = models.CharField(max_length=24, default='pendiente', db_index=True)
    intentos = models.PositiveIntegerField(default=0)
    proximo_intento = models.DateTimeField(default=timezone.now, db_index=True)
    token = models.CharField(max_length=36, blank=True)
    vence = models.DateTimeField(null=True, blank=True)
    manual = models.BooleanField(default=False)
    habilitado = models.BooleanField(default=True)
    responsable = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    resultado = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=80, blank=True)
    mensaje = models.CharField(max_length=400, blank=True)
    incidencia_desde = models.DateTimeField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['cita', 'etapa', 'version'], name='proceso_etapa_version_unica')]
        indexes = [models.Index(fields=['estado', 'proximo_intento'], name='proceso_pendientes_idx')]


class EjecucionProceso(models.Model):
    trabajo = models.ForeignKey(TrabajoProceso, on_delete=models.CASCADE, related_name='ejecuciones')
    token = models.CharField(max_length=36, unique=True)
    inicio = models.DateTimeField(default=timezone.now)
    fin = models.DateTimeField(null=True, blank=True)
    duracion_ms = models.PositiveIntegerField(null=True, blank=True)
    resolucion_ms = models.PositiveBigIntegerField(null=True, blank=True)
    estado = models.CharField(max_length=24, default='procesando')
    error = models.CharField(max_length=80, blank=True)
    responsable = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)


class ControlOrquestador(models.Model):
    clave = models.CharField(max_length=40, primary_key=True)
    token = models.CharField(max_length=36, blank=True)
    vence = models.DateTimeField(null=True, blank=True)


class ArchivoProceso(models.Model):
    """PDF privado compartido entre web y cron; nunca expuesto por MEDIA_URL."""
    nombre = models.CharField(max_length=200, unique=True)
    contenido = models.BinaryField()
    creado = models.DateTimeField(auto_now_add=True)


class EstadoFlujoSesion(models.Model):
    """Resultados intermedios privados del panel manual; nunca se publican al paciente."""

    cita = models.OneToOneField(Cita, on_delete=models.CASCADE, related_name='flujo_manual')
    adjuntos = models.JSONField(default=list, blank=True)
    texto_notas = models.TextField(blank=True)
    datos_clinicos = models.JSONField(default=dict, blank=True)
    fuente = models.CharField(max_length=30, blank=True)
    fechas = models.JSONField(default=dict, blank=True)
    actualizado = models.DateTimeField(auto_now=True)


class LogAutomatizacionNotas(models.Model):
    """Bitácora detallada del flujo automático de notas clínicas (28/10/2026).

    Registra, por Cita, cada paso de la automatización de notas clínicas:
    lectura de notas/transcripciones de Google Meet, procesamiento Groq,
    escritura del HistorialClinico, generación de reportes y envío de correos.
    Solo observación y diagnósticos: NO reemplaza la evidencia de éxito
    (HistorialClinico.notas_sesion, ReporteClinicoPDF.correo_enviado).
    """

    ETAPA_CHOICES = [
        ('meet', 'Verificación de Google Meet'),
        ('lectura', 'Lectura de notas (Google Meet)'),
        ('ia', 'Procesamiento IA (Groq)'),
        ('escritura', 'Escritura de nota clínica'),
        ('ipp', 'Verificación del IPP de la sesión'),
        ('reporte', 'Generación de reporte'),
        ('correo', 'Envío de correo'),
        ('completo', 'Sincronización completa'),
    ]
    ESTADO_CHOICES = [
        ('pendiente', 'Pendiente'),
        ('en_proceso', 'En proceso'),
        ('exitoso', 'Exitoso'),
        ('error', 'Error'),
        ('reintentando', 'Reintentando'),
        ('ignorado', 'Ignorado'),
        ('conflicto', 'Conflicto detectado'),
        ('sin_permisos', 'Permisos insuficientes'),
    ]
    SERVICIO_CHOICES = [
        ('google_meet', 'Google Meet / Calendar'),
        ('groq', 'Groq (IA)'),
        ('base_datos', 'Base de datos'),
        ('smtp', 'SMTP (correo)'),
        ('pipeline', 'Pipeline de reportes'),
        ('sistema', 'Sistema interno'),
    ]
    ORG_CHOICES = [
        ('hope', 'HOPE'),
        ('tectum_inhouse', 'TECTUM In-House'),
        ('tectum_beneficios', 'TECTUM Beneficios'),
    ]
    ORIGEN_CHOICES = [
        ('automatico', 'Automático (pipeline / comando)'),
        ('manual', 'Reintento manual (panel)'),
        ('batch', 'Barrido histórico'),
    ]

    cita = models.ForeignKey(
        'Cita',
        on_delete=models.CASCADE,
        related_name='logs_automatizacion',
        verbose_name="Sesión (Cita)",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='acciones_automatizacion_notas',
        verbose_name="Usuario responsable (None = sistema)",
    )
    etapa = models.CharField(max_length=20, choices=ETAPA_CHOICES, db_index=True, verbose_name="Etapa del flujo")
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='pendiente', verbose_name="Estado")
    servicio = models.CharField(max_length=20, choices=SERVICIO_CHOICES, default='sistema', verbose_name="Servicio participante")
    organizacion = models.CharField(max_length=25, choices=ORG_CHOICES, default='hope', db_index=True, verbose_name="Organización")
    origen = models.CharField(max_length=25, choices=ORIGEN_CHOICES, default='automatico', verbose_name="Origen de la ejecución")
    intento = models.PositiveSmallIntegerField(default=1, verbose_name="Número de intento")
    detalle = models.TextField(blank=True, null=True, verbose_name="Qué intentó hacer / resultado legible")
    error_tecnico = models.TextField(blank=True, null=True, verbose_name="Error técnico")
    stack_trace = models.TextField(blank=True, null=True, verbose_name="Stack trace")
    accion_sugerida = models.CharField(max_length=250, blank=True, null=True, verbose_name="Acción sugerida")
    fuente_datos = models.CharField(max_length=250, blank=True, null=True, verbose_name="Fuente de datos (títulos de attachments)")
    duracion_ms = models.PositiveIntegerField(blank=True, null=True, verbose_name="Tiempo de procesamiento (ms)")
    modelo_ia = models.CharField(max_length=60, blank=True, null=True, verbose_name="Modelo IA usado")
    tokens_prompt = models.PositiveIntegerField(blank=True, null=True, verbose_name="Tokens prompt")
    tokens_respuesta = models.PositiveIntegerField(blank=True, null=True, verbose_name="Tokens respuesta")
    ip = models.CharField(max_length=45, blank=True, null=True, verbose_name="IP (auditoría de reintentos manuales)")
    fecha = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Fecha/Hora del evento")

    class Meta:
        verbose_name = "Log de Automatización de Notas Clínicas"
        verbose_name_plural = "Logs de Automatización de Notas Clínicas"
        ordering = ['-fecha']
        indexes = [
            models.Index(fields=['cita', 'fecha']),
            models.Index(fields=['etapa', 'estado']),
            models.Index(fields=['estado', 'fecha']),
            models.Index(fields=['organizacion', 'fecha']),
        ]

    def __str__(self):
        return f"[{self.fecha.strftime('%d/%m/%Y %H:%M')}] Cita #{self.cita_id} · {self.etapa} · {self.estado}"


# ==========================================
# 3/11/2026 — FLUJO DE TRANSFERENCIA CON COMPROBANTE (reserva automática)
# ==========================================
class ConfigTransferencia(models.Model):
    """
    Flag gradual del método "sube tu comprobante de transferencia" (panel HOPE,
    templates/panel_generico.html). Se administra SOLO desde Django admin
    (/error-59/):
      - `activo` enciende/apaga el método por completo.
      - `porcentaje_pacientes` (0-100) activa el método solo para ese % de
        pacientes, con bucketing DETERMINISTA por id (user.id % 100),
        así el mismo paciente siempre ve lo mismo entre sesiones.

    Fase 0 (despliegue inicial): sin fila en BD => método apagado y la caja de
    transferencia del wizard conserva el botón de WhatsApp tal como siempre.
    Nota: TECTUM In-House no paga y Beneficios usa su propio template, así que
    el flag en la práctica solo afecta pacientes HOPE en panel_generico.html.
    """
    activo = models.BooleanField(default=False, db_index=True, verbose_name="Método activado")
    porcentaje_pacientes = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="% de pacientes que lo ven (0-100)",
    )
    fecha_actualizacion = models.DateTimeField(auto_now=True, verbose_name="Última actualización")

    class Meta:
        verbose_name = "Config. Transferencia con Comprobante (flag gradual)"
        verbose_name_plural = "Config. Transferencia con Comprobante (flag gradual)"

    @classmethod
    def esta_habilitado_para(cls, usuario):
        """Bucketing determinista por id: sin hash volátil ni sesiones raras."""
        config = cls.objects.first()
        if not config or not config.activo:
            return False
        try:
            pct = max(0, min(int(config.porcentaje_pacientes or 0), 100))
        except (TypeError, ValueError):
            pct = 0
        if pct >= 100:
            return True
        if pct <= 0:
            return False
        try:
            return (usuario.id % 100) < pct
        except Exception:
            return False

    def save(self, *args, **kwargs):
        # Deja siempre una única fila de configuración (singleton lógico)
        self.id = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Transferencia: {'ON' if self.activo else 'OFF'} · {self.porcentaje_pacientes}% de pacientes"


class ComprobanteTransferencia(models.Model):
    """
    Respaldo del pago por transferencia (3/11/2026). El paciente sube la foto
    del comprobante en el paso 2 del wizard y la Cita se agenda automáticamente
    (sin validación manual). Este registro es el RESPALDO AUDITABLE del pago:
    el staff lo revisa después desde el admin y, si detecta un problema,
    SE PONE EN CONTACTO con el paciente (la cita nunca se cancela automática).
    """
    ESTADO_CHOICES = [
        ('Registrado', 'Registrado (pendiente de revisión)'),
        ('Verificado', 'Verificado (pago correcto)'),
        ('Revisar', 'Revisar (contactar al paciente)'),
    ]
    cita = models.ForeignKey(
        'Cita',
        on_delete=models.CASCADE,
        related_name='comprobantes_transferencia',
        verbose_name="Sesión (Cita)",
    )
    usuario = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='comprobantes_transferencia',
        verbose_name="Paciente",
    )
    imagen = models.FileField(
        upload_to='comprobantes_transferencia/%Y/%m/',
        verbose_name="Comprobante (foto / PDF)",
    )
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default='Registrado',
        db_index=True, verbose_name="Estado de la revisión",
    )
    notas = models.TextField(blank=True, null=True, verbose_name="Notas del staff")
    huella_archivo = models.CharField(
        max_length=64, blank=True, null=True,
        verbose_name="Huella SHA-256 (detección de subidas repetidas)",
    )
    fecha_subida = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Fecha de subida")

    class Meta:
        verbose_name = "Comprobante de Transferencia"
        verbose_name_plural = "Comprobantes de Transferencia"
        ordering = ['-fecha_subida']
        indexes = [
            models.Index(fields=['usuario', 'fecha_subida']),
            models.Index(fields=['estado', 'fecha_subida']),
        ]

    def __str__(self):
        return f"Cita #{self.cita_id} · {self.get_estado_display()} · {self.fecha_subida.strftime('%d/%m/%Y %H:%M') if self.fecha_subida else ''}"


# ==========================================
# GRABACIONES DE SESIONES PRESENCIALES (5/11/2026)
# ==========================================
# Tabla hija de `core_cita` (enlace 1:1): cada fila pertenece a UNA sola cita
# y SOLO se crea para citas con modalidad 'Presencial' desde los botones de
# grabación del panel del psicólogo (bloque de Citas de hoy).
#
# Nota de diseño: se usó OneToOne (tabla hija enlazada) en lugar de herencia
# multi-tabla literal `class GrabacionSesion(Cita)` porque el guardado por
# herencia multi-tabla REESCRIBE la fila padre (core_cita) al hacer save() con
# valores vacíos, pudiendo corromper citas de producción.
class GrabacionSesion(models.Model):
    """
    Grabación de audio de una sesión PRESENCIAL (5/11/2026). Función
    experimental e independiente del IPP: existe un botón propio de grabación
    en el panel del psicólogo y el audio se sube manualmente (el psicólogo la
    inicia/detiene; al detener se envía al servidor y queda archivada aquí).
    Si la cita se elimina, su grabación se elimina con ella (CASCADE).
    """
    cita = models.OneToOneField(
        'Cita',
        on_delete=models.CASCADE,
        related_name='grabacion_sesion',
        verbose_name="Sesión (Cita presencial)",
    )
    psicologo = models.ForeignKey(
        PerfilPsicologo,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='grabaciones_de_sesion',
        verbose_name="Psicólogo que grabó",
    )
    audio = models.FileField(
        upload_to='grabaciones_sesiones/%Y/%m/',
        storage=almacen_grabaciones,
        verbose_name="Archivo de audio",
    )
    formato = models.CharField(
        max_length=20, blank=True, null=True,
        verbose_name="Formato (webm / ogg / m4a / wav)",
    )
    duracion_segundos = models.PositiveIntegerField(
        default=0, verbose_name="Duración (segundos)",
    )
    tamanio_bytes = models.PositiveBigIntegerField(
        default=0, verbose_name="Tamaño del archivo (bytes)",
    )
    fecha_subida = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name="Fecha de guardado en servidor",
    )

    class Estado(models.TextChoices):
        ARCHIVADA = 'archivada', 'Grabación archivada'
        CARGADA = 'cargada', 'Grabación cargada'
        AUDIO = 'audio', 'Procesando audio'
        TRANSCRIBIENDO = 'transcribiendo', 'Transcribiendo'
        NOTAS = 'notas', 'Generando notas'
        GUARDANDO = 'guardando', 'Guardando información'
        COMPLETADA = 'completada', 'Proceso completado'
        ERROR = 'error', 'No se pudo procesar la grabación'

    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.ARCHIVADA, db_index=True)
    intento_iniciado = models.DateTimeField(null=True, blank=True)
    transcripcion = TranscriptTextField(blank=True)
    transcripcion_audio = models.CharField(max_length=100, blank=True, default='')
    transcripcion_fecha = models.DateTimeField(null=True, blank=True)
    notas_generadas = models.JSONField(default=dict, blank=True)

    @property
    def transcripcion_anterior(self):
        return bool(self.transcripcion_audio and self.transcripcion_audio != self.audio.name)

    def asociar_transcripcion(self, texto):
        """Asocia el texto al audio vigente y conserva la fecha del primer guardado."""
        if self.transcripcion_audio != self.audio.name or not self.transcripcion_fecha:
            self.transcripcion_fecha = timezone.now()
        self.transcripcion = texto
        self.transcripcion_audio = self.audio.name

    class Meta:
        verbose_name = "Grabación de Sesión (presencial)"
        verbose_name_plural = "Grabaciones de Sesiones (presenciales)"
        ordering = ['-fecha_subida']

    @property
    def duracion_legible(self):
        """Duración formateada mm:ss para mostrar en listas/admin."""
        try:
            s = int(self.duracion_segundos or 0)
            return f"{s // 60:02d}:{s % 60:02d}"
        except (ValueError, TypeError):
            return "00:00"

    def __str__(self):
        fecha = self.fecha_subida.strftime('%d/%m/%Y %H:%M') if self.fecha_subida else ''
        return f"Grabación Cita #{self.cita_id} · {self.duracion_legible} · {fecha}"





class PlanMensual(models.Model):
    class Estado(models.TextChoices):
        RESERVADO = 'reservado', 'Reservado por 15 minutos'
        PROCESANDO = 'procesando', 'Pago pendiente de resolver'
        CONFIRMADO = 'confirmado', 'Confirmado'
        CANCELADO = 'cancelado', 'Cancelado'
        EXPIRADO = 'expirado', 'Reserva vencida'

    clave = models.UUIDField(default=uuid4, unique=True, editable=False)
    paciente = models.ForeignKey(User, on_delete=models.PROTECT, related_name='planes_mensuales')
    creado_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name='planes_mensuales_creados')
    tipo_servicio = models.CharField(max_length=20)
    modalidad = models.CharField(max_length=20)
    integrantes_familia = models.PositiveSmallIntegerField(null=True, blank=True)
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    origen = models.CharField(max_length=10, choices=[('paypal', 'PayPal'), ('admin', 'Administración sin cobro')])
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.RESERVADO, db_index=True)
    orden_paypal = models.CharField(max_length=64, unique=True, null=True, blank=True)
    referencia = models.CharField(max_length=64, unique=True, null=True, blank=True)
    vence = models.DateTimeField(db_index=True)
    creado = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Plan #{self.pk} · {self.get_estado_display()} · {self.monto} MXN'


class Donacion(models.Model):
    class Confirmacion(models.TextChoices):
        NAVEGADOR = 'navegador', 'Informada por el navegador; sin verificación API'
        SERVIDOR = 'servidor', 'Verificada con PayPal desde el servidor'

    class Estado(models.TextChoices):
        PENDIENTE = 'Pendiente', 'Pendiente'
        COMPLETADA = 'Completada', 'Completada'
        CANCELADA = 'Cancelada', 'Cancelada'

    class Origen(models.TextChoices):
        INICIO = 'inicio', 'Inicio HOPE'
        DONACIONES = 'donaciones', 'Legado de Esperanza'
        VENEZUELA = 'venezuela', 'Venezuela'
        COLOMBIA = 'colombia', 'Colombia'
        POST_CITA = 'post_cita', 'Después de agendar'

    folio = models.UUIDField(default=uuid4, unique=True, editable=False)
    propietario = models.UUIDField(editable=False, db_index=True)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='donaciones')
    cita = models.ForeignKey(Cita, on_delete=models.SET_NULL, null=True, blank=True, related_name='donaciones_originadas')
    nombre_paypal = models.CharField(max_length=200, blank=True)
    correo_paypal = models.EmailField(blank=True)
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    moneda = models.CharField(max_length=3, default='MXN', editable=False)
    medio = models.CharField(max_length=10, default='PayPal', editable=False)
    origen = models.CharField(max_length=20, choices=Origen.choices, db_index=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    orden_paypal = models.CharField(max_length=64, unique=True, null=True, blank=True)
    captura_paypal = models.CharField(max_length=64, unique=True, null=True, blank=True)
    captura_iniciada = models.BooleanField(default=False)
    confirmacion = models.CharField(max_length=20, default=Confirmacion.NAVEGADOR, editable=False,
                                  choices=Confirmacion.choices)
    incidencia = models.CharField(max_length=40, blank=True)
    creada = models.DateTimeField(auto_now_add=True, db_index=True)
    actualizada = models.DateTimeField(auto_now=True)
    completada = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-creada']
        verbose_name = 'Donación'
        verbose_name_plural = 'Donaciones'

    @property
    def donante(self):
        if self.nombre_paypal:
            return self.nombre_paypal
        if self.usuario_id:
            return self.usuario.get_full_name() or self.usuario.username
        return self.correo_paypal or 'Donante sin identificar'

    @property
    def concepto(self):
        return {
            'inicio': 'Donación HOPE', 'donaciones': 'Donación HOPE - Legado de Esperanza',
            'venezuela': 'Donación HOPE - Venezuela', 'colombia': 'Donación HOPE Colombia',
            'post_cita': 'Donación de una sesión de terapia HOPE',
        }[self.origen]

    def __str__(self):
        return f'{self.donante} · {self.monto} {self.moneda} · {self.estado}'


class PagoCitaPayPal(models.Model):
    cita = models.OneToOneField(Cita, on_delete=models.SET_NULL, null=True, blank=True, related_name='pago_paypal')
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    orden = models.CharField(max_length=64, unique=True, null=True, blank=True)
    captura = models.CharField(max_length=64, unique=True, null=True, blank=True)
    vence = models.DateTimeField(db_index=True)
    captura_iniciada = models.BooleanField(default=False)


class PagoTallerPayPal(models.Model):
    clave = models.UUIDField(default=uuid4, unique=True, editable=False)
    propietario = models.UUIDField(editable=False)
    taller = models.CharField(max_length=60)
    nombre = models.CharField(max_length=100)
    telefono = models.CharField(max_length=20)
    correo = models.EmailField(max_length=120)
    monto = models.DecimalField(max_digits=10, decimal_places=2)
    orden = models.CharField(max_length=64, unique=True, null=True, blank=True)
    captura = models.CharField(max_length=64, unique=True, null=True, blank=True)
    captura_iniciada = models.BooleanField(default=False)
    vence = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['taller', 'correo'], name='pago_taller_correo_unico'),
        ]


class AnalisisGrabacionClinica(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = 'pendiente', 'En espera'
        PROCESANDO = 'procesando', 'Analizando transcripción'
        LISTO = 'listo', 'Borrador listo para revisar'
        ERROR = 'error', 'Análisis pendiente de reintento'

    grabacion = models.OneToOneField(
        GrabacionSesion, on_delete=models.CASCADE, related_name='analisis_clinico',
    )
    archivo_origen = models.CharField(max_length=100)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    actualizado = models.DateTimeField(auto_now=True)
    notas = models.JSONField(default=dict, blank=True)
    progreso = models.JSONField(default=dict, blank=True)


class SolicitudLoteSesion(models.Model):
    cita = models.OneToOneField(Cita, on_delete=models.CASCADE)
    responsable = models.ForeignKey('auth.User', on_delete=models.CASCADE)
    creada = models.DateTimeField(auto_now_add=True)


class FondoDonaciones(models.Model):
    """Fila única de coordinación; el saldo se calcula del libro, no se edita."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    class Meta:
        verbose_name_plural = 'Fondo de donaciones'
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name='fondo_donaciones_unico')]


class MovimientoDonaciones(models.Model):
    class Tipo(models.TextChoices):
        CARGO = 'cargo', 'Sesión apoyada'
        DEVOLUCION = 'devolucion', 'Devolución'
        AJUSTE = 'ajuste', 'Ajuste histórico'

    clave = models.CharField(max_length=120, unique=True)
    tipo = models.CharField(max_length=12, choices=Tipo.choices, db_index=True)
    importe = models.DecimalField(max_digits=14, decimal_places=2)
    cita = models.ForeignKey(Cita, null=True, blank=True, on_delete=models.SET_NULL, related_name='movimientos_donaciones')
    cita_referencia = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    cargo_cita_referencia = models.PositiveBigIntegerField(null=True, blank=True, unique=True)
    paciente = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='apoyos_donaciones')
    registrado_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='movimientos_donaciones_registrados')
    cargo_original = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT, related_name='devolucion')
    nombre_paciente = models.CharField(max_length=200, blank=True)
    nombre_terapeuta = models.CharField(max_length=200, blank=True)
    fecha_cita = models.DateField(null=True, blank=True)
    hora_cita = models.TimeField(null=True, blank=True)
    tipo_servicio = models.CharField(max_length=20, blank=True)
    modalidad = models.CharField(max_length=50, blank=True)
    motivo = models.CharField(max_length=500)
    solicitud = models.JSONField(default=dict, blank=True)
    sesion_realizada = models.BooleanField(default=False)
    creada = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-creada', '-pk']
        verbose_name = 'Movimiento del fondo de donaciones'
        verbose_name_plural = 'Movimientos del fondo de donaciones'
        constraints = [
            models.CheckConstraint(condition=(models.Q(tipo='cargo', importe__lt=0) | models.Q(tipo='devolucion', importe__gt=0) | models.Q(tipo='ajuste')), name='signo_movimiento_donacion'),
        ]

    @property
    def estado_apoyo(self):
        if self.tipo != 'cargo':
            return self.get_tipo_display()
        if hasattr(self, 'devolucion'):
            return 'Devuelto'
        if self.sesion_realizada:
            return 'Sesión realizada'
        return self.cita.estado if self.cita_id else 'Cita eliminada · gasto conservado'

    def __str__(self):
        return f'{self.get_tipo_display()} · {self.importe} MXN'
