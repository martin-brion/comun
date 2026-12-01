"""baja: sacar un mensaje de todos los lugares del store (el `.eml`, los registros, los shards del índice y de las vistas).

Parte del mundo de `test_ingerir` (ocho mensajes, tres se guardan) con el índice y las vistas ya publicados."""
import contextlib
import json
import os
import sqlite3
import sys
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

import test_ingerir as base  # noqa: E402  (el módulo, no sus clases: así no se descubren dos veces)
from archivo import baja, config, ingerir, textos, vistas  # noqa: E402
from archivo.nucleo import lock_store, store_fs  # noqa: E402


class ConStore(base.ConMundo):
    """El mundo con el lote L1 ingerido y sus índices y vistas publicados en `self.store`."""

    def setUp(self):
        super().setUp()
        config.registrar({"proveedores": {"almacen": "local"}})
        # lo mismo que hace `ingesta_viva`: aplicar la ingesta al store y publicar lo que sale de ella
        self.store = f"{self.d}/store"
        codigo, _ = base.correr(ingerir, base.argv_lote(self.d, trabajo="trabajo_aplicado") +
                                ["--store", self.store, "--aplicar", "--permitir-store-local"])
        self.assertEqual(codigo, 0)
        t = f"{self.d}/trabajo_aplicado"
        codigo, _ = base.correr(vistas, ["--filas", f"{t}/indice_filas.jsonl", "--buckets", f"{t}/buckets.json",
                                         "--padron", f"{self.d}/padron_correo.json", "--salida", f"{self.d}/salida",
                                         "--publicar", self.store, "--permitir-no-unc"])
        self.assertEqual(codigo, 0)

    def baja(self, *claves, aplicar=False, trabajo=None):
        argv = ["--raiz", self.store, "--trabajo", trabajo or f"{self.d}/trabajo_baja"]
        for c in claves:
            argv += ["--clave", c]
        return base.correr(baja, argv + (["--aplicar"] if aplicar else []), escaner=None)

    def registro(self):
        return base.claves(f"{self.store}/_log/registro.sqlite")

    def en_shards(self, clave):
        """Los shards de índice y de vistas (vigentes o no) que todavía tienen `clave`."""
        quedan = []
        for carpeta in ("_indice", "_vistas"):
            for raiz, _, archivos in os.walk(f"{self.store}/{carpeta}"):
                for nombre in archivos:
                    if nombre.endswith(".sqlite"):
                        with contextlib.closing(sqlite3.connect(os.path.join(raiz, nombre))) as con:
                            if con.execute("SELECT 1 FROM mensajes WHERE clave = ?", (clave,)).fetchone():
                                quedan.append(os.path.relpath(os.path.join(raiz, nombre), self.store))
        return quedan


class Ensayo(ConStore):
    def test_ubica_y_no_escribe(self):
        [(clave, archivo), *_] = self.registro()
        antes = base.arbol(self.store)
        codigo, salida = self.baja(clave)
        self.assertIsNone(codigo)
        self.assertEqual(base.arbol(self.store), antes)
        self.assertFalse(os.path.exists(f"{self.d}/trabajo_baja"))
        self.assertIn("== ubicación de 1 clave(s)", salida)
        self.assertIn("  eml        ", salida)
        self.assertIn("  registro   _log\\registro.sqlite (1)", salida)
        self.assertIn("-> versión nueva sin la clave", salida)
        self.assertIn(textos.t("baja.fuera_del_fileserver"), salida)
        self.assertTrue(salida.rstrip().endswith("ENSAYO: no se escribió nada. Repetir con --aplicar."))

    def test_una_clave_que_no_esta(self):
        codigo, salida = self.baja("a" * 64)
        self.assertIsNone(codigo)
        self.assertTrue(salida.rstrip().endswith("(no está en el store)"))
        self.assertNotIn("ENSAYO", salida)

    def test_la_clave_es_el_sha256_completo(self):
        for mala in ("corta", "g" * 64, "a" * 63):
            codigo, _ = self.baja(mala)
            self.assertEqual(codigo, "baja.py: --clave es el sha256 completo (64 hex)")

    def test_la_clave_se_normaliza_a_minusculas_y_sin_espacios(self):
        [(clave, _), *_] = self.registro()
        codigo, salida = self.baja(f" {clave.upper()} ")
        self.assertIsNone(codigo)
        self.assertIn("== ubicación de 1 clave(s)", salida)

    def test_la_ayuda_de_raiz_es_el_texto_generico_o_el_de_la_instalacion(self):
        for texto in (None, "raíz propia del store"):
            config.reiniciar()
            if texto:
                config.registrar({"textos": {"baja.ayuda_raiz": texto}})
            self.assertEqual(textos.t("baja.ayuda_raiz"), texto or "raíz del store")


class Aplicar(ConStore):
    def test_saca_la_clave_de_todos_lados_y_deja_constancia(self):
        [(clave, archivo), *resto] = self.registro()
        self.assertTrue(self.en_shards(clave))
        eml = store_fs.en_raiz(self.store, archivo)
        self.assertTrue(os.path.isfile(eml))
        codigo, salida = self.baja(clave, aplicar=True)
        self.assertIsNone(codigo, salida)
        self.assertFalse(os.path.exists(eml))
        self.assertEqual(self.registro(), resto)
        self.assertEqual(self.en_shards(clave), [])
        self.assertIn("== relectura: sin rastros en el store", salida)
        self.assertIn("== cuadre registro <-> índice: OK", salida)
        [fila] = base.leer_jsonl(f"{self.store}/_log/bajas.jsonl")
        self.assertEqual(set(fila), {"clave", "fecha", "por"})      # nada del contenido
        self.assertEqual(fila["clave"], clave)
        self.assertFalse(os.path.exists(f"{self.d}/trabajo_baja/nuevo"))      # copias con contenido: no quedan
        self.assertFalse(os.path.exists(f"{self.store}/_log/ingesta.lock"))

    def test_los_demas_mensajes_siguen_donde_estaban(self):
        [(clave, _), *resto] = self.registro()
        self.baja(clave, aplicar=True)
        for otra, archivo in resto:
            self.assertTrue(os.path.isfile(store_fs.en_raiz(self.store, archivo)))
            self.assertTrue(self.en_shards(otra))

    def test_publica_una_version_nueva_y_borra_la_vieja(self):
        [(clave, _), *_] = self.registro()
        antes = {}
        for carpeta in ("_indice/colectivo", "_indice/reservado"):
            ruta = f"{self.store}/{carpeta}/current.json"
            if os.path.exists(ruta):
                antes[carpeta] = base.leer_json(ruta)
        self.baja(clave, aplicar=True)
        tocadas = 0
        for carpeta, viejo in antes.items():
            nuevo = base.leer_json(f"{self.store}/{carpeta}/current.json")
            if nuevo["shards"] != viejo["shards"]:
                tocadas += 1
                self.assertEqual(nuevo["version"], vistas.version_siguiente(viejo))
                for anio, nombre in viejo["shards"].items():
                    if nuevo["shards"][anio] != nombre:
                        self.assertFalse(os.path.exists(f"{self.store}/{carpeta}/{nombre}"))
                        self.assertTrue(os.path.exists(f"{self.store}/{carpeta}/{nuevo['shards'][anio]}"))
        self.assertGreaterEqual(tocadas, 1)

    def test_varias_claves_y_repetir_no_hace_nada(self):
        claves = [c for c, _ in self.registro()][:2]
        codigo, salida = self.baja(*claves, aplicar=True)
        self.assertIsNone(codigo, salida)
        self.assertEqual(len(self.registro()), 1)
        self.assertEqual([f["clave"] for f in base.leer_jsonl(f"{self.store}/_log/bajas.jsonl")], sorted(claves))
        codigo, salida = self.baja(*claves, aplicar=True)
        self.assertIsNone(codigo)
        self.assertTrue(salida.rstrip().endswith("(no está en el store)"))
        self.assertEqual(len(base.leer_jsonl(f"{self.store}/_log/bajas.jsonl")), 2)

    def test_un_registro_de_respaldo_tambien_se_limpia(self):
        [(clave, _), *_] = self.registro()
        respaldo = f"{self.store}/_log/registro_antes.sqlite"
        with open(f"{self.store}/_log/registro.sqlite", "rb") as a, open(respaldo, "wb") as b:
            b.write(a.read())
        codigo, salida = self.baja(clave, aplicar=True)
        self.assertIsNone(codigo, salida)
        self.assertIn("registro_antes.sqlite", salida)
        self.assertEqual([c for c, _ in base.claves(respaldo)].count(clave), 0)

    def test_con_el_lock_de_otro_rehusa_sin_tocar_nada(self):
        [(clave, _), *_] = self.registro()
        os.makedirs(f"{self.store}/_log", exist_ok=True)
        with open(f"{self.store}/_log/ingesta.lock", "w", encoding="utf-8") as fh:
            json.dump({"dueno": "otro.test:alguien", "host": "otro.test", "pid": 99, "proceso": "backfill",
                       "tomado": "2999-01-01T00:00:00+00:00", "refrescado": "2999-01-01T00:00:00+00:00"}, fh)
        antes = base.arbol(self.store)
        with self.assertRaises(lock_store.LockOcupado):
            self.baja(clave, aplicar=True)
        self.assertEqual(base.arbol(self.store), antes)

    def test_lo_que_devuelve_validar_raiz_se_ignora_como_en_la_herramienta_en_uso(self):
        """Un hueco conocido que no se corrige en el porte (cambiaría el comportamiento): `validar_raiz` rehúsa la raíz y
        la baja sigue igual."""
        [(clave, _), *_] = self.registro()
        with mock.patch.object(store_fs, "validar_raiz", return_value="no es la raíz") as v:
            codigo, salida = self.baja(clave, aplicar=True)
        v.assert_called_once()
        self.assertIsNone(codigo, salida)
        self.assertNotIn(clave, [c for c, _ in self.registro()])

    def test_si_queda_algo_sale_con_1(self):
        [(clave, _), *_] = self.registro()
        real, llamadas = baja.ubicar, []

        def ubicar(raiz, claves):
            plan = real(raiz, claves)
            llamadas.append(1)
            if len(llamadas) >= 3:                          # la relectura final: simula que algo quedó
                plan["registros"] = {"registro.sqlite": sorted(claves)}
            return plan
        with mock.patch.object(baja, "ubicar", ubicar):
            codigo, salida = self.baja(clave, aplicar=True)
        self.assertEqual(codigo, 1)
        self.assertIn("== relectura: QUEDAN", salida)

    def test_como_script_no_usa_lo_que_devuelve_main(self):
        with mock.patch.object(baja, "main", return_value=5) as m:
            self.assertIsNone(baja.como_script())
        m.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
