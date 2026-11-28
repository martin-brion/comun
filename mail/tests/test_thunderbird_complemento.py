"""El JavaScript del complemento de Thunderbird, en Node contra un `messenger` simulado
(`thunderbird_complemento.test.js`). Sin Node, la prueba se saltea sola."""
import os
import shutil
import subprocess
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "no hay Node en esta máquina")
class TestComplementoEnNode(unittest.TestCase):
    def test_ordenes_y_fondo(self):
        p = subprocess.run([NODE, os.path.join(AQUI, "thunderbird_complemento.test.js")], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertRegex(p.stdout, r"(\d+) de \1 bien")


if __name__ == "__main__":
    unittest.main()
