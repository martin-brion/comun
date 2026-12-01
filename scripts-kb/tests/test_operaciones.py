"""Lote, PDF, mail y pasos con una sola tarjeta sobre una operación del catálogo, con la costura del motor (motor.py) simulada.

    python -m unittest discover -s tests -p "test_*.py" -v      # desde scripts-kb/; ver scripts/test.sh

Corre sin el motor. El enlace real lo prueba test_motor_scripts_kb_plugin.py contra una copia fijada del motor.
"""
import asyncio
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
paquete = ModuleType("scripts_kb_prueba")
paquete.__path__ = [str(BASE / "plugin" / "scripts_kb")]
sys.modules.setdefault("scripts_kb_prueba", paquete)
contrato = importlib.import_module("scripts_kb_prueba.contrato")
motor = importlib.import_module("scripts_kb_prueba.motor")
lote = importlib.import_module("scripts_kb_prueba.lote")
operaciones = importlib.import_module("scripts_kb_prueba.operaciones")

SCRIPT_OP = ["repo-a", "apps/local/registro/registro.py"]
CORRIGE = {"deshacer": "anular", "ventana_min": 30}


class ErrorMail(Exception):
    pass


def correr(coro):
    return asyncio.run(coro)


class OperacionesTest(unittest.TestCase):
    def setUp(self):
        importlib.import_module("scripts_kb_prueba.ensayos")._GUARDADOS.clear()     # dev.4: el ensayo de otra prueba no cuenta
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name) / "ws"
        script = self.raiz / "repo-a" / SCRIPT_OP[1]
        script.parent.mkdir(parents=True)
        script.write_text("print('hola')\n")
        (self.raiz / "repo-a" / ".git").mkdir()
        (self.raiz / "repo-a" / ".git" / "HEAD").write_text("a" * 40)
        self.turno = Path(self.tmp.name) / "turno"
        self.turno.mkdir()
        self.fotos = Path(self.tmp.name) / "lote"
        self.fotos.mkdir()
        (self.fotos / "001_foto.jpg").write_bytes(b"\xff\xd8\xff foto")
        (self.fotos / "002_foto.pdf").write_bytes(b"%PDF-1.7 doc")
        self.cfg = {"lote": {"habilitado": True}, "pdf": {"habilitado": True},
                    "mail": {"habilitado": True}, "operacion": {"habilitado": True}}
        self.catalogo = {"reservados": {"--target": True}, "operaciones": {
            "procesar": {"script": SCRIPT_OP, "recibe_lote": True},
            "imprimir": {"script": SCRIPT_OP, "entrega": "pdf"},
            "avisar": {"script": SCRIPT_OP, "entrega": "mail", "verbo": True, "fijos": ["--aplicar"]},
            "cargar": {"script": SCRIPT_OP, "verbo": True, "escribe": True, "aplicar": "--aplicar",
                       "corrige": dict(CORRIGE)},
            "anular": {"script": SCRIPT_OP, "verbo": True, "escribe": True, "aplicar": "--aplicar"},
            "anotar": {"script": SCRIPT_OP, "verbo": True, "escribe": True, "aplicar": "--apply"},
            "otra": {"script": SCRIPT_OP, "escribe": True}}}
        self.corridas, self.pdfs, self.aprobado = [], [], ""
        self.odoo = {"ODOO_LOGIN": "ana", "ODOO_API_KEY": "k"}
        self.salida = "Cargué el registro 7.\n" + json.dumps({"corregir": ["--id", "7"]})
        self.ctx = NS(user=NS(login="ana"), canal="matrix", trabajo_tmp=str(self.turno))

        self.declarados = []

        async def correr_script(ctx, repo, script, argv, aplicar, deps=(), credenciales=None, destinos=None,
                                entorno=None):
            self.corridas.append((repo, script, list(argv), aplicar))
            self.declarados.append({"deps": list(deps), "credenciales": credenciales, "destinos": destinos,
                                    "entorno": entorno})
            return 0, self.salida

        async def lote_de(ctx, lote_id):
            if lote_id == "AJENO":
                raise motor.NoDisponible("Ese lote no es tuyo.")
            return "juntando", [("foto", "image/jpeg", self.fotos / "001_foto.jpg"),
                                ("foto", "application/pdf", self.fotos / "002_foto.pdf")]

        async def sincronizar(ctx, repo):
            return self.raiz / repo

        self.pdf_declarado = []

        async def entregar_pdf(ctx, repo, script, argv_de, env, que, deps=(), destinos=None, entorno=None):
            self.pdfs.append((repo, script, argv_de(Path("/salida")), env))
            self.pdf_declarado.append({"deps": list(deps), "destinos": destinos, "entorno": entorno})
            return {"archivo": "x.pdf", "bytes": 10}

        for nombre, valor in {
            "config_funcion": lambda n: self.cfg, "catalogo": lambda: self.catalogo,
            "sesion_nominal": lambda ctx: True, "raiz_clon": lambda ctx: self.raiz,
            "carpeta_del_turno": lambda ctx: self.turno, "correr_script": correr_script, "lote_de": lote_de,
            "entregar_pdf": entregar_pdf, "auditar": lambda *a, **k: None, "sincronizar": sincronizar,
            "credencial_odoo": lambda ctx: self.odoo, "cerrojo_turno": self._cerrojo,
            "config_publica": lambda: {"ODOO_URL": "https://odoo.ejemplo.test", "ODOO_DB": "prueba"},
            "consumir_aprobacion": lambda ctx, tool, args: self.aprobado,
        }.items():
            p = patch.object(motor, nombre, valor)
            p.start()
            self.addCleanup(p.stop)

    # ------------------------------------------------------------------------------------- lo que declara la operación
    def test_sin_declarar_nada_corre_como_el_catalogo_del_motor(self):
        correr(operaciones.lote_a_script(self.ctx, {"lote_id": "L7", "operacion": "procesar", "args": []}))
        self.assertEqual(self.declarados[-1], {"deps": [], "credenciales": None, "destinos": None, "entorno": None})

    def test_lo_que_declara_la_operacion_llega_al_motor_en_el_lote_y_en_cada_paso(self):
        decl = {"credenciales": [], "dependencias": ["repo-comun"], "destinos": ["tablero.ejemplo.test:443"],
                "entorno": {"SALIDA_DIR": "salida"}}
        self.catalogo["operaciones"]["procesar"].update(decl)
        self.catalogo["operaciones"]["anotar"].update(decl, credenciales=["ODOO_LOGIN", "ODOO_API_KEY", "ODOO_URL"])
        correr(operaciones.lote_a_script(self.ctx, {"lote_id": "L7", "operacion": "procesar", "args": []}))
        esperado = {"deps": ["repo-comun"], "credenciales": [], "destinos": ["tablero.ejemplo.test:443"],
                    "entorno": {"SALIDA_DIR": "salida"}}
        self.assertEqual(self.declarados[-1], esperado)
        pasos = {"pasos": [{"operacion": "anotar", "args": []}]}
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, pasos))
        correr(operaciones.aplicar_operacion(self.ctx, pasos))
        self.assertEqual(self.declarados[-1], {**esperado, "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"]})

    def test_una_declaracion_que_no_vale_no_corre(self):
        for clave, valor in (("credenciales", ["SERVICIO_CLAVE"]), ("credenciales", "ODOO_LOGIN"),
                             ("destinos", ["10.0.0.5:8069"]), ("destinos", ["Tablero.ejemplo.test:443"]),
                             ("destinos", ["tablero.ejemplo.test"]), ("destinos", ["tablero.ejemplo.test:0"]),
                             ("destinos", "tablero.ejemplo.test:443"), ("entorno", {"HOME": ""}),
                             ("entorno", {"API_TOKEN": ""}), ("entorno", {"SALIDA": "../afuera"}),
                             ("entorno", {"SALIDA": "/tmp"}), ("entorno", {"salida": ""}), ("entorno", ["SALIDA"]),
                             ("dependencias", ["../otro"]), ("dependencias", "repo-comun")):
            self.catalogo["operaciones"]["procesar"] = {"script": SCRIPT_OP, "recibe_lote": True, clave: valor}
            with self.assertRaises(operaciones.OperacionError, msg=(clave, valor)):
                correr(operaciones.lote_a_script(self.ctx, {"lote_id": "L7", "operacion": "procesar", "args": []}))
        self.assertEqual(self.corridas, [])

    def test_el_pdf_recibe_sus_dependencias_y_lo_declarado(self):
        self.catalogo["dependencias"] = ["repo-comun"]
        self.catalogo["operaciones"]["imprimir"].update(destinos=["tablero.ejemplo.test:443"], entorno={"SALIDA_DIR": ""})
        correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": []}))
        self.assertEqual(self.pdf_declarado[-1], {"deps": ["repo-comun"], "destinos": ["tablero.ejemplo.test:443"],
                                                  "entorno": {"SALIDA_DIR": ""}})
        self.assertEqual(self.pdfs[-1][3]["ODOO_LOGIN"], "ana")              # sin declarar credenciales: el par, como hoy

    def test_un_pdf_sin_credenciales_declaradas_no_las_recibe_ni_las_pide(self):
        self.catalogo["operaciones"]["imprimir"]["credenciales"] = []
        self.odoo = None                                                     # la persona no tiene Odoo
        correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": []}))
        self.assertEqual(self.pdfs[-1][3], {"ODOO_URL": "https://odoo.ejemplo.test", "ODOO_DB": "prueba"})
        self.catalogo["operaciones"]["imprimir"]["credenciales"] = ["ODOO_LOGIN", "ODOO_API_KEY"]
        with self.assertRaises(operaciones.OperacionError):                  # las declara y no las tiene: no corre
            correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": []}))

    def test_un_mail_que_declara_destinos_o_entorno_no_corre(self):
        for clave, valor in (("destinos", ["tablero.ejemplo.test:443"]), ("entorno", {"SALIDA_DIR": ""})):
            self.catalogo["operaciones"]["avisar"] = {"script": SCRIPT_OP, "entrega": "mail", "verbo": True, clave: valor}
            with self.assertRaises(ErrorMail, msg=clave) as cm:
                self._mail(args=[])
            self.assertIn("todavía no los recibe", str(cm.exception))

    def _cerrojo(self, ctx):
        prueba = self

        class Cerrojo:
            async def __aenter__(self):
                prueba.en_cerrojo = True
                prueba.__dict__.setdefault("cerrojos", []).append(ctx)

            async def __aexit__(self, *exc):
                prueba.escrito_con_cerrojo = sorted(p.name for d in prueba.turno.glob("lote-*") for p in d.iterdir())
                prueba.en_cerrojo = False
        return Cerrojo()

    def test_el_lote_se_copia_con_el_candado_de_la_carpeta_del_turno(self):
        self.cerrojos, self.en_cerrojo = [], False
        corridas_con_cerrojo = []

        async def correr_script(ctx, repo, script, argv, aplicar, deps=(), **declarado):
            corridas_con_cerrojo.append(self.en_cerrojo)
            return 0, "ok"
        with patch.object(motor, "correr_script", correr_script):
            correr(operaciones.lote_a_script(self.ctx, {"lote_id": "L7", "operacion": "procesar", "args": []}))
        self.assertEqual(self.cerrojos, [self.ctx])
        self.assertEqual(self.escrito_con_cerrojo, ["01.jpg", "02.pdf", "indice.json"])   # todo, dentro del candado
        self.assertEqual(corridas_con_cerrojo, [False])     # y lo suelta antes de correr: la corrida lo toma en el motor

    # ------------------------------------------------------------------------------------------------ lote
    def test_lote_pasa_los_archivos_tal_cual_y_la_identidad_del_lote(self):
        r = correr(operaciones.lote_a_script(self.ctx, {"lote_id": "L7", "operacion": "procesar", "args": ["--x", "1"]}))
        carpeta = self.turno / "lote-L7"
        self.assertEqual(sorted(p.name for p in carpeta.iterdir()), ["01.jpg", "02.pdf", "indice.json"])
        self.assertEqual((carpeta / "01.jpg").read_bytes(), b"\xff\xd8\xff foto")    # tal cual: sin normalizar
        self.assertEqual((carpeta / "02.pdf").read_bytes(), b"%PDF-1.7 doc")
        self.assertEqual(self.corridas, [("repo-a", SCRIPT_OP[1], ["--x", "1", "--lote", "L7", "--carpeta", str(carpeta)],
                                          False)])
        indice = json.loads((carpeta / "indice.json").read_text(encoding="utf-8"))
        self.assertEqual((indice["lote"], indice["estado"]), ("L7", "juntando"))    # el script decide qué hace con eso
        self.assertEqual([f["tipo"] for f in r["archivos"]], ["image/jpeg", "application/pdf"])

    def test_lote_apagado_de_otra_operacion_o_ajeno_no_corre(self):
        pedido = {"lote_id": "L7", "operacion": "procesar", "args": []}
        self.cfg = {"lote": {}}
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.lote_a_script(self.ctx, pedido))
        self.cfg = {"lote": {"habilitado": True}}
        for op in ("imprimir", "no_existe"):
            with self.assertRaises((operaciones.OperacionError, lote.LoteError), msg=op):
                correr(operaciones.lote_a_script(self.ctx, {**pedido, "operacion": op}))
        with self.assertRaises(motor.NoDisponible):
            correr(operaciones.lote_a_script(self.ctx, {**pedido, "lote_id": "AJENO"}))
        self.catalogo["operaciones"]["procesar"]["fijos"] = ["--aplicar"]       # un lote corre en ensayo, siempre
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.lote_a_script(self.ctx, pedido))
        self.catalogo["operaciones"]["procesar"]["fijos"] = []
        for args in (["--carpeta", "/otra"], ["--lote", "L8"], ["--aplicar"], ["--target", "x"]):
            with self.assertRaises(contrato.ContratoError, msg=args):
                correr(operaciones.lote_a_script(self.ctx, {**pedido, "args": args}))
        self.assertEqual(self.corridas, [])

    # ------------------------------------------------------------------------------------------------ PDF
    def test_pdf_de_una_operacion_que_lo_declara(self):
        r = correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": ["--id", "7"]}))
        self.assertTrue(r["enviado"])
        self.assertEqual(self.pdfs, [("repo-a", SCRIPT_OP[1], ["--id", "7", "--out", str(Path("/salida"))],
                                      {"ODOO_LOGIN": "ana", "ODOO_API_KEY": "k"})])

    def test_pdf_no_corre_sin_declararlo_ni_con_rutas_de_afuera(self):
        for args in ({"operacion": "procesar", "args": []}, {"operacion": "imprimir", "args": ["--out", "/x"]},
                     {"operacion": "imprimir", "args": ["--spec", "/etc/passwd"]},
                     {"operacion": "imprimir", "args": [], "repo": "repo-a"}):
            with self.assertRaises((operaciones.OperacionError, contrato.ContratoError), msg=args):
                correr(operaciones.pdf(self.ctx, args))
        with patch.object(motor, "credencial_odoo", lambda ctx: None):
            with self.assertRaises(operaciones.OperacionError):
                correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": []}))
        self.assertEqual(self.pdfs, [])

    # ------------------------------------------------------------------------------------------------ mail
    def _mail(self, **args):
        Error = ErrorMail
        documento = NS(DocumentoMailError=Error, Armado=lambda **kw: NS(**kw))

        def por_pais(cs, pais, que):
            if pais not in cs:
                raise ValueError("sin casilla")
            return cs[pais]

        casillas = NS(CasillaError=ValueError, por_pais=por_pais)
        marco = NS(cs={"AA": "ana@ejemplo.test"})
        base = {"operacion": "avisar", "args": ["--id", "7"], "para": ["juan@cliente.test"], "asunto": "Pedido 7",
                "cuerpo": "Hola,\nva el pedido."}
        return operaciones.armar_mail(self.ctx, {**base, **args}, marco, documento, casillas)

    def test_mail_el_script_arma_con_el_contrato_fijo(self):
        armado = self._mail(cc="socio@ejemplo.test")
        self.assertEqual(armado.toolbelt, tuple(SCRIPT_OP))
        self.assertEqual((armado.pais, armado.casilla, armado.repos_extra), ("AA", "ana@ejemplo.test", ("repo-a",)))
        argv = armado.argv(Path("/t"), Path("/t/cuerpo.txt"), [], ["ana@ejemplo.test"])
        self.assertEqual(argv, ["avisar", "--id", "7", "--aplicar", "--json", "--cuenta", "ana@ejemplo.test",
                                "--to", "juan@cliente.test", "--subject", "Pedido 7", "--body-file",
                                str(Path("/t/cuerpo.txt")), "--cc", "socio@ejemplo.test", "--bcc", "ana@ejemplo.test"])

    def test_mail_rechaza_lo_que_no_es_del_contrato(self):
        self._mail()
        for args in ({"para": []}, {"para": ["no-es-mail"]}, {"para": ["a@b.test", "-x@y.test --bcc z"]},
                     {"asunto": ""}, {"asunto": "a\nBcc: x@y.test"}, {"cuerpo": "x" * 30000},
                     {"args": ["--to", "otro@x.test"]}, {"args": ["--bcc=x@y.test"]}, {"args": ["--aplicar"]},
                     {"args": ["--spec", "/etc/passwd"]}, {"operacion": "imprimir"}, {"pais": "ZZ"}, {"extra": 1}):
            with self.assertRaises(ErrorMail, msg=args):
                self._mail(**args)
        self.cfg = {"mail": {}}
        with self.assertRaises(ErrorMail):
            self._mail()

    # ------------------------------------------------------------------------------------------------ pasos, una tarjeta
    def pasos(self, *pasos):
        return {"pasos": [{"operacion": op, "args": list(args)} for op, *args in pasos]}

    def test_un_flujo_una_tarjeta_y_un_solo_ok(self):
        args = self.pasos(("cargar", "--monto", "50"), ("anotar", "--nota", "listo"))
        titulo, cuerpo = correr(operaciones.resumen_operacion(self.ctx, args, False))
        self.assertIn("2 pasos", titulo)
        self.assertIn("1. repo-a/apps/local/registro/registro.py cargar --monto 50 --aplicar", cuerpo)
        self.assertIn("2. repo-a/apps/local/registro/registro.py anotar --nota listo --apply", cuerpo)
        self.assertIn("se corrige con «anular» dentro de 30 min", cuerpo)
        self.assertIn("sin corrección automática", cuerpo)
        self.assertEqual(cuerpo.count("huella "), 2)                          # cada paso con su huella
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
        r = correr(operaciones.aplicar_operacion(self.ctx, args))
        self.assertEqual(self.corridas, [("repo-a", SCRIPT_OP[1], ["cargar", "--monto", "50", "--aplicar"], False),
                                         ("repo-a", SCRIPT_OP[1], ["anotar", "--nota", "listo"], True)])
        self.assertEqual(r["pasos"][0]["correccion"], {"operacion": "anular", "args": ["--id", "7"], "ventana_min": 30})
        self.assertIsNone(r["pasos"][1]["correccion"])
        self.assertIn("Listo «cargar»: Cargué el registro 7. Si hay que corregirlo: «anular» dentro de 30 min.",
                      r["publico"])
        self.assertIn("No tiene corrección automática.", r["publico"])

    def test_la_correccion_pasa_por_la_misma_tarjeta(self):
        args = self.pasos(("cargar",))
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
        r = correr(operaciones.aplicar_operacion(self.ctx, args))
        correccion = r["pasos"][0]["correccion"]
        inversa = self.pasos((correccion["operacion"], *correccion["args"]))
        with self.assertRaises(operaciones.OperacionError):                   # sin su propio OK no corre
            correr(operaciones.aplicar_operacion(self.ctx, inversa))
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, inversa))
        correr(operaciones.aplicar_operacion(self.ctx, inversa))
        self.assertEqual(self.corridas[-1], ("repo-a", SCRIPT_OP[1], ["anular", "--id", "7", "--aplicar"], False))

    def test_el_corregir_que_imprime_el_script_no_trae_flags_reservados(self):
        args = self.pasos(("cargar",))
        for salida in ('{"corregir": ["--target", "prod"]}', '{"corregir": "--id 7"}', "no es json", '{"otro": 1}'):
            self.salida = salida
            self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
            r = correr(operaciones.aplicar_operacion(self.ctx, args))
            self.assertEqual(r["pasos"][0]["correccion"]["args"], [], msg=salida)

    def test_sin_el_ok_de_esos_pasos_no_corre_nada(self):
        args = self.pasos(("cargar",), ("anotar",))
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.aplicar_operacion(self.ctx, args))
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, self.pasos(("cargar",))))
        with self.assertRaises(operaciones.OperacionError):                   # el OK de un paso no cubre dos
            correr(operaciones.aplicar_operacion(self.ctx, args))
        self.assertEqual(self.corridas, [])

    def test_solo_operaciones_que_declaran_su_flag_y_bien_su_correccion(self):
        for args in (self.pasos(("otra",)), self.pasos(("procesar",)), self.pasos(("avisar",)), {"pasos": []},
                     {"pasos": [{"operacion": "cargar"}] * 6}, self.pasos(("cargar", "--aplicar")),
                     self.pasos(("cargar", "--spec", "/etc/passwd")), {"pasos": [{"operacion": "cargar", "x": 1}]},
                     {"operacion": "cargar", "args": []}):
            with self.assertRaises((operaciones.OperacionError, contrato.ContratoError), msg=str(args)[:60]):
                correr(operaciones.huella_operacion(self.ctx, args))
        self.catalogo["operaciones"]["cargar"]["corrige"] = {"deshacer": "anular"}
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.huella_operacion(self.ctx, self.pasos(("cargar",))))
        self.catalogo["operaciones"]["cargar"]["corrige"] = dict(CORRIGE)
        self.cfg = {"operacion": {"habilitado": False}}
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.huella_operacion(self.ctx, self.pasos(("cargar",))))
        self.assertEqual(self.corridas, [])

    def test_si_un_paso_falla_para_y_dice_que_quedo_hecho(self):
        args = self.pasos(("cargar",), ("anotar",))
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
        respuestas = [(0, "ok"), (2, "sin conexión")]

        async def falla_el_segundo(*a, **k):
            return respuestas.pop(0)

        with patch.object(motor, "correr_script", falla_el_segundo):
            with self.assertRaises(operaciones.OperacionError) as cm:
                correr(operaciones.aplicar_operacion(self.ctx, args))
        self.assertIn("paso 2", str(cm.exception))
        self.assertIn("quedaron hechos: «cargar»", str(cm.exception))
        self.assertIn("Quedaron hechos: «cargar»", cm.exception.publico)         # también lo ve la persona

    def test_si_un_paso_no_llega_a_correr_tambien_dice_que_quedo_hecho(self):
        args = self.pasos(("cargar",), ("anotar",))
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
        llamadas = []

        async def no_sincroniza_el_segundo(ctx, repo, script, argv, aplicar, deps=(), **declarado):
            llamadas.append(argv[0])
            if len(llamadas) == 2:
                raise motor.NoDisponible("repo con cambios sin guardar")
            return 0, "ok"

        async def se_corta(ctx, repo, script, argv, aplicar, deps=(), **declarado):
            if argv[0] == "anotar":
                raise TimeoutError()
            return 0, "ok"

        for falla, estado in ((no_sincroniza_el_segundo, "no terminó bien"), (se_corta, "no sé si llegó a escribir")):
            self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
            with patch.object(motor, "correr_script", falla):
                with self.assertRaises(operaciones.OperacionError) as cm:
                    correr(operaciones.aplicar_operacion(self.ctx, args))
            self.assertIn(estado, cm.exception.publico)
            self.assertEqual([h["operacion"] for h in cm.exception.hechos], ["cargar"])

    def test_el_aviso_de_listo_entra_entero_con_cinco_pasos_largos(self):
        nombre = "a" * 41
        for i in range(5):
            self.catalogo["operaciones"][f"{nombre[:39]}{i}"] = {
                "script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar",
                "corrige": {"deshacer": "b" * 41, "ventana_min": 1440}}
        self.catalogo["operaciones"]["b" * 41] = {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar"}
        self.salida = "x" * 300 + "\n" + json.dumps({"corregir": ["--id", "7"]})
        args = {"pasos": [{"operacion": f"{nombre[:39]}{i}", "args": []} for i in range(5)]}
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, args))
        r = correr(operaciones.aplicar_operacion(self.ctx, args))
        self.assertLessEqual(len(r["publico"]), 1400)
        self.assertEqual(r["publico"].count("Si hay que corregirlo"), 5)        # la corrección de cada paso, entera

    def test_un_fijo_que_abrevia_el_flag_de_aplicar_no_corre_sin_tarjeta(self):
        for fijos in (["--aplic"], ["--apl"], ["--appl=1"], ["-a"], ["-ñ"]):
            self.catalogo["operaciones"]["imprimir"]["fijos"] = fijos
            with self.assertRaises(operaciones.OperacionError, msg=fijos):
                correr(operaciones.pdf(self.ctx, {"operacion": "imprimir", "args": []}))
        self.assertEqual(self.pdfs, [])

    def test_el_resultado_largo_sigue_siendo_json_entero(self):
        valor = {"pasos": [{"operacion": "x", "salida": "x" * 12000, "correccion": {"operacion": "y"}}] * 3,
                 "salida": "z" * 12000, "aplicado": True}
        texto = operaciones.serializar(valor, 11000)
        self.assertLessEqual(len(texto), 11000)
        datos = json.loads(texto)
        self.assertEqual(datos["pasos"][2]["correccion"], {"operacion": "y"})

    def test_la_huella_cambia_si_cambia_la_operacion_o_el_script(self):
        args = self.pasos(("cargar", "--monto", "50"))
        h = correr(operaciones.huella_operacion(self.ctx, args))
        self.catalogo["operaciones"]["cargar"]["fijos"] = ["--otra"]
        self.assertNotEqual(correr(operaciones.huella_operacion(self.ctx, args)), h)
        del self.catalogo["operaciones"]["cargar"]["fijos"]
        self.assertEqual(correr(operaciones.huella_operacion(self.ctx, args)), h)
        (self.raiz / "repo-a" / SCRIPT_OP[1]).write_text("print('otra cosa')\n")
        self.assertNotEqual(correr(operaciones.huella_operacion(self.ctx, args)), h)


if __name__ == "__main__":
    unittest.main()
