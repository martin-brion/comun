"""El armado del texto, sin ningún cliente."""
import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mail import config, texto  # noqa: E402


class TextoAHtml(unittest.TestCase):
    def test_parrafos_enlaces_y_negrita(self):
        h = texto.texto_a_html("Hola Ana,\n\nMirá https://ejemplo.test/a.\n\n**Paso 1**\nlínea")
        self.assertEqual(h.count("<p style='margin:0 0 10px 0'>"), 3)
        self.assertIn('<a href="https://ejemplo.test/a">https://ejemplo.test/a</a>.', h)
        self.assertIn("<b>Paso 1</b><br>", h)

    def test_escapa_lo_que_parece_html(self):
        self.assertIn("&lt;script&gt;", texto.texto_a_html("<script>alert(1)</script>"))

    def test_nota_ia(self):
        self.assertIn(texto.NOTA_IA, texto.texto_a_html("Hola", nota_ia=True))

    def test_avisa_la_firma_a_mano(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            texto.texto_a_html("Hola.\n\nSaludos cordiales.\nAna")
        self.assertIn("FIRMA A MANO", err.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            texto.texto_a_html("Gracias, Juan.")
        self.assertEqual(err.getvalue(), "")


class Direcciones(unittest.TestCase):
    def test_punto_y_coma_coma_y_comillas(self):
        self.assertEqual(texto._direcciones('"Pérez, Juan" <j@x.test>; b@y.test, c@z.test'),
                         ['"Pérez, Juan" <j@x.test>', "b@y.test", "c@z.test"])
        self.assertEqual(texto._direcciones(None), [])
        self.assertEqual(texto._direcciones(["a@x.test", " ", "b@x.test"]), ["a@x.test", "b@x.test"])

    def test_lista(self):
        self.assertEqual(texto._lista("a.pdf,b.pdf"), ["a.pdf", "b.pdf"])
        self.assertEqual(texto._lista("c.pdf"), ["c.pdf"])


class Configuracion(unittest.TestCase):
    def test_toml_simple(self):
        self.assertEqual(config._toml_simple("cliente = \"doble\"  # comentario\npoliticas = 'C:\\x\\p.py'\nenviar = false\n"),
                         {"cliente": "doble", "politicas": "C:\\x\\p.py", "enviar": False})

    def test_sin_variable_no_hay_configuracion(self):
        viejo = os.environ.pop("MAIL_CONFIG", None)
        try:
            self.assertEqual(config.leer(), {})
        finally:
            if viejo is not None:
                os.environ["MAIL_CONFIG"] = viejo


if __name__ == "__main__":
    unittest.main()
