"""acl: el plan de permisos (puro) y `ensayar` / `aplicar` / `verificar` / `bootstrap` por el proveedor de `permisos`
sobre un transporte falso (CONTRATO §2.3, §5.11)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config  # noqa: E402
from archivo.errores import ConfigError, NoAplica  # noqa: E402
from test_plugin_ad import (CONFIG, HEREDABLE, LEER, MODIFICAR, SOLO, TOTAL, instalar, padron_crudo,  # noqa: E402
                            padron_prueba)

BUCKETS = [
    {"bucket": "aaa111", "area": "colectivo", "identidades": ["ANA", "DAN"], "grupos": ["lectores-NO-ES"], "n": 3},
    {"bucket": "bbb222", "area": "reservado", "identidades": ["BEA"], "n": 1},
]

DIAGNOSTICO = [{"Ruta": "", "Existe": True, "Faltan": []},
               {"Ruta": "store\\colectivo", "Existe": True, "Faltan": ["Jefaturas"]},
               {"Ruta": "store\\reservado\\ccc", "Existe": False, "Faltan": ["lectores-DAN"]}]
ENSAYO = json.dumps({"Mode": "Ensayar", "Bloques": 3, "ConFaltantes": 2, "Diagnostico": DIAGNOSTICO})
APLICADO = json.dumps({"Mode": "Aplicar", "Applied": True, "Backup": "respaldo.txt", "Cambios": 2,
                       "Diagnostico": [{"Ruta": "", "Existe": True, "Faltan": []}]})


def correr(modulo_main, *argv):
    """`(codigo, stdout)` de `acl.main()` con esos argumentos; una salida con `sys.exit(texto)` da `(texto, "")`."""
    from archivo import acl
    salida = io.StringIO()
    with mock.patch.object(sys, "argv", ["acl.py"] + list(argv)), contextlib.redirect_stdout(salida):
        try:
            return acl.main(), salida.getvalue()
        except SystemExit as e:
            return e.code, salida.getvalue()


class Plan(unittest.TestCase):
    def setUp(self):
        instalar(self)
        from archivo import acl
        self.acl = acl
        self.padron = padron_prueba()

    def test_la_raiz_es_la_base_de_la_configuracion_en_orden(self):
        plan = self.acl.construir_plan(self.padron, BUCKETS, sombra=False)
        self.assertEqual(plan["raiz"]["ruta"], "")
        self.assertEqual(plan["raiz"]["aces"], CONFIG["permisos"]["base_raiz"])
        self.assertEqual(list(plan["raiz"]["aces"][0]), ["grupo", "mascara", "herencia"])
        self.assertIsNot(plan["raiz"]["aces"][0], config.valor("permisos.base_raiz")[0])

    def test_las_estructurales_dan_solo_esta_carpeta_a_quien_lista(self):
        plan = self.acl.construir_plan(self.padron, BUCKETS, sombra=False)
        self.assertEqual({e["ruta"] for e in plan["estructurales"]}, {"store", "_indice", "_vistas"})
        for e in plan["estructurales"]:
            self.assertEqual(e["aces"], [{"grupo": "Todos", "mascara": LEER, "herencia": SOLO}])

    def test_el_area_colectiva_en_produccion_y_en_sombra(self):
        produccion = self.acl.construir_plan(self.padron, BUCKETS, sombra=False)
        self.assertEqual(produccion["areas"], [
            {"ruta": "store\\colectivo", "aces": [{"grupo": "Jefaturas", "mascara": LEER, "herencia": HEREDABLE}]},
            {"ruta": "_indice\\colectivo", "aces": [{"grupo": "Jefaturas", "mascara": LEER, "herencia": HEREDABLE}]}])
        sombra = self.acl.construir_plan(self.padron, BUCKETS, sombra=True)
        self.assertEqual({a["grupo"] for area in sombra["areas"] for a in area["aces"]}, {self.acl.GRUPO_PILOTO_MM})
        self.assertEqual(self.acl.GRUPO_PILOTO_MM, "lectores-piloto")
        self.assertEqual(produccion["buckets"], sombra["buckets"])          # la sombra solo cambia el área colectiva

    def test_los_buckets_usan_los_grupos_del_modelo_y_no_los_del_json(self):
        plan = self.acl.construir_plan(self.padron, BUCKETS, sombra=False)
        self.assertEqual([b["ruta"] for b in plan["buckets"]], ["store\\colectivo\\aaa111", "store\\reservado\\bbb222"])
        self.assertEqual(plan["buckets"][0]["aces"], [{"grupo": "lectores-DAN", "mascara": LEER, "herencia": HEREDABLE}])
        self.assertEqual(plan["buckets"][1]["aces"], [{"grupo": "lectores-BEA", "mascara": LEER, "herencia": HEREDABLE}])

    def test_las_vistas_las_lee_su_cuenta(self):
        vistas = {"vistas": [{"sam": "DAN", "cuenta_acl": "prueba-dan"}, {"sam": "ANA", "cuenta_acl": None},
                             {"sam": "BEA", "cuenta_acl": "prueba-bea"}]}
        plan = self.acl.construir_plan(self.padron, BUCKETS, True, vistas)
        self.assertEqual([v["ruta"] for v in plan["vistas"]], ["_vistas\\BEA", "_vistas\\DAN"])
        self.assertNotIn("vistas", self.acl.construir_plan(self.padron, BUCKETS, True))

    def test_hash_determinista_y_sensible_al_contenido(self):
        a, b = (self.acl.construir_plan(self.padron, BUCKETS, False) for _ in range(2))
        self.assertEqual(self.acl._hash(a), self.acl._hash(b))
        self.assertNotEqual(self.acl._hash(a), self.acl._hash(self.acl.construir_plan(self.padron, BUCKETS, True)))

    def test_sin_lo_que_hace_falta_es_error_de_configuracion(self):
        config.registrar(dict(CONFIG, directorio=dict(CONFIG["directorio"], piloto={"prefijo_doble": "prueba-"})))
        import importlib
        importlib.reload(self.acl)
        with self.assertRaises(ConfigError):
            self.acl.construir_plan(self.padron, BUCKETS, sombra=True)       # sin grupo del piloto
        self.acl.construir_plan(self.padron, BUCKETS, sombra=False)
        config.reiniciar()
        with self.assertRaises(ConfigError):
            self.acl.construir_plan(self.padron, BUCKETS, sombra=False)      # sin configurar nada

    def test_las_constantes_del_modulo_en_uso(self):
        self.assertEqual((self.acl.READ, self.acl.MODIFY, self.acl.FULL), (LEER, MODIFICAR, TOTAL))
        self.assertEqual((self.acl.HEREDABLE, self.acl.SOLO_ESTA_CARPETA), (HEREDABLE, SOLO))
        self.assertEqual(self.acl.PREFIJO_BUCKET, "lectores-")
        self.assertEqual(self.acl.RUTA_RAIZ_REMOTA, "Correo")


class Verbos(unittest.TestCase):
    def setUp(self):
        self.t = instalar(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        self.padron, self.buckets, self.plan = d / "padron.json", d / "buckets.json", d / "acl" / "plan_acl.json"
        self.padron.write_text(json.dumps(padron_crudo()), encoding="utf-8")
        self.buckets.write_text(json.dumps(BUCKETS), encoding="utf-8")

    def hacer_plan(self, *extra):
        return correr("acl", "plan", "--padron", str(self.padron), "--buckets", str(self.buckets),
                      "--salida", str(self.plan), *extra)

    def responder(self, *respuestas, subir=()):
        self.t.respuestas = {"servidor": list(respuestas), "subir": list(subir)}

    def test_plan_escribe_el_json_con_su_hash(self):
        codigo, salida = self.hacer_plan("--sombra")
        self.assertEqual(codigo, 0)
        self.assertIn("(sombra=True, hash ", salida)
        plan = json.loads(self.plan.read_text("utf-8"))
        self.assertEqual(plan["hash"], __import__("archivo.acl", fromlist=["x"])._hash(
            {k: v for k, v in plan.items() if k != "hash"}))
        self.assertTrue(self.plan.read_text("utf-8").startswith('{\n "sombra": true,'))

    def test_ensayar_sube_corre_y_deja_la_huella(self):
        self.hacer_plan("--sombra")
        self.responder((0, ENSAYO, ""))
        codigo, salida = correr("acl", "ensayar", "--plan", str(self.plan))
        self.assertEqual(codigo, 0)
        self.assertIn("Ensayar: 3 carpeta(s) del plan, 2 con algo pendiente.", salida)
        self.assertIn("  - store\\colectivo: falta(n) Jefaturas", salida)
        self.assertIn("  ! NO EXISTE la carpeta: store\\reservado\\ccc -- faltan: lectores-DAN", salida)
        self.assertIn("ENSAYO ok (sin escribir nada)", salida)
        huella = json.loads(self.plan.with_name("plan_acl_ensayo.json").read_text("utf-8"))
        self.assertEqual(list(huella), ["PlanHash", "Modo", "ExitCode", "Error", "Resultado"])
        self.assertEqual((huella["Modo"], huella["ExitCode"], huella["Error"]), ("Ensayar", 0, ""))
        self.assertEqual(self.t.ops(), [("subir", "plan_acl.json"), ("servidor", "acl-correo.ps1")])
        self.assertEqual(self.t.llamadas[1]["params"]["PlanSha256"],
                         __import__("hashlib").sha256(self.plan.read_bytes()).hexdigest())

    def test_el_script_que_falla_deja_la_huella_con_su_salida(self):
        self.hacer_plan()
        self.responder((4, "salida parcial", "no se pudo leer la DACL\n"))
        codigo, salida = correr("acl", "ensayar", "--plan", str(self.plan))
        self.assertEqual(codigo, 4)
        self.assertIn("error (ExitCode 4): no se pudo leer la DACL", salida)
        huella = json.loads(self.plan.with_name("plan_acl_ensayo.json").read_text("utf-8"))
        self.assertEqual((huella["ExitCode"], huella["Salida"], huella["Error"]),
                         (4, "salida parcial", "no se pudo leer la DACL\n"))
        self.assertNotIn("Resultado", huella)

    def test_una_subida_fallida_sale_con_el_texto_y_sin_correr(self):
        self.hacer_plan()
        self.responder(subir=[3])
        codigo, _ = correr("acl", "ensayar", "--plan", str(self.plan))
        self.assertEqual(codigo, "acl.py: falló subiendo el plan (rc=3).")
        self.assertEqual(self.t.ops(), [("subir", "plan_acl.json")])

    def test_aplicar_exige_ensayo_del_mismo_plan_y_una_sola_vez(self):
        self.hacer_plan("--sombra")
        codigo, _ = correr("acl", "aplicar", "--plan", str(self.plan))
        self.assertIn("falta la huella del ensayo", codigo)
        self.responder((0, ENSAYO, ""), (0, APLICADO, ""))
        correr("acl", "ensayar", "--plan", str(self.plan))
        self.hacer_plan()                                              # otro plan con el mismo nombre
        codigo, _ = correr("acl", "aplicar", "--plan", str(self.plan))
        self.assertIn("no corresponde a un ensayo EXITOSO", codigo)
        self.hacer_plan("--sombra")
        codigo, salida = correr("acl", "aplicar", "--plan", str(self.plan))
        self.assertEqual(codigo, 0)
        self.assertIn("Aplicar: 2 ACE agregada(s) · respaldo previo respaldo.txt · releído: 0 carpeta(s)", salida)
        evidencia = json.loads(self.plan.with_name("plan_acl_aplicar.json").read_text("utf-8"))
        self.assertEqual((evidencia["Modo"], evidencia["Resultado"]["Cambios"]), ("Aplicar", 2))
        codigo, _ = correr("acl", "aplicar", "--plan", str(self.plan))
        self.assertIn("ya hay evidencia de un intento", codigo)

    def test_verificar_no_escribe_huella(self):
        self.hacer_plan()
        self.responder((0, json.dumps({"Mode": "Verificar", "Bloques": 3, "ConFaltantes": 0, "Diagnostico": []}), ""))
        codigo, salida = correr("acl", "verificar", "--plan", str(self.plan))
        self.assertEqual(codigo, 0)
        self.assertIn("Verificar: 3 carpeta(s) del plan, 0 con algo pendiente.", salida)
        self.assertFalse(self.plan.with_name("plan_acl_ensayo.json").exists())
        self.assertEqual(self.t.llamadas[1]["params"]["Modo"], "Verificar")

    def test_bootstrap_ensayo_aplicar_y_error(self):
        self.responder(
            (0, json.dumps({"Mode": "Ensayar", "Raiz": "D:\\Datos\\Correo", "Existe": False, "Protegida": None,
                            "Faltan": ["store", "_log"], "BaseQueQueda": ["SYSTEM", "Admins"],
                            "HerenciaQueSeCorta": ["Todos Modify"], "CuentaQueCorre": "svc", "ConservaAcceso": True}), ""),
            (0, json.dumps({"Mode": "Aplicar", "Creada": True, "Subcarpetas": ["store"],
                            "Reglas": [{"Quien": "SYSTEM", "Derechos": "FullControl"}]}), ""),
            (2, "", "acceso denegado\n"))
        codigo, salida = correr("acl", "bootstrap")
        self.assertEqual(codigo, 0)
        self.assertIn("raíz D:\\Datos\\Correo: NO existe", salida)
        self.assertIn("  herencia de D:\\Datos que NO pasa a la raíz: Todos Modify", salida)
        self.assertIn("ENSAYO (sin escribir). Para aplicar: bootstrap --aplicar", salida)
        evidencia = Path(self.dir.name) / "ev.json"
        codigo, salida = correr("acl", "bootstrap", "--aplicar", "--evidencia", str(evidencia))
        self.assertEqual(codigo, 0)
        self.assertIn("OK (releído): raíz creada · 1 subcarpetas · ACE: SYSTEM FullControl", salida)
        self.assertEqual(json.loads(evidencia.read_text("utf-8"))["Creada"], True)
        codigo, salida = correr("acl", "bootstrap")
        self.assertEqual(codigo, 2)
        self.assertIn("error (ExitCode 2): acceso denegado", salida)
        self.assertEqual([x["params"] for x in self.t.llamadas], [{}, {"Aplicar": True}, {}])

    def test_con_permisos_ninguno_los_verbos_de_script_no_aplican(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)), proveedores=dict(CONFIG["proveedores"], permisos="ninguno")))
        self.hacer_plan()
        for verbo in (("ensayar", "--plan", str(self.plan)), ("bootstrap",)):
            with self.assertRaises(NoAplica):
                correr("acl", *verbo)
        self.assertEqual(self.t.llamadas, [])

    def test_como_script_sale_con_lo_que_devuelve_main(self):
        from archivo import acl
        with mock.patch.object(acl, "main", return_value=7):
            with self.assertRaises(SystemExit) as cm:
                acl.como_script()
        self.assertEqual(cm.exception.code, 7)

    def test_la_ayuda_sale_del_docstring_del_modulo(self):
        from archivo import acl
        acl.__doc__ = "Docstring de la instalación"
        self.addCleanup(lambda: __import__("importlib").reload(acl))
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", ["acl.py", "--help"]), contextlib.redirect_stdout(salida):
            with self.assertRaises(SystemExit):
                acl.main()
        self.assertIn("Docstring de la instalación", salida.getvalue())


if __name__ == "__main__":
    unittest.main()
