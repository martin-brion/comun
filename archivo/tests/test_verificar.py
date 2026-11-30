"""verificar acceso: una muestra de rutas abierta con la identidad en curso, contra lo que dice el modelo en sombra.

La muestra se arma sin tocar el disco (pura); la apertura es un gancho (`abrir`) que acá se sustituye."""
import os
import sys
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

import test_ingerir as base  # noqa: E402  (el módulo, no sus clases: así no se descubren dos veces)
from archivo import config, ingerir, textos, verificar, vistas  # noqa: E402
from archivo.nucleo import modelo  # noqa: E402


class MuestraEsperado(unittest.TestCase):
    """Lo esperado para un `.eml` sigue el modelo de acceso: la dirección todo; lo propio; y lo colectivo ajeno solo si
    es mando medio. Los roles son los de `directorio.roles.*`, no literales."""

    BUCKETS = [{"bucket": "c1", "area": "colectivo", "identidades": ["ZZ"]},
               {"bucket": "r1", "area": "reservado", "identidades": ["ZZ"]}]
    FILAS = [{"bucket": "c1", "archivo": "store\\colectivo\\c1\\aa\\x.eml"},
             {"bucket": "r1", "archivo": "store\\reservado\\r1\\bb\\y.eml"}]

    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)

    def _muestra(self, rol, dobles=None):
        padron = {"dobles": {"YY": "tst-x"} if dobles is None else dobles}
        with mock.patch.object(verificar.vistas, "rol_de", return_value=rol), \
             mock.patch.object(verificar.vistas, "miembros_reales_por_bucket",
                               return_value={"c1": {"ZZ"}, "r1": {"ZZ"}}), \
             mock.patch.object(verificar.vistas, "identidades_con_vista", return_value=[]), \
             mock.patch.object(verificar, "_archivo_de_bucket",
                               side_effect=lambda b, filas: {"c1": self.FILAS[0]["archivo"],
                                                             "r1": self.FILAS[1]["archivo"]}[b]):
            return verificar.construir_muestra("YY", padron, self.BUCKETS, self.FILAS)

    def _esperado(self, rol):
        return {x["clase"]: x["esperado"] for x in self._muestra(rol) if x["clase"].startswith("eml_")}

    def test_mando_medio_lee_colectivo_ajeno_no_reservado_ajeno(self):
        self.assertEqual(self._esperado(modelo.ROL_MANDO_MEDIO),
                         {"eml_colectivo_ajeno": True, "eml_reservado_ajeno": False})

    def test_operativo_no_lee_lo_ajeno(self):
        self.assertEqual(self._esperado(modelo.ROL_OPERATIVO),
                         {"eml_colectivo_ajeno": False, "eml_reservado_ajeno": False})

    def test_direccion_lee_todo(self):
        self.assertEqual(self._esperado(modelo.ROL_DIRECCION),
                         {"eml_colectivo_ajeno": True, "eml_reservado_ajeno": True})

    def test_los_roles_son_los_de_modelo_y_no_literales(self):
        with mock.patch.object(modelo, "ROL_DIRECCION", "jefatura"), mock.patch.object(modelo, "ROL_MANDO_MEDIO", "medio"):
            self.assertEqual(self._esperado("jefatura"), {"eml_colectivo_ajeno": True, "eml_reservado_ajeno": True})
            self.assertEqual(self._esperado("medio"), {"eml_colectivo_ajeno": True, "eml_reservado_ajeno": False})
            self.assertEqual(self._esperado("operativo"), {"eml_colectivo_ajeno": False, "eml_reservado_ajeno": False})

    def test_indices_y_cuarentena(self):
        esperado = lambda rol: {x["clase"]: x["esperado"] for x in self._muestra(rol) if not x["clase"].startswith("eml_")}
        self.assertEqual(esperado(modelo.ROL_DIRECCION),
                         {"indice_reservado": True, "indice_colectivo": True, "cuarentena": True})
        self.assertEqual(esperado(modelo.ROL_MANDO_MEDIO),
                         {"indice_reservado": False, "indice_colectivo": True, "cuarentena": False})
        self.assertEqual(esperado(modelo.ROL_OPERATIVO),
                         {"indice_reservado": False, "indice_colectivo": False, "cuarentena": False})

    def test_sin_doble_rehusa_con_el_texto_de_la_instalacion_o_el_generico(self):
        with self.assertRaises(ValueError) as cm:
            self._muestra(modelo.ROL_OPERATIVO, dobles={})
        self.assertEqual(str(cm.exception), textos.t("verificar.sin_doble", como="YY"))
        self.assertIn("'YY' no tiene doble en el padrón", str(cm.exception))
        config.registrar({"textos": {"verificar.sin_doble": "sin doble para {como!r}"}})
        with self.assertRaises(ValueError) as cm:
            self._muestra(modelo.ROL_OPERATIVO, dobles={})
        self.assertEqual(str(cm.exception), "sin doble para 'YY'")

    def test_el_bucket_sin_fila_no_entra_a_la_muestra(self):
        self.assertEqual(verificar._archivo_de_bucket("r1", [{"bucket": "c1", "archivo": "a"}]), None)
        with mock.patch.object(verificar.vistas, "rol_de", return_value=modelo.ROL_DIRECCION), \
             mock.patch.object(verificar.vistas, "miembros_reales_por_bucket", return_value={"c1": set(), "r1": set()}), \
             mock.patch.object(verificar.vistas, "identidades_con_vista", return_value=[]):
            m = verificar.construir_muestra("YY", {"dobles": {"YY": "d"}}, self.BUCKETS, self.FILAS[:1])
        self.assertEqual([x["clase"] for x in m if x["clase"].startswith("eml_")], ["eml_colectivo_ajeno"])


class Evaluar(unittest.TestCase):
    MUESTRA = [{"clase": "a", "ruta_relativa": "x", "tipo": "archivo", "esperado": True},
               {"clase": "b", "ruta_relativa": "y", "tipo": "carpeta", "esperado": False},
               {"clase": "c", "ruta_relativa": "z", "tipo": "carpeta", "esperado": True}]

    def test_no_existe_nunca_es_discrepancia(self):
        resultados = {"x": "concedido", "y": "concedido", "z": "no_existe"}
        malas, sin = verificar.evaluar(self.MUESTRA, "/raiz", abrir=lambda ruta, tipo: resultados[ruta.name])
        self.assertEqual([m["clase"] for m in malas], ["b"])
        self.assertEqual(malas[0]["resultado"], "concedido")
        self.assertEqual([m["clase"] for m in sin], ["c"])

    def test_todo_como_se_espera(self):
        resultados = {"x": "concedido", "y": "denegado", "z": "concedido"}
        self.assertEqual(verificar.evaluar(self.MUESTRA, "/raiz", abrir=lambda r, t: resultados[r.name]), ([], []))

    def test_abrir_de_verdad(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "f.eml"), "wb"):
                pass
            os.mkdir(os.path.join(d, "c"))
            self.assertEqual(verificar._abrir_default(os.path.join(d, "f.eml"), "archivo"), "concedido")
            self.assertEqual(verificar._abrir_default(os.path.join(d, "c"), "carpeta"), "concedido")
            self.assertEqual(verificar._abrir_default(os.path.join(d, "no"), "archivo"), "no_existe")
            self.assertEqual(verificar._abrir_default(os.path.join(d, "no"), "carpeta"), "no_existe")
            with mock.patch.object(verificar.os, "scandir", side_effect=PermissionError):
                self.assertEqual(verificar._abrir_default(os.path.join(d, "c"), "carpeta"), "denegado")
            with mock.patch("builtins.open", side_effect=OSError("otro error")):
                with self.assertRaises(OSError):                 # un error ajeno no se camufla de discrepancia
                    verificar._abrir_default(os.path.join(d, "f.eml"), "archivo")


class ConStore(base.ConMundo):
    """El mundo con el lote ingerido: da `padron`, `buckets.json` e `indice_filas.jsonl` reales."""

    def setUp(self):
        super().setUp()
        codigo, _ = base.correr(ingerir, base.argv_lote(self.d))
        self.assertEqual(codigo, 0)
        t = f"{self.d}/trabajo"
        # el `store` queda sin publicar: lo que existe se crea a mano para el gancho
        self.argv = ["--raiz", f"{self.d}/store", "--padron", f"{self.d}/padron_correo.json",
                     "--buckets", f"{t}/buckets.json", "--filas", f"{t}/indice_filas.jsonl"]

    def correr(self, como, *extra, abrir=None):
        argv = ["acceso", "--como", como, *self.argv, *extra]
        if abrir is None:
            return base.correr(verificar, argv, escaner=None)
        original = verificar.evaluar
        with mock.patch.object(verificar, "evaluar", lambda muestra, raiz: original(muestra, raiz, abrir=abrir)):
            return base.correr(verificar, argv, escaner=None)


class Acceso(ConStore):
    def muestra(self, como):
        padron = modelo.cargar_padron(f"{self.d}/padron_correo.json")
        buckets = vistas.leer_buckets(self.argv[5])
        filas = vistas.leer_filas(self.argv[7])
        return verificar.construir_muestra(como, padron, buckets, filas)

    def test_todo_como_el_modelo_dice(self):
        # un gancho que concede exactamente lo que el modelo espera: sin discrepancias y código 0
        esperado = {x["ruta_relativa"]: x["esperado"] for x in self.muestra("BEA")}
        self.assertIn(True, esperado.values())
        self.assertIn(False, esperado.values())

        def abrir(ruta, tipo):
            rel = os.path.relpath(str(ruta), f"{self.d}/store")
            return "concedido" if esperado[rel] else "denegado"
        codigo, salida = self.correr("BEA", abrir=abrir)
        self.assertEqual(codigo, 0, salida)
        self.assertIn("sin discrepancias", salida)
        self.assertIn("--como BEA", salida)

    def test_con_discrepancias_sale_con_1(self):
        codigo, salida = self.correr("DAN", abrir=lambda ruta, tipo: "concedido")        # abre todo: sobra acceso
        self.assertEqual(codigo, 1)
        self.assertIn("DISCREPANCIAS para --como DAN (", salida)
        self.assertIn("esperado denegado, resultado concedido", salida)

    def test_lo_que_no_se_publico_se_informa_aparte(self):
        self.argv[1] = f"{self.d}/vacio"                       # un store sin nada publicado: todo da `no_existe`
        os.makedirs(self.argv[1])
        codigo, salida = self.correr("DAN")
        self.assertEqual(codigo, 0)
        self.assertIn("no existe todavía", salida)
        self.assertIn("sin poder probar", salida)

    def test_sin_doble_es_un_error_de_uso(self):
        with self.assertRaises(ValueError) as cm:
            self.correr("EVA")
        self.assertIn("'EVA' no tiene doble en el padrón", str(cm.exception))

    def test_la_muestra_por_clase(self):
        codigo, salida = self.correr("DAN", "--muestra", "1", abrir=lambda ruta, tipo: "no_existe")
        self.assertEqual(codigo, 0)
        self.assertLessEqual(salida.count(" ? "), 12)

    def test_la_ayuda_de_raiz_sale_de_los_textos(self):
        codigo, salida = base.correr(verificar, ["acceso", "--help"], escaner=None)
        self.assertEqual(codigo, 0)
        self.assertIn(textos.t("verificar.ayuda_raiz"), salida)

    def test_como_script_sale_con_lo_que_devuelve_main(self):
        with mock.patch.object(verificar, "main", return_value=1):
            with self.assertRaises(SystemExit) as cm:
                verificar.como_script()
        self.assertEqual(cm.exception.code, 1)

    def test_vistas_es_el_modulo_de_vistas(self):
        self.assertIs(verificar.vistas, vistas)


if __name__ == "__main__":
    unittest.main()
