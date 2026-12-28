# Centro de Orquestación HOPE

## Preparación y límites

El selector **Procesar una cita** está disponible para administradores en
`/panel-admin/automatizacion-notas/`. La ejecución real requiere el maestro activo.
El modo automático está habilitado de forma predeterminada si el maestro está activo.
El panel muestra la última señal del maestro, la etapa en curso, la cola, los reintentos,
las entregas y las incidencias. Los indicadores usan hora CDMX.
`orquestar_procesos` sustituye a los dos comandos anteriores, eliminados del código.
Retira sus programaciones durante el corte y activa únicamente el cron maestro.

El selector del panel comparte el modo con el servicio maestro. En Manual, el maestro
atiende solicitudes individuales y lotes filtrados. En Automático, también busca citas
a partir del 1 de enero de 2027, 90 minutos después de su cierre programado.
Una cita de 8:00 a 9:00 se revisa a partir de las 10:30, en hora de Ciudad de México.
Las citas de 2026 y anteriores se atienden por solicitud manual con su flujo histórico.
Las solicitudes individuales conservan prioridad y pueden iniciar antes del corte horario.
El motor conserva el estado de la cita y excluye inasistencias registradas.
Una etapa manual ejecuta sus prerrequisitos y deja detenidas las etapas posteriores:
seleccionar **Flujo completo** permite continuar. Nunca se repite una entrega acreditada.
Entregas inciertas, notas modificadas y marcas históricas ambiguas necesitan revisión
operativa; el botón no autoriza un reenvío de un correo incierto.

## Notas y Check-In desde 2027

Groq usa las credenciales clínicas autorizadas del servicio maestro. La prueba de
Gemini del panel usa exclusivamente el ejercicio ficticio.

- En línea, el orquestador busca las notas de Meet y la transcripción adjuntas al evento
  de Calendar de esa cita. Puede trabajar con uno de los dos documentos. Si faltan ambos,
  deja la cita en espera. La lectura usa los permisos privados de la cuenta de Google.
- En presencial, la revisión parte de la transcripción guardada en **Grabaciones de Sesiones**.
  Cuando solo hay audio, el flujo automático prepara fragmentos con FFmpeg y los transcribe con Groq.
  El maestro necesita acceso al almacén privado compartido donde la web guardó el audio.
- La nota del profesional se incluye en la revisión si existe y se conserva en el expediente.
  Los aportes de IA se guardan aparte. Si no hay aportes nuevos, esa revisión queda registrada.
  El Check-In se genera para paciente y profesional cuando termina la revisión. Si falta el
  IPP de la cita, el reporte dice **IPP no registrado**.

## Ejecutar una cita en el panel

Selecciona una de las 30 citas recientes y confirma la ejecución. El maestro registra el trabajo,
lee las notas con el acceso privado de Google y utiliza la transcripción aparte cuando está
disponible. El documento de **Notas de Gemini** basta para la ejecución manual. En presencial,
se usa una transcripción guardada o una nota del psicólogo.

HOPE incorpora material del documento real al expediente y conserva la nota previa del
psicólogo. El reporte del paciente usa los campos registrados por el profesional y el del
psicólogo incluye el resumen de la fuente. Cuando falta el IPP, ambos reportes lo indican.
Esta ejecución documental usa el contenido dentro de HOPE. Los dos PDF se entregan a los
destinatarios de la cita y el modal muestra el avance real. Las entregas ya acreditadas se
conservan y los envíos inciertos quedan pendientes de revisión.

El botón **Probar bitácora con Gemini** ejecuta una transcripción académica fija y muestra los
apartados y la respuesta clínica en el panel. La prueba trabaja sin seleccionar una cita.
Sus variables pertenecen al servicio web:

| Variable | Valor |
|---|---|
| `HOPE_GEMINI_API_KEY` | Clave del proyecto de Google con facturación activa, guardada como secreto. |
| `HOPE_GEMINI_MODELO` | Identificador de un modelo Gemini del proyecto con salida JSON estructurada. |

Para las citas reales, el maestro registra el procesamiento elegido por el administrador.
**Groq** prepara los cinco campos y el reporte profesional a partir de las fuentes de la cita.
La versión para el paciente conserva los aprendizajes y las recomendaciones registrados por
el psicólogo. En el servicio **Orquesta Hope**, configura `GROQ_API_KEY` de la cuenta
autorizada, `HOPE_GROQ_CLINICO_AUTORIZADO=1` y opcionalmente `HOPE_GROQ_MODELO`.
El modelo predeterminado es `openai/gpt-oss-120b`. Si faltan la habilitación o la clave,
la etapa queda bloqueada con un diagnóstico en el panel.

En **Orquesta Hope** puedes agregar también `GROQ_API_KEY_2` y `GROQ_API_KEY_3` como
secretos de la misma organización autorizada. Una sola clave sigue siendo suficiente.
El maestro asigna la siguiente clave configurada al iniciar el trabajo de Groq de una
cita manual o automática. Usa la misma clave para transcripciones, síntesis y reintentos
de esa cita. Solo guarda el número de la clave asignada. Si una de las variables se
retira, las citas ya asignadas que aún la necesitan esperan a que se restaure.
Las tres claves comparten los límites de la organización. Ante un `429`, el maestro
pausa las llamadas a Groq por el plazo de `Retry-After` y refleja la espera en el panel.

La llamada opcional usa un ejercicio universitario fijo. La cita seleccionada, sus
identificadores, notas y grabaciones quedan fuera de esa solicitud. La clave solo activa
esta prueba. El proceso maestro no necesita estas variables.

## Corte único

1. Identificar en Railway los dos servicios por su Start Command: `enviar_reportes_citas`
   y `generar_bitacoras_historicas_meet`.
2. Desactivar ambas programaciones y esperar a que terminen las ejecuciones activas.
   Retirar los dos servicios dedicados al cron una vez confirmada su identidad.
3. Respaldar la base y los PDF locales actuales antes de reemplazar el contenedor web.
   Los archivos locales del contenedor anterior no aparecen automáticamente en un cron nuevo.
4. Desplegar el código con `ORQUESTADOR_ACTIVO=0` en web y cron; aplicar una sola vez
   `python manage.py migrate`. Revisar previamente las migraciones pendientes: esta entrega
   incluye `0086_centro_orquestacion` y `0087_solicitud_lote_sesion`.
5. Si se conservaron los archivos locales o se restauraron desde el respaldo en `MEDIA_ROOT`,
   ejecutar en ese servicio `python manage.py preservar_pdf_reportes --limite 100`.
   Repetir con `--despues-id ULTIMO_ID` hasta terminar. No borra originales ni envía correos.
   Los archivos que ya se perdieron se reportan como ausentes; no se inventa su recuperación.
6. Ejecutar `python manage.py orquestar_procesos --reconciliar --limite 100`.
   Repetir con `--despues-id ULTIMO_ID` hasta obtener cero reconciliadas.
   Este modo escribe estados persistentes, pero no contacta servicios ni envía.
7. Preparar **un solo servicio continuo** del mismo repositorio y versión que la web:
   - Start Command: `python manage.py orquestar_procesos --continuo --limite 25 --segundos 240`
   - Cron Schedule vacío para mantener el maestro disponible.
   - Misma BD y credenciales de Google, Groq y SMTP que la web.
   - Chromium instalado por `railpack.json`; conservar el comando Gunicorn de la web.
8. Configurar `ORQUESTADOR_ACTIVO=1` en ambos servicios. Activar solamente el cron nuevo.
   La misma bandera activa el nuevo panel y desvía las acciones antiguas al coordinador.
9. Verificar una cita lista, una bloqueada y una entrega parcial. Confirmar que cerrar el panel
   no elimina solicitudes, que no se altera `Cita.estado` y que ambos destinatarios se registran
   por separado. Verificar descargas autenticadas de los PDF nuevos.

El límite temporal se comprueba **entre etapas**: una llamada en curso puede superar los
240 segundos totales. Google tiene timeout por solicitud, la síntesis Groq tiene un límite
de 105 s sin reintentos SDK y SMTP tiene un límite de 30 s. La reserva por etapa vence
a los diez minutos. Una ejecución que encuentra
la reserva global ocupada termina sin procesar. Railway omite el siguiente cron si la
ejecución anterior aún no termina: https://docs.railway.com/cron-jobs

## Google privado

`GOOGLE_TOKEN_JSON` debe corresponder a la cuenta organizadora HOPE, tener refresh token
y autorización de Calendar y lectura de Drive (`drive.readonly`). Cambiar los scopes en
un JSON no otorga permisos: reautorizar con Google cuando falten. Evitar OAuth externo
en Testing para operación permanente. La aplicación no crea permisos públicos.

Validar con un documento **nuevo y privado**, no solo uno que ya se hizo público.
El lector exporta Google Docs mediante Drive API y rechaza HTML. Archivos Word binarios
no son transcripciones exportables por esta ruta; requieren conversión o revisión manual.
La interfaz de conexión OAuth completa no se añade en esta entrega: se conserva la
configuración por secreto existente.

## Almacenamiento y operación

Los PDF nuevos se guardan como BLOB privado en MySQL mediante `ArchivoProceso`.
Así comparten persistencia entre web y cron sin exponer URLs de media. Dimensionar
almacenamiento y backups, y confirmar `max_allowed_packet` para el tamaño real de PDF.
Las referencias locales antiguas siguen siendo legibles donde exista el archivo.

El panel muestra las incidencias y los intentos por cita. Las etapas transitorias de
una cita solicitada pueden reintentarse con su límite habitual. Cambiar a Manual evita
reclamar nuevas etapas automáticas. Una etapa externa que ya arrancó puede terminar.
Los cron previos no deben reactivarse en paralelo. Para detener, apagar primero el cron,
esperar su terminación y cambiar la bandera; no borrar trabajos ni volver a reenviar históricos.

## Validación aislada

```
venv/Scripts/python.exe manage.py test core.test_orquestador core.test_flujo_clinico --settings=hope_project.settings_flujo_test --noinput
```

No usar settings de producción para tests. SQLite no verifica las garantías de bloqueo de
MySQL. Antes de activar, ejecutar las pruebas de concurrencia en MySQL desechable, separado
de Railway; Docker no estuvo disponible durante esta implementación. También falta la
verificación con OAuth, SMTP y cuotas reales en el despliegue controlado.

El lanzador `scripts/test_orquestador_mysql.py` importa exclusivamente
`settings_flujo_test`, fija el host a `127.0.0.1` y utiliza la base de prueba
`test_hope_orquestador_aislado`. Requiere variables `HOPE_MYSQL_TEST_USER`,
`HOPE_MYSQL_TEST_PASSWORD`, `HOPE_MYSQL_TEST_PORT` (por defecto 3307) y
`HOPE_MYSQL_TEST_CONFIRM=BASE_LOCAL_DESECHABLE`. Solo usar credenciales de una
instancia local desechable; el runner crea y elimina su base de pruebas.

```
venv/Scripts/python.exe scripts/test_orquestador_mysql.py
```
