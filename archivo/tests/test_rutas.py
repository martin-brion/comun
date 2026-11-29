"""nucleo.rutas: `es_remota` y `ruta_larga`."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo.nucleo import rutas  # noqa: E402

BS = chr(92)


class RutasLargas(unittest.TestCase):
    def test_es_remota(self):
        if os.name == "nt":      # en Linux `abspath` no entiende la barra invertida (igual que la herramienta en uso)
            self.assertTrue(rutas.es_remota(BS + BS + "srv" + BS + "share" + BS + "x"))
        self.assertTrue(rutas.es_remota("//srv/share/x"))
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(rutas.es_remota(d))

    def test_ruta_larga(self):
        with mock.patch.object(rutas.os, "name", "posix"):
            self.assertEqual(rutas.ruta_larga("/a/b"), os.path.abspath("/a/b"))
        with mock.patch.object(rutas.os, "name", "nt"), mock.patch.object(
                rutas.os.path, "abspath", lambda s: s):
            self.assertEqual(rutas.ruta_larga(BS + BS + "srv" + BS + "x"), BS + BS + "?" + BS + "UNC" + BS + "srv" + BS + "x")
            self.assertEqual(rutas.ruta_larga("C:" + BS + "x"), BS + BS + "?" + BS + "C:" + BS + "x")
            self.assertEqual(rutas.ruta_larga(BS + BS + "?" + BS + "C:" + BS + "x"), BS + BS + "?" + BS + "C:" + BS + "x")


if __name__ == "__main__":
    unittest.main()
