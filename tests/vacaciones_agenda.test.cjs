const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');

// DOM de prueba sin dependencias: ejecuta el controlador real con respuestas HTTP ficticias.
function entorno() {
  const ids = new Map();
  class Elemento {
    constructor(tag) { this.tag=tag;this.children=[];this.dataset={};this.events={};this.className='';this._text='';this._value='';this.disabled=false;this.hidden=false;this.checked=false;this.open=false;
      this.classList={add:(c)=>{this.className+=' '+c;},remove:(c)=>{this.className=this.className.split(' ').filter(x=>x!==c).join(' ');}}; }
    set id(v){this._id=v;ids.set(v,this);} get id(){return this._id;}
    set textContent(v){this._text=String(v);this.children=[];} get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
    set value(v){this._value=String(v);} get value(){return this._value||(this.tag==='select'?this.children[0]?.value||'':'');}
    get options(){return this.children;} get selectedOptions(){return this.children.filter(c=>c.value===this.value);}
    get childElementCount(){return this.children.length;} get lastElementChild(){return this.children.at(-1);}
    append(...items){for(let n of items){if(typeof n==='string')n=Object.assign(new Elemento('#text'),{textContent:n});n.parent=this;this.children.push(n);}}
    prepend(n){n.parent=this;this.children.unshift(n);}
    replaceChildren(...items){this._text='';this.children=[];this.append(...items);}
    remove(){this.parent.children=this.parent.children.filter(n=>n!==this);}
    setAttribute(k,v){this[k]=v;}
    addEventListener(k,fn){(this.events[k]??=[]).push(fn);}
    async emit(k){for(const fn of this.events[k]||[])await fn({preventDefault(){}});}
    querySelectorAll(s){const match=n=>s.startsWith('[data-')?Object.hasOwn(n.dataset,s.slice(6,-1)):n.tag===s;const out=[];for(const c of this.children){if(match(c))out.push(c);out.push(...c.querySelectorAll(s));}return out;}
    querySelector(s){return this.querySelectorAll(s)[0];}
    showModal(){this.open=true;} close(){this.open=false;}
  }
  const document={cookie:'csrftoken=prueba',getElementById:id=>ids.get(id),createElement:t=>new Elemento(t),createElementNS:(_,t)=>new Elemento(t),createTextNode:t=>Object.assign(new Elemento('#text'),{textContent:t})};
  for(const id of ['mes-recepcion','calendario-mes','error-mes','agenda-app','estado','contenido','fecha','vista','psicologo','modalidad','servicio','canceladas','fecha-label','titulo-listado','editor','titulo-editor','campos-editor','motivo','error-editor','confirmacion-editor','guardar','cerrar','icono-editor','form-editor','filtros','historial','dia-anterior','dia-siguiente','ir-hoy']){const n=document.createElement(['vista','servicio','psicologo'].includes(id)?'select':'div');n.id=id;}
  const app=ids.get('agenda-app');app.dataset={datos:'/datos',disponibilidad:'/disponibilidad',candidatos:'/candidatos',ejecutar:'/ejecutar',historial:'/historial',bloqueos:'/bloqueos',previsualizar:'/previsualizar'};
  for(const [id,value,text] of [['vista','dia','Día'],['servicio','individual','Individual'],['psicologo','','Todo el equipo']]){const o=document.createElement('option');o.value=value;o.textContent=text;ids.get(id).append(o);}
  const tramos=[{id:21,fecha:'2026-12-02',fecha_fin:'2026-12-05',dia_completo:true,hora_inicio:null,hora_fin:null,categoria:'vacaciones',motivo:'Vacaciones de diciembre',grupo:'grupo-1',activo:true},{id:22,fecha:'2026-12-20',fecha_fin:null,dia_completo:false,hora_inicio:'14:00',hora_fin:'16:00',categoria:'vacaciones',motivo:'Vacaciones de diciembre',grupo:'grupo-1',activo:true}];
  const bloque={...tramos[0],version:'fila-21',version_grupo:'conjunto-v1',tramos};
  const doctor={id:1,nombre:'Psicóloga de prueba',genero:'Mujer',esta_activo:true,modalidad_atencion:'Mixto',citas:[],libres:{Presencial:{}},carga:{alerta:false},bloqueos:[bloque]};
  const peticiones=[];let fallarGuardado=false,previewDiferida=null;
  const fetch=async(url,options={})=>{
    const ruta=new URL(url).pathname,data=options.body?JSON.parse(options.body):null;peticiones.push({ruta,data});
    if(ruta==='/ejecutar'&&fallarGuardado){fallarGuardado=false;throw new Error('Respuesta perdida');}
    if(ruta==='/previsualizar'&&previewDiferida)return previewDiferida;
    const result=ruta==='/datos'?{psicologos:[doctor]}:ruta==='/bloqueos'?{bloqueos:[bloque],pagina:1,hay_mas:false}:ruta==='/previsualizar'?{citas_pendientes:[{id:1,fecha:'2026-12-03',hora:'10:00',paciente:'Consultante de prueba',estado:'Confirmada'}]}:{};
    return {ok:true,json:async()=>({status:'success',...result})};
  };
  let mes;
  const window={FullCalendar:{Calendar:class {
    constructor(el,opts){mes=opts;}
    render(){}
    refetchEvents(){}
  }}};
  vm.runInNewContext(fs.readFileSync('static/js/recepcion_agenda.js','utf8'),{window,document,fetch,URL,Intl,Date,crypto:{randomUUID},location:{origin:'https://hope.test'},console});
  const settle=async()=>{await new Promise(setImmediate);await new Promise(setImmediate);};
  const botones=n=>n.querySelectorAll('button');
  const pulsar=async(n,text)=>{const b=botones(n).find(b=>b.textContent===text);assert.ok(b,'Botón: '+text);await b.emit('click');await settle();};
  return {mes,ids,app,doctor,peticiones,settle,pulsar,botones,fallar:()=>{fallarGuardado=true;},diferirPreview:()=>{let resolver;previewDiferida=new Promise(r=>{resolver=r;});return resolver;}};
}

test('edita todo el conjunto, conserva versiones y alterna día completo y horarios',async()=>{
  const e=entorno();await e.settle();
  await e.pulsar(e.ids.get('contenido'),'Bloqueos (1)');
  await e.pulsar(e.ids.get('campos-editor'),'Editar conjunto');
  const filas=e.ids.get('campos-editor').querySelectorAll('[data-tramo]');
  assert.equal(filas.length,2);
  assert.equal(filas[0].leer().fecha_fin,'2026-12-05');
  assert.equal(filas[1].leer().fecha,'2026-12-20');
  assert.ok(filas[0].querySelectorAll('input').filter(i=>i.type==='time').every(i=>i.disabled&&!i.required));
  assert.ok(filas[1].querySelectorAll('input').filter(i=>i.type==='time').every(i=>!i.disabled&&i.required));
  assert.match(e.ids.get('campos-editor').textContent,/1 citas o reservas afectadas/);
  e.ids.get('motivo').value='Vacaciones modificadas';
  await e.ids.get('form-editor').emit('submit');await e.settle();
  const guardado=e.peticiones.find(p=>p.ruta==='/ejecutar').data;
  assert.equal(guardado.categoria,'vacaciones');assert.equal(guardado.version_grupo,'conjunto-v1');
  assert.deepEqual(guardado.tramos.map(t=>t.id),[21,22]);
  assert.equal(guardado.tramos[1].hora_inicio,'14:00');
  assert.equal(e.ids.get('editor').open,false);
});

test('registra varias fechas y conserva la clave al reintentar una respuesta perdida',async()=>{
  const e=entorno();await e.settle();await e.pulsar(e.ids.get('contenido'),'Vacaciones');
  await e.pulsar(e.ids.get('campos-editor'),'Añadir fecha o periodo');
  let filas=e.ids.get('campos-editor').querySelectorAll('[data-tramo]');
  assert.equal(filas.length,2);assert.equal(filas[1].leer().dia_completo,true);
  const fecha=filas[1].querySelectorAll('input').find(i=>i.type==='date');fecha.value='2026-12-22';
  e.ids.get('motivo').value='Descanso de diciembre';e.fallar();
  await e.ids.get('form-editor').emit('submit');
  assert.equal(e.ids.get('editor').open,true);assert.match(e.ids.get('error-editor').textContent,/Respuesta perdida/);
  await e.ids.get('form-editor').emit('submit');await e.settle();
  const envios=e.peticiones.filter(p=>p.ruta==='/ejecutar');assert.equal(envios.length,2);
  assert.equal(envios[0].data.clave,envios[1].data.clave);
  assert.equal(envios[1].data.tramos[1].fecha,'2026-12-22');
});

test('no permite guardar después de quitar todas las fechas',async()=>{
  const e=entorno();await e.settle();await e.pulsar(e.ids.get('contenido'),'Vacaciones');
  await e.pulsar(e.ids.get('campos-editor'),'Quitar esta fecha o periodo');
  e.ids.get('motivo').value='Vacaciones sin fechas';await e.ids.get('form-editor').emit('submit');
  assert.match(e.ids.get('error-editor').textContent,/Añade al menos una fecha/);
  assert.equal(e.peticiones.filter(p=>p.ruta==='/ejecutar').length,0);
});

test('desde el mes permite cambiar modalidad y cancelar con versión y motivo',async()=>{
  const e=entorno();await e.settle();
  const cita={id:32,fecha:'2026-12-22',hora:'10:00',paciente:'Consultante',psicologo:'Ana',psicologo_id:1,modalidad:'Presencial',estado:'Confirmada',version:'v1'};
  for(const [texto,accion] of [['Cambiar modalidad','modalidad'],['Cancelar cita','cancelar']]){
    e.mes.eventClick({event:{extendedProps:cita}});
    await e.pulsar(e.ids.get('campos-editor'),texto);
    e.ids.get('motivo').value='Cambio solicitado';
    await e.ids.get('form-editor').emit('submit');
    const {data}=e.peticiones.filter(p=>p.ruta==='/ejecutar').at(-1);
    assert.equal(data.accion,accion);
    assert.equal(data.cita,32);
    assert.equal(data.version,'v1');
    assert.equal(data.motivo,'Cambio solicitado');
    if(accion==='modalidad')assert.equal(data.modalidad,'En línea');
  }
});
