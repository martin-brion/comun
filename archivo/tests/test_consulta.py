"""consulta y consultar: resolución de fuentes sobre un árbol temporal que simula los tres perfiles (dirección, mando medio,
operativo), recorte a 12.000 caracteres, la forma del URI de SQLite de solo lectura (incluido UNC), las dos fases de la
búsqueda, la costura de fuentes, los fallos de un shard y la huella.

Las "tres identidades" se simulan con un directorio que NO EXISTE (a la identidad denegada ni siquiera se le arma esa
carpeta) y, en un caso puntual, con un hook de apertura inyectable que devuelve un `PermissionError` de verdad: las dos
técnicas tratan igual a `consulta`. Datos inventados, esquema mínimo armado acá mismo.

    python -m unittest tests.test_consulta
"""
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from archivo import config, consulta, consultar  # noqa: E402


def _crear_shard(ruta, filas):
    """`.sqlite` minimo con el esquema de `mensajes` + `texto` FTS5 (contrato del README de IT,
    con la correccion de la columna `cuerpo`) -- standalone, ver nota del modulo."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(ruta))
    con.execute("""CREATE TABLE mensajes(clave TEXT PRIMARY KEY, message_id, fecha_utc, de,
                  para, cc, asunto, cuerpo, clase, area, bucket, archivo, adjuntos, fuentes)""")
    con.execute("""CREATE VIRTUAL TABLE texto USING fts5(asunto, cuerpo, de, para,
                  content='mensajes', content_rowid='rowid',
                  tokenize='unicode61 remove_diacritics 2')""")
    con.executemany(
        "INSERT INTO mensajes(clave, message_id, fecha_utc, de, para, cc, asunto, cuerpo, "
        "clase, area, bucket, archivo, adjuntos, fuentes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        filas)
    con.execute("INSERT INTO texto(texto) VALUES('rebuild')")
    con.commit()
    con.close()


def _fila(clave, asunto, cuerpo, fecha_utc, de="alguien@ejemplo.test", area="colectivo",
         adjuntos=None, fuentes=None, clase="negocio"):
    return (clave, f"{clave}@ejemplo.test", fecha_utc, de, "otro@ejemplo.test", "",
           asunto, cuerpo, clase, area, "b1", f"store/{area}/b1/00/{clave}.eml",
           json.dumps(adjuntos or []), json.dumps(fuentes or []))


def _armar_fuente(raiz, partes, shards, version=1):
    """Una carpeta-fuente (`_indice/colectivo`, `_vistas/<sam>`, ...) con `{anio: filas}` como
    shards `<anio>.sqlite` y su `current.json`; devuelve `raiz` (Path)."""
    carpeta = Path(raiz).joinpath(*partes)
    carpeta.mkdir(parents=True, exist_ok=True)
    for anio, filas in shards.items():
        _crear_shard(carpeta / f"{anio}.sqlite", filas)
    cur = _current({str(a): f"{a}.sqlite" for a in shards}, "2026-01-01T00:00:00Z",
                   "2026-12-31T00:00:00Z", ["archivo@ejemplo.test"])
    cur["version"] = version
    (carpeta / "current.json").write_text(json.dumps(cur), encoding="utf-8")
    return Path(raiz)


def _current(shards, desde, hasta, casillas):
    return {"version": 1, "generado": "2026-09-27T00:00:00Z", "shards": shards,
           "cobertura": {"desde": desde, "hasta": hasta, "casillas_fuente": casillas, "lotes": ["lote-1"]}}


def _claves(resultado):
    return sorted(f["clave"] for f in resultado["resultados"])


class UriSqliteReadOnly(unittest.TestCase):
    """La forma exacta del URI (ver docstring de `consulta.py`): autoridad vacia siempre; un UNC
    va entero como path (`file:////server/...`). La forma `file://server/...` la rechaza SQLite
    ("invalid uri authority"): el test de abajo lo verifica abriendo de verdad, no comparando texto."""

    def test_unc(self):
        uri = consulta._uri_sqlite_ro(r"\\servidor.test\recurso\Archivo Mails\_indice\reservado\2026_1.sqlite")
        self.assertEqual(uri, "file:////servidor.test/recurso/Archivo%20Mails/_indice/"
                              "reservado/2026_1.sqlite?mode=ro&immutable=1")

    def test_unc_abre_de_verdad(self):
        r"""Abre un shard por el UNC administrativo de este mismo equipo (`\\localhost\<unidad>$`):
        si la forma del URI es una que SQLite rechaza, falla acá y no recién contra el fileserver."""
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d).resolve() / "2026.sqlite"
            _crear_shard(ruta, [_fila("c1", "asunto", "cuerpo", "2026-01-01T00:00:00Z")])
            unc = "\\\\localhost\\" + str(ruta)[0] + "$" + str(ruta)[2:]
            if not Path(unc).exists():
                self.skipTest("sin acceso al share administrativo \\\\localhost\\<unidad>$")
            con = consulta._abrir_ro(unc)
            self.assertIsNotNone(con, consulta._uri_sqlite_ro(unc))
            con.close()

    @unittest.skipUnless(os.name == "nt", "una ruta con unidad solo se resuelve en Windows")
    def test_local_con_espacios_y_acentos(self):
        uri = consulta._uri_sqlite_ro(r"C:\Ñandú Pérez\a b\2026.sqlite")
        self.assertTrue(uri.startswith("file:/C:/%C3%91and%C3%BA%20P%C3%A9rez/a%20b/2026.sqlite"))
        self.assertIn("?mode=ro&immutable=1", uri)

    @unittest.skipIf(os.name == "nt", "una ruta absoluta de POSIX solo se resuelve fuera de Windows")
    def test_local_posix_con_espacios_y_acentos(self):
        uri = consulta._uri_sqlite_ro("/srv/Ñandú Pérez/a b/2026.sqlite")
        self.assertTrue(uri.startswith("file:/srv/%C3%91and%C3%BA%20P%C3%A9rez/a%20b/2026.sqlite"))
        self.assertIn("?mode=ro&immutable=1", uri)

    def test_apertura_real_de_solo_lectura(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "2026.sqlite"
            _crear_shard(ruta, [_fila("c1", "asunto", "cuerpo", "2026-01-01T00:00:00Z")])
            con = consulta._abrir_ro(ruta)
            try:
                self.assertEqual(con.execute("SELECT clave FROM mensajes").fetchall(), [("c1",)])
                with self.assertRaises(sqlite3.OperationalError):
                    con.execute("INSERT INTO mensajes(clave) VALUES ('x')")
            finally:
                con.close()

    def test_abrir_ro_de_ruta_inexistente_da_none_no_excepcion(self):
        self.assertIsNone(consulta._abrir_ro(Path(tempfile.gettempdir()) / "no-existe-nunca.sqlite"))


class TresPerfiles(unittest.TestCase):
    """El arbol temporal de la consigna: Gerencia (abre `_indice/reservado`), mando medio (NO
    reservado, SI colectivo + vista propia) y operativo (SOLO su vista) -- la "denegacion" se
    simula con la carpeta ausente. Cada perfil tiene que devolver EXACTAMENTE sus claves."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.raiz_gerencia = Path(self._tmp.name) / "gerencia"
        self.raiz_mm = Path(self._tmp.name) / "mando_medio"
        self.raiz_operativo = Path(self._tmp.name) / "operativo"
        self.raiz_vacia = Path(self._tmp.name) / "sin_acceso"
        for r in (self.raiz_gerencia, self.raiz_mm, self.raiz_operativo, self.raiz_vacia):
            r.mkdir()

        # --- Gerencia: _indice/reservado (r1) + _indice/colectivo (c1) ---
        ruta_r = self.raiz_gerencia / "_indice" / "reservado" / "2026.sqlite"
        _crear_shard(ruta_r, [_fila("r1", "presupuesto reservado", "info interna",
                                    "2026-05-01T00:00:00Z", area="reservado")])
        (self.raiz_gerencia / "_indice" / "reservado" / "current.json").write_text(
            json.dumps(_current({"2026": "2026.sqlite"}, "2026-05-01T00:00:00Z",
                                "2026-05-01T00:00:00Z", ["archivo@ejemplo.test"])), encoding="utf-8")
        ruta_c = self.raiz_gerencia / "_indice" / "colectivo" / "2026.sqlite"
        _crear_shard(ruta_c, [_fila("c1", "presupuesto tablero", "el tablero esta listo",
                                    "2026-06-01T00:00:00Z", area="colectivo")])
        (self.raiz_gerencia / "_indice" / "colectivo" / "current.json").write_text(
            json.dumps(_current({"2026": "2026.sqlite"}, "2026-06-01T00:00:00Z",
                                "2026-06-01T00:00:00Z", ["archivo@ejemplo.test"])), encoding="utf-8")

        # --- Mando medio: SIN _indice/reservado (carpeta ausente); _indice/colectivo (c1) +
        #     _vistas/BLS (v1, reservado -- lo unico que trae una vista de mando medio) ---
        ruta_c_mm = self.raiz_mm / "_indice" / "colectivo" / "2026.sqlite"
        _crear_shard(ruta_c_mm, [_fila("c1", "presupuesto tablero", "el tablero esta listo",
                                       "2026-06-01T00:00:00Z", area="colectivo")])
        (self.raiz_mm / "_indice" / "colectivo" / "current.json").write_text(
            json.dumps(_current({"2026": "2026.sqlite"}, "2026-06-01T00:00:00Z",
                                "2026-06-01T00:00:00Z", ["archivo@ejemplo.test"])), encoding="utf-8")
        ruta_v_bls = self.raiz_mm / "_vistas" / "BLS" / "2026.sqlite"
        _crear_shard(ruta_v_bls, [_fila("v1", "presupuesto reservado de mi cadena", "para BLS",
                                        "2026-07-01T00:00:00Z", area="reservado")])
        (self.raiz_mm / "_vistas" / "BLS" / "current.json").write_text(
            json.dumps(_current({"2026": "2026.sqlite"}, "2026-07-01T00:00:00Z",
                                "2026-07-01T00:00:00Z", ["archivo@ejemplo.test"])), encoding="utf-8")

        # --- Operativo: SIN _indice/reservado NI _indice/colectivo (las dos ausentes); solo
        #     _vistas/OPE (op1) ---
        ruta_v_acs = self.raiz_operativo / "_vistas" / "OPE" / "2026.sqlite"
        _crear_shard(ruta_v_acs, [_fila("op1", "presupuesto de mi bucket", "para OPE",
                                        "2026-08-01T00:00:00Z", area="colectivo")])
        (self.raiz_operativo / "_vistas" / "OPE" / "current.json").write_text(
            json.dumps(_current({"2026": "2026.sqlite"}, "2026-08-01T00:00:00Z",
                                "2026-08-01T00:00:00Z", ["archivo@ejemplo.test"])), encoding="utf-8")

    def test_gerencia_ve_las_dos_areas(self):
        r = consulta.buscar("presupuesto", raiz=self.raiz_gerencia, sam="DIR")
        self.assertEqual(r["estado"], "ok")
        self.assertEqual(_claves(r), ["c1", "r1"])
        self.assertEqual([f["clave"] for f in r["resultados"]], ["c1", "r1"])  # fecha DESC: c1 (jun) antes que r1 (may)

    def test_mando_medio_ve_colectivo_mas_su_vista_nunca_reservado_ajeno(self):
        r = consulta.buscar("presupuesto", raiz=self.raiz_mm, sam="BLS")
        self.assertEqual(r["estado"], "ok")
        self.assertEqual(_claves(r), ["c1", "v1"])

    def test_operativo_ve_solo_su_vista(self):
        r = consulta.buscar("presupuesto", raiz=self.raiz_operativo, sam="OPE")
        self.assertEqual(r["estado"], "ok")
        self.assertEqual(_claves(r), ["op1"])

    def test_sin_ninguna_fuente_es_access_denied_sin_filas(self):
        r = consulta.buscar("presupuesto", raiz=self.raiz_vacia, sam="NADIE")
        self.assertEqual(r, {"estado": "access_denied", "resultados": [], "cobertura": None,
                            "aviso": consulta.AVISO, "fuentes": [], "fuentes_fallidas": 0,
                            "versiones": {}})

    def test_leer_por_clave_y_por_message_id(self):
        m = consulta.leer("c1", raiz=self.raiz_gerencia, sam="DIR")
        self.assertEqual(m["estado"], "ok")
        self.assertEqual(m["mensaje"]["asunto"], "presupuesto tablero")
        self.assertEqual(m["mensaje"]["adjuntos"], [])
        m2 = consulta.leer("c1@ejemplo.test", raiz=self.raiz_gerencia, sam="DIR")
        self.assertEqual(m2["mensaje"]["clave"], "c1")

    def test_leer_no_encontrado_no_es_access_denied(self):
        m = consulta.leer("no-existe-esta-clave", raiz=self.raiz_gerencia, sam="DIR")
        self.assertEqual(m["estado"], "no_encontrado")
        self.assertIsNotNone(m["cobertura"])   # sigue citando el borde del corpus

    def test_leer_access_denied_sin_ninguna_fuente(self):
        m = consulta.leer("c1", raiz=self.raiz_vacia, sam="NADIE")
        self.assertEqual(m["estado"], "access_denied")

    def test_cobertura_mezcla_las_fuentes_del_mando_medio(self):
        c = consulta.cobertura(raiz=self.raiz_mm, sam="BLS")
        self.assertEqual(c["estado"], "ok")
        self.assertEqual(c["cobertura"]["desde"], "2026-06-01T00:00:00Z")   # min(colectivo, vista)
        self.assertEqual(c["cobertura"]["hasta"], "2026-07-01T00:00:00Z")   # max(colectivo, vista)

    def test_operativo_nunca_ve_lo_reservado_ajeno_ni_con_texto_generico(self):
        # "para" no aparece en op1 (area colectivo) -- si el operativo pudiera colarse a
        # `_indice/reservado` (no deberia, la carpeta ni existe en este arbol) encontraria v1.
        r = consulta.buscar("", de=None, raiz=self.raiz_operativo, sam="OPE", limite=50)
        self.assertEqual(_claves(r), ["op1"])


class HookDeAperturaInyectable(unittest.TestCase):
    """La otra tecnica que ofrece el contrato: en vez de una carpeta ausente, un
    PermissionError DE VERDAD via el hook -- `resolver_fuentes` tiene que tratarlo igual."""

    def test_permission_error_se_trata_igual_que_carpeta_ausente(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            (raiz / "_vistas" / "OPE").mkdir(parents=True)
            (raiz / "_vistas" / "OPE" / "current.json").write_text(
                json.dumps(_current({}, None, None, [])), encoding="utf-8")
            # _indice/reservado y _indice/colectivo "existen" (para que abrir_texto sea quien
            # decide, no un FileNotFoundError real) pero su current.json esta vacio: no importa,
            # el hook rechaza ANTES con PermissionError.
            (raiz / "_indice" / "reservado").mkdir(parents=True)
            (raiz / "_indice" / "colectivo").mkdir(parents=True)

            def _abrir_texto(ruta):
                ruta = str(ruta)
                if "_indice" in ruta:
                    raise PermissionError(f"simulado: NTFS deniega {ruta}")
                return Path(ruta).read_text(encoding="utf-8")

            fuentes = consulta.resolver_fuentes(raiz, "OPE", abrir_texto=_abrir_texto)
            self.assertEqual([e for e, _, _ in fuentes], ["vista_propia"])


class Recorte(unittest.TestCase):
    def test_respuesta_nunca_supera_el_limite(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            cuerpo_enorme = "palabra " * 4000   # bastante mas de 12.000 caracteres
            filas = [_fila(f"c{i}", "asunto repetido", cuerpo_enorme,
                          f"2026-0{(i % 9) + 1}-01T00:00:00Z") for i in range(1, 6)]
            _crear_shard(raiz / "_vistas" / "OPE" / "2026.sqlite", filas)
            (raiz / "_vistas" / "OPE").mkdir(exist_ok=True)
            (raiz / "_vistas" / "OPE" / "current.json").write_text(
                json.dumps(_current({"2026": "2026.sqlite"}, "2026-01-01T00:00:00Z",
                                    "2026-09-01T00:00:00Z", [])), encoding="utf-8")

            r = consulta.buscar("repetido", raiz=raiz, sam="OPE", limite=50)
            self.assertLessEqual(len(json.dumps(r, ensure_ascii=False)), consulta.LIMITE_CARACTERES)
            self.assertGreater(len(r["resultados"]), 0)


class RecorteConCoberturaGrande(unittest.TestCase):
    """La lista de lotes de la cobertura crece con la ingesta horaria (646 lotes, 31.677
    caracteres al 261030): sola pasaba el limite y el recorte sacaba resultados hasta dejar uno,
    y en `leer` cortaba el cuerpo a 400. La cobertura se compacta ANTES que el contenido."""

    LOTES = [f"202610{d:02d}_{h:02d}0004 captura archivo@ejemplo.test" for d in range(1, 31)
             for h in range(7, 22)]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        filas = [_fila(f"k{i}", f"oferta {i} tablero", "Estimado, adjunto la oferta. " * 100,
                       f"2026-10-{i + 10:02d}T12:00:00Z") for i in range(7)]
        self.raiz = _armar_fuente(self._tmp.name, ("_vistas", "OPE"), {2026: filas})
        cur_path = self.raiz / "_vistas" / "OPE" / "current.json"
        cur = json.loads(cur_path.read_text(encoding="utf-8"))
        cur["cobertura"]["lotes"] = list(self.LOTES)
        cur_path.write_text(json.dumps(cur), encoding="utf-8")

    def test_la_cobertura_sola_pasa_el_limite(self):
        self.assertGreater(len(json.dumps(self.LOTES, ensure_ascii=False)), consulta.LIMITE_CARACTERES)

    def test_buscar_conserva_los_resultados_y_compacta_los_lotes(self):
        r = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", limite=20)
        self.assertLessEqual(len(json.dumps(r, ensure_ascii=False)), consulta.LIMITE_CARACTERES)
        self.assertEqual(len(r["resultados"]), 7)
        self.assertNotIn("recortado", r)
        cob = r["cobertura"]
        self.assertEqual(cob["lotes_total"], len(self.LOTES))
        self.assertEqual(cob["lotes"], sorted(self.LOTES)[-consulta.LOTES_EN_RESPUESTA:])
        self.assertEqual(cob["desde"], "2026-01-01T00:00:00Z")
        self.assertEqual(cob["casillas_fuente"], ["archivo@ejemplo.test"])

    def test_leer_conserva_el_cuerpo_entero(self):
        r = consulta.leer("k3", raiz=self.raiz, sam="OPE")
        self.assertEqual(r["estado"], "ok")
        self.assertEqual(r["mensaje"]["cuerpo"], "Estimado, adjunto la oferta. " * 100)
        self.assertEqual(r["cobertura"]["lotes_total"], len(self.LOTES))

    def test_sin_recortar_la_cobertura_queda_entera(self):
        r = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", recortar=False)
        self.assertEqual(len(r["cobertura"]["lotes"]), len(self.LOTES))
        self.assertNotIn("lotes_total", r["cobertura"])


class ConsultaFtsSanitiza(unittest.TestCase):
    def test_caracteres_especiales_de_fts5_no_rompen_la_busqueda(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            _crear_shard(raiz / "_vistas" / "OPE" / "2026.sqlite",
                        [_fila("c1", "tablero-2026", "sin novedades", "2026-01-01T00:00:00Z")])
            (raiz / "_vistas" / "OPE").mkdir(exist_ok=True)
            (raiz / "_vistas" / "OPE" / "current.json").write_text(
                json.dumps(_current({"2026": "2026.sqlite"}, None, None, [])), encoding="utf-8")

            for consulta_rara in ('tablero-2026', 'tablero" OR "1', "tablero* NEAR presupuesto"):
                r = consulta.buscar(consulta_rara, raiz=raiz, sam="OPE")
                self.assertEqual(r["estado"], "ok")   # nunca revienta, pase lo que pase en `q`


# ------------------------------------------------------------------------------------------
# Costura de fuentes (`abrir_sqlite`), dos fases, `hasta` inclusivo, procedencia y huella
# ------------------------------------------------------------------------------------------

class _Grabadora(consulta.Conexion):
    """Envuelve una `Conexion` real y anota cada SQL con sus params."""

    def __init__(self, interna, registro):
        self._interna, self._registro = interna, registro

    def filas(self, sql, params=()):
        self._registro.append((sql, tuple(params)))
        return self._interna.filas(sql, params)

    def cerrar(self):
        self._interna.cerrar()


def _grabando(registro):
    def abrir(ruta):
        interna = consulta.abrir_sqlite_local(ruta)
        return None if interna is None else _Grabadora(interna, registro)
    return abrir


def _una_fase(ruta, q, desde, hasta, de, clase, limite):
    """Referencia: la consulta de UNA sola fase que habia antes de la costura (filas completas,
    orden y LIMIT en el mismo SELECT). `desde`/`hasta`, si vienen, son timestamps completos."""
    con = sqlite3.connect(consulta._uri_sqlite_ro(ruta), uri=True)
    con.row_factory = sqlite3.Row
    try:
        fts = consulta._consulta_fts(q)
        params = []
        if fts:
            sql = ("SELECT mensajes.* FROM texto JOIN mensajes ON mensajes.rowid = texto.rowid "
                   "WHERE texto MATCH ?")
            params.append(fts)
        else:
            sql = "SELECT mensajes.* FROM mensajes WHERE 1=1"
        if desde:
            sql += " AND mensajes.fecha_utc >= ?"; params.append(desde)
        if hasta:
            sql += " AND mensajes.fecha_utc <= ?"; params.append(hasta)
        if de:
            sql += " AND mensajes.de LIKE ?"; params.append(f"%{de}%")
        if clase:
            sql += " AND mensajes.clase = ?"; params.append(clase)
        sql += " ORDER BY mensajes.fecha_utc DESC LIMIT ?"
        params.append(limite)
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


class DosFases(unittest.TestCase):
    """La busqueda en dos fases (rowid primero, filas completas despues) da lo mismo que la de
    una fase, y la fase (a) no lee cuerpos. Fixture: 50 filas con cuerpos de ~20 KB."""

    CASOS = [
        dict(q="tablero", limite=7),
        dict(q="marca1", limite=10),
        dict(q="relleno", limite=50),
        dict(q="", de="ejemplo", limite=12),
        dict(q="tablero", clase="boletin", limite=20),
        dict(q="", desde="2026-03-01T00:10:00Z", hasta="2026-03-01T00:30:00Z", limite=50),
    ]

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cuerpo = "palabra relleno " * 1300   # ~20 KB
        filas = [_fila(f"m{i:02d}", f"asunto tablero {i}", f"{cuerpo}marca{i % 3}",
                       f"2026-03-01T00:{i:02d}:00Z",
                       de="a@ejemplo.test" if i % 2 == 0 else "b@cliente.test",
                       clase="boletin" if i % 5 == 0 else "negocio") for i in range(50)]
        self.raiz = _armar_fuente(self._tmp.name, ("_vistas", "OPE"), {2026: filas})
        self.ruta = self.raiz / "_vistas" / "OPE" / "2026.sqlite"

    def test_da_lo_mismo_que_una_sola_fase(self):
        for caso in self.CASOS:
            with self.subTest(caso=caso):
                kw = dict(caso)
                r = consulta.buscar(kw.pop("q"), raiz=self.raiz, sam="OPE", recortar=False, **kw)
                esperado = _una_fase(self.ruta, caso["q"], caso.get("desde"), caso.get("hasta"),
                                     caso.get("de"), caso.get("clase"), caso["limite"])
                self.assertGreater(len(esperado), 0)
                self.assertEqual(r["estado"], "ok")
                sin_fragmento = [{k: v for k, v in f.items() if k != "fragmento"}
                                 for f in r["resultados"]]
                self.assertEqual(sin_fragmento, esperado)   # mismas filas completas, mismo orden
                self.assertTrue(all(len(f["cuerpo"]) > 20000 for f in r["resultados"]))

    def test_fase_a_sin_cuerpos_y_fase_b_solo_de_los_elegidos(self):
        for q in ("tablero", ""):
            with self.subTest(q=q):
                registro = []
                r = consulta.buscar(q, raiz=self.raiz, sam="OPE", limite=5,
                                    abrir_sqlite=_grabando(registro))
                self.assertEqual(len(r["resultados"]), 5)
                self.assertEqual(len(registro), 2)   # un solo shard: fase (a) y fase (b)
                (sql_a, params_a), (sql_b, params_b) = registro
                self.assertNotIn("cuerpo", sql_a)
                self.assertNotIn("mensajes.*", sql_a)
                self.assertEqual(params_a[-1], 5)    # el LIMIT
                self.assertIn("mensajes.rowid IN (?,?,?,?,?)", sql_b)
                self.assertEqual(len(params_b), 5 + (1 if q else 0))   # 5 rowid (+ el MATCH)

    def test_la_fase_b_en_lotes_da_lo_mismo(self):
        entero = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", limite=30, recortar=False)
        with mock.patch.object(consulta, "_LOTE_ROWIDS", 7):
            en_lotes = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", limite=30, recortar=False)
        self.assertEqual(en_lotes["resultados"], entero["resultados"])
        self.assertEqual(len(entero["resultados"]), 30)


class Fragmento(unittest.TestCase):
    def test_con_q_es_el_snippet_del_cuerpo_y_sin_q_sus_primeros_200(self):
        with tempfile.TemporaryDirectory() as d:
            cuerpo = "intro " * 100 + "el tablero electrico principal quedo instalado " + "cola " * 100
            raiz = _armar_fuente(d, ("_vistas", "OPE"), {2026: [
                _fila("c1", "obra", cuerpo, "2026-01-01T00:00:00Z"),
                _fila("c2", "tablero", "sin mas que el asunto " * 30, "2026-01-02T00:00:00Z")]})

            con_q = {f["clave"]: f for f in
                     consulta.buscar("tablero", raiz=raiz, sam="OPE", recortar=False)["resultados"]}
            frag = con_q["c1"]["fragmento"]
            self.assertIn("tablero", frag)                # el pasaje que coincide
            self.assertLessEqual(len(frag), 300)
            self.assertLess(len(frag), len(cuerpo))
            self.assertIn("…", frag)                 # cortado: lleva la elipsis
            self.assertTrue(con_q["c2"]["fragmento"])     # coincide solo en el asunto: igual hay texto
            self.assertIn("sin mas que el asunto", con_q["c2"]["fragmento"])

            sin_q = {f["clave"]: f for f in
                     consulta.buscar("", raiz=raiz, sam="OPE", recortar=False)["resultados"]}
            self.assertEqual(sin_q["c1"]["fragmento"], cuerpo[:200])
            self.assertEqual(sin_q["c2"]["fragmento"], ("sin mas que el asunto " * 30)[:200])


class HastaInclusivo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.raiz = _armar_fuente(self._tmp.name, ("_vistas", "OPE"), {2026: [
            _fila("d1", "x", "x", "2026-09-29T23:59:59Z"),
            _fila("d2", "x", "x", "2026-09-30T00:00:00Z"),
            _fila("d3", "x", "x", "2026-09-30T23:59:59Z"),
            _fila("d4", "x", "x", "2026-10-01T00:00:00Z")]})

    def _claves(self, **kw):
        r = consulta.buscar("", raiz=self.raiz, sam="OPE", limite=50, **kw)
        self.assertEqual(r["estado"], "ok")
        return _claves(r)

    def test_solo_fecha_incluye_el_dia_entero(self):
        self.assertEqual(self._claves(hasta="2026-09-30"), ["d1", "d2", "d3"])
        self.assertEqual(self._claves(hasta="2026-09-29"), ["d1"])
        self.assertEqual(self._claves(desde="2026-09-30", hasta="2026-09-30"), ["d2", "d3"])

    def test_timestamp_completo_sigue_siendo_menor_o_igual(self):
        self.assertEqual(self._claves(hasta="2026-09-30T00:00:00Z"), ["d1", "d2"])

    def test_fecha_que_no_existe_no_rompe(self):
        self.assertEqual(self._claves(hasta="2026-02-31"), [])


def _fila_completa(clave, *, asunto="x", cc="", adjuntos=(), fuentes=(), message_id=None):
    return (clave, message_id or f"<{clave}@ejemplo.test>", "2026-03-01T10:00:00Z", "de@ejemplo.test",
            "para@ejemplo.test", cc, asunto, "cuerpo", "negocio", "colectivo", "b1", f"store/colectivo/b1/00/{clave}.eml",
            json.dumps([{"nombre": n, "tipo": t} for n, t in adjuntos]), json.dumps(list(fuentes)))


class FiltrosPorAtributo(unittest.TestCase):
    """Los filtros de `FILTROS_EXTRA`: cada uno elige lo suyo, se combinan con AND y sin ninguno nada cambia."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        f1 = {"casilla": "ana@ejemplo.test", "carpeta": "Bandeja de entrada/Obras", "lote": "L1"}
        f2 = {"casilla": "dan@ejemplo.test", "carpeta": "Elementos enviados", "lote": "C7"}
        self.raiz = _armar_fuente(self._tmp.name, ("_vistas", "OPE"), {2026: [
            _fila_completa("a1", asunto="Presupuesto tablero", cc="jefa@ejemplo.test",
                           adjuntos=[("presupuesto.pdf", "application/pdf")], fuentes=[f1]),
            _fila_completa("a2", asunto="RE: Presupuesto tablero", fuentes=[f2]),
            _fila_completa("a3", asunto="Planos", adjuntos=[("plano_A.dwg", "application/acad")], fuentes=[f1, f2],
                           message_id="<Planos.1@cliente.test>"),
            _fila_completa("a4", asunto="Sin nada")]})

    def _claves(self, q="", **kw):
        r = consulta.buscar(q, raiz=self.raiz, sam="OPE", limite=50, **kw)
        self.assertEqual(r["estado"], "ok")
        return _claves(r)

    def test_cada_filtro(self):
        self.assertEqual(self._claves(), ["a1", "a2", "a3", "a4"])
        self.assertEqual(self._claves(asunto="presupuesto"), ["a1", "a2"])
        self.assertEqual(self._claves(cc="jefa"), ["a1"])
        self.assertEqual(self._claves(adjunto=".pdf"), ["a1"])
        self.assertEqual(self._claves(adjunto="application"), [], "busca en el nombre, no en el tipo")
        self.assertEqual(self._claves(con_adjuntos=True), ["a1", "a3"])
        self.assertEqual(self._claves(message_id="Planos.1@cliente.test"), ["a3"])
        self.assertEqual(self._claves(message_id=" <Planos.1@cliente.test> "), ["a3"])
        self.assertEqual(self._claves(casilla="dan@"), ["a2", "a3"])
        self.assertEqual(self._claves(carpeta="obras"), ["a1", "a3"])
        self.assertEqual(self._claves(lote="C7"), ["a2", "a3"])

    def test_se_combinan_entre_si_y_con_el_texto(self):
        self.assertEqual(self._claves(asunto="presupuesto", casilla="ana@"), ["a1"])
        self.assertEqual(self._claves("tablero", con_adjuntos=True), ["a1"])
        self.assertEqual(self._claves(con_adjuntos=True, carpeta="enviados"), ["a3"])

    def test_vacios_o_falsos_no_filtran_y_uno_desconocido_es_error(self):
        self.assertEqual(self._claves(asunto="", con_adjuntos=False, message_id=None), ["a1", "a2", "a3", "a4"])
        with self.assertRaises(TypeError):
            consulta.buscar("", raiz=self.raiz, sam="OPE", remitente="x")

    def test_el_verbo_los_pasa(self):
        salida = io.StringIO()
        with mock.patch.dict(os.environ, {"USERNAME": "OPE"}), contextlib.redirect_stdout(salida), \
                mock.patch.object(sys, "argv", ["consultar.py", "--raiz", str(self.raiz), "buscar", "--adjunto", "plano",
                                                "--carpeta", "enviados", "--con-adjuntos"]):
            self.assertEqual(consultar.main(), 0)
        self.assertEqual(sorted(f["clave"] for f in json.loads(salida.getvalue())["resultados"]), ["a3"])


class _ConexionFalsa(consulta.Conexion):
    """Sin SQLite: contesta segun la forma del SQL (fase a / fase b / leer) y anota todo."""

    def __init__(self, fallar=False):
        self.sqls, self.cerrada, self.fallar = [], False, fallar

    def filas(self, sql, params=()):
        self.sqls.append(sql)
        if self.fallar:
            raise consulta.ErrorShard("simulado: lectura rota")
        if sql.startswith("SELECT * FROM mensajes"):                  # leer
            return [{"clave": "f7", "message_id": "f7@x", "cuerpo": "hola",
                     "adjuntos": "[]", "fuentes": '["c"]'}]
        if "AS fragmento" in sql:                                      # fase (b), DESORDENADA a proposito
            return [{"rid": 3, "clave": "f3", "fecha_utc": "2026-02-01T00:00:00Z", "fragmento": None},
                    {"rid": 7, "clave": "f7", "fecha_utc": "2026-03-01T00:00:00Z", "fragmento": "hola"}]
        return [{"rid": 7}, {"rid": 3}]                                # fase (a): el orden final

    def cerrar(self):
        self.cerrada = True


def _abrir_texto_falso(ruta):
    """`current.json` de una unica fuente (`vista_propia`, version 4) sin tocar el disco."""
    if "_vistas" in str(ruta):
        cur = _current({"2026": "2026.sqlite"}, "2026-01-01T00:00:00Z", "2026-12-31T00:00:00Z",
                       ["archivo@ejemplo.test"])
        cur["version"] = 4
        return json.dumps(cur)
    raise FileNotFoundError(str(ruta))


class ConexionInyectada(unittest.TestCase):
    """La costura: `abrir_sqlite` y `abrir_texto` bastan para correr el nucleo sin disco ni SQLite."""

    KW = dict(raiz="raiz-que-no-existe", sam="OPE", abrir_texto=_abrir_texto_falso)

    def test_buscar_con_conexion_falsa(self):
        falsa = _ConexionFalsa()
        r = consulta.buscar("x", abrir_sqlite=lambda ruta: falsa, **self.KW)
        self.assertEqual(r["estado"], "ok")
        self.assertEqual([f["clave"] for f in r["resultados"]], ["f7", "f3"])
        self.assertEqual(r["fuentes"], ["vista_propia"])
        self.assertEqual(r["versiones"], {"vista_propia": 4})
        self.assertEqual(r["fuentes_fallidas"], 0)
        self.assertTrue(falsa.cerrada)

    def test_el_orden_de_la_fase_b_lo_pone_la_fase_a(self):
        falsa = _ConexionFalsa()
        filas = consulta._buscar_en_shard(lambda ruta: falsa, "2026.sqlite", "", None, None, None,
                                          None, None, 5)
        self.assertEqual([f["clave"] for f in filas], ["f7", "f3"])   # (a) dijo 7 y despues 3
        self.assertNotIn("rid", filas[0])
        self.assertEqual(filas[1]["fragmento"], "")                  # None -> ""
        self.assertTrue(falsa.cerrada)

    def test_leer_con_conexion_falsa(self):
        falsa = _ConexionFalsa()
        m = consulta.leer("f7", abrir_sqlite=lambda ruta: falsa, **self.KW)
        self.assertEqual(m["estado"], "ok")
        self.assertEqual(m["mensaje"]["fuentes"], ["c"])
        self.assertEqual(m["mensaje"]["adjuntos"], [])
        self.assertTrue(falsa.cerrada)

    def test_una_conexion_que_falla_cuenta_y_se_cierra(self):
        falsa = _ConexionFalsa(fallar=True)
        r = consulta.buscar("x", abrir_sqlite=lambda ruta: falsa, **self.KW)
        self.assertEqual((r["estado"], r["resultados"], r["fuentes_fallidas"]), ("ok", [], 1))
        self.assertTrue(falsa.cerrada)
        m = consulta.leer("f7", abrir_sqlite=lambda ruta: falsa, **self.KW)
        self.assertEqual((m["estado"], m["fuentes_fallidas"]), ("no_encontrado", 1))

    def test_abrir_sqlite_none_es_fuente_que_no_abre_no_falla(self):
        r = consulta.buscar("x", abrir_sqlite=lambda ruta: None, **self.KW)
        self.assertEqual((r["estado"], r["resultados"], r["fuentes_fallidas"]), ("ok", [], 0))


class ErrorShardCuenta(unittest.TestCase):
    def test_conexion_sqlite_traduce_los_errores_del_motor(self):
        con = consulta.ConexionSqlite(sqlite3.connect(":memory:"))
        self.assertEqual(con.filas("SELECT 1 AS uno, ? AS dos", (2,)), [{"uno": 1, "dos": 2}])
        with self.assertRaises(consulta.ErrorShard):
            con.filas("SELECT * FROM tabla_que_no_existe")
        con.cerrar()

    def test_shard_corrupto_cuenta_y_no_tapa_a_los_demas(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = _armar_fuente(d, ("_vistas", "OPE"), {
                2026: [_fila("c1", "tablero", "cuerpo", "2026-06-01T00:00:00Z")],
                2025: [_fila("c0", "tablero", "cuerpo", "2025-06-01T00:00:00Z")]})
            (raiz / "_vistas" / "OPE" / "2025.sqlite").write_bytes(b"esto no es una base sqlite " * 400)

            r = consulta.buscar("tablero", raiz=raiz, sam="OPE")
            self.assertEqual(r["estado"], "ok")
            self.assertEqual(_claves(r), ["c1"])
            self.assertEqual(r["fuentes_fallidas"], 1)

            self.assertEqual(consulta.leer("c1", raiz=raiz, sam="OPE")["fuentes_fallidas"], 0)
            m = consulta.leer("c0", raiz=raiz, sam="OPE")
            self.assertEqual((m["estado"], m["fuentes_fallidas"]), ("no_encontrado", 1))

    def test_shard_ausente_no_es_un_fallo(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = _armar_fuente(d, ("_vistas", "OPE"),
                                 {2026: [_fila("c1", "tablero", "cuerpo", "2026-06-01T00:00:00Z")]})
            (raiz / "_vistas" / "OPE" / "2026.sqlite").unlink()
            r = consulta.buscar("tablero", raiz=raiz, sam="OPE")
            self.assertEqual((r["estado"], r["resultados"], r["fuentes_fallidas"]), ("ok", [], 0))


class ProcedenciaDeLaRespuesta(unittest.TestCase):
    def test_fuentes_y_versiones_en_buscar_leer_y_cobertura(self):
        with tempfile.TemporaryDirectory() as d:
            _armar_fuente(d, ("_indice", "colectivo"),
                          {2026: [_fila("c1", "tablero", "x", "2026-06-01T00:00:00Z")]}, version=3)
            raiz = _armar_fuente(d, ("_vistas", "BLS"), {2026: [_fila(
                "v1", "tablero", "x", "2026-07-01T00:00:00Z", area="reservado")]}, version=8)
            esperado = {"fuentes": ["indice_colectivo", "vista_propia"], "fuentes_fallidas": 0,
                        "versiones": {"indice_colectivo": 3, "vista_propia": 8}}
            respuestas = {
                "buscar": consulta.buscar("tablero", raiz=raiz, sam="BLS"),
                "leer": consulta.leer("v1", raiz=raiz, sam="BLS"),
                "leer no encontrado": consulta.leer("no-esta", raiz=raiz, sam="BLS"),
                "cobertura": consulta.cobertura(raiz=raiz, sam="BLS"),
            }
            for nombre, r in respuestas.items():
                for campo, valor in esperado.items():
                    self.assertEqual(r[campo], valor, f"{nombre}: {campo}")


class HuellaDeLaBusqueda(unittest.TestCase):
    """`consultar.py buscar --huella`: resumen sin contenido, medido ANTES del recorte."""

    CAMPOS = {"estado", "n", "claves_sha256", "fuentes", "fuentes_fallidas", "versiones", "cobertura"}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        filas = [_fila(f"h{i:02d}", f"canario-asunto-{i} tablero", "canario-cuerpo " * 300,
                       f"2026-04-01T00:{i:02d}:00Z", de="canario@ejemplo.test") for i in range(30)]
        self.raiz = _armar_fuente(self._tmp.name, ("_vistas", "OPE"), {2026: filas})

    def _correr(self, *args, raiz=None):
        salida = io.StringIO()
        argv = ["consultar.py", "--raiz", str(raiz or self.raiz), *args]
        with mock.patch.object(consulta, "mi_sam", return_value="OPE"), \
                mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(salida):
            codigo = consultar.main()
        return codigo, salida.getvalue()

    def test_no_trae_contenido_y_se_mide_antes_del_recorte(self):
        codigo, salida = self._correr("buscar", "tablero", "--limite", "30", "--huella")
        self.assertEqual(codigo, 0)
        h = json.loads(salida)
        self.assertEqual(set(h), self.CAMPOS)
        for prohibido in ('"asunto"', '"cuerpo"', '"de"', '"fragmento"', "canario"):
            self.assertNotIn(prohibido, salida)

        completa = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", limite=30, recortar=False)
        recortada = consulta.buscar("tablero", raiz=self.raiz, sam="OPE", limite=30)
        self.assertLess(len(recortada["resultados"]), 30)    # el recorte actuo en la respuesta comun
        self.assertEqual(h["n"], 30)                         # ...y la huella es de antes
        claves = sorted(f["clave"] for f in completa["resultados"])
        self.assertEqual(h["claves_sha256"],
                         hashlib.sha256("\n".join(claves).encode("utf-8")).hexdigest())
        self.assertEqual(h["estado"], "ok")
        self.assertEqual(h["fuentes"], ["vista_propia"])
        self.assertEqual(h["fuentes_fallidas"], 0)
        self.assertEqual(h["versiones"], {"vista_propia": 1})
        self.assertEqual(h["cobertura"]["desde"], "2026-01-01T00:00:00Z")

    def test_sin_acceso_da_estado_y_codigo_de_error(self):
        vacia = Path(self._tmp.name) / "sin_acceso"
        vacia.mkdir()
        codigo, salida = self._correr("buscar", "tablero", "--huella", raiz=vacia)
        h = json.loads(salida)
        self.assertEqual(codigo, 1)
        self.assertEqual((h["estado"], h["n"], h["fuentes"], h["cobertura"]), ("access_denied", 0, [], None))
        self.assertEqual(h["claves_sha256"], hashlib.sha256(b"").hexdigest())


class RaizPorDefecto(unittest.TestCase):
    """`RAIZ_DEFAULT` sale de `consulta.raiz`, se calcula al importar y es la del `--raiz` del verbo."""

    def setUp(self):
        self.addCleanup(self._importar)      # al final, `consulta` vuelve a su estado sin configuración
        self.addCleanup(config.reiniciar)
        config.reiniciar()

    def _importar(self):
        import importlib
        return importlib.reload(consulta)

    def test_sin_configuracion_es_neutra(self):
        self.assertEqual(self._importar().RAIZ_DEFAULT, "")

    def test_con_configuracion_registrada(self):
        raiz = "//servidor.test/recurso/Archivo"
        config.registrar({"consulta.raiz": raiz})
        self.assertEqual(self._importar().RAIZ_DEFAULT, raiz)

    def test_el_verbo_toma_la_del_modulo_y_sin_ninguna_pide_raiz(self):
        con = mock.patch.object(consulta, "RAIZ_DEFAULT", "")
        err = io.StringIO()
        with con, mock.patch.object(sys, "argv", ["consultar.py", "cobertura"]),                 contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as c:
            consultar.main()
        self.assertEqual(c.exception.code, 2)
        self.assertIn("falta --raiz", err.getvalue())

    def test_como_script_sale_con_el_codigo_de_main(self):
        with mock.patch.object(consultar, "main", return_value=7), self.assertRaises(SystemExit) as c:
            consultar.como_script()
        self.assertEqual(c.exception.code, 7)

    def test_el_default_de_raiz_es_el_del_modulo_en_el_momento_de_correr(self):
        with tempfile.TemporaryDirectory() as d:
            salida = io.StringIO()
            with mock.patch.object(consulta, "RAIZ_DEFAULT", d),                     mock.patch.object(consulta, "mi_sam", return_value="OPE"),                     mock.patch.object(sys, "argv", ["consultar.py", "cobertura"]),                     contextlib.redirect_stdout(salida):
                codigo = consultar.main()
            self.assertEqual(codigo, 1)
            self.assertEqual(json.loads(salida.getvalue())["estado"], "access_denied")


if __name__ == "__main__":
    unittest.main()
