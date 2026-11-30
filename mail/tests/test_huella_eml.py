"""La huella de un `.eml` (`mail.huella_eml`, CONTRATO §3.1) sobre mensajes inventados: lo que sale en cada campo y que
coincide con lo que calcula Outlook (`lectura._normalizar_mid`, `asunto_sha1`, `huella_cuerpo`).

Los vectores (`VECTORES`) son bytes crudos escritos a mano, sin pasar por `email` para armarlos, para que la prueba
fije lo que el cálculo lee y no lo que `email` escribe. La prueba de paridad del componente `archivo` usa los mismos.
"""
import base64
import hashlib
import json
import unittest

from mail import huella_eml as H
from mail.huellas import asunto_sha1, huella_cuerpo
from mail.outlook import lectura


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def eml(cabeceras, cuerpo="", sep="\r\n"):
    """Un mensaje: las cabeceras (lista de líneas, str o bytes), una línea en blanco y el cuerpo."""
    partes = [c if isinstance(c, bytes) else c.encode("utf-8") for c in cabeceras]
    c = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode("utf-8")
    return sep.encode().join(partes) + (sep * 2).encode() + c


BASE = ["From: Ana Prueba <Ana@Ejemplo.test>", "To: Persona <persona@ejemplo.test>, otra@ejemplo.test",
        "Date: Sat, 28 Nov 2026 10:00:00 -0300", "Message-ID: <uno@ejemplo.test>", "Subject: Pedido",
        "MIME-Version: 1.0"]


def _mp(cabeceras, subtipo, limite, partes):
    cuerpo = b""
    for p in partes:
        cuerpo += f"--{limite}\r\n".encode() + (p if isinstance(p, bytes) else p.encode("utf-8")) + b"\r\n"
    cuerpo += f"--{limite}--\r\n".encode()
    return eml(cabeceras + [f'Content-Type: multipart/{subtipo}; boundary="{limite}"'], cuerpo)


def _parte(tipo, cuerpo, extra=()):
    cab = [f"Content-Type: {tipo}"] + list(extra)
    return ("\r\n".join(cab) + "\r\n\r\n" + cuerpo)


def _adj(nombre, datos, tipo="application/octet-stream"):
    return _parte(tipo + f'; name="{nombre}"', base64.b64encode(datos).decode() + "\r\n",
                  [f'Content-Disposition: attachment; filename="{nombre}"', "Content-Transfer-Encoding: base64"])


BIN1, BIN2 = b"\x00\x01binario uno", b"\x02otro contenido"

_INTERNO = eml(["From: Dario Ficticio <dario@ejemplo.test>", "To: ana@ejemplo.test", "Subject: Reenviado",
                "Date: Fri, 27 Nov 2026 09:00:00 +0000", "Message-ID: <interno@ejemplo.test>",
                "MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="in"'],
               "--in\r\nContent-Type: text/plain\r\n\r\nUno dos tres cuatro.\r\n"
               "--in\r\n" + _adj("anexo.bin", b"dentro") + "\r\n--in--\r\n")

VECTORES = {
    "simple": eml(BASE + ["Content-Type: text/plain; charset=utf-8"], "Hola, ¿cuántas unidades?\r\n"),
    "id_sin_corchetes_ni_espacios": eml([c.replace("<uno@ejemplo.test>", " uno@ejemplo.test ") for c in BASE],
                                        "Hola mundo.\r\n"),
    "con_cc_y_punto_y_coma": eml(BASE + ["Cc: Bruno <BRUNO@ejemplo.test>; carla@ejemplo.test"], "Texto.\r\n"),
    "adjuntos": _mp(BASE, "mixed", "b1", [_parte("text/plain; charset=utf-8", "Cuerpo con adjuntos.\r\n"),
                                          _adj("lista.bin", BIN1), _adj("lista.bin", BIN2)]),
    "adjunto_sin_nombre": _mp(BASE, "mixed", "b2", [
        _parte("text/plain", "Texto.\r\n"),
        _parte("application/pdf", base64.b64encode(b"%PDF-falso").decode() + "\r\n",
               ["Content-Disposition: attachment", "Content-Transfer-Encoding: base64"])]),
    "mensaje_adjunto": _mp(BASE, "mixed", "b3", [
        _parte("text/plain", "Mirá el reenvío.\r\n"),
        "Content-Type: message/rfc822\r\nContent-Disposition: attachment; filename=\"reenvio.eml\"\r\n\r\n"
        + _INTERNO.decode("utf-8")]),
    "sin_message_id": eml([c for c in BASE if not c.startswith("Message-ID")], "Sin identificador.\r\n"),
    "fecha_invalida": eml([c.replace("Sat, 28 Nov 2026 10:00:00 -0300", "no es una fecha") for c in BASE],
                          "Fecha rota.\r\n"),
    "sin_fecha": eml([c for c in BASE if not c.startswith("Date")], "Sin fecha.\r\n"),
    "remitente_sin_direccion": eml([c.replace("Ana Prueba <Ana@Ejemplo.test>", "Alguien sin dirección")
                                    for c in BASE], "Sin remitente.\r\n"),
    "asunto_2047": eml([c if not c.startswith("Subject") else
                        "Subject: =?utf-8?B?UmU6IFBlZGlkbyBkZSBjb3RpemFjacOz?=\r\n =?utf-8?Q?n_n=C3=BAmero_5?="
                        for c in BASE], "Asunto codificado.\r\n"),
    "asunto_con_byte_suelto": eml([c if not c.startswith("Subject") else b"Subject: Cotizaci\xf3n \xff final"
                                   for c in BASE], "Bytes de 8 bits en el asunto.\r\n"),
    "html_solo": eml(BASE + ["Content-Type: text/html; charset=utf-8"],
                     "<html><style>p{x:y}</style><body><p>Uno dos</p><div>tres <b>cuatro</b></div></body></html>\r\n"),
    "alternativa": _mp(BASE, "alternative", "b5", [_parte("text/plain; charset=utf-8", "Texto plano de cinco palabras.\r\n"),
                                                   _parte("text/html; charset=utf-8", "<p>Html distinto</p>\r\n")]),
    "aviso_de_entrega": _mp(BASE + [], "report; report-type=delivery-status", "b6", [
        _parte("text/plain", "No se pudo entregar.\r\n"),
        _parte("message/delivery-status", "Reporting-MTA: dns; mx.ejemplo.test\r\n\r\nFinal-Recipient: rfc822; x@ejemplo.test\r\n"
                                          "Action: failed\r\nStatus: 5.1.1\r\n")]),
    "convocatoria": _mp(BASE, "mixed", "b7", [
        _parte("text/plain", "Reunión.\r\n"),
        _parte("text/calendar; charset=utf-8", "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
                                               "SUMMARY:Reunión de prueba\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")]),
    "marca_privado_y_sender": eml(BASE + ["Sensitivity: Private", "Sender: Secretaria <secre@ejemplo.test>"],
                                  "Reservado.\r\n"),
    "crlf_y_encabezado_mozilla": eml(["X-Mozilla-Status: 0001"] + BASE, "Texto.\r\n"),
}
# Un nombre de adjunto con un byte de 8 bits que no es UTF-8.
VECTORES["nombre_con_byte_suelto"] = _mp(BASE, "mixed", "b4", [
    _parte("text/plain", "Texto.\r\n"),
    b'Content-Type: application/octet-stream; name="a\xf1o.bin"\r\n'
    b'Content-Disposition: attachment; filename="a\xf1o.bin"\r\n\r\ndatos\r\n'])


class TestCamposBase(unittest.TestCase):
    def h(self, nombre):
        return H.huella_eml(VECTORES[nombre])

    def test_las_claves_son_las_del_contrato(self):
        for nombre in VECTORES:
            self.assertEqual(tuple(self.h(nombre)), H.CAMPOS_BASE, nombre)

    def test_mensaje_simple(self):
        h = self.h("simple")
        self.assertEqual(h["message_id"], "<uno@ejemplo.test>")
        self.assertEqual(h["fecha_utc"], "2026-11-28T13:00:00Z")
        self.assertEqual(h["de"], "ana@ejemplo.test")
        self.assertEqual(h["para"], ["otra@ejemplo.test", "persona@ejemplo.test"])
        self.assertEqual(h["asunto_sha1"], asunto_sha1("Pedido"))
        self.assertEqual(h["cuerpo"], {"palabras": 3})
        self.assertEqual((h["n_adjuntos"], h["adjuntos"], h["cuerpos_adjuntos"]), (0, [], []))

    def test_message_id_se_normaliza_como_outlook(self):
        for crudo in (" uno@ejemplo.test ", "<uno@ejemplo.test>", "<un\r\n o@ejemplo.test>", "", "<>", "   "):
            self.assertEqual(H.normalizar_message_id(crudo), lectura._normalizar_mid(crudo), repr(crudo))
        self.assertEqual(self.h("id_sin_corchetes_ni_espacios")["message_id"], "<uno@ejemplo.test>")

    def test_sin_message_id(self):
        self.assertIsNone(self.h("sin_message_id")["message_id"])

    def test_cc_se_suma_a_to_en_minusculas_y_ordenado(self):
        self.assertEqual(self.h("con_cc_y_punto_y_coma")["para"],
                         ["bruno@ejemplo.test", "carla@ejemplo.test", "otra@ejemplo.test", "persona@ejemplo.test"])

    def test_fecha_invalida_o_ausente_es_none(self):
        self.assertIsNone(self.h("fecha_invalida")["fecha_utc"])
        self.assertIsNone(self.h("sin_fecha")["fecha_utc"])
        self.assertEqual(H.fecha_utc("Sat, 28 Nov 2026 10:00:00"), "2026-11-28T10:00:00Z")      # sin zona: UTC

    def test_remitente_sin_direccion(self):
        h = self.h("remitente_sin_direccion")
        self.assertIsNone(h["de"])
        self.assertEqual(H.huella_item(VECTORES["remitente_sin_direccion"], ["X"])["de"], "")

    def test_asunto_rfc_2047_plegado_se_decodifica_como_un_cliente(self):
        h = self.h("asunto_2047")
        self.assertEqual(h["asunto_sha1"], asunto_sha1("Re: Pedido de cotización número 5"))
        self.assertEqual(H.decodificar_asunto("=?utf-8?Q?a?= =?utf-8?Q?b?="), "ab")
        self.assertEqual(H.decodificar_asunto("hola =?utf-8?Q?mundo?="), "hola mundo")
        self.assertEqual(H.decodificar_asunto(None), "")

    def test_bytes_sueltos_no_rompen_ni_dejan_surrogates(self):
        h = self.h("asunto_con_byte_suelto")
        json.dumps(h, ensure_ascii=False).encode("utf-8")          # no hay surrogates que impidan escribirlo
        self.assertRegex(h["asunto_sha1"], r"^[0-9a-f]{40}$")
        a = self.h("nombre_con_byte_suelto")["adjuntos"]
        self.assertEqual([x["nombre"] for x in a], ["año.bin"])
        json.dumps(a, ensure_ascii=False).encode("utf-8")
        self.assertEqual(H.decodificar("a\udcf1o"), "año")

    def test_adjuntos_con_nombre_repetido(self):
        h = self.h("adjuntos")
        self.assertEqual(h["adjuntos"], [{"nombre": "lista.bin", "bytes": len(BIN1), "sha256": _sha(BIN1)},
                                         {"nombre": "lista.bin", "bytes": len(BIN2), "sha256": _sha(BIN2)}])
        self.assertEqual(h["n_adjuntos"], 2)
        self.assertEqual(h["cuerpo"], {"palabras": 3})

    def test_adjunto_sin_nombre_pero_con_disposicion(self):
        h = self.h("adjunto_sin_nombre")
        self.assertEqual(h["adjuntos"], [{"nombre": "", "bytes": 10, "sha256": _sha(b"%PDF-falso")}])
        self.assertEqual(h["n_adjuntos"], 1)

    def test_mensaje_adjunto(self):
        h = self.h("mensaje_adjunto")
        # El mensaje adjunto no es una fila, pero sus adjuntos sí; su cuerpo va aparte.
        self.assertEqual([a["nombre"] for a in h["adjuntos"]], ["anexo.bin"])
        self.assertEqual(h["cuerpos_adjuntos"], [{"palabras": 4}])
        self.assertEqual(h["cuerpo"], {"palabras": 3})

    def test_cuerpo_html_y_alternativa(self):
        self.assertEqual(self.h("html_solo")["cuerpo"], {"palabras": 4})
        self.assertEqual(self.h("alternativa")["cuerpo"], {"palabras": 5})      # manda la text/plain

    def test_n_adjuntos_ignora_lo_que_derivo_del_rtf(self):
        crudo = _mp(BASE, "mixed", "b8", [_parte("text/plain", "Texto.\r\n"),
                                         _parte("text/html", "<p>derivado</p>\r\n", ["X-Correo-Archivo-Cuerpo: rtf-html"]),
                                         _adj("a.bin", b"x")])
        self.assertEqual(H.huella_eml(crudo)["n_adjuntos"], 1)

    def test_acepta_un_message_ya_parseado(self):
        import email
        self.assertEqual(H.huella_eml(email.message_from_bytes(VECTORES["simple"])), self.h("simple"))

    def test_basura_no_levanta(self):
        for crudo in (b"", b"\x00\xff\xfe", b"no es un mail", b"Subject: x\n\n"):
            h = H.huella_eml(crudo)
            self.assertEqual(tuple(h), H.CAMPOS_BASE)
            H.huella_item(crudo, ["X"])


class TestFilaDeHuellas(unittest.TestCase):
    def item(self, nombre, **kw):
        return H.huella_item(VECTORES[nombre], ["Bandeja de entrada", "Pedidos"], **kw)

    def test_las_claves_son_las_de_outlook(self):
        claves = ["carpeta", "message_id", "fecha_utc", "entrega_utc", "de", "sender", "para", "asunto_sha1", "clase",
                  "sent", "unsent", "leido", "sensitivity", "n_adjuntos", "cuerpo", "adjuntos"]
        self.assertEqual(list(self.item("simple")), claves)

    def test_lo_que_da_quien_lee(self):
        i = self.item("simple", leido=True, sent=False, unsent=True)
        self.assertEqual((i["carpeta"], i["leido"], i["sent"], i["unsent"]),
                         (["Bandeja de entrada", "Pedidos"], True, False, True))
        i = self.item("simple")
        self.assertEqual((i["leido"], i["sent"], i["unsent"]), (None, True, False))

    def test_clase(self):
        self.assertEqual(self.item("simple")["clase"], "IPM.Note")
        self.assertEqual(self.item("aviso_de_entrega")["clase"], "REPORT.IPM.Note.NDR")
        self.assertEqual(self.item("convocatoria")["clase"], "IPM.Schedule.Meeting.Request")
        crudo = _mp(BASE, "report; report-type=delivery-status", "b9", [
            _parte("text/plain", "Entregado.\r\n"),
            _parte("message/delivery-status", "Reporting-MTA: dns; mx.ejemplo.test\r\n\r\nAction: delivered\r\n")])
        self.assertEqual(H.huella_item(crudo, [])["clase"], "REPORT.IPM.Note.DR")
        acuse = _mp(BASE, "report; report-type=disposition-notification", "b10", [
            _parte("text/plain", "Leído.\r\n"),
            _parte("message/disposition-notification", "Disposition: manual-action/MDN-sent-manually; displayed\r\n")])
        self.assertEqual(H.huella_item(acuse, [])["clase"], "REPORT.IPM.Note.IPNRN")
        respuesta = _mp(BASE, "mixed", "b11", [_parte("text/plain", "Ok.\r\n"),
                                              _parte("text/calendar; method=REPLY", "BEGIN:VCALENDAR\r\nMETHOD:REPLY\r\nEND:VCALENDAR\r\n")])
        self.assertEqual(H.huella_item(respuesta, [])["clase"], "IPM.Note")

    def test_un_aviso_o_una_convocatoria_adjuntos_no_cambian_la_clase(self):
        aviso = _mp(BASE[:3] + ["Message-ID: <aviso@ejemplo.test>", "Subject: No entregado", "MIME-Version: 1.0"],
                    "report; report-type=delivery-status", "b20", [
                        _parte("text/plain", "No se pudo entregar.\r\n"),
                        _parte("message/delivery-status",
                               "Reporting-MTA: dns; mx.ejemplo.test\r\n\r\nAction: failed\r\n")])
        self.assertEqual(H.huella_item(aviso, [])["clase"], "REPORT.IPM.Note.NDR")
        convocatoria = eml(BASE[:3] + ["Message-ID: <conv@ejemplo.test>", "Subject: Reunión", "MIME-Version: 1.0",
                                       "Content-Type: text/calendar; method=REQUEST"],
                           "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nEND:VCALENDAR\r\n")
        for adentro in (aviso, convocatoria):
            crudo = _mp(BASE, "mixed", "b21", [
                _parte("text/plain", "Te reenvío esto.\r\n"),
                b'Content-Type: message/rfc822\r\nContent-Disposition: attachment; filename="adjunto.eml"\r\n\r\n'
                + adentro])
            self.assertEqual(H.huella_item(crudo, [])["clase"], "IPM.Note")

    def test_sensitivity_y_sender(self):
        i = self.item("marca_privado_y_sender")
        self.assertEqual((i["sensitivity"], i["sender"], i["de"]), (2, "secre@ejemplo.test", "ana@ejemplo.test"))
        i = self.item("simple")
        self.assertEqual((i["sensitivity"], i["sender"]), (0, "ana@ejemplo.test"))
        for valor, n in (("Normal", 0), ("Personal", 1), ("Private", 2), ("Company-Confidential", 3), ("raro", 0)):
            crudo = eml(BASE + [f"Sensitivity: {valor}"], "x\r\n")
            self.assertEqual(H.huella_item(crudo, [])["sensitivity"], n, valor)

    def test_adjuntos_con_tipo_y_nivel(self):
        i = self.item("adjuntos")
        self.assertEqual(i["adjuntos"], [
            {"nombre": "lista.bin", "tipo": 1, "nivel": 0, "bytes": len(BIN1), "sha256": _sha(BIN1)},
            {"nombre": "lista.bin", "tipo": 1, "nivel": 0, "bytes": len(BIN2), "sha256": _sha(BIN2)}])
        self.assertEqual(i["n_adjuntos"], 2)

    def test_mensaje_adjunto_es_una_fila_embebida_y_sus_adjuntos_van_a_continuacion(self):
        a = self.item("mensaje_adjunto")["adjuntos"]
        self.assertEqual([(x["nombre"], x["nivel"], x.get("embebido", False)) for x in a],
                         [("reenvio.eml", 0, True), ("anexo.bin", 1, False)])
        self.assertEqual(a[0]["cuerpo"], {"palabras": 4})
        self.assertEqual(a[0]["tipo"], 5)
        self.assertEqual(a[1]["sha256"], _sha(b"dentro"))
        self.assertGreater(a[0]["bytes"], 0)

    def test_mensaje_adjunto_sin_nombre_lleva_el_asunto(self):
        crudo = _mp(BASE, "mixed", "b12", [_parte("text/plain", "Texto.\r\n"),
                                          "Content-Type: message/rfc822\r\n\r\n" + _INTERNO.decode("utf-8")])
        self.assertEqual(H.huella_item(crudo, [])["adjuntos"][0]["nombre"], "Reenviado.eml")

    def test_entrega_sale_del_received(self):
        crudo = eml(["Received: from mx.ejemplo.test by mi.ejemplo.test; Sat, 28 Nov 2026 10:00:05 -0300"] + BASE, "x\r\n")
        self.assertEqual(H.huella_item(crudo, [])["entrega_utc"], "2026-11-28T13:00:05Z")
        self.assertIsNone(self.item("simple")["entrega_utc"])

    def test_la_huella_de_cuerpo_es_la_de_outlook(self):
        self.assertEqual(self.item("simple")["cuerpo"], huella_cuerpo("Hola, ¿cuántas unidades?"))

    def test_todo_cabe_en_json(self):
        for nombre in VECTORES:
            json.dumps(self.item(nombre), ensure_ascii=False).encode("utf-8")


if __name__ == "__main__":
    unittest.main()
