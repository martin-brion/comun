"""acl_smb: el plan SMB es el de `acl`; parseo de smbcacls; leer -> agregar -> releer; identidad sin grupo = sin ACE
(fail-closed) y aviso; la clave nunca en argv; los nombres del cliente se reexportan del plugin `ad`."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, secretos  # noqa: E402
from archivo.errores import NoAplica  # noqa: E402
from test_plugin_ad import CONFIG, instalar, padron_crudo, padron_prueba  # noqa: E402

BUCKETS = [{"bucket": "aaa111", "area": "colectivo", "identidades": ["DAN", "EVA"]},
           {"bucket": "bbb222", "area": "reservado", "identidades": ["BEA"]}]
SIDS = {"lectores-DAN": "S-1-5-21-1-2-3-1001", "lectores-EVA": "S-1-5-21-1-2-3-1002",
        "lectores-BEA": "S-1-5-21-1-2-3-1003", "prueba-dan": "S-1-5-21-1-2-3-2001"}


class SMBFalso:
    """Un cliente en memoria con la interfaz de `ClienteSMB` (`resolver`, `leer_dacl`, `agregar`)."""

    def __init__(self, conocidos):
        self.conocidos, self.dacl, self.agregados = dict(conocidos), {}, []

    def resolver(self, nombre):
        sid = self.conocidos.get(nombre)
        return (sid, "Domain Group") if sid else None

    def leer_dacl(self, rel):
        return list(self.dacl.get(rel, []))

    def agregar(self, rel, sid, mascara, herencia):
        from archivo import acl_smb
        self.dacl.setdefault(rel, []).append({"sid": sid, "permitido": True, "flags": 0x3,
                                              "mascara": acl_smb.mascara_smb(mascara)})
        self.agregados.append((rel, sid))


class Puras(unittest.TestCase):
    def setUp(self):
        instalar(self)
        from archivo import acl, acl_smb
        self.acl, self.acl_smb = acl, acl_smb

    def test_el_plan_es_el_de_acl(self):
        padron = padron_prueba()
        vistas = {"vistas": [{"sam": "DAN", "cuenta_acl": "prueba-dan"}]}
        plan = self.acl.construir_plan(padron, BUCKETS, True, vistas)
        bloques = self.acl_smb.bloques_nuevos(padron, BUCKETS, True, vistas)
        self.assertEqual(bloques, [{"ruta": b["ruta"], "aces": b["aces"]} for b in plan["buckets"] + plan["vistas"]])
        self.assertEqual({a["grupo"] for b in bloques for a in b["aces"]},
                         {"lectores-DAN", "lectores-EVA", "lectores-BEA", "prueba-dan"})

    def test_mascara_y_flags_como_icacls(self):
        self.assertEqual(self.acl_smb.mascara_smb(self.acl.READ), 0x001200A9)
        self.assertEqual(self.acl_smb.flags_smb(self.acl.HEREDABLE), "OI|CI")
        self.assertEqual(self.acl_smb.flags_smb(self.acl.SOLO_ESTA_CARPETA), "0")

    def test_parseo_de_smbcacls(self):
        sid = "S-1-5-21-1-2-3-1002"
        texto = ("REVISION:1\nCONTROL:SR|DI|DP\nOWNER:S-1-5-32-544\n"
                 f"ACL:{sid}:ALLOWED/OI|CI/0x001200a9\n"
                 "ACL:S-1-5-18:0/0x13/0x001f01ff\n"
                 "ACL:S-1-5-21-1-2-3-9:ALLOWED/0x0/READ\n"
                 "ACL:S-1-5-21-1-2-3-8:DENIED/OI|CI/FULL\n"
                 "ACL:esto no es una ACE\nACL:S-1-1-0:ALLOWED/OI|CI|I/RWXDPO\n")
        aces = self.acl_smb.parsear_dacl(texto)
        self.assertEqual(len(aces), 5)
        self.assertTrue(self.acl_smb.tiene_ace(aces, sid, self.acl.READ, self.acl.HEREDABLE))
        self.assertTrue(self.acl_smb.tiene_ace(aces, "S-1-5-18", self.acl.FULL, self.acl.HEREDABLE))
        self.assertFalse(self.acl_smb.tiene_ace(aces, "S-1-5-21-1-2-3-9", self.acl.READ, self.acl.HEREDABLE),
                         "sin OI|CI no hereda a los archivos: no vale como la ACE del bucket")
        self.assertTrue(self.acl_smb.tiene_ace(aces, "S-1-5-21-1-2-3-9", self.acl.READ, self.acl.SOLO_ESTA_CARPETA))
        self.assertFalse(self.acl_smb.tiene_ace(aces, "S-1-5-21-1-2-3-8", self.acl.READ, self.acl.HEREDABLE), "es Deny")
        self.assertEqual([a["mascara"] for a in aces if a["sid"] == "S-1-1-0"], [0])

    def test_identidad_de_grupo(self):
        self.assertEqual(self.acl_smb.identidad_de_grupo("lectores-DAN"), "DAN")
        self.assertEqual(self.acl_smb.identidad_de_grupo("prueba-dan"), "prueba-dan")

    def test_constantes_de_modulo(self):
        self.assertEqual((self.acl_smb.SERVIDOR, self.acl_smb.SHARE, self.acl_smb.RAIZ_EN_SHARE),
                         ("srv.ejemplo.test", "Datos", "Correo"))
        self.assertEqual((self.acl_smb.OI, self.acl_smb.CI, self.acl_smb.NP, self.acl_smb.IO, self.acl_smb.HEREDADA),
                         (1, 2, 4, 8, 16))
        self.assertEqual(self.acl_smb.SINCRONIZAR, 0x00100000)
        self.assertIs(self.acl_smb.acl, self.acl)

    def test_sin_configuracion_las_constantes_son_none(self):
        import importlib
        config.reiniciar()
        importlib.reload(self.acl_smb)
        self.assertEqual((self.acl_smb.SERVIDOR, self.acl_smb.SHARE, self.acl_smb.RAIZ_EN_SHARE), (None, None, None))

    def test_el_cliente_se_reexporta_del_plugin_sin_importarlo_antes(self):
        nombres = ("ClienteSMB", "parsear_dacl", "mascara_smb", "flags_smb", "_FLAGS", "_MASCARAS_NOMBRADAS", "_RE_LOOKUP")
        self.assertTrue(set(nombres) <= set(dir(self.acl_smb)))
        from archivo.plugins.ad import smb_cliente
        for n in nombres:
            self.assertIs(getattr(self.acl_smb, n), getattr(smb_cliente, n))
        with self.assertRaises(AttributeError):
            self.acl_smb.no_existe
        with mock.patch.object(self.acl_smb, "mascara_smb", lambda m: 7):          # una prueba lo puede sustituir
            self.assertEqual(self.acl_smb.mascara_smb(1), 7)
        self.assertEqual(self.acl_smb.mascara_smb(self.acl.READ), 0x001200A9)


class Asegurar(unittest.TestCase):
    def setUp(self):
        instalar(self)
        from archivo import acl_smb
        self.acl_smb = acl_smb
        self.padron = padron_prueba()

    def test_agrega_lo_que_falta_relee_y_avisa_sin_grupo(self):
        smb = SMBFalso(SIDS)
        bloques = self.acl_smb.bloques_nuevos(self.padron, BUCKETS, True)
        r = self.acl_smb.asegurar(bloques, smb)
        self.assertEqual(r["sin_grupo"], [])
        self.assertEqual(r["carpetas"], 2)
        self.assertEqual(r["agregadas"], 3)
        self.assertEqual(sorted(smb.agregados), [("store\\colectivo\\aaa111", SIDS["lectores-DAN"]),
                                                 ("store\\colectivo\\aaa111", SIDS["lectores-EVA"]),
                                                 ("store\\reservado\\bbb222", SIDS["lectores-BEA"])])
        self.assertEqual(self.acl_smb.asegurar(bloques, smb)["agregadas"], 0, "idempotente")

    def test_un_grupo_que_no_existe_no_se_agrega(self):
        smb = SMBFalso({k: v for k, v in SIDS.items() if k != "lectores-EVA"})
        r = self.acl_smb.asegurar(self.acl_smb.bloques_nuevos(self.padron, BUCKETS, True), smb)
        self.assertEqual(r["sin_grupo"], ["lectores-EVA"])
        self.assertEqual(r["agregadas"], 2)

    def test_ensayo_no_escribe(self):
        smb = SMBFalso(SIDS)
        r = self.acl_smb.asegurar(self.acl_smb.bloques_nuevos(self.padron, BUCKETS, True), smb, aplicar=False)
        self.assertEqual(r["agregadas"], 0)
        self.assertEqual(smb.agregados, [])
        self.assertEqual(len(r["faltan"]), 3)
        self.assertEqual(r["faltan"][0], {"ruta": "store\\colectivo\\aaa111", "grupo": "lectores-DAN"})

    def test_falla_si_la_relectura_no_ve_la_ace(self):
        class Sordo(SMBFalso):
            def agregar(self, rel, sid, mascara, herencia):
                self.agregados.append((rel, sid))
        with self.assertRaisesRegex(RuntimeError, "la relectura no ve: lectores-DAN"):
            self.acl_smb.asegurar(self.acl_smb.bloques_nuevos(self.padron, BUCKETS[:1], True), Sordo(SIDS))


class Verbo(unittest.TestCase):
    def setUp(self):
        instalar(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = Path(self.dir.name)
        (d / "padron.json").write_text(json.dumps(padron_crudo()), encoding="utf-8")
        (d / "buckets.json").write_text(json.dumps(BUCKETS), encoding="utf-8")
        (d / "auth.txt").write_text("username=svc\npassword=x\ndomain=EJEMPLO\n", encoding="utf-8")
        self.argv = ["acl_smb.py", "--padron", str(d / "padron.json"), "--buckets", str(d / "buckets.json"),
                     "--authfile", str(d / "auth.txt"), "--sombra"]

    def correr(self, *extra):
        from archivo import acl_smb
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", self.argv + list(extra)), contextlib.redirect_stdout(salida):
            return acl_smb.main(), json.loads(salida.getvalue())

    def con_smb(self, conocidos, rpc_falla=False):
        llamadas = []
        dacl = {}

        def run(argv, **kw):
            llamadas.append(list(argv))
            if argv[0] == "rpcclient":
                nombre = argv[-1].split()[-1]
                if nombre in conocidos:
                    return SimpleNamespace(returncode=0, stdout=f"EJEMPLO\\{nombre} {conocidos[nombre]} (Domain Group: 2)\n",
                                           stderr="")
                return SimpleNamespace(returncode=1, stdout="result was NT_STATUS_NONE_MAPPED\n", stderr="")
            carpeta = argv[2]
            if "--add" in argv:
                sid = argv[-1].split(":")[1]
                dacl.setdefault(carpeta, []).append(f"ACL:{sid}:ALLOWED/OI|CI/0x001200a9")
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=0, stdout="\n".join(["REVISION:1"] + dacl.get(carpeta, [])), stderr="")
        return mock.patch("archivo.plugins.ad.smb_cliente.subprocess.run", side_effect=run), llamadas

    def test_ensayo_y_aplicar_por_el_proveedor_de_permisos(self):
        parche, llamadas = self.con_smb(SIDS)
        with parche:
            codigo, r = self.correr()
            self.assertEqual((codigo, r["agregadas"], len(r["faltan"])), (1, 0, 3))
            codigo, r = self.correr("--aplicar")
            self.assertEqual((codigo, r["agregadas"], r["faltan"]), (0, 3, []))
        agregados = [a for a in llamadas if "--add" in a]
        self.assertEqual(len(agregados), 3)
        self.assertEqual(agregados[0][1:3], ["//srv.ejemplo.test/Datos", "Correo\\store\\colectivo\\aaa111"])
        for a in llamadas:
            self.assertEqual(a[a.index("-A") + 1], self.argv[self.argv.index("--authfile") + 1])

    def test_grupos_desconocidos_salen_con_1(self):
        parche, _ = self.con_smb({})
        with parche:
            codigo, r = self.correr("--aplicar")
        self.assertEqual(codigo, 1)
        self.assertEqual(sorted(r["sin_grupo"]), ["lectores-BEA", "lectores-DAN", "lectores-EVA"])

    def test_servidor_y_share_de_la_linea_de_comandos(self):
        parche, llamadas = self.con_smb(SIDS)
        with parche:
            self.correr("--servidor", "otro.ejemplo.test", "--share", "Otro")
        self.assertTrue(all(a[1] == "//otro.ejemplo.test/Otro" for a in llamadas if a[0] == "smbcacls"))
        self.assertIn("otro.ejemplo.test", [a[3] for a in llamadas if a[0] == "rpcclient"])

    def test_con_permisos_ninguno_no_aplica_y_no_lee_secretos(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)), proveedores=dict(CONFIG["proveedores"], permisos="ninguno")))
        secretos.registrar(mock.Mock(side_effect=AssertionError("no se lee ningún secreto")))
        with self.assertRaises(NoAplica):
            self.correr()

    def test_como_script(self):
        from archivo import acl_smb
        with mock.patch.object(acl_smb, "main", return_value=1):
            with self.assertRaises(SystemExit) as cm:
                acl_smb.como_script()
        self.assertEqual(cm.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
