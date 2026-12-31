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

test('el panel muestra el desglose de la sesión suelta según la modalidad', () => {
  const precios = plantilla.slice(plantilla.indexOf('function calcularPrecioFrontend('),
    plantilla.indexOf('function confirmarCitaTectum()'));
  const elementos = new Map();
  const sandbox = {
    document: {getElementById(id) {
      if (!elementos.has(id)) elementos.set(id, {});
      return elementos.get(id);
    }},
    window: {tipoServicioAgendado: 'individual', modalidadSeleccionada: 'En línea'},
    PRECIOS_CONFIG: {
      individual_hope: {
        'En línea': {subtotal: 120, comision: 11, total: 131},
        'Presencial': {subtotal: 150, comision: 13, total: 163},
      },
      persona_hope: 120,
      comision_fija_hope: '4.64',
      proporcion_neta_hope: '0.95418',
    },
  };
  runInNewContext(precios + '\nactualizarResumenPrecio();', sandbox);
  assert.match(elementos.get('precio-dinamico').innerHTML, /\$131\.00/);
  assert.match(elementos.get('desglose-precio').innerHTML, /\$120\.00 de sesión/);
  assert.match(elementos.get('desglose-precio').innerHTML, /\$11\.00 de comisión de plataforma/);
  sandbox.window.modalidadSeleccionada = 'Presencial';
  sandbox.actualizarResumenPrecio();
  assert.match(elementos.get('precio-dinamico').innerHTML, /\$163\.00/);
  assert.match(elementos.get('desglose-precio').innerHTML, /\$13\.00 de comisión de plataforma/);

  sandbox.window.tipoServicioAgendado = 'pareja';
  sandbox.window.integrantesFamilia = 5;
  sandbox.actualizarResumenPrecio();
  assert.match(elementos.get('precio-dinamico').innerHTML, /\$257\.00/);
  assert.match(elementos.get('desglose-precio').innerHTML, /\$240\.00 de sesión/);

  sandbox.window.tipoServicioAgendado = 'familiar';
  sandbox.window.integrantesFamilia = 3;
  sandbox.actualizarResumenPrecio();
  assert.match(elementos.get('precio-dinamico').innerHTML, /\$383\.00/);
  assert.match(elementos.get('desglose-precio').innerHTML, /\$23\.00 de comisión de plataforma/);
});

test('el plan muestra el subtotal de las cuatro sesiones y una sola comisión', () => {
  const fuente = readFileSync('static/js/plan_mensual.js', 'utf8');
  const precios = fuente.slice(fuente.indexOf('function mostrarPrecioPlan('),
    fuente.indexOf('function presentarPlan('));
  const elementos = new Map();
  const sandbox = {
    moneda: valor => '$' + Number(valor).toFixed(2) + ' MXN',
    $(id) {
      if (!elementos.has(id)) elementos.set(id, {});
      return elementos.get(id);
    },
  };
  runInNewContext(precios, sandbox);
  sandbox.mostrarPrecioPlan({monto: '550.00', subtotal: 520, comision: 30});
  assert.equal(elementos.get('total').textContent, '$550.00 MXN');
  assert.match(elementos.get('por-sesion').textContent, /\$130\.00 MXN por sesión/);
  assert.match(elementos.get('por-sesion').textContent, /\$520\.00 MXN de sesiones \+ \$30\.00 MXN/);

  sandbox.mostrarPrecioPlan({monto: '520.00', subtotal: null, comision: null});
  assert.equal(elementos.get('total').textContent, '$520.00 MXN');
  assert.equal(elementos.get('por-sesion').textContent, '$130.00 MXN por sesión');
});
