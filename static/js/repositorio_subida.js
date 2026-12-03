/* Transferencia real por XHR; el procesamiento del servidor tiene un estado separado. */
window.repoSubidaActiva = false;
window.repoSubidaCompletada = false;

function guardarDocumentoRepositorio(e) {
  e.preventDefault();
  if (window.repoSubidaActiva || window.repoSubidaCompletada) return;
  const el = id => document.getElementById(id);
  const form = el('formSubirDocumento');
  const estado = el('repoUploadStatus');
  const barra = el('repoUploadProgress');
  const porcentaje = el('repoUploadPercent');
  const mensaje = el('repoUploadMessage');
  const spinner = el('repoUploadSpinner');
  const boton = el('btnGuardarDoc');
  const textoBoton = el('btnTextGuardar');
  const institucional = el('checkInstitucional').checked;
  const archivo = el('fileInputDoc').files[0];
  const controles = form.querySelectorAll('input, select, textarea');

  function mostrar(texto, tipo) {
    estado.hidden = false;
    estado.dataset.state = tipo;
    mensaje.textContent = texto;
    spinner.hidden = tipo === 'error' || tipo === 'success';
    estado.scrollIntoView({block: 'nearest'});
  }
  function error(texto) {
    window.repoSubidaActiva = false;
    form.setAttribute('aria-busy', 'false');
    controles.forEach(control => { control.disabled = false; });
    boton.disabled = false;
    el('btnCerrarSubida').textContent = 'Cerrar';
    textoBoton.textContent = 'Reintentar subida';
    mostrar(texto, 'error');
  }
  if (!form.reportValidity()) return;
  if (!institucional && !el('selectConsultante').value) {
    mostrar('Selecciona un consultante o marca el documento como institucional.', 'error');
    return;
  }
  if (archivo && archivo.size > 10 * 1024 * 1024) {
    mostrar('El archivo supera el máximo de 10 MB. Selecciona uno más pequeño.', 'error');
    return;
  }

  const datos = new FormData();
  datos.append('categoria', el('selectCategoriaDoc').value);
  datos.append('titulo', el('inputTituloDoc').value.trim());
  datos.append('fecha_documento', el('inputFechaDoc').value);
  datos.append('descripcion', el('textDescripcionDoc').value.trim());
  datos.append('es_institucional', institucional ? 'true' : 'false');
  if (!institucional) datos.append('paciente_id', el('selectConsultante').value);
  if (archivo) datos.append('archivo', archivo);
  const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
  const xhr = new XMLHttpRequest();
  let transferenciaCompleta = false;
  window.repoSubidaActiva = true;
  form.setAttribute('aria-busy', 'true');
  controles.forEach(control => { control.disabled = true; });
  boton.disabled = true;
  el('btnCerrarSubida').textContent = 'Ocultar';
  textoBoton.textContent = 'Carga en curso...';
  barra.value = 0;
  porcentaje.textContent = '0%';
  el('repoUploadRefresh').hidden = true;
  mostrar(archivo ? 'Subiendo archivo...' : 'Enviando nota clínica...', 'uploading');

  xhr.upload.onprogress = evento => {
    if (evento.lengthComputable && evento.total > 0) {
      const valor = Math.min(100, Math.floor(evento.loaded / evento.total * 100));
      barra.value = valor;
      porcentaje.textContent = `${valor}%`;
    } else {
      barra.removeAttribute('value');
      porcentaje.textContent = 'Transfiriendo; tamaño total no disponible';
    }
  };
  xhr.upload.onload = () => {
    transferenciaCompleta = true;
    barra.value = 100;
    porcentaje.textContent = '100% transferido';
    mostrar('Procesando... El servidor está extrayendo el texto y guardando el documento.', 'processing');
  };
  xhr.onload = () => {
    const referencia = xhr.getResponseHeader('X-Upload-ID');
    const detalle = referencia ? ` Referencia: ${referencia}.` : '';
    let datos;
    try { datos = JSON.parse(xhr.responseText); } catch (_) { /* Puede llegar HTML del proxy o CSRF. */ }
    if (xhr.status >= 200 && xhr.status < 300 && datos && datos.status === 'success') {
      window.repoSubidaActiva = false;
      window.repoSubidaCompletada = true;
      form.setAttribute('aria-busy', 'false');
      barra.value = 100;
      porcentaje.textContent = '100% transferido';
      textoBoton.textContent = 'Documento guardado';
      el('btnCerrarSubida').textContent = 'Cerrar';
      mostrar(`Carga completada. ${datos.aviso || 'El documento ya está disponible en el repositorio.'}`, 'success');
      el('repoUploadRefresh').hidden = false;
      return;
    }
    const errores = {
      401: 'La sesión terminó. Inicia sesión antes de reintentar.',
      403: 'No se autorizó la carga. Actualiza la página y verifica tu sesión y permisos.',
      413: 'El archivo supera el tamaño permitido por el servidor (máximo 10 MB).',
      502: 'El servidor no pudo confirmar el guardado. Revisa el repositorio antes de reintentar.',
      504: 'El servidor tardó demasiado. Revisa el repositorio antes de reintentar.'
    };
    error((datos && datos.message || errores[xhr.status] ||
      'No se pudo confirmar la carga. Revisa el repositorio antes de reintentar.') + detalle);
  };
  xhr.onerror = () => error('Se perdió la conexión. Revisa el repositorio antes de reintentar; no se pudo confirmar el guardado.');
  xhr.ontimeout = () => error(transferenciaCompleta
    ? 'El servidor no confirmó el guardado a tiempo. Revisa el repositorio antes de reintentar.'
    : 'Se agotó el tiempo de transferencia. Revisa tu conexión y el repositorio antes de reintentar.');
  xhr.onabort = () => error('La solicitud fue interrumpida. Revisa el repositorio antes de reintentar.');
  try {
    xhr.open('POST', form.dataset.uploadUrl, true);
    xhr.timeout = 120000;
    xhr.setRequestHeader('X-CSRFToken', csrf);
    xhr.send(datos);
  } catch (_) {
    error('No se pudo iniciar la transferencia. Verifica tu conexión e inténtalo de nuevo.');
  }
}
