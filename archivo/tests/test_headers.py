"""nucleo.headers: lectura de cabeceras, direcciones, cuerpo, adjuntos y marcas de antispam sobre mensajes inventados."""
import email
import email.policy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo.nucleo import headers  # noqa: E402

SIMPLE = (b"From: Ana Ejemplo <ana@ejemplo.test>\nTo: dan@ejemplo.test, Eva <EVA@ejemplo.test>\nCc: gio@ejemplo.test\n"
          b"Subject: =?utf-8?q?Reuni=C3=B3n_de_equipo?=\nMessage-ID: < abc@ejemplo.test >\nSensitivity: Private\n"
          b"X-Spam-Status: Yes, score=7.5 required=5.0\nX-Rspamd-Score: 3.25\nMIME-Version: 1.0\n"
          b"Content-Type: text/plain; charset=utf-8\n\ncuerpo del mensaje\n")
HTML = (b"From: bea@ejemplo.test\nTo: dan@ejemplo.test\nSubject: html\nList-Unsubscribe: <mailto:baja@ejemplo.test>\n"
        b"X-Spamd-Result: default: False [1.50 / 15.00];\nmsip_labels: etiqueta\nMIME-Version: 1.0\n"
        b"Content-Type: text/html; charset=utf-8\n\n<html><body><p>Hola <b>mundo</b></p><script>x</script>"
        b"<table><tr><td>uno</td><td>dos</td></tr></table>fin &amp; </body></html>\n")
MIXTO = (b"From: eva@ejemplo.test\nTo: dan@ejemplo.test\nSubject: adjuntos\nPrecedence: bulk\nMIME-Version: 1.0\n"
         b"Content-Type: multipart/mixed; boundary=\"=_m\"\n\n--=_m\nContent-Type: text/plain; charset=utf-8\n\nplano\n"
         b"--=_m\nContent-Type: application/pdf; name=\"informe.pdf\"\nContent-Transfer-Encoding: base64\n"
         b"Content-Disposition: attachment; filename=\"informe.pdf\"\n\nJVBERi0xLjQK\n"
         b"--=_m\nContent-Type: application/pkcs7-mime; name=\"smime.p7m\"\n\nAAAA\n"
         b"--=_m\nContent-Type: text/calendar; method=REQUEST\n\nBEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Reunion\n"
         b"END:VEVENT\nEND:VCALENDAR\n"
         b"--=_m\nContent-Type: message/rfc822\n\nFrom: gio@ejemplo.test\nTo: fer@ejemplo.test\nSubject: reenviado\n"
         b"Content-Type: text/plain\n\ncuerpo reenviado\n--=_m--\n")


def msg(datos):
    return email.message_from_bytes(datos, policy=email.policy.compat32)


class Headers(unittest.TestCase):
    def test_valores_y_decodificar(self):
        m = msg(SIMPLE)
        self.assertEqual(headers.valor_header(m, "Subject"), "=?utf-8?q?Reuni=C3=B3n_de_equipo?=")
        self.assertEqual(headers.valor_header(m, "Nada"), "")
        self.assertEqual(headers.decodificar(m.get("Subject")), "Reunión de equipo")
        self.assertEqual(headers.decodificar_como_cliente(m.get("Subject")), "Reunión de equipo")
        self.assertEqual(headers.decodificar(None), "")

    def test_direcciones(self):
        m = msg(SIMPLE)
        self.assertEqual(headers.direcciones(m, "To"), ["dan@ejemplo.test", "EVA@ejemplo.test"])
        self.assertEqual(headers.remitente(m), "ana@ejemplo.test")
        self.assertEqual(headers.direcciones_de_texto("Nombre <E@F.TEST>; g@h.test"), ["E@F.TEST", "g@h.test"])
        self.assertEqual(headers.direccion_normalizada("Ana <ANA@Ejemplo.Test>"), "ana@ejemplo.test")
        self.assertEqual(headers.normalizar_message_id("< abc@x.test >"), headers.normalizar_message_id("abc@x.test"))

    def test_marcas(self):
        s, h = msg(SIMPLE), msg(HTML)
        self.assertEqual(headers.sensitivity_de_header(s), 2)
        self.assertEqual(headers.puntaje_rspamd(s), 3.25)
        self.assertEqual(headers.puntaje_rspamd(h), 1.5)
        self.assertEqual(headers.puntaje_spamassassin(s), (True, 7.5))
        self.assertTrue(headers.tiene_etiqueta_purview(h))
        self.assertFalse(headers.tiene_etiqueta_purview(s))
        self.assertTrue(headers.es_boletin(h))
        self.assertFalse(headers.es_boletin(msg(MIXTO), ("nada",)))
        self.assertTrue(headers.es_boletin(msg(MIXTO)))

    def test_cuerpo(self):
        self.assertEqual(headers.cuerpo_texto(msg(SIMPLE)).strip(), "cuerpo del mensaje")
        self.assertEqual(headers.cuerpo_texto(msg(SIMPLE), 5), "cuerp")
        self.assertEqual(headers.html_a_texto("<p>uno</p><p>dos</p>"), "uno\ndos")
        self.assertEqual(headers.html_a_texto("<style>a{}</style>x"), "x")
        self.assertEqual(headers.html_a_texto(None), "")
        hay, texto = headers.texto_cuerpo_propio(msg(HTML))
        self.assertTrue(hay)
        self.assertIn("Hola mundo", texto)
        self.assertNotIn("x", texto.replace("mundo", ""))

    def test_adjuntos_y_cifrado(self):
        m = msg(MIXTO)
        adj = headers.adjuntos(m)
        self.assertTrue(any(a["nombre"] == "informe.pdf" for a in adj))
        self.assertEqual(len(headers.mensajes_adjuntos(m)), 1)
        self.assertTrue(all("sha256" in a for a in headers.adjuntos(m, con_sha256=True)))
        self.assertTrue(headers.mensaje_cifrado(m, adj))
        self.assertFalse(headers.mensaje_cifrado(msg(SIMPLE), headers.adjuntos(msg(SIMPLE))))
        self.assertEqual(headers.resumenes_calendario(m), ["Reunion"])

    def test_constantes(self):
        self.assertEqual(headers.MARCA_CUERPO, "X-Correo-Archivo-Cuerpo")
        self.assertIn("application/pkcs7-mime", headers.TIPOS_CIFRADOS)


if __name__ == "__main__":
    unittest.main()
