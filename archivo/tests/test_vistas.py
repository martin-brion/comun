"""vistas: shards del índice por área y año, vistas personales y su publicación (completa, incremental, materializar).

Parte de la salida de `ingerir` sobre el mundo inventado de `test_ingerir` (ocho mensajes: tres se guardan, dos de ellos
en el área reservada). Las funciones de armado y de corrida son las de ese archivo."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

import test_ingerir as base  # noqa: E402  (el módulo, no sus clases: así no se descubren dos veces)
from archivo import config, ingerir, vistas  # noqa: E402
from archivo.nucleo import lock_store, modelo  # noqa: E402

DOM = base.DOM


class ConLote(base.ConMundo):
    """El mundo con el lote L1 ya clasificado (`trabajo/`)."""

    def setUp(self):
        super().setUp()
        codigo, _ = base.correr(ingerir, base.argv_lote(self.d))
        self.assertEqual(codigo, 0)
        self.t = f"{self.d}/trabajo"
        self.padron = f"{self.d}/padron_correo.json"
        self.store = f"{self.d}/store"

    def vistas(self, *argv):
        return base.correr(vistas, list(argv))

    def local(self, salida, *extra, filas=None, buckets=None):
        t = filas or self.t
        return self.vistas("--filas", f"{t}/indice_filas.jsonl", "--buckets", f"{buckets or t}/buckets.json",
                           "--padron", self.padron, "--salida", f"{self.d}/{salida}", *extra)

    def publicar(self, salida, *extra, **kw):
        return self.local(salida, "--publicar", self.store, "--permitir-no-unc", *extra, **kw)

    def shard(self, carpeta, anio="2026"):
        actual = base.leer_json(f"{self.store}/{carpeta}/current.json")
        return f"{self.store}/{carpeta}/{actual['shards'][anio]}"

    def asuntos(self, carpeta):
        with contextlib.closing(sqlite3.connect(self.shard(carpeta))) as con:
            return sorted(r[0] for r in con.execute("SELECT asunto FROM mensajes"))

    def buscar(self, carpeta, palabra):
        with contextlib.closing(sqlite3.connect(self.shard(carpeta))) as con:
            return sorted(r[0] for r in con.execute(
                "SELECT m.asunto FROM texto JOIN mensajes m ON m.rowid = texto.rowid WHERE texto MATCH ?", (palabra,)))

    def segundo_lote(self):
        dup = self.m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "Reunion de equipo", fecha=base.FECHA)
        nuevo = self.m.mensaje(f"eva@{DOM}", f"dan@{DOM}", "Del segundo lote", fecha=base.FECHA)
        self.m.lote_pst("lotes/L2.tar", [("Bandeja de entrada", dup), ("Bandeja de entrada", nuevo)], lote="L2")


# ---------------------------------------------------------------------------- las reglas, sobre el padrón
class Reglas(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        self.padron = modelo.verificar_padron(self._crudo())

    @staticmethod
    def _crudo(**cambios):
        p = lambda sam, jefe=None, **c: dict({"sam": sam, "nombre": sam, "casillas": [f"{sam.lower()}@{DOM}"],  # noqa: E731
                                              "jefe": jefe, "activo": True}, **c)
        crudo = {"generado": "2026-01-14T00:00:00+00:00", "dominios_propios": [DOM],
                 "personas": [p("ANA", direccion=True), p("BEA", "ANA", mando_medio=True), p("DAN", "BEA"),
                              p("EVA", "BEA", cuenta_ad=False), p("FER", "BEA", activo=False)],
                 "listas": [], "dobles": {"BEA": "tst-bea", "DAN": "tst-dan"}, "externas": [], "sistema": [],
                 "overrides": []}
        crudo.update(cambios)
        crudo["hash"] = modelo.hash_padron(crudo)
        return crudo

    def test_rol_de(self):
        self.assertEqual([vistas.rol_de(s, self.padron) for s in ("ANA", "BEA", "DAN")],
                         ["direccion", "mando_medio", "operativo"])

    def test_quien_recibe_vista(self):
        self.assertEqual(vistas.identidades_con_vista(self.padron, False), ["BEA", "DAN"],
                         "la dirección no tiene vista; sin cuenta en el directorio o inactiva, tampoco")
        self.assertEqual(vistas.identidades_con_vista(self.padron, True), ["BEA", "DAN"])
        sin_doble = modelo.verificar_padron(self._crudo(dobles={"DAN": "tst-dan"}))
        self.assertEqual(vistas.identidades_con_vista(sin_doble, True), ["DAN"])

    def test_cuenta_que_lee_la_vista(self):
        self.assertEqual(vistas.cuenta_acl_vista("DAN", self.padron, False), "DAN")
        self.assertEqual(vistas.cuenta_acl_vista("DAN", self.padron, True), "tst-dan")
        self.assertIsNone(vistas.cuenta_acl_vista("EVA", self.padron, True))
        config.registrar({"directorio": {"plantilla_cuenta_vista": "U-{sam}-M"}})
        self.assertEqual(vistas.cuenta_acl_vista("DAN", self.padron, False), "U-DAN-M")
        self.assertEqual(vistas.cuenta_acl_vista("DAN", self.padron, True), "tst-dan", "el doble no lleva plantilla")

    def test_filas_para_vista(self):
        filas = [{"bucket": "b1", "area": "colectivo", "clave": "1"}, {"bucket": "b1", "area": "reservado", "clave": "2"},
                 {"bucket": "b2", "area": "reservado", "clave": "3"}]
        miembros = {"b1": {"BEA", "DAN"}, "b2": {"DAN"}}
        claves = lambda sam, rol: [f["clave"] for f in vistas.filas_para_vista(sam, rol, filas, miembros)]  # noqa: E731
        self.assertEqual(claves("DAN", "operativo"), ["1", "2", "3"])
        self.assertEqual(claves("BEA", "mando_medio"), ["2"], "un mando medio ve solo lo reservado de su cadena")
        self.assertEqual(claves("EVA", "operativo"), [])

    def test_miembros_reales_por_bucket(self):
        self.assertEqual(vistas.identidades_no_socio(["ANA", "DAN"], self.padron), ["DAN"])
        self.assertEqual(vistas.miembros_reales_bucket(["ANA", "DAN"], self.padron), {"DAN", "BEA"})
        self.assertEqual(vistas.miembros_reales_por_bucket([{"bucket": "x", "identidades": ["DAN"]}], self.padron),
                         {"x": {"DAN", "BEA"}})

    def test_roles_de_la_instalacion(self):
        """Los nombres de los roles y los campos del padrón salen de `directorio.roles.*` al importar el módulo."""
        crudo = self._crudo()
        for persona in crudo["personas"]:
            if "direccion" in persona:
                persona["socio"] = persona.pop("direccion")
            if "mando_medio" in persona:
                persona["mm"] = persona.pop("mando_medio")
        crudo["hash"] = modelo.hash_padron(crudo)
        configuracion = {"directorio": {"roles": {"direccion": {"id": "socio", "campo": "socio"},
                                                  "mando_medio": {"id": "mm", "campo": "mm"}},
                                        "prefijo_grupo": "FS-Correo-", "plantilla_cuenta_vista": "FS-U-{sam}-M"}}
        codigo = ("import json, sys\n"
                  "from archivo import vistas\nfrom archivo.nucleo import modelo\n"
                  "padron = modelo.verificar_padron(json.load(open(sys.argv[1], encoding='utf-8')))\n"
                  "print(json.dumps([[vistas.rol_de(s, padron) for s in ('ANA', 'BEA', 'DAN')], vistas.PREFIJO_GRUPO,\n"
                  "                  vistas.cuenta_acl_vista('DAN', padron, False),\n"
                  "                  vistas.identidades_no_socio(['DAN'], padron)]))")
        with tempfile.TemporaryDirectory() as d:
            for nombre, dato in (("padron.json", crudo), ("config.json", configuracion)):
                with open(os.path.join(d, nombre), "w", encoding="utf-8") as fh:
                    json.dump(dato, fh)
            entorno = dict(os.environ, ARCHIVO_CONFIG=os.path.join(d, "config.json"), PYTHONDONTWRITEBYTECODE="1",
                           PYTHONIOENCODING="utf-8",
                           PYTHONPATH=os.pathsep.join([os.path.dirname(AQUI), os.path.join(os.path.dirname(AQUI), "..", "mail")]))
            r = subprocess.run([sys.executable, "-B", "-c", codigo, os.path.join(d, "padron.json")], env=entorno,
                               capture_output=True, text=True, cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["socio", "mm", "operativo"], "FS-Correo-", "FS-U-DAN-M",
                                                ["DAN"]])


# --------------------------------------------------------------------------------------- armado en local
class Local(ConLote):
    def test_vistas_y_shards_en_local(self):
        codigo, salida = self.local("v")
        self.assertEqual(codigo, 0, salida)
        self.assertIn("3 vista(s) (produccion), 2 area(s) de indice", salida)
        self.assertIn("(sin --publicar: nada copiado al fileserver)", salida)
        carpetas = sorted(os.listdir(f"{self.d}/v/_vistas"))
        self.assertEqual(carpetas, ["BEA", "DAN", "EVA"])
        for area in ("colectivo", "reservado"):
            self.assertEqual(sorted(os.listdir(f"{self.d}/v/_indice/{area}")), ["2026.sqlite", "current.json"])
        listado = base.leer_json(f"{self.d}/v/vistas.json")
        self.assertEqual([(v["sam"], v["rol"], v["n"], v["cuenta_acl"]) for v in listado["vistas"]],
                         [("BEA", "mando_medio", 1, "BEA"), ("DAN", "operativo", 1, "DAN"),
                          ("EVA", "operativo", 1, "EVA")])
        self.assertFalse(listado["sombra"])
        self.assertEqual(base.contar(f"{self.d}/v/_indice/colectivo/2026.sqlite"), 1)
        self.assertEqual(base.contar(f"{self.d}/v/_indice/reservado/2026.sqlite"), 2)

    def test_un_mando_medio_ve_solo_lo_reservado(self):
        self.local("v")
        with contextlib.closing(sqlite3.connect(f"{self.d}/v/_vistas/BEA/2026.sqlite")) as con:
            self.assertEqual([r[0] for r in con.execute("SELECT area FROM mensajes")], ["reservado"])
        with contextlib.closing(sqlite3.connect(f"{self.d}/v/_vistas/EVA/2026.sqlite")) as con:
            self.assertEqual([r[0] for r in con.execute("SELECT asunto FROM mensajes")], ["Reunion de equipo"])

    def test_determinista(self):
        self.local("v1")
        self.local("v2")
        a, b = base.arbol(f"{self.d}/v1", salvo=("vistas.json",)), base.arbol(f"{self.d}/v2", salvo=("vistas.json",))
        distintos = [k for k in a if a[k] != b[k] and not k.endswith("current.json") and not k.endswith("cobertura.json")]
        self.assertEqual(distintos, [], "los .sqlite salen byte a byte iguales")
        self.assertEqual(set(a), set(b))

    def test_sombra_solo_materializa_a_quien_tiene_doble(self):
        codigo, salida = self.local("v", "--sombra")
        self.assertEqual(codigo, 0)
        self.assertEqual(sorted(os.listdir(f"{self.d}/v/_vistas")), ["BEA", "DAN"])
        listado = base.leer_json(f"{self.d}/v/vistas.json")
        self.assertTrue(listado["sombra"])
        self.assertEqual([(v["sam"], v["cuenta_acl"]) for v in listado["vistas"]],
                         [("BEA", "tst-bea"), ("DAN", "tst-dan")])
        self.assertEqual(base.contar(f"{self.d}/v/_indice/reservado/2026.sqlite"), 2, "el índice no cambia")

    def test_plantilla_de_la_cuenta_en_produccion(self):
        config.registrar({"directorio": {"plantilla_cuenta_vista": "U-{sam}-M"}})
        self.local("v")
        cuentas = [v["cuenta_acl"] for v in base.leer_json(f"{self.d}/v/vistas.json")["vistas"]]
        self.assertEqual(cuentas, ["U-BEA-M", "U-DAN-M", "U-EVA-M"])

    def test_sin_filas(self):
        with open(f"{self.t}/indice_filas.jsonl", "w", encoding="utf-8"):
            pass
        codigo, salida = self.local("v")
        self.assertEqual(codigo, 0, salida)

    def test_faltan_argumentos(self):
        codigo, _ = self.vistas("--padron", self.padron, "--salida", f"{self.d}/v")
        self.assertEqual(codigo, "vistas.py: falta --filas")
        codigo, _ = self.vistas("--filas", f"{self.t}/indice_filas.jsonl", "--padron", self.padron, "--salida",
                                f"{self.d}/v")
        self.assertEqual(codigo, "vistas.py: falta --buckets")
        with contextlib.redirect_stderr(io.StringIO()):
            codigo, _ = self.vistas("--salida", f"{self.d}/v", "--incremental")
        self.assertEqual(codigo, 2)


# ------------------------------------------------------------------------------------------ publicación
class Publicar(ConLote):
    def test_publica_los_shards_y_las_vistas(self):
        codigo, salida = self.publicar("v")
        self.assertEqual(codigo, 0, salida)
        self.assertIn(f"OK -- publicado en {self.store}", salida)
        self.assertEqual(sorted(os.listdir(f"{self.store}/_vistas")), ["BEA", "DAN", "EVA"])
        self.assertEqual(self.asuntos("_indice/reservado"), ["Informe interno", "Novedades"])
        self.assertEqual(self.asuntos("_indice/colectivo"), ["Reunion de equipo"])
        self.assertEqual(self.buscar("_indice/reservado", "Informe"), ["Informe interno"])
        self.assertEqual(self.buscar("_indice/colectivo", "Reunion"), ["Reunion de equipo"])
        self.assertFalse(os.path.exists(f"{self.store}/_log/ingesta.lock"))

    def test_el_shard_publicado_es_el_armado_en_local(self):
        self.publicar("v")
        local = base.leer_json(f"{self.d}/v/_indice/colectivo/current.json")["shards"]["2026"]
        publicado = base.leer_json(f"{self.store}/_indice/colectivo/current.json")["shards"]["2026"]
        self.assertEqual((local, publicado), ("2026.sqlite", "2026_1.sqlite"))
        self.assertEqual(base.leer_bytes(f"{self.d}/v/_indice/colectivo/2026.sqlite"),
                         base.leer_bytes(f"{self.store}/_indice/colectivo/2026_1.sqlite"))

    def test_sobre_un_indice_existente_se_rehusa_sin_reemplazar(self):
        self.publicar("v")
        antes = base.arbol(self.store)
        codigo, _ = self.publicar("v2")
        self.assertIn("ya tiene(n) un índice publicado", codigo)
        self.assertEqual(base.arbol(self.store), antes)
        codigo, _ = self.publicar("v3", "--reemplazar")
        self.assertEqual(codigo, 0)
        self.assertEqual(base.leer_json(f"{self.store}/_indice/colectivo/current.json")["shards"]["2026"], "2026_2.sqlite")

    def test_un_store_que_no_vale_no_se_toca(self):
        config.registrar({"proveedores": {"almacen": "smb"}})
        codigo, _ = self.local("v", "--publicar", self.store)
        self.assertIsInstance(codigo, str)
        self.assertTrue(codigo.startswith("vistas.py: --publicar "), codigo)
        self.assertIn("--permitir-no-unc", codigo)
        self.assertEqual(os.listdir(f"{self.store}/_indice"), [])

    def test_lock_de_otro(self):
        lock = lock_store.tomar(self.store, dueno="otro:proceso", proceso="otro")
        lock.tomar()
        self.addCleanup(lock.soltar)
        codigo, _ = self.publicar("v")
        self.assertTrue(codigo.startswith("vistas.py: --publicar rehusado -- store ocupado por 'otro:proceso'"), codigo)
        self.assertEqual(os.listdir(f"{self.store}/_indice"), [])


class Incremental(ConLote):
    def setUp(self):
        super().setUp()
        # el primer lote entra al store de verdad (lo necesitan el registro y el cuadre) y se publica completo
        codigo, _ = base.correr(ingerir, base.argv_lote(self.d, trabajo="a1") + [
            "--store", self.store, "--aplicar", "--permitir-store-local"])
        self.assertEqual(codigo, 0)
        self.t = f"{self.d}/a1"
        codigo, salida = self.publicar("p1")
        self.assertEqual(codigo, 0, salida)
        self.segundo_lote()
        codigo, _ = base.correr(ingerir, base.argv_lote(self.d, "L2", "a2") + [
            "--store", self.store, "--aplicar", "--permitir-store-local"])
        self.assertEqual(codigo, 0)
        self.t2 = f"{self.d}/a2"

    def incremental(self, salida="p2", **kw):
        return self.local(salida, "--incremental", "--publicar", self.store, "--permitir-no-unc",
                          "--actualizadas", f"{self.t2}/indice_actualizadas.jsonl", filas=self.t2, **kw)

    def test_suma_lo_nuevo_a_lo_publicado(self):
        codigo, salida = self.incremental()
        self.assertEqual(codigo, 0, salida)
        self.assertIn("OK -- incremental en", salida)
        self.assertEqual(self.asuntos("_indice/colectivo"), ["Del segundo lote", "Reunion de equipo"])
        self.assertEqual(self.asuntos("_indice/reservado"), ["Informe interno", "Novedades"], "lo no tocado sigue igual")
        actual = base.leer_json(f"{self.store}/_indice/colectivo/current.json")
        self.assertEqual(actual["version"], 2)
        self.assertEqual(actual["cobertura"]["lotes"], ["L1", "L2"], "la cobertura se funde con la anterior")
        self.assertEqual(sorted(os.listdir(f"{self.store}/_vistas")), ["BEA", "DAN", "EVA"])
        self.assertEqual(self.buscar("_vistas/DAN", "segundo"), ["Del segundo lote"])

    def test_el_duplicado_suma_su_fuente(self):
        self.incremental()
        with contextlib.closing(sqlite3.connect(self.shard("_indice/colectivo"))) as con:
            fuentes = json.loads(con.execute("SELECT fuentes FROM mensajes WHERE asunto = 'Reunion de equipo'")
                                 .fetchone()[0])
        self.assertEqual(sorted({f["lote"] for f in fuentes}), ["L1", "L2"])

    def test_conserva_las_ultimas_versiones(self):
        self.incremental()
        shards = sorted(n for n in os.listdir(f"{self.store}/_indice/colectivo") if n.endswith(".sqlite"))
        self.assertEqual(shards, ["2026_1.sqlite", "2026_2.sqlite"])
        self.assertLessEqual(vistas.RETENER_VERSIONES, 5)

    def test_incremental_exige_publicar(self):
        codigo, _ = self.local("p3", "--incremental", filas=self.t2)
        self.assertEqual(codigo, "vistas.py: --incremental necesita --publicar (suma sobre lo publicado)")

    def test_materializar_rearma_una_vista(self):
        self.incremental()
        shutil.rmtree(f"{self.store}/_vistas/DAN")
        codigo, salida = self.vistas("--salida", f"{self.d}/m", "--padron", self.padron, "--buckets",
                                     f"{self.t2}/buckets.json", "--publicar", self.store, "--permitir-no-unc",
                                     "--materializar", "--solo", "DAN")
        self.assertEqual(codigo, 0, salida)
        self.assertIn("_vistas/DAN (operativo)", salida)
        self.assertEqual(sorted(os.listdir(f"{self.store}/_vistas")), ["BEA", "DAN", "EVA"])
        self.assertEqual(self.buscar("_vistas/DAN", "segundo"), ["Del segundo lote"])
        self.assertEqual([v["sam"] for v in base.leer_json(f"{self.d}/m/vistas.json")["vistas"]], ["DAN"])

    def test_optimizar_indices_en_ensayo_no_cambia_nada(self):
        self.incremental()
        antes = base.arbol(self.store)
        codigo, salida = self.vistas("--salida", f"{self.d}/o", "--publicar", self.store, "--permitir-no-unc",
                                     "--optimizar-indices")
        self.assertEqual(codigo, 0, salida)
        self.assertTrue(json.loads(salida.strip().splitlines()[-1])["ok"])
        self.assertEqual(base.arbol(self.store), antes)

    def test_optimizar_no_combina_con_una_ingesta(self):
        with contextlib.redirect_stderr(io.StringIO()):
            codigo, _ = self.vistas("--salida", f"{self.d}/o", "--publicar", self.store, "--permitir-no-unc",
                                    "--optimizar-indices", "--incremental")
        self.assertEqual(codigo, 2)


# --------------------------------------------------------------------------------------------- la ayuda
class Ayuda(base.ConMundo):
    def ayuda(self):
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", ["vistas.py", "--help"]), contextlib.redirect_stdout(salida):
            with self.assertRaises(SystemExit) as cm:
                vistas.main()
        self.assertEqual(cm.exception.code, 0)
        return " ".join(salida.getvalue().split())

    def test_textos_genericos_y_de_la_instalacion(self):
        ayuda = self.ayuda()
        self.assertIn("raíz UNC del archivo donde copiar los shards nuevos", ayuda)
        self.assertIn("padron_correo.json (lo arma la instalación)", ayuda)
        config.registrar({"textos": {"vistas.ayuda_publicar": "raíz de la casa", "vistas.ayuda_padron": "el padrón"}})
        ayuda = self.ayuda()
        self.assertIn("raíz de la casa", ayuda)
        self.assertIn("--padron PADRON el padrón", ayuda)

    def test_como_script_sale_con_el_codigo_de_main(self):
        with mock.patch.object(vistas, "main", return_value=1):
            with self.assertRaises(SystemExit) as cm:
                vistas.como_script()
        self.assertEqual(cm.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
