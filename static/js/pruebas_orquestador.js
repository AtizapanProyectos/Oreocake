(() => {
  'use strict';
  const form = document.getElementById('oc-preview-form');
  if (!form) return;

  const selector = document.getElementById('oc-preview-cita');
  const boton = document.getElementById('oc-preview-run');
  const resultado = document.getElementById('oc-preview-result');

  async function pedir(url, opciones) {
    const respuesta = await fetch(url, {credentials: 'same-origin', ...opciones});
    if (!respuesta.headers.get('content-type')?.includes('application/json')) {
      throw new Error('La sesión o conexión no está disponible.');
    }
    const datos = await respuesta.json();
    if (!respuesta.ok) throw new Error(datos.mensaje || 'No se pudo completar la solicitud.');
    return datos;
  }

  function texto(etiqueta, contenido) {
    const elemento = document.createElement(etiqueta);
    elemento.textContent = contenido;
    return elemento;
  }

  pedir(form.dataset.recientes).then(({citas}) => {
    const inicial = new Option(citas.length ? 'Elige una cita' : 'No hay citas recientes disponibles', '');
    selector.replaceChildren(inicial, ...citas.map(cita => new Option(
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
    const cuerpo = new URLSearchParams(new FormData(form));
    selector.disabled = boton.disabled = true;
    resultado.textContent = 'Simulando el flujo…';
    try {
      const url = form.dataset.simular.replace(/\/0\/$/, `/${encodeURIComponent(selector.value)}/`);
      const datos = await pedir(url, {method: 'POST', body: cuerpo,
        headers: {'X-CSRFToken': cuerpo.get('csrfmiddlewaretoken')}});
      const lista = document.createElement('ul');
      lista.append(...datos.pasos.map(paso => texto('li', paso)));
      resultado.replaceChildren(texto('p', `Cita #${datos.cita} · Revisión programada ${datos.revision}`),
        texto('p', datos.material), texto('p', datos.nota), texto('p', datos.ipp), lista);
    } catch (error) {
      resultado.textContent = error.message;
    } finally {
      selector.disabled = boton.disabled = false;
    }
  });
})();
