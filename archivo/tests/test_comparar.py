"""El comparador (diseño §4.8), contra la herramienta de juguete de `tests/comparar_viejo/`: lados iguales dan igual,
un cambio inyectado se ve en su campo, un hijo que se cae o no termina da FALLÓ, y lo que el lado viejo no cumple da
FALLÓ (expectativa). No usa ninguna herramienta de una instalación."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from archivo import comparar  # noqa: E402
from archivo.comparar import __main__ as cli, base, hijo, ps1, trazas  # noqa: E402

VECTOR = {
    "X": "4xbpn5xe77wmjepbdzn4orxverxydvmdp2dlvrp2uraayqgufgnq",
    "f": "o7u727mvuukd7w6sgkozd5ermqrsgbv5d2nug3ztfx54oegvd5iq",
    "C": "mtzdvg6orqiezoh33p3wz72ypksetbixfqhoqq3hq3ekobindxpq",
    "<imports y sentencias sueltas>": "ht6l5ihfyxj5xzzzwjedjfllj237jksabxdqhcyhd4l5fnh7y2aq",
}
VIEJO = os.path.join(RAIZ, "tests", "comparar_viejo")
ESCENARIOS = os.path.join(VIEJO, "escenarios.json")
JUGUETE = os.path.join("herramienta", "juguete.py")
TAREA = os.path.join("herramienta", "ps1", "tarea.ps1")
CON_PS = ps1.powershell() is not None


def escenarios(*ids):
    todos = comparar.validar(comparar.cargar(ESCENARIOS))
    return comparar.filtrar(todos, list(ids)) if ids else todos


def correr(nueva, escs, anterior=VIEJO, **kw):
    """Corre los escenarios. La herramienta de juguete no es la que describe la base portada del componente: sin
    `base_portada` propia se pasa una que no existe, y no se verifica nada."""
    out = io.StringIO()
    with tempfile.TemporaryDirectory() as d:
        informe = os.path.join(d, "informe.json")
        kw.setdefault("base_portada", os.path.join(d, "sin_base.json"))
        codigo = comparar.correr(anterior, nueva, escs, informe=informe, salida=out, **kw)
        with open(informe, encoding="utf-8") as fh:
            detalle = {r["escenario"]: r for r in json.load(fh)}
    return codigo, out.getvalue(), detalle


class Copia:
    """Una copia de la herramienta de juguete con cambios inyectados: `{archivo: [(viejo, nuevo), ...]}`."""

    def __init__(self, cambios):
        self.cambios = cambios

    def __enter__(self):
        self.d = tempfile.mkdtemp(prefix="comparar_copia_")
        destino = os.path.join(self.d, "viejo")
        shutil.copytree(VIEJO, destino)
        for archivo, reemplazos in self.cambios.items():
            ruta = os.path.join(destino, archivo)
            with open(ruta, encoding="utf-8", newline="") as fh:
                texto = fh.read()
            for a, b in reemplazos:
                if a not in texto:
                    raise AssertionError(f"la inyección no encuentra {a!r} en {archivo}")
                texto = texto.replace(a, b)
            with open(ruta, "w", encoding="utf-8", newline="") as fh:
                fh.write(texto)
        return destino

    def __exit__(self, *a):
        shutil.rmtree(self.d, ignore_errors=True)


class LadosIguales(unittest.TestCase):
    def test_la_herramienta_contra_si_misma_da_todo_igual(self):
        codigo, out, detalle = correr(VIEJO, escenarios())
        self.assertEqual(codigo, 0, out)
        self.assertEqual({r["estado"] for r in detalle.values()}, {"igual"}, out)
        self.assertEqual(len(detalle), len(escenarios()))
        # lo que fija el hijo: reloj, identidad y azares, iguales en las dos corridas
        p = detalle["juguete.escribir"]["anterior"]["pasos"][0]
        self.assertEqual(p["stdout"], "escrito a las 12:00:00: 9 datos\n")
        self.assertEqual(detalle["juguete.esperar"]["anterior"]["pasos"][0]["stdout"],
                         "esperé 90.0 s; son las 12:01:30\n")
        # la señal TERM a mitad de la corrida: 143 y el manejador del lado corrió
        s = detalle["juguete.senal"]["anterior"]["pasos"][0]
        self.assertEqual(s["salida"], 143)
        self.assertIn("terminado por TERM", s["stdout"])


class CambiosInyectados(unittest.TestCase):
    """Un cambio por campo, cada uno en el escenario que lo mira."""

    def test_cada_cambio_da_distinto_en_su_campo(self):
        cambios = {JUGUETE: [("linea de texto del juguete\\n", "linea de texto del juguetE\\n"),
                             ("ALLOWED/OI|CI/0x001200a9", "ALLOWED/OI|CI/0x001f01ff"),
                             ('print("aviso enviado")', 'print("aviso mandado")'),
                             ("time.sleep(30)", "time.sleep(31)"),
                             ("json.dumps(partes, sort_keys=True).encode", "json.dumps(partes[1:], sort_keys=True).encode")],
                   TAREA: [("Write-Output (ConvertTo-Json", "Write-Host (ConvertTo-Json")]}
        ids = ["juguete.escribir", "juguete.smb", "juguete.smtp", "juguete.esperar", "juguete.cuadre",
               "juguete.transporte", "juguete.antivirus limpio"]
        with Copia(cambios) as copia:
            codigo, out, d = correr(copia, escenarios(*ids))
        self.assertEqual(codigo, 1, out)
        self.assertEqual(d["juguete.escribir"]["campos"], ["mundo"], out)          # un byte de un archivo del mundo
        diff = "\n".join(d["juguete.escribir"]["diferencias"][0]["diff"])
        self.assertIn("salida/texto.txt", diff)
        self.assertIn("llamadas", d["juguete.smb"]["campos"])                       # una llamada a un doble
        self.assertEqual(d["juguete.smtp"]["campos"], ["stdout"])                    # un texto
        self.assertIn("esperas", d["juguete.esperar"]["campos"])                    # las esperas
        self.assertEqual(d["juguete.cuadre"]["estado"], "DISTINTO")                  # la huella del cuadre
        self.assertIn("cuadre", d["juguete.cuadre"]["campos"])
        if CON_PS:
            self.assertEqual(d["juguete.transporte"]["campos"], ["llamadas"])        # un token del script
        else:
            self.assertEqual(d["juguete.transporte"]["estado"], "igual")
            self.assertIn("sin PowerShell", out)
        self.assertEqual(d["juguete.antivirus limpio"]["estado"], "igual")          # lo que no se tocó

    def test_el_orden_de_dos_insert_y_un_comentario_del_script(self):
        cambios = {JUGUETE: [("    con.execute(\"INSERT INTO filas VALUES ('a', 1)\")\n"
                              "    con.execute(\"INSERT INTO filas VALUES ('b', 2)\")\n",
                              "    con.execute(\"INSERT INTO filas VALUES ('b', 2)\")\n"
                              "    con.execute(\"INSERT INTO filas VALUES ('a', 1)\")\n")],
                   TAREA: [("# un comentario que la plantilla no trae", "# otro comentario, con otras palabras")]}
        with Copia(cambios) as copia:
            codigo, out, d = correr(copia, escenarios("juguete.escribir", "juguete.transporte"))
        self.assertEqual(codigo, 1, out)
        self.assertEqual(d["juguete.escribir"]["campos"], ["mundo"])
        diff = "\n".join(d["juguete.escribir"]["diferencias"][0]["diff"])
        self.assertIn("salida/registro.sqlite", diff)
        self.assertIn("INSERT INTO \"filas\"", diff)
        self.assertEqual(d["juguete.transporte"]["estado"], "igual", out)            # solo comentarios: igual


class Trazas(unittest.TestCase):
    """Normalización 3 (D5): los marcos de una traza en stderr no cuentan; el resto sí."""

    def test_los_marcos_de_una_traza_no_cambian_lo_que_se_compara_y_la_linea_final_si(self):
        cambios = {JUGUETE: [("def _fondo(valor):\n", "# tres lineas mas arriba\n# y mas\n\n\ndef _fondo_adentro(valor):\n"),
                             ("_fondo(\"no es un numero\")", "_fondo_adentro(\"no es un numero\")")]}
        with Copia(cambios) as copia:
            codigo, out, d = correr(copia, escenarios("juguete.traza"))
        self.assertEqual(codigo, 0, out)
        anterior = d["juguete.traza"]["anterior"]["pasos"][0]["stderr"]
        self.assertIn("Traceback (most recent call last)", anterior)
        # lo crudo sí cambia: la normalización no toca el detalle del informe
        self.assertNotEqual(anterior, d["juguete.traza"]["nueva"]["pasos"][0]["stderr"])
        for cambio in (("return int(valor)", "return float(valor)"),              # la línea final: otro mensaje
                       ("traceback.print_exc()", "print('Traceback (most recent call last):', file=sys.stderr)")):
            with Copia({JUGUETE: [cambio]}) as copia:
                codigo, out, d = correr(copia, escenarios("juguete.traza"))
            self.assertEqual(codigo, 1, out)
            self.assertEqual(d["juguete.traza"]["campos"], ["stderr"], out)

    def test_sin_marcos(self):
        a = ('Traceback (most recent call last):\n  File "/uno/a.py", line 3, in <module>\n    f()\n    ~^^\n'
             '  File "/uno/b.py", line 9, in f\n    raise ValueError("x")\nValueError: x\n')
        b = ('Traceback (most recent call last):\n  File "C:\\dos\\otro.py", line 70, in <module>\n    g()\n'
             '  File "C:\\dos\\c.py", line 1, in g\n    raise ValueError("x")\n    ^^^^^^^^^^^^^^^^^^^^^^\nValueError: x\n')
        self.assertEqual(trazas.sin_marcos(a), trazas.sin_marcos(b))
        self.assertEqual(trazas.sin_marcos(a).count("<marco>"), 2)
        self.assertNotEqual(trazas.sin_marcos(a), trazas.sin_marcos(b.replace("ValueError: x", "ValueError: y")))
        self.assertNotEqual(trazas.sin_marcos(a), trazas.sin_marcos(a.replace("Traceback (most", "Otra cosa (most")))
        # un marco de más o de menos es una diferencia
        self.assertNotEqual(trazas.sin_marcos(a), trazas.sin_marcos(b.replace('  File "C:\\dos\\c.py", line 1, in g\n', "")))
        # lo que no es una traza queda igual, también una línea que dice «File» sin la forma de un marco
        for texto in ("", "nada\n", 'File "x", line 3\n', "  File sin comillas\n", None):
            self.assertEqual(trazas.sin_marcos(texto), texto)


class Fallas(unittest.TestCase):
    def test_hijo_caido_sin_fin_fuera_del_mundo_y_expectativa(self):
        escs = comparar.validar([
            {"id": "cae", "modulo": "juguete", "argv": ["caer"], "espera": {"salida": 0, "efecto": [{"linea": "x"}]}},
            {"id": "sin fin", "modulo": "juguete", "argv": ["bucle"], "tiempo_max": 5,
             "espera": {"salida": 0, "efecto": [{"linea": "x"}]}},
            {"id": "afuera", "modulo": "juguete", "codigo": "import socket\nsocket.create_connection(('web.test', 80))",
             "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
            {"id": "programa", "modulo": "juguete", "codigo": "import subprocess\nsubprocess.run(['readpst', '-V'])",
             "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
            {"id": "expectativa", "modulo": "juguete", "argv": ["fallar"],
             "espera": {"salida": 0, "efecto": [{"linea": "listo"}]}},
        ])
        codigo, out, d = correr(VIEJO, escs)
        self.assertEqual(codigo, 1)
        self.assertEqual(d["cae"]["estado"], "FALLÓ", out)
        self.assertIn("sin resultado (código 7)", d["cae"]["motivo"])
        self.assertEqual(d["sin fin"]["estado"], "FALLÓ")
        self.assertIn("tiempo máximo", d["sin fin"]["motivo"])
        self.assertEqual(d["afuera"]["estado"], "FALLÓ")
        self.assertIn("red: web.test:80", d["afuera"]["motivo"])
        self.assertIn("programa sin doble: readpst", d["programa"]["motivo"])
        self.assertEqual(d["expectativa"]["estado"], "FALLÓ (expectativa)")         # aunque los dos lados coinciden
        self.assertEqual(d["expectativa"]["campos"], [])
        self.assertIn("se esperaba 0", d["expectativa"]["motivo"])
        self.assertIn("FALLÓ (expectativa)  expectativa", out)

    def test_un_escenario_sin_espera_no_se_acepta(self):
        with self.assertRaises(comparar.EscenarioError) as e:
            comparar.validar([{"id": "x", "modulo": "juguete", "argv": []}, {"id": "x", "modulo": "j", "codigo": "1",
                                                                            "espera": {"salida": 0}}])
        self.assertIn("falta `espera`", str(e.exception))
        self.assertIn("`id` repetido", str(e.exception))
        self.assertIn("al menos un `efecto`", str(e.exception))


class Hijo(unittest.TestCase):
    def test_las_rutas_del_componente_y_de_mail_se_normalizan(self):
        r = [(os.path.join("C:\\", "ws", "comp") if os.name == "nt" else "/ws/comp", "<componente>")]
        ruta = r[0][0]
        x = hijo.normalizar({"a": f"en {ruta}{os.sep}archivo", "b": [ruta.replace("\\", "/")]}, r)
        self.assertEqual(x["a"], "en <componente>" + os.sep + "archivo")
        self.assertEqual(x["b"], ["<componente>"])

    def test_un_set_de_textos_sale_igual_en_dos_corridas(self):
        codigo, out, d = correr(VIEJO, escenarios("juguete.conjunto"))
        self.assertEqual(codigo, 0, out)
        p = d["juguete.conjunto"]
        self.assertEqual(p["anterior"]["pasos"][0]["stdout"], p["nueva"]["pasos"][0]["stdout"])


class Scripts(unittest.TestCase):
    @unittest.skipUnless(CON_PS, "sin PowerShell")
    def test_comentarios_igual_y_un_token_distinto(self):
        a = "# uno\n$x = 'a'  # dos\nWrite-Output $x\n"
        self.assertTrue(ps1.comparar(a, "$x = 'a'\n\n# tres\nWrite-Output $x\r\n")[0])
        igual, diff = ps1.comparar(a, "$x = \"a\"\nWrite-Output $x\n")
        self.assertFalse(igual)
        self.assertTrue(any("String" in x for x in diff))

    def test_conf_sin_comentarios(self):
        self.assertTrue(ps1.comparar("# a\nclave = 1\r\n", "clave = 1\n# b\n", "x.conf")[0])
        self.assertFalse(ps1.comparar("clave = 1\n", "clave = 2\n", "x.conf")[0])

    def test_verbo_ps1_arma_la_plantilla_con_la_configuracion(self):
        with tempfile.TemporaryDirectory() as d:
            plantilla = os.path.join(d, "juguete.conf.plantilla")
            with open(plantilla, "w", encoding="utf-8") as fh:
                fh.write("# la plantilla trae otro comentario\nusuario = \"{{d:permisos.dominio_netbios}}\"\n"
                         "raiz = /srv/juguete\n")
            cfg = os.path.join(d, "config.json")
            filas = {}
            for valor in ("EJEMPLO", "OTRO"):
                with open(cfg, "w", encoding="utf-8") as fh:
                    json.dump({"permisos": {"dominio_netbios": valor}}, fh)
                out = io.StringIO()
                viejo = os.environ.get("ARCHIVO_CONFIG")
                os.environ["ARCHIVO_CONFIG"] = cfg
                try:
                    filas[valor] = comparar.scripts(VIEJO, pares=[(plantilla, "conf/juguete.conf")], salida=out), out.getvalue()
                finally:
                    if viejo is None:
                        os.environ.pop("ARCHIVO_CONFIG")
                    else:
                        os.environ["ARCHIVO_CONFIG"] = viejo
        self.assertEqual(filas["EJEMPLO"][0], 0, filas["EJEMPLO"][1])
        self.assertIn("igual", filas["EJEMPLO"][1])
        self.assertEqual(filas["OTRO"][0], 1)
        self.assertIn("DISTINTO", filas["OTRO"][1])
        self.assertIn('+usuario = "OTRO"', filas["OTRO"][1])


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="comparar_base_")
        shutil.copytree(os.path.join(VIEJO, "herramienta"), os.path.join(self.d, "h"))
        self.h = os.path.join(self.d, "h")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def de(self, clave):
        return os.path.join(self.h, *clave.split("/"))

    def editar(self, archivo, a, b):
        ruta = self.de(archivo)
        with open(ruta, encoding="utf-8") as fh:
            t = fh.read()
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write(t.replace(a, b))

    def test_la_prosa_no_cambia_la_huella_y_el_codigo_si(self):
        b = base.generar(self.de, ["juguete.py", "ps1/tarea.ps1"], lambda n: False)
        self.assertIn("sumar", b["juguete.py"])
        self.assertIn(base.ARCHIVO, b["ps1/tarea.ps1"])
        self.assertEqual(base.verificar(b, self.de), [])
        self.editar("juguete.py", "def sumar(a, b):\n", "def sumar(a, b):\n    \"\"\"Otra prosa.\"\"\"\n    # y un comentario\n")
        self.assertEqual(base.verificar(b, self.de), [])
        self.editar("juguete.py", "return {\"suma\": a + b,", "return {\"suma\": a - b,")
        self.editar("juguete.py", "def nunca_llamada():", "def nueva_funcion():\n    pass\n\n\ndef nunca_llamada():")
        cambios = base.verificar(b, self.de)
        self.assertIn("juguete.py: sumar cambió", cambios)
        self.assertIn("juguete.py: nueva_funcion es nueva", cambios)
        os.remove(self.de("ps1/tarea.ps1"))
        self.assertIn("ps1/tarea.ps1: no está en --anterior", base.verificar(b, self.de))

    def test_un_nombre_que_la_compuerta_rechaza_se_guarda_con_hash(self):
        b = base.generar(self.de, ["juguete.py"], lambda n: n == "nunca_llamada")
        self.assertNotIn("nunca_llamada", b["juguete.py"])
        self.assertIn(base.oculto("nunca_llamada"), b["juguete.py"])
        self.assertEqual(base.verificar(b, self.de), [])
        self.editar("juguete.py", "return \"nadie me llama\"", "return \"alguien\"")
        self.assertEqual(base.verificar(b, self.de), [f"juguete.py: {base.oculto('nunca_llamada')} cambió"])

    def huellas(self, texto, fin=b"\n"):
        ruta = os.path.join(self.d, "fuente.py")
        with open(ruta, "wb") as fh:
            fh.write(texto.encode("utf-8").replace(b"\n", fin))
        return base.huellas_de_funciones(ruta)

    FUENTE = ('"""Modulo."""\nimport os\nX = 1  # una constante\n\n\n@staticmethod\ndef f(a):\n    """Prosa."""\n    # un comentario\n'
              '    return "\u00e1\u00e9" + str(a)  # otro\n\n\nclass C:\n    """Prosa."""\n    SQL = """\n\nselect 1  \n"""\n\n'
              '    def m(self):\n        return os.sep\n')

    def test_la_huella_es_del_texto_sin_prosa_y_no_depende_del_fin_de_linea(self):
        h = self.huellas(self.FUENTE)
        self.assertEqual(set(h), {base.SUELTAS, "X", "f", "C"})
        self.assertEqual(self.huellas(self.FUENTE, b"\r\n"), h)
        # prosa: docstrings, comentarios, espacios al final y líneas en blanco entre sentencias
        prosa = (self.FUENTE.replace("Prosa.", "Otra prosa, mas larga.").replace("# un comentario\n", "# otro\n\n")
                 .replace("# una constante", "").replace("def f(a):", "def f(a):  ").replace("\n\n\nclass", "\nclass"))
        self.assertEqual(self.huellas(prosa), h)
        # código: cada cambio mueve solo la huella de su definición
        for viejo, nuevo, quien in (("str(a)", "repr(a)", "f"), ("X = 1", "X = 2", "X"), ("@staticmethod", "@classmethod", "f"),
                                    ("os.sep", "os.pathsep", "C"), ("import os", "import os, sys", base.SUELTAS),
                                    ("select 1  ", "select 1", "C"), ('SQL = """\n\n', 'SQL = """\n', "C")):
            cambiada = self.huellas(self.FUENTE.replace(viejo, nuevo))
            self.assertEqual([k for k in h if h[k] != cambiada[k]], [quien], (viejo, nuevo))

    def test_la_huella_da_lo_mismo_en_toda_version_de_python(self):
        # un vector fijo: si otra versión de Python (o su tokenizador) la mueve, esta prueba lo ve en esa versión
        self.assertEqual(self.huellas(self.FUENTE), VECTOR)

    def test_la_base_del_componente_es_del_esquema_vigente(self):
        b = base.cargar()
        self.assertEqual(b["_base"], base.ESQUEMA)
        self.assertEqual(base.comparar_con(b, lambda clave: dict(b[clave])), [])
        viejo = {"_base": {"esquema": 1}, "x.py": {}}
        self.assertIn("otro esquema", base.comparar_con(viejo, lambda clave: {})[0])

    def test_la_compuerta_del_repo_esta_y_deja_pasar_un_nombre_comun(self):
        rechaza = base.compuerta_del_repo()
        self.assertIsNotNone(rechaza)
        self.assertFalse(rechaza("ingerir"))

    def test_verbo_base_y_nombres(self):
        ruta = os.path.join(self.d, "base.json")
        base.guardar(base.generar(self.de, ["juguete.py"], lambda n: n == "nunca_llamada"), ruta)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["base", "--verificar", "--anterior", VIEJO, "--base", ruta]), 0)
            self.assertEqual(comparar.nombres(VIEJO, ruta, salida=out), 0)
        self.assertIn("es la versión portada", out.getvalue())
        self.assertIn("completo     juguete.py", out.getvalue())
        with Copia({JUGUETE: [("def nunca_llamada():", "def otro_nombre():"), ("def cmd_caer(a):", "def cmd_cae(a):")]}) as c:
            out = io.StringIO()
            self.assertEqual(comparar.nombres(c, ruta, salida=out), 1)
        self.assertIn("FALTAN       juguete.py: #", out.getvalue())
        self.assertIn("cmd_caer", out.getvalue())


class Cobertura(unittest.TestCase):
    def test_lista_las_funciones_que_ningun_escenario_toca(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "cobertura.json")
            codigo, out, _d = correr(VIEJO, escenarios("juguete.lib sumar", "juguete.smtp"), cobertura=ruta)
            with open(ruta, encoding="utf-8") as fh:
                inf = json.load(fh)
        self.assertEqual(codigo, 0, out)
        sin = {s["nombre"] for s in inf["juguete.py"]["sin_tocar"]}
        self.assertIn("nunca_llamada", sin)
        self.assertIn("cmd_imap", sin)
        self.assertNotIn("sumar", sin)
        self.assertNotIn("cmd_smtp", sin)
        self.assertIn("cobertura del lado viejo", out)


class Listar(unittest.TestCase):
    def test_listar(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["listar", "--escenarios", ESCENARIOS, "--solo", "juguete"]), 0)
        lineas = out.getvalue().splitlines()
        self.assertEqual(len(lineas), len(escenarios()))
        self.assertIn("juguete.cadena\tjuguete\tcadena", lineas)

    def test_sin_escenarios_incluidos_todavia_no_falla(self):
        self.assertIsInstance(comparar.incluidos(), list)


class ArgumentoScript(unittest.TestCase):
    def test_un_argumento_que_es_un_script_se_reconoce(self):
        ps = chr(10).join(["# comentario", "Write-Output 1"])
        ll = [{"doble": "equipo", "op": "correr", "params": ["x", ps, "900"]}]
        lugares = list(comparar._scripts(ll))
        self.assertEqual([(i, n) for _d, i, n in lugares], [(1, "script.ps1")])

    def test_un_argumento_de_una_linea_no_es_script(self):
        ll = [{"params": ["# solo una linea", "param(", "900"]}]
        self.assertEqual(list(comparar._scripts(ll)), [])


if __name__ == "__main__":
    unittest.main()
