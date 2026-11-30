"""plugins.eml: el proveedor `eml` de `archivo.destino/1` (CONTRATO §2.3), el árbol solo. Es el destino por defecto:
`reconstruir` anda sin cliente de correo, `comparar` solo con `--huellas` de archivo y `aprobar` sale con `NoAplica`."""
import importlib
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, extensiones as ext, puntos  # noqa: E402
from archivo.errores import NoAplica  # noqa: E402
import test_reconstruir as tr  # noqa: E402  (el módulo: así no se descubren dos veces sus clases)


class Validacion(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)

    def test_es_el_destino_por_defecto(self):
        eml = importlib.import_module("archivo.plugins.eml")
        self.assertIs(puntos.proveedor("destino"), eml)
        self.assertEqual((eml.nombre, eml.origen_huellas, eml.capacidades, eml.verbos), ("eml", "", frozenset(), {}))
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "destino/1/eml" in d], [])

    def test_no_tiene_huellas_ni_restaurar(self):
        eml = puntos.proveedor("destino")
        for capacidad in ("huellas", "restaurar"):
            with self.assertRaises(NoAplica):
                puntos.exigir("destino", eml, capacidad)


class ArbolSolo(tr.Mundo):
    def setUp(self):
        super().setUp()
        self.r = tr.instalar(self, destino="eml")

    def test_arbol_y_comparar_con_huellas_de_archivo(self):
        rc, out, err = self.arbol_lote()
        self.assertEqual(rc, 0, out + err)
        self.huellas()
        rc, out, _ = tr.correr(self.r, "comparar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                               "--huellas", self.ruta("huellas.json"))
        self.assertEqual(rc, 0, out)
        self.assertIn("Comparación: VERDE", out)

    def test_aprobar_sale_con_no_aplica(self):
        self.arbol_lote()
        rc, _, err = tr.correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                               "--aprobado-por", "ANA")
        self.assertEqual(rc, 3)
        self.assertIn("archivo.destino: el proveedor configurado (eml) no tiene «huellas»", err)
        self.assertFalse(os.path.exists(self.ruta("arbol/aprobacion_regeneracion.json")))

    def test_sin_los_verbos_de_outlook(self):
        rc, _, err = tr.correr(self.r, "pst", "--arbol", self.ruta("arbol"), "--pst-dir", self.ruta("."))
        self.assertEqual(rc, 2)
        self.assertIn("invalid choice", err)


if __name__ == "__main__":
    unittest.main()
