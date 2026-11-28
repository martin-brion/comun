"""Los casos de la revisión independiente sobre el adaptador de Thunderbird (puntos 10, 11, 12, 13, 16 y 18), cada uno
reproducido contra el complemento simulado."""
import base64
import contextlib
import io
import types
import unittest
from unittest import mock

from mail import NoSoportado, politicas
from mail.texto import texto_a_html
from mail.thunderbird import borrador as B
from mail.thunderbird import puente

from test_thunderbird_adaptador import Base
from thunderbird_simulado import eml

LARGA = "X-Cabecera-Larga: " + "palabra " * 30
INTERIOR = ("From: Carla Inventada <carla@ejemplo.test>\n"
            "Subject: Interior\n"
            f"{LARGA}\n"
            "MIME-Version: 1.0\n"
            'Content-Type: multipart/mixed; boundary="ADENTRO"\n'
            "\n"
            "--ADENTRO\n"
            "Content-Type: text/plain\n"
            "\n"
            "adentro\n"
            "--ADENTRO\n"
            "Content-Type: application/pdf\n"
            'Content-Disposition: attachment; filename="interior.pdf"\n'
            "Content-Transfer-Encoding: base64\n"
            "\n"
            "JVBERi0=\n"
            "--ADENTRO--\n").encode("ascii")


def borrador_con_mail_adjunto():
    return (b"From: Persona Prueba <persona@ejemplo.test>\r\n"
            b"To: Ana Prueba <ana@ejemplo.test>\r\n"
            b"Subject: Con mail adjunto\r\n"
            b"Message-ID: <adjunto-1@ejemplo.test>\r\n"
            b"Date: Sat, 28 Nov 2026 10:00:00 -0300\r\n"
            b"X-Mozilla-Draft-Info: internal/draft; vcard=0\r\n"
            b"MIME-Version: 1.0\r\n"
            b'Content-Type: multipart/mixed; boundary="LIMITE"\r\n'
            b"\r\n"
            b"--LIMITE\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n"
            b"\r\n"
            b'<html><body><p>Texto propio.</p><div class="moz-signature">-- <br>Firma</div></body></html>\r\n'
            b"--LIMITE\r\n"
            b'Content-Type: message/rfc822; name="adjunto.eml"\r\n'
            b'Content-Disposition: attachment; filename="adjunto.eml"\r\n'
            b"\r\n" + INTERIOR + b"\r\n"
            b"--LIMITE--\r\n")


class TestPunto10ElIdCubreSesionYCarpeta(Base):
    def setUp(self):
        super().setUp()
        self.n_in = self.tb.agregar("account1://Inbox", eml("Duplicado", message_id="<dup@ejemplo.test>"))
        self.n_copia = self.tb.agregar("account1://Clientes", eml("Duplicado", message_id="<dup@ejemplo.test>"))
        self.i = self.id_de("Duplicado")

    def reiniciar(self, sesion):
        """Thunderbird reasigna los números: el del mail de la entrada ahora es el de la copia."""
        self.tb.sesion = sesion
        a, b = self.tb.mensajes.pop(self.n_in), self.tb.mensajes.pop(self.n_copia)
        self.tb.mensajes[self.n_in], self.tb.mensajes[self.n_copia] = b, a

    def test_despues_de_un_reinicio_el_id_no_toma_la_copia_de_otra_carpeta(self):
        self.reiniciar("s2")
        with self.assertRaises(LookupError):
            self.ad.borrar(self.i)
        self.assertEqual(self.tb.mensajes[self.n_in]["carpeta"], "account1://Clientes", "la copia no se tocó")

    def test_aun_con_la_misma_sesion_la_carpeta_cuenta(self):
        self.reiniciar("s1")
        with self.assertRaises(LookupError):
            self.ad.borrar(self.i)

    def test_dos_mails_sin_message_id_no_comparten_huella(self):
        for asunto in ("Sin id 1", "Sin id 2"):
            self.tb.agregar("account1://Inbox", eml(asunto, sin_message_id=True))
        huellas = {self.id_de(a).split(".")[1] for a in ("Sin id 1", "Sin id 2")}
        self.assertEqual(len(huellas), 2)

    def test_el_id_que_da_mover_sirve(self):
        r = self.ad.mover(self.i, "Proveedores")
        self.assertEqual(self.ad.leer(r["entry_id"])["asunto"], "Duplicado")


class TestPunto11CambiosAUnBorrador(Base):
    def setUp(self):
        super().setUp()
        self.ad.responder(self.id_de("Pedido de cotización 001"), "Texto original.", draft=True)
        self.bid = self.id_de("Re: Pedido de cotización 001", "borradores")

    def en(self, carpeta):
        return [str(m["Subject"]) for m in self.tb.en_carpeta(carpeta).values()]

    def test_sin_papelera_no_se_importa_nada(self):
        self.tb.carpetas = [c for c in self.tb.carpetas if c["id"] != "account1://Trash"]
        self.ad._arboles.clear()
        with self.assertRaisesRegex(RuntimeError, "Papelera"):
            self.ad.editar_borrador(self.bid, "Otro texto.")
        self.assertEqual(self.tb.pedidos("importar"), [])
        self.assertEqual(self.en("account1://Drafts"), ["Re: Pedido de cotización 001"])

    def test_si_falla_la_relectura_el_nuevo_va_a_la_papelera_y_el_viejo_queda(self):
        importados = []
        original_importar, original_crudo = self.tb.o_importar, self.tb.o_crudo

        def importar(**kw):
            r = original_importar(**kw)
            importados.append(r["id"])
            return r

        def crudo(id):
            if id in importados:
                raise puente.ErrorComplemento("thunderbird: crudo: no se pudo leer", "Error")
            return original_crudo(id)
        self.tb.o_importar, self.tb.o_crudo = importar, crudo
        with self.assertRaisesRegex(RuntimeError, "Papelera"):
            self.ad.editar_borrador(self.bid, "Otro texto.")
        self.assertEqual(self.en("account1://Drafts"), ["Re: Pedido de cotización 001"])
        self.assertIn("Texto original.", B.parte_html(next(iter(self.tb.en_carpeta("account1://Drafts").values())))
                      .get_content())
        self.assertEqual(len(self.tb.en_carpeta("account1://Trash")), 1)

    def test_un_cuerpo_distinto_del_pedido_no_se_da_por_bueno(self):
        original = self.tb.o_importar

        def importar(carpeta, b64, propiedades=None):      # Thunderbird guarda otro cuerpo que el que se le dio
            msg = B.leer_eml(base64.b64decode(b64))
            p = B.parte_html(msg)
            p.set_content(p.get_content().replace("Texto corregido", "Otra cosa"), subtype="html", charset="utf-8")
            return original(carpeta=carpeta, b64=base64.b64encode(B.a_bytes(msg)).decode(), propiedades=propiedades)
        self.tb.o_importar = importar
        with self.assertRaisesRegex(RuntimeError, "no quedó como se esperaba"):
            self.ad.editar_borrador(self.bid, "Texto corregido.")
        h = B.parte_html(next(iter(self.tb.en_carpeta("account1://Drafts").values()))).get_content()
        self.assertIn("Texto original.", h)

    def test_los_cambios_de_adjuntos_devuelven_el_id_nuevo(self):
        import os
        ruta = os.path.join(self.tmp, "anexo.txt")
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write("anexo")
        r = self.ad.agregar_adjunto(self.bid, ruta)
        self.assertEqual(self.ad.leer(r["entry_id"])["asunto"], "Re: Pedido de cotización 001")
        r = self.ad.reemplazar_adjunto(r["entry_id"], ruta)
        self.assertEqual(self.ad.leer(r["entry_id"])["adjuntos_nombres"], ["anexo.txt"])
        r = self.ad.quitar_adjunto(r["entry_id"], "anexo.txt")
        self.assertEqual(self.ad.leer(r["entry_id"])["adjuntos_nombres"], [])


class TestPunto12UnMailAdjuntoNoSeAbre(Base):
    def test_se_lista_entero_y_no_se_edita_adentro(self):
        msg = B.leer_eml(borrador_con_mail_adjunto())
        self.assertEqual(B.nombres_adjuntos(msg), ["adjunto.eml"])
        with self.assertRaisesRegex(RuntimeError, "exactamente 1 adjunto"):
            B.quitar_adjunto(msg, "interior.pdf")

    def test_sus_bytes_se_conservan_al_cambiar_el_borrador(self):
        msg = B.leer_eml(borrador_con_mail_adjunto())
        B.cambiar_cuerpo(msg, "<p>Texto nuevo.</p>")
        self.assertIn(INTERIOR, B.a_bytes(msg))

    def test_por_el_adaptador(self):
        import os
        self.tb.agregar("account1://Drafts", borrador_con_mail_adjunto(), leido=True)
        bid = self.id_de("Con mail adjunto", "borradores")
        ruta = os.path.join(self.tmp, "otro.txt")
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write("otro")
        r = self.ad.agregar_adjunto(bid, ruta)
        self.assertEqual(r["adjuntos"], ["adjunto.eml", "otro.txt"])
        with self.assertRaisesRegex(RuntimeError, "exactamente 1 adjunto"):
            self.ad.quitar_adjunto(r["entry_id"], "interior.pdf")
        n = int(self.id_de("Con mail adjunto", "borradores").split(".")[0])
        self.assertIn(INTERIOR, self.tb.mensajes[n]["eml"])
        r = self.ad.quitar_adjunto(self.id_de("Con mail adjunto", "borradores"), "adjunto.eml")
        self.assertEqual(r["adjuntos"], ["otro.txt"])


class TestPunto13VentanaPorIdYGuardadoConfirmado(Base):
    def test_dos_borradores_con_el_mismo_asunto(self):
        self.ad.nuevo("bruno@ejemplo.test", "Pedido", "Uno.", draft=True)
        self.ad.nuevo("bruno@ejemplo.test", "Pedido", "Dos.")                # queda abierto
        abierto_n = next(iter(self.tb.redacciones.values()))["borrador"]
        ids = [f["entry_id"] for f in self.ad.listar("borradores") if f["asunto"] == "Pedido"]
        abierto = next(i for i in ids if int(i.split(".")[0]) == abierto_n)
        cerrado = next(i for i in ids if i != abierto)
        self.assertTrue(self.ad.editar_borrador(cerrado, "Uno corregido.")["entry_id"])
        with self.assertRaisesRegex(RuntimeError, "abierto en una ventana"):
            self.ad.editar_borrador(abierto, "x")

    def test_la_ventana_que_cambia_de_asunto_sigue_atada_a_su_borrador(self):
        self.ad.responder(self.id_de("Lista de precios"), "Va.")             # queda abierto
        bid = self.id_de("Re: Lista de precios", "borradores")
        next(iter(self.tb.redacciones.values()))["detalles"]["subject"] = "Otro asunto"
        with self.assertRaisesRegex(RuntimeError, "abierto en una ventana"):
            self.ad.editar_borrador(bid, "x")

    def test_un_borrador_abierto_desde_borradores(self):
        self.ad.nuevo("bruno@ejemplo.test", "Suelto", "x", draft=True)
        bid = self.id_de("Suelto", "borradores")
        self.tb.abrir_borrador_en_ventana(int(bid.split(".")[0]))
        with self.assertRaisesRegex(RuntimeError, "abierto en una ventana"):
            self.ad.editar_borrador(bid, "x")

    def test_sin_mensaje_guardado_no_dice_guardado(self):
        self.tb.no_guarda = True
        with self.assertRaisesRegex(RuntimeError, "no confirmó"):
            self.ad.nuevo("bruno@ejemplo.test", "x", "x", draft=True)
        self.assertEqual(self.tb.en_carpeta("account1://Drafts"), {})
        self.assertEqual(len(self.tb.redacciones), 1, "la ventana queda para guardarlo a mano")
        self.assertEqual(self.tb.pedidos("descartar_redaccion"), [])


class TestPunto16CodigosDeSalida(Base):
    def test_send_y_diferir_salen_antes_de_cualquier_politica(self):
        def frena(op, datos, opc):
            raise ValueError("la casa frena")
        politicas.registrar(types.SimpleNamespace(antes_de_armar=frena))
        i = self.id_de("Lista de precios")
        for llamada in (lambda: self.ad.responder(i, "x", send=True),
                        lambda: self.ad.responder(i, "x", diferir="2026-12-01 09:00"),
                        lambda: self.ad.reenviar(i, "dario@ejemplo.test", "x", send=True),
                        lambda: self.ad.nuevo("bruno@ejemplo.test", "x", "x", send=True),
                        lambda: self.ad.nuevo("bruno@ejemplo.test", "x", "x", diferir="2026-12-01 09:00")):
            with self.assertRaises(NoSoportado):
                llamada()

    def cortar_en_la_segunda_casilla(self):
        original = self.tb.atender

        def atender(orden, args):
            if orden == "carpetas" and args.get("cuenta") == "account2":
                raise puente.PuenteAusente("se cortó la tubería con Thunderbird")
            return original(orden, args)
        self.tb.atender = atender

    def test_el_puente_caido_no_es_un_aviso_por_casilla(self):
        self.cortar_en_la_segunda_casilla()
        with self.assertRaises(puente.PuenteAusente):
            self.ad.buscar(de="ana", todas=True)
        with self.assertRaises(puente.PuenteAusente):
            self.ad.listar(todas=True)

    def test_por_la_linea_de_comandos_sale_con_codigo_4(self):
        from mail import cli
        self.cortar_en_la_segunda_casilla()
        err = io.StringIO()
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as e:
                cli.main(["buscar", "--de", "ana", "--todas"], cliente="thunderbird")
        self.assertEqual(e.exception.code, 4)
        self.assertIn("se cortó la tubería", err.getvalue())


class TestPunto18CuerpoDeCrear(Base):
    def test_crear_recibe_el_cuerpo_ya_en_html_y_enviar_el_original(self):
        vistos = {}
        politicas.registrar(types.SimpleNamespace(
            antes_de_armar=lambda op, datos, opc: vistos.__setitem__(op, datos["cuerpo"])))
        self.ad.nuevo("bruno@ejemplo.test", "Hola", "Hola, ¿cómo va?", draft=True)
        self.assertEqual(vistos["enviar"], "Hola, ¿cómo va?")
        self.assertEqual(vistos["crear"], texto_a_html("Hola, ¿cómo va?"))
        html = "<p>Ya en HTML</p>"
        self.ad.nuevo("bruno@ejemplo.test", "Hola", html, draft=True)
        self.assertEqual((vistos["enviar"], vistos["crear"]), (html, html))


class TestLoQueUsaElEnsayo(Base):
    """`resolver_carpeta` y `en_papelera`: comprueban sin tocar nada (agregado al encargo, commit 5181a71)."""

    MUTAN = {"mover", "crear_carpeta", "importar", "actualizar_mensaje", "redactar", "guardar_redaccion"}

    def sin_cambios(self):
        self.assertEqual([o for o, _ in self.tb.llamadas if o in self.MUTAN], [])

    def test_resolver_carpeta(self):
        from mail.thunderbird.adaptador import CarpetaInexistente
        self.assertEqual(self.ad.resolver_carpeta("Proveedores"), "Proveedores")
        self.assertEqual(self.ad.resolver_carpeta("papelera"), "Papelera")
        self.assertEqual(self.ad.resolver_carpeta("Archivo", cuenta="Carpetas locales"), "Archivo")
        with self.assertRaises(CarpetaInexistente):
            self.ad.resolver_carpeta("No existe")
        self.tb.agregar("account2://Archivo", eml("Viejo"))
        i = next(f["entry_id"] for f in self.ad.listar("Archivo", cuenta="Carpetas locales"))
        self.assertEqual(self.ad.resolver_carpeta("Archivo", entry_id=i), "Archivo", "en la casilla del mail")
        self.sin_cambios()

    def test_en_papelera(self):
        i = self.id_de("Lista de precios")
        self.assertFalse(self.ad.en_papelera(i))
        en = self.ad.borrar(i)["entry_id"]
        self.tb.llamadas.clear()
        self.assertTrue(self.ad.en_papelera(en))
        self.sin_cambios()

    def test_ensayo_por_la_linea_de_comandos(self):
        import json
        from mail import cli
        en = self.ad.borrar(self.id_de("Lista de precios"))["entry_id"]
        self.tb.llamadas.clear()
        out = io.StringIO()
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["--json", "borrar", en, "--ensayo"], cliente="thunderbird")
        (fila,) = json.loads(out.getvalue())
        self.assertEqual(fila["accion"], "ya está en la Papelera: no se tocaría")
        out = io.StringIO()
        i = self.id_de("Pedido de cotización 001")
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["--json", "mover", i, "--carpeta", "Clientes", "--ensayo"], cliente="thunderbird")
        self.assertEqual(json.loads(out.getvalue())[0]["accion"], "movería a «Clientes»")
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(LookupError):
                cli.main(["--json", "mover", i, "--carpeta", "No existe", "--ensayo"], cliente="thunderbird")
        self.sin_cambios()


if __name__ == "__main__":
    unittest.main()
