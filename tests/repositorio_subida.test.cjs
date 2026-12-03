const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');
const script = fs.readFileSync(path.join(__dirname, '../static/js/repositorio_subida.js'), 'utf8');

function iniciar() {
  const elementos = new Map();
  const xhrs = [];
  const controles = [];
  const el = id => {
    if (!elementos.has(id)) elementos.set(id, {
      value: '', textContent: '', hidden: true, disabled: false, dataset: {}, files: [],
      scrollIntoView() {},
      setAttribute(nombre, valor) { this[nombre] = valor; },
      removeAttribute(nombre) { delete this[nombre]; }
    });
    return elementos.get(id);
  };
  const form = el('formSubirDocumento');
  form.dataset.uploadUrl = '/api/repositorio-clinico/subir/';
  form.reportValidity = () => true;
  form.querySelectorAll = () => controles;
  form.querySelector = () => ({value: 'csrf-prueba'});
  for (const id of ['selectCategoriaDoc', 'inputTituloDoc', 'selectConsultante', 'fileInputDoc']) controles.push(el(id));
  el('selectCategoriaDoc').value = 'otros';
  el('inputTituloDoc').value = 'Documento de prueba';
  el('selectConsultante').value = '12';
  el('fileInputDoc').files = [{name:'prueba.txt',size:100}];
  class XHR {
    constructor() { this.upload = {}; this.headers = {}; xhrs.push(this); }
    open(method, url, async) { Object.assign(this, {method, url, async}); }
    setRequestHeader(nombre, valor) { this.headers[nombre] = valor; }
    send(datos) { this.datos = datos; }
    getResponseHeader() { return 'abc123'; }
  }
  const contexto = { window: {}, document: {getElementById:el}, XMLHttpRequest:XHR, FormData:Map };
  // FormData.append conserva la interfaz real sin necesitar un archivo del SO.
  contexto.FormData = class extends Map { append(k,v) { this.set(k,v); } };
  vm.runInNewContext(script, contexto);
  return {el, contexto, xhrs, enviar:() => contexto.guardarDocumentoRepositorio({preventDefault(){}})};
}

test('progreso medido, procesamiento y éxito solo tras confirmación; evita envíos duplicados', () => {
  const app = iniciar();
  app.enviar(); app.enviar();
  assert.equal(app.xhrs.length, 1);
  const xhr = app.xhrs[0];
  assert.equal(xhr.timeout, 120000);
  assert.equal(xhr.async, true);
  assert.equal(xhr.headers['X-CSRFToken'], 'csrf-prueba');
  xhr.upload.onprogress({lengthComputable:true,loaded:37,total:100});
  assert.equal(app.el('repoUploadProgress').value, 37);
  assert.equal(app.el('repoUploadPercent').textContent, '37%');
  xhr.upload.onload();
  assert.equal(app.el('repoUploadStatus').dataset.state, 'processing');
  assert.equal(app.contexto.window.repoSubidaCompletada, false);
  xhr.status = 200;
  xhr.responseText = JSON.stringify({status:'success',aviso:'Archivo conservado sin índice.'});
  xhr.onload();
  assert.equal(app.el('repoUploadStatus').dataset.state, 'success');
  assert.match(app.el('repoUploadMessage').textContent, /Carga completada.*sin índice/);
  assert.equal(app.el('repoUploadSpinner').hidden, true);
  assert.equal(app.el('repoUploadRefresh').hidden, false);
  app.enviar();
  assert.equal(app.xhrs.length, 1);
});

test('sin tamaño computable muestra progreso indeterminado', () => {
  const app = iniciar(); app.enviar();
  app.xhrs[0].upload.onprogress({lengthComputable:false});
  assert.equal(app.el('repoUploadProgress').value, undefined);
  assert.match(app.el('repoUploadPercent').textContent, /no disponible/);
});

test('errores HTTP y respuestas HTML se muestran sin borrar archivo ni formulario', () => {
  for (const status of [400,403,413,500,502,504,200]) {
    const app = iniciar(); app.enviar();
    Object.assign(app.xhrs[0], {status,responseText:'<html>Error de proxy</html>'});
    app.xhrs[0].onload();
    assert.equal(app.el('repoUploadStatus').dataset.state, 'error');
    assert.equal(app.el('btnGuardarDoc').disabled, false);
    assert.equal(app.el('fileInputDoc').files[0].name, 'prueba.txt');
    assert.equal(app.el('inputTituloDoc').value, 'Documento de prueba');
    assert.match(app.el('repoUploadMessage').textContent, /Referencia: abc123/);
  }
});

test('errores de red, timeout y aborto liberan controles y permiten reintentar', () => {
  for (const evento of ['onerror', 'ontimeout', 'onabort']) {
    const app = iniciar(); app.enviar();
    app.xhrs[0][evento]();
    assert.equal(app.contexto.window.repoSubidaActiva, false);
    assert.equal(app.el('fileInputDoc').disabled, false);
    assert.equal(app.el('repoUploadSpinner').hidden, true);
    app.enviar();
    assert.equal(app.xhrs.length, 2);
  }
});

test('archivo demasiado grande se rechaza antes de transferir; permite notas sin adjunto', () => {
  const app = iniciar();
  app.el('fileInputDoc').files[0].size = 10 * 1024 * 1024 + 1;
  app.enviar();
  assert.equal(app.xhrs.length, 0);
  assert.match(app.el('repoUploadMessage').textContent, /10 MB/);
  app.el('fileInputDoc').files = [];
  app.enviar();
  assert.equal(app.xhrs.length, 1);
  assert.equal(app.xhrs[0].datos.has('archivo'), false);
});
