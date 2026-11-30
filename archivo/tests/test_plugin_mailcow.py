"""El plugin `mailcow`: el proveedor de `archivo.captura/1` para un servidor con Rspamd y Postfix (CONTRATO §2.3, §7).

Forma del proveedor, lo que sale de la configuración y se lee al pedirlo (no al importar), el prefijo de las
credenciales, los metadatos de los archivos diarios y la diferencia con `ninguno`."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import __main__ as principal  # noqa: E402
from archivo import config, extensiones as ext, puntos  # noqa: E402
from archivo.errores import ConfigError, NoAplica  # noqa: E402
from archivo.plugins import ninguno  # noqa: E402
from archivo.plugins.mailcow import captura as mailcow  # noqa: E402


def registrar(**extra):
    config.reiniciar()
    dic = {"proveedores": {"captura": "mailcow"},
           "captura": {"host": "imap.ejemplo.test", "puerto": 1993, "timeout": 30,
                       "etiquetas_dominio": {"ejemplo.test": "EJ"}}}
    for k, v in extra.items():
        dic.setdefault(k, {}).update(v)
    config.registrar(dic)


class ConConfig(unittest.TestCase):
    def setUp(self):
        registrar()
        self.addCleanup(config.reiniciar)


class Forma(ConConfig):
    def test_el_punto_lo_resuelve_y_lo_valida(self):
        prov = puntos.proveedor("captura")
        self.assertIs(prov, mailcow)
        self.assertEqual(prov.capacidades, frozenset({"imap"}))
        self.assertIs(puntos.exigir("captura", prov, "imap"), prov)
        self.assertEqual(prov.etiqueta_score, "rspamd(metadatos)")
        self.assertEqual(prov.campos_spam[:2], ("X-Spam-Flag", "X-Spam-Status"))
        self.assertTrue(all(isinstance(c, str) for c in prov.campos_spam))

    def test_el_plugin_no_deja_diagnosticos(self):
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "mailcow" in d], [])
        with redirect_stdout(io.StringIO()) as salida:
            principal.main(["plugins"])
        self.assertIn("archivo.captura/1/mailcow", salida.getvalue())

    def test_importarlo_no_lee_la_configuracion(self):
        # sin configuración, el módulo carga: lo que depende de ella se pide después
        config.reiniciar()
        import importlib
        importlib.reload(mailcow)
        with self.assertRaises(ConfigError):
            mailcow.host_imap
        self.assertEqual(mailcow.etiqueta_score, "rspamd(metadatos)")


class DeLaConfiguracion(ConConfig):
    def test_host_puerto_y_timeout(self):
        self.assertEqual((mailcow.host_imap, mailcow.puerto_imap, mailcow.timeout_imap),
                         ("imap.ejemplo.test", 1993, 30))
        registrar(captura={"puerto": 993})
        self.assertEqual(mailcow.puerto_imap, 993)
        self.assertEqual(mailcow.timeout_imap, 30)

    def test_prefijo_de_las_credenciales(self):
        self.assertEqual(mailcow.prefijo_credencial("archivo@ejemplo.test"), "MAIL_ARCHIVO_EJ")
        self.assertEqual(mailcow.prefijo_credencial("archivo@prueba.ejemplo.test"), "MAIL_ARCHIVO_PRUEBA")
        self.assertEqual(mailcow.prefijo_credencial("archivo+bea@otro.test"), "MAIL_ARCHIVO_BEA_OTRO")
        self.assertEqual(mailcow.prefijo_credencial("a.b-c@x.test"), "MAIL_A_B_C_X")

    def test_el_aviso_sin_metadatos_es_el_de_la_instalacion_si_lo_registra(self):
        self.assertIn("metadatos", mailcow.aviso_sin_metadatos)
        registrar(textos={"captura.aviso_sin_metadatos": "¿está parado el copiador de metadatos?"})
        self.assertEqual(mailcow.aviso_sin_metadatos, "¿está parado el copiador de metadatos?")

    def test_un_atributo_que_no_existe(self):
        with self.assertRaises(AttributeError):
            mailcow.no_existe


class Metadatos(ConConfig):
    def test_cargar_metadatos_y_dias(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "20260114.jsonl").write_text(json.dumps(
                {"t": "rspamd", "message_id": "a@x.test", "score": 2.5}) + "\n", encoding="utf-8")
            (Path(d) / "20260115.jsonl").write_text(
                json.dumps({"t": "postfix", "message_id": "a@x.test", "bcc": False,
                            "entregas": [{"to": "dan@ejemplo.test", "ses_id": None}]}) + "\nno es json\n",
                encoding="utf-8")
            (Path(d) / "notas.txt").write_text("no", encoding="utf-8")
            self.assertEqual(mailcow.dias_disponibles(d), ["20260114", "20260115"])
            m = mailcow.cargar_metadatos(d)
            self.assertEqual((m.estado("<a@x.test>"), m.score("a@x.test"), m.lineas_invalidas), ("completo", 2.5, 1))
            self.assertEqual(m.sobre("a@x.test")["destinatarios"], ["dan@ejemplo.test"])
            solo_ultimo = mailcow.cargar_metadatos(d, desde_dia="20260115")
            self.assertEqual(solo_ultimo.estado("a@x.test"), "parcial")

    def test_una_carpeta_sin_archivos_es_un_conjunto_vacio_y_no_ninguno(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(mailcow.dias_disponibles(d), [])
            self.assertEqual(mailcow.cargar_metadatos(d).estado("a@x.test"), "ausente")

    def test_la_casilla_de_archivo_no_cuenta_como_destinatario(self):
        from archivo.plugins.mailcow import metadatos
        self.assertTrue(metadatos.es_casilla_archivo("archivo@ejemplo.test"))
        self.assertTrue(metadatos.es_casilla_archivo("archivo+bea@ejemplo.test"))
        self.assertFalse(metadatos.es_casilla_archivo("bea@ejemplo.test"))


class ContraNinguno(ConConfig):
    def test_ninguno_no_tiene_imap_ni_metadatos(self):
        registrar(proveedores={"captura": "ninguno"})
        prov = puntos.proveedor("captura")
        self.assertIs(prov, ninguno)
        self.assertEqual(prov.capacidades, frozenset())
        self.assertIsNone(prov.cargar_metadatos("cualquiera"))
        self.assertEqual(prov.dias_disponibles("cualquiera"), [])
        with self.assertRaises(NoAplica) as cm:
            puntos.exigir("captura", prov, "imap")
        self.assertEqual((cm.exception.que, cm.exception.proveedor), ("imap", "ninguno"))

    def test_los_dos_dan_la_misma_etiqueta_de_puntaje(self):
        self.assertEqual(mailcow.etiqueta_score, ninguno.etiqueta_score)


if __name__ == "__main__":
    unittest.main()
