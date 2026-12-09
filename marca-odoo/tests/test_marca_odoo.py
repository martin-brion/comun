"""Pruebas de marca_odoo.py con una marca inventada. Sin Odoo, sin red."""
import ast
import contextlib
import io
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import marca_odoo as m  # noqa: E402


def png_1x1():
    def bloque(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos))
    return (b"\x89PNG\r\n\x1a\n" + bloque(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + bloque(b"IDAT", zlib.compress(b"\x00\x10\x80\xc0")) + bloque(b"IEND", b""))


def variables(texto):
    return set(re.findall(r"^(\$[\w-]+):", texto, re.M))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.ficha = self.ficha_con({"color_marca": "#1FB5A8", "otra_clave": [1, 2]})

    def ficha_con(self, datos, nombre="marca.json"):
        ruta = self.tmp / nombre
        ruta.write_text(json.dumps(datos), encoding="utf-8")
        return ruta

    def correr(self, *args):
        salida, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(error):
            codigo = m.main(list(args))
        return codigo, salida.getvalue(), error.getvalue()

    def aplicar(self, *extra, salida=None):
        salida = salida or self.tmp / "addons"
        return self.correr("--marca", str(self.ficha), "--modulo", "ejemplo_marca", "--nombre", "Ejemplo",
                           "--salida", str(salida), "--aplicar", *extra)


class Colores(Base):
    def test_un_color_claro_se_oscurece_hasta_leerse_con_blanco(self):
        p = m.paleta("#1FB5A8")
        self.assertLess(m.contraste("#1FB5A8", m.BLANCO), m.MINIMO)
        self.assertGreaterEqual(m.contraste(p["accion"], m.BLANCO), m.MINIMO)
        self.assertEqual(p["barra"], p["accion"])
        # el paso anterior todavía no llegaba: es el tono más cercano a la marca que sirve
        anterior = [m.mezclar("#1FB5A8", m.NEGRO, i / 100) for i in range(101)]
        indice = anterior.index(p["accion"])
        self.assertLess(m.contraste(anterior[indice - 1], m.BLANCO), m.MINIMO)

    def test_un_color_oscuro_se_conserva_y_se_aclara_para_el_modo_oscuro(self):
        p = m.paleta("#1A3D6E")
        self.assertEqual(p["accion"], "#1A3D6E")
        self.assertNotEqual(p["enlace_oscuro"], "#1A3D6E")
        self.assertGreaterEqual(m.contraste(p["enlace_oscuro"], m.FONDO_OSCURO), m.MINIMO)

    def test_la_barra_propia_tambien_se_lee_con_blanco(self):
        p = m.paleta("#1FB5A8", "#F2C94C")
        self.assertGreaterEqual(m.contraste(p["barra"], m.BLANCO), m.MINIMO)
        self.assertGreaterEqual(m.contraste(m.paleta("#1FB5A8", "#202020")["barra"], m.BLANCO), m.MINIMO)
        self.assertEqual(m.paleta("#1FB5A8", "#202020")["barra"], "#202020")


class Modulo(Base):
    def test_ensayo_no_escribe(self):
        codigo, salida, _ = self.correr("--marca", str(self.ficha), "--modulo", "ejemplo_marca",
                                        "--nombre", "Ejemplo", "--salida", str(self.tmp / "addons"))
        self.assertEqual(codigo, 0)
        self.assertIn("ensayo", salida)
        self.assertFalse((self.tmp / "addons").exists())

    def test_aplicar_escribe_un_modulo_valido(self):
        self.assertEqual(self.aplicar()[0], 0)
        mod = self.tmp / "addons" / "ejemplo_marca"
        nombres = sorted(p.relative_to(mod).as_posix() for p in mod.rglob("*") if p.is_file())
        self.assertEqual(nombres, ["README.md", "__init__.py", "__manifest__.py",
                                   "static/src/scss/primary_variables.dark.scss",
                                   "static/src/scss/primary_variables.scss"])
        man = ast.literal_eval((mod / "__manifest__.py").read_text(encoding="utf-8"))
        self.assertEqual(man["depends"], ["web"])
        self.assertEqual(man["data"], [])
        for bundle in man["assets"].values():
            for _, _, ruta in bundle:
                self.assertTrue((self.tmp / "addons" / ruta).is_file(), ruta)
        claro = (mod / "static/src/scss/primary_variables.scss").read_text(encoding="utf-8")
        oscuro = (mod / "static/src/scss/primary_variables.dark.scss").read_text(encoding="utf-8")
        self.assertEqual(variables(claro), variables(oscuro))
        self.assertIn("$o-navbar-background", variables(claro))
        self.assertTrue(all(linea.endswith("!default;") for linea in claro.splitlines() if linea.startswith("$")))

    def test_con_icono_suma_el_favicon(self):
        icono = self.tmp / "icono.png"
        icono.write_bytes(png_1x1())
        self.assertEqual(self.aplicar("--icono", str(icono))[0], 0)
        mod = self.tmp / "addons" / "ejemplo_marca"
        self.assertEqual((mod / "static/src/img/favicon.png").read_bytes(), png_1x1())
        ET.parse(mod / "views" / "favicon.xml")
        man = ast.literal_eval((mod / "__manifest__.py").read_text(encoding="utf-8"))
        self.assertEqual(man["data"], ["views/favicon.xml"])

    def test_mismas_entradas_mismos_bytes(self):
        a, _ = m.generar(self.ficha, "ejemplo_marca", "Ejemplo")
        b, _ = m.generar(self.ficha, "ejemplo_marca", "Ejemplo")
        self.assertEqual(a, b)
        self.assertTrue(all(b"\r\n" not in v for k, v in a.items() if not k.endswith(".png")))
        self.assertNotIn(str(self.tmp).encode(), b"".join(a.values()))

    def test_regenerar_reemplaza_y_no_deja_restos(self):
        icono = self.tmp / "icono.png"
        icono.write_bytes(png_1x1())
        self.aplicar("--icono", str(icono))
        self.assertEqual(self.aplicar()[0], 0)
        self.assertFalse((self.tmp / "addons" / "ejemplo_marca" / "views").exists())

    def test_no_pisa_una_carpeta_ajena(self):
        ajena = self.tmp / "addons" / "ejemplo_marca"
        ajena.mkdir(parents=True)
        (ajena / "README.md").write_text("hecho a mano\n", encoding="utf-8")
        codigo, _, error = self.aplicar()
        self.assertEqual(codigo, 2)
        self.assertIn("no se pisa", error)
        self.assertEqual((ajena / "README.md").read_text(encoding="utf-8"), "hecho a mano\n")


class Errores(Base):
    def falla(self, *args):
        codigo, _, error = self.correr(*args)
        self.assertEqual(codigo, 2)
        return error

    def test_entradas_invalidas(self):
        base = ["--modulo", "ejemplo_marca", "--nombre", "Ejemplo"]
        self.assertIn("color_marca", self.falla("--marca", str(self.ficha_con({"color": "#123456"}, "a.json")), *base))
        self.assertIn("color_marca", self.falla("--marca", str(self.ficha_con({"color_marca": "azul"}, "b.json")), *base))
        self.assertIn("ficha", self.falla("--marca", str(self.tmp / "no.json"), *base))
        self.assertIn("--modulo", self.falla("--marca", str(self.ficha), "--modulo", "Ejemplo-Marca", "--nombre", "E"))
        self.assertIn("--barra", self.falla("--marca", str(self.ficha), *base, "--barra", "#12"))
        texto = self.tmp / "icono.png"
        texto.write_text("no es png", encoding="utf-8")
        self.assertIn("PNG", self.falla("--marca", str(self.ficha), *base, "--icono", str(texto)))


class Ejemplo(Base):
    def test_la_ficha_de_ejemplo_genera(self):
        ficha = Path(__file__).resolve().parent.parent / "ejemplo" / "marca.json"
        archivos, p = m.generar(ficha, "ejemplo_marca", "Ejemplo")
        self.assertIn("__manifest__.py", archivos)
        self.assertGreaterEqual(m.contraste(p["accion"], m.BLANCO), m.MINIMO)


if __name__ == "__main__":
    unittest.main()
