"""Cada llamada del complemento a la API de Thunderbird, contra los esquemas del Thunderbird instalado.

La fuente de verdad de la API es lo que trae cada versión en `omni.ja` (un zip): los `.json` de
`chrome/messenger/content/messenger/schemas/` y `chrome/toolkit/content/extensions/schemas/` dicen qué funciones y
eventos hay, desde qué manifest, con qué permisos y qué valores acepta cada argumento.

- Los nombres y permisos: se lee `complemento/*.js`, se junta cada `messenger.<espacio>.<función>(` y se comprueba que
  exista en manifest v3 y que el manifiesto pida sus permisos.
- Los valores: la prueba de Node (`thunderbird_complemento.test.js`) registra cada llamada que el complemento le hace
  a su `messenger` simulado; acá se valida cada argumento contra el esquema de su parámetro (tipos, valores de una
  lista cerrada como el `mode` de `compose.saveMessage`, propiedades que no existen en manifest v3).

Se saltea si no hay un Thunderbird instalado (`MAIL_THUNDERBIRD_OMNI` apunta a otro `omni.ja`); la parte de los
valores, también si no hay Node.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from mail.thunderbird import instalar as inst

OMNI = os.environ.get("MAIL_THUNDERBIRD_OMNI", r"C:\Program Files\Mozilla Thunderbird\omni.ja")
NODE = shutil.which("node")
AQUI = os.path.dirname(os.path.abspath(__file__))
PROHIBIDAS = {("messages", "delete"), ("messages", "deleteAttachments"), ("messages", "sendMessage"),
              ("compose", "sendMessage"), ("folders", "delete")}


def _json(texto):
    texto = re.sub(r"^\s*//.*$", "", texto, flags=re.M)
    return json.loads(re.sub(r"/\*.*?\*/", "", texto, flags=re.S))


def _vale_en_v3(o):
    return o.get("min_manifest_version", 0) <= 3 <= o.get("max_manifest_version", 99)


class Esquemas:
    """Los esquemas de un `omni.ja`, con un validador de argumentos para manifest v3."""

    def __init__(self, omni):
        self.espacios, self.tipos, self.permisos_conocidos, self.solo_opcionales = {}, {}, set(), set()
        with zipfile.ZipFile(omni) as z:
            for nombre in z.namelist():
                if not (nombre.endswith(".json") and "/schemas/" in nombre and "content" in nombre):
                    continue
                for ns in _json(z.read(nombre).decode("utf-8")):
                    if ns.get("namespace") == "manifest":
                        for t in ns.get("types", []):
                            tipo = t.get("$extend") or t.get("id") or ""
                            for c in t.get("choices", []):
                                if "Permission" in tipo:
                                    self.permisos_conocidos.update(c.get("enum", []))
                                    if "OptionalOnly" in tipo:
                                        self.solo_opcionales.update(c.get("enum", []))
                        continue
                    self.espacios.setdefault(ns["namespace"], []).append(ns)
                    for t in ns.get("types", []):
                        if t.get("id") and _vale_en_v3(t):
                            self.tipos.setdefault(f"{ns['namespace']}.{t['id']}", (ns["namespace"], t))

    def definiciones(self, espacio):
        out = []
        for ns in self.espacios.get(espacio, []):
            if not _vale_en_v3(ns):
                continue
            out.append(ns)
            if ns.get("$import"):       # el espacio importado trae sus funciones; la versión la dice cada una
                out.extend(self.espacios.get(ns["$import"], []))
        return out

    def funcion(self, nombre):
        espacio, fn = nombre.rsplit(".", 1)
        for ns in self.definiciones(espacio):
            for f in ns.get("functions", []):
                if f["name"] == fn and _vale_en_v3(f):
                    return ns["namespace"], f
        return None, None

    def _tipo(self, ref, ns):
        for clave in ((ref,) if "." in ref else ()) + (f"{ns}.{ref}",):
            if clave in self.tipos:
                return self.tipos[clave]
        for clave, valor in self.tipos.items():          # un tipo del espacio importado, sin calificar
            if clave.rsplit(".", 1)[1] == ref:
                return valor
        return None, None

    def errores(self, valor, esquema, ns, ruta):
        if "$ref" in esquema:
            ns2, t = self._tipo(esquema["$ref"], ns)
            return [] if t is None else self.errores(valor, t, ns2, ruta)
        if "choices" in esquema:
            opciones = [c for c in esquema["choices"] if _vale_en_v3(c)]
            if any(not self.errores(valor, c, ns, ruta) for c in opciones):
                return []
            return [f"{ruta}: {valor!r} no es ninguna de las opciones del esquema"]
        tipo = esquema.get("type")
        if tipo in (None, "any", "function"):
            return []
        if tipo == "string":
            if not isinstance(valor, str):
                return [f"{ruta}: {valor!r} no es texto"]
            lista = [e["name"] if isinstance(e, dict) else e for e in esquema.get("enum", [])]
            return [f"{ruta}: {valor!r} no está entre {lista}"] if lista and valor not in lista else []
        if tipo == "integer":
            ok = isinstance(valor, int) and not isinstance(valor, bool) and valor >= esquema.get("minimum", valor)
            return [] if ok else [f"{ruta}: {valor!r} no es un entero válido"]
        if tipo == "number":
            return [] if isinstance(valor, (int, float)) and not isinstance(valor, bool) else [f"{ruta}: no es número"]
        if tipo == "boolean":
            return [] if isinstance(valor, bool) else [f"{ruta}: {valor!r} no es booleano"]
        if tipo == "array":
            if not isinstance(valor, list):
                return [f"{ruta}: {valor!r} no es una lista"]
            return [e for i, v in enumerate(valor) for e in self.errores(v, esquema.get("items", {}), ns, f"{ruta}[{i}]")]
        if tipo == "object":
            if esquema.get("isInstanceOf"):
                ok = isinstance(valor, dict) and valor.get("__instancia__") == esquema["isInstanceOf"]
                return [] if ok else [f"{ruta}: no es un {esquema['isInstanceOf']}"]
            if not isinstance(valor, dict):
                return [f"{ruta}: {valor!r} no es un objeto"]
            props = {k: p for k, p in (esquema.get("properties") or {}).items() if _vale_en_v3(p)}
            out = []
            for k, v in valor.items():
                if k in props:
                    if not (v is None and props[k].get("optional")):
                        out += self.errores(v, props[k], ns, f"{ruta}.{k}")
                elif not (esquema.get("additionalProperties") or esquema.get("patternProperties")):
                    out.append(f"{ruta}: la propiedad {k!r} no existe en manifest v3")
            out += [f"{ruta}: falta {k!r}" for k, p in props.items() if not p.get("optional") and k not in valor]
            return out
        return []

    def validar_llamada(self, nombre, args):
        ns, f = self.funcion(nombre)
        if f is None:
            return [f"{nombre} no existe en manifest v3"]
        params = [p for p in f.get("parameters", [])
                  if not (p.get("type") == "function" and p.get("name") == "callback")]
        if len(args) > len(params):
            return [f"{nombre}: {len(args)} argumentos y el esquema tiene {len(params)}"]
        out = []
        for i, p in enumerate(params):
            v = args[i] if i < len(args) else None
            if v is None:
                if not p.get("optional"):
                    out.append(f"{nombre}: falta {p.get('name')}")
                continue
            out += self.errores(v, p, ns, f"{nombre}({p.get('name')})")
        return out


@unittest.skipUnless(os.path.isfile(OMNI), "no hay un Thunderbird instalado")
class TestContraLosEsquemas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.esq = Esquemas(OMNI)
        with open(os.path.join(inst.COMPLEMENTO, "manifest.json"), encoding="utf-8") as fh:
            cls.manifiesto = json.load(fh)
        cls.codigo = ""
        for nombre in ("ordenes.js", "fondo.js"):
            with open(os.path.join(inst.COMPLEMENTO, nombre), encoding="utf-8") as fh:
                cls.codigo += fh.read()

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
            defs = self.esq.definiciones(espacio)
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
            self.assertIn(p, self.esq.permisos_conocidos)
        self.assertIn("messages.send", self.esq.solo_opcionales, "enviar solo se puede pedir como opcional")
        self.assertNotIn("optional_permissions", self.manifiesto)

    def test_el_registro_del_host_es_donde_lo_busca_thunderbird(self):
        with zipfile.ZipFile(OMNI) as z:
            nm = z.read("modules/NativeManifests.sys.mjs").decode("utf-8")
        self.assertIn('const REGPATH = "Software\\\\Mozilla";', nm)
        self.assertIn('"NativeMessagingHosts"', nm)

    def test_el_validador_rechaza_valores_que_el_esquema_no_acepta(self):
        malas = [("compose.saveMessage", [1, {"mode": "borrador"}]),
                 ("compose.beginReply", [1, "replyToEverybody", {}]),
                 ("compose.beginForward", [1, "forward", {}]),
                 ("messages.list", ["account1://Inbox", {"sortType": "fecha"}]),
                 ("messages.query", [{"folderId": "account1://Inbox", "unread": True}]),     # solo manifest v2
                 ("messages.getRaw", [1, {"data_format": "Texto"}]),
                 ("messageDisplay.open", [{"messageId": 1, "location": "popup"}]),
                 ("messages.update", [1, {"leido": True}]),
                 ("compose.saveMessage", ["1"])]
        for nombre, args in malas:
            self.assertTrue(self.esq.validar_llamada(nombre, args), f"{nombre}{args} debería ser inválida")
        self.assertEqual(self.esq.validar_llamada("compose.saveMessage", [1, {"mode": "draft"}]), [])
        self.assertEqual(self.esq.validar_llamada("compose.beginReply", [1, "replyToAll", {}]), [])


@unittest.skipUnless(os.path.isfile(OMNI), "no hay un Thunderbird instalado")
class TestCabecerasDeLaRedaccion(unittest.TestCase):
    """Lo que la API de redacción deja escribir del borrador (CONTRATO §7.2, «Políticas» y «Cambios a un borrador»).

    `replyTo` se escribe con `setComposeDetails`. In-Reply-To y References, no: `ComposeDetails` no las tiene y
    `customHeaders` solo acepta `X-` (no `X-Mozilla-`), `List-` y `MSIP_Labels`. Por eso el adaptador las escribe
    reescribiendo el borrador guardado. Si un Thunderbird nuevo las deja escribir, esta prueba falla: ahí conviene ir
    por el camino directo."""

    @classmethod
    def setUpClass(cls):
        cls.esq = Esquemas(OMNI)
        _, cls.detalles = cls.esq._tipo("ComposeDetails", "compose")
        with zipfile.ZipFile(OMNI) as z:
            cls.ext_compose = z.read("chrome/messenger/content/messenger/parent/ext-compose.js").decode("utf-8")

    def test_reply_to_existe_y_se_puede_escribir(self):
        p = self.detalles["properties"]["replyTo"]
        self.assertTrue(_vale_en_v3(p))
        self.assertEqual(p.get("$ref"), "ComposeRecipientList")
        self.assertNotIn("read-only", (p.get("description") or "").lower())
        self.assertEqual(self.esq.validar_llamada("compose.setComposeDetails",
                                                  [1, {"replyTo": ["persona@ejemplo.test"], "to": [], "cc": []}]), [])

    def test_in_reply_to_y_references_no_son_de_compose_details(self):
        nombres = {k.lower().replace("-", "").replace("_", "") for k in self.detalles["properties"]}
        self.assertFalse(nombres & {"inreplyto", "references", "headers"}, sorted(nombres))
        _, cabecera = self.esq._tipo("CustomHeader", "compose")
        self.assertIn("must be prefixed by <var>X-</var>", cabecera["properties"]["name"]["description"])

    @unittest.skipUnless(NODE, "hace falta Node")
    def test_custom_headers_rechaza_las_cabeceras_del_hilo(self):
        m = re.search(r"const ALLOWED_CUSTOM_HEADER_NAMES = \[[^\]]*\];.*?function sanitizeCustomHeaderName\("
                      r"headerName\) \{.*?\n\}", self.ext_compose, re.S)
        self.assertIsNotNone(m, "cambió cómo Thunderbird valida customHeaders: revisar la escritura del hilo")
        codigo = m.group(0) + ("\nconsole.log(JSON.stringify(['In-Reply-To', 'References', 'X-Algo', 'X-Mozilla-Keys']"
                               ".map(sanitizeCustomHeaderName)));")
        p = subprocess.run([NODE, "-e", codigo], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), [None, None, "x-algo", None])


@unittest.skipUnless(os.path.isfile(OMNI) and NODE, "hace falta un Thunderbird instalado y Node")
class TestValoresDeLasLlamadas(unittest.TestCase):
    """Los argumentos que el complemento pasa de verdad (los que registra la prueba de Node), contra el esquema."""

    @classmethod
    def setUpClass(cls):
        cls.esq = Esquemas(OMNI)
        tmp = tempfile.mkdtemp(prefix="mail-tb-")
        try:
            ruta = os.path.join(tmp, "llamadas.json")
            p = subprocess.run([NODE, os.path.join(AQUI, "thunderbird_complemento.test.js")], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=120,
                               env=dict(os.environ, MAIL_TB_LLAMADAS=ruta))
            if p.returncode != 0:
                raise AssertionError(p.stdout + p.stderr)
            with open(ruta, encoding="utf-8") as fh:
                cls.llamadas = json.load(fh)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cada_argumento_vale_para_el_esquema(self):
        errores = [e for nombre, args in self.llamadas for e in self.esq.validar_llamada(nombre, args)]
        self.assertEqual(errores, [])
        self.assertGreater(len({n for n, _ in self.llamadas}), 25)

    def test_los_modos_criticos_se_usan_y_valen(self):
        def valores(nombre, i, clave=None):
            out = set()
            for n, args in self.llamadas:
                if n == nombre and len(args) > i:
                    out.add(args[i].get(clave) if clave else args[i])
            return out
        self.assertEqual(valores("compose.saveMessage", 1, "mode"), {"draft"})
        self.assertEqual(valores("compose.beginReply", 1), {"replyToSender", "replyToAll"})
        self.assertEqual(valores("compose.beginForward", 1), {"forwardInline"})
        self.assertEqual(valores("messages.list", 1, "sortType"), {"date"})
        self.assertEqual(valores("messages.getRaw", 1, "data_format"), {"BinaryString"})
        self.assertEqual(valores("messageDisplay.open", 0, "location"), {"window"})

    def test_lo_que_usa_importar_vale(self):
        """`importar` (CONTRATO §2.6) crea carpetas con `folders.create` y mails con `messages.import`."""
        importa = [args for n, args in self.llamadas if n == "messages.import"]
        crea = [args for n, args in self.llamadas if n == "folders.create"]
        self.assertTrue(importa and crea)
        for archivo, carpeta, props in importa:
            self.assertEqual(archivo, {"__instancia__": "File"})
            self.assertIsInstance(carpeta, str)
            self.assertEqual(self.esq.validar_llamada("messages.import", [archivo, carpeta, props]), [])
            self.assertEqual(props, {"read": True})
        self.assertIn("Ofertas/2026 100%", [nombre for _, nombre in crea])
        self.assertEqual(self.esq.validar_llamada("folders.create", ["account1://", "Ofertas/2026 100%"]), [])
        self.assertTrue(self.esq.validar_llamada("messages.import", [{"__instancia__": "File"}, "account1://", {"leido": True}]))


if __name__ == "__main__":
    unittest.main()
