"""El instalador del puente de Thunderbird, con un registro simulado: lo que deja en disco, el `.xpi` y sus permisos,
el lanzador y la clave de native messaging."""
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from mail.thunderbird import instalar as inst
from mail.thunderbird import puente

PERMISOS = {"accountsRead", "accountsFolders", "messagesRead", "messagesMove", "messagesUpdate", "messagesImport",
            "compose", "compose.save", "addressBooks", "nativeMessaging", "alarms"}


class RegistroSimulado:
    def __init__(self, valores=None):
        self.valores = dict(valores or {})

    def leer(self, clave):
        return self.valores.get(clave)

    def escribir(self, clave, valor):
        self.valores[clave] = valor

    def borrar(self, clave):
        self.valores.pop(clave, None)


class TestInstalar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mail-tb-")
        self.carpeta = os.path.join(self.tmp, "instalacion")
        self.python = os.path.join(self.tmp, "py", "python.exe")
        self.reg = RegistroSimulado()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def instalar(self, **kw):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(self.tmp, "local")}):
            return inst.instalar(self.carpeta, python=self.python, registro=self.reg, **kw)

    def test_deja_los_cuatro_archivos_y_registra_el_host(self):
        r = self.instalar()
        for nombre in ("puente.py", "puente.bat", "mail.thunderbird.puente.json", "mail-puente.xpi"):
            self.assertTrue(os.path.isfile(os.path.join(self.carpeta, nombre)), nombre)
        self.assertEqual(self.reg.valores, {inst.CLAVE: r["manifiesto"]})
        self.assertEqual(inst.CLAVE, "Software\\Mozilla\\NativeMessagingHosts\\mail.thunderbird.puente")
        with open(r["host"], "rb") as a, open(puente.__file__, "rb") as b:
            self.assertEqual(a.read(), b.read(), "el host es una copia exacta de puente.py")

    def test_el_manifiesto_del_host_solo_deja_entrar_al_complemento(self):
        r = self.instalar()
        with open(r["manifiesto"], encoding="utf-8") as fh:
            m = json.load(fh)
        self.assertEqual(m, {"name": "mail.thunderbird.puente", "type": "stdio", "path": r["lanzador"],
                             "allowed_extensions": ["mail-puente@componente.invalid"],
                             "description": m["description"]})

    def test_el_xpi_y_sus_permisos(self):
        r = self.instalar()
        with zipfile.ZipFile(r["xpi"]) as z:
            self.assertEqual(sorted(z.namelist()), ["fondo.js", "manifest.json", "ordenes.js"])
            m = json.loads(z.read("manifest.json"))
        self.assertEqual(m["manifest_version"], 3)
        self.assertEqual(m["browser_specific_settings"]["gecko"]["id"], puente.ID_COMPLEMENTO)
        self.assertEqual(set(m["permissions"]), PERMISOS)
        for prohibido in ("messagesDelete", "compose.send", "messages.send", "messagesModifyPermanent"):
            self.assertNotIn(prohibido, m["permissions"] + m.get("optional_permissions", []))
        self.assertEqual(m["background"]["scripts"], ["ordenes.js", "fondo.js"])

    def test_el_lanzador_usa_la_variable_del_perfil_y_aisla_python(self):
        os.makedirs(os.path.join(self.tmp, "local"), exist_ok=True)
        self.carpeta = os.path.join(self.tmp, "local", "mail-thunderbird")
        self.python = os.path.join(self.tmp, "local", "Programs", "Python", "python.exe")
        r = self.instalar()
        with open(r["lanzador"], "rb") as fh:
            texto = fh.read().decode("ascii")
        self.assertTrue(texto.startswith("@echo off\r\n"), "sin @echo off, cmd ensucia el canal de stdout")
        self.assertIn('"%LOCALAPPDATA%\\Programs\\Python\\python.exe" -I -B -X utf8 '
                      '"%LOCALAPPDATA%\\mail-thunderbird\\puente.py" %*\r\n', texto)

    def test_pythonw_se_cambia_por_python(self):
        os.makedirs(os.path.dirname(self.python))
        open(self.python, "w").close()
        self.python = os.path.join(os.path.dirname(self.python), "pythonw.exe")
        self.assertTrue(self.instalar()["python"].endswith("python.exe"))

    def test_una_ruta_que_la_consola_no_lee_frena_con_un_mensaje(self):
        self.python = os.path.join(self.tmp, "Público", "python.exe")
        with mock.patch.object(inst, "_pagina_oem", return_value="ascii"):
            with self.assertRaisesRegex(RuntimeError, "--carpeta"):
                self.instalar()

    def test_los_porcentajes_se_duplican(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": "", "APPDATA": "", "USERPROFILE": ""}):
            self.assertEqual(inst._ruta_para_bat("C:\\a%b\\p.exe"), "C:\\a%%b\\p.exe")

    def test_desinstalar_revierte_y_no_toca_otra_instalacion(self):
        r = self.instalar()
        hecho = inst.desinstalar(self.carpeta, registro=self.reg)
        self.assertEqual(hecho["clave"], "borrada")
        self.assertEqual(len(hecho["archivos"]), 4)
        self.assertFalse(os.path.exists(self.carpeta))
        self.assertEqual(self.reg.valores, {})
        self.instalar()
        self.reg.valores[inst.CLAVE] = "C:\\otra\\instalacion.json"
        hecho = inst.desinstalar(self.carpeta, registro=self.reg)
        self.assertIn("no se tocó", hecho["clave"])
        self.assertEqual(self.reg.valores, {inst.CLAVE: "C:\\otra\\instalacion.json"})
        self.assertTrue(r["anterior"] is None)

    def test_estado_sin_thunderbird(self):
        self.instalar()
        e = inst.estado(self.carpeta, registro=self.reg)
        self.assertTrue(all(e["archivos"].values()))
        self.assertFalse(e["sesion"])
        self.assertIn("no contesta", e["puente"])


if __name__ == "__main__":
    unittest.main()
