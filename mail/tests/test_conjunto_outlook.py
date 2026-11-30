"""La parte de Outlook se carga con solo sus 11 archivos (CONTRATO §7.1).

Una instalación copia una lista fija de archivos y su ingesta importa `asunto_sha1` al cargar: ningún archivo nuevo
puede ser requisito de `mail.outlook.lectura` ni de `mail.outlook.compat`. Se copia el conjunto a un temporal, sin el
resto del paquete, y se importa en un Python aislado (`-I`: ni el directorio actual ni PYTHONPATH).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ayuda import RAIZ  # noqa: E402

CONJUNTO = (
    "mail/__init__.py", "mail/adaptador.py", "mail/cli.py", "mail/config.py", "mail/politicas.py", "mail/texto.py",
    "mail/outlook/__init__.py", "mail/outlook/lectura.py", "mail/outlook/redaccion.py", "mail/outlook/ventana.py",
    "mail/outlook/compat.py",
)

CODIGO = """
import sys
sys.path.insert(0, sys.argv[1])
import mail.outlook.lectura as lectura
import mail.outlook.compat as compat
assert lectura.asunto_sha1("RE: Fw:  Hola   Mundo") == "459567d3bde4418b7fe302ff9809c4b0befaf7dd"
assert lectura.huella_cuerpo("uno dos") == {"palabras": 2}
assert lectura.CARPETAS_POR_DEFECTO == (3, 4, 5, 6, 16, 23)
assert callable(compat.fachada)
assert "mail.huellas" not in sys.modules
print("ok")
"""


class ConjuntoOutlook(unittest.TestCase):
    def test_se_importa_con_solo_los_once_archivos(self):
        for rel in CONJUNTO:
            self.assertTrue(os.path.isfile(os.path.join(RAIZ, rel)), rel)
        with tempfile.TemporaryDirectory() as d:
            for rel in CONJUNTO:
                destino = os.path.join(d, rel)
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                shutil.copyfile(os.path.join(RAIZ, rel), destino)
            r = subprocess.run([sys.executable, "-I", "-B", "-c", CODIGO, d], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", cwd=d)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
