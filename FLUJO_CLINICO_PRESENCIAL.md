# Flujo clínico de citas presenciales

## Flujo principal: Meet y Gemini (03/12/2026)

Las citas presenciales confirmadas preparan un evento en el calendario de HOPE, con `enlace_meet` e `id_evento_google` propios. El paciente conserva su pase, dirección y recordatorios presenciales (2 horas antes para paciente y 10 minutos para psicólogo). No recibe una invitación de Calendar ni debe conectarse a Meet.

El psicólogo pulsa **Iniciar Meet** desde su agenda o la sesión del expediente en su tablet Android. El IPP es independiente y puede contestarse antes o al salir. El bot de `bot_recordatorios.py` recibe `link_meet` desde `/api/citas-hoy/` y entra como en las virtuales. El bot conserva sus mensajes y horarios actuales. La cuenta de Google debe tener habilitada la toma de notas con Gemini y acceso a los documentos generados.

HOPE lee los adjuntos del evento de esa cita y utiliza el mismo procesamiento de Groq de las virtuales para completar los cinco apartados clínicos. Conserva notas existentes y bloquea los borradores de audio pendientes de revisión. El flujo de reportes espera el IPP de la misma cita; una inasistencia registrada como «No Vino» no se procesa. La grabadora descrita abajo queda como respaldo y sus archivos históricos se conservan.

Si falla Google, la cita sigue confirmada. **Iniciar Meet** permite reintentar con permisos del psicólogo asignado o administrador y protección CSRF. La creación usa un identificador estable para recuperar el evento sin duplicarlo; reagendar actualiza el mismo evento. No requiere migraciones.

### Preparación de próximas citas existentes

`python manage.py preparar_meet_presenciales` muestra únicamente las presenciales futuras confirmadas sin enlace o evento completo. No escribe ni envía correos. `--limite` permite acotar el lote (100 por defecto). `--desde YYYY-MM-DD` fija una fecha inicial inclusiva, sin incluir sesiones pasadas.

Después de validar el despliegue, la ejecución explícita es `python manage.py preparar_meet_presenciales --ejecutar`. Crea o recupera reuniones, sin reenviar pases ni confirmaciones. Repetir el comando omite las citas ya preparadas. No modifica sesiones pasadas. Con los settings habituales este comando opera sobre producción; no se ha ejecutado como parte de esta implementación.

### Validación antes de habilitar al equipo

Usar una cita de prueba controlada: abrir su Meet en Android, confirmar que el bot entra y Gemini toma notas, finalizar, verificar que el documento aparece en ese mismo evento y que HOPE puede leerlo. Comprobar los cinco campos en el expediente y la espera del IPP antes de generar o enviar reportes. Esta validación con cuenta y dispositivos reales queda pendiente; las pruebas automatizadas simulan Google y Groq y usan exclusivamente `--settings=hope_project.settings_flujo_test`.

## Respaldo: transcripción progresiva mediante Django y Groq

La grabadora conserva un MediaRecorder para el audio completo y otro para fragmentos independientes de aproximadamente 20 segundos. Django autoriza cada petición con sesión y CSRF, limita cada fragmento a 8 MB y llama a `whisper-large-v3-turbo` con la clave del servidor. No usa SpeechRecognition ni modelos de transcripción locales. La recuperación de audios archivados utiliza FFmpeg únicamente para extraer fragmentos.

Los fragmentos se envían secuencialmente; un fallo conserva el fragmento y bloquea los posteriores hasta reintentar. El audio completo sigue grabándose. El medidor usa Web Audio. El texto es revisable antes de generar las notas con el endpoint existente. No se sobrescriben las notas manuales. Mantén la página abierta hasta ver «Transcripción guardada en el expediente». Si falla el guardado, puedes reintentar o descargar el texto. Los límites del proveedor y la conexión pueden retrasar el texto. Los cortes entre fragmentos pueden afectar palabras en los límites; la revisión clínica sigue siendo necesaria.

Al detener la grabación, el navegador guarda el texto disponible en GrabacionSesion una vez que el servidor confirma el audio. Los últimos fragmentos se guardan al llegar, y el botón **Guardar transcripción** persiste las correcciones sin generar notas ni llamar a Groq. Django verifica el permiso y la versión del audio en cada guardado. Al reemplazar un audio, el último texto queda identificado como anterior hasta que haya texto para la grabación nueva.

El expediente muestra el reproductor, un diálogo con el texto completo y la fecha del primer guardado, y la descarga. Las grabaciones antiguas pueden no tener una fecha de transcripción registrada.

Requiere GROQ_API_KEY para transcribir y almacenamiento privado de audio. Aplica **0075_metadatos_transcripcion** antes de servir esta versión. La validación automatizada usa datos ficticios y simula Groq.

## Trazabilidad

| Entrada | Vista y proceso | Datos y salida |
|---|---|---|
| Reserva presencial por el paciente, administración o confirmación de Clip cuando aplica | `guardar_cita_ajax`, `admin_guardar_cita_ajax` y `pago_exitoso_clip` en `core/views.py` | `Cita.modalidad`, terapeuta compatible y pase de acceso. `correo_pase_admision.html` incluye un enlace al IPP cuando hay una URL de solicitud disponible. |
| Sesión en línea en `detalle_paciente.html` | `generar-bitacora-meet-ia/<id>/` → `generar_bitacora_automatica_meet` → adjuntos de Calendar y texto de Google Docs → `_generar_bitacora_con_ia_de_texto` con Groq | Cinco campos de `HistorialClinico`, cita completada y telemetría de la automatización. El backend de HOPE usa Groq para estructurar las notas que obtiene de Google. |
| `panel_doctor.html` y `grabacion_sesion.html` | Ambos incluyen `snippets/grabadora_sesion.html`. MediaRecorder o selección de archivo → POST con CSRF a `api/guardar-grabacion-sesion/<id>/` | Audio en almacenamiento privado, un registro `GrabacionSesion` por cita y transcripción revisable. El psicólogo asignado y el superusuario pueden consultar el estado y abrir el audio. |
| Texto revisado | Agenda o expediente → Guardar transcripción → Generar notas con este texto. | El expediente consulta el texto de la cita y, cuando falta, el archivo vinculado a su bitácora. El borrador de Groq queda listo para revisión clínica. |
| Expediente del paciente | `detalle_paciente` consulta las citas de ese psicólogo y vincula `nota_clinica` y `grabacion_sesion`. | El expediente muestra bitácora, transcripción y notas extraídas. El psicólogo puede editar y guardar la bitácora desde el mismo expediente. |
| Generación y envío de Check-In | `orquestar_procesos` | Espera a que el psicólogo revise y guarde la bitácora generada desde audio. El flujo de Check-In posterior puede usar Groq, el motor PDF y Zoho. |
| Foto, PDF o DOCX en `detalle_paciente.html` | `procesar-archivo-ia/` → Groq Vision para imágenes, PyMuPDF para PDF y python-docx para DOCX. Las páginas de PDF sin texto pasan por OCR local en español. | Devuelve cinco campos al formulario. El paso **Guardar** envía los campos y adjunto a `guardar_historial_ajax`. |
| IPP presencial en HOPE, TECTUM o Beneficios | `sesion-previa/<id>/` → `formulario_previo_meet` → `formulario_organico.html`. El paciente titular inicia sesión. También puede registrarlo el terapeuta asignado. | Guarda IPP y satisfacción en `RespuestaFormularioOrganica` y `EvaluacionSesionPaciente` dentro de una transacción. Confirma en la misma página y ofrece volver al panel. Un reenvío conserva la primera respuesta. |

## Activación

### Recuperación de audios y bloqueo de la web (2/12/2026)

- El panel del doctor y el expediente ofrecen **Transcribir audio guardado**. Cada petición procesa hasta un minuto: FFmpeg tiene un límite de 10 s y Groq de 20 s, sin reintentos del SDK. El navegador deja 4 s entre pasos y permite pausar. Cerrar la página detiene el encadenamiento después del paso en curso; se continúa con el mismo botón. No se ejecuta una transcripción completa dentro de una sola petición.
- El avance se conserva en `GrabacionSesion.notas_generadas['_transcripcion_audio']`, vinculado al nombre único del audio. Se usan los campos existentes; este cambio no necesita migraciones. Una reserva de 60 s impide pasos simultáneos de la misma grabación y permite recuperar ejecuciones interrumpidas. Las llamadas a FFmpeg y Groq ocurren fuera de los bloqueos de base de datos.
- Al terminar, guarda el texto si la grabación no tenía una transcripción vigente. Si ya había texto vigente, devuelve el candidato y exige **Guardar transcripción** para reemplazarlo. Después se revisa el texto y se solicita el borrador. Conserva las notas manuales y la revisión clínica previa al Check-In.
- Una respuesta 429 muestra el límite de Groq y `Retry-After`; no se reintenta automáticamente ni se pierde el avance. El cambio no aumenta la cuota de la cuenta ni recupera archivos que hayan desaparecido del almacenamiento.
- Los reproductores usan `preload="none"`. El endpoint privado acepta rangos y entrega ventanas de hasta 1 MB para reproducción, sin `sendfile`. Las descargas completas siguen disponibles. Conserva la autorización por terapeuta y superusuario.
- El Procfile usa 2 workers `gthread` con 4 threads cada uno, `--no-sendfile`, reciclaje escalonado y logs de método/ruta/estado/duración sin query strings. Si Railway tiene un **Start Command personalizado**, actualizarlo al comando del Procfile: ese ajuste puede sobrescribir el archivo. Verificar en los logs `Using worker: gthread` y el arranque de ambos workers, y revisar RAM/CPU tras desplegar.
- FFmpeg está incluido en Railpack, Nixpacks y Aptfile. Se necesita reconstruir la imagen para disponer de él. Los volúmenes y `HOPE_GRABACIONES_ROOT` deben conservarse; no reemplazar ni borrar audios para activar esta corrección.

Validación aislada de esta corrección:

```powershell
venv/Scripts/python.exe manage.py test core.test_audio_presencial core.tests.SesionPresencialTests core.test_flujo_clinico core.test_orquestador --settings=hope_project.settings_flujo_test --noinput
node tests/transcripcion_audio_guardado.test.cjs
node tests/transcripcion_en_vivo.test.cjs
```

Las pruebas simulan Groq y la conversión. Antes de dar por verificado el despliegue, probar con un audio de prueba sin datos clínicos, confirmar que se puede pausar/reanudar, revisar el borrador y consultar otra página mientras se reproduce. No se aplicaron cambios en Railway desde esta tarea.

1. Aplicar las migraciones pendientes en el entorno autorizado antes de arrancar la nueva versión.
2. Configurar GROQ_API_KEY para transcribir fragmentos y generar borradores desde texto revisado.
3. Configurar HOPE_GRABACIONES_ROOT con una ruta privada persistente. En Railway, los adjuntos y transcripciones de bitácora se guardan en notas_clinicas dentro del volumen montado.
4. Para PDF escaneado, instalar los datos de Tesseract en español y configurar TESSDATA_PREFIX si es necesario.

Los archivos históricos se consultan con compatibilidad para sus rutas anteriores. El comando verificar_grabaciones permite revisar el almacenamiento y el acceso a los archivos sin escribir en la base de datos.
