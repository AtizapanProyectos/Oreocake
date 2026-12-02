(() => {
    if (window.HopeAudioGuardado) return;
    // Cada respuesta confirma un paso persistido. Reabrir permite continuar
    // sin volver a cobrar/transcribir los fragmentos ya reconocidos.
    window.HopeAudioGuardado = async (url, version, progreso, continuar) => {
        async function pedir(datos) {
            const opciones = {credentials:'same-origin', cache:'no-store', signal:AbortSignal.timeout(40000)};
            if (datos) {
                const token = document.cookie.split('; ').find(c => c.startsWith('csrftoken='))?.slice(10)
                    || document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
                Object.assign(opciones, {method:'POST', headers:{'Content-Type':'application/json', 'X-CSRFToken':token},
                    body:JSON.stringify(datos)});
            }
            const res = await fetch(url, opciones);
            if (!res.headers.get('content-type')?.includes('application/json')) {
                throw Error('El servidor no respondió. Los pasos confirmados se conservan; puedes reintentar.');
            }
            const datosRespuesta = await res.json();
            if (!res.ok) throw Error(datosRespuesta.mensaje || 'No se pudo recuperar la transcripción.');
            if (datosRespuesta.version_audio !== version) throw Error('El audio cambió. Recarga la sesión.');
            return datosRespuesta;
        }
        let datos = await pedir();
        while (!datos.completa) {
            if (!continuar()) return {pausada:true};
            progreso(`Transcribiendo audio guardado · ${Math.floor(datos.segundos / 60)} minutos procesados. Puedes pausar y continuar después.`);
            datos = await pedir({version_audio:version, paso:datos.paso});
            if (!datos.completa && continuar()) await new Promise(resolve => setTimeout(resolve, 4000));
        }
        if (!datos.transcripcion.trim()) throw Error('No se reconoció voz en el audio. Revisa la grabación o agrega el texto manualmente.');
        return datos;
    };
})();
