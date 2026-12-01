"""El armado de los `.ps1` desde sus marcadores (CONTRATO §2.5): cada marcador dentro de las comillas que declara y un
valor que no puede romperlas."""
import os
import sys
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from archivo import config, plantillas  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402

S = "outlook.pc.carpeta_censo"
D = "permisos.dominio_netbios"


def armar(texto, valor, clave=None):
    clave = clave or (S if "{{s:" in texto else D)
    return plantillas.armar(texto, {clave: valor})


class Simples(unittest.TestCase):
    def test_dentro_de_comillas_simples(self):
        self.assertEqual(armar("$c = Join-Path $env:LOCALAPPDATA '{{s:%s}}'\n" % S, "Casa\\censo"),
                         "$c = Join-Path $env:LOCALAPPDATA 'Casa\\censo'\n")
        self.assertEqual(armar("$c = Join-Path $perfil 'AppData\\Local\\{{s:%s}}'\n" % S, "Casa\\censo"),
                         "$c = Join-Path $perfil 'AppData\\Local\\Casa\\censo'\n")
        self.assertEqual(armar("$t = 'it''s {{s:%s}}'" % S, "x"), "$t = 'it''s x'")
        self.assertEqual(armar("$t = ‘{{s:%s}}’" % S, "x"), "$t = ‘x’")
        self.assertEqual(armar("'$no {{s:%s}} `se expande'" % S, "a$b`c\"d"), "'$no a$b`c\"d `se expande'")

    def test_valores_que_rompen_las_simples(self):
        for malo in ("o'brien", "a‘b", "a’b", "a‚b", "a‛b", "a\rb", "a\nb"):
            with self.subTest(malo=repr(malo)), self.assertRaises(ConfigError):
                armar("$x = '{{s:%s}}'" % S, malo)


class Dobles(unittest.TestCase):
    def test_dentro_de_comillas_dobles(self):
        self.assertEqual(armar('$u = "{{d:%s}}\\$($env:COMPUTERNAME)$"\n' % D, "EJEMPLO"),
                         '$u = "EJEMPLO\\$($env:COMPUTERNAME)$"\n')
        self.assertEqual(armar('$t = "dice ""hola"" y `" {{d:%s}}"' % D, "EJ"), '$t = "dice ""hola"" y `" EJ"')
        self.assertEqual(armar('$t = “{{d:%s}}”' % D, "EJ"), '$t = “EJ”')
        self.assertEqual(armar('$t = "{{d:%s}}"' % D, "con 'simples'"), '$t = "con \'simples\'"')

    def test_valores_que_rompen_las_dobles(self):
        for malo in ('a"b', "a“b", "a”b", "a„b", "a$b", "a`b", "a\rb", "a\nb"):
            with self.subTest(malo=repr(malo)), self.assertRaises(ConfigError):
                armar('$x = "{{d:%s}}"' % D, malo)


class Linea(unittest.TestCase):
    L = "captura.puerto"

    def test_valor_de_linea_sin_comillas(self):
        self.assertEqual(plantillas.armar("host = {{l:%s}}\n" % self.L, {self.L: "a b'\"$`c"}), "host = a b'\"$`c\n")
        self.assertEqual(plantillas.armar("x='{{l:%s}}'; y=\"{{l:%s}}\"" % (self.L, self.L), {self.L: "v"}),
                         "x='v'; y=\"v\"")
        self.assertEqual(plantillas.armar("# {{l:%s}}\r\n" % self.L, {self.L: 993}), "# 993\r\n")

    def test_valores_que_rompen_la_linea(self):
        for malo in ("a\rb", "a\nb", "a\x00b", "\n"):
            with self.subTest(malo=repr(malo)), self.assertRaises(ConfigError):
                plantillas.armar("k = {{l:%s}}" % self.L, {self.L: malo})

    def test_l_sigue_validando_clave_y_tipo_de_valor(self):
        for texto, valores in (("k = {{l:no.existe}}", {}), ("k = {{l:%s}}" % self.L, {}),
                               ("k = {{l:%s}}" % self.L, {self.L: True}), ("k = {{%s}}" % self.L, {self.L: "v"})):
            with self.subTest(texto=texto), self.assertRaises(ConfigError):
                plantillas.armar(texto, valores)

    def test_s_y_d_siguen_igual(self):
        for tipo in "sd":
            with self.subTest(tipo=tipo), self.assertRaises(ConfigError):
                plantillas.armar("k = {{%s:%s}}" % (tipo, self.L), {self.L: "v"})
        self.assertEqual(armar("'{{s:%s}}'" % S, "a"), "'a'")
        self.assertEqual(armar('"{{d:%s}}"' % D, "a"), '"a"')


class Plantilla(unittest.TestCase):
    def test_marcador_fuera_de_comillas_o_en_otras(self):
        malos = [
            "$x = {{s:%s}}" % S,
            "$x = {{d:%s}}" % D,
            '$x = "{{s:%s}}"' % S,
            "$x = '{{d:%s}}'" % D,
            "$x = 'a' + {{s:%s}} + 'b'" % S,
            "$x = 'a'; # '{{s:%s}}'" % S,
            "# {{s:%s}}" % S,
            "$x = '{{x:%s}}'" % S,
            "$x = '{{%s}}'" % S,
            "$x = '{{s:no.existe}}'",
        ]
        for malo in malos:
            with self.subTest(malo=malo), self.assertRaises(ConfigError):
                plantillas.armar(malo, {S: "v", D: "v"})

    def test_el_error_dice_la_linea(self):
        with self.assertRaisesRegex(ConfigError, r"^acl\.ps1:3: "):
            plantillas.armar("uno\ndos\n$x = {{s:%s}}\n" % S, {S: "v"}, nombre="acl.ps1")

    def test_varios_marcadores_y_finales_de_linea(self):
        texto = "$a = '{{s:%s}}'; $b = \"{{d:%s}}\"\r\n$c = 'igual'\r\n" % (S, D)
        armado = plantillas.armar(texto, {S: "uno", D: "DOS"})
        self.assertEqual(armado, "$a = 'uno'; $b = \"DOS\"\r\n$c = 'igual'\r\n")
        self.assertEqual(plantillas.sha256(armado),
                         __import__("hashlib").sha256(armado.encode("utf-8")).hexdigest())

    def test_sin_marcadores_queda_igual(self):
        texto = "﻿# comentario con 'comillas\n'{{0}}' -f $x\n@{ a = 1 }\n"
        self.assertEqual(plantillas.armar(texto, {}), texto)

    def test_desde_la_configuracion_y_desde_un_archivo(self):
        config.reiniciar()
        try:
            config.registrar({"permisos": {"dominio_netbios": "EJEMPLO"}, "outlook": {"pc": {"carpeta_censo": "C\\x"}}})
            with tempfile.TemporaryDirectory() as tmp:
                ruta = os.path.join(tmp, "p.ps1.plantilla")
                with open(ruta, "w", encoding="utf-8", newline="") as fh:
                    fh.write("$d = \"{{d:%s}}\"\r\n$s = '{{s:%s}}'\r\n" % (D, S))
                self.assertEqual(plantillas.leer(ruta), "$d = \"EJEMPLO\"\r\n$s = 'C\\x'\r\n")
            config.registrar({})
            with self.assertRaises(ConfigError):
                plantillas.armar('$d = "{{d:%s}}"' % D)          # sin valor por defecto: falta
            self.assertEqual(plantillas.armar("$s = '{{s:%s}}'" % S), "$s = 'archivo\\censo'")
        finally:
            config.reiniciar()

    def test_solo_textos_y_enteros(self):
        self.assertEqual(plantillas.armar("$n = '{{s:captura.puerto}}'", {"captura.puerto": 993}), "$n = '993'")
        for malo in (True, ["a"], {"a": 1}, None):
            with self.subTest(malo=malo), self.assertRaises(ConfigError):
                plantillas.armar("$n = '{{s:captura.puerto}}'", {"captura.puerto": malo})
        with self.assertRaises(ConfigError):
            plantillas.armar("$n = '{{s:captura.puerto}}'", {})


class Tablas(unittest.TestCase):
    """`{{p:permisos.principales_conocidos}}` sola en una línea: una rama de `switch` por principal conocido."""
    T = "permisos.principales_conocidos"

    def test_una_rama_por_principal(self):
        texto = "switch ($n) {\n    {{p:%s}}\n    default { 0 }\n}\n" % self.T
        valores = {self.T: {"SYSTEM": "S-1-5-18", "Todos": "-513", "O'Brien": "S-1-5-9"}}
        self.assertEqual(plantillas.armar(texto, valores),
                         "switch ($n) {\n    'SYSTEM' { 'S-1-5-18' }\n    'Todos' { $dominioSid+'-513' }\n"
                         "    'O''Brien' { 'S-1-5-9' }\n    default { 0 }\n}\n")
        self.assertEqual(plantillas.armar("{{p:%s}}\r\n" % self.T, {self.T: {"A": "S-1"}}), "'A' { 'S-1' }\r\n")
        self.assertEqual(plantillas.armar("{{p:%s}}" % self.T, {self.T: {"A": "S-1"}}), "'A' { 'S-1' }\n")
        self.assertEqual(plantillas.armar("x\n{{p:%s}}\ny\n" % self.T, {self.T: {}}), "x\ny\n")

    def test_desde_la_configuracion(self):
        config.reiniciar()
        try:
            config.registrar({"permisos": {"principales_conocidos": {"A": "S-1"}}})
            self.assertEqual(plantillas.armar("{{p:%s}}\n" % self.T), "'A' { 'S-1' }\n")
            config.registrar({})
            self.assertEqual(plantillas.armar("{{p:%s}}\n" % self.T), "")          # el defecto es {}
        finally:
            config.reiniciar()

    def test_lo_que_no_se_puede_armar_es_error(self):
        for texto, valores in (("{{p:permisos.otra}}\n", {}), ("x {{p:%s}}\n" % self.T, {self.T: {"A": "S-1"}}),
                               ("{{p:%s}}\n" % self.T, {}), ("{{p:%s}}\n" % self.T, {self.T: ["A"]}),
                               ("{{p:%s}}\n" % self.T, {self.T: {"A": ""}}),
                               ("{{p:%s}}\n" % self.T, {self.T: {"A": "S-1\n-2"}}),
                               ("{{p:%s}}\n" % self.T, {self.T: {"A\x00": "S-1"}})):
            with self.subTest(texto=texto, valores=valores), self.assertRaises(ConfigError):
                plantillas.armar(texto, valores)


if __name__ == "__main__":
    unittest.main()
