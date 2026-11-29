"""Configuración (CONTRATO §3), textos, secretos y transporte.

`test_claves_son_las_del_contrato` lee las tablas de CONTRATO §3.2 y exige que `archivo.config` declare exactamente
esas claves, con el mismo tipo y el mismo valor por defecto.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from archivo import config, secretos, textos, transporte  # noqa: E402
from archivo.errores import ConfigError, ExtensionError, NoAplica  # noqa: E402

CONTRATO = os.path.join(RAIZ, "CONTRATO.md")


def entorno(*extra, **variables):
    rutas = [RAIZ, os.path.join(os.path.dirname(RAIZ), "mail"), *extra]
    e = dict(os.environ, PYTHONPATH=os.pathsep.join(rutas), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    e.pop("ARCHIVO_CONFIG", None)
    e.update(variables)
    return e


def tablas_del_contrato():
    """{clave completa: (tipo, defecto)} de CONTRATO §3.2; `config.FALTA` donde dice «—»."""
    with open(CONTRATO, encoding="utf-8") as fh:
        texto = fh.read()
    seccion_32 = texto.split("### 3.2 Claves", 1)[1].split("\n## 4.", 1)[0]
    claves, actual = {}, None
    for linea in seccion_32.splitlines():
        m = re.match(r"#### \[([a-z_]+)\]\s*$", linea)
        if m:
            actual = m.group(1)
            continue
        if actual is None or not linea.startswith("| `"):
            continue
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        clave = celdas[0].strip("`")
        tipo = celdas[1]
        defecto = config.FALTA if celdas[2] == "—" else json.loads(celdas[2].strip("`"))
        completa = clave if actual == "textos" else f"{actual}.{clave}"
        if completa in claves:
            raise AssertionError(f"clave repetida en el contrato: {completa}")
        claves[completa] = (tipo, defecto)
    return claves


class Limpia(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        os.environ.pop("ARCHIVO_CONFIG", None)
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()
        self.env.stop()
        config.reiniciar()
        secretos.registrar(None)
        transporte.registrar(None)

    def escribir(self, nombre, texto):
        ruta = os.path.join(self.tmp.name, nombre)
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write(texto)
        return ruta


class Claves(Limpia):
    def test_claves_son_las_del_contrato(self):
        del_contrato = tablas_del_contrato()
        self.assertGreater(len(del_contrato), 80)
        declaradas = config.CLAVES
        self.assertEqual(sorted(set(del_contrato) - set(declaradas)), [], "faltan en config.py")
        self.assertEqual(sorted(set(declaradas) - set(del_contrato)), [], "sobran en config.py")
        for clave, (tipo, defecto) in del_contrato.items():
            with self.subTest(clave=clave):
                self.assertEqual(declaradas[clave][0], tipo)
                if defecto is config.FALTA:
                    self.assertIs(declaradas[clave][1], config.FALTA)
                else:
                    self.assertEqual(declaradas[clave][1], defecto)
                    self.assertIs(type(declaradas[clave][1]), type(defecto))
                    self.assertTrue(config.TIPOS[tipo](defecto))

    def test_defectos_y_faltantes(self):
        self.assertEqual(config.valor("directorio.prefijo_grupo"), "lectores-")
        self.assertEqual(config.valor("captura.pendiente_horas"), 48)
        self.assertIs(type(config.valor("captura.pendiente_horas")), int)   # 48, no 48.0: sale así en las ayudas
        self.assertEqual(config.valor("proveedores.fuente"), [])
        with self.assertRaisesRegex(ConfigError, "servicio.base"):
            config.valor("servicio.base")
        self.assertIsNone(config.valor("servicio.base", None))
        self.assertEqual(config.origen("servicio.base"), "falta")
        self.assertEqual(config.origen("captura.puerto"), "defecto")
        with self.assertRaises(ConfigError):
            config.valor("no.existe")
        config.valor("outlook.dialogos")["titulo"] = "cambiado"
        self.assertEqual(config.valor("outlook.dialogos")["titulo"], "Correo electrónico de Internet")


class PorCodigo(Limpia):
    def test_anidado_con_punto_y_plano_dan_lo_mismo(self):
        formas = [
            {"permisos": {"smb": {"servidor": "srv.ejemplo.test"}}, "captura": {"etiquetas_dominio": {"ejemplo.test": "EJ"}}},
            {"permisos": {"smb.servidor": "srv.ejemplo.test"}, "captura.etiquetas_dominio": {"ejemplo.test": "EJ"}},
            {"permisos.smb.servidor": "srv.ejemplo.test", "captura": {"etiquetas_dominio": {"ejemplo.test": "EJ"}}},
        ]
        for forma in formas:
            with self.subTest(forma=forma):
                config.registrar(forma)
                self.assertEqual(config.valor("permisos.smb.servidor"), "srv.ejemplo.test")
                self.assertEqual(config.valor("captura.etiquetas_dominio"), {"ejemplo.test": "EJ"})
                self.assertEqual(config.origen("permisos.smb.servidor"), "código")

    def test_clave_desconocida_o_de_otro_tipo(self):
        config.registrar({"servicio": {"base": "/srv/archivo-prueba"}})
        malos = [
            {"servicio": {"bse": "/x"}},
            {"seccion_inventada": {"x": 1}},
            {"servicio": {"base": 7}},
            {"captura": {"puerto": "993"}},
            {"captura": {"puerto": True}},
            {"captura": {"locales_archivo": "archivo"}},
            {"ingesta": {"reintentos_red": [30, "90"]}},
            {"permisos": {"principales_conocidos": {"SYSTEM": 18}}},
            {"permisos": {"base_raiz": [{"grupo": "g", "mascara": 1, "herencia": "Otra"}]}},
            {"permisos": {"base_raiz": [{"grupo": "g", "mascara": 1}]}},
            {"permisos": {"smb.servidor": "a", "smb": {"servidor": "b"}}},
            {"textos": {"clave.que.no.existe": "x"}},
            ["no", "es", "un", "dict"],
        ]
        for malo in malos:
            with self.subTest(malo=malo), self.assertRaises(ConfigError):
                config.registrar(malo)
        self.assertEqual(config.valor("servicio.base"), "/srv/archivo-prueba")   # el registro anterior queda

    def test_tipos_que_valen(self):
        ace = {"grupo": "lectores-ana", "mascara": 131241, "herencia": "ContainerInherit,ObjectInherit"}
        config.registrar({
            "permisos": {"base_raiz": [ace, {**ace, "herencia": "None"}]},
            "captura": {"pendiente_horas": 36.5},
            "ingesta": {"reintentos_red": (1, 2)},
            "outlook": {"pc": {"espera": {"desde": "19:00"}}},
        })
        self.assertEqual(config.valor("permisos.base_raiz")[1]["herencia"], "None")
        self.assertEqual(config.valor("captura.pendiente_horas"), 36.5)
        self.assertEqual(config.valor("ingesta.reintentos_red"), [1, 2])
        self.assertEqual(config.valor("outlook.pc.espera"), {"desde": "19:00"})


class PorArchivo(Limpia):
    CONF = {"servicio": {"base": "/srv/desde-archivo"}, "proveedores": {"almacen": "local"}}

    def test_json(self):
        os.environ["ARCHIVO_CONFIG"] = self.escribir("conf.json", json.dumps(self.CONF))
        self.assertEqual(config.valor("servicio.base"), "/srv/desde-archivo")
        self.assertEqual(config.origen("servicio.base"), "archivo")
        self.assertEqual(config.origen("captura.puerto"), "defecto")

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib llega con Python 3.11")
    def test_toml_con_tomllib(self):
        os.environ["ARCHIVO_CONFIG"] = self.escribir("conf.toml", (
            '[servicio]\nbase = "/srv/desde-toml"\n'
            '[permisos]\nsmb.servidor = "srv.ejemplo.test"\n'
            '[textos]\n"antivirus.no_responde" = "sin antivirus en {destino}: {error}"\n'))
        self.assertEqual(config.valor("servicio.base"), "/srv/desde-toml")
        self.assertEqual(config.valor("permisos.smb.servidor"), "srv.ejemplo.test")
        self.assertEqual(textos.t("antivirus.no_responde", destino="d", error="e"), "sin antivirus en d: e")

    def test_sin_tomllib(self):
        toml = self.escribir("conf.toml", '[servicio]\nbase = "/srv/x"\n')
        with mock.patch.dict(sys.modules, {"tomllib": None}):
            os.environ["ARCHIVO_CONFIG"] = toml
            with self.assertRaisesRegex(ConfigError, "3.11"):
                config.valor("servicio.base")
            config.reiniciar()
            os.environ["ARCHIVO_CONFIG"] = self.escribir("conf.json", json.dumps(self.CONF))
            self.assertEqual(config.valor("servicio.base"), "/srv/desde-archivo")

    def test_archivo_malo(self):
        for nombre, texto in (("a.json", "{no es json"), ("b.json", '{"servicio": {"bse": 1}}'), ("c.ini", "x")):
            with self.subTest(nombre=nombre):
                config.reiniciar()
                os.environ["ARCHIVO_CONFIG"] = self.escribir(nombre, texto)
                with self.assertRaises(ConfigError):
                    config.valor("servicio.base")

    def test_el_registro_por_codigo_gana_y_lo_dice(self):
        os.environ["ARCHIVO_CONFIG"] = self.escribir("conf.json", json.dumps(self.CONF))
        config.registrar({"servicio": {"base": "/srv/desde-codigo"}})
        self.assertEqual(config.valor("servicio.base"), "/srv/desde-codigo")
        self.assertEqual(config.valor("proveedores.almacen", None), None)    # el archivo no se mezcla
        lineas = config.mostrar()
        self.assertIn("se ignora", lineas[1])
        self.assertIn('servicio.base = "/srv/desde-codigo"  (código)', lineas)
        self.assertIn("servicio.runtime = \"\"  (defecto)", lineas)
        self.assertIn("aviso.host = —  (falta)", lineas)


HEREDERO = '''\
"""Un heredero de juguete: calcula sus constantes con la configuración al importarse."""
from archivo import config
BASE = config.valor("servicio.base", None)
PREFIJO = config.valor("directorio.prefijo_grupo")
HORAS = config.valor("captura.pendiente_horas")
def prefijo_ahora():
    return PREFIJO
'''


class OrdenDeImportacion(Limpia):
    """La fachada importa primero el módulo de la casa (que registra) y después el heredero (diseño §2)."""

    def correr(self, codigo, **variables):
        with open(os.path.join(self.tmp.name, "heredero_de_juguete.py"), "w", encoding="utf-8") as fh:
            fh.write(HEREDERO)
        p = subprocess.run([sys.executable, "-B", "-c", codigo], capture_output=True, text=True, encoding="utf-8",
                           env=entorno(self.tmp.name, **variables))
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_sin_configuracion_da_los_defectos_neutros(self):
        r = self.correr("import json, heredero_de_juguete as h; print(json.dumps([h.BASE, h.PREFIJO, h.HORAS]))")
        self.assertEqual(r, [None, "lectores-", 48])

    def test_con_la_configuracion_registrada_antes(self):
        r = self.correr("import json\nfrom archivo import config\n"
                        "config.registrar({'servicio': {'base': '/srv/casa'}, 'directorio': {'prefijo_grupo': 'L-'}})\n"
                        "import heredero_de_juguete as h\n"
                        "h.PREFIJO = 'asignado-'\n"
                        "print(json.dumps([h.BASE, h.PREFIJO, h.prefijo_ahora()]))")
        self.assertEqual(r, ["/srv/casa", "asignado-", "asignado-"])

    def test_por_archivo(self):
        ruta = self.escribir("conf.json", json.dumps({"servicio": {"base": "/srv/archivo"}}))
        r = self.correr("import json, heredero_de_juguete as h; print(json.dumps([h.BASE, h.PREFIJO]))",
                        ARCHIVO_CONFIG=ruta)
        self.assertEqual(r, ["/srv/archivo", "lectores-"])

    def test_python_m_archivo_config(self):
        ruta = self.escribir("conf.json", json.dumps({"servicio": {"base": "/srv/archivo"}}))
        p = subprocess.run([sys.executable, "-B", "-m", "archivo", "config"], capture_output=True, text=True,
                           encoding="utf-8", env=entorno(ARCHIVO_CONFIG=ruta))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('servicio.base = "/srv/archivo"  (archivo)', p.stdout)
        p = subprocess.run([sys.executable, "-B", "-m", "archivo", "config"], capture_output=True, text=True,
                           encoding="utf-8", env=entorno(ARCHIVO_CONFIG=self.escribir("m.json", "[")))
        self.assertEqual(p.returncode, 2)


class Textos(Limpia):
    def test_cada_texto_generico_se_arma_con_sus_campos(self):
        self.assertGreater(len(textos.TEXTOS), 20)
        for clave, generico in textos.TEXTOS.items():
            with self.subTest(clave=clave):
                self.assertRegex(clave, r"^[a-z_]+\.[a-z_]+$")
                self.assertTrue(generico.strip())
                valores = {c: f"<{c}>" for c in textos.CAMPOS[clave]}
                self.assertEqual(textos.t(clave, **valores), generico.format(**valores))

    def test_campos_conocidos(self):
        self.assertEqual(textos.CAMPOS["grupos.descripcion_identidad"], {"identidad"})
        self.assertEqual(textos.CAMPOS["grupos.descripcion_doble"], {"hace_de"})
        self.assertEqual(textos.CAMPOS["antivirus.no_responde"], {"destino", "error"})

    def test_el_de_la_instalacion(self):
        config.registrar({"textos": {"grupos.descripcion_identidad": "Lee el archivo: {identidad} (ver guía)"}})
        self.assertEqual(textos.t("grupos.descripcion_identidad", identidad="ana"), "Lee el archivo: ana (ver guía)")
        self.assertEqual(textos.t("pst_copiar.falta_dispensa", por="AB"), "falta la dispensa explícita de AB y su motivo")

    def test_otros_campos_o_clave_desconocida(self):
        for malo in ({"grupos.descripcion_identidad": "Lectores de {sam}"},
                     {"grupos.descripcion_identidad": "Lectores sin campo"},
                     {"vistas.ayuda_publicar": "raíz {"},
                     {"grupos.no_existe": "x"},
                     {"grupos.descripcion_identidad": 3}):
            with self.subTest(malo=malo), self.assertRaises(ConfigError):
                config.registrar({"textos": malo})
        with self.assertRaises(ConfigError):
            textos.t("grupos.no_existe")


class Secretos(Limpia):
    def test_entorno_por_defecto_y_gestor_registrado(self):
        os.environ["ARCHIVO_PRUEBA_USER"] = "ana"
        self.assertEqual(secretos.obtener("ARCHIVO_PRUEBA_USER"), "ana")
        self.assertIsNone(secretos.obtener("ARCHIVO_PRUEBA_NO_ESTA"))
        pedidos = []
        secretos.registrar(lambda n: pedidos.append(n) or "del-gestor")
        self.assertEqual(secretos.obtener("ARCHIVO_PRUEBA_USER"), "del-gestor")
        self.assertEqual(pedidos, ["ARCHIVO_PRUEBA_USER"])
        with self.assertRaises(ConfigError):
            secretos.registrar("no llamable")


class Transporte(Limpia):
    def test_sin_registrar_no_aplica(self):
        with self.assertRaises(NoAplica):
            transporte.vigente()

    def test_registrar(self):
        class T:
            def servidor(self, nivel, script, params=None, clave=None):
                return 0, "", ""

            def servidor_comando(self, nivel, texto):
                return 0, "", ""

            def subir(self, nivel, local, carpeta_remota):
                return 0

            def equipo(self, equipo, script, *args):
                return "", None
        t = T()
        transporte.registrar(t)
        self.assertIs(transporte.vigente(), t)
        with self.assertRaises(ExtensionError):
            transporte.registrar(object())


if __name__ == "__main__":
    unittest.main()
