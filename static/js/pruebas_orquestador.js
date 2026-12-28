(() => {
  'use strict';
  const buscar = id => document.getElementById(id);
  const form = buscar('oc-preview-form');
  if (!form) return;
  const selector = buscar('oc-preview-cita');
  const proveedor = buscar('oc-preview-proveedor');
  const boton = buscar('oc-preview-run');
  const confirmar = buscar('oc-preview-confirmar');
  const resultado = buscar('oc-preview-result');
  const dialogo = buscar('oc-preview-dialog');
  const sesion = buscar('oc-preview-sesion');
  const progreso = buscar('oc-preview-progreso');
  const lista = buscar('oc-preview-etapas');
  const terminales = new Set(['completado', 'bloqueado', 'revision_manual', 'espera_dependencia', 'espera_reintento']);
  let intento = 0;
  let probandoGemini = false;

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

  function actualizarSeleccion() {
    const gemini = proveedor.value === 'gemini';
    selector.hidden = buscar('oc-preview-cita-label').hidden = gemini;
    boton.disabled = gemini ? probandoGemini : !selector.value;
    boton.textContent = gemini ? 'Probar bitácora con Gemini' : 'Abrir flujo real';
    resultado.replaceChildren();
  }
  selector.addEventListener('change', actualizarSeleccion);
  proveedor.addEventListener('change', actualizarSeleccion);

  form.addEventListener('submit', evento => {
    evento.preventDefault();
    if (proveedor.value === 'gemini') {
      probarGemini();
      return;
    }
    if (!selector.value || boton.disabled || dialogo.open) return;
    intento++;
    lista.replaceChildren();
    confirmar.hidden = false;
    confirmar.disabled = false;
    sesion.textContent = selector.selectedOptions[0].textContent;
    progreso.textContent = proveedor.value === 'groq'
      ? 'El maestro usará Groq para preparar la bitácora y los reportes de la cita, y enviará los reportes a sus destinatarios.'
      : 'La ejecución genera los reportes de esta cita y los envía al paciente y al psicólogo.';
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
        body: new URLSearchParams({tipo: 'completo', proveedor: proveedor.value})});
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

  const dialogoGemini = buscar('oc-gemini-dialog');
  const estadoGemini = buscar('oc-gemini-estado');
  const resultadoGemini = buscar('oc-gemini-resultado');

  async function probarGemini() {
    if (probandoGemini || dialogoGemini.open) return;
    probandoGemini = true;
    actualizarSeleccion();
    resultadoGemini.replaceChildren();
    estadoGemini.textContent = 'Enviando el ejercicio ficticio a Gemini…';
    dialogoGemini.showModal();

    try {
      const datos = await pedir(form.dataset.gemini, {method: 'POST',
        headers: {'X-CSRFToken': new FormData(form).get('csrfmiddlewaretoken')}});
      const apartados = [
        ['1. ¿Cómo llega el paciente?', datos.bitacora.como_llega],
        ['2. Notas privadas del desarrollo', datos.bitacora.notas_sesion],
        ['3. ¿Qué se llevó de la sesión?', datos.bitacora.aprendizaje_paciente],
        ['4. Cierre y recomendaciones', 'Cierre: ' + (datos.bitacora.como_se_va || 'Sin evidencia en el ejercicio.') +
          '\n\nRecomendaciones: ' + (datos.bitacora.recomendaciones || 'Sin evidencia en el ejercicio.')],
        ['Análisis para el psicólogo', datos.psicologo.apoyo_ultima_sesion],
        ['Acuerdos para el paciente', [datos.paciente.objetivo_tarea, datos.paciente.recomendaciones].filter(Boolean).join('\n\n')],
      ];
      for (const [titulo, contenido] of apartados) {
        const apartado = document.createElement('section');
        apartado.append(texto('h3', titulo), texto('p', contenido || 'Sin evidencia en el ejercicio.'));
        resultadoGemini.append(apartado);
      }
      const fuente = document.createElement('details');
      fuente.append(texto('summary', 'Ver transcripción ficticia'), texto('p', datos.transcripcion));
      resultadoGemini.append(fuente);
      estadoGemini.textContent = 'Respuesta validada de Gemini para el ejercicio ficticio.';
    } catch (error) {
      estadoGemini.textContent = error.message;
    } finally {
      probandoGemini = false;
      actualizarSeleccion();
    }
  }
})();
