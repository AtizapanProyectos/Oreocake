const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const test = require('node:test');
const {runInNewContext} = require('node:vm');

const plantilla = readFileSync('templates/panel_generico.html', 'utf8');
const logicaConfirmacion = plantilla.slice(plantilla.indexOf('function datosCitaPayPal()'),
  plantilla.indexOf('// 4/11/2026 — TRANSFERENCIA'));
const logicaPaypal = plantilla.slice(plantilla.indexOf('// --- PAYPAL SMART BUTTONS ---'),
  plantilla.indexOf("window.modalidadSeleccionada = 'En línea'; // Por defecto"));

test('el panel de HOPE reserva y confirma PayPal mediante el servidor', async () => {
  const solicitudes = [];
  const elementos = new Map();
  const fechas = {fechaSeleccionada: '2027-01-04', horaSeleccionada: '10:00 AM',
    modalidadSeleccionada: 'Presencial', tipoServicioAgendado: 'individual'};
  let botones;
  const sandbox = {
    FormData, window: fechas, console,
    document: {
      addEventListener: (_evento, fn) => fn(),
      getElementById(id) {
        if (!elementos.has(id)) elementos.set(id, {style: {}, remove() {}, value: 'Bien'});
        return elementos.get(id);
      },
    },
    paypal: {Buttons(config) { botones = config; return {render: async () => {}}; }},
    getCookie: () => 'csrf-prueba',
    mostrarCarga() {}, ocultarCarga() {}, mostrarDonacionTerapia() {},
    mostrarErrorCita(mensaje) { assert.fail(mensaje); },
    async fetch(url, opciones) {
      solicitudes.push([url, Object.fromEntries(opciones.body), opciones.headers['X-CSRFToken']]);
      const resultado = url === 'crear_orden_cita_paypal'
        ? {status: 'success', orden: 'ORDENPRUEBA'}
        : {status: 'success', estado: 'Confirmada', modalidad: 'Presencial', pase_url: '/pase-prueba/'};
      return {ok: true, json: async () => resultado};
    },
  };
  runInNewContext((logicaConfirmacion + logicaPaypal).replaceAll(/\{% url '([^']+)' %\}/g, '$1'), sandbox);
  const orden = await botones.createOrder();
  assert.equal(orden, 'ORDENPRUEBA');
  await botones.onApprove({orderID: orden}, {});
  await botones.onCancel({orderID: orden});
  assert.deepEqual(solicitudes.map(s => s[0]), [
    'crear_orden_cita_paypal', 'capturar_orden_cita_paypal', 'cancelar_reserva_paypal',
  ]);
  assert.equal(solicitudes[0][1].modalidad, 'Presencial');
  assert.deepEqual(solicitudes[1][1], {orden});
  assert.deepEqual(solicitudes[2][1], {orden});
  assert.ok(solicitudes.every(s => s[2] === 'csrf-prueba'));
  assert.equal(elementos.get('btn-descargar-pase-exito').href, '/pase-prueba/');
});

test('el plan mensual reserva, crea y confirma una sola orden mediante Django', async () => {
  const planMensual = readFileSync('static/js/plan_mensual.js', 'utf8');
  const logica = planMensual.slice(planMensual.indexOf('async function actualizar('),
    planMensual.indexOf("document.querySelectorAll('[data-pm-abrir]')"));
  const llamadas = [];
  const elementos = new Map();
  let botones;
  const sandbox = {
    window: {paypal: {Buttons(config) { botones = config; return {render: async () => {}}; }}},
    admin: false, paypalRenderizado: false, checkoutEnCurso: false,
    plan: {plan_id: 27, estado: 'reservado'}, espera() {},
    mensaje(texto) { assert.fail(texto); },
    $(id) {
      if (!elementos.has(id)) elementos.set(id, {});
      return elementos.get(id);
    },
    async reservar() {
      llamadas.push(['reservar']);
      return this.plan;
    },
    async api(ruta, datos, post) {
      llamadas.push([ruta, {...datos}, post]);
      if (datos.accion === 'orden') return {plan_id: 27, estado: 'reservado', orden: 'ORDENPLAN'};
      return {plan_id: 27, estado: 'confirmado', orden: 'ORDENPLAN'};
    },
    presentarPlan(data) { sandbox.plan = data; },
  };
  sandbox.reservar = sandbox.reservar.bind(sandbox);
  runInNewContext(logica + '\nrenderPayPal();', sandbox);
  const orden = await botones.createOrder();
  assert.equal(orden, 'ORDENPLAN');
  await botones.onApprove({orderID: orden}, {});
  assert.deepEqual(llamadas, [
    ['reservar'],
    ['actualizar', {plan_id: 27, accion: 'orden'}, true],
    ['actualizar', {plan_id: 27, accion: 'capturar', orden: 'ORDENPLAN'}, true],
  ]);
  assert.equal(sandbox.plan.estado, 'confirmado');
});
