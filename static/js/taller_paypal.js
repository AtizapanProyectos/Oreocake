(() => {
    'use strict';
    const botones = document.getElementById('paypal-button-container');
    if (!botones) return;
    const estado = document.getElementById('taller-paypal-estado');
    const reintentar = document.getElementById('taller-paypal-verificar');
    const carga = document.getElementById('loading-registro');
    const campos = ['nombre', 'telefono', 'correo'].map(campo => document.getElementById('reg_' + campo));
    let checkout = false;
    let ordenPendiente = null;
    let completado = false;

    async function solicitar(url, datos) {
        const token = document.querySelector('#modalRegistroTaller [name=csrfmiddlewaretoken]').value;
        const respuesta = await fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: {'X-CSRFToken': token},
            body: new URLSearchParams(datos),
        });
        const resultado = await respuesta.json();
        if (!respuesta.ok || resultado.status !== 'success') {
            const error = new Error(resultado.message || 'No pudimos consultar tu orden de PayPal.');
            error.reintentarMetodo = resultado.reintentar_metodo;
            throw error;
        }
        return resultado;
    }

    function exito() {
        completado = true;
        ordenPendiente = null;
        document.getElementById('modalRegistroTaller').style.display = 'none';
        document.getElementById('modalExitoTaller').style.display = 'flex';
    }

    async function verificar(orden, actions) {
        if (reintentar.disabled || !orden) return;
        reintentar.disabled = true;
        carga.style.display = 'flex';
        try {
            const pago = await solicitar(botones.dataset.captura, {orden});
            if (!pago.completado) throw new Error('PayPal todavía está verificando tu pago.');
            exito();
        } catch (error) {
            if (error.reintentarMetodo && actions?.restart) {
                checkout = false;
                return actions.restart();
            }
            ordenPendiente = orden;
            reintentar.hidden = false;
            estado.textContent = error.message + ' Verifica esta orden antes de volver a pagar.';
        } finally {
            checkout = false;
            reintentar.disabled = false;
            carga.style.display = 'none';
        }
    }

    reintentar.onclick = () => verificar(ordenPendiente);
    if (!window.paypal) {
        estado.textContent = 'No pudimos cargar PayPal. Recarga la página o elige transferencia.';
        return;
    }
    window.paypal.Buttons({
        onClick(_data, actions) {
            if (checkout || ordenPendiente || completado) return actions.reject();
            const invalido = campos.find(campo => !campo.value.trim() || !campo.checkValidity());
            if (invalido) {
                invalido.reportValidity();
                return actions.reject();
            }
            checkout = true;
            estado.textContent = '';
            return actions.resolve();
        },
        async createOrder() {
            const [nombre, telefono, correo] = campos.map(campo => campo.value.trim());
            const pago = await solicitar(botones.dataset.orden, {nombre, telefono, correo});
            if (pago.completado) {
                exito();
                throw new Error('Ya verificamos el pago de esta inscripción.');
            }
            if (pago.procesando) {
                ordenPendiente = pago.orden;
                reintentar.hidden = false;
                throw new Error('Tienes una orden pendiente de verificar.');
            }
            return pago.orden;
        },
        onApprove(data, actions) {
            return verificar(data.orderID, actions);
        },
        onCancel() {
            checkout = false;
        },
        onError(error) {
            checkout = false;
            if (!completado) estado.textContent = error.message || 'No pudimos abrir el pago. Revisa tu inscripción.';
        },
    }).render(botones).catch(() => {
        estado.textContent = 'No pudimos cargar PayPal. Recarga la página o elige transferencia.';
    });
})();
