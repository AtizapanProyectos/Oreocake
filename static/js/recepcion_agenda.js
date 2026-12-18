(() => {
  'use strict';
  const app = document.getElementById('agenda-app'), $ = id => document.getElementById(id);
  let doctores = [], accion = null, solicitud = {}, preparacion = Promise.resolve(), generacion = 0, consulta = 0, guardando = false;
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; };
  const boton = (text, fn, cls = 'secondary') => { const b = el('button', text, cls); b.type = 'button'; b.addEventListener('click', fn); return b; };
  const hoy = () => new Intl.DateTimeFormat('en-CA', {timeZone: 'America/Mexico_City', year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const sumar = (fecha, n) => { const d = new Date(fecha + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate()+n); return d.toISOString().slice(0,10); };
  const fechaLabel = f => new Date(f+'T12:00:00Z').toLocaleDateString('es-MX', {timeZone:'UTC', weekday:'short',day:'numeric',month:'short'});
  const csrf = () => (document.cookie.match(/(?:^|; )csrftoken=([^;]*)/) || [,''])[1];
  async function api(url, params, data) {
    const u = new URL(url, location.origin); if (params) Object.entries(params).forEach(([k,v]) => u.searchParams.set(k,v));
    const r = await fetch(u, data ? {method:'POST', headers:{'Content-Type':'application/json','X-CSRFToken':decodeURIComponent(csrf())}, body:JSON.stringify(data)} : {cache:'no-store'});
    let result;try{result=await r.json();}catch(e){throw new Error('No pudimos obtener la respuesta del servidor. Intenta nuevamente.');} if (!r.ok || result.status !== 'success') throw new Error(result.message || 'No se pudo completar la consulta.'); return result;
  }
  function campo(text, tipo, valor, id) { const l = el('label',text), i=el('input'); i.type=tipo; i.value=valor || ''; if(id)i.id=id; l.append(i); return {l,i}; }
  function checkbox(text, id) { const l=el('label',undefined,'check'),i=el('input'); i.type='checkbox';i.id=id;l.append(i,document.createTextNode(text));return l; }
  function icono(nombre) { const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),use=document.createElementNS('http://www.w3.org/2000/svg','use');svg.setAttribute('class','ic');svg.setAttribute('aria-hidden','true');use.setAttribute('href','#i-'+nombre);svg.append(use);return svg; }
  function conIcono(texto, nombre, fn, cls='secondary') { const b=boton(texto,fn,cls);b.prepend(icono(nombre));return b; }
  function abrir(titulo, tipo, data={}) {
    generacion++;accion=tipo;solicitud={...data};preparacion=Promise.resolve();
    $('titulo-editor').textContent=titulo;$('campos-editor').replaceChildren();$('motivo').value='';$('motivo').required=!!tipo;
    $('motivo').maxLength=tipo==='bloqueo'?150:1000;
    $('error-editor').textContent='';$('confirmacion-editor').hidden=!tipo;$('guardar').disabled=!tipo;
    $('guardar').textContent=({bloqueo:'Guardar bloqueo',eliminar_bloqueo:'Eliminar bloqueo',configurar:'Guardar admisión',reagendar:'Confirmar reagendación',transferir:'Confirmar cambio',reintentar:'Reintentar sincronización'})[tipo]||'Guardar cambio';
    $('icono-editor').setAttribute('href','#i-'+(tipo==='configurar'?'users':tipo==='bloqueo'||tipo==='eliminar_bloqueo'?'lock':'cal'));
    if(!$('editor').open)$('editor').showModal();
  }
  function advertencias(genero=false) { const c=$('campos-editor'); c.append(checkbox('He revisado la carga y autorizo el cambio si alcanza el 85 %.','acepta_carga')); if(genero)c.append(checkbox('Confirmo la excepción a la preferencia de género registrada.','excepcion_genero')); }
  function contacto(padre, titulo, valor, protocolo) { const p=el('p'); p.append(el('strong',titulo+': ')); if(valor){const a=el('a',valor);a.href=protocolo+valor;p.append(a);}else p.append('No registrado');padre.append(p); }
  function citaCard(c, doc) {
    const box=el('article',undefined,'cita'),row=el('div',undefined,'cita-heading'),tiempo=el('time',c.hora,'cita-time'),info=el('div',undefined,'cita-info');
    tiempo.dateTime=c.fecha+'T'+c.hora;info.append(el('strong',c.paciente,'cita-name'));
    const meta=el('div',undefined,'cita-meta');meta.append(el('span',c.modalidad==='En línea'?'En línea':'Presencial','badge '+(c.modalidad==='En línea'?'online':'presencial')),el('span',({individual:'Individual',pareja:'Pareja',familiar:'Familiar'})[c.servicio]||c.servicio),el('span','· '+c.estado));info.append(meta);
    if(c.vacaciones_pendientes?.length)info.append(el('p','Coincide con vacaciones · Pendiente de resolver','vacation-pending'));
    const contactos=el('div',undefined,'contact');contacto(contactos,'Celular',c.telefono,'tel:');contacto(contactos,'Correo',c.email,'mailto:');
    if(c.emergencia){contacto(contactos,'Emergencia',c.emergencia,'tel:');contactos.lastElementChild.classList.add('emergency');}info.append(contactos);
    const opciones=el('details',undefined,'cita-options'),acciones=el('div',undefined,'actions');opciones.append(el('summary','Opciones de cita'));
    if(c.enlace_meet && /^https:\/\/meet\.google\.com\//i.test(c.enlace_meet) && c.estado!=='Cancelada'){
      const link=el('a','Abrir Google Meet','secondary');
      link.href=c.enlace_meet; link.target='_blank'; link.rel='noopener noreferrer';
      info.append(link);
    }
    const resumen=c.paciente+' · '+c.fecha+' '+c.hora+' · '+doc.nombre+' · '+c.modalidad+' · '+c.estado;
    const datos={cita:c.id,version:c.version};
    const nueva=c.modalidad==='Presencial'?'En línea':'Presencial';
    acciones.append(boton('Cambiar modalidad',()=>{
      abrir('Cambiar modalidad','modalidad',{...datos,modalidad:nueva});
      $('campos-editor').append(el('p',resumen),el('strong','Nueva modalidad · '+nueva),el('p','El enlace de Google Meet se conserva.'));
      $('guardar').textContent='Cambiar a '+nueva;
    }));
    if(c.estado!=='Cancelada')acciones.append(boton('Cancelar cita',()=>{
      abrir('Cancelar cita #'+c.id,'cancelar',datos);
      $('campos-editor').append(el('p',resumen),el('strong','Se liberará el horario. Esta acción no reembolsa pagos externos.'));
      $('guardar').textContent='Confirmar cancelación';
      if(c.estado==='Pendiente' && c.plan_id){
        const aviso=checkbox('Autorizo cancelar las cuatro reservas del plan sin pagar #'+c.plan_id+'.','cancelar-plan');
        aviso.querySelector('input').required=true;
        $('campos-editor').append(aviso);
        $('guardar').textContent='Cancelar las cuatro reservas';
      }
    }));
    if(doc.id && ['Confirmada','Pendiente'].includes(c.estado))acciones.append(boton('Reagendar',()=>reagendar(c,doc)));
    if(['Confirmada','Pendiente'].includes(c.estado))acciones.append(boton('Cambiar psicólogo',()=>transferir(c)));
    if(c.sincronizacion&&!['completado','sustituido'].includes(c.sincronizacion.estado)){
      info.append(el('p','Actualización pendiente: '+c.sincronizacion.mensaje,'sync'));
      acciones.append(boton('Revisar sincronización',()=>{abrir('Revisar sincronización','reintentar',{id:c.sincronizacion.id});$('campos-editor').append(el('p',c.sincronizacion.mensaje||'Se reintentará la actualización pendiente.'),checkbox('Revisé la bandeja de enviados y confirmé que el aviso NO fue entregado; autorizo su reenvío si estaba incierto.','no_entregado_verificado'));}));
    }
    if(acciones.childElementCount){opciones.append(acciones);info.append(opciones);}row.append(tiempo,info);box.append(row);return box;
  }
  function dia(doc, fecha) {
    const lista=el('div',undefined,'day-sessions'),citas=doc.citas.filter(c=>c.fecha===fecha);
    lista.tabIndex=0;lista.setAttribute('role','region');lista.setAttribute('aria-label','Citas de '+doc.nombre+' · '+fechaLabel(fecha));
    doc.bloqueos.filter(b=>b.activo&&b.fecha<=fecha&&(b.fecha_fin||b.fecha)>=fecha).forEach(b=>{const aviso=boton((b.categoria==='vacaciones'?'Vacaciones':'Bloqueo')+' · '+(b.dia_completo?'Día completo':b.hora_inicio+'–'+b.hora_fin),()=>bloqueo(doc,b),'vacation-day');aviso.title=b.motivo;lista.append(aviso);});
    if(!citas.length){const vacio=el('div',undefined,'empty-day');vacio.append(icono('cal'),el('p','Sin consultas programadas para este día. Puedes revisar sus horas libres o crear un bloqueo.'));lista.append(vacio);}
    citas.forEach(c=>lista.append(citaCard(c,doc)));return lista;
  }
  function horarios(doc){
    abrir('Horarios libres · '+doc.nombre,null);const box=$('campos-editor');box.append(el('p','Horarios de '+$('servicio').selectedOptions[0].textContent.toLowerCase()+'. Toca una hora para preparar un bloqueo.'));
    let cantidad=0;
    for(const [modalidad,dias] of Object.entries(doc.libres)){for(const [fecha,horas] of Object.entries(dias)){
      if(!horas.length)continue;cantidad+=horas.length;box.append(el('h3',fechaLabel(fecha)+' · '+modalidad));const lista=el('div',undefined,'slot-list');
      horas.forEach(hora=>{const [h,m]=hora.split(':').map(Number),fin=Math.min(1439,h*60+m+60),horaFin=String(Math.floor(fin/60)).padStart(2,'0')+':'+String(fin%60).padStart(2,'0');const b=boton(hora,()=>bloqueo(doc,null,{fecha,hora_inicio:hora,hora_fin:horaFin}));b.setAttribute('aria-label','Bloquear '+fecha+' a las '+hora);lista.append(b);});box.append(lista);
    }}
    if(!cantidad)box.append(el('p','No hay horarios libres para el servicio y las fechas consultadas.','empty'));
  }
  function verBloqueos(doc){
    abrir('Bloqueos y vacaciones · '+doc.nombre,null);const box=$('campos-editor'),gen=generacion,fecha=campo('Desde','date',$('fecha').value),hasta=campo('Hasta','date',sumar($('fecha').value,90)),lista=el('div');let pagina=1,revision=0;
    const fechas=el('div',undefined,'fields');fechas.append(fecha.l,hasta.l);
    const crear=el('div',undefined,'actions');crear.append(conIcono('Crear bloqueo','plus',()=>bloqueo(doc,null,{fecha:fecha.i.value})),conIcono('Registrar vacaciones','cal',()=>bloqueo(doc,null,{fecha:fecha.i.value,categoria:'vacaciones',dia_completo:true})));
    box.append(crear,fechas,lista);
    async function consultar(){lista.replaceChildren(el('p','Consultando bloqueos…','empty'));try{
      const rev=++revision,res=await api(app.dataset.bloqueos,{desde:fecha.i.value,hasta:hasta.i.value,psicologo:doc.id,pagina});if(gen!==generacion||rev!==revision)return;
      lista.replaceChildren();const bloques=res.bloqueos,grupos=new Set();
      if(!bloques.length)lista.append(el('p','Sin bloqueos ni vacaciones activos para estas fechas.','empty'));
      bloques.forEach(b=>{if(b.grupo&&grupos.has(b.grupo))return;if(b.grupo)grupos.add(b.grupo);const row=el('section',undefined,'block-row');row.append(el('strong',resumenBloque(b)),el('p',b.motivo));if(b.tramos.length>1)row.append(el('p',b.tramos.length+' fechas o periodos en este conjunto.'));const acciones=el('div',undefined,'actions');acciones.append(boton('Editar conjunto',()=>bloqueo(doc,b)),boton('Desactivar',()=>eliminar(doc,b)));row.append(acciones);lista.append(row);});
      const paginas=el('div',undefined,'actions');if(pagina>1)paginas.append(boton('Anteriores',()=>{pagina--;consultar();}));if(res.hay_mas)paginas.append(boton('Siguientes',()=>{pagina++;consultar();}));lista.append(paginas);
      lista.append(conIcono('Ver historial de cambios','history',()=>historial(doc.id),'text-button'));
    }catch(e){if(gen===generacion)lista.replaceChildren(el('p',e.message,'sync'));}}
    [fecha.i,hasta.i].forEach(i=>i.addEventListener('change',()=>{pagina=1;consultar();}));consultar();
  }
  function render(desde,hasta) {
    const contenido=$('contenido');contenido.replaceChildren();
    if(!doctores.length)contenido.append(el('p','No encontramos psicólogos con estos filtros. Prueba con todo el equipo.','empty-results'));
    doctores.forEach(doc=>{
      const card=el('section',undefined,'doctor'),head=el('div',undefined,'doctor-head'),identidad=el('div',undefined,'doctor-identity'),titulo=el('h2',doc.nombre),iniciales=doc.nombre.trim().split(/\s+/).slice(0,2).map(p=>p[0]).join('').toUpperCase();
      titulo.id='doctor-titulo-'+doc.id;card.setAttribute('aria-labelledby',titulo.id);
      identidad.append(titulo,el('p',doc.modalidad_atencion==='Mixto'?'En línea y presencial':doc.modalidad_atencion,'doctor-modalidad'));
      const historia=conIcono('','history',()=>historial(doc.id),'icon-button');historia.setAttribute('aria-label','Historial de '+doc.nombre);historia.title='Historial de cambios';
      head.append(el('div',iniciales,'doctor-avatar'),identidad,historia);card.append(head);
      const total=doc.citas.length,presenciales=doc.citas.filter(c=>c.modalidad==='Presencial').length,virtuales=doc.citas.filter(c=>c.modalidad==='En línea').length,resumen=el('div',undefined,'doctor-summary');
      resumen.append(el('strong',total+' '+(total===1?'cita':'citas')+(desde===hasta?' este día':' esta semana')),el('span',presenciales+' presenciales · '+virtuales+' en línea'));card.append(resumen);
      const agenda=el('div',undefined,'doctor-citas');if(desde===hasta){agenda.append(dia(doc,desde));}else{
        for(let f=desde;f<=hasta;f=sumar(f,1)){const item=el('details',undefined,'week-day'),sum=el('summary');sum.append(el('span',fechaLabel(f)),el('span',doc.citas.filter(c=>c.fecha===f).length+' citas','badge off'));item.append(sum,dia(doc,f));if(f===$('fecha').value)item.open=true;agenda.append(item);}
      }card.append(agenda);
      const tools=el('div',undefined,'doctor-tools');tools.append(conIcono('Horas libres','clock',()=>horarios(doc),'text-button'),conIcono('Bloqueos ('+doc.bloqueos.filter(b=>b.activo).length+')','lock',()=>verBloqueos(doc),'text-button'));card.append(tools);
      const pie=el('div',undefined,'doctor-footer'),admitir=boton('',()=>configurar(doc),'secondary admission-button'),valor=el('span',doc.esta_activo?'Sí':'No','admission-state');valor.prepend(el('span',undefined,'admission-dot'+(doc.esta_activo?'':' off')));
      admitir.append(el('span','Aceptando nuevos pacientes'),valor);admitir.setAttribute('aria-haspopup','dialog');admitir.setAttribute('aria-label','Aceptando nuevos pacientes: '+(doc.esta_activo?'Sí':'No')+'. Configurar '+doc.nombre);
      const bloqueos=el('div',undefined,'agenda-block-actions');bloqueos.append(conIcono('Bloquear horario','lock',()=>bloqueo(doc),'block-button'),conIcono('Vacaciones','cal',()=>bloqueo(doc,null,{categoria:'vacaciones',dia_completo:true}),'secondary'));pie.append(bloqueos,admitir);card.append(pie);
      if(doc.carga.alerta){const carga=el('p',undefined,'doctor-load');carga.append(el('span','Carga elevada','badge warning'),document.createTextNode(doc.carga.porcentaje+' % de ocupación semanal.'));card.append(carga);}contenido.append(card);
    });
  }
  let calendario;
  function mostrarCitas(fecha,eventos){
    abrir('Citas del '+fechaLabel(fecha),null);
    const lista=$('campos-editor');
    if(!eventos.length) lista.append(el('p','Sin citas este día.'));
    eventos.sort((a,b)=>a.extendedProps.hora.localeCompare(b.extendedProps.hora)).forEach(evento=>{
      const c=evento.extendedProps;
      lista.append(el('strong',c.psicologo+' · #'+c.id));
      const tarjeta=citaCard(c,{id:c.psicologo_id,nombre:c.psicologo});
      tarjeta.querySelector('details').open=eventos.length===1;
      lista.append(tarjeta);
    });
  }
  function iniciarMes(){
    if(!window.FullCalendar){
      $('error-mes').textContent='No se pudo cargar el calendario. Puedes usar la agenda diaria de abajo.';
      return;
    }
    calendario=new window.FullCalendar.Calendar($('calendario-mes'),{
      initialView:'dayGridMonth',initialDate:hoy(),locale:'es',firstDay:1,height:'auto',
      buttonText:{today:'Hoy'},headerToolbar:{left:'prev,next today',center:'',right:'title'},
      dayMaxEvents:3,moreLinkText:n=>'Ver '+n+' más',displayEventTime:false,
      events:async (r,ok,fallo)=>{
        $('error-mes').textContent='';
        try{
          const datos=await api($('mes-recepcion').dataset.url,{desde:r.startStr.slice(0,10),hasta:sumar(r.endStr.slice(0,10),-1)});
          ok(datos.eventos.map(e=>{
            const c=e.extendedProps;
            const color=c.estado==='Cancelada'?'#697180':c.modalidad==='Presencial'?'#53419a':'#096b68';
            return {...e,title:c.hora+' · '+(c.estado==='Cancelada'?'Cancelada · ':'')+c.modalidad+' · '+e.title,color,display:'block'};
          }));
        }catch(error){$('error-mes').textContent=error.message;fallo(error);}
      },
      eventDidMount:({el,event})=>{el.title=event.title+' · '+event.extendedProps.psicologo;},
      eventClick:({event})=>mostrarCitas(event.extendedProps.fecha,[event]),
      dateClick:({dateStr})=>mostrarCitas(dateStr,calendario.getEvents().filter(e=>e.extendedProps.fecha===dateStr))
    });
    calendario.render();
    $('mes-recepcion').addEventListener('toggle',()=>calendario.updateSize());
  }
  iniciarMes();
  async function cargar() {
    const revision=++consulta;$('estado').textContent='Consultando agendas…';$('estado').classList.remove('is-error');$('contenido').setAttribute('aria-busy','true');
    try{let desde=$('fecha').value,hasta=desde;if($('vista').value==='semana'){const weekday=new Date(desde+'T12:00:00Z').getUTCDay();desde=sumar(desde,-((weekday+6)%7));hasta=sumar(desde,6);}
      const res=await api(app.dataset.datos,{desde,hasta,psicologo:$('psicologo').value,modalidad:$('modalidad').value,servicio:$('servicio').value,canceladas:$('canceladas').checked?'1':'0'});if(revision!==consulta)return;doctores=res.psicologos;
      if($('psicologo').options.length===1)doctores.forEach(d=>{const o=el('option',d.nombre);o.value=d.id;$('psicologo').append(o);});render(desde,hasta);
      $('fecha-label').textContent=new Date($('fecha').value+'T12:00:00Z').toLocaleDateString('es-MX',{timeZone:'UTC',weekday:'long',day:'numeric',month:'long'});
      $('titulo-listado').textContent=desde!==hasta?'Las citas de la semana':desde===hoy()?'Las citas de hoy':'Las citas del '+fechaLabel(desde);
      $('estado').textContent=doctores.length+' '+(doctores.length===1?'psicólogo':'psicólogos')+' · Agenda actualizada';
    }catch(e){if(revision===consulta){$('estado').textContent=e.message+' Vuelve a consultar las agendas.';$('estado').classList.add('is-error');}}finally{if(revision===consulta)$('contenido').setAttribute('aria-busy','false');}
  }
  function configurar(doc){abrir('Admisión · '+doc.nombre,'configurar',{psicologo:doc.id,version:doc.version});const c=$('campos-editor');c.append(el('p','Este cambio afecta exclusivamente a consultantes nuevos. Los pacientes actuales pueden seguir agendando y reagendando con su terapeuta.'));
    const l=checkbox('Aceptando nuevos pacientes','acepta_nuevos');l.classList.add('admission-setting');l.querySelector('input').checked=doc.esta_activo;c.append(l,el('p','Modalidad de atención: '+doc.modalidad_atencion+'.'));
  }
  function resumenBloque(b){return (b.categoria==='vacaciones'?'Vacaciones':'Bloqueo')+' · '+fechaLabel(b.fecha)+(b.fecha_fin&&b.fecha_fin!==b.fecha?' al '+fechaLabel(b.fecha_fin):'')+' · '+(b.dia_completo?'Día completo':b.hora_inicio+'–'+b.hora_fin);}
  function leerBloqueo(){return {categoria:$('bloque_categoria').value,tramos:[...$('campos-editor').querySelectorAll('[data-tramo]')].map(n=>n.leer())};}
  function bloqueo(doc,b,extra={}){
    abrir(b?'Editar bloqueo o vacaciones':'Crear bloqueo o vacaciones','bloqueo',{psicologo:doc.id,id:b?.id,version:b?.version,version_grupo:b?.version_grupo});
    const box=$('campos-editor'),gen=generacion,categoria=el('label','Tipo'),selector=el('select');selector.id='bloque_categoria';[['bloqueo','Bloqueo'],['vacaciones','Vacaciones']].forEach(([v,t])=>{const o=el('option',t);o.value=v;selector.append(o);});selector.value=b?.categoria||extra.categoria||'bloqueo';categoria.append(selector);
    const ayuda=el('p'),lista=el('div',undefined,'vacation-intervals'),vista=el('div',undefined,'vacation-preview');vista.setAttribute('aria-live','polite');
    box.append(categoria,ayuda,lista);let numero=0,revision=0;
    function actualizarAyuda(){ayuda.textContent=selector.value==='vacaciones'?'Las vacaciones bloquean nuevas reservas. Las citas existentes se conservan y quedan pendientes de resolver.':'Si el bloqueo coincide con citas o reservas, deberás reagendarlas primero.';$('guardar').textContent=selector.value==='vacaciones'?'Guardar vacaciones':'Guardar bloqueo';}
    async function revisar(){const rev=++revision;vista.replaceChildren(el('p','Revisa las fechas y pulsa «Revisar citas afectadas» antes de guardar.'));const datos={...solicitud,...leerBloqueo(),motivo:$('motivo').value||'Revisión de disponibilidad'};try{const r=await api(app.dataset.previsualizar,null,datos);if(gen!==generacion||rev!==revision)return;vista.replaceChildren(el('strong',r.citas_pendientes.length?r.citas_pendientes.length+' citas o reservas afectadas':'Sin citas ni reservas futuras afectadas'));r.citas_pendientes.forEach(c=>vista.append(el('p',c.fecha+' · '+c.hora+' · '+c.paciente+' · '+c.estado)));}catch(e){if(gen===generacion&&rev===revision)vista.replaceChildren(el('p',e.message,'sync'));}}
    function agregar(datos={}){
      const n=++numero,row=el('fieldset',undefined,'vacation-interval');row.dataset.tramo='';row.append(el('legend','Fecha o periodo '+n));
      const fechas=el('div',undefined,'fields'),inicio=campo('Fecha inicial','date',datos.fecha||extra.fecha||$('fecha').value),fin=campo('Fecha final (opcional)','date',datos.fecha_fin||'');inicio.i.required=true;fechas.append(inicio.l,fin.l);
      const completo=checkbox('Día completo','tramo-completo-'+n);completo.querySelector('input').checked=datos.dia_completo??extra.dia_completo??false;
      const horas=el('div',undefined,'fields'),desde=campo('Hora inicial','time',datos.hora_inicio||extra.hora_inicio||'09:00'),hasta=campo('Hora final','time',datos.hora_fin||extra.hora_fin||'10:00');horas.append(desde.l,hasta.l);
      function actualizar(){const todo=completo.querySelector('input').checked;horas.hidden=todo;[desde.i,hasta.i].forEach(i=>{i.required=!todo;i.disabled=todo;});fin.i.min=inicio.i.value;}
      row.leer=()=>({id:datos.id,fecha:inicio.i.value,fecha_fin:fin.i.value||null,dia_completo:completo.querySelector('input').checked,hora_inicio:desde.i.value,hora_fin:hasta.i.value});
      const quitar=boton('Quitar esta fecha o periodo',()=>{row.remove();invalidar();},'text-button');row.append(fechas,completo,horas,quitar);lista.append(row);row.addEventListener('input',()=>{actualizar();invalidar();});actualizar();
    }
    function invalidar(){revision++;vista.replaceChildren(el('p','Fechas modificadas. Vuelve a revisar las citas afectadas.'));}
    (b?.tramos?.length?b.tramos:[b||extra]).forEach(agregar);
    const acciones=el('div',undefined,'actions');acciones.append(boton('Añadir fecha o periodo',()=>{agregar();invalidar();}),boton('Revisar citas afectadas',revisar));box.append(acciones,vista);
    selector.addEventListener('change',()=>{actualizarAyuda();invalidar();});actualizarAyuda();if(b)$('motivo').value=b.motivo;revisar();
  }
  function eliminar(doc,b){abrir('Desactivar bloqueo o vacaciones','eliminar_bloqueo',{psicologo:doc.id,id:b.id,version:b.version,version_grupo:b.version_grupo});$('campos-editor').append(el('p',resumenBloque(b)+' · '+b.motivo),el('p',b.tramos?.length>1?'Se desactivará todo el conjunto de '+b.tramos.length+' fechas o periodos. Se conservará su historial.':'Se conservará el registro y su historial.'));}
  async function filaHorario(c, target, traslado, gen) {
    const box=el('section',undefined,'candidate'),row=el('div',undefined,'fields');box.dataset.cita=c.id;box.append(el('strong','Cita #'+c.id+' · '+c.modalidad+' · '+c.estado+(c.plan_id?' · Plan #'+c.plan_id:'')));
    const f=campo('Nueva fecha','date',c.fecha);f.i.required=true;const l=el('label','Horario disponible'),s=el('select');s.required=true;l.append(s);row.append(f.l,l);box.append(row);
    async function actualizar(){s.replaceChildren(el('option','Consultando…'));s.disabled=true;try{const r=await api(app.dataset.disponibilidad,{cita:c.id,psicologo:target,traslado:traslado?'1':'0',desde:f.i.value,hasta:f.i.value});if(gen!==generacion)return;s.replaceChildren();const vacio=el('option','Selecciona un horario');vacio.value='';s.append(vacio);(r.dias[f.i.value]||[]).forEach(h=>{const o=el('option',h);o.value=h;s.append(o);});if([...s.options].some(o=>o.value===c.hora))s.value=c.hora;s.disabled=false;}catch(e){s.replaceChildren(el('option','No disponible'));s.options[0].value='';$('error-editor').textContent=e.message;s.disabled=false;}}
    f.i.addEventListener('change',()=>{preparacion=actualizar();});box.leer=()=>({id:c.id,fecha:f.i.value,hora:s.value});$('campos-editor').append(box);await actualizar();return box;
  }
  function reagendar(c,doc){abrir('Reagendar con '+doc.nombre,'reagendar',{cita:c.id,version:c.version});$('campos-editor').append(el('p','Horario actual: '+c.fecha+' '+c.hora+'. Se conserva terapeuta, servicio y modalidad.'));advertencias();preparacion=filaHorario(c,doc.id,false,generacion);}
  function transferir(c){abrir('Cambiar Psicólogo','transferir',{paciente:c.paciente_id,servicio:c.servicio,modalidad:c.modalidad});const box=$('campos-editor'),row=el('div',undefined,'fields'),g=el('label','Filtrar género'),s=el('select');['Todos','Mujer','Hombre'].forEach(v=>{const o=el('option',v);o.value=v==='Todos'?'':v;s.append(o);});g.append(s);row.append(g,boton('Buscar compatibles',()=>{preparacion=buscar();}));box.append(el('p','Se trasladan el tratamiento y todas las citas futuras de este servicio, incluidas reservas con pago pendiente. Revisa cada destino.'),row);const lista=el('div');box.append(lista);
    async function buscar(){try{const data=await api(app.dataset.candidatos,{paciente:c.paciente_id,servicio:c.servicio,genero:s.value,modalidad:c.modalidad,desde:hoy(),hasta:sumar(hoy(),89)});solicitud.version=data.version;lista.replaceChildren();data.psicologos.forEach(doc=>{const item=el('section',undefined,'candidate');item.append(el('strong',doc.nombre+' · '+doc.genero),el('p',doc.razones.join(' ')));if(doc.requiere_excepcion_genero)item.append(el('p','Requiere excepción de preferencia de género.','sync'));item.append(el('p','Ocupación semanal: '+(doc.carga.porcentaje===null?'Sin capacidad':doc.carga.porcentaje+' %')));const elegir=boton('Seleccionar y revisar citas',async()=>{solicitud.psicologo=doc.id;solicitud.version_psicologo=doc.version;box.replaceChildren(el('h3','Destino: '+doc.nombre));advertencias(doc.requiere_excepcion_genero);const gen=generacion;preparacion=Promise.all(data.citas.map(ci=>filaHorario(ci,doc.id,true,gen)));await preparacion;if(!data.citas.length)box.append(el('p','Sin citas futuras. Se cambiará únicamente el tratamiento de este servicio.'));});elegir.disabled=!doc.elegible||doc.id===data.asignado;item.append(elegir);lista.append(item);});}catch(e){$('error-editor').textContent=e.message;}}
    preparacion=buscar();
  }
  async function historial(psicologo=''){abrir('Historial de cambios',null);try{const r=await api(app.dataset.historial,{psicologo});if(!r.eventos.length)$('campos-editor').append(el('p','Sin cambios registrados desde este módulo.'));r.eventos.forEach(e=>{const d=el('details');d.append(el('summary',new Date(e.fecha).toLocaleString('es-MX',{timeZone:'America/Mexico_City'})+' · '+e.usuario+' · '+e.accion),el('pre',JSON.stringify(e.detalles,null,2),'history'));$('campos-editor').append(d);});}catch(e){$('error-editor').textContent=e.message;}}
  $('form-editor').addEventListener('submit',async e=>{e.preventDefault();if(!accion||guardando)return;guardando=true;$('error-editor').textContent='';$('guardar').disabled=true;$('cerrar').disabled=true;try{await preparacion;const data={...solicitud,accion,clave:crypto.randomUUID(),motivo:$('motivo').value};if(accion==='configurar')data.esta_activo=$('acepta_nuevos').checked;
    if(accion==='cancelar' && $('cancelar-plan'))data.cancelar_plan=$('cancelar-plan').checked;
    if(['reagendar','transferir'].includes(accion)){if(accion==='transferir'&&!data.psicologo)throw new Error('Selecciona primero el psicólogo de destino.');data.citas=[...$('campos-editor').querySelectorAll('[data-cita]')].map(n=>n.leer());if(data.citas.some(c=>!c.fecha||!c.hora))throw new Error('Selecciona un horario disponible para cada cita.');['excepcion_genero','acepta_carga'].forEach(k=>data[k]=$(k)?.checked||false);}
    if(accion==='bloqueo'){Object.assign(data,leerBloqueo());if(!data.tramos.length)throw new Error('Añade al menos una fecha o periodo.');data.fecha=data.tramos[0].fecha;}
    // Conservar la clave si se pierde la respuesta: un reenvío idéntico no repite la acción.
    const hash=JSON.stringify({...data,clave:null});if($('form-editor').dataset.solicitud===hash)data.clave=$('form-editor').dataset.clave;else{$('form-editor').dataset.solicitud=hash;$('form-editor').dataset.clave=data.clave;}
    if(accion==='reintentar'){data.no_entregado_verificado=$('no_entregado_verificado').checked;await api('/recep-59/agenda/sincronizacion/'+data.id+'/',null,data);}else{await api(app.dataset.ejecutar,null,data);}if(accion==='bloqueo'){$('fecha').value=data.fecha;$('vista').value='dia';}$('editor').close();calendario?.refetchEvents();await cargar();$('estado').textContent+=' · Cambio guardado.';
  }catch(err){$('error-editor').textContent=err.message;}finally{guardando=false;$('guardar').disabled=false;$('cerrar').disabled=false;}});
  $('cerrar').addEventListener('click',()=>{if(guardando)return;generacion++;$('editor').close();});$('editor').addEventListener('cancel',e=>{if(guardando)e.preventDefault();else generacion++;});$('filtros').addEventListener('submit',e=>{e.preventDefault();cargar();});$('historial').addEventListener('click',()=>historial($('psicologo').value));$('dia-anterior').addEventListener('click',()=>{$('fecha').value=sumar($('fecha').value,$('vista').value==='semana'?-7:-1);cargar();});$('dia-siguiente').addEventListener('click',()=>{$('fecha').value=sumar($('fecha').value,$('vista').value==='semana'?7:1);cargar();});$('ir-hoy').addEventListener('click',()=>{$('fecha').value=hoy();$('vista').value='dia';cargar();});$('fecha').value=hoy();cargar();
})();
