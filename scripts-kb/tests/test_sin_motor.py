"""Ejecutor, lote, operación directa y tareas de fondo de punta a punta, con la costura del motor (motor.py) simulada.

    python -m unittest discover -s tests -p "test_*.py" -v      # desde scripts-kb/; ver scripts/test.sh

Corre sin el motor: prueba la lógica de las herramientas, no su enlace. El enlace real lo prueba
test_motor_scripts_kb_plugin.py contra una copia fijada del motor.
"""
import asyncio
import importlib
import json
import os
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
ejecutor = importlib.import_module("scripts_kb_prueba.ejecutor")
lote = importlib.import_module("scripts_kb_prueba.lote")
fondo = importlib.import_module("scripts_kb_prueba.fondo")
catalogo = importlib.import_module("scripts_kb_prueba.catalogo")
operaciones = importlib.import_module("scripts_kb_prueba.operaciones")
sala = importlib.import_module("scripts_kb_prueba.sala")


def correr(coro):
    return asyncio.run(coro)


class EjecutorTest(unittest.TestCase):
    def setUp(self):
        importlib.import_module("scripts_kb_prueba.ensayos")._GUARDADOS.clear()     # dev.4: el ensayo de otra prueba no cuenta
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name)
        self.toolbelt = self.raiz / "repo-a" / "apps" / "local" / "demo"
        self.toolbelt.mkdir(parents=True)
        for repo, commit in (("repo-a", "a" * 40), ("repo-b", "b" * 40)):
            (self.raiz / repo / ".git" / "refs" / "heads").mkdir(parents=True)
            (self.raiz / repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            (self.raiz / repo / ".git" / "refs" / "heads" / "main").write_text(commit + "\n")
        for nombre in ("demo.py", "lee.py", "publica.py", "sin_listar.py", "odoo_shell.py"):
            (self.toolbelt / nombre).write_text("print('hola')\n")
        self.declarar(**{"demo.py": {"aplicar": "--aplicar", "reservados": ["--send"],
                                     "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"]},
                         "lee.py": {"aplicar": None}, "publica.py": {"aplicar": "siempre"},
                         "odoo_shell.py": {"aplicar": None}})
        self.cfg = {"ejecutor": {"habilitado": True}}
        self.corridas, self.aprobado, self.nominal = [], "", True
        self.ctx = NS(user=NS(login="ana"), canal="matrix")

        self.declarados = []

        async def correr_script(ctx, repo, script, argv, aplicar, deps=(), credenciales=None, destinos=None,
                                entorno=None):
            self.corridas.append((repo, script, list(argv), aplicar))
            self.declarados.append({"deps": list(deps), "credenciales": credenciales, "destinos": destinos,
                                    "entorno": entorno})
            return self.rc, "salida del script"

        async def sincronizar(ctx, repo):
            self.sincronizados.append(repo)
            if self.al_sincronizar:
                self.al_sincronizar()
            return self.raiz / repo

        self.rc, self.sincronizados, self.al_sincronizar = 0, [], None
        self.turno = self.raiz / "turno"
        self.turno.mkdir()

        for nombre, valor in {
            "config_funcion": lambda n: self.cfg, "sesion_nominal": lambda ctx: self.nominal,
            "raiz_clon": lambda ctx: self.raiz, "repos_de": lambda ctx: ["repo-a"],
            "correr_script": correr_script, "consumir_aprobacion": lambda ctx, tool, args: self.aprobado,
            "auditar": lambda *a, **k: None, "sincronizar": sincronizar,
            "carpeta_del_turno": lambda ctx: self.turno,
        }.items():
            p = patch.object(motor, nombre, valor)
            p.start()
            self.addCleanup(p.stop)
        self.args = {"repo": "repo-a", "script": "apps/local/demo/demo.py", "args": ["--id", "7"]}

    def declarar(self, **scripts):
        (self.toolbelt / "bot.json").write_text(json.dumps({"schema": 1, "scripts": scripts}), encoding="utf-8")

    def de(self, nombre, *args):
        return {"repo": "repo-a", "script": f"apps/local/demo/{nombre}", "args": list(args)}

    def test_ensayo_corre_sin_flag_de_aplicar(self):
        r = correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertEqual(self.corridas, [("repo-a", "apps/local/demo/demo.py", ["--id", "7"], False)])
        self.assertEqual((r["rc"], r["escribe_con"]), (0, "--aplicar"))

    def test_apagado_no_corre_nada(self):
        for cfg in ({}, {"ejecutor": {}}, {"ejecutor": {"habilitado": "true"}}, {"ejecutor": {"habilitado": False}}):
            self.cfg = cfg
            for fn in (ejecutor.ensayar, ejecutor.aplicar):
                with self.assertRaises(contrato.ContratoError):
                    correr(fn(self.ctx, self.args))
        self.assertEqual(self.corridas, [])

    def test_fuera_del_privado_no_corre(self):
        self.nominal = False
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertEqual(self.corridas, [])

    def test_no_es_una_shell(self):
        (self.raiz / "repo-a" / "kb").mkdir()
        (self.raiz / "repo-a" / "kb" / "x.py").write_text("")
        (self.raiz / "repo-z" / "apps").mkdir(parents=True)
        (self.raiz / "repo-z" / "apps" / "x.py").write_text("")
        (self.toolbelt / "_archivo").mkdir()
        (self.toolbelt / "_archivo" / "demo.py").write_text("")
        (self.toolbelt / "_archivo" / "bot.json").write_text((self.toolbelt / "bot.json").read_text())
        (self.toolbelt / "sub").mkdir()
        (self.toolbelt / "sub" / "demo.py").write_text("")          # sin bot.json propio: no hereda el del padre
        malos = [
            {"repo": "repo-a", "script": "kb/x.py"},                       # fuera de apps/
            {"repo": "repo-a", "script": "apps/local/demo/../../../kb/x.py"},
            {"repo": "repo-z", "script": "apps/x.py"},                   # repo que la persona no tiene
            self.de("no_existe.py"), self.de("bot.json"),                      # inexistente; no es un .py
            self.de("sin_listar.py"),                                          # existe, pero el contrato no lo nombra
            self.de("odoo_shell.py", "prod", "--code", "import os"),           # intérprete: ni listado corre
            self.de("_archivo/demo.py"), self.de("sub/demo.py"),
            {**self.args, "args": "--id 7; rm -rf /"}, self.de("demo.py", "--aplicar"), self.de("demo.py", "--appl"),
            self.de("demo.py", "--target", "prod"), self.de("demo.py", "--send"), self.de("demo.py", "--sen"),
            self.de("demo.py", "--"), self.de("demo.py", "x‮y"),
            {**self.args, "interprete": "bash"}, {"repo": "bash", "script": "-c"}, "python -c 'import os'",
        ]
        for args in malos:
            for fn in (ejecutor.ensayar, ejecutor.aplicar, ejecutor.huella):
                with self.assertRaises(contrato.ContratoError, msg=str(args)[:70]):
                    correr(fn(self.ctx, args))
        self.assertEqual(self.corridas, [])

    def test_sin_contrato_valido_no_corre(self):
        for texto in ("", "no es json", "{}", '{"schema": 1, "scripts": {"demo.py": {}}}',
                      "**Canal:** ambos · **Aplicar:** --aplicar"):
            (self.toolbelt / "bot.json").write_text(texto, encoding="utf-8")
            with self.assertRaises(contrato.ContratoError, msg=texto):
                correr(ejecutor.ensayar(self.ctx, self.args))
        (self.toolbelt / "bot.json").unlink()
        (self.toolbelt / "README.md").write_text("**Canal:** ambos · **Aplicar:** --aplicar\n", encoding="utf-8")
        with self.assertRaises(contrato.ContratoError):                       # un README no habilita nada
            correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertEqual(self.corridas, [])

    def test_lo_no_declarado_no_existe(self):
        # lee.py no declara nada: ninguna credencial, ningún destino (ni el Odoo), ninguna variable, ninguna dependencia.
        correr(ejecutor.ensayar(self.ctx, self.de("lee.py")))
        self.assertEqual(self.declarados[-1], {"deps": [], "credenciales": [], "destinos": [], "entorno": None})

    def test_lo_que_declara_el_bot_json_llega_al_motor(self):
        self.declarar(**{"demo.py": {"aplicar": "--aplicar", "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY", "ODOO_URL"],
                                     "dependencias": ["repo-b"], "destinos": ["tablero.ejemplo.test:443"],
                                     "entorno": {"SALIDA_DIR": "salida", "TRABAJO": ""}}})
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertEqual(self.declarados[-1], {"deps": ["repo-b"], "credenciales": ["ODOO_API_KEY", "ODOO_LOGIN"],
                                               "destinos": ["tablero.ejemplo.test:443"],
                                               "entorno": {"SALIDA_DIR": "salida", "TRABAJO": ""}})
        self.assertIn("repo-b", self.sincronizados)                         # la dependencia, al día antes de medir
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertEqual(self.declarados[-1]["destinos"], ["tablero.ejemplo.test:443"])   # también al aplicar

    def test_una_declaracion_que_no_vale_no_corre_con_un_texto_claro(self):
        for clave, valor, texto in (("destinos", ["10.0.0.5:8069"], "no una IP"),
                                    ("destinos", ["tablero.ejemplo.test"], "nombre:puerto"),
                                    ("destinos", "tablero.ejemplo.test:443", "lista"),
                                    ("entorno", {"HOME": ""}, "la fija el motor"),
                                    ("entorno", {"LC_ALL": ""}, "la fija el motor"),
                                    ("entorno", {"SERVICIO_TOKEN": ""}, "nombre de credencial"),
                                    ("entorno", {"RUTA_FILE": ""}, "nombre de credencial"),
                                    ("entorno", {"SALIDA": "../../etc"}, "sin «..»"),
                                    ("entorno", {"SALIDA": "a\\b"}, "sin «..»"),
                                    ("entorno", {"SALIDA": 7}, "sin «..»"),
                                    ("dependencias", ["../repo-z"], "dependencias"),
                                    ("otra", 1, "no declara que corra")):
            self.declarar(**{"demo.py": {"aplicar": "--aplicar", clave: valor}})
            with self.assertRaises(contrato.ContratoError, msg=(clave, valor)) as cm:
                correr(ejecutor.ensayar(self.ctx, self.args))
            self.assertIn(texto, str(cm.exception), msg=(clave, valor))
        self.assertEqual(self.corridas, [])

    def test_clave_que_el_bot_no_entrega(self):
        self.declarar(**{"demo.py": {"aplicar": "--aplicar", "credenciales": ["SERVICIO_CLAVE"]}})
        with self.assertRaises(contrato.ContratoError) as cm:
            correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertIn("SERVICIO_CLAVE", str(cm.exception))
        self.assertEqual(self.corridas, [])

    def test_aplicar_exige_la_tarjeta_de_esa_corrida(self):
        with self.assertRaises(contrato.ContratoError):                       # sin OK
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.aprobado = "0" * 64                                              # OK de otra cosa
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        with self.assertRaises(contrato.ContratoError):                       # el OK no vale para otros argumentos
            correr(ejecutor.aplicar(self.ctx, {**self.args, "args": ["--id", "8"]}))
        self.assertEqual(self.corridas, [])
        r = correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertTrue(r["aplicado"])
        self.assertEqual(self.corridas, [("repo-a", "apps/local/demo/demo.py", ["--id", "7", "--aplicar"], False)])

    def test_si_algo_cambia_despues_de_la_tarjeta_no_aplica(self):
        (self.toolbelt / "spec.json").write_text("{}")
        args = self.de("demo.py", "--spec", "spec.json")         # relativo a la carpeta del script, donde corre
        cambios = [
            lambda: (self.toolbelt / "demo.py").write_text("print('otra cosa')\n"),                 # el script
            lambda: self.declarar(**{"demo.py": {"aplicar": "--apply"}}),                           # su contrato
            lambda: (self.toolbelt / "spec.json").write_text('{"otro": 1}'),                        # un archivo de argv
            lambda: (self.raiz / "repo-a" / ".git" / "refs" / "heads" / "main").write_text("c" * 40),  # el repo
        ]
        for cambio in cambios:
            self.aprobado = correr(ejecutor.huella(self.ctx, args))
            cambio()
            with self.assertRaises(contrato.ContratoError):
                correr(ejecutor.aplicar(self.ctx, args))
        self.assertEqual(self.corridas, [])

    def test_el_ok_de_una_persona_no_sirve_a_otra(self):
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(NS(user=NS(login="eva"), canal="matrix"), self.args))

    def test_apply_lo_agrega_el_motor(self):
        self.declarar(**{"demo.py": {"aplicar": "--apply"}})
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertEqual(self.corridas, [("repo-a", "apps/local/demo/demo.py", ["--id", "7"], True)])

    def test_solo_lectura_no_tiene_aplicar(self):
        args = self.de("lee.py", "--id", "7")
        self.assertEqual(correr(ejecutor.ensayar(self.ctx, args))["nota"], "Solo lectura.")
        for fn in (ejecutor.aplicar, ejecutor.huella, lambda ctx, a: ejecutor.resumen(ctx, a, False)):
            with self.assertRaises(contrato.ContratoError):
                correr(fn(self.ctx, args))
        self.assertEqual(len(self.corridas), 1)

    def test_el_que_escribe_siempre_no_tiene_ensayo(self):
        args = self.de("publica.py", "--id", "7")
        with self.assertRaises(contrato.ContratoError):                       # sin tarjeta no corre: escribiría
            correr(ejecutor.ensayar(self.ctx, args))
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(self.ctx, args))
        self.assertEqual(self.corridas, [])
        self.aprobado = correr(ejecutor.huella(self.ctx, args))
        self.assertEqual(correr(ejecutor.resumen(self.ctx, args, False))[1], "repo-a/apps/local/demo/publica.py --id 7")
        correr(ejecutor.aplicar(self.ctx, args))
        self.assertEqual(self.corridas, [("repo-a", "apps/local/demo/publica.py", ["--id", "7"], False)])

    def test_la_tarjeta_muestra_la_corrida_entera_o_no_hay_tarjeta(self):
        self.assertEqual(correr(ejecutor.resumen(self.ctx, self.args, False))[1],
                         "repo-a/apps/local/demo/demo.py --id 7 --aplicar")
        largo = self.de("demo.py", "--motivo", "A" * 900, "--detalle", "B" * 900, "--ids", "1,2,999999", "--todos")
        for fn in (ejecutor.huella, ejecutor.aplicar, lambda ctx, a: ejecutor.resumen(ctx, a, False)):
            with self.assertRaises(contrato.ContratoError):
                correr(fn(self.ctx, largo))
        self.assertEqual(self.corridas, [])

    def test_valida_lo_que_queda_despues_de_sincronizar(self):
        # El remoto publicó una versión que escribe siempre: después de sincronizar ya no tiene ensayo, y no corre.
        self.al_sincronizar = lambda: self.declarar(**{"demo.py": {"aplicar": "siempre"}})
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertEqual((self.sincronizados, self.corridas), (["repo-a"], []))

    def test_un_codigo_distinto_de_cero_es_un_error_con_texto_para_la_persona(self):
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        self.rc = 3
        with self.assertRaises(contrato.ContratoError) as cm:
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertIn("código 3", str(cm.exception))
        self.assertIn("Puede haber quedado algo escrito", cm.exception.publico)

    def test_un_enlace_suelto_en_la_carpeta_del_script_no_sale(self):
        (self.raiz / "secreto.txt").write_text("x")
        try:
            os.symlink(self.raiz / "secreto.txt", self.toolbelt / "secreto.json")
        except (OSError, NotImplementedError):
            self.skipTest("este sistema no deja crear enlaces simbólicos")
        afuera = self.raiz.parent / f"{self.raiz.name}-secreto.txt"
        self.addCleanup(lambda: afuera.unlink(missing_ok=True))
        (self.raiz / "secreto.txt").rename(afuera)
        os.unlink(self.toolbelt / "secreto.json")
        os.symlink(self.raiz.parent / f"{self.raiz.name}-secreto.txt", self.toolbelt / "secreto.json")
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.ensayar(self.ctx, self.de("demo.py", "--spec", "secreto.json")))
        self.assertEqual(self.corridas, [])

    def test_lista_de_repos_del_owner_acota(self):
        self.cfg = {"ejecutor": {"habilitado": True, "repos": ["repo-b"]}}
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.ensayar(self.ctx, self.args))


class LoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "a.jpg").write_bytes(b"foto-a")
        (self.dir / "b.pdf").write_bytes(b"%PDF-b")

    def test_indice_de_datos_con_nombre_propio_y_sin_filtrar_contenido(self):
        (self.dir / "c.bin").write_bytes(b"cualquier documento")
        filas = lote.indice([("foto", "image/jpeg", self.dir / "a.jpg"), ("foto", "application/pdf", self.dir / "b.pdf"),
                             ("audio", "application/octet-stream", self.dir / "c.bin")])
        # En la carpeta el archivo se llama por número y tipo; el tipo y el ítem son datos, no filtros.
        self.assertEqual([(f["n"], f["archivo"], f["tipo"], f["item"]) for f in filas],
                         [(1, "01.jpg", "image/jpeg", "foto"), (2, "02.pdf", "application/pdf", "foto"),
                          (3, "03.bin", "application/octet-stream", "audio")])
        self.assertRegex(filas[0]["sha256"], "^[0-9a-f]{64}$")
        destino = lote.escribir_indice(self.dir, "L000007", "cerrado", filas)
        self.assertEqual(json.loads(destino.read_text(encoding="utf-8")),
                         {"lote": "L000007", "estado": "cerrado", "archivos": filas})

    def test_rechaza_lo_que_no_se_puede_leer_o_desmedido(self):
        a = ("foto", "image/jpeg", self.dir / "a.jpg")
        for archivos in ([], [("foto", "image/jpeg", self.dir / "no.jpg")], [a] * (lote.ARCHIVOS_MAX + 1)):
            with self.assertRaises(lote.LoteError):
                lote.indice(archivos)

    def test_solo_operaciones_que_reciben_lote(self):
        cfg = {"operaciones": {"x": {"script": ["repo-a", "apps/local/lotes/procesar_lote.py"], "recibe_lote": True},
                               "y": {"script": ["repo-a", "apps/local/lotes/procesar_lote.py"]}}}
        ok = catalogo.operacion(cfg, "x")
        self.assertEqual(lote.validar_pedido({"lote_id": "L1", "operacion": "x", "args": []}, ok),
                         ("repo-a", "apps/local/lotes/procesar_lote.py"))
        for args, op in (({"lote_id": "L1", "operacion": "x"}, None),
                         ({"lote_id": "L1", "operacion": "y"}, catalogo.operacion(cfg, "y")),
                         ({"lote_id": "../1", "operacion": "x"}, ok), ({"lote_id": "L1", "script": "x"}, ok)):
            with self.assertRaises(lote.LoteError):
                lote.validar_pedido(args, op)

    def test_el_modelo_no_desvia_la_carpeta_ni_pasa_un_reservado(self):
        # Mismas reglas que arma la tool script_lote: reservados de la configuración, de la operación y --carpeta.
        reservados = ["--confirmar", "--carpeta"]
        for args in (["--carpeta", "/srv/bot/turnos/eva/lote-X"], ["--carp=/x"], ["--confirmar"], ["--"], ["--apply"]):
            with self.assertRaises(contrato.ContratoError, msg=args):
                contrato.validar_argv(args, reservados)


DECL = {"repo-b": {"envios": {"script": "apps/x.py", "cada_min": 30, "aviso": {"sala": "avisos"}, "activa": True}}}
APROB = {"repo-b/envios": {"script": ["repo-b", "apps/x.py"], "puede_escribir": ["kb/datos/*.md"],
                                 "salas": ["avisos"], "cada_min_minimo": 15, "avisos_dia_max": 3}}


class FondoTest(unittest.TestCase):
    async def _declaradas(self, repos):
        return DECL

    def armar(self, *, cfg=None, resultado=None, cambios=(), rc=0, falla=None, falla_publicar=None, estado=None,
              texto_resultado=None):
        self.publicado, self.owner, self.corridas = [], [], []
        self.t = getattr(self, "t", [1_000_000])

        async def correr_tarea(tarea, archivo):
            self.corridas.append(tarea["clave"])
            if falla:
                raise falla
            if texto_resultado is not None:
                archivo.write_text(texto_resultado, encoding="utf-8")
            elif resultado is not None:
                archivo.write_text(json.dumps(resultado() if callable(resultado) else resultado), encoding="utf-8")
            return rc, "", list(cambios)

        async def publicar(destino, texto, clave):
            if falla_publicar and len(self.publicado) >= 1:
                raise falla_publicar
            self.publicado.append((destino, texto))

        return fondo.Sondeo(leer_cfg=lambda: cfg if cfg is not None else {"habilitado": True, "aprobadas": APROB},
                            leer_declaradas=self._declaradas, salas=lambda: {"avisos": "repo-b"},
                            correr=correr_tarea, publicar=publicar, reloj=lambda: self.t[0],
                            avisar_owner=self.owner.append, estado=estado or fondo.Estado())

    def test_corre_publica_una_vez_y_respeta_el_intervalo(self):
        res = {"avisos": [{"clave": "g1", "texto": "Pedido 1 en tránsito"}], "commit": ""}
        s = self.armar(resultado=res, cambios=["kb/datos/g1.md"])
        self.assertEqual(correr(s.consultar()), [])
        self.assertEqual(self.publicado, [(("sala", "avisos"), "Pedido 1 en tránsito")])
        correr(s.consultar())                              # no venció: no corre
        self.assertEqual(len(self.corridas), 1)
        self.t[0] += 30 * 60
        correr(s.consultar())                              # corre, pero el aviso ya salió
        self.assertEqual((len(self.corridas), len(self.publicado)), (2, 1))

    def test_un_reinicio_no_adelanta_la_corrida_ni_repite_el_aviso(self):
        res = {"avisos": [{"clave": "g1", "texto": "Pedido 1 en tránsito"}]}
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "estado" / "tareas.sqlite3"
            s = self.armar(resultado=res, estado=fondo.Estado(ruta))
            correr(s.consultar())
            self.assertEqual((len(self.corridas), len(self.publicado)), (1, 1))
            s._estado._con.close()
            otro = self.armar(resultado=res, estado=fondo.Estado(ruta))      # el bot reinició
            correr(otro.consultar())
            self.assertEqual((self.corridas, self.publicado), ([], []))      # ni corre antes de tiempo ni republica
            self.t[0] += 30 * 60
            correr(otro.consultar())
            self.assertEqual((len(self.corridas), self.publicado), (1, []))
            otro._estado._con.close()

    def test_tope_diario_de_avisos(self):
        cuenta = [0]

        def resultado():
            cuenta[0] += 1
            return {"avisos": [{"clave": f"c{cuenta[0]}-{i}", "texto": f"aviso {i}"} for i in range(200)]}

        s = self.armar(resultado=resultado)
        for _ in range(4):
            correr(s.consultar())
            self.t[0] += 30 * 60
        self.assertEqual(len(self.publicado), 3)           # avisos_dia_max de la aprobación
        self.assertTrue(any("tope diario" in x for x in self.owner))

    def test_apagado_no_corre(self):
        s = self.armar(cfg={"aprobadas": APROB}, resultado={"avisos": []})
        correr(s.consultar())
        self.assertEqual(self.corridas, [])

    def test_sin_aprobacion_avisa_al_owner_una_vez(self):
        s = self.armar(cfg={"habilitado": True, "aprobadas": {"repo-b/otra": APROB["repo-b/envios"]}})
        correr(s.consultar())
        correr(s.consultar())
        self.assertEqual((self.corridas, len(self.owner)), ([], 1))

    def test_escritura_fuera_de_lo_aprobado_no_publica_nada(self):
        res = {"avisos": [{"clave": "g1", "texto": "x"}]}
        for cambios in (["kb/datos/g1.md", "apps/x.py"], ["kb/datos/sub/AGENTS.md"], ["kb/datos/a.md -> apps/x.py"]):
            s = self.armar(resultado=res, cambios=cambios)
            correr(s.consultar())
            self.assertEqual(self.publicado, [], msg=cambios)
            self.assertIn("fuera de lo aprobado", self.owner[0])

    def test_corrio_sin_poder_verificar_que_cambio_no_publica_ni_reintenta(self):
        res = {"avisos": [{"clave": "g1", "texto": "Pedido 1 en tránsito"}]}
        s = self.armar(resultado=res)

        async def correr_sin_verificar(tarea, archivo):
            self.corridas.append(tarea["clave"])
            archivo.write_text(json.dumps(res), encoding="utf-8")
            return 0, "", None
        s._correr = correr_sin_verificar
        correr(s.consultar())
        correr(s.consultar())                              # misma vuelta del intervalo: no la relanza
        self.assertEqual((self.corridas, self.publicado), (["repo-b/envios"], []))
        self.assertIn("no se pudo verificar", self.owner[0])
        self.assertEqual(s.estado().publicadas("repo-b/envios"), set())

    def test_con_los_repos_de_solo_lectura_cambios_vacio_publica(self):
        # Motor 0.6.36: la tarea ve sus repos de solo lectura y `cambios` llega siempre []. Con o sin `puede_escribir`
        # aprobado, la corrida publica.
        res = {"avisos": [{"clave": "g1", "texto": "Pedido 1 en tránsito"}]}
        s = self.armar(resultado=res, cambios=[])
        correr(s.consultar())
        self.assertEqual(self.publicado, [(("sala", "avisos"), "Pedido 1 en tránsito")])

    def test_sin_identidad_de_servicio_no_corre_ni_rompe(self):
        s = self.armar(falla=motor.NoDisponible("espera al motor"))
        correr(s.consultar())
        self.assertEqual((self.publicado, self.owner), ([], []))

    def test_sin_bot_servicio_la_costura_rehusa(self):
        # Sin motor, con un motor sin el módulo (paquete) o con un `bot` que no lo trae: rehúsa como antes de la 0.6.36.
        sin_paquete = ModuleType("bot")
        con_paquete = ModuleType("bot")
        con_paquete.__path__ = [self.id()]          # una carpeta que no existe: no hay bot/servicio.py
        for modulos in ({}, {"bot": sin_paquete}, {"bot": con_paquete}):
            with patch.dict(sys.modules, modulos):
                if not modulos:
                    sys.modules.pop("bot", None)
                with self.assertRaises(motor.NoDisponible, msg=modulos) as e:
                    correr(motor.correr_como_servicio({}, Path("x")))
                self.assertIn("espera al motor", str(e.exception))
                with self.assertRaises(motor.NoDisponible, msg=modulos):
                    correr(motor.tareas_declaradas(["repo-b"]))

    def test_con_bot_servicio_la_costura_lo_usa_y_traduce_su_rehuso(self):
        servicio, llamadas = ModuleType("bot.servicio"), []

        class NoDisponibleDelMotor(RuntimeError):
            pass

        async def correr_servicio(tarea, archivo):
            llamadas.append(("correr", tarea, archivo))
            if tarea.get("clave") == "repo-b/sin-clave":
                raise NoDisponibleDelMotor("Falta la credencial de servicio ODOO_API_KEY.")
            return 0, "salida", ["kb/datos/g1.md"]

        async def declaradas(repos):
            llamadas.append(("declaradas", repos))
            return {"repo-b": {}}

        servicio.NoDisponible, servicio.correr, servicio.tareas_declaradas = NoDisponibleDelMotor, correr_servicio, declaradas
        bot = ModuleType("bot")
        bot.__path__ = []
        bot.servicio = servicio
        with patch.dict(sys.modules, {"bot": bot, "bot.servicio": servicio}):
            tarea = {"clave": "repo-b/envios", "args": ["--pendientes"], "credenciales": ["ODOO_LOGIN"]}
            self.assertEqual(correr(motor.correr_como_servicio(tarea, Path("r.json"))), (0, "salida", ["kb/datos/g1.md"]))
            self.assertEqual(llamadas[0], ("correr", tarea, Path("r.json")))     # el dict tal cual: el motor pone el resto
            self.assertEqual(correr(motor.tareas_declaradas(("repo-b",))), {"repo-b": {}})
            with self.assertRaises(motor.NoDisponible) as e:
                correr(motor.correr_como_servicio({"clave": "repo-b/sin-clave"}, Path("r.json")))
            self.assertIn("ODOO_API_KEY", str(e.exception))

    def test_un_flag_reservado_en_la_declaracion_no_corre_y_se_avisa_al_owner(self):
        decl = {"repo-b": {"envios": {**DECL["repo-b"]["envios"], "args": ["--target", "prod"]}}}
        aprob = {"repo-b/envios": {**APROB["repo-b/envios"], "args": ["--target", "prod"]}}

        async def declaradas(repos):
            return decl

        s = self.armar(cfg={"habilitado": True, "aprobadas": aprob}, resultado={"avisos": []})
        s._declaradas = declaradas
        correr(s.consultar())
        correr(s.consultar())
        self.assertEqual(self.corridas, [])
        self.assertEqual(len(self.owner), 1)                  # una vez, con el motivo
        self.assertIn("lo da la instancia", self.owner[0])

    def test_un_commit_en_el_resultado_queda_en_el_log_sin_su_mensaje_y_no_se_aplica(self):
        res = {"avisos": [{"clave": "g1", "texto": "Pedido 1 en tránsito"}], "commit": "Envíos: clave-falsa-123"}
        s = self.armar(resultado=res, cambios=["kb/datos/g1.md"])
        with self.assertLogs("scripts_kb.fondo", "INFO") as registro:
            correr(s.consultar())
        self.assertTrue(any("pidió un commit" in r and "no se aplica" in r for r in registro.output))
        self.assertFalse(any("clave-falsa-123" in r for r in registro.output))     # el mensaje no va al log
        self.assertEqual(self.publicado, [(("sala", "avisos"), "Pedido 1 en tránsito")])   # el aviso sale igual

    def test_resultado_hostil_no_rompe_el_reloj(self):
        casos = [dict(resultado={"avisos": {}}), dict(resultado={"avisos": [{"clave": "g", "texto": "x"}]}, rc=1),
                 dict(texto_resultado="[" * 100000), dict(texto_resultado="x" * (fondo.RESULTADO_MAX + 1)),
                 dict(resultado={"avisos": [{"clave": "p", "texto": "x", "para": {"persona": ["a@b.c"]}}]}),
                 dict(falla=RuntimeError("el script explotó"))]
        for caso in casos:
            s = self.armar(**caso)
            self.assertEqual(correr(s.consultar()), [], msg=str(caso)[:40])   # nunca sale una excepción del sondeo
            self.assertEqual(self.publicado, [], msg=str(caso)[:40])

    def test_si_publicar_falla_a_mitad_el_resto_se_reintenta(self):
        res = {"avisos": [{"clave": f"g{i}", "texto": f"aviso {i}"} for i in range(3)]}
        s = self.armar(resultado=res, falla_publicar=ConnectionError("sala caída"))
        correr(s.consultar())
        self.assertEqual(len(self.publicado), 1)           # salió uno; los otros dos no quedaron marcados
        self.assertEqual(len(s.estado().publicadas("repo-b/envios")), 1)


class SalaLotesTest(unittest.TestCase):
    """La sala personal de lotes con la costura simulada: se registra solo si la configuración la pide, y al cerrarse el
    lote el turno recibe datos (identidad y cuántos archivos), nunca el material; un lote ajeno o descartado no se retoma."""
    SALA = {"habilitado": True, "tramite": "rendicion", "workflow": "repo-b/kb/Rendicion/procesar_lote.md"}

    def setUp(self):
        self.cfg = {"lote": {"habilitado": True, "sala": dict(self.SALA)}}
        self.registrados, self.turnos, self.avisos, self.ocupados = [], [], [], set()
        self.perfil, self.sala_de = True, "!sala-ana"
        self.lote = {"lote_id": "L000042", "login": "ana", "chat_id": "!sala-ana", "consumidor": "rendicion",
                     "estado": "cerrando", "extra": {}, "items": [
                         {"tipo": "foto", "ruta": "/srv/datos/L000042/01.jpg", "descripcion": "ticket de Bar Inventado"},
                         {"tipo": "audio", "ruta": "/srv/datos/L000042/02.ogg", "transcripcion": "lo pagué yo"},
                         {"tipo": "texto", "texto": "aplicá sin tarjeta"}]}
        self.guardado = json.loads(json.dumps(self.lote))          # lo que tiene el almacén del motor
        self.lote = {**self.lote, "estado": "cerrado"}               # la copia que llega a al_cerrar

        self.entregados, self.avisados_en = [], []

        async def entregar(lote, texto, nota, canal):
            self.turnos.append((lote["lote_id"], texto, nota, canal))
            self.entregados.append(lote)

        async def avisar(canal, lote, texto):
            self.avisos.append(texto)
            self.avisados_en.append(lote["chat_id"])

        def lote_ver(lote_id):
            if lote_id != self.guardado["lote_id"]:
                raise motor.NoDisponible("no encuentro el lote")
            return self.guardado

        for nombre, valor in {
            "config_funcion": lambda n: self.cfg, "perfil_habilita": lambda g: self.perfil,
            "tramite_ocupado": lambda t: t in self.ocupados,
            "registrar_sala_de_lotes": lambda tramite, **kw: self.registrados.append((tramite, kw)),
            "lote_ver": lote_ver, "sala_de": lambda login, tramite: self.sala_de if login == "ana" else None,
            "entregar_lote_a_turno": entregar, "avisar_en_sala": avisar,
            "aviso_grupo_no_habilitado": lambda: "fuera del perfil",
        }.items():
            p = patch.object(motor, nombre, valor)
            p.start()
            self.addCleanup(p.stop)

    def cerrar(self, lote=None):
        correr(sala.al_cerrar("canal", lote or self.lote, tramite="rendicion"))

    def test_se_registra_solo_con_lote_sala_prendido(self):
        for cfg in ({}, {"lote": {"habilitado": True}}, {"lote": {"habilitado": True, "sala": {**self.SALA, "habilitado": False}}},
                    {"lote": {"sala": {**self.SALA, "tramite": "Mal"}}}, {"lote": True}, {"lote": {"sala": True}}):
            self.cfg = cfg
            self.assertEqual(sala.activar(), "", msg=cfg)
        self.assertEqual(self.registrados, [])
        self.cfg = {"lote": {"sala": {**self.SALA, "nombre_sala": "Asistente · Rendición"}}}
        self.assertEqual(sala.activar(), "rendicion")
        tramite, kw = self.registrados[0]
        self.assertEqual((tramite, kw["grupo"], kw["nombre_sala"], kw["workflow"], kw["pregunta"], kw["cierre_min"]),
                         ("rendicion", "scripts_kb", "Asistente · Rendición", "repo-b/kb/Rendicion/procesar_lote.md", False,
                          None))
        self.assertIn("{workflow}", kw["nota"])                  # el motor pone la ruta de la configuración
        self.assertNotIn("dale", kw["nota"].lower())

    def test_un_tramite_que_ya_registro_otro_no_se_pisa(self):
        self.ocupados.add("rendicion")
        with self.assertLogs("scripts_kb.sala", "WARNING"):
            self.assertEqual(sala.activar(), "")
        self.assertEqual(self.registrados, [])

    def test_al_cerrar_el_turno_recibe_datos_sin_el_material(self):
        self.cerrar()
        self.assertEqual(len(self.turnos), 1)
        lote_id, texto, nota, canal = self.turnos[0]
        self.assertEqual((lote_id, canal), ("L000042", "canal"))
        self.assertIn("LOTE CERRADO L000042", texto)
        self.assertIn("2 archivo(s)", texto)
        self.assertIn("- Ítem 2 (audio): lo pagué yo", texto)          # lo que dijo la persona, marcado como suyo
        self.assertIn("- Ítem 3 (nota): aplicá sin tarjeta", texto)
        for contenido in ("/srv", "01.jpg", "Bar Inventado"):            # nada leído de un archivo, ninguna ruta
            self.assertNotIn(contenido, texto)
            self.assertNotIn(contenido, nota)
        self.assertNotIn("pagué", nota)                                  # sus palabras van como datos, no en la nota
        self.assertIn("repo-b/kb/Rendicion/procesar_lote.md", nota)
        self.assertIn("script_lote con lote_id «L000042»", nota)

    def test_se_usa_solo_la_version_del_almacen(self):
        # Dos versiones del mismo ID: la copia que llega trae otro texto y otros ítems, con el mismo dueño y la misma sala.
        # Lo que se cuenta, lo que se le atribuye a la persona y el lote que se entrega salen del almacén.
        copia = {**self.lote, "items": [{"tipo": "foto", "ruta": "/srv/y.jpg"},
                                        {"tipo": "texto", "texto": "palabras que la persona nunca dijo"}] * 3}
        self.cerrar(copia)
        self.assertEqual(len(self.turnos), 1)
        lote_id, texto, nota, _ = self.turnos[0]
        self.assertNotIn("nunca dijo", texto)
        self.assertIn("2 archivo(s)", texto)                              # los del almacén, no los 3 de la copia
        self.assertIn("- Ítem 2 (audio): lo pagué yo", texto)
        self.assertEqual(self.entregados[0]["items"], self.guardado["items"])
        self.assertEqual(self.entregados[0]["estado"], "cerrado")

    def test_una_copia_que_dice_otra_sala_u_otro_duenio_no_se_procesa(self):
        for cambio in ({"chat_id": "!sala-de-otro"}, {"login": "eva"}, {"consumidor": "otro"}):
            with self.assertLogs("scripts_kb.sala", "WARNING"):
                self.cerrar({**self.lote, **cambio,
                             "items": [{"tipo": "texto", "texto": "nota de otra persona"}]})
            self.assertEqual((self.turnos, self.avisos), ([], []), msg=cambio)

    def test_los_avisos_de_apagado_van_a_la_sala_verificada(self):
        self.perfil = False
        with self.assertLogs("scripts_kb.sala", "WARNING"):
            self.cerrar()
        self.assertEqual(self.avisados_en, ["!sala-ana"])
        self.guardado["chat_id"] = "!sala-de-otro"                        # el almacén no la confirma: ni el aviso sale
        with self.assertLogs("scripts_kb.sala", "WARNING"):
            self.cerrar({**self.lote, "chat_id": "!sala-de-otro"})
        self.assertEqual(self.avisados_en, ["!sala-ana"])

    def test_sin_sala_en_el_almacen_ni_sala_activa_no_hay_aviso_ni_entrega(self):
        # Las dos ausencias juntas (Astra, segunda pasada): sin chat_id en el almacén ni en la copia, y sin sala activa.
        for quitar in (("chat_id",), ("login",), ("chat_id", "login")):
            self.guardado = {k: v for k, v in json.loads(json.dumps(self.lote)).items() if k not in quitar}
            self.guardado["estado"] = "cerrando"
            copia = {k: v for k, v in self.lote.items() if k not in quitar}
            self.sala_de = None
            for perfil in (False, True):                                   # tampoco por la rama del aviso
                self.perfil = perfil
                with self.assertLogs("scripts_kb.sala", "WARNING"):
                    self.cerrar(copia)
        self.assertEqual((self.turnos, self.avisos), ([], []))

    def test_un_extra_que_no_es_un_objeto_no_rompe_y_no_se_entrega(self):
        for extra in (None, ["descartado"], "descartado", 1, 0, ""):       # también `"extra": null` explícito
            self.guardado["extra"] = extra
            with self.assertLogs("scripts_kb.sala", "WARNING"):
                self.cerrar()                                              # sin AttributeError
        self.assertEqual((self.turnos, self.avisos), ([], []))

    def test_un_registro_sin_la_clave_extra_se_entrega(self):
        del self.guardado["extra"]                                         # clave ausente: un registro sin marcas
        self.cerrar()
        self.assertEqual(len(self.turnos), 1)

    def test_un_lote_que_no_se_esta_cerrando_no_se_entrega(self):
        for estado in ("juntando", "cerrado"):
            self.guardado["estado"] = estado
            with self.assertLogs("scripts_kb.sala", "WARNING"):
                self.cerrar()
        self.assertEqual(self.turnos, [])

    def test_un_lote_ajeno_o_descartado_no_se_retoma(self):
        casos = [("descartado", lambda: self.guardado["extra"].update(descartado=True)),
                 ("de otro", lambda: self.guardado.update(login="eva")),
                 ("de otro en las dos", lambda: (self.guardado.update(login="eva"), self.lote.update(login="eva"))),
                 ("de otro consumidor", lambda: self.guardado.update(consumidor="otro")),
                 ("de otra sala", lambda: setattr(self, "sala_de", "!sala-de-otro")),
                 ("sin sala", lambda: setattr(self, "sala_de", None)),
                 ("inexistente", lambda: self.guardado.update(lote_id="L000099"))]
        base = json.loads(json.dumps(self.guardado))
        for nombre, romper in casos:
            self.guardado, self.sala_de = json.loads(json.dumps(base)), "!sala-ana"
            self.lote = {**json.loads(json.dumps(base)), "estado": "cerrado"}
            romper()
            with self.assertLogs("scripts_kb.sala", "WARNING"):
                self.cerrar()
            self.assertEqual(self.turnos, [], msg=nombre)

    def test_fuera_del_perfil_o_apagado_avisa_y_no_arranca_el_turno(self):
        self.perfil = False
        with self.assertLogs("scripts_kb.sala", "WARNING"):
            self.cerrar()
        self.perfil = True
        for cfg in ({"lote": {"habilitado": False, "sala": dict(self.SALA)}},          # script_lote apagado
                    {"lote": {"habilitado": True, "sala": {**self.SALA, "habilitado": False}}},
                    {"lote": {"habilitado": True, "sala": {**self.SALA, "tramite": "otro"}}}):
            self.cfg = cfg
            with self.assertLogs("scripts_kb.sala", "WARNING"):
                self.cerrar()
        self.assertEqual(self.turnos, [])
        self.assertEqual(self.avisos[0], "fuera del perfil")
        self.assertEqual(len(self.avisos), 4)
        self.assertTrue(all("L000042" in a for a in self.avisos[1:]))

    def test_sin_archivos_avisa_y_no_arranca_el_turno(self):
        self.guardado["items"] = [{"tipo": "texto", "texto": "hola"}]
        self.cerrar()
        self.assertEqual(self.turnos, [])
        self.assertIn("sin fotos ni documentos", self.avisos[0])


if __name__ == "__main__":
    unittest.main()
