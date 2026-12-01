"""nucleo.store_fs y nucleo.rutas: rutas del registro, montajes CIFS y la raíz que valida el proveedor de `almacen`."""
import hashlib
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from archivo.nucleo import store_fs  # noqa: E402

BS = chr(92)
MOUNTS = ("srv:/c /mnt/correo cifs rw 0 0\n//srv/c" + BS + "040d /mnt/correo" + BS + "040archivado smb3 rw 0 0\n"
          "tmpfs /tmp tmpfs rw 0 0\ncorto\n")


class Rutas(unittest.TestCase):
    def test_relativa_y_partes(self):
        self.assertEqual(store_fs.relativa("store", "colectivo", "x"), "store" + BS + "colectivo" + BS + "x")
        self.assertEqual(store_fs.relativa(BS + "a" + BS, "/b/", ""), "a" + BS + "b")
        self.assertEqual(store_fs.partes_de("store/a" + BS + "b"), ["store", "a", "b"])
        for malo in ("C:" + BS + "x", "a" + BS + ".." + BS + "b", BS + BS + "srv" + BS + "x"):
            with self.assertRaises(ValueError):
                store_fs.partes_de(malo)

    def test_en_raiz(self):
        self.assertEqual(store_fs.en_raiz("raiz", "store" + BS + "a" + BS + "b.eml").parts, ("raiz", "store", "a", "b.eml"))
        with self.assertRaises(ValueError):
            store_fs.en_raiz("raiz", ".." + BS + "x")

    def test_montaje(self):
        m = store_fs.montaje_cifs("/mnt/correo/x", MOUNTS)
        self.assertEqual((m["punto"], m["tipo"]), ("/mnt/correo", "cifs"))
        self.assertEqual(store_fs.montaje_cifs("/mnt/correo archivado", MOUNTS)["tipo"], "smb3")
        self.assertIsNone(store_fs.montaje_cifs("/tmp/x", MOUNTS))
        self.assertIsNone(store_fs.montaje_cifs("/otro", MOUNTS))

    def test_es_unc(self):
        self.assertEqual([store_fs.es_unc(x) for x in (BS + BS + "s" + BS + "x", "//s/x", "C:" + BS + "x", "x")],
                         [True, True, False, False])

    def test_sha256(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "a.bin")
            with open(ruta, "wb") as fh:
                fh.write(b"dato" * 400000)
            self.assertEqual(store_fs.sha256_archivo(ruta), hashlib.sha256(b"dato" * 400000).hexdigest())


class ValidarRaiz(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)

    def test_sin_proveedor_configurado(self):
        self.assertIsNone(store_fs.validar_raiz("/x", True))
        with self.assertRaises(ConfigError):
            store_fs.validar_raiz("/x")

    def test_delega_en_el_proveedor(self):
        config.registrar({"proveedores": {"almacen": "smb"}})
        self.assertIsNone(store_fs.validar_raiz(BS + BS + "srv" + BS + "c"))
        with mock.patch.object(store_fs.os, "name", "posix"):
            motivo = store_fs.validar_raiz("/mnt/x", False, mounts="")
        self.assertIn("no es un montaje CIFS (¿falló el montaje?)", motivo)

    def test_tipos_cifs_de_la_configuracion(self):
        self.assertEqual(store_fs.TIPOS_CIFS, ("cifs", "smb3"))


if __name__ == "__main__":
    unittest.main()
