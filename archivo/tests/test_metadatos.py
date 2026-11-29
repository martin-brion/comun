"""plugins.mailcow.metadatos y el proveedor `captura/1` de mailcow: metadatos por Message-ID, días disponibles,
prefijo de credencial y miembros que salen de la configuración."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config, extensiones as ext, puntos  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from archivo.plugins.mailcow import captura, metadatos  # noqa: E402

REGISTROS = [
    {"t": "rspamd", "message_id": "a@x.test", "score": 2.5}, {"t": "rspamd", "message_id": "<a@x.test>", "score": 9},
    {"t": "postfix", "message_id": "a@x.test", "bcc": False,
     "entregas": [{"to": "dan@ejemplo.test", "orig_to": "todos@ejemplo.test", "ses_id": "ses1"},
                  {"to": "archivo@ejemplo.test"}, {"to": "archivo+uy@ejemplo.test"}, {"to": "sin-arroba"}]},
    {"t": "postfix", "message_id": "b@x.test", "bcc": True, "entregas": [{"to": "eva@ejemplo.test"}]},
    {"t": "rspamd", "message_id": "c@x.test", "score": "no"}, {"t": "hueco", "desde": 1}, {"t": "otro"},
    {"t": "rspamd", "message_id": "a@x.test", "score": 2.5},
]


class Metadatos(unittest.TestCase):
    def test_estados_score_sobre(self):
        m = metadatos.Metadatos(REGISTROS)
        self.assertEqual([m.estado(x) for x in ("a@x.test", "b@x.test", "c@x.test", "d@x.test", None)],
                         ["completo", "ausente", "parcial", "ausente", "ausente"])
        self.assertEqual([m.score("a@x.test"), m.score("c@x.test"), m.score("d@x.test")], [9.0, None, None])
        self.assertEqual(m.sobre("a@x.test"), {"destinatarios": ["dan@ejemplo.test", "todos@ejemplo.test"],
                                               "ses_ids": ["ses1"]})
        self.assertEqual(m.sobre("b@x.test"), {"destinatarios": [], "ses_ids": []})
        self.assertEqual(len(m.huecos), 1)

    def test_casilla_de_archivo(self):
        self.assertEqual([metadatos.es_casilla_archivo(x) for x in ("archivo@x", "ARCHIVO+uy@x", "archivos@x", "", None)],
                         [True, True, False, False, False])
        self.assertTrue(metadatos.es_casilla_archivo("buzon@x", ("buzon",)))
        self.assertEqual(metadatos.LOCALES_ARCHIVO, ("archivo",))

    def test_cargar_y_dias(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "20260114.jsonl"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps(REGISTROS[0]) + "\n\nno es json\n" + json.dumps(REGISTROS[2]) + "\n")
            with open(os.path.join(d, "20260101.jsonl"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps(REGISTROS[3]) + "\n")
            todo = metadatos.Metadatos.cargar(d)
            desde = metadatos.Metadatos.cargar(d, desde_dia="20260110")
            self.assertEqual((todo.lineas_invalidas, desde.lineas_invalidas), (1, 1))
            self.assertEqual((todo.estado("b@x.test"), desde.estado("b@x.test")), ("ausente", "ausente"))
            self.assertEqual(metadatos.dias_disponibles(d), ["20260101", "20260114"])
            self.assertEqual(captura.dias_disponibles(d), ["20260101", "20260114"])
            self.assertEqual(captura.cargar_metadatos(d, "20260110").lineas_invalidas, 1)
        self.assertEqual(metadatos.dias_disponibles(os.path.join(d, "no")), [])


class ProveedorMailcow(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)

    def test_forma_valida_con_configuracion(self):
        config.registrar({"captura": {"host": "mx.ejemplo.test"}, "proveedores": {"captura": "mailcow"}})
        prov = puntos.proveedor("captura")
        self.assertEqual((prov.host_imap, prov.puerto_imap, prov.timeout_imap), ("mx.ejemplo.test", 993, 90))
        self.assertIn("imap", prov.capacidades)
        self.assertEqual(prov.etiqueta_score, "rspamd(metadatos)")
        self.assertIn("X-Rspamd-Score", prov.campos_spam)

    def test_sin_host_el_pedido_falla_claro(self):
        with self.assertRaises(ConfigError):
            captura.host_imap

    def test_texto_de_la_instalacion(self):
        self.assertEqual(captura.aviso_sin_metadatos, "¿está parado lo que escribe los metadatos?")
        config.registrar({"textos": {"captura.aviso_sin_metadatos": "mirá el canal"}})
        self.assertEqual(captura.aviso_sin_metadatos, "mirá el canal")

    def test_prefijo_credencial(self):
        self.assertEqual(captura.prefijo_credencial("archivo@ejemplo.test"), "MAIL_ARCHIVO_EJEMPLO")
        self.assertEqual(captura.prefijo_credencial("a.b+c@mx.otro.test"), "MAIL_A_B_C_MX")
        config.registrar({"captura": {"etiquetas_dominio": {"ejemplo.test": "AR"}}})
        self.assertEqual(captura.prefijo_credencial("archivo@ejemplo.test"), "MAIL_ARCHIVO_AR")

    def test_diagnosticos_sin_problemas(self):
        ext.cargar_incluidos()
        config.registrar({"captura": {"host": "mx.ejemplo.test"}})
        self.assertEqual([d for d in ext.diagnosticos() if "captura/1/mailcow" in d], [])


if __name__ == "__main__":
    unittest.main()
