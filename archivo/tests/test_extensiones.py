"""Registro de puntos y proveedores, resolución por nombre, plugins incluidos y códigos de salida (CONTRATO §2.1,
§2.2, §4)."""
import io
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace as NS

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

import archivo  # noqa: E402
from archivo import __main__ as principal  # noqa: E402
from archivo import config, extensiones as ext, plugins, puntos  # noqa: E402
from archivo.errores import ConfigError, ExtensionError, NoAplica, codigo_de  # noqa: E402

CONTRATO = os.path.join(RAIZ, "CONTRATO.md")


def entorno(*extra):
    rutas = [RAIZ, os.path.join(os.path.dirname(RAIZ), "mail"), *extra]
    return dict(os.environ, PYTHONPATH=os.pathsep.join(rutas), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")


def directorio(**cambios):
    d = dict(nombre="prueba", administra_grupos=True, capacidades=frozenset({"grupos"}),
             estado_grupos=lambda identidades: {}, ejecutar_plan_grupos=lambda plan, aplicar: (0, "", ""))
    d.update(cambios)
    return NS(**d)


class ConRegistro(unittest.TestCase):
    """Cada prueba deja el registro y la configuración como los encontró."""

    def setUp(self):
        self.previo = (dict(ext.PUNTOS), dict(ext.PROVEEDORES), dict(ext.PLUGINS), dict(ext._CARGADOS))
        config.reiniciar()

    def tearDown(self):
        for registro, previo in zip((ext.PUNTOS, ext.PROVEEDORES, ext.PLUGINS, ext._CARGADOS), self.previo):
            registro.clear()
            registro.update(previo)
        config.reiniciar()


class Registro(ConRegistro):
    def test_registro_atomico(self):
        malo = ext.Plugin(nombre="casa_atomica", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_atomica", directorio()),
            ext.Extension("archivo.directorio", 0, "casa_atomica_b", directorio()),
        ), puntos_extension=(ext.PuntoExtension("casa.propio", 1, lambda p: True),))
        antes = (dict(ext.PUNTOS), dict(ext.PROVEEDORES), dict(ext.PLUGINS))
        with self.assertRaises(ExtensionError):
            ext.registrar(malo)
        self.assertEqual((ext.PUNTOS, ext.PROVEEDORES, ext.PLUGINS), antes)

    def test_duplicados(self):
        e = ext.Extension("archivo.directorio", 1, "casa_dup", directorio())
        with self.assertRaisesRegex(ExtensionError, "duplicado"):
            ext.registrar(ext.Plugin(nombre="casa_dup", extensiones=(e, e)))
        ext.registrar(ext.Plugin(nombre="casa_dup", extensiones=(e,)))
        with self.assertRaisesRegex(ExtensionError, "duplicado"):
            ext.registrar(ext.Plugin(nombre="casa_dup_2", extensiones=(e,)))
        with self.assertRaisesRegex(ExtensionError, "duplicado"):
            ext.registrar(ext.Plugin(nombre="casa_dup"))
        p = ext.PuntoExtension("casa.punto", 1, lambda x: True)
        with self.assertRaisesRegex(ExtensionError, "duplicado"):
            ext.registrar(ext.Plugin(nombre="casa_dup_3", puntos_extension=(p, p)))

    def test_nombres_invalidos(self):
        bueno = directorio()
        malos = [
            ext.Plugin(nombre="Casa"),
            ext.Plugin(nombre="1casa"),
            ext.Plugin(nombre="casa-x"),
            ext.Plugin(nombre="c" * 42),
            ext.Plugin(nombre="casa", extensiones=(ext.Extension("archivo.directorio", 1, "Mal", bueno),)),
            ext.Plugin(nombre="casa", extensiones=(ext.Extension("Archivo.x", 1, "casa", bueno),)),
            ext.Plugin(nombre="casa", extensiones=(ext.Extension("archivo.directorio", True, "casa", bueno),)),
            ext.Plugin(nombre="casa", extensiones=(ext.Extension("archivo.directorio", 1, "casa", "no es/un módulo"),)),
            ext.Plugin(nombre="casa", puntos_extension=(ext.PuntoExtension("casa.p", 1, "no llamable"),)),
            ext.Plugin(nombre="casa", extensiones=[ext.Extension("archivo.directorio", 1, "casa", bueno)]),
        ]
        for plugin in malos:
            with self.subTest(plugin=plugin), self.assertRaises(ExtensionError):
                ext.registrar(plugin)
        self.assertNotIn("casa", ext.PLUGINS)

    def test_validador_que_lanza_o_devuelve_false(self):
        def lanza(_):
            raise RuntimeError("roto")
        ext.registrar(ext.Plugin(nombre="casa_val", puntos_extension=(
            ext.PuntoExtension("casa.lanza", 1, lanza), ext.PuntoExtension("casa.falso", 1, lambda p: False)),
            extensiones=(ext.Extension("casa.lanza", 1, "uno", object()),
                         ext.Extension("casa.falso", 1, "uno", object()))))
        for punto in ("casa.lanza", "casa.falso"):
            with self.subTest(punto=punto), self.assertRaisesRegex(ExtensionError, "incompatible con el contrato"):
                ext.resolver(punto, 1, "uno")
        diag = ext.diagnosticos()
        self.assertIn("casa.lanza/1/uno: incompatible con el contrato", diag)
        self.assertIn("casa.falso/1/uno: incompatible con el contrato", diag)

    def test_validador_no_ejecuta_al_proveedor(self):
        llamado = []
        d = directorio(estado_grupos=lambda *a: llamado.append(a))
        ext.cargar_incluidos()
        ext.registrar(ext.Plugin(nombre="casa_quieta", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_quieta", d),)))
        self.assertIs(ext.resolver("archivo.directorio", 1, "casa_quieta"), d)
        ext.diagnosticos()
        self.assertEqual(llamado, [])

    def test_validador_por_capacidades(self):
        ext.cargar_incluidos()
        solo_parsear = NS(capacidades=frozenset({"parsear"}), parsear=lambda *a, **k: {})
        censo_sin_funcion = NS(capacidades=frozenset({"censo"}))
        capacidad_rara = NS(capacidades=frozenset({"volar"}))
        sin_capacidades = NS(parsear=lambda *a: {})
        caps_en_lista = NS(capacidades={"parsear"}, parsear=lambda *a: {})
        ext.registrar(ext.Plugin(nombre="casa_caps", extensiones=tuple(
            ext.Extension("archivo.fuente", 1, n, p) for n, p in (
                ("bien", solo_parsear), ("sin_censo", censo_sin_funcion), ("rara", capacidad_rara),
                ("sin_caps", sin_capacidades), ("caps_set", caps_en_lista)))))
        self.assertIs(ext.resolver("archivo.fuente", 1, "bien"), solo_parsear)
        for n in ("sin_censo", "rara", "sin_caps", "caps_set"):
            with self.subTest(n=n), self.assertRaises(ExtensionError):
                ext.resolver("archivo.fuente", 1, n)
        # directorio sin capacidades no necesita estado_grupos; nombre y administra_grupos sí
        fijo = NS(nombre="fijo", administra_grupos=False, capacidades=frozenset())
        ext.registrar(ext.Plugin(nombre="casa_fija", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_fija", fijo),
            ext.Extension("archivo.directorio", 1, "casa_fija_mal", NS(nombre="x", capacidades=frozenset())))))
        self.assertIs(ext.resolver("archivo.directorio", 1, "casa_fija"), fijo)
        with self.assertRaises(ExtensionError):
            ext.resolver("archivo.directorio", 1, "casa_fija_mal")

    def test_tipos_de_los_miembros(self):
        ext.cargar_incluidos()
        bien = NS(nombre="c", reglas=lambda: {}, decodificar_asunto=lambda v: v, verificar_par=lambda e, c: [],
                  emparejar_extra=lambda *a: [], carpetas_sistema=lambda: set(), cuerpo_ratio=0.5, cuerpo_dif_min=10)
        malo = NS(**{**vars(bien), "cuerpo_dif_min": 1.5})
        ext.registrar(ext.Plugin(nombre="casa_tipos", extensiones=(
            ext.Extension("archivo.comparacion", 1, "bien", bien), ext.Extension("archivo.comparacion", 1, "malo", malo),
            ext.Extension("archivo.aviso", 1, "sin_nombre", NS(avisar=print)))))
        self.assertIs(ext.resolver("archivo.comparacion", 1, "bien"), bien)
        with self.assertRaises(ExtensionError):
            ext.resolver("archivo.comparacion", 1, "malo")
        with self.assertRaises(ExtensionError):
            ext.resolver("archivo.aviso", 1, "sin_nombre")

    def test_ausente(self):
        with self.assertRaisesRegex(ExtensionError, "ausente"):
            ext.resolver("casa.no_existe", 1, "x")
        ext.cargar_incluidos()
        with self.assertRaisesRegex(ExtensionError, "Nadie registró"):
            ext.resolver("archivo.directorio", 1, "nadie")

    def test_quitar(self):
        ext.registrar(ext.Plugin(nombre="casa_q", puntos_extension=(ext.PuntoExtension("casa.q", 1, lambda p: True),),
                                 extensiones=(ext.Extension("casa.q", 1, "casa_q", object()),)))
        ext.quitar("casa_q")
        self.assertNotIn(("casa.q", 1), ext.PUNTOS)
        self.assertNotIn(("casa.q", 1, "casa_q"), ext.PROVEEDORES)
        ext.registrar(ext.Plugin(nombre="casa_q"))


class Perezosos(ConRegistro):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        sys.path.insert(0, self.tmp.name)
        with open(os.path.join(self.tmp.name, "casa_perezosa_dir.py"), "w", encoding="utf-8") as fh:
            fh.write("nombre = 'perezoso'\nadministra_grupos = False\ncapacidades = frozenset()\n")
        with open(os.path.join(self.tmp.name, "casa_que_rompe.py"), "w", encoding="utf-8") as fh:
            fh.write("raise RuntimeError('al importar')\n")

    def tearDown(self):
        sys.path.remove(self.tmp.name)
        for n in ("casa_perezosa_dir", "casa_que_rompe"):
            sys.modules.pop(n, None)
        self.tmp.cleanup()
        super().tearDown()

    def test_se_importa_recien_al_resolver(self):
        ext.cargar_incluidos()
        ext.registrar(ext.Plugin(nombre="casa_perezosa", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_perezosa", "casa_perezosa_dir"),)))
        self.assertNotIn("casa_perezosa_dir", sys.modules)
        prov = ext.resolver("archivo.directorio", 1, "casa_perezosa")
        self.assertIs(prov, sys.modules["casa_perezosa_dir"])
        self.assertIs(ext.resolver("archivo.directorio", 1, "casa_perezosa"), prov)

    def test_el_que_no_importa_sale_en_diagnosticos(self):
        ext.cargar_incluidos()
        ext.registrar(ext.Plugin(nombre="casa_rota", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_rota", "casa_no_existe_en_ningun_lado"),
            ext.Extension("archivo.directorio", 1, "casa_rota_b", "casa_que_rompe"))))
        diag = ext.diagnosticos()
        self.assertIn("archivo.directorio/1/casa_rota: no se pudo importar casa_no_existe_en_ningun_lado", diag)
        self.assertIn("archivo.directorio/1/casa_rota_b: no se pudo importar casa_que_rompe", diag)
        with self.assertRaises(ExtensionError) as cm:
            ext.resolver("archivo.directorio", 1, "casa_rota")
        self.assertIn("casa_no_existe_en_ningun_lado", str(cm.exception))
        self.assertIn("archivo.directorio", str(cm.exception))


def tabla_del_contrato():
    """Las filas de la tabla de plugins incluidos de CONTRATO §2.1: {(plugin, punto/versión, módulo)}."""
    with open(CONTRATO, encoding="utf-8") as fh:
        texto = fh.read()
    seccion = texto.split("**Los plugins incluidos.**", 1)[1].split("**Un plugin de una instalación**", 1)[0]
    filas = set()
    for linea in seccion.splitlines():
        celdas = [c.strip() for c in linea.strip().strip("|").split("|")]
        if len(celdas) != 3 or not celdas[0].startswith("`"):
            continue
        plugin = celdas[0].strip("`")
        modulo = re.findall(r"`([^`]+)`", celdas[2])[0]
        for punto in re.findall(r"`([^`]+)`", celdas[1]):
            filas.add((plugin, punto, modulo))
    return filas


class Incluidos(ConRegistro):
    def test_las_declaraciones_son_las_del_contrato(self):
        declaradas = {(p.nombre, f"{e.punto}/{e.version}", e.proveedor) for p in plugins.INCLUIDOS for e in p.extensiones}
        self.assertEqual(declaradas, tabla_del_contrato())
        for p in plugins.INCLUIDOS:
            for e in p.extensiones:
                self.assertTrue(e.perezoso, e)
                self.assertEqual(e.nombre, p.nombre)

    def test_importar_plugins_no_importa_ningun_modulo_de_plugin(self):
        codigo = ("import sys, archivo.plugins, archivo.extensiones as e, archivo.puntos\n"
                  "e.cargar_incluidos()\n"
                  "print(sorted(m for m in sys.modules if m.startswith('archivo.plugins.')))\n")
        p = subprocess.run([sys.executable, "-B", "-c", codigo], capture_output=True, text=True, encoding="utf-8",
                           env=entorno())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "[]")

    def test_cargar_incluidos_una_sola_vez(self):
        ext.cargar_incluidos()
        antes = dict(ext.PROVEEDORES)
        ext.cargar_incluidos()
        self.assertEqual(ext.PROVEEDORES, antes)
        self.assertEqual({k[0] for k in ext.PUNTOS if k[0].startswith("archivo.")}, set(puntos.MIEMBROS))
        self.assertEqual(len(puntos.MIEMBROS), 8)

    def test_cliente_es_una_bandera_de_permisos_sin_miembro_propio(self):
        """`cliente` se declara en `capacidades` pero no exige ni omite ningún miembro: `abrir_cliente` lo tiene todo
        proveedor de permisos (CONTRATO §2.3)."""
        self.assertIn("cliente", puntos.CAPACIDADES["archivo.permisos"])
        validar = puntos.validador("archivo.permisos")
        base = {"abrir_cliente": lambda opciones: None}
        for caps in (frozenset(), frozenset({"cliente"})):
            self.assertTrue(validar(NS(capacidades=caps, **base)))
        self.assertFalse(validar(NS(capacidades=frozenset({"inventada"}), **base)))


class ProveedorConfigurado(ConRegistro):
    def setUp(self):
        super().setUp()
        ext.cargar_incluidos()
        self.d = directorio()
        ext.registrar(ext.Plugin(nombre="casa_conf", extensiones=(
            ext.Extension("archivo.directorio", 1, "casa_conf", self.d),
            ext.Extension("archivo.fuente", 1, "casa_conf",
                          NS(capacidades=frozenset({"parsear"}), parsear=lambda *a: {})),
            ext.Extension("archivo.fuente", 1, "casa_conf_b",
                          NS(capacidades=frozenset({"cliente_abierto"}), cliente_abierto=lambda: False)))))

    def test_por_la_configuracion(self):
        config.registrar({"proveedores": {"directorio": "casa_conf", "fuente": ["casa_conf", "casa_conf_b"]}})
        self.assertIs(puntos.proveedor("directorio"), self.d)
        self.assertIs(puntos.proveedor("archivo.directorio"), self.d)
        self.assertEqual([n for n, _ in puntos.proveedores("fuente")], ["casa_conf", "casa_conf_b"])
        self.assertTrue(puntos.primero_con("fuente", "cliente_abierto").cliente_abierto() is False)
        self.assertIsNone(puntos.primero_con("fuente", "censo"))
        with self.assertRaises(ExtensionError):
            puntos.proveedor("fuente")

    def test_sin_configurar_falla_cerrado(self):
        with self.assertRaises(ConfigError):
            puntos.proveedor("directorio")
        config.registrar({"proveedores": {"directorio": "nadie_lo_registro"}})
        with self.assertRaises(ExtensionError):
            puntos.proveedor("directorio")
        config.registrar({"proveedores": {"directorio": "../otro"}})
        with self.assertRaisesRegex(ExtensionError, "inválido"):
            puntos.proveedor("directorio")
        with self.assertRaises(ExtensionError):
            puntos.proveedor("volador")

    def test_no_aplica(self):
        config.registrar({"proveedores": {"directorio": "casa_conf"}})
        prov = puntos.proveedor("directorio")
        self.assertIs(puntos.exigir("directorio", prov, "grupos"), prov)
        with self.assertRaises(NoAplica) as cm:
            puntos.exigir("directorio", prov, "cuenta_servicio")
        self.assertEqual((cm.exception.punto, cm.exception.que, cm.exception.proveedor),
                         ("archivo.directorio", "cuenta_servicio", "casa_conf"))
        self.assertIn("casa_conf", str(cm.exception))
        self.assertIn("cuenta_servicio", str(cm.exception))
        self.assertEqual(codigo_de(cm.exception), 3)


class Principal(ConRegistro):
    def correr(self, como_script, *args):
        modulo = types.ModuleType("archivo_verbo_prueba")
        modulo.__file__ = os.path.join(RAIZ, "archivo", "verbo_prueba.py")
        modulo.como_script = como_script
        sys.modules["archivo_verbo_prueba"] = modulo
        previos = dict(principal.VERBOS), list(sys.argv)
        principal.VERBOS["verbo-prueba"] = "archivo_verbo_prueba"
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                codigo = principal.main(["verbo-prueba", *args])
        finally:
            principal.VERBOS.clear()
            principal.VERBOS.update(previos[0])
            sys.argv[:] = previos[1]
            sys.modules.pop("archivo_verbo_prueba", None)
        return codigo, out.getvalue(), err.getvalue()

    def test_codigos_comunes(self):
        def no_aplica():
            raise NoAplica("archivo.directorio", "grupos", "fijo")
        codigo, _, err = self.correr(no_aplica)
        self.assertEqual(codigo, 3)
        self.assertIn("grupos", err)
        self.assertIn("fijo", err)

        def falta():
            config.valor("servicio.base")
        self.assertEqual(self.correr(falta)[0], 2)

        def extension():
            raise ExtensionError("Nadie registró")
        self.assertEqual(self.correr(extension)[0], 2)

        def otro():
            raise RuntimeError("no es de los comunes")
        with self.assertRaises(RuntimeError):
            self.correr(otro)

    def test_despacha_con_el_prog_del_modulo(self):
        vistos = []

        def como_script():
            vistos.append(list(sys.argv))
            raise SystemExit(0)
        with self.assertRaises(SystemExit):
            self.correr(como_script, "--uno", "dos")
        self.assertEqual(vistos, [[os.path.join(RAIZ, "archivo", "verbo_prueba.py"), "--uno", "dos"]])

    def test_verbo_desconocido(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(principal.main(["no-existe"]), 2)
        self.assertIn("verbo desconocido", err.getvalue())

    def test_los_verbos_son_los_modulos(self):
        for verbo, modulo in principal.VERBOS.items():
            with self.subTest(verbo=verbo):
                self.assertTrue(modulo.startswith("archivo."))
                self.assertEqual(modulo.rsplit(".", 1)[1], verbo.replace("-", "_"))

    def test_version_y_plugins_en_un_proceso(self):
        with open(os.path.join(RAIZ, "VERSION"), encoding="utf-8") as fh:
            version = fh.read().strip()
        self.assertEqual(archivo.__version__, version)
        p = subprocess.run([sys.executable, "-B", "-m", "archivo", "version"], capture_output=True, text=True,
                           encoding="utf-8", env=entorno())
        self.assertEqual((p.returncode, p.stdout.strip()), (0, version), p.stderr)
        p = subprocess.run([sys.executable, "-B", "-m", "archivo", "plugins"], capture_output=True, text=True,
                           encoding="utf-8", env=entorno())
        self.assertIn(p.returncode, (0, 1), p.stderr)
        for punto in puntos.MIEMBROS:
            self.assertIn(f"  {punto}/1  (configurado:", p.stdout)
        self.assertIn("archivo.directorio/1/ad  (plugin ad: archivo.plugins.ad.directorio)", p.stdout)
        self.assertIn("(configurado: eml)", p.stdout)


if __name__ == "__main__":
    unittest.main()
