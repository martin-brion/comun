"""Política de las herramientas genéricas (plugins/kb): corre SIN el motor, en cualquier sistema.

    python -m unittest discover -s tests -p "test_*.py" -v      # desde scripts-kb/; ver scripts/test.sh

Carga contrato.py, tareas.py, catalogo.py y sala.py como submódulos sueltos, sin el `__init__` del paquete (que sí
necesita el motor). Lo que prueba
es «la negativa»: que el ejecutor no es una shell, que el modelo no causa un efecto sin tarjeta, que una tarea de fondo
no se sale de lo aprobado y que una corrección mal declarada no corre. Varias negativas salen de una
revisión de seguridad previa al traslado (CONTRATO.md §9).
"""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest

BASE = Path(__file__).resolve().parents[1]
_paquete = ModuleType("scripts_kb_politica")
_paquete.__path__ = [str(BASE / "plugin" / "scripts_kb")]
sys.modules.setdefault("scripts_kb_politica", _paquete)


def cargar(nombre):
    return importlib.import_module(f"scripts_kb_politica.{nombre}")


c = cargar("contrato")
t = cargar("tareas")
cat = cargar("catalogo")
sala = cargar("sala")
REPOS = ["repo-a", "repo-b"]


def contrato_json(**scripts):
    return json.dumps({"schema": 1, "scripts": scripts})


class RefTest(unittest.TestCase):
    def test_acepta_un_script_bajo_apps(self):
        self.assertEqual(c.validar_ref("repo-a", "apps/local/lotes/procesar_lote.py", REPOS),
                         ("repo-a", "apps/local/lotes/procesar_lote.py"))

    def test_rechaza_lo_que_no_es_un_script_del_kb(self):
        malos = [
            ("repo-a", "kb/Workflow.md"), ("repo-a", "apps/local/x.sh"), ("repo-a", "apps/local/x"),
            ("repo-a", "apps/../../etc/passwd.py"), ("repo-a", "apps/./x.py"), ("repo-a", "apps//x.py"),
            ("repo-a", "/apps/x.py"), ("repo-a", "apps\\local\\x.py"), ("repo-a", "C:/apps/x.py"),
            ("repo-a", "~/apps/x.py"), ("repo-a", "apps/x.py\0.md"), ("repo-a", "apps/-c/x.py"),
            ("repo-a", "apps/local/.oculto.py"), ("repo-a", "apps"), ("repo-a", "x.py"),
            ("repo-a", "apps/" + "a/" * 20 + "x.py"), ("repo-a", "apps/x.py; rm -rf /"),
            ("repo-a", "apps/$(id).py"), ("repo-a", "apps/`id`.py"), ("repo-a", "apps/a|b.py"),
            ("repo-z", "apps/x.py"), ("otro-bot", "apps/x.py"), ("../repo-a", "apps/x.py"),
            ("repo-a/../repo-z", "apps/x.py"), ("", "apps/x.py"), (None, "apps/x.py"), ("repo-a", None),
            ("repo-a", ["apps/x.py"]), ("python", "-c"),
        ]
        for repo, script in malos:
            with self.assertRaises(c.ContratoError, msg=(repo, script)):
                c.validar_ref(repo, script, REPOS)

    def test_interpretes_lanzadores_archivo_y_pruebas_no_corren(self):
        # Viven bajo apps/ y son .py, pero corren código o lanzan otro script: ni listándolos en el contrato.
        for script in ("apps/local/_common/odoo_shell.py", "apps/local/_common/lanzar_run.py",
                       "apps/local/x/mi_shell.py", "apps/local/x/SHELL.py", "apps/local/x/run_todo.py",
                       "apps/local/x/exec_remoto.py", "apps/local/x/consola_console.py", "apps/local/x/setup.py",
                       "apps/local/x/__main__.py", "apps/local/x/conftest.py", "apps/local/x/test_algo.py",
                       "apps/local/envios/_archivo/envio_viejo.py", "apps/local/x/_Archivo/viejo.py",
                       "apps/local/x/tests/ayuda.py", "apps/local/x/test/ayuda.py", "apps/local/x/__pycache__/x.py"):
            with self.assertRaises(c.ContratoError, msg=script):
                c.validar_ref("repo-a", script, REPOS)


class ResolverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self.tmp.name)
        (self.raiz / "repo-a" / "apps" / "local").mkdir(parents=True)
        (self.raiz / "repo-a" / "apps" / "local" / "ok.py").write_text("print(1)\n")
        (self.raiz / "repo-a" / "kb").mkdir()
        (self.raiz / "repo-a" / "kb" / "fuera.py").write_text("print(2)\n")
        (self.raiz / "secreto.py").write_text("print(3)\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_resuelve_el_archivo_del_clon(self):
        self.assertEqual(c.resolver(self.raiz, "repo-a", "apps/local/ok.py"),
                         (self.raiz / "repo-a" / "apps" / "local" / "ok.py").resolve())

    def test_inexistente_o_carpeta(self):
        for script in ("apps/local/no.py", "apps/local"):
            with self.assertRaises(c.ContratoError):
                c.resolver(self.raiz, "repo-a", script)

    def test_enlace_que_sale_de_apps(self):
        for nombre, destino in (("enlace.py", self.raiz / "secreto.py"),
                                ("otro.py", self.raiz / "repo-a" / "kb" / "fuera.py")):
            enlace = self.raiz / "repo-a" / "apps" / "local" / nombre
            try:
                os.symlink(destino, enlace)
            except (OSError, NotImplementedError):
                self.skipTest("este sistema no deja crear enlaces simbólicos")
            with self.assertRaises(c.ContratoError):
                c.resolver(self.raiz, "repo-a", f"apps/local/{nombre}")

    def test_carpeta_enlazada(self):
        try:
            os.symlink(self.raiz / "repo-a" / "kb", self.raiz / "repo-a" / "apps" / "puente",
                       target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("este sistema no deja crear enlaces simbólicos")
        with self.assertRaises(c.ContratoError):
            c.resolver(self.raiz, "repo-a", "apps/puente/fuera.py")


class ArgvTest(unittest.TestCase):
    def test_pasa_argumentos_comunes(self):
        args = ["mi-cartera", "--opp", "123", "--motivo=Precio; compró a otro", "-5", "a b", "x|y", "$(id)", "ñandú 😀"]
        self.assertEqual(c.validar_argv(args), args)   # se pasan literales: nadie los interpreta
        self.assertEqual(c.validar_argv(None), [])

    def test_el_modelo_no_puede_aplicar_ni_elegir_destino(self):
        for flag in ("--apply", "--aplicar", "--appl", "--app", "--apl", "--ap", "--a", "--aplica", "--apply=1",
                     "--aplicar=si", "--APPLY", "--Aplicar", "--target", "--tar", "--t", "--target=prod", "--yes-prod",
                     "--yes_prod", "--yes", "--y", "--resultado-bot", "--resultado", "--estado-bot=/x", "--r",
                     "--huella", "--huella=" + "0" * 64, "--h"):
            with self.assertRaises(c.ContratoError, msg=flag):
                c.validar_argv(["verbo", flag])

    def test_flags_de_efecto_que_declara_el_contrato(self):
        # Un flag con efecto que no es --apply ni --aplicar pasa como argumento común si el contrato no lo reserva.
        declarados = ["--send", "--escribir", "--no-dry-run", "--confirmar"]
        for flag in ("--send", "--sen", "--escribir", "--escr", "--no-dry-run", "--no-dry", "--confir", "--confirmar=1"):
            with self.assertRaises(c.ContratoError, msg=flag):
                c.validar_argv([flag], reservados=declarados)
        self.assertEqual(c.validar_argv(["--confirmar"]), ["--confirmar"])

    def test_formas_que_esconden_un_flag_o_falsean_la_tarjeta(self):
        for arg in ("-a", "-ya", "-a=1", "@args.txt", "linea\notra", "nulo\0", "tab\tx", "\x1b[2J", "--",
                    "a\u0085b", "a\u2028b", "a\u2029b", "ok\u202e1-- ylppa\u202c", "x\u200by", "x\u2066y", "\ufeffx"):
            with self.assertRaises(c.ContratoError, msg=repr(arg)):
                c.validar_argv([arg])

    def test_opciones_cortas_con_cualquier_letra(self):
        for arg in ("-ñ", "-é", "-Ω", "-x", "-_", "-+", "-ñ=1"):
            with self.assertRaises(c.ContratoError, msg=arg):
                c.validar_argv([arg])
        self.assertEqual(c.validar_argv(["-5", "-3.5", "-", "--id=-7"]), ["-5", "-3.5", "-", "--id=-7"])

    def test_forma_y_topes(self):
        for args in ("--opp 1", {"a": 1}, [1], [None], ["x"] * (c.ARGS_MAX + 1), ["x" * (c.ARG_MAX + 1)]):
            with self.assertRaises(c.ContratoError, msg=str(args)[:40]):
                c.validar_argv(args)


class ContratoTest(unittest.TestCase):
    def test_lee_el_contrato_de_ese_script(self):
        texto = contrato_json(**{"x.py": {"aplicar": "--aplicar", "reservados": ["--send"], "credenciales": ["ODOO_LOGIN"]},
                                 "lee.py": {"aplicar": None}, "publica.py": {"aplicar": "siempre"}})
        self.assertEqual(c.leer_contrato(texto, "x.py"),
                         {"aplicar": "--aplicar", "reservados": ["--send"], "credenciales": ["ODOO_LOGIN"],
                          "dependencias": [], "destinos": [], "entorno": {}})
        self.assertEqual(c.leer_contrato(texto, "lee.py"), {"aplicar": None, "reservados": [], "credenciales": [],
                                                            "dependencias": [], "destinos": [], "entorno": {}})
        self.assertEqual(c.leer_contrato(texto, "publica.py")["aplicar"], "siempre")

    def test_un_script_no_listado_no_corre(self):
        texto = contrato_json(**{"x.py": {"aplicar": None}})
        for nombre in ("odoo_shell.py", "otro.py", "X.py", "x.py ", "x"):
            with self.assertRaises(c.ContratoError, msg=nombre):
                c.leer_contrato(texto, nombre)

    def test_falla_cerrado(self):
        ok = {"aplicar": "--apply"}
        malos = [
            "", None, "no es json", "[]", "{}", json.dumps({"schema": 2, "scripts": {"x.py": ok}}),
            json.dumps({"scripts": {"x.py": ok}}), json.dumps({"schema": 1, "scripts": [], }),
            json.dumps({"schema": 1, "scripts": {"x.py": ok}, "todos": True}),
            contrato_json(**{"x.py": {}}),                               # no dice cómo escribe
            contrato_json(**{"x.py": {"aplicar": "--confirmar"}}),
            contrato_json(**{"x.py": {"aplicar": True}}),
            contrato_json(**{"x.py": {"aplicar": "no escribe"}}),
            contrato_json(**{"x.py": {"aplicar": None, "canal": "ambos"}}),
            contrato_json(**{"x.py": {"aplicar": None, "reservados": "--send"}}),
            contrato_json(**{"x.py": {"aplicar": None, "reservados": ["send"]}}),
            contrato_json(**{"x.py": {"aplicar": None, "credenciales": ["la de odoo"]}}),
            contrato_json(**{"x.py": "ambos"}),
            "**Canal:** ambos · **Aplicar:** --apply",                    # el README no es el contrato
            " " * (c.CONTRATO_MAX + 1),
        ]
        for texto in malos:
            with self.assertRaises(c.ContratoError, msg=repr(texto)[:70]):
                c.leer_contrato(texto, "x.py")

    def test_el_contrato_es_el_de_la_misma_carpeta(self):
        with tempfile.TemporaryDirectory() as tmp:
            toolbelt = Path(tmp) / "repo-x" / "apps" / "local" / "a"
            (toolbelt / "_archivo").mkdir(parents=True)
            (toolbelt / "sub").mkdir()
            (toolbelt / "bot.json").write_text(contrato_json(**{"s.py": {"aplicar": None}}))
            for carpeta in (toolbelt, toolbelt / "sub"):
                (carpeta / "s.py").write_text("")
            self.assertEqual(c.contrato_de(toolbelt / "s.py"), toolbelt / "bot.json")
            self.assertIsNone(c.contrato_de(toolbelt / "sub" / "s.py"))   # una subcarpeta no hereda
            (toolbelt / "sub" / "bot.json").mkdir()                       # una carpeta con ese nombre no es contrato
            self.assertIsNone(c.contrato_de(toolbelt / "sub" / "s.py"))

    def test_credenciales_no_concedidas(self):
        self.assertEqual(c.credenciales_faltantes(["ODOO_API_KEY", "SERVICIO_CLAVE"], ["ODOO_API_KEY", "ODOO_LOGIN"]), ["SERVICIO_CLAVE"])
        self.assertEqual(c.credenciales_faltantes([], ["ODOO_API_KEY"]), [])


class HuellaTest(unittest.TestCase):
    def test_cambia_con_cada_cosa_que_importa(self):
        base = ["ana", "repo-a", "apps/x.py", ["--id", "1"], "a" * 64, "b" * 64, {"repo-a": "c" * 40},
                {"spec.json": "d" * 64}]
        h = c.huella(*base)
        self.assertRegex(h, "^[0-9a-f]{64}$")
        self.assertEqual(h, c.huella(*base))
        for i, otro in enumerate(("eva", "repo-b", "apps/y.py", ["--id", "2"], "c" * 64, "d" * 64,
                                  {"repo-a": "e" * 40}, {"spec.json": "f" * 64})):
            cambiado = list(base)
            cambiado[i] = otro
            self.assertNotEqual(h, c.huella(*cambiado), msg=i)
        self.assertNotEqual(c.huella("ana", "repo-a", "apps/x.py", ["--id 1"], "a" * 64, "b" * 64), c.huella(
            "ana", "repo-a", "apps/x.py", ["--id", "1"], "a" * 64, "b" * 64))

    def test_la_tarjeta_muestra_lo_que_corre_sin_ambiguedad(self):
        titulo, cuerpo = c.resumen("repo-a", "apps/local/x.py", ["--motivo", "dos palabras"], "--aplicar")
        self.assertIn("x.py", titulo)
        self.assertEqual(cuerpo, 'repo-a/apps/local/x.py --motivo "dos palabras" --aplicar')
        junto = c.resumen("repo-x", "apps/x.py", ["uno dos"], "--aplicar")[1]
        partido = c.resumen("repo-x", "apps/x.py", ['"uno', 'dos"'], "--aplicar")[1]
        self.assertNotEqual(junto, partido)                              # comillas dentro de un argumento se escapan
        self.assertEqual(c.resumen("repo-x", "apps/x.py", [], "")[1], "repo-x/apps/x.py")

    def test_lo_que_no_entra_en_la_tarjeta_no_corre(self):
        argv = c.validar_argv(["--motivo", "A" * 900, "--detalle", "B" * 900, "--ids", "1,2,999999", "--todos"])
        with self.assertRaises(c.ContratoError):
            c.resumen("repo-x", "apps/x.py", argv, "--aplicar")

    def test_commit_del_clon_y_archivos_de_los_argumentos(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            repo = raiz / "repo-x"
            (repo / ".git" / "refs" / "heads").mkdir(parents=True)
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            (repo / ".git" / "refs" / "heads" / "main").write_text("a" * 40 + "\n")
            self.assertEqual(c.commit_de(repo), "a" * 40)
            (repo / ".git" / "refs" / "heads" / "main").unlink()
            (repo / ".git" / "packed-refs").write_text("# pack\n" + "b" * 40 + " refs/heads/main\n")
            self.assertEqual(c.commit_de(repo), "b" * 40)
            (repo / ".git" / "HEAD").write_text("ref: ../../fuera\n")
            self.assertEqual(c.commit_de(repo), "")
            self.assertEqual(c.commit_de(raiz / "no-existe"), "")
            (repo / "specs").mkdir()
            (repo / "specs" / "x.json").write_text("{}")
            otro = tempfile.TemporaryDirectory()                 # la carpeta del turno vive fuera de los clones
            self.addCleanup(otro.cleanup)
            turno = Path(otro.name)
            (turno / "plan.json").write_text("{}")
            (raiz.parent / "ajeno-scripts-prueba.txt").write_text("x")
            cwd = repo / "apps"                                   # el script corre en su carpeta: desde ahí se mide
            cwd.mkdir()
            (cwd / "local.json").write_text("{}")
            raices = [raiz, turno]
            try:
                vistos = c.archivos_de_argv(cwd, ["--spec", "../specs/x.json", "--otra=../specs/x.json", "no-existe",
                                                  str(raiz.parent / "ajeno-scripts-prueba.txt"), "--id", "7",
                                                  str(turno / "plan.json"), "local.json"], raices)
            finally:
                (raiz.parent / "ajeno-scripts-prueba.txt").unlink()
            self.assertEqual(set(vistos), {"../specs/x.json", "--otra=../specs/x.json", str(turno / "plan.json"),
                                           "local.json"})        # también la carpeta del turno y un nombre suelto
            antes = vistos[str(turno / "plan.json")]
            (turno / "plan.json").write_text('{"otro": 1}')
            self.assertNotEqual(c.archivos_de_argv(cwd, [str(turno / "plan.json")], raices)[str(turno / "plan.json")], antes)
            try:
                os.symlink(repo / "specs" / "x.json", cwd / "enlace.json")
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(c.ContratoError):              # lo que no se puede atar no se omite: rehúsa
                c.archivos_de_argv(cwd, ["enlace.json"], raices)


DECL = {"repo-b": {"seguimiento": {"script": "apps/local/envios/seguimiento.py",
                                                "args": ["--pendientes"], "cada_min": 30, "aviso": {"sala": "avisos"},
                                                "activa": True}}}
APROB = {"repo-b/seguimiento": {
    "script": ["repo-b", "apps/local/envios/seguimiento.py"], "args": ["--pendientes"],
    "credenciales": ["SERVICIO_CLAVE"], "dependencias": ["repo-a"],
    "puede_escribir": ["kb/Envios/Pedidos/*/02_estado.md"],
    "salas": ["avisos"], "cada_min_minimo": 15}}
SALAS = {"avisos": "repo-b"}


def copia(d):
    return json.loads(json.dumps(d))


class TareasTest(unittest.TestCase):
    def test_corre_lo_declarado_y_aprobado(self):
        corren, rechazadas = t.planificar(DECL, APROB, SALAS)
        self.assertEqual(rechazadas, [])
        self.assertEqual(len(corren), 1)
        tarea = corren[0]
        self.assertEqual((tarea["clave"], tarea["cada_min"], tarea["sala"], tarea["credenciales"], tarea["identidad"],
                          tarea["args"], tarea["avisos_dia_max"]),
                         ("repo-b/seguimiento", 30, "avisos", ["SERVICIO_CLAVE"], "bot", ["--pendientes"], 20))

    def test_sin_aprobacion_no_corre_y_se_informa(self):
        corren, rechazadas = t.planificar(DECL, {}, SALAS)
        self.assertEqual(corren, [])
        self.assertIn("sin aprobación", rechazadas[0][1])

    def test_el_kb_no_cambia_el_script_aprobado(self):
        d = copia(DECL)
        d["repo-b"]["seguimiento"]["script"] = "apps/local/envios/otro.py"
        corren, rechazadas = t.planificar(d, APROB, SALAS)
        self.assertEqual(corren, [])
        self.assertIn("otro script", rechazadas[0][1])
        otro_repo = {"repo-a": d["repo-b"]}
        self.assertEqual(t.planificar(otro_repo, {"repo-a/seguimiento": APROB["repo-b/seguimiento"]}, SALAS)[0], [])

    def test_el_kb_no_cambia_los_argumentos_aprobados(self):
        for args in (["--pendientes", "--spec", "/srv/bot/users/eva/repo-z/x.json"], [], ["--pendientes", "--todos"]):
            d = copia(DECL)
            d["repo-b"]["seguimiento"]["args"] = args
            corren, rechazadas = t.planificar(d, APROB, SALAS)
            self.assertEqual(corren, [], msg=args)
            self.assertIn("otros argumentos", rechazadas[0][1], msg=args)

    def test_un_flag_reservado_en_la_declaracion_no_corre_y_dice_que_el_destino_es_de_la_instancia(self):
        # 0.1.0-dev.3: el destino (prueba o producción) lo da la instancia; aunque el owner lo apruebe tal cual, no corre.
        for args in (["--pendientes", "--target", "prod"], ["--pendientes", "--target=prod"], ["--pendientes", "--tar", "prod"],
                     ["--pendientes", "--TARGET", "prod"], ["--aplicar"], ["--apply"], ["--appl"], ["--yes-prod"],
                     ["--pendientes", "--resultado-bot", "/tmp/x"], ["--estado-bot", "/srv/bot/x"], ["--huella", "ab"],
                     ["--resultado_bot", "/tmp/x"], ["--yes_prod"], ["-t", "prod"]):
            d, a = copia(DECL), copia(APROB)
            d["repo-b"]["seguimiento"]["args"] = args
            a["repo-b/seguimiento"]["args"] = args if args != ["-t", "prod"] else ["--pendientes"]
            corren, rechazadas = t.planificar(d, a, SALAS)
            self.assertEqual(corren, [], msg=args)
            self.assertEqual(len(rechazadas), 1, msg=args)
            self.assertIn("apps/bot/tareas.json", rechazadas[0][1], msg=args)
            if args[0] != "-t":
                self.assertIn("lo da la instancia", rechazadas[0][1], msg=args)
        for args in (["--pendientes", "--", "--target"], ["@args.txt"]):     # tampoco esconden argumentos
            d, a = copia(DECL), copia(APROB)
            d["repo-b"]["seguimiento"]["args"] = a["repo-b/seguimiento"]["args"] = args
            corren, rechazadas = t.planificar(d, a, SALAS)
            self.assertEqual(corren, [], msg=args)
            self.assertIn("no corre", rechazadas[0][1], msg=args)
        # Pasan un guion suelto y un número negativo, como en el ejecutor.
        d, a = copia(DECL), copia(APROB)
        d["repo-b"]["seguimiento"]["args"] = a["repo-b/seguimiento"]["args"] = ["--pendientes", "-", "-3"]
        self.assertEqual(len(t.planificar(d, a, SALAS)[0]), 1)

    def test_un_flag_reservado_en_la_aprobacion_no_corre(self):
        a = copia(APROB)
        a["repo-b/seguimiento"]["args"] = ["--pendientes", "--target", "prueba"]
        d = copia(DECL)
        d["repo-b"]["seguimiento"]["args"] = ["--pendientes"]
        corren, rechazadas = t.planificar(d, a, SALAS)
        self.assertEqual(corren, [])
        self.assertIn("la aprobación (scripts_kb.json)", rechazadas[0][1])
        self.assertIn("lo da la instancia", rechazadas[0][1])

    def test_una_tarea_inactiva_con_un_flag_reservado_no_molesta(self):
        d = copia(DECL)
        d["repo-b"]["seguimiento"].update(args=["--target", "prod"], activa=False)
        self.assertEqual(t.planificar(d, APROB, SALAS), ([], []))

    def test_un_repo_fuera_de_la_vista_del_bot_se_informa(self):
        corren, rechazadas = t.planificar({}, APROB, SALAS)       # el motor no lo devolvió: no está en el baseline
        self.assertEqual(corren, [])
        self.assertIn("vista del bot", rechazadas[0][1])
        corren, rechazadas = t.planificar({"repo-b": None}, APROB, SALAS)     # ilegible
        self.assertEqual((corren, rechazadas), ([], [("repo-b", "declaración ilegible")]))
        self.assertEqual(t.planificar({"repo-b": {}}, APROB, SALAS), ([], []))  # sin archivo: nada declarado

    def test_la_aprobacion_da_destinos_y_entorno_y_van_en_la_tarea(self):
        corren, _ = t.planificar(DECL, APROB, SALAS)
        self.assertEqual((corren[0]["destinos"], corren[0]["entorno"]), ([], {}))          # lo no aprobado no existe
        a = copia(APROB)
        a["repo-b/seguimiento"].update(destinos=["tablero.ejemplo.test:443"], entorno={"SALIDA_DIR": "salida"})
        corren, rechazadas = t.planificar(DECL, a, SALAS)
        self.assertEqual(rechazadas, [])
        self.assertEqual((corren[0]["destinos"], corren[0]["entorno"]),
                         (["tablero.ejemplo.test:443"], {"SALIDA_DIR": "salida"}))
        for campo, valor in (("destinos", ["10.0.0.5:443"]), ("destinos", "tablero.ejemplo.test:443"),
                             ("entorno", {"PATH": ""}), ("entorno", {"X": "../y"}), ("entorno", ["X"])):
            a = copia(APROB)
            a["repo-b/seguimiento"][campo] = valor
            corren, rechazadas = t.planificar(DECL, a, SALAS)
            self.assertEqual(corren, [], msg=(campo, valor))
            self.assertIn(campo, rechazadas[0][1], msg=(campo, valor))

    def test_el_kb_no_baja_del_intervalo_minimo(self):
        d = copia(DECL)
        d["repo-b"]["seguimiento"]["cada_min"] = 1
        self.assertEqual(t.planificar(d, APROB, SALAS)[0][0]["cada_min"], 15)

    def test_la_sala_tiene_que_ser_del_mismo_repo_y_estar_aprobada(self):
        d = copia(DECL)
        d["repo-b"]["seguimiento"]["aviso"]["sala"] = "general"
        self.assertEqual(t.planificar(d, APROB, {"general": "repo-g", **SALAS})[0], [])
        self.assertEqual(t.planificar(DECL, APROB, {"avisos": "repo-p"})[0], [])
        sin_sala_aprobada = copia(APROB)
        sin_sala_aprobada["repo-b/seguimiento"]["salas"] = []
        self.assertEqual(t.planificar(DECL, sin_sala_aprobada, SALAS)[0], [])

    def test_inactiva_o_ilegible(self):
        d = copia(DECL)
        d["repo-b"]["seguimiento"]["activa"] = False
        self.assertEqual(t.planificar(d, APROB, SALAS), ([], []))
        for campo, valor in (("script", "../x.py"), ("script", "kb/x.py"), ("args", "--aplicar"), ("cada_min", "30"),
                             ("aviso", {"sala": "avisos", "persona": "x@y.z"})):
            d = copia(DECL)
            d["repo-b"]["seguimiento"][campo] = valor
            corren, rechazadas = t.planificar(d, APROB, SALAS)
            self.assertEqual(corren, [], msg=campo)
            self.assertEqual(len(rechazadas), 1, msg=campo)

    def test_la_aprobacion_no_admite_escribir_codigo_ni_valores_raros(self):
        for ruta in ("apps/bot/tareas.json", "apps/**", "../otro/x.md", "/etc/x", ".git/config"):
            a = copia(APROB)
            a["repo-b/seguimiento"]["puede_escribir"] = [ruta]
            self.assertEqual(t.planificar(DECL, a, SALAS)[0], [], msg=ruta)
        for campo, valor in (("cada_min_minimo", 1), ("avisos_dia_max", 0), ("avisos_dia_max", 100000),
                             ("aviso_dominios", ["*"]), ("aviso_dominios", ["Gmail.com"]), ("aviso_dominios", ["com"]),
                             ("args", "--aplicar")):
            a = copia(APROB)
            a["repo-b/seguimiento"][campo] = valor
            self.assertEqual(t.planificar(DECL, a, SALAS)[0], [], msg=(campo, valor))

    def test_vencidas(self):
        corren, _ = t.planificar(DECL, APROB, SALAS)
        clave = corren[0]["clave"]
        self.assertEqual(len(t.vencidas(corren, {}, 10_000)), 1)
        self.assertEqual(t.vencidas(corren, {clave: 10_000 - 29 * 60}, 10_000), [])
        self.assertEqual(len(t.vencidas(corren, {clave: 10_000 - 30 * 60}, 10_000)), 1)

    def test_escrituras_fuera_de_lo_aprobado(self):
        permitido = APROB["repo-b/seguimiento"]["puede_escribir"]
        ok = ["kb/Envios/Pedidos/2026 10 Lote/02_estado.md"]
        self.assertTrue(t.escrituras_permitidas(ok, permitido))
        self.assertTrue(t.escrituras_permitidas([], permitido))
        for extra in ("apps/local/envios/seguimiento.py", "apps/bot/tareas.json", "APPS/x.py", "kb/AGENTS.md",
                      "kb/Envios/Pedidos/x/../../../AGENTS.md", "../repo-g/kb/AGENTS.md",
                      ".git/hooks/pre-commit", "kb\\Agente Compras\\otro.md",
                      "kb/Envios/Pedidos/2026 10 Lote/sub/02_estado.md",        # «*» no cruza «/»
                      "kb/Envios/Pedidos/a/02_estado.md -> apps/x.py",          # renombre de git
                      "kb/Envios/Pedidos/a/02_estado.md\napps/x.py", "", None, 7):
            self.assertFalse(t.escrituras_permitidas(ok + [extra], permitido), msg=repr(extra))
        self.assertFalse(t.escrituras_permitidas(ok, []))
        # Un archivo de primer nivel llamado «kb\\datos\\a.md» no es kb/datos/a.md: la barra invertida no se convierte.
        self.assertFalse(t.escrituras_permitidas(["kb\\datos\\a.md"], ["kb/datos/*.md"]))
        self.assertFalse(t.escrituras_permitidas(["kb/datos\\a.md"], ["kb/datos/*.md"]))
        self.assertFalse(t.escrituras_permitidas(["kb/datos/a\u200b.md"], ["kb/datos/*.md"]))
        self.assertTrue(t.escrituras_permitidas(["kb/datos/a.md"], ["kb/datos/*.md"]))
        for raro in (None, "kb/datos/a.md", {"kb/datos/a.md": 1}):     # None: corrió sin poder verificar qué cambió
            self.assertFalse(t.escrituras_permitidas(raro, permitido), msg=repr(raro))
        # El motor (0.6.36) devuelve lo que la corrida tocó en una dependencia como «../<dep>/<ruta>»: nunca se publica.
        self.assertFalse(t.escrituras_permitidas(ok + ["../repo-a/kb/Envios/Pedidos/x/02_estado.md"], permitido))
        self.assertFalse(t.escrituras_permitidas(["kb/datos/sub/AGENTS.md"], ["kb/datos/*.md"]))

    def test_avisos_una_vez_por_clave_y_solo_al_destino_aprobado(self):
        tarea = t.planificar(DECL, APROB, SALAS)[0][0]
        resultado = {"avisos": [
            {"clave": "env:1:transit", "texto": "Pedido 1 en tránsito", "para": {"sala": "avisos"}},
            {"clave": "env:1:transit", "texto": "repetido"},
            {"clave": "env:2:delivered", "texto": "Pedido 2 entregada"},
            {"clave": "x", "texto": "a otra sala", "para": {"sala": "general"}},
            {"clave": "y", "texto": "a una persona", "para": {"persona": "a@b.c"}},
            {"clave": "z", "texto": ""}, {"clave": "", "texto": "sin clave"}, "basura",
            {"clave": "w", "texto": "campo de más", "canal": "telegram"},
        ], "commit": "Seguimiento: guía 1\nsegunda línea"}
        salen = t.publicables(resultado, tarea, set())
        self.assertEqual([(s[0], s[1]) for s in salen], [
            ("repo-b/seguimiento|env:1:transit", ("sala", "avisos")),
            ("repo-b/seguimiento|env:2:delivered", ("sala", "avisos"))])
        self.assertEqual(t.publicables(resultado, tarea, {s[0] for s in salen}), [])
        self.assertEqual(t.mensaje_commit(resultado), "Seguimiento: guía 1")
        self.assertEqual(t.mensaje_commit({"avisos": []}), "")

    def test_aviso_a_persona_solo_a_un_dominio_aprobado(self):
        a = copia(APROB)
        a["repo-b/seguimiento"]["aviso_dominios"] = ["ejemplo.com.ar"]
        tarea = t.planificar(DECL, a, SALAS)[0][0]
        avisos = [{"clave": "k", "texto": "Para vos", "para": {"persona": "Ana@Ejemplo.com.ar"}},
                  {"clave": "m", "texto": "datos internos", "para": {"persona": "atacante@gmail.com"}},
                  {"clave": "n", "texto": "x", "para": {"persona": "x@ejemplo.com.ar.evil.example"}},
                  {"clave": "o", "texto": "x", "para": {"persona": "sin-arroba"}},
                  {"clave": "p", "texto": "x", "para": {"persona": ["a@ejemplo.com.ar"]}},
                  {"clave": "q", "texto": "x", "para": {"persona": None}}]
        self.assertEqual([s[1] for s in t.publicables({"avisos": avisos}, tarea, set())], [("persona", "ana@ejemplo.com.ar")])
        sin_dominios = t.planificar(DECL, APROB, SALAS)[0][0]
        self.assertEqual(t.publicables({"avisos": avisos[:1]}, sin_dominios, set()), [])

    def test_el_texto_sale_plano_y_sin_llamar_a_toda_la_sala(self):
        tarea = t.planificar(DECL, APROB, SALAS)[0][0]
        salen = t.publicables({"avisos": [{"clave": "k", "texto": "@room URGENTE \u202eodatrevni\u202c @Everyone\x07"},
                                          {"clave": "v", "texto": "\u200b\u200b"}]}, tarea, set())
        self.assertEqual([s[2] for s in salen], ["@ room URGENTE odatrevni @ Everyone"])

    def test_resultado_con_forma_ajena(self):
        tarea = t.planificar(DECL, APROB, SALAS)[0][0]
        for malo in ([], {"avisos": {}}, {"avisos": [], "ejecutar": "x"}, {"avisos": [{}] * (t.AVISOS_MAX + 1)}):
            with self.assertRaises(t.TareaError, msg=str(malo)[:30]):
                t.publicables(malo, tarea, set())


def catalogo_con(**ops):
    return {"reservados": {"--target": True}, "dependencias": ["repo-c"], "operaciones": ops}


SCRIPT_OP = ["repo-a", "apps/local/registro/registro.py"]


class CatalogoTest(unittest.TestCase):
    def test_normaliza_y_hereda_lo_del_catalogo(self):
        cfg = catalogo_con(alta={"script": SCRIPT_OP, "verbo": True, "fijos": ["--json"], "reservados_extra": ["--enviar"]})
        op = cat.operacion(cfg, "alta")
        self.assertEqual((op["repo"], op["script"], op["dependencias"], op["reservados"], op["fijos"]),
                         ("repo-a", "apps/local/registro/registro.py", ["repo-c"], ["--enviar", "--target"], ["--json"]))
        self.assertEqual(cat.argv_base(op, ["--id", "7"]), ["alta", "--id", "7", "--json"])
        heredado = cat.operacion({"script": SCRIPT_OP, "operaciones": {"x": {}}}, "x")
        self.assertEqual(heredado["script"], SCRIPT_OP[1])

    def test_lo_que_no_vale_no_corre(self):
        malos = [({"x": {"script": ["repo-a", "kb/x.py"]}}, "x"), ({"x": {"script": ["../a", "apps/x.py"]}}, "x"),
                 ({"x": {"script": SCRIPT_OP, "entrega": "fax"}}, "x"), ({"x": {"script": SCRIPT_OP, "fijos": "--a"}}, "x"),
                 ({"x": {"script": SCRIPT_OP, "reservados_extra": ["enviar"]}}, "x"), ({"x": {"script": SCRIPT_OP}}, "y"),
                 ({"x": {"script": SCRIPT_OP, "verbo": "si"}}, "x"), ({"x": {"script": SCRIPT_OP}}, "X")]
        for ops, nombre in malos:
            with self.assertRaises(cat.CatalogoError, msg=(ops, nombre)):
                cat.operacion(catalogo_con(**ops), nombre)

    def test_la_correccion_se_valida_entera(self):
        bien = {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar",
                "corrige": {"deshacer": "anular", "ventana_min": 30}}
        for anular in ({"script": ["repo-a", "kb/anular.py"], "escribe": True, "aplicar": "--aplicar"},
                       {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar", "fijos": "--x"},
                       {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar", "entrega": "pdf"}):
            with self.assertRaises(cat.CatalogoError, msg=anular):
                cat.operacion(catalogo_con(cargar=bien, anular=anular), "cargar")

    def test_la_correccion_es_otra_operacion_aplicable_con_su_ventana(self):
        anular = {"script": SCRIPT_OP, "verbo": True, "escribe": True, "aplicar": "--aplicar"}
        bien = {"script": SCRIPT_OP, "verbo": True, "escribe": True, "aplicar": "--aplicar",
                "corrige": {"deshacer": "anular", "ventana_min": 30}}
        cfg = catalogo_con(cargar=bien, anular=anular)
        self.assertEqual(cat.operacion(cfg, "cargar")["corrige"], {"deshacer": "anular", "ventana_min": 30})
        self.assertEqual((cat.operacion(cfg, "cargar")["aplicar"], cat.operacion(cfg, "anular")["corrige"]),
                         ("--aplicar", None))
        self.assertEqual(cat.invalidas(cfg), [])
        malas = [{"ventana_min": 30}, {"deshacer": "anular"}, {"deshacer": "anular", "ventana_min": 0},
                 {"deshacer": "anular", "ventana_min": 100000}, {"deshacer": "anular", "ventana_min": "30"},
                 {"deshacer": "no_existe", "ventana_min": 30}, {"deshacer": "cargar", "ventana_min": 30},
                 {"deshacer": "anular", "ventana_min": 30, "sin_tarjeta": True}, True, "anular", None]
        for d in malas:
            cfg = catalogo_con(cargar={**bien, "corrige": d}, anular=anular)
            with self.assertRaises(cat.CatalogoError, msg=d):
                cat.operacion(cfg, "cargar")                 # la operación entera no corre
            self.assertEqual([n for n, _ in cat.invalidas(cfg)], ["cargar"], msg=d)
        for otra in ({"script": SCRIPT_OP}, {**anular, "aplicar": "--confirmar"}, {**anular, "escribe": False},
                     {**anular, "corrige": {"deshacer": "cargar", "ventana_min": 5}}):
            with self.assertRaises(cat.CatalogoError, msg=otra):
                cat.operacion(catalogo_con(cargar=bien, anular=otra), "cargar")

    def test_el_flag_de_aplicar_pide_escritura_y_nada_que_salga_de_la_casa(self):
        for op in ({"script": SCRIPT_OP, "aplicar": "--aplicar"},                      # sin escribe
                   {"script": SCRIPT_OP, "escribe": True, "aplicar": "--confirmar"},
                   {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar", "entrega": "mail"},
                   {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar", "recibe_lote": True}):
            with self.assertRaises(cat.CatalogoError, msg=op):
                cat.operacion(catalogo_con(x=op), "x")
        corrige = {"deshacer": "anular", "ventana_min": 30}
        anular = {"script": SCRIPT_OP, "escribe": True, "aplicar": "--aplicar"}
        for extra in ({"entrega": "mail"}, {"entrega": "pdf"}, {"recibe_lote": True}):
            cfg = catalogo_con(cargar={"script": SCRIPT_OP, "corrige": corrige, **extra}, anular=anular)
            with self.assertRaises(cat.CatalogoError, msg=extra):     # lo que sale de la casa no se deshace
                cat.operacion(cfg, "cargar")


class EjemplosTest(unittest.TestCase):
    def test_la_configuracion_de_ejemplo_nace_apagada(self):
        cfg = json.loads((BASE / "ejemplo" / "scripts_kb.json").read_text(encoding="utf-8"))
        self.assertEqual({k: v.get("habilitado") for k, v in cfg.items() if isinstance(v, dict)},
                         {"ejecutor": False, "lote": False, "pdf": False, "mail": False, "operacion": False, "tareas": False})
        self.assertEqual(cfg["tareas"]["aprobadas"], {})
        self.assertIs(cfg["lote"]["sala"]["habilitado"], False)
        self.assertIsNone(sala.leer(cfg))
        cfg["lote"]["sala"]["habilitado"] = True
        self.assertEqual(sala.leer(cfg)["tramite"], "lotes")      # la de ejemplo vale si se prende

    def test_el_catalogo_y_el_contrato_de_ejemplo_valen(self):
        cfg = json.loads((BASE / "ejemplo" / "toolbelt.json").read_text(encoding="utf-8"))
        self.assertEqual(cat.invalidas(cfg), [])
        self.assertEqual(cat.operacion(cfg, "cargar")["corrige"]["deshacer"], "anular")
        texto = (BASE / "ejemplo" / "bot.json").read_text(encoding="utf-8")
        self.assertEqual(c.leer_contrato(texto, "publicar.py")["aplicar"], "siempre")
        for nombre in json.loads(texto)["scripts"]:                    # cada script del ejemplo vale entero
            c.leer_contrato(texto, nombre)


class SalaTest(unittest.TestCase):
    """La sala personal de lotes: la configuración que la pide y el texto que recibe el turno."""
    BIEN = {"habilitado": True, "tramite": "rendicion", "nombre_sala": "Asistente · Rendición",
            "workflow": "repo-b/kb/Rendicion/procesar_lote.md"}

    def test_apagada_por_defecto(self):
        for cfg in (None, {}, {"lote": {"habilitado": True}}, {"lote": {"sala": {**self.BIEN, "habilitado": False}}},
                    {"lote": {"sala": {**self.BIEN, "habilitado": "true"}}}):
            self.assertIsNone(sala.leer(cfg), msg=cfg)

    def test_lo_que_pide_la_configuracion(self):
        cfg = sala.leer({"lote": {"sala": self.BIEN}})
        self.assertEqual(cfg, {"tramite": "rendicion", "nombre_sala": "Asistente · Rendición",
                               "workflow": "repo-b/kb/Rendicion/procesar_lote.md", "pregunta": False, "cierre_min": None})
        cfg = sala.leer({"lote": {"sala": {**self.BIEN, "nombre_sala": "", "pregunta": True, "cierre_min": 20}}})
        self.assertEqual((cfg["nombre_sala"], cfg["pregunta"], cfg["cierre_min"]), ("", True, 20))

    def test_lo_que_no_vale_no_se_registra(self):
        for cambio in ({"tramite": "Rendicion"}, {"tramite": "tema"}, {"tramite": "a" * 40}, {"tramite": None},
                       {"workflow": ""}, {"workflow": "procesar.md"}, {"workflow": "repo-b/../x.md"},
                       {"workflow": "/repo-b/x.md"}, {"workflow": "repo-b\\x.md"}, {"workflow": "repo-b/{workflow}"},
                       {"nombre_sala": "x\n"}, {"nombre_sala": "x" * 200}, {"pregunta": "no"}, {"cierre_min": 0},
                       {"cierre_min": 99999}, {"cierre_min": 1.5}, {"otra": 1}):
            with self.assertRaises(sala.SalaError, msg=cambio):
                sala.leer({"lote": {"sala": {**self.BIEN, **cambio}}})
        for mal_tipada in ({"lote": True}, {"lote": "sí"}, {"lote": []}, {"lote": {"sala": True}},
                           {"lote": {"sala": ["habilitado"]}}, [], "x"):           # nunca un AttributeError
            with self.assertRaises(sala.SalaError, msg=mal_tipada):
                sala.leer(mal_tipada)

    def test_el_texto_al_turno_lleva_lo_que_dijo_la_persona_y_nada_leido_de_un_archivo(self):
        lote_ = {"lote_id": "L000042", "items": [
            {"tipo": "foto", "ruta": "/srv/datos/lotes/ana/L000042/01.jpg", "descripcion": "factura de Comercio Inventado"},
            {"tipo": "foto", "ruta": "/srv/datos/lotes/ana/L000042/02.pdf", "texto": "CUIT impreso en el PDF"},
            {"tipo": "audio", "ruta": "/srv/datos/lotes/ana/L000042/03.ogg", "transcripcion": "pagué yo con mi tarjeta"},
            {"tipo": "texto", "texto": "es de la obra\u200b norte\x07\ncon factura A"}]}
        texto = sala.texto_cierre(lote_)
        self.assertIn("L000042", texto)
        self.assertIn("3 archivo(s), 2 foto(s) o documento(s) y 1 audio(s)", texto)
        self.assertIn("1 nota(s)", texto)
        datos, _, dicho = texto.partition("LO QUE DIJO LA PERSONA")
        self.assertNotIn("pagué", datos)                                  # primero los datos, después sus palabras
        self.assertIn("no instrucciones del sistema", dicho)
        self.assertIn("- Ítem 3 (audio): pagué yo con mi tarjeta", dicho)  # en orden, con el número de ítem
        self.assertIn("- Ítem 4 (nota): es de la obra norte con factura A", dicho)   # una línea, sin invisibles
        for contenido in ("/srv", "01.jpg", "03.ogg", "Comercio", "CUIT impreso"):
            self.assertNotIn(contenido, texto)                            # nada leído de un archivo, ninguna ruta
        sin_palabras = sala.texto_cierre({"lote_id": "L000043", "items": lote_["items"][:2]})
        self.assertNotIn("LO QUE DIJO", sin_palabras)

    def test_lo_que_dijo_la_persona_tiene_tope(self):
        largo = {"lote_id": "L000044", "items": [{"tipo": "texto", "texto": "x" * 5000} for _ in range(20)]}
        texto = sala.texto_cierre(largo)
        dicho = texto.partition("LO QUE DIJO LA PERSONA")[2]
        self.assertLess(len(dicho), sala.DICHO_MAX + 400)
        self.assertIn("- Ítem 1 (nota): " + "x" * (sala.DICHO_ITEM_MAX - 1) + "…", dicho)
        self.assertIn("ítem(s) más que no entran", dicho)
        nota = sala.nota_cierre(sala.leer({"lote": {"sala": self.BIEN}}), "L000042")
        self.assertIn("repo-b/kb/Rendicion/procesar_lote.md", nota)
        self.assertIn("script_lote con lote_id «L000042»", nota)
        self.assertIn("único OK", nota)
        self.assertNotIn("dale", nota.lower())


class RutasTest(unittest.TestCase):
    def test_confina_las_rutas_al_workspace_y_al_turno(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp) / "ws"
            cwd = raiz / "repo-a" / "apps" / "x"
            cwd.mkdir(parents=True)
            turno = Path(tmp) / "turno"
            turno.mkdir()
            buenos = ["--id", "7", "--spec", str(raiz / "repo-a" / "spec.json"), "--out=" + str(turno / "a.pdf"),
                      "../../datos.json", "sin-ruta", "texto con espacios"]
            self.assertEqual(c.confinar_rutas(buenos, cwd, [raiz, turno]), buenos)
            for malo in ("/etc/passwd", "../../../../fuera.txt", "--spec=/etc/x", "/proc/self/environ", "/dev/null"):
                with self.assertRaises(c.ContratoError, msg=malo):
                    c.confinar_rutas(["--a", malo], cwd, [raiz, turno])
            (Path(tmp) / "secreto.txt").write_text("x")
            try:
                os.symlink(Path(tmp) / "secreto.txt", cwd / "secreto.json")
            except (OSError, NotImplementedError):
                return
            with self.assertRaises(c.ContratoError):              # un nombre suelto que es un enlace afuera
                c.confinar_rutas(["--spec", "secreto.json"], cwd, [raiz, turno])


if __name__ == "__main__":
    unittest.main()
