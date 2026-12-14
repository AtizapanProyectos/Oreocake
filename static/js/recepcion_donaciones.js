/* Pago con el fondo: consultar no descuenta; solo confirma el servidor. */
window.crearPagoDonaciones = function (opciones) {
    'use strict';
    const detalle = document.getElementById('hpa-detalle-donacion');
    const motivo = document.getElementById('hpa-donacion-motivo');
    const aviso = document.getElementById('hpa-donacion-aviso');
    const radio = document.getElementById('hpa-metodo-donacion');
    let saldo = null;
    let consultando = false;
    let fallo = false;
    let elegido = false;
    let importe = 100;
    let elegible = false;
    let incierto = false;
    let intento = null;
    const guardarClave = 'hope.recepcion.donacion.pendiente';
    try { intento = JSON.parse(sessionStorage.getItem(guardarClave)); } catch (_) { /* Memoria local opcional. */ }
    const moneda = valor => Number(valor).toLocaleString('es-MX', {style: 'currency', currency: 'MXN'});

    async function consultar() {
        if (consultando) return;
        consultando = true;
        fallo = false;
        opciones.actualizar();
        try {
            const r = await fetch(detalle.dataset.saldo, {credentials: 'same-origin', cache: 'no-store'});
            const datos = await r.json();
            if (!r.ok || datos.status !== 'success' || !Number.isFinite(Number(datos.saldo))) throw Error();
            saldo = Number(datos.saldo);
        } catch (_) {
            saldo = null;
            fallo = true;
        } finally {
            consultando = false;
            opciones.actualizar();
        }
    }

    radio.addEventListener('change', () => { if (radio.checked) consultar(); });
    motivo.addEventListener('input', () => opciones.actualizar());
    document.getElementById('hpa-donacion-reintentar').addEventListener('click', consultar);

    return {
        actualizar(activo, servicio, permitido) {
            elegido = activo;
            elegible = permitido;
            importe = servicio === 'individual' ? 100 : 200;
            detalle.classList.toggle('hpa-oculto', !activo);
            if (!activo) return true;
            document.getElementById('hpa-donacion-reintentar').hidden = !fallo;
            document.getElementById('hpa-donacion-saldo').textContent = saldo === null ? 'Por consultar' : moneda(saldo) + ' MXN';
            document.getElementById('hpa-donacion-importe').textContent = moneda(importe) + ' MXN';
            document.getElementById('hpa-donacion-restante').textContent = saldo === null ? '—' : moneda(saldo - importe) + ' MXN';
            if (!permitido) aviso.textContent = 'Este apoyo está disponible solo para pacientes HOPE.';
            else if (consultando) aviso.textContent = 'Consultando el saldo de donaciones…';
            else if (fallo) aviso.textContent = 'No pudimos consultar el saldo. Reintenta antes de confirmar.';
            else if (saldo === null) aviso.textContent = 'Selecciona Donación para consultar el saldo.';
            else if (saldo <= 0) aviso.textContent = 'Lo sentimos, se ha agotado el saldo de donaciones.';
            else if (saldo < importe) aviso.textContent = 'Saldo insuficiente: hay ' + moneda(saldo) + ' y esta sesión requiere ' + moneda(importe) + '.';
            else if (incierto) aviso.textContent = 'No pudimos confirmar el resultado. Reintenta con los mismos datos para consultar la misma solicitud.';
            else aviso.textContent = 'Sin comisiones. El descuento se hará al confirmar la cita; no se cobra al paciente.';
            return permitido && !consultando && !fallo && saldo !== null && saldo >= importe && Boolean(motivo.value.trim());
        },
        async confirmar(datos) {
            if (!elegido || !elegible || consultando || saldo === null || saldo < importe || !motivo.value.trim()) return;
            datos.set('metodo_pago_presencial', 'donacion');
            datos.set('motivo_donacion', motivo.value.trim());
            const huella = JSON.stringify(Array.from(datos.entries()).filter(([k]) => k !== 'csrfmiddlewaretoken'));
            if (intento && intento.huella !== huella && incierto) {
                throw Error('Reintenta primero con los mismos datos; el resultado de la solicitud anterior sigue pendiente.');
            }
            if (!intento || intento.huella !== huella) intento = {huella, clave: crypto.randomUUID()};
            try { sessionStorage.setItem(guardarClave, JSON.stringify(intento)); } catch (_) { /* Se conserva la clave en memoria. */ }
            datos.set('clave_donacion', intento.clave);
            let r;
            let resultado;
            try {
                r = await fetch(opciones.url, {method: 'POST', credentials: 'same-origin', headers: {'X-CSRFToken': opciones.csrf}, body: datos});
                resultado = await r.json();
            } catch (_) {
                incierto = true;
                throw Error('No pudimos confirmar el resultado. Conserva los datos y vuelve a confirmar; no se repetirá el descuento.');
            }
            if (!r.ok || resultado.status !== 'success') {
                if (resultado.saldo !== undefined) saldo = Number(resultado.saldo);
                throw Error(resultado.message || 'No se pudo agendar la cita con donaciones.');
            }
            saldo = Number(resultado.saldo_donaciones);
            incierto = false;
            intento = null;
            try { sessionStorage.removeItem(guardarClave); } catch (_) { /* No afecta al guardado. */ }
            return resultado;
        },
    };
};
