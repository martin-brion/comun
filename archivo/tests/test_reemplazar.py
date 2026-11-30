"""reemplazar: los `.eml` guardados sin cuerpo contra su re-parseo con cuerpo (el RTF que el parser ahora conserva).

El mundo es un store local con un registro y cuatro mensajes guardados sin cuerpo, y un lote nuevo del parser armado con
el molde de `readpst` (de `test_plugin_pst`)."""
import hashlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

import test_ingerir as base  # noqa: E402  (el módulo, no sus clases: así no se descubren dos veces)
import test_plugin_pst as pst  # noqa: E402
from archivo import config, ingerir, reemplazar, textos  # noqa: E402
from archivo.nucleo import lock_store, modelo, store_fs  # noqa: E402
from archivo.plugins.pst import rtf_cuerpo  # noqa: E402

PDF = pst.PDF
OTRO_PDF = (b"x.pdf", b"application/pdf", b"OTRO")


def _msg(datos):
    return reemplazar._msg(datos)


def nuevo(datos):
    return rtf_cuerpo.procesar_eml(datos)[0]


class ConMundo(unittest.TestCase):
    """Un store con tres mensajes guardados sin cuerpo (50: un PDF; 53: ya tenía cuerpo; 54: otro PDF) y un lote nuevo con
    el cuerpo de 50, de 53 (que no mejora), de 56 (que no está en el registro) y, con `rechazo`, de 54 con un PDF distinto."""

    rechazo = True
    cuerpo_rtf = {"cuerpo_rtf_html": 3}

    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = self._t.name
        self.store = f"{self.d}/store"
        os.makedirs(f"{self.store}/_log")
        self.viejos = {"html": pst.readpst(50, adjuntos=[PDF]), "ya_tenia": pst.readpst(53, plano=b"ya tenia cuerpo\n"),
                       "otro_adjunto": pst.readpst(54, adjuntos=[PDF])}
        self.filas, self.claves = {}, {}
        for nombre, datos in self.viejos.items():
            clave = ingerir.clave_de(_msg(datos))[0]
            bucket = modelo.bucket_id("colectivo", ["ANA"])
            rel = "store\\colectivo\\%s\\%s\\%s.eml" % (bucket, clave[:2], clave)
            ruta = store_fs.en_raiz(self.store, rel)
            os.makedirs(os.path.dirname(ruta), exist_ok=True)
            with open(ruta, "wb") as fh:
                fh.write(datos)
            self.filas[clave] = {"area": "colectivo", "bucket": bucket, "archivo": rel, "identidades": ["ANA"],
                                 "fuentes": [{"casilla": "ana@ejemplo.test", "carpeta": "Bandeja", "lote": "L0"}]}
            self.claves[nombre] = clave
        ingerir.registro_escribir(f"{self.store}/_log/registro.sqlite", self.filas)
        nuevos = [nuevo(pst.readpst(50, rtf=pst.RTF_HTML, adjuntos=[PDF])), nuevo(pst.readpst(53, rtf=pst.RTF_HTML)),
                  nuevo(pst.readpst(56, rtf=pst.RTF_HTML))]
        if self.rechazo:
            nuevos.append(nuevo(pst.readpst(54, rtf=pst.RTF_HTML, adjuntos=[OTRO_PDF])))
        self.nuevos = nuevos
        self.tar(nuevos)

    def tar(self, nuevos, cuerpo_rtf=None, nombre="nuevo.tar", fuente="pst"):
        mensajes = [{"archivo": "eml/Bandeja/%d.eml" % i, "carpeta": "Bandeja", "bytes": len(d),
                     "sha256": hashlib.sha256(d).hexdigest(), "message_id": None, "fecha": None}
                    for i, d in enumerate(nuevos, 1)]
        lote = {"lote": "L9", "fuente": fuente, "origen": "p.pst", "sha256_origen": "0" * 64, "opciones": ["-e"],
                "generado": "2026-01-14T00:00:00+00:00", "n_eml": len(mensajes), "n_errores": 0,
                "cuerpo_rtf": self.cuerpo_rtf if cuerpo_rtf is None else cuerpo_rtf}
        os.makedirs(f"{self.d}/lotes", exist_ok=True)
        ruta = f"{self.d}/lotes/{nombre}"
        with tarfile.open(ruta, "w", format=tarfile.GNU_FORMAT, encoding="utf-8") as tar:
            metas = (("lote.json", json.dumps(lote).encode()), ("censo_fuente.json", b"[]"),
                     ("mensajes.jsonl", "".join(json.dumps(f) + "\n" for f in mensajes).encode()),
                     ("herramienta.log", b""))
            for n, d in metas + tuple((f["archivo"], e) for f, e in zip(mensajes, nuevos)):
                info = tarfile.TarInfo(n)
                info.size = len(d)
                tar.addfile(info, io.BytesIO(d))
        return ruta

    def correr(self, *extra, tar="nuevo.tar", store=None):
        argv = ["--tar", f"{self.d}/lotes/{tar}", "--store", store or self.store, "--trabajo", f"{self.d}/trabajo",
                "--permitir-store-local", *extra]
        return base.correr(reemplazar, argv, escaner=None)

    def eml(self, nombre):
        with open(store_fs.en_raiz(self.store, self.filas[self.claves[nombre]]["archivo"]), "rb") as fh:
            return fh.read()


class Ensayo(ConMundo):
    def test_planea_sin_escribir(self):
        antes = base.arbol(self.store)
        codigo, salida = self.correr()
        self.assertEqual(codigo, 1)                                       # hay un rechazado
        self.assertEqual(base.arbol(self.store), antes)
        self.assertIn("OK (ensayo) -- lote L9", salida)
        self.assertIn(".eml en el tar: 4 · con algo derivado del RTF: 4 · repetidos 0 · no están en el registro: 1 · "
                      "el guardado ya tenía cuerpo: 1", salida)
        self.assertIn("a reemplazar: 1 ({'cuerpo': 1, 'cuerpo_adjunto': 0}; exactos 1) · rechazados: 1", salida)
        self.assertIn(f"  - rechazado {self.claves['otro_adjunto'][:16]}… distinto_fuera_del_cuerpo", salida)
        doc = base.leer_json(f"{self.d}/trabajo/reemplazo.json")
        self.assertFalse(doc["aplicar"])
        self.assertEqual(doc["totales"]["candidatos"], 1)
        self.assertEqual(doc["totales"]["aplicados"], 0)
        [r] = doc["reemplazos"]
        self.assertEqual((r["clave"], r["motivo"], r["regla"], r["exacto"]),
                         (self.claves["html"], "cuerpo", "cuerpo_recuperado_rtf", True))
        self.assertNotIn("_datos", r)
        self.assertEqual(r["sha256_previo"], hashlib.sha256(self.viejos["html"]).hexdigest())
        self.assertEqual(r["sha256_nuevo"], hashlib.sha256(self.nuevos[0]).hexdigest())
        self.assertEqual([x["motivo"] for x in doc["rechazados"]], ["distinto_fuera_del_cuerpo"])
        self.assertEqual(len(base.leer_jsonl(f"{self.d}/trabajo/indice_cuerpos.jsonl")), 1)

    def test_sin_rechazos_sale_con_0(self):
        # el mismo mundo, sin el mensaje que cambia fuera del cuerpo
        self.tar(self.nuevos[:3], nombre="sin.tar")
        codigo, salida = self.correr(tar="sin.tar")
        self.assertEqual(codigo, 0, salida)

    def test_la_ayuda_de_store_sale_de_los_textos(self):
        codigo, salida = base.correr(reemplazar, ["--help"], escaner=None)
        self.assertEqual(codigo, 0)
        self.assertIn("raíz del store (UNC; local solo en ensayo con --permitir-store-local)", " ".join(salida.split()))
        config.registrar({"textos": {"reemplazar.ayuda_store": "el store de la casa"}})
        self.assertEqual(textos.t("reemplazar.ayuda_store"), "el store de la casa")

    def test_un_tar_de_un_parser_que_no_conserva_el_rtf_se_rehusa(self):
        self.tar(self.nuevos, cuerpo_rtf=False, nombre="viejo.tar")
        codigo, _ = self.correr(tar="viejo.tar")
        self.assertEqual(codigo, "reemplazar.py: el tar no es de un parser de PST que conserva el RTF (falta cuerpo_rtf en "
                                 "lote.json): re-parsear el .pst con el parser actual")

    def test_un_tar_que_no_es_de_pst_se_rehusa(self):
        self.tar(self.nuevos, nombre="captura.tar", fuente="captura")
        codigo, _ = self.correr(tar="captura.tar")
        self.assertIn("el tar no es de un parser de PST", codigo)

    def test_sin_registro_y_store_que_el_proveedor_no_acepta(self):
        os.remove(f"{self.store}/_log/registro.sqlite")
        codigo, _ = self.correr()
        self.assertTrue(codigo.startswith("reemplazar.py: no hay registro en "))
        config.registrar({"proveedores": {"almacen": "smb"}})
        argv = ["--tar", f"{self.d}/lotes/nuevo.tar", "--store", self.store, "--trabajo", f"{self.d}/trabajo"]
        codigo, _ = base.correr(reemplazar, argv, escaner=None)
        self.assertTrue(codigo.startswith("reemplazar.py: --store "), codigo)


class Aplicar(ConMundo):
    def test_escribe_el_nuevo_en_el_mismo_archivo_y_anota_el_reemplazo(self):
        codigo, salida = self.correr("--aplicar")
        self.assertEqual(codigo, 1)                                        # el rechazado sigue siendo un rechazo
        self.assertIn("OK (aplicado) -- lote L9", salida)
        self.assertIn("aplicados y releídos: 1", salida)
        self.assertIn("vistas.py --incremental --publicar <store> --cuerpos indice_cuerpos.jsonl", salida)
        self.assertEqual(self.eml("html"), self.nuevos[0])
        self.assertEqual(self.eml("ya_tenia"), self.viejos["ya_tenia"])
        self.assertEqual(self.eml("otro_adjunto"), self.viejos["otro_adjunto"])
        with sqlite3.connect(f"{self.store}/_log/registro.sqlite") as con:
            [fila] = con.execute("SELECT clave, lote, regla, sha256_previo, sha256_nuevo FROM reemplazos").fetchall()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mensajes").fetchone()[0], 3)
        con.close()
        self.assertEqual(fila[:3], (self.claves["html"], "L9", "cuerpo_recuperado_rtf"))
        self.assertEqual(fila[3], hashlib.sha256(self.viejos["html"]).hexdigest())
        self.assertEqual(fila[4], hashlib.sha256(self.nuevos[0]).hexdigest())
        self.assertFalse(os.path.exists(f"{self.store}/_log/ingesta.lock"))

    def test_repetir_no_hace_nada_nuevo(self):
        self.correr("--aplicar")
        codigo, salida = self.correr("--aplicar")
        self.assertIn("el guardado ya tenía cuerpo: 2", salida)
        self.assertIn("a reemplazar: 0", salida)

    def test_si_el_archivo_cambio_desde_el_ensayo_no_se_pisa(self):
        original = ingerir.store_fs.sha256_archivo
        ruta = store_fs.en_raiz(self.store, self.filas[self.claves["html"]]["archivo"])

        def sha(r):
            if str(r) == str(ruta) and not getattr(sha, "ya", False):
                sha.ya = True
                return "0" * 64
            return original(r)
        with mock.patch.object(reemplazar.store_fs, "sha256_archivo", sha):
            self.correr("--aplicar")
        self.assertEqual(self.eml("html"), self.viejos["html"])

    def test_con_el_lock_de_otro_rehusa(self):
        with open(f"{self.store}/_log/ingesta.lock", "w", encoding="utf-8") as fh:
            json.dump({"dueno": "otro.test:alguien", "host": "otro.test", "pid": 99, "proceso": "backfill",
                       "tomado": "2999-01-01T00:00:00+00:00", "refrescado": "2999-01-01T00:00:00+00:00"}, fh)
        antes = base.arbol(self.store)
        codigo, _ = self.correr("--aplicar")
        self.assertTrue(codigo.startswith("reemplazar.py: --aplicar rehusado -- "), codigo)
        self.assertEqual(base.arbol(self.store), antes)


class Piezas(unittest.TestCase):
    def test_conservar_dtstamp(self):
        viejo = b"X\nDTSTAMP:20260101T000000Z\nY\nDTSTAMP;VALUE=DATE-TIME:20260101T000000Z\n"
        nuevo_ = b"X\nDTSTAMP:20260202T020202Z\nY\nDTSTAMP;VALUE=DATE-TIME:20260202T020202Z\n"
        self.assertEqual(reemplazar.conservar_dtstamp(nuevo_, viejo), viejo)
        self.assertIsNone(reemplazar.conservar_dtstamp(viejo, viejo))          # ya iguales
        self.assertIsNone(reemplazar.conservar_dtstamp(b"sin nada", viejo))
        self.assertIsNone(reemplazar.conservar_dtstamp(nuevo_, b"DTSTAMP:1\n"))     # otra cantidad

    def test_evaluar_motivos_de_rechazo(self):
        viejo = pst.readpst(60, plano=b"hola\n")
        clave = ingerir.clave_de(_msg(viejo))[0]
        con_rtf = pst.readpst(60, plano=b"hola\n", rtf=pst.RTF_HTML)
        self.assertEqual(reemplazar.evaluar(viejo, nuevo(con_rtf), clave), (None, "sin_mejora"))
        self.assertEqual(reemplazar.evaluar(viejo, viejo, "0" * 64), (None, "clave_distinta_en_store"))
        sin = pst.readpst(61)
        sin_clave = ingerir.clave_de(_msg(sin))[0]
        self.assertEqual(reemplazar.evaluar(pst.readpst(61, plano=b"x\n"), sin, sin_clave), (None, "el_nuevo_pierde_cuerpo"))
        self.assertEqual(reemplazar.evaluar(sin, nuevo(pst.readpst(61, rtf=pst.RTF_HTML)), sin_clave), ("cuerpo", True))

    def test_regla_y_modulos(self):
        self.assertEqual(reemplazar.REGLA, "cuerpo_recuperado_rtf")
        self.assertIs(reemplazar.rtf_cuerpo, rtf_cuerpo)

    def test_como_script_sale_con_lo_que_devuelve_main(self):
        with mock.patch.object(reemplazar, "main", return_value=1), self.assertRaises(SystemExit) as cm:
            reemplazar.como_script()
        self.assertEqual(cm.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
