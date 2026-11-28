"""El comparador: dos lados iguales dan iguales, y un cambio de comportamiento se ve."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ayuda import RAIZ  # noqa: E402

from mail.outlook import comparar  # noqa: E402

FACHADAS = os.path.join(RAIZ, "ejemplo", "fachadas")
SOLO = ["--solo", "listar", "--solo", "nuevo borrador", "--solo", "lib direcciones"]


class Comparador(unittest.TestCase):
    def correr(self, otra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            codigo = comparar.main(["--anterior", FACHADAS, "--fachadas", otra] + SOLO)
        return codigo, out.getvalue()

    def test_lados_iguales(self):
        codigo, out = self.correr(FACHADAS)
        self.assertEqual(codigo, 0, out)
        self.assertIn("3 escenarios: 3 iguales, 0 distintos", out)

    def test_un_cambio_se_ve(self):
        with tempfile.TemporaryDirectory() as d:
            otra = os.path.join(d, "fachadas")
            shutil.copytree(FACHADAS, otra)
            ruta = os.path.join(otra, "politicas_de_la_casa.py")
            with open(ruta, encoding="utf-8") as fh:
                t = fh.read()
            t = t.replace("def con_cuerpo(operacion, borrador, opciones):\n",
                          "def con_cuerpo(operacion, borrador, opciones):\n    borrador.Subject += ' (cambiado)'\n")
            with open(ruta, "w", encoding="utf-8") as fh:
                fh.write(t)
            codigo, out = self.correr(otra)
        self.assertEqual(codigo, 1)
        self.assertIn("DISTINTO  nuevo borrador  (estado)", out)
        self.assertIn("igual     listar", out)


class Base(unittest.TestCase):
    def test_la_prosa_no_cambia_la_huella_y_el_codigo_si(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "x.py")

            def huella(texto):
                with open(ruta, "w", encoding="utf-8") as fh:
                    fh.write(texto)
                return comparar.huellas_de_funciones(ruta)["f"]
            a = huella('def f(x):\n    """Uno."""\n    return x + 1\n')
            b = huella('def f(x):\n    """Otro texto, otra prosa."""\n    # comentario\n    return x + 1\n')
            c = huella('def f(x):\n    """Uno."""\n    return x + 2\n')
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_otra_herramienta_no_es_la_base(self):
        cambios = comparar.verificar_base(FACHADAS)
        self.assertTrue(any("ya no está" in c for c in cambios))


if __name__ == "__main__":
    unittest.main()
