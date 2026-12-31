/* Checkout y recuperación de donaciones verificadas por Django. */
(() => {
    'use strict';
    if (window.HopeDonaciones) return;
    const config = document.getElementById('hope-donaciones-config');
    if (!config) return;
    const memoria = new Map();
    const controladores = new WeakMap();
    const dinero = valor => Number(valor).toLocaleString('es-MX', {style:'currency', currency:'MXN'}) + ' MXN';
    async function api(ruta, datos, post = false) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30000);
        try {
            const parametros = new URLSearchParams(datos);
            const token = config.querySelector('[name=csrfmiddlewaretoken]')?.value;
            const respuesta = await fetch(config.dataset[ruta] + (post ? '' : '?' + parametros), {
                method:post ? 'POST' : 'GET', credentials:'same-origin', signal:controller.signal,
                headers:post ? {'X-CSRFToken':token || '', 'Content-Type':'application/x-www-form-urlencoded'} : {},
                ...(post ? {body:parametros} : {})
            });
            const resultado = await respuesta.json();
            if (!respuesta.ok || resultado.status !== 'success') {
                const error = new Error(resultado.message || 'No pudimos consultar tu donación.');
                error.status = respuesta.status;
                error.reintentarMetodo = resultado.reintentar_metodo;
                throw error;
            }
            return resultado;
        } catch (error) {
            if (error.name === 'AbortError') throw new Error('La respuesta está tardando. Consulta tu donación antes de intentar otro pago.');
            throw error;
        } finally { clearTimeout(timer); }
    }
    function leer(clave) {
        try { return {...JSON.parse(localStorage.getItem(clave) || '{}'), ...memoria.get(clave)}; }
        catch (_) { return memoria.get(clave) || {}; }
    }
    function escribir(clave, datos) {
        memoria.set(clave, datos);
        try { localStorage.setItem(clave, JSON.stringify(datos)); } catch (_) {}
    }
    function borrar(clave) { memoria.delete(clave); try { localStorage.removeItem(clave); } catch (_) {} }

    function opciones(opts) {
        const contenedor = opts.contenedor;
        const controles = document.createElement('div'); controles.className = 'donacion-registro';
        const texto = opts.estado || document.createElement('p'); texto.setAttribute('role','status'); texto.setAttribute('aria-live','polite');
        if (opts.estado) texto.parentNode.insertBefore(controles, texto);
        else contenedor.parentNode.insertBefore(controles, contenedor.nextSibling);
        controles.append(texto);
        const reintentar = document.createElement('button'); reintentar.type = 'button'; reintentar.hidden = true; reintentar.textContent = 'Verificar pago';
        const consultar = document.createElement('button'); consultar.type = 'button'; consultar.hidden = true; consultar.textContent = 'Consultar mi donación';
        controles.append(reintentar, consultar);
        let donacion = null, scope = '', clave = '', cacheLocal = {}, acciones = null;
        let checkout = false, trabajando = false, bloqueo = false, agradecida = null;
        const contexto = () => ({origen:opts.origen, ...(opts.citaId ? {cita_id:String(opts.citaId())} : {})});
        function mensaje(valor) { texto.textContent = valor; }
        function guardar(extra = {}) {
            cacheLocal = {...cacheLocal, ...(donacion ? {folio:donacion.folio, orden:donacion.orden || cacheLocal.orden || null} : {}), ...extra};
            escribir(clave, cacheLocal);
        }
        function habilitar() {
            const cerrado = bloqueo || checkout || trabajando || donacion?.estado === 'Completada';
            if (acciones) { if (cerrado) acciones.disable(); else acciones.enable(); }
            reintentar.disabled = trabajando; consultar.disabled = trabajando;
        }
        function referencia() { return cacheLocal.cobro?.captura || donacion?.orden || donacion?.folio || cacheLocal.folio || ''; }
        function pendiente(error) {
            bloqueo = true;
            mensaje((error?.message ? error.message + '\n' : '') + 'Tu donación está pendiente de confirmar o guardar. No vuelvas a pagar si recibiste el cargo. Conserva esta referencia: ' + referencia());
            reintentar.hidden = !donacion?.orden;
            consultar.hidden = !donacion;
            habilitar();
        }
        function exito() {
            bloqueo = true; reintentar.hidden = true; consultar.hidden = true;
            borrar(clave); cacheLocal = {};
            mensaje('Tu donación quedó registrada. Gracias por tu apoyo.');
            habilitar();
            if (agradecida !== donacion.folio) {
                agradecida = donacion.folio;
                if (opts.alCompletar) opts.alCompletar(donacion);
            }
        }
        async function actualizar(accion, datos = {}) {
            donacion = await api('actualizar', {folio:donacion.folio, accion, ...datos}, true);
            guardar();
            return donacion;
        }
        async function verificarPago(orden, sdkAcciones) {
            if (trabajando || !donacion || !orden) return;
            trabajando = true; habilitar(); mensaje('Confirmando tu donación con PayPal…');
            try {
                await actualizar('capturar', {orden});
                if (donacion.estado === 'Completada') exito();
                else pendiente();
            } catch (error) {
                if (error.reintentarMetodo && sdkAcciones?.restart) {
                    checkout = false;
                    return sdkAcciones.restart();
                }
                pendiente(error);
            } finally { trabajando = false; checkout = false; habilitar(); }
        }
        async function preparar() {
            const ctx = contexto();
            const nuevoScope = ctx.origen + ':' + (ctx.cita_id || '');
            if (scope === nuevoScope && donacion) return;
            scope = nuevoScope;
            clave = 'hope.donacion.' + config.dataset.usuario + ':' + scope;
            cacheLocal = leer(clave); donacion = null; bloqueo = false;
            try {
                if (cacheLocal.folio) donacion = await api('estado', {folio:cacheLocal.folio});
                else donacion = (await api('estado', ctx)).pendiente;
            } catch (error) {
                if (error.status === 404 && !cacheLocal.cobro && !cacheLocal.orden) { borrar(clave); cacheLocal = {}; }
                else { if (cacheLocal.cobro || cacheLocal.orden) pendiente(error); throw error; }
            }
            if (!donacion) return;
            if (donacion.estado === 'Cancelada') { borrar(clave); cacheLocal = {}; donacion = null; return; }
            guardar();
            if (donacion.estado === 'Completada') { exito(); return; }
            if (donacion.captura_iniciada || cacheLocal.cobro) { pendiente(); return; }
            mensaje('Puedes retomar tu aporte de ' + dinero(donacion.monto) + '. Todavía no hay un cobro completado registrado.');
        }
        reintentar.onclick = () => verificarPago(donacion?.orden);
        consultar.onclick = async () => {
            if (trabajando || !donacion) return;
            trabajando = true; habilitar();
            try {
                donacion = await api('estado', {folio:donacion.folio});
                if (donacion.estado === 'Completada') exito();
                else if (donacion.captura_iniciada || cacheLocal.cobro) pendiente();
                else { bloqueo = false; mensaje('Tu donación sigue pendiente, sin captura iniciada. Puedes retomar PayPal.'); }
            } catch (error) { pendiente(error); }
            finally { trabajando = false; habilitar(); }
        };
        controladores.set(contenedor, async () => { await preparar(); habilitar(); });
        return {
            style:opts.style || {layout:'vertical',color:'blue',shape:'rect',label:'donate'},
            ...(opts.fundingSource ? {fundingSource:opts.fundingSource} : {}),
            async onInit(_data, sdkAcciones) {
                acciones = sdkAcciones; acciones.disable();
                try { await preparar(); }
                catch (error) { if (!bloqueo) mensaje(error.message); }
                finally { habilitar(); }
            },
            async onClick(_data, sdkAcciones) {
                if (checkout || trabajando) return sdkAcciones.reject();
                checkout = true;
                try { await preparar(); }
                catch (error) { checkout = false; mensaje(error.message); habilitar(); return sdkAcciones.reject(); }
                if (bloqueo || donacion?.captura_iniciada || donacion?.estado === 'Completada') { checkout = false; habilitar(); return sdkAcciones.reject(); }
                return sdkAcciones.resolve();
            },
            async createOrder() {
                checkout = true; habilitar(); mensaje('Registrando tu aporte y preparando PayPal…');
                try {
                    const valor = Number(opts.monto());
                    if (!Number.isFinite(valor) || valor <= 0 || valor > 99999999.99) throw new Error('Indica un importe válido para donar.');
                    const monto = valor.toFixed(2);
                    if (donacion && donacion.monto !== monto) {
                        if (donacion.captura_iniciada) throw new Error('Consulta tu donación anterior antes de cambiar el importe.');
                        await actualizar('cancelar'); donacion = null; cacheLocal = {}; borrar(clave);
                    }
                    if (!donacion) {
                        cacheLocal.folio = cacheLocal.folio || crypto.randomUUID();
                        guardar();
                        donacion = await api('iniciar', {...contexto(), folio:cacheLocal.folio, monto}, true);
                        guardar();
                    }
                    if (donacion.estado !== 'Pendiente' || donacion.captura_iniciada) throw new Error('Consulta tu donación antes de continuar.');
                    await actualizar('orden');
                    if (!donacion.orden) throw new Error('No pudimos preparar la orden de PayPal.');
                    mensaje('Autoriza tu aporte de ' + dinero(donacion.monto) + ' en PayPal.');
                    return donacion.orden;
                } catch (error) {
                    checkout = false; mensaje(error.message); throw error;
                } finally { habilitar(); }
            },
            async onApprove(data, sdkAcciones) {
                if (donacion?.estado === 'Completada') { exito(); return; }
                return verificarPago(data.orderID, sdkAcciones);
            },
            async onCancel() {
                checkout = false;
                if (donacion?.captura_iniciada || cacheLocal.cobro) { pendiente(); return; }
                if (donacion) {
                    try { await actualizar('cancelar'); donacion = null; cacheLocal = {}; borrar(clave); }
                    catch (error) { pendiente(error); return; }
                }
                mensaje('Cancelaste esta solicitud. Puedes volver a donar cuando quieras.'); habilitar();
            },
            onError() {
                checkout = false;
                if (donacion?.captura_iniciada || cacheLocal.cobro) pendiente(new Error('No pudimos resolver la respuesta de PayPal.'));
                else { mensaje('No pudimos completar el proceso. Consulta el estado antes de repetir un pago si recibiste algún cargo.'); habilitar(); }
            }
        };
    }
    window.HopeDonaciones = {opciones, refrescar:contenedor => controladores.get(contenedor)?.()};
})();
