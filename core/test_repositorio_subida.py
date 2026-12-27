import io
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import docx
import pymupdf as fitz
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import DocumentoRepositorioClinico, PerfilPsicologo, UsuarioPerfil
from .repositorio_archivos import MAX_ARCHIVO, MAX_TEXTO


class RepositorioSubidaTests(TestCase):
    def setUp(self):
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        ajustes = override_settings(MEDIA_ROOT=temporal.name)
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        self.media = Path(temporal.name)
        self.admin = User.objects.create_user('direccion', is_staff=True)
        self.paciente = User.objects.create_user('consultante')
        self.doctor = User.objects.create_user('doctor-repo')
        self.psicologo = PerfilPsicologo.objects.create(usuario=self.doctor, cedula_profesional='repo-test')
        self.client.force_login(self.admin)
        self.url = reverse('subir_documento_repositorio')

    def subir(self, archivo=None, **campos):
        datos = dict(categoria='otros', titulo='Documento de prueba', es_institucional='true')
        datos.update(campos)
        if archivo is not None:
            datos['archivo'] = archivo
        return self.client.post(self.url, datos)

    def comprobar_archivo(self, respuesta, contenido):
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        documento = DocumentoRepositorioClinico.objects.get(pk=respuesta.json()['documento']['id'])
        with documento.archivo.open('rb') as archivo:
            self.assertEqual(archivo.read(), contenido)
        return documento

    def test_txt_y_nota_sin_archivo(self):
        r = self.subir(SimpleUploadedFile('notas.txt', b'Contenido indexable'), descripcion='Observaciones')
        doc = self.comprobar_archivo(r, b'Contenido indexable')
        self.assertIn('Contenido indexable', doc.contenido_extraido)
        self.assertIn('Observaciones', doc.contenido_extraido)
        self.assertIn('X-Upload-ID', r)
        self.assertEqual(self.subir(descripcion='Nota directa').status_code, 200)

    def test_pdf_y_docx_reales_extraidos_en_proceso_aislado(self):
        with fitz.open() as pdf:
            pdf.new_page().insert_text((72, 72), 'Texto PDF indexable')
            contenido_pdf = pdf.tobytes()
        word = docx.Document()
        word.add_paragraph('Texto Word indexable')
        salida = io.BytesIO()
        word.save(salida)
        for nombre, datos, texto in [('prueba.pdf', contenido_pdf, 'Texto PDF indexable'),
                                     ('prueba.docx', salida.getvalue(), 'Texto Word indexable')]:
            with self.subTest(nombre=nombre):
                r = self.subir(SimpleUploadedFile(nombre, datos))
                documento = self.comprobar_archivo(r, datos)
                self.assertIn(texto, documento.contenido_extraido)
                self.assertEqual(r.json()['aviso'], '')

    def test_pdf_danado_se_conserva_con_aviso(self):
        r = self.subir(SimpleUploadedFile('danado.pdf', b'PDF invalido'))
        self.comprobar_archivo(r, b'PDF invalido')
        self.assertIn('No se pudo extraer', r.json()['aviso'])

    @patch('core.repositorio_archivos.subprocess.run', side_effect=subprocess.TimeoutExpired('parser', 8))
    def test_timeout_extraccion_no_impide_guardar(self, ejecutar):
        r = self.subir(SimpleUploadedFile('lento.pdf', b'original completo'))
        self.comprobar_archivo(r, b'original completo')
        self.assertIn('tardó demasiado', r.json()['aviso'])
        self.assertEqual(ejecutar.call_args.kwargs['timeout'], 8)

    def test_limite_texto_no_recorta_original(self):
        datos = b'a' * (MAX_TEXTO + 300)
        r = self.subir(SimpleUploadedFile('largo.txt', datos))
        doc = self.comprobar_archivo(r, datos)
        self.assertLess(len(doc.contenido_extraido), MAX_TEXTO + 100)
        self.assertTrue(r.json()['aviso'])

    def test_validaciones_no_guardan(self):
        casos = [dict(titulo=''), dict(titulo='a' * 256), dict(categoria='invalida'),
                 dict(es_institucional='false', paciente_id='invalido')]
        for datos in casos:
            self.assertEqual(self.subir(**datos).status_code, 400)
        r = self.subir(SimpleUploadedFile('grande.txt', b'a' * (MAX_ARCHIVO + 1)))
        self.assertEqual(r.status_code, 413)
        self.assertEqual(DocumentoRepositorioClinico.objects.count(), 0)

    def test_permisos_y_consultantes_asignados(self):
        self.client.force_login(self.paciente)
        self.assertEqual(self.subir().status_code, 403)
        self.client.force_login(self.doctor)
        self.assertEqual(self.subir(es_institucional='false', paciente_id=self.paciente.pk).status_code, 403)
        UsuarioPerfil.objects.create(usuario=self.paciente, nombre='Consultante', psicologo_asignado=self.psicologo)
        self.assertEqual(self.subir(es_institucional='false', paciente_id=self.paciente.pk).status_code, 200)

    def test_csrf_sigue_obligatorio(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        self.assertEqual(cliente.post(self.url, {}).status_code, 403)

    @patch('core.models.DocumentoRepositorioClinico.save', side_effect=RuntimeError('DB no disponible'))
    def test_fallo_bd_devuelve_json_y_limpia_archivo(self, guardar):
        r = self.subir(SimpleUploadedFile('notas.txt', b'contenido'))
        self.assertEqual(r.status_code, 500)
        self.assertEqual(r.json()['status'], 'error')
        self.assertIn('X-Upload-ID', r)
        self.assertFalse(any(p.is_file() for p in self.media.rglob('*')))

    def test_pagina_incluye_indicador_y_csrf(self):
        r = self.client.get(reverse('repositorio_clinico'))
        self.assertContains(r, 'repoUploadProgress')
        self.assertContains(r, 'csrfmiddlewaretoken')
        self.assertContains(r, 'js/repositorio_subida.js')
