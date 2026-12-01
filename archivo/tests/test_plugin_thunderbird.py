"""plugins.thunderbird: los proveedores `thunderbird` de `archivo.destino/1` y `archivo.comparacion/1` (CONTRATO §2.3,
§5.14), sobre el mundo inventado de `test_reconstruir` y el Thunderbird simulado de `mail`.

El camino entero: `arbol` -> `thunderbird` (ensayo, después `--aplicar`) -> `comparar` con las huellas de la casilla
-> `aprobar`. Y lo que la comparación tiene que ver: un mail que no llegó, uno que llegó distinto, una carpeta de más.
"""
import importlib
import json
import os
import sys
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(AQUI)), "mail", "tests"))

from archivo import extensiones as ext, puntos  # noqa: E402
import test_reconstruir as tr  # noqa: E402  (el módulo: así no se descubren dos veces sus clases)
from thunderbird_simulado import ThunderbirdSimulado, _carpeta  # noqa: E402

from mail import politicas  # noqa: E402
from mail.thunderbird.adaptador import Adaptador  # noqa: E402

RAIZ = "Clientes"       # una carpeta vacía del Thunderbird simulado: la restauración cuelga de ahí


class ConThunderbird(tr.Mundo):
    def setUp(self):
        super().setUp()
        politicas.registrar(None)
        self.addCleanup(politicas.registrar, None)
        self.r = tr.instalar(self, destino="thunderbird", comparacion="thunderbird")
        self.tb = ThunderbirdSimulado()
        self.dest = importlib.import_module("archivo.plugins.thunderbird.destino")
        p = mock.patch.object(self.dest, "_adaptador", lambda: Adaptador(transporte=self.tb))
        p.start()
        self.addCleanup(p.stop)
        rc, out, err = self.arbol_lote()
        self.assertEqual(rc, 0, out + err)

    def restaurar(self, *extra):
        return tr.correr(self.r, "thunderbird", "--arbol", self.ruta("arbol"), "--raiz", RAIZ, *extra)

    def comparar(self):
        return tr.correr(self.r, "comparar", "--arbol", self.ruta("arbol"), "--pst",
                         self.ruta("arbol/thunderbird.json"))

    def bajo_la_raiz(self):
        return sorted(c["ruta"] for c in self.tb.carpetas if c["id"].startswith("account1://Clientes/"))


class Validacion(ConThunderbird):
    def test_proveedores_declarados(self):
        self.assertIs(puntos.proveedor("destino"), self.dest)
        comp = puntos.proveedor("comparacion")
        self.assertEqual((self.dest.nombre, self.dest.origen_huellas, comp.nombre),
                         ("thunderbird", "thunderbird", "thunderbird"))
        self.assertEqual(self.dest.capacidades, frozenset({"restaurar", "huellas"}))
        self.assertEqual(list(self.dest.verbos), ["thunderbird"])
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "/thunderbird" in d], [])


class Restaurar(ConThunderbird):
    def test_el_ensayo_no_toca_la_casilla(self):
        antes = len(self.tb.mensajes)
        rc, out, err = self.restaurar()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("ENSAYO: no se importó nada", out)
        self.assertEqual(len(self.tb.mensajes), antes)
        self.assertEqual(self.bajo_la_raiz(), [])
        self.assertFalse(os.path.exists(self.ruta("arbol/thunderbird.json")))

    def test_aplicar_importa_y_deja_el_registro(self):
        rc, out, err = self.restaurar("--aplicar")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Restaurado: VERDE", out)
        reg = self.leer("arbol/thunderbird.json")
        self.assertTrue(reg["ok"] and reg["aplicar"])
        self.assertEqual((reg["cuenta"], reg["raiz"]), ("persona@ejemplo.test", [RAIZ]))
        self.assertEqual(reg["importar"]["totales"]["importados"], 4)       # R1 en dos carpetas, R2, E1
        nombres = {c["nombre"] for c in self.tb.carpetas if c["id"].startswith("account1://Clientes")}
        self.assertIn("Ventas ∕ Norte", nombres)                        # la `/` del nombre, como la deja mail
        self.assertIn("Vacía", nombres)                                      # la vacía del censo también
        # Repetir no duplica.
        rc, out, _ = self.restaurar("--aplicar")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.leer("arbol/thunderbird.json")["importar"]["totales"]["importados"], 0)

    def test_sin_thunderbird_es_un_error_del_destino(self):
        def cerrado():
            from mail.thunderbird import puente
            raise puente.PuenteAusente("Thunderbird no está abierto")
        with mock.patch.object(self.dest, "_adaptador", cerrado):
            rc, _, err = self.restaurar("--aplicar")
        self.assertEqual(rc, 2)
        self.assertIn("reconstruir.py thunderbird: ERROR -- Thunderbird (importar): PuenteAusente", err)


class Comparar(ConThunderbird):
    def test_restaurado_entero_da_verde_y_se_aprueba(self):
        self.restaurar("--aplicar")
        rc, out, err = self.comparar()
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Comparación: VERDE", out)
        comp = self.leer("arbol/comparacion.json")
        self.assertEqual(comp["huellas"]["origen"], "thunderbird")
        self.assertEqual((comp["totales"]["emparejados"], comp["totales"]["desvios"]), (4, 0))
        carpetas = {"/".join(c["niveles"]): c["estado"] for c in comp["carpetas"]}
        self.assertEqual(carpetas["Bandeja de entrada/Ventas / Norte"], "ok")   # `∕` vuelve a `/`
        rc, out, err = tr.correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst",
                                 self.ruta("arbol/thunderbird.json"), "--aprobado-por", "ANA")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(os.path.exists(self.ruta("arbol/aprobacion_regeneracion.json")))

    def test_un_mail_que_falta_o_que_llego_distinto_es_un_desvio(self):
        self.restaurar("--aplicar")
        bandeja = next(c["id"] for c in self.tb.carpetas if c["ruta"] == "/Clientes/Bandeja de entrada")
        ids = sorted(i for i, m in self.tb.mensajes.items() if m["carpeta"] == bandeja)
        del self.tb.mensajes[ids[0]]
        crudo = self.tb.mensajes[ids[1]]["eml"]
        self.tb.mensajes[ids[1]]["eml"] = crudo.replace(b"Subject: ", b"Subject: Cambiado ", 1)
        rc, out, _ = self.comparar()
        self.assertNotEqual(rc, 0, out)
        comp = self.leer("arbol/comparacion.json")
        self.assertFalse(comp["verde"])
        self.assertEqual(comp["desvios"].get("asunto"), 1, comp["desvios"])
        self.assertEqual(comp["desvios"].get("faltante"), 1, comp["desvios"])
        self.assertEqual(comp["desvios"].get("conteo_carpeta"), 1, comp["desvios"])

    def test_una_carpeta_por_defecto_vacia_es_una_regla_y_no_rompe(self):
        # Como queda una casilla real restaurada en su raíz: al lado del árbol, las carpetas por defecto vacías.
        self.restaurar("--aplicar")
        self.tb.carpetas.append(_carpeta("account1://Clientes/Papelera", "account1", "Papelera", "/Clientes/Papelera",
                                         ["trash"], "account1://Clientes", 2))
        rc, out, err = self.comparar()
        self.assertEqual(rc, 0, out + err)
        comp = self.leer("arbol/comparacion.json")
        self.assertTrue(comp["verde"])
        self.assertEqual(comp["reglas"], {"carpeta_por_defecto_pst": 1})
        self.assertIn("casilla de Thunderbird", comp["reglas_descripcion"]["carpeta_por_defecto_pst"])

    def test_aprobar_vuelve_a_mirar_la_casilla(self):
        self.restaurar("--aplicar")
        rc, out, err = self.comparar()
        self.assertEqual(rc, 0, out + err)
        bandeja = next(c["id"] for c in self.tb.carpetas if c["ruta"] == "/Clientes/Bandeja de entrada")
        del self.tb.mensajes[next(i for i, m in self.tb.mensajes.items() if m["carpeta"] == bandeja)]
        rc, out, err = tr.correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst",
                                 self.ruta("arbol/thunderbird.json"), "--aprobado-por", "ANA")
        self.assertNotEqual(rc, 0, out + err)
        self.assertIn("cambió desde que se comparó", out + err)
        self.assertFalse(os.path.exists(self.ruta("arbol/aprobacion_regeneracion.json")))

    def test_un_registro_de_ensayo_no_compara(self):
        self.restaurar()
        with open(self.ruta("arbol/thunderbird.json"), "w", encoding="utf-8") as fh:
            json.dump({"aplicar": False, "cuenta": "persona@ejemplo.test", "importar": {}}, fh)
        rc, _, err = self.comparar()
        self.assertEqual(rc, 2)
        self.assertIn("es de un ensayo", err)


class Descartes(unittest.TestCase):
    """Un mail del árbol que `mail importar` toma por repetido de otro del árbol no queda «ok» (CONTRATO §5.14)."""

    def setUp(self):
        self.dest = importlib.import_module("archivo.plugins.thunderbird.destino")

    def test_un_descarte_es_un_error(self):
        inf = self.dest._con_descartes({"ok": True, "errores": [], "totales": {"en_arbol": 2, "ya_estan": 0,
                                                                              "importados": 1, "repetidos": 1}})
        self.assertFalse(inf["ok"])
        self.assertIn("1 mail(s) del árbol quedarían afuera", inf["errores"][0])

    def test_sin_descartes_no_cambia(self):
        inf = {"ok": True, "errores": [], "totales": {"en_arbol": 3, "ya_estan": 1, "entrarian": 2}}
        self.assertIs(self.dest._con_descartes(inf), inf)


class Reglas(unittest.TestCase):
    """Toda regla que el motor anota por su cuenta tiene descripción con cada comparación (CONTRATO §2.3)."""

    def test_las_reglas_del_motor_tienen_descripcion_en_cada_comparacion(self):
        import re
        with open(os.path.join(os.path.dirname(AQUI), "archivo", "reconstruir.py"), encoding="utf-8") as fh:
            del_motor = set(re.findall(r'anotar\("[a-z_]+", "([a-z_]+)"', fh.read()))
        self.assertIn("carpeta_por_defecto_pst", del_motor)
        for nombre in ("outlook", "thunderbird"):
            with self.subTest(comparacion=nombre):
                comp = importlib.import_module(f"archivo.plugins.{nombre}.comparacion")
                r = importlib.import_module("archivo.reconstruir")
                self.assertEqual(del_motor - set(dict(comp.reglas(), **r._REGLAS_MOTOR)), set())


class Traduccion(unittest.TestCase):
    """De las carpetas de Thunderbird a las del árbol (CONTRATO §5.14)."""

    def setUp(self):
        self.dest = importlib.import_module("archivo.plugins.thunderbird.destino")

    def reg(self, *filas):
        return {"importar": {"carpetas": [{"niveles": n, "especial": u, "destino": d} for n, u, d in filas]}}

    def test_la_especial_fusionada_vuelve_al_nombre_del_arbol(self):
        t = self.dest._traductor(self.reg((["Elementos enviados"], "sent", "Enviados"),
                                          (["Elementos enviados", "Obras"], None, None)))
        self.assertEqual(t(["Enviados", "Obras"]), ["Elementos enviados", "Obras"])
        self.assertEqual(t(["Papelera"]), ["Papelera"])

    def test_la_barra_vuelve(self):
        t = self.dest._traductor(self.reg())
        self.assertEqual(t(["Ventas ∕ Norte", "a∕b"]), ["Ventas / Norte", "a/b"])

    def test_dos_fusionadas_en_la_misma_especial_no_se_adivinan(self):
        t = self.dest._traductor(self.reg((["Elementos enviados"], "sent", "Enviados"),
                                          (["Enviados viejos"], "sent", "Enviados")))
        self.assertEqual(t(["Enviados"]), ["Enviados"])


if __name__ == "__main__":
    unittest.main()
