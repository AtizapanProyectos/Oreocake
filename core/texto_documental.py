"""Tratamiento local de las notas guardadas por Meet."""
import re
import unicodedata


_CONT = r'[\x80-\xbf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]'
_MOJIBAKE = re.compile(rf'(?:[ÂÃ]{_CONT}|[âï]{_CONT}{{2}}|ð{_CONT}{{3}})')
_TITULOS = {
    'resumen': 'resumen', 'summary': 'resumen', 'detalles': 'desarrollo', 'details': 'desarrollo',
    'como llega el paciente': 'llegada', 'como llega': 'llegada', 'estado inicial': 'llegada',
    'notas privadas del desarrollo': 'desarrollo', 'desarrollo': 'desarrollo',
    'que se llevo de la sesion': 'aprendizaje', 'aprendizaje': 'aprendizaje',
    'cierre y recomendaciones': 'cierre', 'cierre': 'cierre', 'alta': 'cierre',
    'cierre y alta': 'cierre', 'recomendaciones': 'recomendaciones',
    'proximos pasos': 'pasos', 'pasos siguientes': 'pasos',
    'pasos siguientes recomendados': 'pasos', 'proximos pasos recomendados': 'pasos',
    'suggested next steps': 'pasos', 'next steps': 'pasos',
}
_FOCOS = (
    (r'\b(?:ansiedad|angustia|preocupaci[oó]n|temores?)\b',
     'Aclarar situaciones desencadenantes, frecuencia e impacto en la vida diaria.'),
    (r'\b(?:sueño|insomnio|descanso)\b',
     'Precisar duración, frecuencia y repercusión diurna de lo descrito sobre el sueño.'),
    (r'\b(?:tristeza|desánimo|ánimo bajo)\b',
     'Explorar el curso de los cambios de ánimo y su repercusión en actividades habituales.'),
)
_HERRAMIENTAS = (
    (r'\b(?:ejercicios? de respiraci[oó]n|respiraci[oó]n diafragm[aá]tica)\b', 'el ejercicio de respiración'),
    (r'\b(?:registro de pensamientos|autorregistro)\b', 'el registro de pensamientos'),
    (r'\bactivaci[oó]n conductual\b', 'la actividad acordada en sesión'),
)


def texto_unicode(texto):
    def corregir(coincidencia):
        try:
            return coincidencia[0].encode('cp1252').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            try:
                return coincidencia[0].encode('latin-1').decode('utf-8')
            except (UnicodeEncodeError, UnicodeDecodeError):
                return coincidencia[0]

    texto = (texto or '').replace('\ufeff', '').replace('\r\n', '\n').replace('\r', '\n')
    return unicodedata.normalize('NFC', _MOJIBAKE.sub(corregir, texto))


def limitar(texto, maximo):
    texto = texto_unicode(texto).strip()
    if len(texto) <= maximo:
        return texto
    corte = re.search(r'\S+$', texto[:maximo])
    borde = corte.start() if corte and corte.start() else maximo - 1
    return texto[:borde].rstrip() + '…'


def _titulo(linea):
    linea = re.sub(r'^\s*(?:[*#]+\s*)?(?:\d+[.)]\s*)?', '', linea)
    linea = linea.strip(' *#¿?:')
    canonico = unicodedata.normalize('NFKD', linea.casefold()).encode('ascii', 'ignore').decode()
    return _TITULOS.get(canonico)


def secciones_fuente(texto):
    secciones = {}
    bloque = 'intro'
    for linea in texto_unicode(texto).splitlines():
        destino = _titulo(linea)
        subtitulo, separador, contenido = linea.partition(':')
        if not destino and separador:
            destino = _titulo(subtitulo)
        if destino:
            bloque = destino
            secciones.setdefault(bloque, []).append(contenido.lstrip(' *') if separador else '')
        else:
            secciones.setdefault(bloque, []).append(linea)
    return {clave: '\n'.join(lineas).strip() for clave, lineas in secciones.items()}


def _evidencia(texto, patron, limite=420):
    fragmentos = re.split(r'(?<=[.!?])\s+|\n+', texto)
    return limitar(next((fragmento.strip() for fragmento in fragmentos if re.search(
        patron, fragmento, re.I)), ''), limite)


def distribuir_nota(texto):
    bloques = secciones_fuente(texto)
    resumen = bloques.get('resumen') or bloques.get('desarrollo') or bloques.get('intro', '')
    desarrollo = bloques.get('desarrollo') or resumen
    observaciones = '\n'.join(filter(None, dict.fromkeys((resumen, desarrollo))))
    siguientes = bloques.get('pasos', '')
    recomendaciones = bloques.get('recomendaciones', '')
    if siguientes:
        recomendaciones = '\n\n'.join(filter(None, (recomendaciones,
            'Pasos sugeridos en las notas (por confirmar)\n' + siguientes)))
    return {
        'como_llega': limitar(bloques.get('llegada') or _evidencia(observaciones,
            r'\b(?:al inicio|estado an[ií]mico|lleg[oó]|se present[oó]|refiri[oó] sentirse)\b'), 950),
        'notas_sesion': limitar(resumen, 2100),
        'aprendizaje_paciente': limitar(bloques.get('aprendizaje') or _evidencia(observaciones,
            r'\b(?:se llev[oó]|aprendi[oó]|identific[oó]|reconoci[oó]|comprendi[oó])\b'), 880),
        'como_se_va': limitar(bloques.get('cierre') or _evidencia(observaciones,
            r'\b(?:al cierre|al finalizar|cerr[oó] la sesi[oó]n|finaliz[oó] la sesi[oó]n)\b'), 880),
        'recomendaciones': limitar(recomendaciones, 1200),
    }


def apoyo_revision(texto, espacio=200):
    bloques = secciones_fuente(texto)
    evidencia = '\n'.join(bloques.get(clave, '') for clave in ('llegada', 'resumen', 'desarrollo', 'intro'))
    for patron, seguimiento in _FOCOS:
        if re.search(patron, evidencia, re.I):
            herramienta = next((nombre for usa, nombre in _HERRAMIENTAS if re.search(usa, evidencia, re.I)), '')
            herramienta = f' Revisar el efecto de {herramienta} si se practicó en la sesión.' if herramienta else ''
            return limitar('Para revisión profesional: ' + seguimiento + herramienta, espacio)
    return ''
