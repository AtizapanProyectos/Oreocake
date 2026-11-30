const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const template = fs.readFileSync(path.join(__dirname, '../templates/detalle_paciente.html'), 'utf8');
const code = template.slice(template.indexOf('    function generarBitacoraDesdeMeet('),
    template.indexOf('    function abrirWizard('));

function panel({confirmar = true, cookie = 'csrftoken=token-cookie', respuesta, fallo} = {}) {
    const result = {style: {display: 'none'}, firstElementChild: {textContent: ''}};
    const button = {disabled: false, innerHTML: 'Generar bitácora', style: {}};
    const requests = [];
    const timers = [];
    let reloads = 0;
    const context = {
        TypeError,
        confirm: () => confirmar,
        console: {error() {}},
        document: {
            cookie,
            getElementById: () => ({querySelector: () => result}),
            querySelector: () => ({value: 'token-formulario'}),
        },
        window: {location: {reload() {reloads++;}}},
        setTimeout(callback, delay) {timers.push({callback, delay});},
        async fetch(url, options) {
            requests.push({url, options});
            if (fallo) throw fallo;
            return respuesta || {
                ok: true, status: 200,
                json: async () => ({status: 'success', message: 'Solicitud registrada en el centro de orquestación.'}),
            };
        },
    };
    vm.runInNewContext(code, context);
    return {button, result, requests, timers, context,
        ejecutar: () => context.generarBitacoraDesdeMeet(123, button),
        reloads: () => reloads};
}

test('cancelar no envía solicitudes ni deshabilita el botón', async () => {
    const p = panel({confirmar: false});
    await p.ejecutar();
    assert.equal(p.requests.length, 0);
    assert.equal(p.button.disabled, false);
});

test('envía POST con CSRF de cookie y sesión; muestra solicitud registrada y recarga', async () => {
    const p = panel();
    const proceso = p.ejecutar();
    assert.equal(p.button.disabled, true);
    await proceso;
    assert.equal(p.requests.length, 1);
    const {url, options} = p.requests[0];
    assert.equal(url, '/generar-bitacora-meet-ia/123/');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.headers['X-CSRFToken'], 'token-cookie');
    assert.match(p.button.innerHTML, /Solicitud enviada/);
    assert.doesNotMatch(p.button.innerHTML, /Bitácora Creada/);
    assert.match(p.result.firstElementChild.textContent, /Solicitud registrada/);
    assert.equal(p.result.style.display, 'block');
    assert.equal(p.timers[0].delay, 1500);
    p.timers[0].callback();
    assert.equal(p.reloads(), 1);
});

test('usa el token del formulario cuando no hay cookie CSRF', async () => {
    const p = panel({cookie: ''});
    await p.ejecutar();
    assert.equal(p.requests[0].options.headers['X-CSRFToken'], 'token-formulario');
});

test('muestra rechazo del servidor como texto y permite reintentar sin recargar', async () => {
    const p = panel({respuesta: {ok: false, status: 403,
        json: async () => ({status: 'error', message: 'No autorizado para esta sesión. <detalle>'})}});
    await p.ejecutar();
    assert.equal(p.result.firstElementChild.textContent, 'No autorizado para esta sesión. <detalle>');
    assert.equal(p.button.disabled, false);
    assert.match(p.button.innerHTML, /Reintentar/);
    assert.equal(p.timers.length, 0);
    await p.ejecutar();
    assert.equal(p.requests.length, 2);
});

test('un error clínico con HTTP 200 también permite reintentar', async () => {
    const p = panel({respuesta: {ok: true, status: 200,
        json: async () => ({status: 'error', message: 'Notas todavía no disponibles.'})}});
    await p.ejecutar();
    assert.equal(p.result.firstElementChild.textContent, 'Notas todavía no disponibles.');
    assert.equal(p.button.disabled, false);
    assert.equal(p.timers.length, 0);
});

test('distingue respuestas HTML, sesión vencida y fallo de red', async () => {
    for (const [opciones, mensaje] of [
        [{respuesta: {ok: false, status: 403, json: async () => {throw new SyntaxError();}}}, /HTTP 403/],
        [{respuesta: {redirected: true}}, /Tu sesión terminó/],
        [{fallo: new TypeError('Failed to fetch')}, /Error de conexión/],
    ]) {
        const p = panel(opciones);
        await p.ejecutar();
        assert.match(p.result.firstElementChild.textContent, mensaje);
        assert.equal(p.button.disabled, false);
        assert.equal(p.result.style.display, 'block');
        assert.equal(p.timers.length, 0);
    }
});
