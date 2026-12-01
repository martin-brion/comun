"""plugins.ninguno: cumple permisos, captura y aviso sin hacer nada ni leer secretos."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config, extensiones as ext, puntos, secretos  # noqa: E402
from archivo.errores import NoAplica  # noqa: E402
from archivo.plugins import ninguno  # noqa: E402


class Ninguno(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        self.addCleanup(secretos.registrar, None)

    def test_los_tres_puntos_validan(self):
        config.registrar({"proveedores": {"permisos": "ninguno", "captura": "ninguno", "aviso": "ninguno"}})
        for punto in ("permisos", "captura", "aviso"):
            self.assertIs(puntos.proveedor(punto), ninguno)

    def test_sin_diagnosticos(self):
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "/ninguno" in d], [])

    def test_permisos(self):
        def prohibido(nombre):
            raise AssertionError("no se leen secretos: " + nombre)
        secretos.registrar(prohibido)
        with ninguno.abrir_cliente(object()) as cliente:
            self.assertIsNone(cliente)
        self.assertEqual(ninguno.capacidades, frozenset())
        for miembro in ("correr_plan", "bootstrap", "temporal_lote", "ace_servicio"):
            with self.assertRaises(NoAplica):
                getattr(ninguno, miembro)()
        with self.assertRaises(NoAplica):
            puntos.exigir("permisos", ninguno, "plan")

    def test_captura(self):
        self.assertIsNone(ninguno.cargar_metadatos("cualquier-carpeta", "20260101"))
        self.assertEqual(ninguno.dias_disponibles("cualquier-carpeta"), [])
        self.assertIsInstance(ninguno.etiqueta_score, str)
        self.assertIsInstance(ninguno.aviso_sin_metadatos, str)
        with self.assertRaises(NoAplica):
            puntos.exigir("captura", ninguno, "imap")

    def test_aviso(self):
        self.assertEqual(ninguno.nombre, "ninguno")
        self.assertIsNone(ninguno.avisar("asunto", "cuerpo"))


if __name__ == "__main__":
    unittest.main()
