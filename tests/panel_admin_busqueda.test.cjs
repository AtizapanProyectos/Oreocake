const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const template = fs.readFileSync(path.join(__dirname, '../templates/panel_admin.html'), 'utf8');
const script = template.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
const cita = (title, psicologo, estado = 'Confirmada') => ({
  title, start: '2026-12-03T10:00:00',
  extendedProps: { psicologo, estado }
});

function iniciar(citas) {
  const elementos = new Map();
  const timers = new Map();
  let iniciarDOM, polling, calendar, respuesta;
  let timerId = 0, solicitudes = 0;
  const document = {
    getElementById(id) {
      if (!elementos.has(id)) elementos.set(id, {
        value: '', addEventListener(tipo, fn) { this[tipo] = fn; }
      });
      return elementos.get(id);
    },
    addEventListener(tipo, fn) { if (tipo === 'DOMContentLoaded') iniciarDOM = fn; }
  };
  class Calendar {
    constructor(el, opciones) { this.opciones = opciones; this.recargas = 0; calendar = this; }
    render() { this.cargar(); }
    cargar() { this.opciones.events({}, eventos => { this.eventos = Array.from(eventos); }); }
    refetchEvents() { this.recargas++; this.cargar(); }
    // No setProp ni removeAllEvents: el filtro debe entregar los datos en una sola carga.
  }
  vm.runInNewContext(script.replace(/\{\{ citas_json[^}]*\}\}/, JSON.stringify(citas)), {
    document,
    window: { innerWidth: 1200, addEventListener() {} },
    FullCalendar: { Calendar },
    setTimeout(fn, ms) { assert.equal(ms, 200); timers.set(++timerId, fn); return timerId; },
    clearTimeout(id) { timers.delete(id); },
    setInterval(fn) { polling = fn; },
    fetch: async () => { solicitudes++; return { json: async () => respuesta }; },
    Notification: { permission: 'denied' }
  });
  iniciarDOM();
  return {
    calendar,
    escribir(valor) {
      const input = document.getElementById('search-citas');
      input.value = valor;
      input.input();
    },
    esperar() { const pendientes = Array.from(timers.values()); timers.clear(); pendientes.forEach(fn => fn()); },
    async actualizar(citas_json) {
      respuesta = { citas_json };
      polling();
      await new Promise(resolve => setImmediate(resolve));
    },
    solicitudes: () => solicitudes,
    titulos: () => calendar.eventos.map(evento => evento.title)
  };
}

test('escritura rápida: una recarga local para 10 000 citas, sin mutaciones por evento', () => {
  const app = iniciar(Array.from({ length: 10000 }, (_, i) => cita(`Paciente ${i}`, 'Ana')));
  for (const term of ['P', 'Pa', 'Paciente', 'Paciente 9999']) app.escribir(term);
  assert.equal(app.calendar.recargas, 0);
  app.esperar();
  assert.equal(app.calendar.recargas, 1);
  assert.deepEqual(app.titulos(), ['Paciente 9999']);
  assert.equal(app.solicitudes(), 0);
});

test('mantiene búsqueda por paciente, especialista y estado sin distinguir mayúsculas', () => {
  const app = iniciar([cita('Lucía Pérez', 'Ana'), cita('Pedro', 'José', 'Pendiente')]);
  for (const [term, esperado] of [['LUCÍA', ['Lucía Pérez']], ['josé', ['Pedro']],
    ['PENDIENTE', ['Pedro']], ['inexistente', []], ['', ['Lucía Pérez', 'Pedro']]]) {
    app.escribir(term);
    app.esperar();
    assert.deepEqual(app.titulos(), esperado);
  }
  const recargas = app.calendar.recargas;
  app.escribir('');
  app.esperar();
  assert.equal(app.calendar.recargas, recargas);
});

test('actualización automática mantiene filtro y compara total original, no resultados visibles', async () => {
  const originales = [cita('Lucía', 'Ana'), cita('Pedro', 'José')];
  const app = iniciar(originales);
  app.escribir('Ana');
  app.esperar();
  await app.actualizar(originales);
  assert.equal(app.calendar.recargas, 1);
  await app.actualizar([...originales, cita('Laura', 'Ana')]);
  assert.deepEqual(app.titulos(), ['Lucía', 'Laura']);
  assert.equal(app.calendar.recargas, 2);
  app.calendar.cargar(); // Al navegar de fecha o vista se conserva el filtro.
  assert.deepEqual(app.titulos(), ['Lucía', 'Laura']);
  app.escribir('');
  app.esperar();
  assert.deepEqual(app.titulos(), ['Lucía', 'Pedro', 'Laura']);
});

test('soporta calendario vacío y datos opcionales ausentes', () => {
  for (const datos of [[], [{ title: 'Sin asignar', start: '2026-12-03' }]]) {
    const app = iniciar(datos);
    app.escribir('no existe');
    app.esperar();
    assert.deepEqual(app.titulos(), []);
    app.escribir('');
    app.esperar();
    assert.equal(app.calendar.eventos.length, datos.length);
  }
});
