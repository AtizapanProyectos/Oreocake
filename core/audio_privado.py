"""Entrega autenticada de audio con lectura parcial y memoria acotada."""
import re

from django.http import HttpResponse, StreamingHttpResponse


def responder_audio(request, archivo, content_type):
    try:
        archivo.seek(0, 2)
        total = archivo.tell()
        inicio, fin, estado = 0, total - 1, 200
        rango = request.headers.get('Range', '')
        # If-Range sin un validador coincidente debe devolver el archivo completo.
        if rango and not request.headers.get('If-Range'):
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', rango)
            if not match or not any(match.groups()):
                raise ValueError
            desde, hasta = match.groups()
            if desde:
                inicio = int(desde)
                fin = min(int(hasta), total - 1) if hasta else total - 1
            else:
                inicio = max(0, total - int(hasta))
            if inicio > fin or inicio >= total:
                raise ValueError
            # Un reproductor puede pedir «bytes=0-». Entregar ventanas de 1 MB
            # evita mantener una descarga de toda la sesión al pausar el audio.
            fin = min(fin, inicio + 1024 * 1024 - 1)
            estado = 206
        archivo.seek(inicio)
    except ValueError:
        archivo.close()
        respuesta = HttpResponse(status=416)
        respuesta['Content-Range'] = f'bytes */{total}'
    except Exception:
        archivo.close()
        raise
    else:
        def bloques():
            restantes = max(0, fin - inicio + 1)
            try:
                while restantes:
                    datos = archivo.read(min(64 * 1024, restantes))
                    if not datos:
                        break
                    restantes -= len(datos)
                    yield datos
            finally:
                archivo.close()

        respuesta = StreamingHttpResponse(bloques(), status=estado, content_type=content_type)
        # También cerrar si el cliente desconecta antes de iniciar el iterador.
        respuesta._resource_closers.append(archivo.close)
        respuesta['Content-Length'] = str(max(0, fin - inicio + 1))
        if estado == 206:
            respuesta['Content-Range'] = f'bytes {inicio}-{fin}/{total}'
    respuesta['Accept-Ranges'] = 'bytes'
    respuesta['Cache-Control'] = 'private, no-store'
    respuesta['X-Content-Type-Options'] = 'nosniff'
    return respuesta
