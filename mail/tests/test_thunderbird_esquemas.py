"""Cada llamada del complemento a la API de Thunderbird, contra los esquemas del Thunderbird instalado.

La fuente de verdad de la API es lo que trae cada versión en `omni.ja` (un zip): los `.json` de
`chrome/messenger/content/messenger/schemas/` y `chrome/toolkit/content/extensions/schemas/` dicen qué funciones y
eventos hay, desde qué manifest y con qué permisos. Esta prueba lee `complemento/*.js`, junta cada
`messenger.<espacio>.<función>(` y comprueba que exista en manifest v3 y que el manifiesto pida sus permisos. Se
saltea si no hay un Thunderbird instalado (`MAIL_THUNDERBIRD_OMNI` apunta a otro `omni.ja`).
"""
import json
import os
import re
import unittest
import zipfile

from mail.thunderbird import instalar as inst

OMNI = os.environ.get("MAIL_THUNDERBIRD_OMNI", r"C:\Program Files\Mozilla Thunderbird\omni.ja")
PROHIBIDAS = {("messages", "delete"), ("messages", "deleteAttachments"), ("messages", "sendMessage"),
              ("compose", "sendMessage"), ("folders", "delete")}


def _json(texto):
    texto = re.sub(r"^\s*//.*$", "", texto, flags=re.M)
    return json.loads(re.sub(r"/\*.*?\*/", "", texto, flags=re.S))


def _vale_en_v3(o):
    return o.get("min_manifest_version", 0) <= 3 <= o.get("max_manifest_version", 99)


@unittest.skipUnless(os.path.isfile(OMNI), "no hay un Thunderbird instalado")
class TestContraLosEsquemas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.espacios, cls.permisos_conocidos, cls.solo_opcionales = {}, set(), set()
        with zipfile.ZipFile(OMNI) as z:
            for nombre in z.namelist():
                if not (nombre.endswith(".json") and "/schemas/" in nombre and "content" in nombre):
                    continue
                for ns in _json(z.read(nombre).decode("utf-8")):
                    if ns.get("namespace") == "manifest":
                        for t in ns.get("types", []):
                            tipo = t.get("$extend") or t.get("id") or ""
                            for c in t.get("choices", []):
                                if "Permission" in tipo:
                                    cls.permisos_conocidos.update(c.get("enum", []))
                                    if "OptionalOnly" in tipo:
                                        cls.solo_opcionales.update(c.get("enum", []))
                        continue
                    cls.espacios.setdefault(ns["namespace"], []).append(ns)
        with open(os.path.join(inst.COMPLEMENTO, "manifest.json"), encoding="utf-8") as fh:
            cls.manifiesto = json.load(fh)
        cls.codigo = ""
        for nombre in ("ordenes.js", "fondo.js"):
            with open(os.path.join(inst.COMPLEMENTO, nombre), encoding="utf-8") as fh:
                cls.codigo += fh.read()

    def _definiciones(self, espacio):
        out = []
        for ns in self.espacios.get(espacio, []):
            if not _vale_en_v3(ns):
                continue
            out.append(ns)
            if ns.get("$import"):       # el espacio importado trae sus funciones; la versión la dice cada una
                out.extend(self.espacios.get(ns["$import"], []))
        return out

    def llamadas(self):
        return sorted(set(re.findall(r"messenger\.((?:[A-Za-z]+\.)+)([A-Za-z]+)\(", self.codigo)))

    def test_cada_funcion_y_evento_existe_en_manifest_v3_con_sus_permisos(self):
        pedidos = set(self.manifiesto["permissions"])
        revisadas = 0
        for espacio, funcion in self.llamadas():
            espacio = espacio.rstrip(".")
            evento = None
            if espacio.split(".")[-1].startswith("on") and funcion in ("addListener", "removeListener"):
                espacio, evento = espacio.rsplit(".", 1)
            defs = self._definiciones(espacio)
            self.assertTrue(defs, f"no existe el espacio messenger.{espacio}")
            buscado = evento or funcion
            hallado = [(ns, f) for ns in defs for f in ns.get("events" if evento else "functions", [])
                       if f["name"] == buscado and _vale_en_v3(f)]
            self.assertTrue(hallado, f"messenger.{espacio}.{buscado} no existe en manifest v3")
            ns, f = hallado[0]
            requeridos = {p for p in (ns.get("permissions") or []) + (f.get("permissions") or [])
                          if not p.startswith("manifest:")}
            self.assertLessEqual(requeridos, pedidos, f"messenger.{espacio}.{buscado} necesita {requeridos}")
            self.assertNotIn((espacio, buscado), PROHIBIDAS)
            revisadas += 1
        self.assertGreater(revisadas, 30)

    def test_los_permisos_existen_y_el_envio_no_esta(self):
        for p in self.manifiesto["permissions"]:
            self.assertIn(p, self.permisos_conocidos)
        self.assertIn("messages.send", self.solo_opcionales, "enviar solo se puede pedir como opcional")
        self.assertNotIn("optional_permissions", self.manifiesto)

    def test_el_registro_del_host_es_donde_lo_busca_thunderbird(self):
        with zipfile.ZipFile(OMNI) as z:
            nm = z.read("modules/NativeManifests.sys.mjs").decode("utf-8")
        self.assertIn('const REGPATH = "Software\\\\Mozilla";', nm)
        self.assertIn('"NativeMessagingHosts"', nm)


if __name__ == "__main__":
    unittest.main()
