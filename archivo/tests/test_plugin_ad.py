"""plugins.ad: los proveedores `directorio` y `permisos` (y el cliente SMB), sobre un transporte de juguete.

Este archivo trae también lo que comparten las pruebas de `acl`, `acl_smb` y `grupos`: una instalación inventada
(`CONFIG`, `@ejemplo.test`), un padrón y un transporte falso que anota cada llamada con el texto del script.
"""
import importlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, extensiones as ext, puntos, secretos, transporte  # noqa: E402
from archivo.errores import ArchivoError, ConfigError, NoAplica  # noqa: E402
from archivo.nucleo import modelo  # noqa: E402
from archivo.plugins.ad import directorio, permisos, smb_cliente  # noqa: E402

HEREDABLE, SOLO = "ContainerInherit,ObjectInherit", "None"
LEER, MODIFICAR, TOTAL = 131241, 197055, 2032127

#: Una instalación inventada.
CONFIG = {
    "proveedores": {"directorio": "ad", "permisos": "ad", "almacen": "local", "captura": "ninguno",
                    "comparacion": "outlook"},
    "directorio": {
        "prefijo_grupo": "lectores-", "grupo_area": {"colectivo": "Jefaturas"},
        "piloto": {"grupo_area_colectivo": "lectores-piloto", "prefijo_doble": "prueba-"},
        "ad": {"dominio_dns": "ejemplo.test", "ou_grupos": "OU=Grupos,DC=ejemplo,DC=test",
               "ou_usuarios_prueba": "OU=Pruebas,DC=ejemplo,DC=test", "ou_cuentas_servicio": "CN=Users,DC=ejemplo,DC=test",
               "descripcion_cuenta_servicio": "Cuenta de servicio de ejemplo"}},
    "permisos": {
        "base_raiz": [{"grupo": "Admins", "mascara": TOTAL, "herencia": HEREDABLE},
                      {"grupo": "SYSTEM", "mascara": TOTAL, "herencia": HEREDABLE},
                      {"grupo": "Gerencia", "mascara": LEER, "herencia": HEREDABLE},
                      {"grupo": "Todos", "mascara": LEER, "herencia": SOLO}],
        "principal_listar": "Todos",
        "principales_conocidos": {"SYSTEM": "S-1-5-18", "Todos": "-513"},
        "grupo_admins": "Admins", "dominio_netbios": "EJEMPLO", "credencial": "SVC_EJEMPLO",
        "cuenta_servicio": "svc-ejemplo",
        "smb": {"servidor": "srv.ejemplo.test", "share": "Datos", "raiz": "Correo"},
        "servidor": {"raiz_subida": "Correo", "raiz_local": "D:\\Datos\\Correo", "padre_local": "D:\\Datos"}},
    "lotes": {"base": "\\\\srv.ejemplo.test\\Datos\\Lotes", "base_servidor": "D:\\Datos\\Lotes"},
    "servicio": {"base": "/srv/ejemplo", "runtime": ""},
}


def persona(sam, jefe=None, **campos):
    return dict({"sam": sam, "nombre": sam, "casillas": [sam.lower() + "@ejemplo.test"], "jefe": jefe, "activo": True},
                **campos)


def padron_crudo():
    crudo = {"generado": "2026-01-01T00:00:00Z", "dominios_propios": ["ejemplo.test"],
             "personas": [persona("ANA", direccion=True), persona("BEA", "ANA", mando_medio=True),
                          persona("DAN", "BEA"), persona("EVA", "BEA")],
             "listas": [], "dobles": {"BEA": "prueba-bea", "DAN": "prueba-dan"}, "externas": [], "sistema": [],
             "overrides": []}
    crudo["hash"] = modelo.hash_padron(crudo)
    return crudo


def padron_prueba():
    return modelo.verificar_padron(padron_crudo())


class TransporteFalso:
    """Anota cada llamada (con el texto del script, que es un archivo temporal que se borra) y responde en orden lo
    que se le cargó por operación (`servidor`, `comando`, `subir`); sin respuesta, `(0, "{}", "")`."""

    def __init__(self, **respuestas):
        self.llamadas = []
        self.respuestas = {k: list(v) for k, v in respuestas.items()}

    def _responder(self, op, defecto):
        cola = self.respuestas.get(op)
        return cola.pop(0) if cola else defecto

    def servidor(self, nivel, script, params=None, clave=None):
        ruta = Path(script)
        self.llamadas.append({"op": "servidor", "nivel": nivel, "script": ruta.name, "texto": ruta.read_text("utf-8"),
                              "params": params, "clave": clave})
        return self._responder("servidor", (0, "{}", ""))

    def servidor_comando(self, nivel, texto):
        self.llamadas.append({"op": "comando", "nivel": nivel, "texto": texto})
        return self._responder("comando", (0, "{}", ""))

    def subir(self, nivel, local, carpeta_remota):
        self.llamadas.append({"op": "subir", "nivel": nivel, "local": Path(local).name, "remota": carpeta_remota})
        return self._responder("subir", 0)

    def equipo(self, equipo, script, *args):
        raise AssertionError("no se usa")

    def ops(self):
        return [(x["op"], x.get("script") or x.get("local")) for x in self.llamadas]


MODULOS = ("archivo.nucleo.modelo", "archivo.acl", "archivo.acl_smb", "archivo.grupos")


def _recargar():
    for nombre in MODULOS:
        importlib.reload(importlib.import_module(nombre))


def instalar(caso, transp=None, **config_extra):
    """Registra `CONFIG` y un transporte falso (que se saca al terminar) y recarga los módulos que leen la
    configuración al importarse; al terminar vuelve todo al estado de recién importado."""
    config.reiniciar()
    dic = json.loads(json.dumps(CONFIG))
    for k, v in config_extra.items():
        dic.setdefault(k, {}).update(v)
    config.registrar(dic)
    transp = transp or TransporteFalso()
    transporte.registrar(transp)
    _recargar()

    def volver():
        transporte.registrar(None)
        secretos.registrar(None)
        config.reiniciar()
        _recargar()
    caso.addCleanup(volver)
    return transp


class Plantillas(unittest.TestCase):
    NOMBRES = ("acl-correo", "acl-bootstrap", "grupos-correo", "svc-correo-ad", "svc-correo-acl", "lote-lectura-svc",
               "lote-escritura-pc")

    def setUp(self):
        instalar(self)

    def test_las_siete_se_arman_sin_marcadores_ni_nombres_de_nadie(self):
        for nombre in self.NOMBRES:
            with self.subTest(nombre):
                texto = permisos.armar(nombre)
                self.assertNotIn("{{", texto)
                self.assertTrue(all(ord(c) < 128 for c in texto))

    def test_los_valores_de_la_configuracion_estan_en_el_script(self):
        self.assertIn("$root='D:\\Datos\\Correo'", permisos.armar("acl-correo"))
        self.assertIn("$backupDir=Join-Path $root '_acl'", permisos.armar("acl-correo"))
        boot = permisos.armar("acl-bootstrap")
        self.assertIn("$padre='D:\\Datos'", boot)
        self.assertIn("(Get-ADGroup -Identity 'Admins')", boot)
        self.assertIn("no es SYSTEM, Administradores ni Admins:", boot)
        grupos = permisos.armar("grupos-correo")
        self.assertIn("$groupsOU='OU=Grupos,DC=ejemplo,DC=test'", grupos)
        self.assertIn("-notmatch '^lectores-'", grupos)
        self.assertIn("'^prueba-[a-z0-9-]+$'", grupos)
        self.assertIn("($t.Sam+'@ejemplo.test')", grupos)
        self.assertIn("$sam='svc-ejemplo'", permisos.armar("svc-correo-ad"))
        self.assertIn("-Description 'Cuenta de servicio de ejemplo'", permisos.armar("svc-correo-ad"))
        self.assertIn("$cuenta = 'EJEMPLO\\svc-ejemplo'", permisos.armar("lote-lectura-svc"))
        self.assertIn("$base = 'D:\\Datos\\Lotes\\'", permisos.armar("lote-lectura-svc"))
        self.assertIn('$cuenta = "EJEMPLO\\$($Pc.ToUpper())`$"', permisos.armar("lote-escritura-pc"))

    def test_los_principales_conocidos_son_las_ramas_del_switch(self):
        texto = permisos.armar("acl-correo")
        self.assertIn("        'SYSTEM' { 'S-1-5-18' }\n        'Todos' { $dominioSid+'-513' }\n", texto)
        self.assertEqual(texto.count("$dominioSid+"), 1)         # solo la rama del RID relativo

    def test_principales_conocidos_vacios_y_con_comilla(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)), permisos=dict(
            CONFIG["permisos"], principales_conocidos={"O'Brien": "S-1-5-9"})))
        self.assertIn("        'O''Brien' { 'S-1-5-9' }\n", permisos.armar("acl-correo"))
        config.registrar(dict(json.loads(json.dumps(CONFIG)), permisos=dict(
            CONFIG["permisos"], principales_conocidos={"A": "S-1-5\n-9"})))
        with self.assertRaises(ConfigError):
            permisos.armar("acl-correo")

    def test_script_armado_lleva_el_nombre_de_siempre_y_se_borra(self):
        with permisos.script_armado("acl-bootstrap") as ruta:
            self.assertEqual(ruta.name, "acl-bootstrap.ps1")
            self.assertEqual(ruta.read_bytes(), permisos.armar("acl-bootstrap").encode("utf-8"))
            carpeta = ruta.parent
        self.assertFalse(carpeta.exists())

    def test_un_valor_que_rompe_las_comillas_es_error(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)), permisos=dict(
            CONFIG["permisos"], servidor={"raiz_subida": "x", "raiz_local": "D:\\a'b", "padre_local": "D:\\"})))
        with self.assertRaises(ConfigError):
            permisos.armar("acl-correo")


class Validacion(unittest.TestCase):
    def setUp(self):
        instalar(self)

    def test_los_proveedores_validan(self):
        ext.cargar_incluidos()
        for punto in ("directorio", "permisos"):
            self.assertIsNotNone(puntos.proveedor(punto))
        propios = ("archivo.directorio/1/ad", "archivo.permisos/1/ad")
        self.assertEqual([d for d in ext.diagnosticos() if d.startswith(propios)], [])

    def test_capacidades_declaradas(self):
        self.assertEqual(directorio.capacidades, frozenset({"grupos", "cuenta_servicio"}))
        self.assertTrue(directorio.administra_grupos)
        # `cliente` es una bandera sin miembro propio: se declara si el validador del punto la admite (pedido P5-a-T2)
        esperadas = {"plan", "bootstrap", "temporal_lote", "ace_servicio"}
        if "cliente" in puntos.CAPACIDADES["archivo.permisos"]:
            esperadas.add("cliente")
        self.assertEqual(permisos.capacidades, frozenset(esperadas))

    def test_importar_no_lee_la_configuracion(self):
        config.reiniciar()
        for nombre in ("archivo.plugins.ad.directorio", "archivo.plugins.ad.permisos", "archivo.plugins.ad.smb_cliente"):
            importlib.reload(importlib.import_module(nombre))

    def test_sin_transporte_no_aplica(self):
        transporte.registrar(None)
        with self.assertRaises(NoAplica):
            permisos.bootstrap(False)
        with self.assertRaises(NoAplica):
            directorio.ejecutar_plan_grupos({}, False)


class Permisos(unittest.TestCase):
    def test_correr_plan_sube_y_corre_en_el_nivel_de_archivos(self):
        t = instalar(self, TransporteFalso(servidor=[(0, '{"Mode": "Ensayar"}', "")]))
        with tempfile.TemporaryDirectory() as d:
            plan = Path(d) / "plan_acl.json"
            plan.write_text("{}", encoding="utf-8")
            self.assertEqual(permisos.correr_plan(plan, "abc123", "Ensayar"), (0, '{"Mode": "Ensayar"}', ""))
        self.assertEqual(t.ops(), [("subir", "plan_acl.json"), ("servidor", "acl-correo.ps1")])
        self.assertEqual(t.llamadas[0]["remota"], "Correo\\_acl")
        self.assertEqual(t.llamadas[0]["nivel"], "archivos")
        self.assertEqual(t.llamadas[1]["nivel"], "archivos")
        self.assertEqual(t.llamadas[1]["params"], {"PlanArchivo": "D:\\Datos\\Correo\\_acl\\plan_acl.json",
                                                   "PlanSha256": "abc123", "Modo": "Ensayar"})
        self.assertIn("$root='D:\\Datos\\Correo'", t.llamadas[1]["texto"])

    def test_una_subida_que_falla_corta_antes_de_correr(self):
        t = instalar(self, TransporteFalso(subir=[3]))
        with self.assertRaises(permisos.FalloDeScript) as cm:
            permisos.correr_plan(Path("plan.json"), "abc", "Aplicar")
        self.assertEqual((cm.exception.etapa, cm.exception.codigo), ("subida", 3))
        self.assertEqual(t.ops(), [("subir", "plan.json")])
        with self.assertRaises(ValueError):
            permisos.correr_plan(Path("plan.json"), "abc", "Borrar")

    def test_bootstrap(self):
        t = instalar(self, TransporteFalso(servidor=[(0, '{"Mode": "Aplicar", "Creada": true}', ""), (2, "", " no puedo ")]))
        with tempfile.TemporaryDirectory() as d:
            evidencia = Path(d) / "ev.json"
            self.assertEqual(permisos.bootstrap(True, str(evidencia)), {"Mode": "Aplicar", "Creada": True})
            self.assertEqual(json.loads(evidencia.read_text("utf-8")), {"Mode": "Aplicar", "Creada": True})
        with self.assertRaises(permisos.FalloDeScript) as cm:
            permisos.bootstrap(False)
        self.assertEqual((cm.exception.codigo, cm.exception.error), (2, "no puedo"))
        self.assertEqual([x["params"] for x in t.llamadas], [{"Aplicar": True}, {}])

    def test_temporal_lote_de_cada_perfil(self):
        t = instalar(self, TransporteFalso(servidor=[(0, "ruido\n" + '{"Modo": "Estado"}', ""), (0, '{"Modo": "Agregar"}', "")]))
        self.assertEqual(permisos.temporal_lote("lectura_servicio", "D:\\Datos\\Lotes\\L1", "Estado"), {"Modo": "Estado"})
        self.assertEqual(permisos.temporal_lote("escritura_equipo", "D:\\Datos\\Lotes\\L2", "Agregar", "SDDL", True,
                                                "PC1"), {"Modo": "Agregar"})
        self.assertEqual([x["script"] for x in t.llamadas], ["lote-lectura-svc.ps1", "lote-escritura-pc.ps1"])
        self.assertEqual(t.llamadas[0]["params"], {"Carpeta": "D:\\Datos\\Lotes\\L1", "Modo": "Estado"})
        self.assertEqual(t.llamadas[1]["params"], {"Carpeta": "D:\\Datos\\Lotes\\L2", "Pc": "PC1", "Modo": "Agregar",
                                                   "Esperado": "SDDL", "Aplicar": True})
        for malo in (("otro", "x", "Estado"), ("lectura_servicio", "x", "Borrar"), ("escritura_equipo", "x", "Estado")):
            with self.assertRaises(ValueError):
                permisos.temporal_lote(*malo)

    def test_temporal_lote_con_error(self):
        instalar(self, TransporteFalso(servidor=[(1, "", "no existe la carpeta")]))
        with self.assertRaises(permisos.FalloDeScript) as cm:
            permisos.temporal_lote("lectura_servicio", "x", "Estado")
        self.assertEqual(cm.exception.error, "no existe la carpeta")

    def test_ace_servicio_toma_el_sid_del_directorio(self):
        t = instalar(self, TransporteFalso(servidor=[(0, '{"Mode": "Ensayar", "Cuenta": "EJEMPLO\\\\svc-ejemplo"}', "")],
                                           ))
        with mock.patch.object(directorio, "cuenta_servicio", return_value={"Cuenta": {"SID": "S-1-5-21-1-2-3-9"}}):
            r = permisos.ace_servicio(False)
        self.assertEqual(r["Mode"], "Ensayar")
        self.assertEqual(t.llamadas[0]["params"], {"Sid": "S-1-5-21-1-2-3-9"})
        with mock.patch.object(directorio, "cuenta_servicio", return_value={"Cuenta": None}):
            with self.assertRaises(ArchivoError):
                permisos.ace_servicio(True)


class Directorio(unittest.TestCase):
    ESTADO = {"Groups": {"SamAccountName": "lectores-DAN", "SID": "S-1", "Members": "CN=a"},
              "Usuarios": {"Sam": "DAN", "DN": "CN=a"}}

    def test_estado_normaliza_las_formas_de_powershell(self):
        t = instalar(self, TransporteFalso(comando=[(0, json.dumps(self.ESTADO), ""), (0, json.dumps({
            "Groups": [{"SamAccountName": "g1", "SID": "S-2", "Members": {}},
                       {"SamAccountName": "g2", "SID": "S-3", "Members": {"value": ["CN=a", "CN=b"], "Count": 2}}],
            "Usuarios": [{"Sam": "DAN", "DN": None}]}), ""), (0, json.dumps({"Groups": None, "Usuarios": None}), "")]))
        uno = directorio.estado_grupos(["DAN"])
        self.assertEqual(uno, {"Groups": [{"SamAccountName": "lectores-DAN", "SID": "S-1", "Members": ["CN=a"]}],
                               "Usuarios": [{"Sam": "DAN", "DN": "CN=a"}]})
        muchos = directorio.estado_grupos(["DAN", "EVA"])
        self.assertEqual([g["Members"] for g in muchos["Groups"]], [[], ["CN=a", "CN=b"]])
        self.assertEqual(directorio.estado_grupos([]), {"Groups": [], "Usuarios": []})
        self.assertTrue(all(x["nivel"] == "directorio" for x in t.llamadas))

    def test_el_script_de_estado_lleva_la_configuracion_y_los_sam(self):
        t = instalar(self, TransporteFalso())
        directorio.estado_grupos(["EVA", "DAN", "EVA"])
        texto = t.llamadas[0]["texto"]
        self.assertIn("$groupsOU = 'OU=Grupos,DC=ejemplo,DC=test'", texto)
        self.assertIn("""-Filter "Name -like 'lectores-*'" """.strip(), texto)
        self.assertIn("ConvertFrom-Json '[\"DAN\", \"EVA\"]'", texto)
        self.assertNotIn("__SAMS_JSON__", texto)
        self.assertEqual(directorio.LEER_ESTADO_TPL.count("__SAMS_JSON__"), 1)

    def test_rechaza_lo_que_no_se_puede_interpolar(self):
        t = instalar(self)
        with self.assertRaises(ValueError):
            directorio.estado_grupos(["DAN'; Remove-Item *"])
        self.assertEqual(t.llamadas, [])
        config.registrar(dict(json.loads(json.dumps(CONFIG)), directorio=dict(CONFIG["directorio"], prefijo_grupo="a'b")))
        with self.assertRaises(ConfigError):
            directorio.estado_grupos(["DAN"])

    def test_el_directorio_que_no_responde(self):
        instalar(self, TransporteFalso(comando=[(1, "", "sin dominio\n")]))
        with self.assertRaises(permisos.FalloDeScript) as cm:
            directorio.estado_grupos(["DAN"])
        self.assertEqual((cm.exception.codigo, cm.exception.error), (1, "sin dominio"))

    def test_ejecutar_plan_grupos(self):
        t = instalar(self, TransporteFalso(servidor=[(0, "{}", ""), (0, "{}", "")]))
        plan = {"Schema": 1, "Groups": [{"Sam": "lectores-DAN", "Description": "ñ"}]}
        directorio.ejecutar_plan_grupos(plan, False)
        directorio.ejecutar_plan_grupos(plan, True)
        self.assertEqual([x["script"] for x in t.llamadas], ["grupos-correo.ps1"] * 2)
        self.assertEqual([x["nivel"] for x in t.llamadas], ["directorio"] * 2)
        import base64
        self.assertEqual(list(t.llamadas[0]["params"]), ["PlanB64"])
        self.assertEqual(list(t.llamadas[1]["params"]), ["PlanB64", "Aplicar"])
        self.assertEqual(json.loads(base64.b64decode(t.llamadas[1]["params"]["PlanB64"])), plan)
        self.assertNotIn("\\u00f1", t.llamadas[0]["params"]["PlanB64"])      # va en base64, no en la línea

    def test_cuenta_servicio_manda_la_clave_solo_al_aplicar(self):
        t = instalar(self, TransporteFalso(servidor=[(0, '{"Mode": "Ensayar", "Existe": false}', ""),
                                                      (0, '{"Mode": "Aplicar", "Applied": true}', ""),
                                                      (5, "", "ya existe")]))
        self.assertFalse(directorio.cuenta_servicio(False, "no-se-manda")["Existe"])
        self.assertTrue(directorio.cuenta_servicio(True, "secreta")["Applied"])
        self.assertEqual([x["clave"] for x in t.llamadas], [None, "secreta"])
        self.assertEqual([x["nivel"] for x in t.llamadas], ["directorio", "directorio"])
        with self.assertRaises(permisos.FalloDeScript):
            directorio.cuenta_servicio(True, "otra")


class ClienteSMB(unittest.TestCase):
    def setUp(self):
        instalar(self)

    def test_los_valores_por_defecto_salen_de_la_configuracion(self):
        c = smb_cliente.ClienteSMB("auth", ejecutar=lambda argv: (0, "", ""))
        self.assertEqual((c.servidor, c.share, c.raiz), ("srv.ejemplo.test", "Datos", "Correo"))
        c = smb_cliente.ClienteSMB("auth", servidor="otro", share="S", raiz="R", ejecutar=lambda argv: (0, "", ""))
        self.assertEqual((c.servidor, c.share, c.raiz), ("otro", "S", "R"))

    def test_abrir_cliente_inyectado_y_con_authfile(self):
        falso = object()
        with permisos.abrir_cliente(SimpleNamespace(cliente_smb=falso)) as c:
            self.assertIs(c, falso)
        with permisos.abrir_cliente(SimpleNamespace(authfile="/x/auth", smb_servidor="s2", smb_share=None,
                                                    smb_raiz=None)) as c:
            self.assertEqual((c.authfile, c.servidor, c.share, c.raiz), ("/x/auth", "s2", "Datos", "Correo"))

    def test_abrir_cliente_con_la_credencial_de_la_cuenta_de_servicio(self):
        secretos.registrar({"SVC_EJEMPLO_USER": "EJEMPLO\\svc-ejemplo", "SVC_EJEMPLO_PASS": "clave-de-prueba"}.get)
        with tempfile.TemporaryDirectory() as d:
            with permisos.abrir_cliente(SimpleNamespace(runtime=d)) as c:
                ruta = Path(c.authfile)
                self.assertEqual(ruta.parent, Path(d))
                self.assertEqual(ruta.read_text("utf-8").splitlines(),
                                 ["username=svc-ejemplo", "password=clave-de-prueba", "domain=EJEMPLO"])
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE(ruta.stat().st_mode), 0o600)
            self.assertFalse(ruta.exists())
            self.assertEqual(os.listdir(d), [])

    def test_sin_credencial_o_con_salto_de_linea(self):
        secretos.registrar({}.get)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(RuntimeError, "sin SVC_EJEMPLO_USER/_PASS"):
                permisos.abrir_cliente(SimpleNamespace(runtime=d)).__enter__()
            secretos.registrar({"SVC_EJEMPLO_USER": "svc", "SVC_EJEMPLO_PASS": "a\nb"}.get)
            with self.assertRaises(RuntimeError):
                permisos.abrir_cliente(SimpleNamespace(runtime=d)).__enter__()
            self.assertEqual(os.listdir(d), [])

    def test_resolver_leer_y_agregar_sin_la_clave_en_argv(self):
        llamadas = []

        def ejecutar(argv):
            llamadas.append(argv)
            if argv[0] == "rpcclient":
                if argv[-1].endswith("nadie"):
                    return 1, "result was NT_STATUS_NONE_MAPPED\n", ""
                return 0, "EJEMPLO\\lectores-DAN S-1-5-21-9-9-9-1234 (Domain Group: 2)\n", ""
            return 0, "REVISION:1\nACL:S-1-5-18:ALLOWED/OI|CI|I/FULL\n", ""
        c = smb_cliente.ClienteSMB("/run/x/smb.auth", ejecutar=ejecutar)
        self.assertEqual(c.resolver("lectores-DAN"), ("S-1-5-21-9-9-9-1234", "Domain Group"))
        self.assertIsNone(c.resolver("nadie"))
        self.assertEqual(c.resolver("lectores-DAN"), ("S-1-5-21-9-9-9-1234", "Domain Group"))     # cacheado
        c.agregar("store\\colectivo\\aaa", "S-1-5-21-9-9-9-1234", LEER, HEREDABLE)
        self.assertEqual(llamadas[-1][1:3], ["//srv.ejemplo.test/Datos", "Correo\\store\\colectivo\\aaa"])
        self.assertEqual(llamadas[-1][-1], "ACL:S-1-5-21-9-9-9-1234:ALLOWED/OI|CI/0x001200a9")
        self.assertIn("--set-security-info=4", llamadas[-1])
        for argv in llamadas:
            self.assertEqual(argv[argv.index("-A") + 1], "/run/x/smb.auth")
        with self.assertRaises(ValueError):
            c.resolver("a b; rm")
        with self.assertRaises(ValueError):
            c.leer_dacl("..\\fuera")
        fallo = smb_cliente.ClienteSMB("a", ejecutar=lambda argv: (1, "", "NT_STATUS_ACCESS_DENIED"))
        with self.assertRaises(RuntimeError):
            fallo.leer_dacl("store")
        with self.assertRaises(RuntimeError):
            fallo.resolver("alguien")

    def test_el_cliente_usa_subprocess_run(self):
        c = smb_cliente.ClienteSMB("a")
        with mock.patch.object(smb_cliente.subprocess, "run",
                               return_value=SimpleNamespace(returncode=0, stdout="ACL:S-1-1-0:ALLOWED/OI|CI/READ\n",
                                                            stderr="")) as run:
            self.assertEqual(c.leer_dacl("store")[0]["mascara"], 0x001200A9)
        self.assertEqual(run.call_args.args[0][0], "smbcacls")
        self.assertEqual(run.call_args.kwargs["timeout"], 120)


if __name__ == "__main__":
    unittest.main()
