const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {webcrypto} = require('node:crypto');

function pantalla() {
    const elementos = new Map();
    const guardado = new Map();
    const llamadas = [];
    let respuestas = [];
    function el(id) {
        if (!elementos.has(id)) elementos.set(id, {value:'', dataset:{saldo:'/saldo/'}, textContent:'', hidden:false,
            classList:{toggle(){}}, eventos:{}, addEventListener(tipo, fn){this.eventos[tipo] = fn;}});
        return elementos.get(id);
    }
    const contexto = {window:{}, document:{getElementById:el}, crypto:webcrypto, FormData, JSON, Number, Error,
        sessionStorage:{getItem:k=>guardado.get(k), setItem:(k,v)=>guardado.set(k,v), removeItem:k=>guardado.delete(k)},
        fetch:async (url, opciones)=>{llamadas.push({url,opciones});const respuesta=respuestas.shift();if (respuesta instanceof Error) throw respuesta;return {ok:respuesta.status !== 'error', json:async()=>respuesta};}};
    vm.runInNewContext(fs.readFileSync('static/js/recepcion_donaciones.js','utf8'), contexto);
    const pago = contexto.window.crearPagoDonaciones({actualizar(){}, url:'/confirmar/', csrf:'token'});
    return {el,pago,llamadas,responder(...datos){respuestas.push(...datos);}, async saldo(valor) {
        respuestas.push({status:'success',saldo:String(valor)});
        await el('hpa-donacion-reintentar').eventos.click();
    }};
}

test('saldo suficiente y motivo son necesarios; importes individual y familiar son fijos',async()=>{
    const p=pantalla();
    await p.saldo(150);
    assert.equal(p.pago.actualizar(true,'individual',true),false);
    p.el('hpa-donacion-motivo').value='Apoyo';
    assert.equal(p.pago.actualizar(true,'individual',true),true);
    assert.equal(p.pago.actualizar(true,'familiar',true),false);
    assert.match(p.el('hpa-donacion-aviso').textContent,/insuficiente/);
    assert.match(p.el('hpa-donacion-importe').textContent,/200/);
    assert.equal(p.pago.actualizar(true,'individual',false),false);
});

test('saldo agotado y error de consulta bloquean el apoyo',async()=>{
    const p=pantalla();
    await p.saldo(0);
    p.el('hpa-donacion-motivo').value='Apoyo';
    assert.equal(p.pago.actualizar(true,'individual',true),false);
    assert.match(p.el('hpa-donacion-aviso').textContent,/agotado/);
    p.responder(new Error('sin red'));
    await p.el('hpa-donacion-reintentar').eventos.click();
    assert.equal(p.pago.actualizar(true,'individual',true),false);
    assert.equal(p.el('hpa-donacion-reintentar').hidden,false);
});

test('reintento tras pérdida de red conserva la misma clave y actualiza el saldo',async()=>{
    const p=pantalla();
    await p.saldo(300);
    p.el('hpa-donacion-motivo').value='Apoyo';
    p.pago.actualizar(true,'individual',true);
    const datos=()=>{const d=new FormData();d.set('paciente_id','1');return d;};
    p.responder(new Error('sin red'));
    await assert.rejects(()=>p.pago.confirmar(datos()),/no se repetirá/);
    const primera=p.llamadas[1].opciones.body.get('clave_donacion');
    p.responder({status:'success',cita_id:1,saldo_donaciones:'200.00'});
    const cita=await p.pago.confirmar(datos());
    assert.equal(cita.cita_id,1);
    assert.equal(p.llamadas[2].opciones.body.get('clave_donacion'),primera);
    assert.equal(p.llamadas[2].opciones.body.get('metodo_pago_presencial'),'donacion');
    assert.equal(p.pago.actualizar(true,'familiar',true),true);
});
