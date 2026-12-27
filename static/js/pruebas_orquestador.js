(() => {
  'use strict';
  const buscar = id => document.getElementById(id);
  const form = buscar('oc-preview-form');
  if (!form) return;

  const selector = buscar('oc-preview-cita');
  const boton = buscar('oc-preview-run');
  const resultado = buscar('oc-preview-result');
  const dialogo = buscar('oc-preview-dialog');
  const sesion = buscar('oc-preview-sesion');
  const progreso = buscar('oc-preview-progreso');
  const lista = buscar('oc-preview-etapas');
  const descargas = [];
  const estados = {pendiente: 'Pendiente', ejecutando: 'En curso', ok: 'Listo', aviso: 'Observación', error: 'Error'};

  async function pedir(url, opciones) {
    let respuesta;
    try {
      respuesta = await fetch(url, {credentials: 'same-origin', ...opciones,
        headers: {'Accept': 'application/json', ...opciones?.headers}});
    } catch {
      throw new Error('Se perdió la conexión con HOPE. Comprueba tu red.');
    }
    const esJSON = respuesta.headers.get('content-type')?.includes('application/json');
    const datos = esJSON ? await respuesta.json() : {};
    if (!respuesta.ok || !esJSON) {
      const mensaje = respuesta.status === 403 ? 'Recarga el panel y verifica tu acceso de administrador.'
        : 'El servidor devolvió una respuesta inesperada.';
      const error = new Error(`${datos.mensaje || mensaje} (HTTP ${respuesta.status})`);
      error.estado = respuesta.status;
      throw error;
    }
    return datos;
  }

  function pasoVisual(titulo) {
    const fila = document.createElement('li');
    const nombre = document.createElement('strong');
    const estado = document.createElement('span');
    const mensaje = document.createElement('p');
    nombre.textContent = titulo;
    estado.className = 'oc-etapa-estado';
    fila.append(nombre, estado, mensaje);
    lista.append(fila);
    const actualizar = (valor, detalle = '') => {
      fila.dataset.estado = valor;
      estado.textContent = estados[valor];
      mensaje.textContent = detalle;
    };
    actualizar('pendiente');
    return {fila, actualizar};
  }

  function agregarDescarga(fila, tipo, pdf) {
    const bytes = Uint8Array.from(atob(pdf), caracter => caracter.charCodeAt(0));
    const enlace = document.createElement('a');
    enlace.href = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
    enlace.download = `prueba-${tipo}.pdf`;
    enlace.textContent = 'Descargar PDF ficticio';
    descargas.push(enlace.href);
    fila.append(enlace);
  }

  pedir(form.dataset.recientes).then(({citas}) => {
    selector.replaceChildren(new Option(citas.length ? 'Elige una cita' : 'No hay citas recientes disponibles', ''),
      ...citas.map(cita => new Option(
        `#${cita.id} · ${cita.fecha} ${cita.hora} · ${cita.paciente} · ${cita.psicologo} · ${cita.modalidad}`, cita.id)));
    selector.disabled = !citas.length;
  }).catch(error => { resultado.textContent = error.message; });

  selector.addEventListener('change', () => {
    boton.disabled = !selector.value;
    resultado.replaceChildren();
  });

  form.addEventListener('submit', async evento => {
    evento.preventDefault();
    if (!selector.value || boton.disabled) return;
    const opciones = new URLSearchParams(new FormData(form));
    const url = form.dataset.simular.replace(/\/0\/$/, `/${encodeURIComponent(selector.value)}/`);
    const solicitar = (paso, extra) => pedir(url, {method: 'POST',
      body: new URLSearchParams({...Object.fromEntries(opciones), paso, ...extra}),
      headers: {'X-CSRFToken': opciones.get('csrfmiddlewaretoken')}});
    for (const descarga of descargas.splice(0)) URL.revokeObjectURL(descarga);
    lista.replaceChildren();
    resultado.replaceChildren();
    sesion.textContent = selector.selectedOptions[0].textContent;
    progreso.textContent = 'Validando la cita…';
    selector.disabled = boton.disabled = true;
    dialogo.showModal();

    try {
      const inicio = await solicitar('inicio');
      const pasos = inicio.etapas.map(paso => ({...paso, ...pasoVisual(paso.titulo)}));
      let sintesis = '';
      let observaciones = 0;
      let errores = 0;
      const adjuntos = {};
      for (const paso of pasos) {
        if (!dialogo.open) break;
        progreso.textContent = `En curso · ${paso.titulo}`;
        paso.actualizar('ejecutando');
        try {
          const extra = paso.id === 'correo' ? adjuntos : paso.id.startsWith('pdf_') || paso.id === 'escritura' ? {sintesis} : {};
          const datos = await solicitar(paso.id, extra);
          paso.actualizar(datos.estado, datos.mensaje);
          if (datos.estado === 'aviso') observaciones++;
          if (datos.estado === 'error') errores++;
          if (datos.sintesis) sintesis = datos.sintesis;
          if (datos.pdf) {
            const tipo = paso.id.slice(4);
            adjuntos[paso.id] = datos.pdf;
            adjuntos[`firma_${tipo}`] = datos.firma;
            agregarDescarga(paso.fila, tipo, datos.pdf);
          }
        } catch (error) {
          errores++;
          paso.actualizar('error', error.message);
          if (error.estado === 403) throw error;
        }
      }
      const termina = dialogo.open ? 'Prueba terminada' : 'Prueba detenida';
      progreso.textContent = `${termina} · ${observaciones} observaciones · ${errores} errores`;
    } catch (error) {
      progreso.textContent = error.message;
      resultado.textContent = error.message;
    } finally {
      selector.disabled = boton.disabled = false;
    }
  });
})();
