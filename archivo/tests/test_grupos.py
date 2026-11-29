"""grupos: el plan de grupos (objetivo y diff) con el estado del directorio tal como lo serializa PowerShell 5.1, y
`ensayo` / `aplicar` por el proveedor de `directorio` sobre un transporte falso (CONTRATO §2.3, §5.11)."""
import contextlib
import importlib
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
from archivo.errores import NoAplica  # noqa: E402
from archivo.nucleo import modelo  # noqa: E402
from test_plugin_ad import CONFIG, instalar, padron_crudo, padron_prueba  # noqa: E402

DN = "CN=%s,OU=Usuarios,DC=ejemplo,DC=test"
BUCKETS = [{"bucket": "aaa111", "area": "colectivo", "identidades": ["DAN", "EVA"]}]


def correr(*argv):
    from archivo import grupos
    salida = io.StringIO()
    with mock.patch.object(sys, "argv", ["grupos.py"] + list(argv)), contextlib.redirect_stdout(salida):
        try:
            return grupos.main(), salida.getvalue()
        except SystemExit as e:
            return e.code, salida.getvalue()


class ArmarPlan(unittest.TestCase):
    def setUp(self):
        instalar(self)
        from archivo import grupos
        self.grupos = grupos

    def test_grupo_de_un_miembro_llega_como_texto(self):
        """PS 5.1 desarma el arreglo de un elemento: Members es el DN, no [DN]. No es una baja de 23 caracteres."""
        estado = {"Groups": [{"SamAccountName": "lectores-piloto", "SID": "S-1", "Members": DN % "prueba-bea"}],
                  "Usuarios": [{"Sam": "prueba-bea", "DN": DN % "prueba-bea"}]}
        plan, diffs = self.grupos.armar_plan({"lectores-piloto": ["prueba-bea"]}, estado, True, {"BEA": "prueba-bea"})
        self.assertEqual(plan["Groups"][0]["BeforeMembers"], [DN % "prueba-bea"])
        self.assertFalse(plan["Groups"][0]["Create"])
        self.assertEqual(diffs, [])

    def test_un_solo_grupo_y_un_solo_usuario_como_dict(self):
        estado = {"Groups": {"SamAccountName": "lectores-DAN", "SID": "S-2",
                             "Members": {"value": [DN % "prueba-bea", DN % "prueba-dan"], "Count": 2}},
                  "Usuarios": {"Sam": "prueba-dan", "DN": DN % "prueba-dan"}}
        plan, diffs = self.grupos.armar_plan({"lectores-DAN": ["prueba-dan"], "lectores-DL-X": []}, estado, True,
                                             {"DAN": "prueba-dan"})
        por_sam = {g["Sam"]: g for g in plan["Groups"]}
        self.assertEqual(por_sam["lectores-DAN"]["BeforeMembers"], sorted([DN % "prueba-bea", DN % "prueba-dan"]))
        self.assertTrue(por_sam["lectores-DL-X"]["Create"])
        acciones = {d["grupo"]: d for d in diffs}
        self.assertEqual(acciones["lectores-DAN"]["bajas"], [DN % "prueba-bea"])
        self.assertEqual(acciones["lectores-DL-X"]["accion"], "CREAR")

    def test_grupo_sin_miembros(self):
        for vacio in ({}, None, []):
            estado = {"Groups": [{"SamAccountName": "lectores-EVA", "SID": "S-3", "Members": vacio}], "Usuarios": []}
            plan, diffs = self.grupos.armar_plan({"lectores-EVA": []}, estado, True, {})
            self.assertEqual(plan["Groups"][0]["BeforeMembers"], [])
            self.assertEqual(diffs, [])

    def test_los_dobles_que_faltan_se_crean_solo_si_son_de_prueba(self):
        estado = {"Groups": [], "Usuarios": [{"Sam": "prueba-bea", "DN": DN % "prueba-bea"}]}
        objetivo = {"lectores-piloto": ["prueba-bea", "prueba-dan", "otro-dan"]}
        plan, diffs = self.grupos.armar_plan(objetivo, estado, True,
                                             {"BEA": "prueba-bea", "DAN": "prueba-dan", "EVA": "otro-dan"})
        self.assertEqual([c["Sam"] for c in plan["CreateTestUsers"]], ["prueba-dan"])
        self.assertEqual(plan["CreateTestUsers"][0]["Description"],
                         "Doble de prueba del archivo de correo (piloto en sombra): hace de DAN. Deshabilitado.")
        self.assertEqual(diffs[0], {"grupo": "(usuarios)", "accion": "CREAR DOBLES DESHABILITADOS",
                                    "altas": ["prueba-dan"], "bajas": [], "sin_cuenta_en_ad": []})
        self.assertEqual(diffs[1]["sin_cuenta_en_ad"], ["otro-dan"])
        plan, _ = self.grupos.armar_plan(objetivo, estado, False, {"DAN": "prueba-dan"})
        self.assertEqual(plan["CreateTestUsers"], [])

    def test_las_descripciones_salen_de_los_textos(self):
        self.assertEqual(self.grupos._descripcion("lectores-DAN"), "Lectores del archivo de correo, identidad DAN")
        self.assertEqual(self.grupos._descripcion("lectores-piloto"),
                         "Piloto en sombra: dobles de mandos medios para el archivo de correo")
        config.registrar(dict(json.loads(json.dumps(CONFIG)), textos={
            "grupos.descripcion_identidad": "Lee {identidad}"}))
        self.assertEqual(self.grupos._descripcion("lectores-DAN"), "Lee DAN")


class Objetivo(unittest.TestCase):
    def setUp(self):
        instalar(self)
        from archivo import grupos
        self.grupos = grupos

    def test_el_alta_tiene_grupo_aunque_no_tenga_mail_archivado(self):
        crudo = padron_crudo()
        crudo["personas"].append({"sam": "LUZ", "nombre": "Nueva", "casillas": ["luz@ejemplo.test"], "jefe": "ANA",
                                  "activo": True})
        crudo["personas"].append({"sam": "EX7", "nombre": "Ex", "casillas": ["ex@ejemplo.test"], "jefe": "ANA",
                                  "activo": False, "cuenta_ad": False})
        crudo["hash"] = modelo.hash_padron(crudo)
        padron = modelo.verificar_padron(crudo)
        self.assertEqual(sorted(self.grupos.construir_objetivo(padron, [], False)),
                         ["lectores-BEA", "lectores-DAN", "lectores-EVA", "lectores-LUZ"])
        con_mail = [{"bucket": "b1", "area": "colectivo", "identidades": ["EX7"]}]
        self.assertIn("lectores-EX7", self.grupos.construir_objetivo(padron, con_mail, False))

    def test_en_sombra_suma_el_grupo_del_piloto_con_los_dobles_de_los_mandos_medios(self):
        objetivo = self.grupos.construir_objetivo(padron_prueba(), BUCKETS, True)
        self.assertEqual(objetivo["lectores-piloto"], ["prueba-bea"])
        self.assertNotIn("lectores-piloto", self.grupos.construir_objetivo(padron_prueba(), BUCKETS, False))

    def test_constantes_y_nombres_del_modulo_en_uso(self):
        g = self.grupos
        self.assertEqual((g.PREFIJO, g.GRUPO_PILOTO_MM), ("lectores-", "lectores-piloto"))
        self.assertTrue(g.DOBLE_SAM.match("prueba-dan"))
        self.assertFalse(g.DOBLE_SAM.match("dan"))
        self.assertFalse(g.DOBLE_SAM.match("prueba-DAN"))
        for nombre in ("HERE", "_leer_estado_actual", "_correr_ps1", "_lista", "_miembros", "_imprimir_diff",
                       "_LEER_ESTADO_TPL"):
            self.assertIn(nombre, dir(g))
        self.assertIn("$groupsOU = 'OU=Grupos,DC=ejemplo,DC=test'", g._LEER_ESTADO_TPL)

    def test_miembros_y_lista(self):
        g = self.grupos
        self.assertEqual([g._miembros(x) for x in (None, "cn=x", {"value": ["a", "b"], "Count": 2}, {}, ["a", 1])],
                         [[], ["cn=x"], ["a", "b"], [], ["a"]])
        self.assertEqual([g._lista(x) for x in (None, "x", {"a": 1}, [1, 2])], [[], ["x"], [{"a": 1}], [1, 2]])


class Verbos(unittest.TestCase):
    ESTADO = json.dumps({
        "Groups": [{"SamAccountName": "lectores-DAN", "SID": "S-1-1", "Members": {}},
                   {"SamAccountName": "lectores-piloto", "SID": "S-1-2", "Members": DN % "prueba-bea"}],
        "Usuarios": [{"Sam": "prueba-bea", "DN": DN % "prueba-bea"}, {"Sam": "prueba-dan", "DN": None}]})

    def setUp(self):
        self.t = instalar(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        self.padron, self.buckets, self.plan = d / "padron.json", d / "buckets.json", d / "g" / "plan.json"
        self.padron.write_text(json.dumps(padron_crudo()), encoding="utf-8")
        self.buckets.write_text(json.dumps(BUCKETS), encoding="utf-8")

    def ensayo(self, *extra):
        return correr("ensayo", "--padron", str(self.padron), "--buckets", str(self.buckets), "--plan", str(self.plan),
                      *extra)

    def responder(self, estado, *scripts):
        self.t.respuestas = {"comando": [estado], "servidor": list(scripts)}

    def test_ensayo_lee_arma_corre_sin_aplicar_y_deja_plan_y_huella(self):
        self.responder((0, self.ESTADO, ""), (0, '{"Mode": "Ensayar"}', ""))
        codigo, salida = self.ensayo("--sombra")
        self.assertEqual(codigo, 0)
        self.assertIn("- lectores-DAN: RECONCILIAR", salida)
        self.assertIn("ENSAYO ok (sin escribir nada)", salida)
        self.assertEqual([x["op"] for x in self.t.llamadas], ["comando", "servidor"])
        self.assertEqual([x["nivel"] for x in self.t.llamadas], ["directorio", "directorio"])
        self.assertEqual(self.t.llamadas[1]["script"], "grupos-correo.ps1")
        self.assertNotIn("Aplicar", self.t.llamadas[1]["params"])
        plan = json.loads(self.plan.read_text("utf-8"))
        self.assertEqual(plan["Schema"], 1)
        self.assertEqual([g["Sam"] for g in plan["Groups"]], ["lectores-BEA", "lectores-DAN", "lectores-EVA",
                                                              "lectores-piloto"])
        huella = json.loads(self.plan.with_name("plan_ensayo.json").read_text("utf-8"))
        self.assertEqual(list(huella), ["Plan", "ExitCode", "Error", "Resultado"])
        self.assertEqual(huella["Plan"], plan)

    def test_el_directorio_caido_sale_con_el_mensaje_de_siempre(self):
        self.responder((1, "", "sin dominio\n"))
        codigo, _ = self.ensayo("--sombra")
        self.assertEqual(codigo, "grupos.py: no pude leer el estado de AD (rc=1): sin dominio")
        self.assertFalse(self.plan.exists())

    def test_el_script_en_error_deja_la_huella_y_sale_con_su_codigo(self):
        self.responder((0, self.ESTADO, ""), (4, "", "falló Get-ADGroup\n"))
        codigo, salida = self.ensayo("--sombra")
        self.assertEqual(codigo, 4)
        self.assertIn("devolvió error: falló Get-ADGroup", salida)
        huella = json.loads(self.plan.with_name("plan_ensayo.json").read_text("utf-8"))
        self.assertEqual((huella["ExitCode"], huella["Salida"]), (4, ""))

    def test_aplicar_con_huella_exitosa_una_sola_vez(self):
        self.responder((0, self.ESTADO, ""), (0, '{"Mode": "Ensayar"}', ""), (0, '{"Mode": "Aplicar"}', ""))
        self.ensayo("--sombra")
        codigo, salida = correr("aplicar", "--plan", str(self.plan))
        self.assertEqual(codigo, 0)
        self.assertEqual(json.loads(salida), {"ExitCode": 0, "Error": "", "Resultado": {"Mode": "Aplicar"}})
        self.assertEqual(self.t.llamadas[-1]["params"]["Aplicar"], True)
        evidencia = json.loads(self.plan.with_name("plan_aplicar.json").read_text("utf-8"))
        self.assertEqual(evidencia["Plan"], json.loads(self.plan.read_text("utf-8")))
        codigo, _ = correr("aplicar", "--plan", str(self.plan))
        self.assertIn("ya hay evidencia de un intento", codigo)

    def test_aplicar_sin_huella_o_con_el_plan_cambiado(self):
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text("{}", encoding="utf-8")
        codigo, _ = correr("aplicar", "--plan", str(self.plan))
        self.assertIn("falta la huella del ensayo", codigo)
        self.plan.with_name("plan_ensayo.json").write_text(json.dumps({"Plan": {"x": 1}, "ExitCode": 0}), encoding="utf-8")
        codigo, _ = correr("aplicar", "--plan", str(self.plan))
        self.assertIn("no corresponde a un ensayo EXITOSO", codigo)
        self.assertEqual(self.t.llamadas, [])

    def test_un_directorio_que_no_administra_grupos_no_aplica_antes_de_leer_nada(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)),
                              proveedores=dict(CONFIG["proveedores"], directorio="archivo_fijo")))
        with self.assertRaises(NoAplica) as cm:
            self.ensayo()
        self.assertIn("archivo_fijo", str(cm.exception))
        self.assertEqual(self.t.llamadas, [])
        self.assertFalse(self.plan.exists())

    def test_la_ayuda_de_la_sombra_sale_de_los_textos(self):
        from archivo import grupos
        importlib.reload(grupos)
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", ["grupos.py", "ensayo", "--help"]), contextlib.redirect_stdout(salida):
            with self.assertRaises(SystemExit):
                grupos.main()
        self.assertIn("piloto: dobles + el grupo del piloto", salida.getvalue())

    def test_como_script(self):
        from archivo import grupos
        with mock.patch.object(grupos, "main", return_value=0):
            with self.assertRaises(SystemExit) as cm:
                grupos.como_script()
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
