"""Verificación por etapas, sin escrituras en el expediente ni en la cola clínica."""
import base64
import binascii
import hashlib
from types import SimpleNamespace

from django.conf import settings
from django.core import mail, signing
from django.template.loader import render_to_string
from django.utils import timezone

from . import flujo_clinico as flujo, gemini_clinico as gemini, orquestador as motor


ETAPAS = (
    ('fuente', 'Fuente de la sesión'),
    ('material', 'Lectura de notas o grabación'),
    ('ia', 'Síntesis del ejercicio'),
    ('escritura', 'Validación de los cinco apartados'),
    ('ipp', 'IPP de la cita'),
    ('pdf_paciente', 'PDF para paciente'),
    ('pdf_psicologo', 'PDF para psicólogo'),
    ('correo', 'Preparación y conexión de correo'),
)
PLANTILLAS = {'paciente': 'Pruebas/claude_pascinete.html', 'psicologo': 'Pruebas/claude_psioclog.html'}
MAX_PDF = 650_000
SALT = 'orquestador.prueba.v1'
EJEMPLO = 'Se practicó distinguir un pensamiento anticipado de lo que ocurrió en clase.'


def _resultado(mensaje, estado='ok', **datos):
    return {'estado': estado, 'mensaje': mensaje, **datos}


def _firmar(request, cita, tipo, valor):
    return signing.dumps({'admin': request.user.pk, 'cita': cita.pk, 'tipo': tipo, 'valor': valor},
                         salt=SALT, compress=True)


def _verificar(request, cita, tipo, firma):
    datos = signing.loads(firma, salt=SALT, max_age=900)
    if (datos['admin'], datos['cita'], datos['tipo']) != (request.user.pk, cita.pk, tipo):
        raise signing.BadSignature()
    return datos['valor']


def _ejemplo_local():
    return {
        'bitacora': dict(zip(gemini.CAMPOS, (
            'La persona reportó nervios antes de una exposición.', EJEMPLO,
            'Identificó un pensamiento anticipado.', 'Quedó acordado observar otra situación similar.',
            'Anotar la situación, el pensamiento y la emoción.',
        ))),
        'paciente': {'objetivo_tarea': 'Anotar un ejemplo antes de la siguiente práctica.', 'recomendaciones': ''},
        'psicologo': {campo: EJEMPLO if campo == 'apoyo_ultima_sesion' else '' for campo in gemini.CAMPOS_PSICOLOGO},
    }


def _sintesis(request, cita):
    firma = request.POST.get('sintesis')
    return _verificar(request, cita, 'sintesis', firma) if firma else _ejemplo_local()


def _material(cita, leer):
    if cita.modalidad == 'Presencial':
        grabacion = getattr(cita, 'grabacion_sesion', None)
        if not grabacion:
            return _resultado('Aún no hay una grabación vinculada a esta cita.', 'aviso')
        if not leer:
            return _resultado('HOPE encontró la grabación presencial de esta cita.')
        if grabacion.transcripcion.strip() and not grabacion.transcripcion_anterior:
            return _resultado('Se comprobó que la transcripción guardada está disponible.')
        if grabacion.audio:
            try:
                with grabacion.audio.open('rb') as audio:
                    if audio.read(1):
                        return _resultado('El archivo de audio se pudo abrir. Queda pendiente el transcriptor clínico autorizado.', 'aviso')
            except OSError:
                return _resultado('HOPE no pudo abrir el archivo en el almacén de grabaciones.', 'error')
        return _resultado('La grabación todavía carece de audio o transcripción disponible.', 'aviso')

    if not cita.id_evento_google:
        return _resultado('Esta cita todavía carece de un evento de Google Meet vinculado.', 'aviso')
    try:
        grupos = motor._clasificar_documentos(flujo._leer_meet(cita, timeout=6))
        if leer:
            for adjuntos in grupos.values():
                if adjuntos:
                    flujo._leer_documentos(adjuntos[:1], timeout=6)
    except flujo.PasoBloqueado as problema:
        return _resultado(str(problema), 'error' if problema.estado == 'sin_permisos' else 'aviso')
    if grupos['notas de Gemini']:
        mensaje = ('Drive permitió leer el documento de notas.' if leer else
                   'Google Calendar encontró el documento de notas.')
        if not grupos['transcripción']:
            mensaje += ' La transcripción separada es opcional para la ejecución manual.'
        return _resultado(mensaje)
    return _resultado('Google Calendar respondió. Falta encontrar el documento de notas de la cita.', 'aviso')


def _pdf(request, cita, destinatario):
    from . import views

    marca_tectum = cita.es_tectum or cita.es_beneficios
    datos = {'nombre_paciente': 'Paciente ficticio', 'psicologo': 'Profesional ficticio', 'sesion_numero': 1}
    html = render_to_string(PLANTILLAS[destinatario], {**datos, **_sintesis(request, cita)[destinatario],
        'es_exportacion_pdf': True, 'ipp_no_registrado': True, 'es_tectum': marca_tectum,
        'logo_base64': views._obtener_logo_base64(tectum=marca_tectum)})
    contenido = views.convertir_html_a_pdf(html)
    if not contenido.startswith(b'%PDF-') or len(contenido) > MAX_PDF:
        return _resultado('El servidor no devolvió un PDF válido dentro del tamaño de prueba.', 'error')
    firma = _firmar(request, cita, destinatario, hashlib.sha256(contenido).hexdigest())
    return _resultado('PDF ficticio generado por el motor del servidor.', pdf=base64.b64encode(contenido).decode(), firma=firma)


def _correos(request, cita):
    from . import views

    adjuntos = {}
    for tipo in PLANTILLAS:
        codificado = request.POST.get(f'pdf_{tipo}', '')
        if not codificado:
            return _resultado('Falta un PDF válido para preparar las dos entregas.', 'aviso')
        if len(codificado) > 4 * ((MAX_PDF + 2) // 3):
            return _resultado('El PDF supera el tamaño permitido para esta prueba.', 'error')
        contenido = base64.b64decode(codificado, validate=True)
        huella = _verificar(request, cita, tipo, request.POST.get(f'firma_{tipo}', ''))
        if hashlib.sha256(contenido).hexdigest() != huella:
            return _resultado('El PDF de prueba cambió. Inicia una simulación nueva.', 'error')
        adjuntos[tipo] = contenido

    enviar = request.POST.get('enviar_demo') == '1'
    destino = (request.user.email or '').strip()
    if enviar and not destino:
        return _resultado('Tu cuenta de administrador necesita un correo para recibir la prueba.', 'aviso')
    paciente = SimpleNamespace(email=destino, first_name='Paciente ficticio', username='prueba-hope')
    psicologo = SimpleNamespace(usuario=SimpleNamespace(email=destino, first_name='Profesional ficticio'))
    marca_tectum = cita.es_tectum or cita.es_beneficios
    datos = {'nombre_paciente': paciente.first_name, 'psicologo': psicologo.usuario.first_name}
    mensajes = [
        views._preparar_email_reporte_paciente(paciente, datos, adjuntos['paciente'], 'prueba-paciente.pdf', marca_tectum),
        views._preparar_email_reporte_psicologo(psicologo, paciente, datos, adjuntos['psicologo'], 'prueba-psicologo.pdf', marca_tectum),
    ]
    if settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend' and (
            not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD):
        return _resultado('HOPE preparó ambos mensajes. Faltan credenciales SMTP en el servicio web.', 'aviso')
    try:
        with mail.get_connection(timeout=8) as conexion:
            if not enviar:
                return _resultado('Se prepararon los dos correos de prueba y se comprobó la conexión de correo.')
            for mensaje in mensajes:
                mensaje.subject = f'[PRUEBA HOPE] {mensaje.subject}'
            aceptados = conexion.send_messages(mensajes)
    except (OSError, RuntimeError):
        mensaje = ('Falló la entrega o su confirmación. Revisa tu buzón antes de repetir.'
                   if enviar else 'HOPE preparó ambos mensajes, pero no pudo abrir la conexión de correo.')
        return _resultado(mensaje, 'error')
    if aceptados != len(mensajes):
        return _resultado('La entrega de prueba quedó incompleta. Revisa tu buzón antes de repetir.', 'error')
    return _resultado('El servidor aceptó los dos PDF ficticios para el correo de tu cuenta de administrador.')


def ejecutar(request, cita, etapa):
    if etapa == 'inicio':
        inicio = timezone.localtime(motor.hora_revision(cita)).strftime('%d/%m/%Y %H:%M')
        return {'cita': cita.pk, 'revision': inicio if cita.fecha >= motor.INICIO_AUTOMATICO else 'Solo por solicitud manual',
                'etapas': [{'id': clave, 'titulo': titulo} for clave, titulo in ETAPAS]}
    if etapa in ('fuente', 'material'):
        return _material(cita, leer=etapa == 'material')
    if etapa == 'ia':
        if request.POST.get('gemini_demo') != '1':
            return _resultado('Se usó un ejercicio local para la validación.', 'aviso')
        try:
            datos = gemini.generar_demostracion()
        except gemini.ErrorGemini as problema:
            return _resultado(f'{problema.mensaje} Las siguientes etapas usarán el ejercicio local.', 'error')
        return _resultado('Gemini devolvió una respuesta válida para el ejercicio universitario ficticio.',
                          sintesis=_firmar(request, cita, 'sintesis', datos))
    if etapa == 'escritura':
        gemini.validar(_sintesis(request, cita), con_nota=False)
        nota = getattr(cita, 'nota_clinica', None)
        mensaje = ('La nota existente se conserva.' if nota and any(gemini.nota_campos(nota).values())
                   else 'La cita aún no tiene nota guardada.')
        return _resultado(f'Se validaron los cinco campos del ejercicio. {mensaje}')
    if etapa == 'ipp':
        return (_resultado('La cita tiene un IPP registrado.') if flujo._ipp(cita) else
                _resultado('IPP no registrado. El flujo puede continuar.', 'aviso'))
    if etapa.startswith('pdf_'):
        return _pdf(request, cita, etapa.removeprefix('pdf_'))
    return _correos(request, cita)


ERRORES_DE_PRUEBA = (signing.BadSignature, binascii.Error)
