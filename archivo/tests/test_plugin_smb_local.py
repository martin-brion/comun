"""plugins.smb y plugins.local: el punto `archivo.almacen/1`."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config, extensiones as ext, puntos  # noqa: E402
from archivo.nucleo import store_fs  # noqa: E402
from archivo.plugins import local, smb  # noqa: E402

BS = chr(92)
MOUNTS = "//srv/c /mnt/correo cifs rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n"


class Almacen(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)

    def test_validan_como_proveedores(self):
        for nombre in ("smb", "local"):
            config.registrar({"proveedores": {"almacen": nombre}})
            prov = puntos.proveedor("almacen")
            self.assertEqual(prov.capacidades, frozenset())
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "almacen" in d], [])

    def test_smb_unc(self):
        self.assertIsNone(smb.validar_raiz(BS + BS + "srv" + BS + "c" + BS + "x"))
        self.assertIsNone(smb.validar_raiz("//srv/c/x"))

    def test_smb_linux(self):
        with mock.patch.object(smb.os, "name", "posix"):
            self.assertIsNone(smb.validar_raiz("/mnt/correo/x", mounts=MOUNTS))
            self.assertIn("no es un montaje CIFS (¿falló el montaje?)", smb.validar_raiz("/tmp/x", mounts=MOUNTS))
            config.registrar({"almacen": {"smb": {"aviso_montaje": "`montar-correo`"}}})
            self.assertIn("(¿falló `montar-correo`?)", smb.validar_raiz("/tmp/x", mounts=MOUNTS))

    def test_smb_windows_y_permitir_local(self):
        with mock.patch.object(smb.os, "name", "nt"):
            motivo = smb.validar_raiz("C:" + BS + "x")
        self.assertTrue(motivo.startswith("tiene que ser una ruta UNC del share"))
        self.assertIsNone(smb.validar_raiz("/lo-que-sea", permitir_local=True))

    def test_local(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(local.validar_raiz(d))
            self.assertIsNone(store_fs.validar_raiz(d, True))
            motivo = local.validar_raiz(os.path.join(d, "no-existe"))
        self.assertIn("no es una carpeta que exista", motivo)
        self.assertIn("no es una carpeta", local.validar_raiz(None))

    def test_store_fs_delega_en_local(self):
        config.registrar({"proveedores": {"almacen": "local"}})
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(store_fs.validar_raiz(d))
            self.assertIsNotNone(store_fs.validar_raiz(os.path.join(d, "x")))


if __name__ == "__main__":
    unittest.main()
