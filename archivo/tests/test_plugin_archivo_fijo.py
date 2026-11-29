"""plugins.archivo_fijo: el directorio de una instalación sin grupos que administrar (CONTRATO §2.3, §7)."""
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, extensiones as ext, puntos  # noqa: E402
from archivo.errores import NoAplica, codigo_de  # noqa: E402
from archivo.plugins import archivo_fijo  # noqa: E402
from test_plugin_ad import CONFIG, instalar  # noqa: E402


class ArchivoFijo(unittest.TestCase):
    def setUp(self):
        instalar(self)
        config.registrar(dict(CONFIG, proveedores=dict(CONFIG["proveedores"], directorio="archivo_fijo")))

    def test_es_un_proveedor_valido_sin_capacidades(self):
        prov = puntos.proveedor("directorio")
        self.assertIs(prov, archivo_fijo)
        self.assertEqual((prov.nombre, prov.administra_grupos, prov.capacidades), ("archivo_fijo", False, frozenset()))
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if d.startswith("archivo.directorio/1/archivo_fijo")], [])

    def test_no_tiene_nada_que_ejecutar(self):
        for miembro in ("estado_grupos", "ejecutar_plan_grupos", "cuenta_servicio"):
            self.assertFalse(hasattr(archivo_fijo, miembro))
        with self.assertRaises(NoAplica) as cm:
            puntos.exigir("directorio", puntos.proveedor("directorio"), "grupos")
        self.assertEqual(codigo_de(cm.exception), 3)
        self.assertIn("archivo_fijo", str(cm.exception))

    def test_grupos_sale_con_codigo_3_por_el_verbo(self):
        from archivo.__main__ import main
        self.assertEqual(main(["grupos", "ensayo", "--padron", "x", "--buckets", "y", "--plan", "z"]), 3)

    def test_importarlo_no_lee_configuracion(self):
        import importlib
        config.reiniciar()
        importlib.reload(archivo_fijo)


if __name__ == "__main__":
    unittest.main()
