"""Las fachadas: importar el nombre viejo da el módulo del componente, y sustituir un nombre ahí lo sustituye para
las llamadas internas (CONTRATO §8)."""
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ayuda import RAIZ, ConOutlook, id_de  # noqa: E402

from mail.outlook import compat, lectura, redaccion, ventana  # noqa: E402

FACHADAS = os.path.join(RAIZ, "ejemplo", "fachadas")


class Fachada(ConOutlook, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.previos = {n: sys.modules.get(n) for n in compat.MODULOS}

    def tearDown(self):
        for n, m in self.previos.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m
        for n in ("CONSTANTE_DE_LA_CASA",):
            if hasattr(lectura, n):
                delattr(lectura, n)
        super().tearDown()

    def test_el_nombre_viejo_es_el_modulo_del_componente(self):
        extras = types.SimpleNamespace(CONSTANTE_DE_LA_CASA=7)
        compat.fachada("outlook_read", lectura, extras, ["CONSTANTE_DE_LA_CASA"])
        import outlook_read
        self.assertIs(outlook_read, lectura)
        self.assertEqual(outlook_read.CONSTANTE_DE_LA_CASA, 7)
        from outlook_read import _por_id, quitar_destinatarios  # noqa: F401  (privados que otros importan)

    def test_patch_del_nombre_viejo_llega_a_las_llamadas_internas(self):
        compat.fachada("outlook_read", lectura)
        compat.fachada("outlook_ui", ventana)
        import outlook_read
        import outlook_ui
        cot = id_de(self.app, "Cotización de tornillos M8")
        with mock.patch.object(outlook_ui, "mostrar") as mostrar:
            outlook_read.responder(cot, "Va.")
        mostrar.assert_called_once()
        with mock.patch.object(outlook_read, "_por_id", side_effect=LookupError("sustituido")):
            with self.assertRaisesRegex(LookupError, "sustituido"):
                outlook_read.leer(cot)
        self.assertEqual(outlook_read.leer(cot)["asunto"], "Cotización de tornillos M8")

    def test_un_extra_reemplaza_una_funcion_del_componente(self):
        original = redaccion.texto_a_html
        extras = types.SimpleNamespace(texto_a_html=lambda texto, nota_ia=False, linkify=True: "<p>de la casa</p>")
        try:
            compat.fachada("outlook_mail", redaccion, extras, ["texto_a_html"])
            app, it = redaccion.crear("pedro@proveedor.test", "x", "texto plano")
            self.assertTrue(it.HTMLBody.startswith("<p>de la casa</p>"))
        finally:
            redaccion.texto_a_html = original


class FachadasDeEjemplo(unittest.TestCase):
    def test_corren_como_script(self):
        """`python outlook_read.py cuentas` desde la carpeta de las fachadas, con el Outlook simulado."""
        codigo = ("import runpy, sys; sys.path.insert(0, %r); from mail.outlook import doble\n"
                  "with doble.instalar(doble.BUZON_EJEMPLO):\n"
                  "    sys.argv = ['outlook_read.py', 'cuentas']\n"
                  "    runpy.run_path(%r, run_name='__main__')\n") % (RAIZ, os.path.join(FACHADAS, "outlook_read.py"))
        p = subprocess.run([sys.executable, "-B", "-c", codigo], capture_output=True, text=True, encoding="utf-8",
                           cwd=FACHADAS, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ana@ejemplo.test                    | personal TE | store: ana@ejemplo.test", p.stdout)


if __name__ == "__main__":
    unittest.main()
