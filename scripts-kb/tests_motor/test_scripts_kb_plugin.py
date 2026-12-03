"""scripts_kb contra el motor real: el paquete por el cargador de plugins de instancia, sus tools, la tarjeta y la huella,
y cada costura (motor.py) corrida de verdad contra el código del motor, con repos git y scripts falsos.

Corre DENTRO de una copia fijada del motor (scripts/test.sh la arma con git archive): necesita sus dependencias y Linux.

    SCRIPTS_KB_PLUGIN_DIR=<carpeta con scripts_kb/> python -m unittest -v tests.test_scripts_kb_plugin

Lo único que se reemplaza es lo que vive fuera del proceso: el forge (token), la reconciliación con el remoto, el servicio
de imágenes y el canal de chat. El resto (broker, runner de toolbelts, documentos, circuito de mail, pendientes) es el real.
"""
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from bot import (audit, broker, config, core, directo, extensiones, imagen, lotes, perfil, plugins, salas_personales,
                 turno_lote, workspace)
from bot.correo_motor import revision
from bot.identity import User

try:
    from tests.test_correo_motor import MAIL, configurar_funciones, regir_perfil_completo
    from tests.test_documento_mail import SMTP_FALSO
except ImportError:
    from test_correo_motor import MAIL, configurar_funciones, regir_perfil_completo
    from test_documento_mail import SMTP_FALSO

PLUGIN_DIR = Path(os.environ["SCRIPTS_KB_PLUGIN_DIR"])

# ----------------------------------------------------------------------------------- la carga, una vez, por el cargador real
# Con una sección `lote` mal tipada a propósito: la sala de lotes no se registra, queda en el log, y el resto del plugin
# carga igual (el cargador transaccional retira el plugin entero ante una excepción en `activar`).
_CONFIG_CARGA = tempfile.TemporaryDirectory()
(Path(_CONFIG_CARGA.name) / "scripts_kb.json").write_text(json.dumps({"schema": 1, "lote": True}), encoding="utf-8")


class _Registro(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lineas = []

    def emit(self, record):
        self.lineas.append(record.getMessage())


LOG_CARGA = _Registro()
logging.getLogger("scripts_kb.sala").addHandler(LOG_CARGA)
try:
    with patch.object(config, "PLUGINS_INSTANCIA", True), patch.object(config, "PLUGINS_DIR", PLUGIN_DIR), \
            patch.object(config, "FUNCIONES_CONFIG_DIR", _CONFIG_CARGA.name):
        CARGADOS = plugins.cargar_instancia()
finally:
    logging.getLogger("scripts_kb.sala").removeHandler(LOG_CARGA)
FALLOS = list(plugins.FALLOS)
DIAGNOSTICOS = extensiones.diagnosticos()
PAQUETE = sys.modules.get("plugins_instancia.scripts_kb")

TOOLS = ("script_ensayar", "script_aplicar", "script_lote", "script_pdf", "script_mail", "script_operacion")
LOGIN = "tester"

# Un solo script de prueba: imprime lo que recibe, arma un PDF con --out, arma un .eml con el contrato del mail y, como
# operación aplicable, imprime cómo se corrige.
SCRIPT = r'''import hashlib, json, os, sys, tempfile
args = sys.argv[1:]
def secreto(n):
    assert n not in os.environ, "la credencial no viaja por entorno"
    r = os.environ.get(n + "_FILE")
    return open(r, encoding="utf-8").read() if r else ""
def valor(flag):
    return args[args.index(flag) + 1]
print("argv=" + json.dumps(args))
print("cred=" + secreto("ODOO_LOGIN"))
print("salida_dir=" + os.environ.get("SALIDA_DIR", ""))
if "--fallar" in args:
    print("se cortó a mitad"); sys.exit(3)
if "--out" in args:
    open(os.path.join(valor("--out"), "registro 7.pdf"), "wb").write(b"%PDF-1.7 registro 7")
elif args and args[0] == "avisar":
    assert "--json" in args
    cuerpo = open(valor("--body-file"), encoding="utf-8").read()
    d = tempfile.mkdtemp(prefix="eml-op-")
    eml = os.path.join(d, "borrador.eml")
    para = valor("--to").split(",")
    open(eml, "wb").write(("From: %s\nTo: %s\nSubject: %s\n\n%s\n" % (valor("--cuenta"), ", ".join(para),
                           valor("--subject"), cuerpo)).encode("utf-8"))
    bcc = valor("--bcc").split(",") if "--bcc" in args else []
    print(json.dumps({"eml": eml, "de": valor("--cuenta"), "para": para, "cc": [], "cco": bcc, "reply_to": [],
                      "asunto": valor("--subject"), "texto": cuerpo, "adjuntos": [], "headers_ok": True,
                      "huella": hashlib.sha256(open(eml, "rb").read()).hexdigest()}))
elif "--carpeta" in args:
    print("lote=" + valor("--lote"))
    print("indice=" + open(os.path.join(valor("--carpeta"), "indice.json"), encoding="utf-8").read().replace("\n", ""))
else:
    print("Registro 7 listo.")
    print(json.dumps({"corregir": ["--id", "7"]}))
'''

BOT_JSON = {"schema": 1, "scripts": {"registro.py": {"aplicar": "--aplicar", "reservados": ["--enviar"],
                                                     "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"],
                                                     "entorno": {"SALIDA_DIR": "salida"}},
                                     "otro.py": {"aplicar": "--apply"}}}
RUTA = "apps/local/registro/registro.py"
OPERACIONES = {
    "imprimir": {"script": ["repo-a", RUTA], "entrega": "pdf", "verbo": True},
    "avisar": {"script": ["repo-a", RUTA], "entrega": "mail", "verbo": True},
    "procesar": {"script": ["repo-a", RUTA], "recibe_lote": True, "verbo": True},
    "cargar": {"script": ["repo-a", RUTA], "verbo": True, "escribe": True,
               "aplicar": "--aplicar", "corrige": {"deshacer": "anular", "ventana_min": 30}},
    "anotar": {"script": ["repo-a", RUTA], "verbo": True, "escribe": True, "aplicar": "--apply"},
    "anular": {"script": ["repo-a", RUTA], "verbo": True, "escribe": True, "aplicar": "--aplicar"},
}
CONFIG = {"schema": 1, "ejecutor": {"habilitado": True}, "lote": {"habilitado": True},
          "pdf": {"habilitado": True}, "mail": {"habilitado": True}, "operacion": {"habilitado": True},
          "tareas": {"habilitado": False}}


def _git(d, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@x", *args], cwd=d, check=True, capture_output=True)


class _Ctx(broker.Ctx):
    """Nivel 1 y bóveda abierta: lo que se prueba es el enlace con el motor, no el vault."""

    def __init__(self, user, *, privado=True):
        super().__init__(user, canal="matrix", uid=user.channel_uid, private_channel=privado)
        self.entregados, self.avisos = [], []
        self.deliver_file = self._entregar
        self.aviso_directo = self._aviso

    async def _entregar(self, path):
        self.entregados.append((Path(path).name, Path(path).read_bytes()))

    async def _aviso(self, texto):
        self.avisos.append(texto)

    def nivel1(self):
        return True

    def secreto(self, nombre):
        return {"ODOO_LOGIN": "ana.prueba", "ODOO_API_KEY": "clave-de-prueba", "MAIL_AA_USER": "ana@ejemplo.test",
                "MAIL_AA_PASS": "clave-de-casilla"}.get(nombre, "")

    async def forge_token(self):
        return "tok"


class CargaTest(unittest.TestCase):
    """El paquete carga por el cargador real, sin fallos, y registra lo que declara."""

    def test_carga_sin_fallos_ni_extensiones_huerfanas(self):
        # También con `{"lote": true}` en scripts_kb.json al cargar: SalaError en el log, no un AttributeError que retire
        # las herramientas de mail y operaciones junto con la sala.
        self.assertEqual(CARGADOS, ["scripts_kb"])
        self.assertEqual(FALLOS, [])
        self.assertEqual(DIAGNOSTICOS, [])
        self.assertIn("scripts_kb", revision.PLUGINS)
        self.assertNotIn("rendicion_prueba", salas_personales.TRAMITES)
        # El cargador leyó ESA configuración: el diagnóstico es el de la sección mal tipada, no el de una vacía.
        self.assertTrue(any("la sala de lotes no se registra: lote: es un objeto JSON" in x for x in LOG_CARGA.lineas),
                        LOG_CARGA.lineas)

    def test_registra_sus_tools_y_sus_marcas(self):
        for tool in TOOLS:
            self.assertIn(tool, broker.IMPL, tool)
            self.assertIs(plugins.TOOLS[tool].impl, broker.IMPL[tool])
        escritura = {t for t in TOOLS if config.MCP_PREFIX + t in broker.WRITE_TOOLS}
        self.assertEqual(escritura, {"script_aplicar", "script_operacion"})
        self.assertTrue({"script_aplicar", "script_operacion"} <= broker.TOOLS_CON_HUELLA)
        self.assertIn("script_mail", broker.TOOLS_INPUT_PRIVADO)
        self.assertTrue({"script_ensayar", "script_aplicar", "script_lote", "script_pdf"} <= broker.FILES_READ_TOOLS)
        self.assertEqual(perfil.GRUPOS["script_"], "scripts_kb")
        self.assertIn("scripts_kb", config.FUNCIONES)
        self.assertIn(("scripts_kb", PAQUETE.fondo.servicio), plugins.servicios())
        self.assertIn("scripts_kb", revision.PLUGINS)                        # el plugin de correo, desde activar
        self.assertIs(PAQUETE.PLUGIN_CORREO, revision.PLUGINS["scripts_kb"])

    def test_ninguna_escritura_va_sin_tarjeta(self):
        for tool in ("script_aplicar", "script_operacion"):
            self.assertIsNone(getattr(plugins.TOOLS[tool], "deshacer", None), tool)    # nunca «guardar sin preguntar»
            self.assertFalse(directo.habilitada(tool), tool)
            self.assertFalse(broker.es_ensayo(tool, {"pasos": [], "repo": "x", "script": "y", "args": []}), tool)
            self.assertIsNotNone(plugins.TOOLS[tool].huella)
            self.assertIsNotNone(plugins.TOOLS[tool].resumen)
            self.assertIn("La tarjeta es el único OK", plugins.TOOLS[tool].desc)
            self.assertNotIn("dale", plugins.TOOLS[tool].desc.lower())
        self.assertIn("lleva su propio OK", plugins.TOOLS["script_operacion"].desc)   # una corrección no se preaprueba

    def test_las_descripciones_entran_enteras(self):
        for tool in TOOLS:
            self.assertLessEqual(len(plugins.TOOLS[tool].desc), 2048, tool)


class _Banco(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for nombre, valor in {"DATA_DIR": root / "data", "WORKSPACES_DIR": root / "ws", "BASELINE_DIR": root / "base",
                              "ODOO_URL": "https://odoo.ejemplo.test", "ODOO_DB": "prueba", "ALL_REPOS": ["repo-a", "kb", "firmas"],
                              "MAIL_PAISES": ("AA",), "MAIL_CLIENTE_DEFAULT": "pop3"}.items():
            p = patch.object(config, nombre, valor)
            p.start()
            self.addCleanup(p.stop)
        config.BASELINE_DIR.mkdir(parents=True)
        for p in (patch.object(workspace, "reconciliar", AsyncMock(return_value="al dia")),):
            p.start()
            self.addCleanup(p.stop)
        if hasattr(config, "SCRIPTS_SIN_AISLAR"):
            # Sin el servicio del host del ejecutor aislado, el motor no corre ningún script del KB: corren dentro del bot con
            # el OK expreso de quien opera una instancia de prueba (scripts_gateway/README.md). Lo que se prueba acá es la
            # costura; el aislamiento lo prueba el ensayo de operador del motor.
            p = patch.object(config, "SCRIPTS_SIN_AISLAR", True)
            p.start()
            self.addCleanup(p.stop)
        self.u = User(LOGIN, "Tester", "tester@ejemplo.test", status="active", services=["odoo"],
                      channel_uid="matrix:@tester:ejemplo.test", vault={"wrapped_dek": "x"})
        self.u.save()
        self.catalogo = {"reservados": {}, "operaciones": json.loads(json.dumps(OPERACIONES))}
        self.config = json.loads(json.dumps(CONFIG))
        self.funciones = root / "funciones"
        self.escribir_funciones()
        regir_perfil_completo(self)
        repo = workspace.user_root(LOGIN) / "repo-a"
        (repo / "apps/local/registro").mkdir(parents=True)
        (repo / RUTA).write_text(SCRIPT, encoding="utf-8")
        (repo / "apps/local/registro/otro.py").write_text(SCRIPT, encoding="utf-8")
        (repo / "apps/local/registro/bot.json").write_text(json.dumps(BOT_JSON), encoding="utf-8")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "inicial")
        self.ctx = _Ctx(User.load(LOGIN))
        self.auditado = []
        real = audit.log

        def registrar(evento, login="", **kv):
            self.auditado.append((evento, kv))
            return real(evento, login, **kv)
        p = patch.object(audit, "log", registrar)
        p.start()
        self.addCleanup(p.stop)

    def escribir_funciones(self, **extra):
        configurar_funciones(self, self.funciones, scripts_kb=self.config, toolbelt=self.catalogo, **extra)

    async def tool(self, nombre, args, ctx=None):
        return await broker.ejecutar(ctx or self.ctx, nombre, args)

    def texto(self, r):
        return broker.texto_de(r)


class EjecutorRealTest(_Banco):
    ARGS = {"repo": "repo-a", "script": RUTA, "args": ["--id", "7"]}

    def test_el_perfil_ofrece_las_tools(self):
        for tool in TOOLS:
            self.assertTrue(perfil.permite(perfil.actual(), tool), tool)

    async def test_ensayo_corre_sin_catalogo_con_la_credencial_y_sin_flag(self):
        r = await self.tool("script_ensayar", self.ARGS)
        self.assertFalse(r.get("is_error"), self.texto(r))
        salida = json.loads(self.texto(r))["salida"]
        self.assertIn('argv=["--id", "7"]', salida)                         # (a) sin entrada en el catálogo, corre
        self.assertIn("cred=ana.prueba", salida)                             # la credencial, por archivo

    async def test_la_huella_que_muestra_la_tarjeta_es_la_que_consume(self):
        h = await broker.huella(self.ctx, "script_aplicar", self.ARGS)
        titulo, cuerpo = await broker.resumen(self.ctx, "script_aplicar", self.ARGS)
        self.assertIn("repo-a/apps/local/registro/registro.py --id 7 --aplicar", cuerpo)
        self.assertEqual(h, await broker.huella(self.ctx, "script_aplicar", self.ARGS))
        sin_ok = await self.tool("script_aplicar", self.ARGS)                # sin tarjeta aprobada: no corre
        self.assertTrue(sin_ok.get("is_error"))
        self.ctx.aprobar("script_aplicar", self.ARGS, h)                    # lo que hace la política del turno
        r = await self.tool("script_aplicar", self.ARGS)
        self.assertFalse(r.get("is_error"), self.texto(r))
        self.assertIn('argv=["--id", "7", "--aplicar"]', json.loads(self.texto(r))["salida"])   # (c) llega tal cual
        otra = await self.tool("script_aplicar", self.ARGS)                  # la aprobación se consume una vez
        self.assertTrue(otra.get("is_error"))

    async def test_un_ok_de_otra_corrida_no_aplica(self):
        h = await broker.huella(self.ctx, "script_aplicar", self.ARGS)
        otros = {**self.ARGS, "args": ["--id", "8"]}
        self.ctx.aprobar("script_aplicar", otros, h)
        self.assertTrue((await self.tool("script_aplicar", otros)).get("is_error"))

    async def test_apply_lo_agrega_el_motor(self):
        args = {"repo": "repo-a", "script": "apps/local/registro/otro.py", "args": ["--id", "7"]}
        self.ctx.aprobar("script_aplicar", args, await broker.huella(self.ctx, "script_aplicar", args))
        r = await self.tool("script_aplicar", args)
        self.assertIn('argv=["--id", "7", "--apply"]', json.loads(self.texto(r))["salida"])

    async def test_el_modelo_no_escribe_un_flag_de_efecto_ni_una_ruta_de_afuera(self):
        for args in (["--aplicar"], ["--apply"], ["--appl"], ["--enviar"]):
            r = await self.tool("script_ensayar", {**self.ARGS, "args": args})
            self.assertTrue(r.get("is_error"), args)
        r = await self.tool("script_ensayar", {**self.ARGS, "args": ["--spec", "/etc/passwd"]})
        self.assertTrue(r.get("is_error"))
        self.assertIn("fuera de tu workspace", self.texto(r))               # (b) el motor confina las rutas

    async def test_lo_no_declarado_no_existe_y_el_entorno_apunta_al_turno(self):
        r = await self.tool("script_ensayar", {"repo": "repo-a", "script": "apps/local/registro/otro.py", "args": []})
        self.assertFalse(r.get("is_error"), self.texto(r))
        salida = json.loads(self.texto(r))["salida"]
        self.assertIn("cred=\n", salida)                                    # otro.py no declara credenciales: ninguna
        self.assertIn("salida_dir=\n", salida)                              # ni variables
        r = await self.tool("script_ensayar", self.ARGS)
        salida = json.loads(self.texto(r))["salida"]
        self.assertIn("cred=ana.prueba", salida)
        self.assertIn(f"salida_dir={Path(self.ctx.trabajo_tmp) / 'salida'}", salida)   # la carpeta del turno

    def declarar(self, **extra):
        repo = workspace.user_root(LOGIN) / "repo-a"
        bot = json.loads(json.dumps(BOT_JSON))
        bot["scripts"]["registro.py"].update(extra)
        (repo / "apps/local/registro/bot.json").write_text(json.dumps(bot), encoding="utf-8")
        _git(repo, "commit", "-q", "-am", "bot.json")

    async def test_un_destino_que_la_instancia_no_permite_no_corre(self):
        self.declarar(destinos=["tablero.ejemplo.test:443"])
        r = await self.tool("script_ensayar", self.ARGS)                    # la instancia no permite ninguno
        self.assertTrue(r.get("is_error"))
        self.assertIn("tablero.ejemplo.test:443", self.texto(r))
        with patch.object(config, "SCRIPTS_DESTINOS", ["tablero.ejemplo.test:443"]):
            r = await self.tool("script_ensayar", self.ARGS)
        self.assertFalse(r.get("is_error"), self.texto(r))
        self.declarar(destinos=["10.0.0.5:443"])                            # mal escrito: lo rechaza el plugin
        r = await self.tool("script_ensayar", self.ARGS)
        self.assertTrue(r.get("is_error"))
        self.assertIn("no una IP", self.texto(r))

    @unittest.skipUnless(hasattr(config, "SCRIPTS_SIN_AISLAR"), "el motor no trae el ejecutor aislado")
    async def test_sin_ejecutor_aislado_ni_ok_expreso_no_corre_ningun_script(self):
        with patch.object(config, "SCRIPTS_SIN_AISLAR", False), patch.object(config, "SCRIPTS_SOCKET", ""):
            r = await self.tool("script_ensayar", self.ARGS)
        self.assertTrue(r.get("is_error"))
        self.assertNotIn("argv=", self.texto(r))                             # no llegó a correr

    async def test_apagado_no_corre(self):
        self.config["ejecutor"]["habilitado"] = False
        self.escribir_funciones()
        self.assertTrue((await self.tool("script_ensayar", self.ARGS)).get("is_error"))


class OperacionesRealTest(_Banco):
    async def test_pdf_al_chat_privado(self):
        r = await self.tool("script_pdf", {"operacion": "imprimir", "args": ["--id", "7"]})
        self.assertFalse(r.get("is_error"), self.texto(r))
        self.assertEqual(self.ctx.entregados, [("registro 7.pdf", b"%PDF-1.7 registro 7")])
        fuera = _Ctx(User.load(LOGIN), privado=False)
        self.assertTrue((await self.tool("script_pdf", {"operacion": "imprimir", "args": []}, fuera)).get("is_error"))

    async def test_lote_del_bot_al_script_de_lotes_tal_cual(self):
        material = Path(self.tmp.name) / "material"
        material.mkdir()
        (material / "a.jpg").write_bytes(b"\xff\xd8\xff original")
        (material / "b.pdf").write_bytes(b"%PDF-1.7 respaldo")
        pk, lote_id = lotes.store().abrir(chat_id="!sala", persona_uid="@tester:ejemplo.test", login=LOGIN,
                                          consumidor="cualquiera")
        for i, nombre in enumerate(("a.jpg", "b.pdf"), 1):
            lotes.store().agregar_item(pk, {"tipo": "foto", "ruta": str(material / nombre), "event_id": f"$e{i}",
                                            "ts": "x", "sha256": "0" * 64})
        lotes.store().agregar_item(pk, {"tipo": "texto", "texto": "nota", "event_id": "$e3", "ts": "x"})
        with patch.object(imagen, "normalizar", AsyncMock(side_effect=AssertionError("no se normaliza"))):
            r = await self.tool("script_lote", {"lote_id": lote_id, "operacion": "procesar", "args": []})
        self.assertFalse(r.get("is_error"), self.texto(r))
        datos = json.loads(self.texto(r))
        self.assertEqual([f["archivo"] for f in datos["archivos"]], ["01.jpg", "02.pdf"])
        self.assertTrue(datos["carpeta"].startswith(self.ctx.trabajo_tmp))   # la carpeta del turno del motor
        self.assertIn("lote=" + lote_id, datos["salida"])
        self.assertIn('"estado": "juntando"', datos["salida"])               # abierto o cerrado: lo decide el script
        self.assertEqual((Path(datos["carpeta"]) / "01.jpg").read_bytes(), b"\xff\xd8\xff original")
        ajeno = lotes.store().abrir(chat_id="!sala", persona_uid="@otra:x", login="otra", consumidor="cualquiera")[1]
        self.assertTrue((await self.tool("script_lote", {"lote_id": ajeno, "operacion": "procesar"})).get("is_error"))
        lotes.store().set_extra(pk, {"descartado": True})
        self.assertTrue((await self.tool("script_lote", {"lote_id": lote_id, "operacion": "procesar"})).get("is_error"))

    async def test_mail_el_script_arma_y_el_motor_despacha_ese_eml_con_el_ok(self):
        for nombre, archivos in (("kb", {"apps/correo/enviar.py": SMTP_FALSO}), ("firmas", {"kb/.gitkeep": ""})):
            d = workspace.user_root(LOGIN) / nombre
            for rel, contenido in archivos.items():
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text(contenido, encoding="utf-8")
            _git(d, "init", "-q")
            _git(d, "add", "-A")
            _git(d, "commit", "-q", "-m", "x")
        self.escribir_funciones(mail=MAIL)
        ch = AsyncMock()
        ch.name = "matrix"
        ch.send_aviso_review.return_value = ["$texto"]
        p = patch.dict(core.adaptadores, {"matrix:": ch}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        r = await self.tool("script_mail", {"operacion": "avisar", "args": ["--id", "7"], "para": ["juan@cliente.test"],
                                            "cc": [], "asunto": "Pedido 7", "cuerpo": "Hola, va el pedido.", "pais": "AA"})
        if importlib.util.find_spec("bot.correo_motor.envio") is not None:
            # Motor 0.6.39 o posterior: el mail lo manda el motor y, sin el ejecutor aislado (este banco corre con
            # SCRIPTS_SIN_AISLAR), no se arma ni sale: la clave de la casilla quedaría al alcance del script. El camino con
            # el ejecutor lo prueba el motor (test_documento_mail, ensayo de operador 8a a 8c).
            self.assertTrue(r.get("is_error"))
            self.assertIn("corren sin aislar", self.texto(r))
            ch.send_aviso_review.assert_not_awaited()
            return
        self.assertFalse(r.get("is_error"), self.texto(r))
        self.assertEqual(json.loads(self.texto(r))["estado"], "esperando_confirmacion")
        texto = ch.send_aviso_review.await_args.args[1]
        pendiente = revision._load(self.u.channel_uid)
        for parte in ("Para: juan@cliente.test", "Asunto: Pedido 7", "Hola, va el pedido.", pendiente["huella"]):
            self.assertIn(parte, texto)
        eml = Path(pendiente["eml"])
        self.assertFalse((eml.parent / "DESPACHADO").exists())             # nada sale sin el OK
        self.assertEqual(pendiente["huella"], hashlib.sha256(eml.read_bytes()).hexdigest())
        with patch.object(broker, "Ctx", lambda *a, **k: _Ctx(User.load(LOGIN))):
            await revision.handle(ch, self.u.channel_uid, "ok", reply_to="$texto", event_ms=int(time.time() * 1000) + 10)
        # El toolbelt de envío despachó ESE .eml: `mandar --aprobado <huella>` aborta si no es el mismo archivo.
        enviados = [kv for e, kv in self.auditado if e == "scripts_kb_mail_enviada"]
        self.assertEqual([kv["huella"] for kv in enviados], [pendiente["huella"]])
        self.assertIn("Mandado desde ana@ejemplo.test a juan@cliente.test", ch.send.await_args.args[1])
        self.assertFalse(eml.parent.exists())                                # la custodia no queda


class TarjetaConLaCarpetaDelTurnoRealTest(_Banco):
    """dev.4 y motor 0.6.40: lo que vio la persona. El esqueleto crea la carpeta del turno, el agente completa la propuesta ahí,
    ensaya y pide la tarjeta con la ruta de ese archivo en los argumentos. La tarjeta la arma el motor con un Ctx propio: sin la
    carpeta del turno (0.6.39), la ruta queda fuera y se rechaza siempre como «cambió»; con ella (0.6.40, heredar_carpeta), la
    tarjeta sale con lo que mostró el ensayo y la misma huella, y un cambio del archivo la cambia."""

    async def test_la_tarjeta_se_mide_con_la_carpeta_del_turno(self):
        carpeta = Path(broker._tmp_turno(self.ctx))           # el esqueleto: el primer script_* del turno la crea
        propuesta = carpeta / "propuesta.json"
        propuesta.write_text('{"comprobantes": []}', encoding="utf-8")        # el agente la completa
        args = {"repo": "repo-a", "script": RUTA, "args": ["--id", "7", "--propuesta", str(propuesta)]}
        r = await self.tool("script_ensayar", args)
        self.assertFalse(r.get("is_error"), self.texto(r))
        h = await broker.huella(self.ctx, "script_aplicar", args)            # como agent.can_use_tool
        sin_carpeta = _Ctx(User.load(LOGIN))                                  # el Ctx de la tarjeta hasta la 0.6.39
        with self.assertRaises(ValueError):
            await broker.resumen(sin_carpeta, "script_aplicar", args)
        if not hasattr(broker.Ctx, "heredar_carpeta"):
            self.skipTest("el motor no hereda la carpeta del turno en la tarjeta (anterior a la 0.6.40)")
        tarjeta = _Ctx(User.load(LOGIN))
        tarjeta.heredar_carpeta(self.ctx.trabajo_tmp)
        titulo, cuerpo = await broker.resumen(tarjeta, "script_aplicar", args)
        self.assertTrue(cuerpo.startswith("Lo que mostró el ensayo:"), cuerpo)
        self.assertIn("Registro 7 listo.", cuerpo)
        self.assertIn("--propuesta (carpeta del turno)/propuesta.json --aplicar", cuerpo)
        self.assertEqual(await broker.huella(tarjeta, "script_aplicar", args), h)
        propuesta.write_text('{"comprobantes": [1]}', encoding="utf-8")
        self.assertNotEqual(await broker.huella(tarjeta, "script_aplicar", args), h, "la huella sigue atando el archivo")


class OperacionRealTest(_Banco):
    """Un pedido con varios actos: una tarjeta, un OK; el aviso de «listo» dice cómo se corrige. Por la cola de pendientes del
    motor (core.aplicar_pendiente), que es el camino de un «ok» escrito: aprueba con la huella y aplica una vez."""
    PASOS = {"pasos": [{"operacion": "cargar", "args": ["--monto", "50"]}, {"operacion": "anotar", "args": []}]}

    async def test_una_tarjeta_un_ok_y_la_correccion_en_una_linea(self):
        titulo, cuerpo = await broker.resumen(self.ctx, "script_operacion", self.PASOS)
        self.assertIn("2 pasos", titulo)
        self.assertIn("cargar --monto 50 --aplicar", cuerpo)
        self.assertIn("anotar --apply", cuerpo)
        self.assertIn("se corrige con «anular» dentro de 30 min", cuerpo)
        h = await broker.huella(self.ctx, "script_operacion", self.PASOS)
        self.assertTrue((await self.tool("script_operacion", self.PASOS)).get("is_error"))      # sin el OK, nada
        self.ctx.aprobar("script_operacion", self.PASOS, h)
        r = await self.tool("script_operacion", self.PASOS)
        self.assertFalse(r.get("is_error"), self.texto(r))
        datos = json.loads(self.texto(r))
        self.assertIn('"cargar", "--monto", "50", "--aplicar"', datos["pasos"][0]["salida"])
        self.assertIn('"anotar", "--apply"', datos["pasos"][1]["salida"])               # --apply lo agrega el motor
        self.assertEqual(datos["pasos"][0]["correccion"], {"operacion": "anular", "args": ["--id", "7"], "ventana_min": 30})
        publico = broker.texto_publico("script_operacion", r)                            # lo que ve la persona: una línea por paso
        self.assertIn("Si hay que corregirlo: «anular» dentro de 30 min.", publico)
        self.assertEqual([kv["paso"] for e, kv in self.auditado if e == "script_operacion"], [1, 2])
        self.assertTrue((await self.tool("script_operacion", self.PASOS)).get("is_error"))      # el OK se gasta una vez

    async def test_por_la_cola_de_pendientes_del_motor(self):
        h = await broker.huella(self.ctx, "script_operacion", self.PASOS)
        ch = AsyncMock()
        ch.name = "matrix"
        ch.status.return_value = "st"
        item = {"tipo": "accion", "tool": "script_operacion", "input": self.PASOS, "huella": h, "titulo": "x",
                "uid": self.u.channel_uid, "msg": "", "sala": "", "cuerpo": "x"}
        with patch.object(core, "_cerrar_progreso", AsyncMock()) as cerrar, \
                patch.object(core, "notify_owner", AsyncMock()), \
                patch.object(core.pendientes, "quitar", lambda *a, **k: True), \
                patch.object(core.sessions, "get", lambda login: object()), \
                patch.object(broker, "Ctx", lambda *a, **k: self.ctx):
            await core.aplicar_pendiente(ch, self.u.channel_uid, User.load(LOGIN), dict(item, id=1), True)
        cierre = cerrar.await_args.args[-1]
        self.assertTrue(cierre.startswith("✅ Aplicado. Listo «cargar»"), cierre)
        self.assertIn("«anular» dentro de 30 min", cierre)

    async def test_un_paso_que_falla_cierra_con_error_y_dice_que_quedo_hecho(self):
        pasos = {"pasos": [{"operacion": "cargar", "args": []}, {"operacion": "anotar", "args": ["--fallar"]}]}
        h = await broker.huella(self.ctx, "script_operacion", pasos)
        ch = AsyncMock()
        ch.name = "matrix"
        ch.status.return_value = "st"
        item = {"tipo": "accion", "tool": "script_operacion", "input": pasos, "huella": h, "titulo": "x",
                "uid": self.u.channel_uid, "msg": "", "sala": "", "cuerpo": "x"}
        with patch.object(core, "_cerrar_progreso", AsyncMock()) as cerrar, \
                patch.object(core, "notify_owner", AsyncMock()), \
                patch.object(core.pendientes, "quitar", lambda *a, **k: True), \
                patch.object(core.sessions, "get", lambda login: object()), \
                patch.object(broker, "Ctx", lambda *a, **k: self.ctx):
            await core.aplicar_pendiente(ch, self.u.channel_uid, User.load(LOGIN), dict(item, id=1), True)
        cierre = cerrar.await_args.args[-1]
        self.assertTrue(cierre.startswith("❌ Hubo un error al aplicarlo: El paso 2"), cierre)   # nunca «✅ Aplicado»
        self.assertIn("Quedaron hechos: «cargar»", cierre)

    async def test_el_ejecutor_con_codigo_distinto_de_cero_no_dice_aplicado(self):
        args = {"repo": "repo-a", "script": RUTA, "args": ["--fallar"]}
        self.ctx.aprobar("script_aplicar", args, await broker.huella(self.ctx, "script_aplicar", args))
        r = await self.tool("script_aplicar", args)
        self.assertTrue(r.get("is_error"))
        self.assertIn("Puede haber quedado algo escrito", broker.texto_publico("script_aplicar", r))

    async def test_una_correccion_mal_declarada_no_corre(self):
        del self.catalogo["operaciones"]["cargar"]["corrige"]["ventana_min"]
        self.escribir_funciones()
        with self.assertRaises(Exception):                                    # sin huella, la política niega la tarjeta
            await broker.huella(self.ctx, "script_operacion", self.PASOS)
        self.ctx.aprobar("script_operacion", self.PASOS, "0" * 64)
        r = await self.tool("script_operacion", self.PASOS)
        self.assertTrue(r.get("is_error"))
        self.assertIn("declara mal cómo se corrige", self.texto(r))


SALA = {"habilitado": True, "tramite": "rendicion_prueba", "nombre_sala": "Asistente · Rendición de prueba",
        "workflow": "repo-a/kb/Rendicion/procesar_lote.md"}


class SalaLotesRealTest(_Banco):
    """La sala personal de lotes contra el motor real: registro del trámite y del consumidor (lotes.py, salas_personales.py)
    y el cierre con la base real de lotes. Lo único reemplazado es el turno del agente (turno_lote.entregar_lote_a_turno)."""

    def activar(self):
        tramite = PAQUETE.sala.activar()
        if tramite:
            self.addCleanup(lotes.quitar_consumidor, tramite)
            self.addCleanup(salas_personales.quitar_tramite, tramite)
        return tramite

    def test_apagada_por_defecto_no_registra_nada(self):
        self.assertEqual(self.activar(), "")
        self.assertFalse(lotes.tiene_consumidor(SALA["tramite"]))
        self.assertNotIn(SALA["tramite"], salas_personales.TRAMITES)

    def test_prendida_registra_el_tramite_y_su_consumidor_sin_pregunta(self):
        self.config["lote"]["sala"] = dict(SALA)
        self.escribir_funciones()
        self.assertEqual(self.activar(), SALA["tramite"])
        cons = lotes.consumidor(SALA["tramite"])
        self.assertIs(cons.pregunta, False)                                   # sin «¿es lo último?»: la tarjeta es el OK
        self.assertEqual(salas_personales.NOMBRES_SALA[SALA["tramite"]], SALA["nombre_sala"])
        self.assertEqual(salas_personales.GRUPO_PERFIL[SALA["tramite"]], "scripts_kb")
        nota = salas_personales.nota_sistema(SALA["tramite"])                 # la que el motor pone en cada turno de la sala
        self.assertIn("repo-a/kb/Rendicion/procesar_lote.md", nota)
        self.assertIn("script_lote", nota)
        self.assertEqual(self.activar(), "")                                  # ya registrado: no se pisa ni rompe
        self.assertEqual([x for x in lotes.validar_consumidores() if SALA["tramite"] in x], [])

    async def test_al_cerrar_el_turno_recibe_datos_y_un_lote_ajeno_o_descartado_no_se_retoma(self):
        self.config["lote"]["sala"] = dict(SALA)
        self.escribir_funciones()
        tramite = self.activar()
        salas_personales.registrar("!sala-tester", persona_mxid="@tester:ejemplo.test", login=LOGIN, tramite=tramite)
        material = Path(self.tmp.name) / "material"
        material.mkdir()
        (material / "a.jpg").write_bytes(b"\xff\xd8\xff original")
        pk, lote_id = lotes.store().abrir(chat_id="!sala-tester", persona_uid="@tester:ejemplo.test", login=LOGIN,
                                          consumidor=tramite)
        lotes.store().agregar_item(pk, {"tipo": "foto", "ruta": str(material / "a.jpg"), "event_id": "$e1", "ts": "x",
                                        "sha256": "0" * 64})
        lotes.store().agregar_item(pk, {"tipo": "texto", "texto": "nota de la persona", "event_id": "$e2", "ts": "x"})
        self.assertTrue(lotes.store().marcar_cerrando(pk))               # como lo deja el motor antes de al_cerrar
        ch = AsyncMock()
        ch.name = "matrix"
        al_cerrar = lotes.consumidor(tramite).al_cerrar
        with patch.object(turno_lote, "entregar_lote_a_turno", AsyncMock()) as entregar:
            # Una copia del mismo lote con otros ítems: se entrega la del almacén, no la del argumento.
            copia = {**lotes.store().por_pk(pk), "estado": "cerrado",
                     "items": [{"tipo": "texto", "texto": "palabras que nunca dijo", "event_id": "$x", "ts": "x"}]}
            await al_cerrar(ch, copia)
            self.assertEqual(entregar.await_count, 1)
            self.assertNotIn("nunca dijo", entregar.await_args.args[1])
            self.assertEqual(entregar.await_args.args[0]["items"], lotes.store().por_pk(pk)["items"])
            lote, texto = entregar.await_args.args
            self.assertEqual(lote["lote_id"], lote_id)
            self.assertIn(f"LOTE CERRADO {lote_id}", texto)
            self.assertIn("1 archivo(s)", texto)
            self.assertIn("- Ítem 2 (nota): nota de la persona", texto)    # sus palabras, marcadas como suyas
            for contenido in (str(material), "a.jpg", "nota de otra"):
                self.assertNotIn(contenido, texto)
            self.assertIn("repo-a/kb/Rendicion/procesar_lote.md", entregar.await_args.kwargs["nota_sistema"])
            self.assertIs(entregar.await_args.kwargs["canal"], ch)
            # Un lote de otra persona en esa sala, y uno descartado: ninguno llega al turno.
            pk_otro, _ = lotes.store().abrir(chat_id="!sala-tester", persona_uid="@otra:ejemplo.test", login="otra",
                                             consumidor=tramite)
            lotes.store().agregar_item(pk_otro, {"tipo": "foto", "ruta": str(material / "a.jpg"), "event_id": "$o1",
                                                 "ts": "x", "sha256": "0" * 64})
            lotes.store().agregar_item(pk_otro, {"tipo": "texto", "texto": "nota de otra", "event_id": "$o2", "ts": "x"})
            lotes.store().marcar_cerrando(pk_otro)
            await al_cerrar(ch, {**lotes.store().por_pk(pk_otro), "estado": "cerrado"})
            lotes.store().set_extra(pk, {"descartado": True})
            await al_cerrar(ch, {**lotes.store().por_pk(pk), "estado": "cerrado"})
            self.assertEqual(entregar.await_count, 1)


TIENE_SERVICIO = importlib.util.find_spec("bot.servicio") is not None
TAREA_SCRIPT = r'''import json, sys
args = sys.argv[1:]
print("argv=" + json.dumps(args))
archivo = args[args.index("--resultado-bot") + 1]
open(archivo, "w", encoding="utf-8").write(json.dumps({"avisos": [{"clave": "c1", "texto": "Listo el pendiente 1"}],
                                                       "commit": "Tarea: pendiente 1"}))
'''


class ServicioRealTest(_Banco):
    """Las tareas de fondo con la identidad de servicio del motor (bot.servicio, 0.6.36). Con un motor sin ella, rehúsan.
    Sin el ejecutor aislado (SCRIPTS_SOCKET) el motor no las corre; acá corren como el bot, con SCRIPTS_SIN_AISLAR (_Banco),
    que es el OK expreso de quien opera una instancia de prueba (scripts_gateway/README.md)."""

    @unittest.skipUnless(hasattr(config, "SCRIPTS_SIN_AISLAR"), "el motor no trae el ejecutor aislado")
    async def test_sin_ejecutor_aislado_ni_ok_expreso_no_corre(self):
        self.baseline(["--pendientes"])
        with patch.object(config, "SCRIPTS_SIN_AISLAR", False), patch.object(config, "SCRIPTS_SOCKET", ""):
            with self.assertLogs("scripts_kb.fondo", "WARNING") as registro:
                await self.sondeo(["--pendientes"]).consultar()
        self.assertEqual(self.publicado, [])
        self.assertTrue(any("ejecutor aislado" in r for r in registro.output), registro.output)

    @unittest.skipIf(TIENE_SERVICIO, "el motor trae bot.servicio")
    async def test_sin_identidad_de_servicio_rehusa(self):
        with self.assertRaises(PAQUETE.motor.NoDisponible):
            await PAQUETE.motor.tareas_declaradas(["repo-a"])
        with self.assertRaises(PAQUETE.motor.NoDisponible):
            await PAQUETE.motor.correr_como_servicio({"clave": "repo-a/x"}, Path(self.tmp.name) / "r.json")

    def baseline(self, args):
        d = config.BASELINE_DIR / "repo-a"
        (d / "apps/bot").mkdir(parents=True)
        (d / "apps/local/tarea").mkdir(parents=True)
        (d / "apps/local/tarea/tarea.py").write_text(TAREA_SCRIPT, encoding="utf-8")
        (d / "apps/bot/tareas.json").write_text(json.dumps({"pendientes": {
            "script": "apps/local/tarea/tarea.py", "args": args, "cada_min": 15, "aviso": {"sala": "avisos"},
            "activa": True}}), encoding="utf-8")
        _git(d, "init", "-q")
        _git(d, "add", "-A")
        _git(d, "commit", "-q", "-m", "x")

    def sondeo(self, args, credenciales=()):
        self.publicado, self.owner = [], []

        async def publicar(destino, texto, clave):
            self.publicado.append((destino, texto))

        aprobadas = {"repo-a/pendientes": {"script": ["repo-a", "apps/local/tarea/tarea.py"], "args": args,
                                           "salas": ["avisos"], "cada_min_minimo": 15,
                                           "credenciales": list(credenciales)}}
        return PAQUETE.fondo.Sondeo(leer_cfg=lambda: {"habilitado": True, "aprobadas": aprobadas},
                                    salas=lambda: {"avisos": "repo-a"}, publicar=publicar,
                                    avisar_owner=self.owner.append, estado=PAQUETE.fondo.Estado())

    @unittest.skipUnless(TIENE_SERVICIO, "el motor no trae bot.servicio")
    async def test_lee_del_baseline_corre_como_servicio_y_publica(self):
        self.baseline(["--pendientes"])
        declaradas = await PAQUETE.motor.tareas_declaradas(["repo-a", "no-esta"])
        self.assertEqual(set(declaradas), {"repo-a"})                          # el que no está en el baseline no aparece
        with self.assertLogs("scripts_kb.fondo", "INFO") as registro:
            await self.sondeo(["--pendientes"]).consultar()
        self.assertEqual(self.publicado, [(("sala", "avisos"), "Listo el pendiente 1")], self.owner)
        self.assertTrue(any("no se aplica" in r for r in registro.output))     # el commit queda en el log

    @unittest.skipUnless(TIENE_SERVICIO, "el motor no trae bot.servicio")
    async def test_sin_la_credencial_de_servicio_en_la_boveda_no_corre(self):
        self.baseline(["--pendientes"])
        with self.assertLogs("scripts_kb.fondo", "WARNING") as registro:
            await self.sondeo(["--pendientes"], credenciales=["ODOO_LOGIN"]).consultar()
        self.assertEqual(self.publicado, [])
        self.assertTrue(any("ODOO_LOGIN" in r and "no corre" in r for r in registro.output), registro.output)

    @unittest.skipUnless(TIENE_SERVICIO, "el motor no trae bot.servicio")
    async def test_un_flag_reservado_no_corre(self):
        self.baseline(["--pendientes", "--target", "prod"])
        await self.sondeo(["--pendientes", "--target", "prod"]).consultar()
        self.assertEqual(self.publicado, [])
        self.assertTrue(any("lo da la instancia" in x for x in self.owner), self.owner)


class SalaDeAvisosRealTest(ServicioRealTest):
    """dev.5 con el motor 0.6.44: una tarea de un repo del baseline avisa en una sala de solo avisos de OTRA carpeta, declarada por
    configuración (SALAS_AVISOS) y aprobada en `salas`. Todo real: las tareas declaradas, las salas de flujo del motor, la corrida con
    la identidad de servicio y `flow_events.send_fixed`; solo el canal Matrix es de mentira (anota el envío)."""
    SALA_ID = "!avisos:ejemplo.test"

    def setUp(self):
        super().setUp()
        if not hasattr(config, "SALAS_AVISOS") or not TIENE_SERVICIO:
            self.skipTest("el motor no trae las salas de solo avisos (0.6.44)")
        from bot import grupos
        self.addCleanup(grupos._con_avisos)
        for nombre, valor in (("SALAS_AVISOS", ("avisos_admin:carpeta-avisos",)), ("GRUPOS_REPOS", ["carpeta-avisos"]),
                              ("GRUPOS_DIR", Path(self.tmp.name) / "grupos")):
            p = patch.object(config, nombre, valor)
            p.start()
            self.addCleanup(p.stop)
        grupos._con_recepciones()
        grupos.registrar(self.SALA_ID, "administracion", "Administración", "_consola", repo="carpeta-avisos", ruta="registros",
                         flujo="avisos_admin", administrada=True, pedido_por="_consola",
                         miembros={"@tester:ejemplo.test": LOGIN})
        import asyncio
        from types import SimpleNamespace as NS
        listo = asyncio.Event()
        listo.set()
        self.canal = NS(listo=listo, client=NS(rooms={self.SALA_ID: NS(encrypted=True)},
                                               room_send=AsyncMock(return_value=NS(event_id="$aviso"))),
                        _ignorar_no_verificados=AsyncMock(return_value=False))
        p = patch.dict(core.adaptadores, {"matrix:": self.canal})
        p.start()
        self.addCleanup(p.stop)

    def baseline_con_sala(self):
        self.baseline(["--pendientes"])
        tareas_json = config.BASELINE_DIR / "repo-a" / "apps/bot/tareas.json"
        d = json.loads(tareas_json.read_text(encoding="utf-8"))
        d["pendientes"]["aviso"]["sala"] = "administracion"
        tareas_json.write_text(json.dumps(d), encoding="utf-8")

    def sondeo_real(self, salas):
        self.owner = []
        aprobadas = {"repo-a/pendientes": {"script": ["repo-a", "apps/local/tarea/tarea.py"], "args": ["--pendientes"],
                                           "salas": salas, "cada_min_minimo": 15}}
        return PAQUETE.fondo.Sondeo(leer_cfg=lambda: {"habilitado": True, "aprobadas": aprobadas},
                                    avisar_owner=self.owner.append, estado=PAQUETE.fondo.Estado())

    async def test_la_sala_de_avisos_de_otra_carpeta_recibe_el_aviso_una_vez(self):
        self.baseline_con_sala()
        self.assertEqual(PAQUETE.motor.salas_de_flujo(), {"administracion": "carpeta-avisos"})
        s = self.sondeo_real(["administracion"])
        await s.consultar()
        await s.consultar()
        self.assertEqual(self.owner, [])
        self.canal.client.room_send.assert_awaited_once()
        args, kw = self.canal.client.room_send.call_args
        self.assertEqual((args[0], args[2]["body"]), (self.SALA_ID, "Listo el pendiente 1"))
        self.assertTrue(kw["tx_id"].startswith("scripts-kb-"))

    async def test_sin_aprobarla_no_corre_y_el_owner_lo_sabe(self):
        self.baseline_con_sala()
        s = self.sondeo_real([])
        await s.consultar()
        self.canal.client.room_send.assert_not_awaited()
        self.assertEqual(self.owner, ["Tarea repo-a/pendientes: la sala «administracion» no está entre las salas aprobadas "
                                      "para la tarea: no corre."])

    async def test_servicio_registrado_entrega_el_rechazo_al_privado_del_owner(self):
        from bot import servicio
        from bot.matrix_adapter import MatrixChannel

        class UnaVuelta:
            terminada = False

            def is_set(self):
                return self.terminada

            async def wait(self):
                self.terminada = True

        self.baseline_con_sala()
        self.config["tareas"] = {"habilitado": True, "aprobadas": {"repo-a/pendientes": {
            "script": ["repo-a", "apps/local/tarea/tarea.py"], "args": ["--pendientes"], "salas": [],
            "cada_min_minimo": 15}}}
        self.escribir_funciones()
        reloj = dict(plugins.servicios())["scripts_kb"]
        canal = MatrixChannel()
        owner = "@responsable:ejemplo.test"
        with patch.dict(core.adaptadores, {"matrix:": canal}), patch.object(config, "OWNER_MATRIX_ID", owner), \
                patch.object(canal, "send", AsyncMock(return_value="$aviso")) as enviar, \
                patch.object(servicio, "correr", AsyncMock()) as ejecutar, \
                patch.object(PAQUETE.fondo.SONDEO, "_estado", None):
            await reloj(UnaVuelta())    # el canal todavía no está listo
            enviar.assert_not_awaited()
            canal.listo.set()
            await reloj(UnaVuelta())
            await reloj(UnaVuelta())
            with patch.object(PAQUETE.fondo, "SONDEO", PAQUETE.fondo.Sondeo()):
                await reloj(UnaVuelta())    # proceso nuevo, misma base persistente
            ejecutar.assert_not_awaited()
            enviar.assert_awaited_once()
            uid, texto = enviar.await_args.args
            self.assertEqual(uid, "matrix:" + owner)
            self.assertIn("la sala «administracion» no está entre las salas aprobadas", texto)

    # (lo heredado de ServicioRealTest ya corrió en su clase)
    test_sin_ejecutor_aislado_ni_ok_expreso_no_corre = None
    test_sin_identidad_de_servicio_rehusa = None
    test_lee_del_baseline_corre_como_servicio_y_publica = None
    test_sin_la_credencial_de_servicio_en_la_boveda_no_corre = None
    test_un_flag_reservado_no_corre = None


if __name__ == "__main__":
    unittest.main()
