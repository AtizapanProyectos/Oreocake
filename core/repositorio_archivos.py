"""Extracción opcional y acotada; el proceso hijo nunca carga Django ni accede a la BD."""
import io
import json
import logging
from pathlib import Path
import subprocess
import sys
import zipfile

MAX_ARCHIVO = 10 * 1024 * 1024
MAX_TEXTO = 100_000
MAX_PAGINAS = 100
TIEMPO_EXTRACCION = 8

# El proyecto no configura LOGGING: emitir estas etapas también en Railway.
logger = logging.getLogger('core.repositorio_subidas')
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False


def extraer_texto_repositorio(archivo):
    extension = Path(archivo.name).suffix.lower()
    if extension not in {'.pdf', '.docx', '.txt', '.csv'}:
        return '', ('El archivo DOC se guardó sin texto indexado. Usa DOCX para habilitar la búsqueda por contenido.'
                    if extension == '.doc' else '')
    try:
        archivo.seek(0)
        if extension in {'.txt', '.csv'}:
            datos = archivo.read(MAX_TEXTO + 1)
            return datos[:MAX_TEXTO].decode('utf-8', errors='ignore'), (
                'Se indexó solo el inicio del texto; el archivo original se conserva completo.'
                if len(datos) > MAX_TEXTO else '')
        # Un parser nativo puede bloquearse dentro de una página. Un proceso terminable
        # pone un límite real a esa espera sin dejar hilos trabajando en gunicorn.
        resultado = subprocess.run(
            [sys.executable, '-I', str(Path(__file__).resolve()), extension],
            input=archivo.read(MAX_ARCHIVO + 1), capture_output=True,
            timeout=TIEMPO_EXTRACCION, check=True,
        )
        datos = json.loads(resultado.stdout)
        return datos['texto'], datos['aviso']
    except subprocess.TimeoutExpired:
        return '', 'La extracción tardó demasiado. El archivo se guardó sin texto indexado.'
    except Exception:
        return '', 'No se pudo extraer el texto. El archivo se guardó y puede consultarse directamente.'
    finally:
        archivo.seek(0)


def _extraer(datos, extension):
    partes = []
    longitud = 0
    parcial = False
    if extension == '.pdf':
        import pymupdf as fitz
        with fitz.open(stream=datos, filetype='pdf') as documento:
            if documento.needs_pass:
                raise ValueError('PDF protegido')
            parcial = len(documento) > MAX_PAGINAS
            for indice in range(min(len(documento), MAX_PAGINAS)):
                texto = documento[indice].get_text()
                partes.append(texto[:MAX_TEXTO - longitud])
                longitud += len(texto) + 1
                if longitud >= MAX_TEXTO:
                    parcial = True
                    break
    else:
        import docx
        with zipfile.ZipFile(io.BytesIO(datos)) as comprimido:
            if sum(item.file_size for item in comprimido.infolist()) > 20 * 1024 * 1024:
                raise ValueError('DOCX expandido demasiado grande')
        documento = docx.Document(io.BytesIO(datos))
        for parrafo in documento.paragraphs:
            texto = parrafo.text.strip()
            if not texto:
                continue
            partes.append(texto[:MAX_TEXTO - longitud])
            longitud += len(texto) + 1
            if longitud >= MAX_TEXTO:
                parcial = True
                break
    texto = '\n'.join(partes)[:MAX_TEXTO]
    aviso = ('Se indexó parte del contenido; el archivo original se conserva completo.' if parcial else '')
    if not texto.strip():
        aviso = 'Archivo guardado sin texto extraíble. Los documentos escaneados requieren OCR para buscar por contenido.'
    return {'texto': texto, 'aviso': aviso}


if __name__ == '__main__':
    datos = sys.stdin.buffer.read(MAX_ARCHIVO + 1)
    if len(datos) > MAX_ARCHIVO:
        raise ValueError('Archivo demasiado grande')
    sys.stdout.buffer.write(json.dumps(_extraer(datos, sys.argv[1])).encode('utf-8'))
