"""nucleo.modelo: identidades, cadena, area, buckets y grupos sobre un padrón inventado; los roles y prefijos salen de
la configuración (`directorio.*`)."""
import importlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config  # noqa: E402
from archivo.nucleo import modelo  # noqa: E402

BS = chr(92)


def persona(sam, jefe=None, casillas=(), **campos):
    return dict({"sam": sam, "nombre": sam, "casillas": list(casillas), "jefe": jefe, "activo": True}, **campos)


def padron(direccion="direccion", mando="mando_medio", prefijo="DL-"):
    crudo = {
        "generado": "2026-01-01T00:00:00Z", "dominios_propios": ["ejemplo.test"],
        "personas": [persona("ANA", None, ["ana@ejemplo.test"], **{direccion: True}),
                     persona("BEA", "ANA", ["bea@ejemplo.test"], **{mando: True}),
                     persona("DAN", "BEA", ["dan@ejemplo.test"]),
                     persona("EVA", "BEA", ["eva@ejemplo.test"], cuenta_ad=False)],
        "listas": [{"id": prefijo + "TODOS", "casilla": "todos@ejemplo.test", "miembros": ["DAN", "EVA"]},
                   {"id": prefijo + "VACIA", "casilla": "vacia@ejemplo.test", "miembros": None}],
        "dobles": {"dan": "tst-dan"}, "externas": ["rep@ejemplo.test"], "sistema": ["avisos@ejemplo.test"],
    }
    crudo["hash"] = modelo.hash_padron(crudo)
    return modelo.verificar_padron(crudo)


class Modelo(unittest.TestCase):
    def setUp(self):
        self.p = padron()

    def test_identidades(self):
        f = lambda d: modelo.identidad_de(d, self.p)
        self.assertEqual(f("Dan <DAN@Ejemplo.Test>"), "DAN")
        self.assertEqual(f("todos@ejemplo.test"), "DL-TODOS")
        self.assertEqual(f("x@cliente.test"), modelo.EXTERNA)
        self.assertEqual(f("rep@ejemplo.test"), modelo.EXTERNA)
        self.assertEqual(f("avisos@ejemplo.test"), modelo.SISTEMA)
        self.assertEqual(f("nadie@ejemplo.test"), modelo.DESCONOCIDA)
        self.assertEqual(f(""), modelo.EXTERNA)

    def test_cadena(self):
        self.assertEqual(modelo.cadena("DAN", self.p), ["DAN", "BEA"])
        self.assertEqual(modelo.cadena("ANA", self.p), [])
        self.assertEqual(modelo.cadena("DL-TODOS", self.p), ["DAN", "BEA", "EVA"])
        self.assertIsNone(modelo.cadena("DL-VACIA", self.p))
        self.assertIsNone(modelo.cadena("DL-NO", self.p))

    def test_roles(self):
        self.assertEqual(modelo.identidades_con_rol("direccion", self.p), ["ANA"])
        self.assertEqual(modelo.identidades_con_rol("mando_medio", self.p), ["BEA"])
        self.assertEqual(modelo._rol("DAN", self.p), "operativo")
        self.assertEqual(modelo._rol("DL-TODOS", self.p), "lista")
        self.assertEqual(modelo._rol("ZZZ", self.p), "desconocida")

    def test_area(self):
        def area(**c):
            part = modelo.participantes(padron=self.p, **c)
            return modelo.area(part, modelo.valvula(padron=self.p, **c), self.p)
        self.assertEqual(area(de="bea@ejemplo.test", para=["ana@ejemplo.test"], dueno="ana@ejemplo.test"), "reservado")
        self.assertEqual(area(de="dan@ejemplo.test", para=["eva@ejemplo.test"], dueno="dan@ejemplo.test"), "colectivo")
        self.assertEqual(area(de="dan@ejemplo.test", para=["x@cliente.test"], dueno="dan@ejemplo.test"), "colectivo")
        self.assertEqual(area(de="dan@ejemplo.test", para=["nadie@ejemplo.test"], dueno="dan@ejemplo.test"),
                         "reservado")
        marca = [{"sensitivity": 2, "de": "dan@ejemplo.test"}]
        self.assertEqual(area(de="dan@ejemplo.test", para=["eva@ejemplo.test"], dueno="dan@ejemplo.test",
                              marcas=marca), "reservado")

    def test_buckets_y_grupos(self):
        self.assertEqual(modelo.bucket_id("colectivo", ["B", "A", "A"]), modelo.bucket_id("colectivo", ["A", "B"]))
        self.assertEqual(len(modelo.bucket_id("reservado", [])), 12)
        self.assertEqual(modelo.grupos_de_bucket(["ANA", "DAN", "BEA"], self.p), ["lectores-BEA", "lectores-DAN"])
        self.assertEqual(modelo.miembros_grupo("DAN", False, self.p), ["DAN", "BEA"])
        self.assertEqual(modelo.miembros_grupo("EVA", False, self.p), ["BEA"])
        self.assertEqual(modelo.miembros_grupo("DAN", True, self.p), ["tst-dan"])
        self.assertEqual(modelo.miembros_grupo("DL-VACIA", True, self.p), [])

    def test_fila(self):
        b = modelo.bucket_id("colectivo", ["DAN"])
        clave = "ab" + "c" * 62
        fila = {"area": "colectivo", "bucket": b, "identidades": ["DAN"],
                "archivo": "store" + BS + "colectivo" + BS + b + BS + "ab" + BS + clave + ".eml"}
        self.assertIsNone(modelo.incoherencia_de_fila(clave, fila))
        self.assertIn("area", modelo.incoherencia_de_fila(clave, dict(fila, area="reservado")))
        self.assertIn("bucket", modelo.incoherencia_de_fila(clave, dict(fila, bucket="otro")))
        self.assertIn("fuera", modelo.incoherencia_de_fila(clave, dict(fila, archivo="x" + BS + "y.eml")))
        self.assertEqual(modelo.ubicacion_de_fila(fila["archivo"].replace(BS, "/")), ("colectivo", b, "ab", clave + ".eml"))
        self.assertIsNone(modelo.ubicacion_de_fila(None))

    def test_padron_roto(self):
        crudo = dict(self.p)
        self.assertEqual(modelo.hash_padron(crudo), self.p["hash"])
        with self.assertRaises(ValueError):
            modelo.verificar_padron(dict(crudo, hash="mal"))
        with self.assertRaisesRegex(ValueError, "no esta indexado"):
            modelo.identidad_de("dan@ejemplo.test", {"personas": []})

    def test_cargar_padron(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "p.json")
            crudo = {k: v for k, v in self.p.items() if not k.startswith("_")}
            with open(ruta, "w", encoding="utf-8") as fh:
                json.dump(crudo, fh)
            self.assertEqual(sorted(modelo.cargar_padron(ruta)["_personas"]), ["ANA", "BEA", "DAN", "EVA"])


class ConConfiguracion(unittest.TestCase):
    """Los roles, los campos y los prefijos salen de `directorio.*` y se leen al importar el módulo."""

    def tearDown(self):
        config.reiniciar()
        importlib.reload(modelo)

    def test_otra_instalacion(self):
        config.registrar({"directorio": {"roles": {"direccion": {"id": "socio", "campo": "socio"},
                                                    "mando_medio": {"id": "mm", "campo": "mm"},
                                                    "operativo": {"id": "op"}},
                                         "prefijo_lista": "L-", "prefijo_grupo": "G-"}})
        importlib.reload(modelo)
        p = padron(direccion="socio", mando="mm", prefijo="L-")
        self.assertEqual(modelo.identidades_con_rol("socio", p), ["ANA"])
        self.assertEqual(modelo.identidades_con_rol("mm", p), ["BEA"])
        self.assertEqual(modelo._rol("DAN", p), "op")
        self.assertEqual(modelo._rol("L-TODOS", p), "lista")
        self.assertEqual(modelo.cadena("L-TODOS", p), ["DAN", "BEA", "EVA"])
        self.assertEqual(modelo.grupos_de_bucket(["ANA", "DAN"], p), ["G-DAN"])


if __name__ == "__main__":
    unittest.main()
