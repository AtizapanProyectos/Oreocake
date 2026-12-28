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
_METADATOS_MEET = re.compile(
    r'^(?:sesion hope\b|invitad[oa]s?\b|archivos adjuntos\b|registros de la reunion\b|'
    r'revisa las notas de gemini\b|obten sugerencias y descubre\b|como gemini toma notas\b|'
    r'quieres ver mas\b|ver las notas completas\b|recuerda que siempre puedes acceder a tus notas\b|'
    r'(?:ene|feb|mar|abr|may|jun|jul|ago|sep|sept|oct|nov|dic)\.? \d{1,2},? \d{4}(?:\s*\.{3})?$)'
)
_NOMBRE_EN_PASOS = re.compile(r'[A-ZÁÉÍÓÚÜÑ][\w-]+(?:\s+[A-ZÁÉÍÓÚÜÑ][\w-]+){2,5}')
_ACUERDO = r'\b(?:acordamos|acordaron|se acord[oó]|tarea acordada|acuerdo para la pr[oó]xima sesi[oó]n)\b'
_REGISTRO = r'\b(?:registro|anotar|anote|registrar)\b'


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


def limpiar_meet(texto, nombres=()):
    def normalizar(linea):
        return unicodedata.normalize('NFKD', linea.casefold()).encode('ascii', 'ignore').decode().strip(' ¿?*#')

    conocidos = {normalizar(nombre) for nombre in nombres if nombre}
    limpio = []
    pasos = False
    lineas = texto_unicode(texto).splitlines()
    for indice, origen in enumerate(lineas):
        linea = origen.strip()
        normal = normalizar(linea)
        if not linea:
            if limpio and limpio[-1]:
                limpio.append('')
            continue
        if normal in conocidos or _METADATOS_MEET.match(normal):
            continue
        titulo = _titulo(linea)
        if titulo:
            pasos = titulo == 'pasos'
        if pasos and _NOMBRE_EN_PASOS.fullmatch(linea):
            siguiente = next((lineas[pos].strip() for pos in range(indice + 1, len(lineas))
                              if lineas[pos].strip()), '')
            if siguiente.startswith(('*', '•', '-')):
                continue
        limpio.append(linea)
    return '\n'.join(limpio).strip()


def limitar(texto, maximo):
    texto = re.sub(r'\n(?:[ \t]*\n){2,}', '\n\n', texto_unicode(texto)).strip()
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
    for linea in limpiar_meet(texto).splitlines():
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


def seguimiento_paciente(material, campos):
    tarea = 'Para la próxima sesión, anota una pregunta o un tema que quieras retomar con tu psicólogo.'
    recomendacion = 'Al empezar tu próxima consulta, comenta si hubo algún cambio que quieras revisar.'
    bloques = secciones_fuente(material)
    # Los «Próximos pasos» de Meet pueden ser sugerencias. Solo buscar acuerdos explícitos.
    acuerdos = '\n'.join(valor for clave, valor in bloques.items() if clave != 'pasos')
    for frase in re.split(r'(?<=[.!?])\s+|\n+', acuerdos):
        if not re.search(_ACUERDO, frase, re.I) or re.search(r'\bno\b', frase, re.I):
            continue
        tema = re.search(r'\b(?:pensamientos?|emociones|situaciones)\b', frase, re.I)
        if tema and re.search(_REGISTRO, frase, re.I):
            detalle = tema[0].lower()
            tarea = f'Retoma el registro de {detalle} acordado en sesión. Lleva un ejemplo a tu próxima consulta.'
            recomendacion = 'Al revisar el registro con tu psicólogo, comenta qué fue fácil o difícil de anotar.'
            break
        if re.search(r'\b(?:practicar|repasar|retomar)\b', frase, re.I):
            practica = next((nombre for patron, nombre in _HERRAMIENTAS if re.search(patron, frase, re.I)), '')
            if practica:
                tarea = f'Retoma {practica} como lo acordaste con tu psicólogo en sesión.'
                recomendacion = 'En la próxima consulta, comenta en qué momento pudiste usar la práctica y cómo te fue.'
                break
    aprendizaje = limpiar_meet(campos.get('aprendizaje_paciente', ''))
    objetivo = '\n\n'.join(filter(None, (limitar(aprendizaje, 520), tarea)))
    return {'objetivo_tarea': objetivo,
            'recomendaciones': limpiar_meet(campos.get('recomendaciones', '')) or recomendacion}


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
