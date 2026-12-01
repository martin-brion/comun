"""nucleo.bitacora: lotes y mensajes de la ingesta viva, cierre idempotente y candidatos de purga."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo.nucleo import bitacora  # noqa: E402

AHORA = "2026-01-15T12:00:00+00:00"
CASILLA = "archivo@ejemplo.test"


class Bitacora(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.con = bitacora.abrir(os.path.join(self.d.name, "sub", "b.sqlite"))
        self.addCleanup(self.con.close)
        filas = [{"archivo": "eml/%d.eml" % i, "carpeta": "INBOX", "bytes": 10 + i, "sha256": "%064x" % i,
                  "message_id": "<m%d@ejemplo.test>" % i} for i in (1, 2, 3)] + [{"archivo": "eml/4.eml", "bytes": None}]
        bitacora.registrar_lote(self.con, lote="L1", casilla=CASILLA, tar="x.tar", generado="2026-01-14T00:00:00+00:00",
                                mensajes_meta=filas, ahora=AHORA)

    def test_alta(self):
        self.assertTrue(bitacora.lote_registrado(self.con, "L1"))
        self.assertFalse(bitacora.lote_registrado(self.con, "L2"))
        self.assertEqual(sorted(bitacora.pendientes(self.con, "L1")), ["eml/1.eml", "eml/2.eml", "eml/3.eml"])
        self.assertEqual(bitacora.conteos(self.con), {"pendiente": 3, "ingerido": 1})
        self.assertEqual([l["lote"] for l in bitacora.lotes_con_pendientes(self.con)], ["L1"])
        self.assertEqual(sorted(bitacora.pendientes_message_id(self.con, "L1")),
                         ["<m1@ejemplo.test>", "<m2@ejemplo.test>", "<m3@ejemplo.test>"])
        fila = self.con.execute("SELECT destino, regla FROM mensajes WHERE archivo = 'eml/4.eml'").fetchone()
        self.assertEqual((fila["destino"], fila["regla"]), ("error_parser", "error_parser"))

    def test_cerrar_y_purgar(self):
        cierre = [{"lote": "L1", "archivo": "eml/1.eml", "destino": "guardado", "clave": "k1", "sha256_store": "s1",
                   "meta": "completo"},
                  {"lote": "L1", "archivo": "eml/2.eml", "destino": "malware", "regla": "malware"}]
        bitacora.cerrar_mensajes(self.con, cierre, AHORA)
        bitacora.cerrar_mensajes(self.con, cierre, "2026-01-16T00:00:00+00:00")        # idempotente
        fila = self.con.execute("SELECT ingerido FROM mensajes WHERE archivo = 'eml/1.eml'").fetchone()
        self.assertEqual(fila["ingerido"], AHORA)
        self.assertEqual(sorted(bitacora.pendientes(self.con, "L1")), ["eml/3.eml"])
        elegibles = lambda: [e["archivo"] for e in bitacora.elegibles_purga(self.con, CASILLA, "2026-01-16T00:00:00+00:00")]
        self.assertEqual(elegibles(), ["eml/1.eml", "eml/2.eml"])
        self.assertEqual(bitacora.elegibles_purga(self.con, CASILLA, "2026-01-01T00:00:00+00:00"), [])
        bitacora.marcar_purgado(self.con, CASILLA, ["%064x" % 1], "2026-01-15T13:00:00+00:00")
        self.assertEqual(elegibles(), ["eml/2.eml"])

    def test_descartes(self):
        self.assertIn("malware", bitacora.DESCARTES_CON_REGLA)


if __name__ == "__main__":
    unittest.main()
