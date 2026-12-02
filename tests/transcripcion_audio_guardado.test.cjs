const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

function cliente(respuestas) {
    const llamadas = [], window = {};
    vm.runInNewContext(fs.readFileSync('static/js/transcripcion_audio_guardado.js', 'utf8'), {
        window, document:{cookie:'csrftoken=token'}, AbortSignal,
        setTimeout:fn=>fn(),
        fetch:async (url, opciones)=>{
            llamadas.push({url, opciones});
            const dato = respuestas.shift();
            if (!dato) throw Error('Petición inesperada');
            return {ok:dato.ok !== false, headers:{get:()=> 'application/json'}, json:async()=>dato};
        },
    });
    return {ejecutar:window.HopeAudioGuardado, llamadas};
}
const estado = (paso, completa = false) => ({version_audio:'sesion.wav', paso,
    segundos:paso*60, completa, transcripcion:completa ? 'Texto recuperado' : ''});
(async () => {
    const c = cliente([estado(1), estado(2), estado(3, true)]), avances=[];
    const datos = await c.ejecutar('/transcribir', 'sesion.wav', t=>avances.push(t), ()=>true);
    assert.equal(datos.transcripcion, 'Texto recuperado');
    assert.deepEqual(c.llamadas.slice(1).map(l=>JSON.parse(l.opciones.body).paso), [1,2]);
    assert.equal(c.llamadas[1].opciones.headers['X-CSRFToken'], 'token');
    assert.equal(avances.length, 2);
    const pausa = cliente([estado(2)]);
    assert.equal((await pausa.ejecutar('/transcribir', 'sesion.wav', ()=>{}, ()=>false)).pausada, true);
    assert.equal(pausa.llamadas.length, 1);
    const cuota = cliente([estado(0), {ok:false, mensaje:'Cuota alcanzada: reintenta en 120 segundos'}]);
    await assert.rejects(cuota.ejecutar('/transcribir', 'sesion.wav', ()=>{}, ()=>true), /Cuota alcanzada/);
    assert.equal(cuota.llamadas.length, 2); // Sin bucle de reintentos ni cobros repetidos.
    const cambio = cliente([estado(0)]);
    await assert.rejects(cambio.ejecutar('/transcribir', 'otra.wav', ()=>{}, ()=>true), /audio cambió/);
    console.log('OK: recuperación reanudable, pausa, cuotas y cambio de audio.');
})().catch(error=>{console.error(error);process.exitCode=1;});
