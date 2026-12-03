import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase

from core.panel_bienestar_tectum import construir_sentimiento, _cache_key


class LecturaEmocionalTectumTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.paquetes = [
            {"id": "b1", "semana": 1, "texto": "sesion: estrés por sobrecarga laboral"},
            {"id": "b2", "semana": 2, "texto": "sesion: estabilidad y avance"},
        ]
        notas = patch("core.panel_bienestar_tectum._bitacoras", side_effect=lambda *a: self.paquetes)
        notas.start()
        self.addCleanup(notas.stop)

    def respuesta(self, **extra):
        return (json.dumps({"sintesis": "Conviene atender las cargas de trabajo.",
                            "alertas": ["Dar seguimiento al descanso."], **extra}),
                "modelo-prueba", 10, 10)

    def construir(self, **kwargs):
        return construir_sentimiento(2026, 11, [], usuario=123, **kwargs)

    def metricas(self, resultado):
        return {k: resultado[k] for k in (
            "emo", "tm", "hallazgo", "notas", "emocion_principal", "emocion_pct", "fuente")}

    def sin_ia(self):
        with patch("core.panel_bienestar_tectum._llamar_groq", side_effect=RuntimeError("sin servicio")), \
                self.assertLogs("core.panel_bienestar_tectum", level="ERROR"):
            return self.construir(forzar=True)

    def test_graficas_y_porcentajes_son_iguales_con_ia_sin_ia_y_refresh(self):
        base = self.sin_ia()
        self.assertTrue(base["emo"])
        self.assertEqual(base["notas"], 2)
        self.assertEqual(base["fuente"], "palabras")
        self.assertEqual(base["sintesis"], "")
        with patch("core.panel_bienestar_tectum._llamar_groq", return_value=self.respuesta()) as groq:
            con_ia = self.construir(forzar=True)
            self.assertIn("Dar seguimiento al descanso.", con_ia["sintesis"])
            self.assertEqual(self.metricas(base), self.metricas(con_ia))
            self.assertEqual(self.metricas(base), self.metricas(self.construir(forzar=True)))
            self.assertEqual(groq.call_count, 2)
        self.assertEqual(self.metricas(base), self.metricas(self.sin_ia()))

    def test_ia_no_puede_cambiar_categorias_ni_conteos(self):
        base = self.sin_ia()
        respuesta = self.respuesta(
            clasificaciones=[{"id": "b1", "emocion": "Bienestar positivo"}],
            emo=[["Bienestar positivo", [999], "rojo"]],
            emocion_pct=100, notas=999, hallazgo=["otro hallazgo"],
        )
        with patch("core.panel_bienestar_tectum._llamar_groq", return_value=respuesta):
            self.assertEqual(self.metricas(base), self.metricas(self.construir(forzar=True)))

    def test_limite_ia_mantiene_todas_las_metricas(self):
        base = self.sin_ia()
        cache.set("tectum-bienestar-ia-rl:123", 8)
        with patch("core.panel_bienestar_tectum._llamar_groq") as groq:
            limitada = self.construir(forzar=True)
            groq.assert_not_called()
        self.assertEqual(self.metricas(base), self.metricas(limitada))
        self.assertIn("temporalmente limitados", limitada["ia_nota"])

    def test_perder_cache_no_cambia_metricas(self):
        with patch("core.panel_bienestar_tectum._llamar_groq", return_value=self.respuesta()):
            original = self.construir()
            self.assertEqual(self.construir(), original)
        cache.clear()
        self.assertEqual(self.metricas(original), self.metricas(self.sin_ia()))

    def test_cambio_de_semana_o_contenido_actualiza_metricas_y_comentario(self):
        with patch("core.panel_bienestar_tectum._llamar_groq", return_value=self.respuesta()) as groq:
            original = self.construir()
            self.paquetes[0]["semana"] = 3
            self.assertNotEqual(original["emo"], self.construir()["emo"])
            self.paquetes[0]["texto"] = "sesion: ansiedad y miedo"
            self.assertNotEqual(original["emo"], self.construir()["emo"])
            self.assertEqual(groq.call_count, 3)

    def test_orden_no_altera_metricas_ni_identidad(self):
        clave = _cache_key(2026, 11, self.paquetes)
        base = self.sin_ia()
        self.paquetes.reverse()
        self.assertEqual(clave, _cache_key(2026, 11, self.paquetes))
        self.assertEqual(self.metricas(base), self.metricas(self.sin_ia()))

    def test_respuesta_ia_invalida_no_oculta_graficas(self):
        base = self.sin_ia()
        for contenido in ("no es json", '{}', '{"sintesis": "Correo a@ejemplo.test", "alertas": [123]}'):
            with self.subTest(contenido=contenido), \
                    patch("core.panel_bienestar_tectum._llamar_groq", return_value=(contenido, "prueba", 0, 0)), \
                    self.assertLogs("core.panel_bienestar_tectum", level="ERROR"):
                resultado = self.construir(forzar=True)
            self.assertEqual(self.metricas(base), self.metricas(resultado))
            self.assertEqual(resultado["sintesis"], "")

    def test_todas_las_notas_se_cuentan_aunque_contexto_ia_tenga_tope(self):
        self.paquetes = [{"id": f"b{i:03}", "semana": 1, "texto": "estrés laboral"}
                         for i in range(81)]
        base = self.sin_ia()
        with patch("core.panel_bienestar_tectum._llamar_groq", return_value=self.respuesta()):
            con_ia = self.construir(forzar=True)
        self.assertEqual(self.metricas(base), self.metricas(con_ia))
        self.assertEqual(sum(sum(e[1]) for e in con_ia["emo"]), 81)
        self.assertIn("80 de 81", con_ia["ia_nota"])

    def test_mes_vacio_no_llama_a_ia(self):
        self.paquetes = []
        with patch("core.panel_bienestar_tectum._llamar_groq") as groq:
            self.assertEqual(self.construir()["fuente"], "vacio")
            groq.assert_not_called()
