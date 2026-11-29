"""Las fachadas: importar el nombre viejo da el heredero, sustituir un nombre ahí lo sustituye para las llamadas
internas, el docstring de siempre sale en `--help` y un extra no pisa sin aviso (CONTRATO §8)."""
import importlib
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from archivo import compat  # noqa: E402
from archivo.errores import ExtensionError  # noqa: E402

HEREDERO = '''\
"""Docstring del heredero (genérico)."""
import argparse
import sys

CONSTANTE = 1


def _interna():
    return "del componente"


def publica():
    return _interna()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n", type=int, default=0)
    a = ap.parse_args(argv)
    print(f"n={a.n} {publica()}")
    return 0


def como_script():
    sys.exit(main())
'''

POLITICAS = '''\
"""El módulo de la casa, de juguete."""
def _de_la_casa():
    return "de la casa"
CONSTANTE = 99
EXTRAS = {"viejo_juguete": ("_de_la_casa",)}
__all__ = ["_de_la_casa", "CONSTANTE"]
'''

FACHADA = '''\
"""Docstring de siempre de la herramienta vieja."""
import politicas_juguete
from herederos_juguete import modulo
from archivo import compat
compat.fachada(__name__ if __name__ != "__main__" else "viejo_juguete", modulo, politicas_juguete,
               politicas_juguete.EXTRAS.get("viejo_juguete"), doc=__doc__)
if __name__ == "__main__":
    modulo.como_script()
'''

FACHADA_SUBMODULO = '''\
import politicas_juguete
from herederos_juguete import modelo
from archivo import compat
compat.fachada("paquete_viejo.modelo", modelo, politicas_juguete, politicas_juguete.EXTRAS.get("modelo"))
'''


class Fachadas(unittest.TestCase):
    MODULOS = ("viejo_juguete", "politicas_juguete", "herederos_juguete", "herederos_juguete.modulo",
               "herederos_juguete.modelo", "paquete_viejo", "paquete_viejo.modelo")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        os.makedirs(os.path.join(t, "herederos_juguete"))
        os.makedirs(os.path.join(t, "paquete_viejo"))
        archivos = {
            "herederos_juguete/__init__.py": "",
            "herederos_juguete/modulo.py": HEREDERO,
            "herederos_juguete/modelo.py": HEREDERO,
            "politicas_juguete.py": POLITICAS,
            "viejo_juguete.py": FACHADA,
            "paquete_viejo/__init__.py": '"""El paquete viejo de la casa."""\n',
            "paquete_viejo/modelo.py": FACHADA_SUBMODULO,
        }
        for rel, texto in archivos.items():
            with open(os.path.join(t, *rel.split("/")), "w", encoding="utf-8") as fh:
                fh.write(texto)
        sys.path.insert(0, t)
        importlib.invalidate_caches()

    def tearDown(self):
        sys.path.remove(self.tmp.name)
        for n in self.MODULOS:
            sys.modules.pop(n, None)
        self.tmp.cleanup()

    def test_el_nombre_viejo_es_el_heredero(self):
        import viejo_juguete
        from herederos_juguete import modulo
        self.assertIs(viejo_juguete, modulo)
        self.assertIs(sys.modules["viejo_juguete"], modulo)
        self.assertEqual(viejo_juguete._de_la_casa(), "de la casa")
        self.assertEqual(viejo_juguete.CONSTANTE, 1)          # sin `nombres`, no se usa __all__ de la casa
        from viejo_juguete import _interna  # noqa: F401  (los privados siguen importables)

    def test_patch_object_llega_a_las_llamadas_internas(self):
        import viejo_juguete
        with mock.patch.object(viejo_juguete, "_interna", return_value="sustituido"):
            self.assertEqual(viejo_juguete.publica(), "sustituido")
        self.assertEqual(viejo_juguete.publica(), "del componente")
        viejo_juguete.CONSTANTE = 5
        from herederos_juguete import modulo
        self.assertEqual(modulo.CONSTANTE, 5)

    def test_submodulo_del_paquete_viejo(self):
        from paquete_viejo import modelo
        import paquete_viejo.modelo
        import paquete_viejo as paquete
        from herederos_juguete import modelo as heredero
        self.assertIs(modelo, heredero)
        self.assertIs(paquete_viejo.modelo, heredero)
        self.assertIs(paquete.modelo, heredero)
        self.assertIs(sys.modules["paquete_viejo.modelo"], heredero)
        with mock.patch.object(modelo, "_interna", return_value="sustituido"):
            self.assertEqual(heredero.publica(), "sustituido")
            self.assertEqual(paquete_viejo.modelo.publica(), "sustituido")

    def test_doc_es_la_ayuda(self):
        import viejo_juguete
        self.assertEqual(viejo_juguete.__doc__, "Docstring de siempre de la herramienta vieja.")
        entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
                       PYTHONPATH=os.pathsep.join([RAIZ, self.tmp.name]))
        p = subprocess.run([sys.executable, "-B", os.path.join(self.tmp.name, "viejo_juguete.py"), "--help"],
                           capture_output=True, text=True, encoding="utf-8", env=entorno, cwd=self.tmp.name)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("usage: viejo_juguete.py [-h] [--n N]", p.stdout)
        self.assertIn("Docstring de siempre de la herramienta vieja.", p.stdout)
        self.assertNotIn("heredero", p.stdout)
        p = subprocess.run([sys.executable, "-B", os.path.join(self.tmp.name, "viejo_juguete.py"), "--n", "3"],
                           capture_output=True, text=True, encoding="utf-8", env=entorno, cwd=self.tmp.name)
        self.assertEqual((p.returncode, p.stdout), (0, "n=3 del componente\n"), p.stderr)

    def test_choque_de_nombres_sin_y_con_reemplaza(self):
        from herederos_juguete import modulo
        casa = types.SimpleNamespace(_interna=lambda: "de la casa", CONSTANTE=2, NUEVO=3)
        with self.assertRaisesRegex(ExtensionError, "_interna"):
            compat.fachada("viejo_juguete", modulo, casa, ["NUEVO", "_interna"])
        self.assertFalse(hasattr(modulo, "NUEVO"))                 # nada a medias
        self.assertNotIn("viejo_juguete", sys.modules)
        compat.fachada("viejo_juguete", modulo, casa, ["NUEVO", "_interna"], reemplaza=["_interna"])
        self.assertEqual(modulo.publica(), "de la casa")
        self.assertEqual(modulo.NUEVO, 3)
        compat.fachada("viejo_juguete", modulo, casa, ["NUEVO", "_interna"], reemplaza=["_interna"])   # otra vez: igual
        with self.assertRaisesRegex(ExtensionError, "CONSTANTE"):
            compat.fachada("viejo_juguete", modulo, casa, ["CONSTANTE"])

    def test_extra_que_la_casa_no_define(self):
        from herederos_juguete import modulo
        with self.assertRaisesRegex(ExtensionError, "no define"):
            compat.fachada("viejo_juguete", modulo, types.SimpleNamespace(), ["FALTA"])
        with self.assertRaises(ExtensionError):
            compat.fachada("viejo_juguete", modulo, None, ["FALTA"])

    def test_herederos_declarados(self):
        for viejo, heredero in compat.HEREDEROS.items():
            with self.subTest(viejo=viejo):
                self.assertTrue(heredero.startswith("archivo."))
                if viejo not in ("alerta",):
                    self.assertEqual(heredero.rsplit(".", 1)[-1], viejo.rsplit(".", 1)[-1])


if __name__ == "__main__":
    unittest.main()
