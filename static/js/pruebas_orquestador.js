(() => {
  'use strict';
  const buscar = id => document.getElementById(id);
  const form = buscar('oc-preview-form');
  if (!form) return;
  const selector = buscar('oc-preview-cita');
  const boton = buscar('oc-preview-run');
  const confirmar = buscar('oc-preview-confirmar');
  const resultado = buscar('oc-preview-result');
  const dialogo = buscar('oc-preview-dialog');
  const sesion = buscar('oc-preview-sesion');
  const progreso = buscar('oc-preview-progreso');
  const lista = buscar('oc-preview-etapas');
  const terminales = new Set(['completado', 'bloqueado', 'revision_manual', 'espera_dependencia', 'espera_reintento']);
  let intento = 0;

  async function pedir(url, opciones) {
    const respuesta = await fetch(url, {credentials: 'same-origin', cache: 'no-store', ...opciones,
      headers: {'Accept': 'application/json', ...opciones?.headers}});
    const json = respuesta.headers.get('content-type')?.includes('application/json');
    const datos = json ? await respuesta.json() : {};
    if (!respuesta.ok || !json) {
      const mensaje = respuesta.status === 403 ? 'Recarga el panel para actualizar el acceso.'
        : 'El servidor devolvió una respuesta inesperada.';
      throw new Error(`${datos.mensaje || mensaje} (HTTP ${respuesta.status})`);
    }
    return datos;
  }

  function texto(etiqueta, valor) {
    const elemento = document.createElement(etiqueta);
    elemento.textContent = valor;
    return elemento;
  }

  function pintar(fila) {
    progreso.textContent = [fila.estado_label, fila.siguiente, fila.mensaje].filter(Boolean).join(' · ');
    lista.replaceChildren(...fila.pasos.map(paso => {
      const elemento = document.createElement('li');
      elemento.dataset.estado = paso.error ? 'error' : paso.estado;
      const estado = texto('span', paso.estado_label);
      estado.className = 'oc-etapa-estado';
      elemento.append(texto('strong', paso.etiqueta), estado);
      if (paso.mensaje) elemento.append(texto('p', paso.mensaje));
      if (paso.accion) elemento.append(texto('p', paso.accion));
      return elemento;
    }));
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

  form.addEventListener('submit', evento => {
    evento.preventDefault();
    if (!selector.value || boton.disabled || dialogo.open) return;
    intento++;
    lista.replaceChildren();
    confirmar.hidden = false;
    confirmar.disabled = false;
    sesion.textContent = selector.selectedOptions[0].textContent;
    progreso.textContent = 'La ejecución genera los reportes de esta cita y los envía al paciente y al psicólogo.';
    dialogo.showModal();
  });

  confirmar.addEventListener('click', async () => {
    if (confirmar.disabled || !selector.value) return;
    confirmar.disabled = true;
    const actual = intento;
    const id = encodeURIComponent(selector.value);
    const ruta = url => url.replace(/\/0\/$/, `/${id}/`);
    progreso.textContent = 'Registrando la cita en el orquestador…';
    try {
      const cola = await pedir(ruta(form.dataset.ejecutar), {method: 'POST',
        headers: {'X-CSRFToken': new FormData(form).get('csrfmiddlewaretoken')},
        body: new URLSearchParams({tipo: 'completo'})});
      if (!dialogo.open || actual !== intento) return;
      confirmar.hidden = true;
      progreso.textContent = cola.mensaje;
      if (cola.estado === 'entregado') return;
      for (let consulta = 0; consulta < 80 && dialogo.open && actual === intento; consulta++) {
        const {fila} = await pedir(ruta(form.dataset.avance));
        if (!dialogo.open || actual !== intento) return;
        pintar(fila);
        if (terminales.has(fila.estado)) return;
        await new Promise(resolve => setTimeout(resolve, 2500));
      }
      if (dialogo.open && actual === intento) progreso.textContent = 'El orquestador sigue trabajando. Puedes revisar el avance desde la cita.';
    } catch (error) {
      if (dialogo.open && actual === intento) progreso.textContent = error.message;
    } finally {
      if (actual === intento) confirmar.disabled = false;
    }
  });
})();
