"""El adaptador de Thunderbird contra un complemento simulado (sin Thunderbird, sin red): los diccionarios de §3,
las carpetas, los ids, las políticas de la casa y los borradores."""
import base64
import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from mail import NoSoportado, huella_eml, politicas
from mail.thunderbird import Adaptador, adaptador as A, borrador as B
from mail.thunderbird.adaptador import CarpetaInexistente

from thunderbird_simulado import PERSONA, ErrorSimulado, ThunderbirdSimulado, _carpeta, eml

CLAVES_FILA = {"fecha", "no_leido", "flagueado", "de", "asunto", "adjuntos", "entry_id"}
TABLA = "<p>Precios:</p><table><tr><th>Item</th><th>Precio</th></tr><tr><td>Tornillo</td><td>10</td></tr></table>"


class Base(unittest.TestCase):
    def setUp(self):
        politicas.registrar(None)
        self.tb = ThunderbirdSimulado()
        inbox = "account1://Inbox"
        self.n_cot = self.tb.agregar(inbox, eml("Pedido de cotización 001", dias=3, cc="Bruno Ensayo <bruno@ejemplo.test>",
                                               texto="¿Precio por 10 unidades?\n"))
        self.n_pre = self.tb.agregar(inbox, eml("Lista de precios", de="Carla Inventada <carla@ejemplo.test>", dias=2,
                                               html=TABLA, adjuntos=[("lista.bin", b"\x00\x01"),
                                                                     ("lista.bin", b"\x02")]))
        self.n_re = self.tb.agregar(inbox, eml("Re: Consulta de plazo", dias=1), leido=True)
        self.tb.agregar("account1://Inbox/Proveedores", eml("Factura", de="Dario Ficticio <dario@ejemplo.test>",
                                                          dias=5))
        self.ad = Adaptador(transporte=self.tb)
        self.tmp = tempfile.mkdtemp(prefix="mail-tb-")

    def tearDown(self):
        politicas.registrar(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def id_de(self, asunto, carpeta="inbox"):
        return next(f["entry_id"] for f in self.ad.listar(carpeta, n=50) if f["asunto"] == asunto)


class TestCasillasYCarpetas(Base):
    def test_cuentas_en_orden_con_la_predeterminada_primero(self):
        c = self.ad.cuentas()
        self.assertEqual([x["smtp"] for x in c], [PERSONA, ""])
        self.assertEqual(c[1]["store"], "Carpetas locales")
        self.assertEqual(set(c[0]), {"smtp", "store", "tipo", "pais"})

    def test_carpetas_de_la_raiz_y_de_la_entrada(self):
        rutas = {f["ruta"]: f["n"] for f in self.ad.carpetas("raiz")}
        self.assertEqual(rutas["Bandeja de entrada"], 3)
        self.assertEqual(rutas["Bandeja de entrada/Proveedores"], 1)
        self.assertIn("Clientes", rutas)
        self.assertEqual([f["ruta"] for f in self.ad.carpetas()], ["Proveedores"])
        self.assertEqual([f["ruta"] for f in self.ad.carpetas("raiz", profundidad=1)],
                         ["Bandeja de entrada", "Borradores", "Enviados", "Papelera", "Clientes"])

    def test_resolucion_de_carpetas(self):
        c = self.ad._carpeta
        self.assertEqual(c("inbox")["id"], "account1://Inbox")
        self.assertEqual(c("Borradores")["id"], "account1://Drafts")
        self.assertEqual(c("papelera", "Carpetas locales")["id"], "account2://Trash")
        self.assertEqual(c("Proveedores")["id"], "account1://Inbox/Proveedores")       # debajo de la entrada
        self.assertEqual(c("Clientes")["id"], "account1://Clientes")                   # en la raíz
        self.assertEqual(c("Bandeja de entrada/Proveedores")["id"], "account1://Inbox/Proveedores")
        self.assertEqual(c("raiz/Clientes")["id"], "account1://Clientes")
        self.assertEqual(c("/Clientes")["id"], "account1://Clientes")
        self.assertEqual(c("raiz")["nivel"], 0)
        with self.assertRaises(CarpetaInexistente):
            c("No existe")
        self.tb.o_crear_carpeta("account1://", "Proveedores")
        self.ad._arboles.clear()
        with self.assertRaisesRegex(CarpetaInexistente, "ambigua"):
            c("Proveedores")

    def test_una_carpeta_nueva_aparece_sin_reabrir(self):
        self.ad._carpeta("inbox")                       # árbol guardado
        self.tb.o_crear_carpeta("account1://", "Nueva")
        self.assertEqual(self.ad._carpeta("Nueva")["id"], "account1://Nueva")

    def test_la_bandeja_de_salida_no_se_lee(self):
        with self.assertRaisesRegex(ValueError, "salida"):
            self.ad.listar("salida", cuenta="Carpetas locales")

    def test_cuenta_desconocida(self):
        with self.assertRaisesRegex(ValueError, "no hay una casilla"):
            self.ad.listar(cuenta="nadie@ejemplo.test")


class TestLectura(Base):
    def test_listar_da_las_claves_de_siempre_mas_nuevo_primero(self):
        filas = self.ad.listar()
        self.assertEqual([set(f) for f in filas], [CLAVES_FILA] * 3)
        self.assertEqual([f["asunto"] for f in filas],
                         ["Re: Consulta de plazo", "Lista de precios", "Pedido de cotización 001"])
        self.assertEqual(filas[1]["adjuntos"], 2)
        self.assertEqual(filas[1]["de"], "Carla Inventada")
        self.assertRegex(filas[0]["fecha"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertRegex(filas[0]["entry_id"], r"^\d+\.[0-9a-f]{8}$")
        self.assertEqual(len(self.ad.listar(n=1)), 1)
        self.assertEqual([f["asunto"] for f in self.ad.listar(no_leidos=True)],
                         ["Lista de precios", "Pedido de cotización 001"])

    def test_leer(self):
        d = self.ad.leer(self.id_de("Pedido de cotización 001"))
        self.assertEqual(d["remitente_email"], "ana@ejemplo.test")
        self.assertEqual(d["para"], "Persona Prueba")
        self.assertEqual(d["para_emails"], [PERSONA])
        self.assertEqual(d["cc_emails"], ["bruno@ejemplo.test"])
        self.assertIn("10 unidades", d["cuerpo"])
        self.assertFalse(d["truncado"])
        self.assertTrue(d["message_id"].startswith("<"))
        corto = self.ad.leer(self.id_de("Pedido de cotización 001"), limite=5)
        self.assertEqual(len(corto["cuerpo"]), 5)
        self.assertTrue(corto["truncado"])
        self.assertNotIn("cuerpo", self.ad.leer(self.id_de("Lista de precios"), cuerpo=False))

    def test_el_id_comprueba_que_sigue_siendo_el_mismo_mail(self):
        i = self.id_de("Lista de precios")
        n, huella = i.split(".")
        with self.assertRaisesRegex(LookupError, "ya no es de un mail"):
            self.ad.leer(f"{n}.00000000")
        with self.assertRaisesRegex(LookupError, "ya no es de un mail"):
            self.ad.leer(f"999.{huella}")
        with self.assertRaisesRegex(ValueError, "inválido"):
            self.ad.leer("123")

    def test_buscar(self):
        asuntos = lambda filas: [f["asunto"] for f in filas if f.get("entry_id")]
        self.assertEqual(asuntos(self.ad.buscar(de="ana")), ["Re: Consulta de plazo", "Pedido de cotización 001"])
        self.assertEqual(asuntos(self.ad.buscar(de="carla@ejemplo")), ["Lista de precios"])
        self.assertEqual(asuntos(self.ad.buscar(asunto="Re: Consulta")), ["Re: Consulta de plazo"])
        self.assertEqual(asuntos(self.ad.buscar(con_adjuntos=True)), ["Lista de precios"])
        self.assertEqual(asuntos(self.ad.buscar(desde="2026-11-26", hasta="2026-11-26")), ["Lista de precios"])
        self.assertEqual(asuntos(self.ad.buscar(no_leidos=True, n=1)), ["Lista de precios"])
        rec = self.ad.buscar(de="dario", recursivo=True)
        self.assertEqual([(f["asunto"], f["carpeta"]) for f in rec], [("Factura", "Bandeja de entrada/Proveedores")])
        raiz = self.ad.buscar(de="dario", carpeta="raiz", recursivo=True)
        self.assertEqual(raiz[0]["carpeta"], "raiz/Bandeja de entrada/Proveedores")
        self.assertEqual(self.ad.buscar(de="dario"), [])

    def test_buscar_en_todas_dice_donde_no_pudo(self):
        filas = self.ad.buscar(de="ana", todas=True)
        self.assertEqual({f["casilla"] for f in filas}, {PERSONA})
        self.assertEqual(filas[0]["_avisos"], ["Carpetas locales (no tiene la carpeta pedida)"])
        self.assertEqual(self.ad.listar("Archivo", todas=True), [{"_avisos": [f"{PERSONA} (no tiene la carpeta pedida)"]}])

    def test_lo_que_no_puede_sale_con_no_soportado(self):
        with self.assertRaisesRegex(NoSoportado, "baje el correo"):
            self.ad.actualizar()
        with self.assertRaises(NoSoportado):
            self.ad.listar(actualizar=True)
        with self.assertRaises(NoSoportado):
            self.ad.buscar(asunto="x", actualizar=True)
        self.assertEqual(self.ad.buscar(asunto="nada", actualizar=None), [])     # el automático no refresca
        with self.assertRaisesRegex(NoSoportado, "este cliente no envía"):
            self.ad.enviar_borrador("1.00000000")
        with self.assertRaisesRegex(NoSoportado, "propio de Outlook"):
            self.ad.propio("marcas")

    def test_tablas_adjuntos_y_mail_entero(self):
        i = self.id_de("Lista de precios")
        self.assertEqual(self.ad.tablas(i), [[["Item", "Precio"], ["Tornillo", "10"]]])
        rutas = self.ad.guardar_adjuntos(i, os.path.join(self.tmp, "adj"))
        self.assertEqual([os.path.basename(r) for r in rutas], ["lista.bin", "lista_2.bin"])
        with open(rutas[1], "rb") as fh:
            self.assertEqual(fh.read(), b"\x02")
        ruta = self.ad.guardar_mail(i, os.path.join(self.tmp, "mails"))
        self.assertTrue(ruta.endswith(" Lista de precios.eml"), ruta)
        with open(ruta, "rb") as fh:
            self.assertIn(b"Subject: Lista de precios", fh.read())
        self.assertTrue(self.ad.guardar_mail(i, self.tmp, nombre="copia.eml").endswith(os.sep + "copia.eml"))

    def test_gal_en_las_libretas(self):
        self.tb.contactos = [
            ("Personal", "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Ana Prueba\r\nEMAIL;PREF=1:ana@ejemplo.test\r\nEND:VCARD"),
            ("Personal", "BEGIN:VCARD\r\nVERSION:4.0\r\nN:Ensayo;Bruno;;;\r\nEMAIL:bruno@ejemplo.test\r\n"
                         "EMAIL;PREF=1:bruno.e@ejemplo.test\r\nEND:VCARD"),
            ("Equipo", "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Ana Sin Mail\r\nEND:VCARD"),
        ]
        self.assertEqual(self.ad.gal("ana prueba"), [{"nombre": "Ana Prueba", "email": "ana@ejemplo.test",
                                                      "libreta": "Personal"}])
        self.assertEqual(self.ad.gal("ensayo")[0], {"nombre": "Bruno Ensayo", "email": "bruno.e@ejemplo.test",
                                                    "libreta": "Personal"})
        self.assertEqual(self.ad.gal("ana", n=1), [{"nombre": "Ana Prueba", "email": "ana@ejemplo.test",
                                                    "libreta": "Personal"}])
        with self.assertRaises(ValueError):
            self.ad.gal("  ")


class TestCambios(Base):
    def test_mover_da_el_id_nuevo_y_el_viejo_se_niega(self):
        i = self.id_de("Lista de precios")
        r = self.ad.mover(i, "Clientes")
        self.assertEqual((r["asunto"], r["carpeta"]), ("Lista de precios", "Clientes"))
        self.assertNotEqual(r["entry_id"], i)
        self.assertNotEqual(r["entry_id"].split(".")[1], i.split(".")[1], "la huella cubre la carpeta")
        self.assertEqual(self.ad.leer(r["entry_id"])["asunto"], "Lista de precios")
        with self.assertRaises(LookupError):
            self.ad.leer(i)

    def test_mover_sin_cuenta_queda_en_la_casilla_del_mail(self):
        n = self.tb.agregar("account2://Archivo", eml("Viejo"))
        i = next(f["entry_id"] for f in self.ad.listar("Archivo", cuenta="Carpetas locales"))
        self.assertEqual(self.ad.mover(i, "papelera")["carpeta"], "Papelera")
        self.assertNotIn(n, self.tb.mensajes)
        self.assertEqual([m["carpeta"] for m in self.tb.mensajes.values() if m["carpeta"].startswith("account2")],
                         ["account2://Trash"])

    def test_crear_carpeta(self):
        self.assertEqual(self.ad.crear_carpeta("raiz/Obras"), {"carpeta": "Obras", "ruta": "raiz/Obras", "creada": True})
        self.assertFalse(self.ad.crear_carpeta("raiz/Obras")["creada"])
        self.assertEqual(self.ad.crear_carpeta("Proveedores/Empresa")["ruta"], "Proveedores/Empresa")
        self.assertEqual(self.ad.crear_carpeta("/Otra")["ruta"], "raiz/Otra")
        with self.assertRaises(ValueError):
            self.ad.crear_carpeta("Suelta")
        with self.assertRaises(CarpetaInexistente):
            self.ad.crear_carpeta("No existe/Hija")

    def test_borrar_va_a_la_papelera_y_no_borra_para_siempre(self):
        r = self.ad.borrar(self.id_de("Lista de precios"))
        self.assertEqual(r["carpeta"], "Papelera")
        self.assertEqual(self.tb.mensajes[int(r["entry_id"].split(".")[0])]["carpeta"], "account1://Trash")
        with self.assertRaisesRegex(RuntimeError, "ya está en la Papelera"):
            self.ad.borrar(r["entry_id"])
        self.assertNotIn("borrar", [o for o, _ in self.tb.llamadas])

    def test_marcas(self):
        i = self.id_de("Pedido de cotización 001")
        self.assertEqual(self.ad.marcar_leido(i), {"asunto": "Pedido de cotización 001", "no_leido": False})
        self.assertEqual(self.ad.marcar_leido(i, leido=False)["no_leido"], True)
        self.assertEqual(self.ad.marcar(i)["flagueado"], True)
        self.assertEqual([f["asunto"] for f in self.ad.buscar(flagueados=True)], ["Pedido de cotización 001"])
        self.assertEqual(self.ad.desmarcar(i)["flagueado"], False)


class TestBorradores(Base):
    def borradores(self):
        return self.tb.en_carpeta("account1://Drafts")

    def html(self, msg):
        return B.parte_html(msg).get_content()

    def test_nuevo_draft_con_firma_y_sin_ventana(self):
        r = self.ad.nuevo("bruno@ejemplo.test; carla@ejemplo.test", "Hola", "<p>Primera línea.</p>",
                          cc=["dario@ejemplo.test"], draft=True)
        self.assertEqual(r, ">> guardado en BORRADORES (revisalo en Thunderbird): Hola")
        (msg,) = self.borradores().values()
        self.assertEqual(msg["To"], "bruno@ejemplo.test, carla@ejemplo.test")
        self.assertEqual(msg["Cc"], "dario@ejemplo.test")
        h = self.html(msg)
        self.assertLess(h.index("Primera línea"), h.index("moz-signature"))
        self.assertEqual(self.tb.redacciones, {})

    def test_nuevo_sin_draft_deja_la_ventana(self):
        r = self.ad.nuevo("bruno@ejemplo.test", "Hola", "Texto plano.\n\nOtro párrafo.")
        self.assertTrue(r.startswith(">> BORRADOR en carpeta Borradores y ABIERTO en ventana"))
        self.assertEqual(len(self.tb.redacciones), 1)
        self.assertIn("<p style='margin:0 0 10px 0'>Otro párrafo.</p>", self.html(next(iter(self.borradores().values()))))

    def test_nuevo_desde_otra_identidad(self):
        self.ad.nuevo("bruno@ejemplo.test", "Hola", "x", cuenta="ventas@ejemplo.test", draft=True)
        (msg,) = self.borradores().values()
        self.assertIn("ventas@ejemplo.test", msg["From"])
        with self.assertRaisesRegex(ValueError, "no hay una identidad"):
            self.ad.nuevo("bruno@ejemplo.test", "Hola", "x", cuenta="nadie@ejemplo.test", draft=True)

    def test_envio_y_diferido_no_soportados_sin_abrir_ventana(self):
        with self.assertRaisesRegex(NoSoportado, "permiso para enviar"):
            self.ad.nuevo("bruno@ejemplo.test", "Hola", "x", send=True)
        with self.assertRaisesRegex(NoSoportado, "diferida"):
            self.ad.nuevo("bruno@ejemplo.test", "Hola", "x", diferir="2026-12-01 09:00")
        with self.assertRaises(NoSoportado):
            self.ad.responder(self.id_de("Lista de precios"), "x", send=True)
        with self.assertRaises(NoSoportado):
            self.ad.reenviar(self.id_de("Lista de precios"), "bruno@ejemplo.test", "x", send=True)
        with self.assertRaisesRegex(NoSoportado, "--draft o --display"):
            self.ad.prueba()
        self.assertEqual(self.tb.pedidos("redactar"), [])

    def test_responder_en_el_hilo_con_el_texto_arriba(self):
        i = self.id_de("Pedido de cotización 001")
        r = self.ad.responder(i, "Gracias, va la cotización.", draft=True)
        self.assertEqual(r, ">> respuesta en BORRADORES (revisala en Thunderbird): Re: Pedido de cotización 001")
        (msg,) = self.borradores().values()
        original = self.ad.leer(i)["message_id"]
        self.assertEqual(msg["In-Reply-To"], original)
        self.assertIn(original, msg["References"])
        h = self.html(msg)
        self.assertLess(h.index("Gracias, va la"), h.index("moz-cite-prefix"))
        self.assertIn("10 unidades", h)

    def test_responder_a_todos_quitar_y_copias(self):
        i = self.id_de("Pedido de cotización 001")
        r = self.ad.responder(i, "Hola.", responder_a_todos=True, quitar=["bruno"], cc=["elena@ejemplo.test"],
                              draft=True)
        self.assertIn("[fuera del hilo: Bruno Ensayo <bruno@ejemplo.test>]", r)
        (msg,) = self.borradores().values()
        self.assertEqual(msg["Cc"], "elena@ejemplo.test")
        self.assertEqual(self.tb.pedidos("redactar")[0]["tipo"], "responder_todos")

    def test_responder_desde_una_casilla_que_no_esta(self):
        r = self.ad.responder(self.id_de("Pedido de cotización 001"), "x", desde_casilla="otra@ejemplo.test",
                              draft=True)
        self.assertIn("no es una identidad de este Thunderbird", r)
        r = self.ad.responder(self.id_de("Lista de precios"), "x", desde_casilla="ventas@ejemplo.test", draft=True)
        self.assertEqual(self.tb.pedidos("redactar")[-1]["detalles"], {"identityId": "id2"})

    def test_reenviar(self):
        r = self.ad.reenviar(self.id_de("Lista de precios"), ["dario@ejemplo.test"], "Te reenvío.", draft=True)
        self.assertEqual(r, ">> reenvio en BORRADORES: Fwd: Lista de precios")
        (msg,) = self.borradores().values()
        self.assertEqual(msg["To"], "dario@ejemplo.test")
        self.assertEqual(B.nombres_adjuntos(msg), ["lista.bin", "lista.bin"])

    def test_adjuntos_al_armar_y_archivo_que_falta(self):
        ruta = os.path.join(self.tmp, "anexo.txt")
        with open(ruta, "w", encoding="utf-8") as fh:
            fh.write("anexo")
        self.ad.nuevo("bruno@ejemplo.test", "Con anexo", "x", attachments=[ruta], draft=True)
        self.assertEqual(B.nombres_adjuntos(next(iter(self.borradores().values()))), ["anexo.txt"])
        with self.assertRaises(FileNotFoundError):
            self.ad.responder(self.id_de("Lista de precios"), "x", attachments=[ruta + ".no"], draft=True)
        self.assertEqual(len(self.tb.pedidos("redactar")), 1)          # falló antes de abrir la ventana

    def test_prueba_a_la_casilla_propia(self):
        self.assertEqual(self.ad.prueba(send=False, draft=True), f">> prueba en BORRADORES para {PERSONA}.")
        (msg,) = self.borradores().values()
        self.assertEqual(msg["To"], PERSONA)

    def test_abrir(self):
        i = self.id_de("Lista de precios")
        self.assertEqual(self.ad.abrir(i), ">> abierto en ventana: Lista de precios")
        self.assertEqual(self.tb.abiertos, [self.n_pre])


class TestPoliticas(Base):
    def registrar(self, **puntos):
        politicas.registrar(types.SimpleNamespace(**puntos))

    def test_opcion_de_la_casa_sin_politica_es_un_error(self):
        with self.assertRaisesRegex(TypeError, "sin una política"):
            self.ad.nuevo("bruno@ejemplo.test", "x", "x", draft=True, tipo_pedido="RFQ")

    def test_puntos_de_un_mail_nuevo_como_en_outlook(self):
        vistos = []

        def cuerpo(op, b, opc):
            vistos.append(("cuerpo", op, b.HTMLBody.count("moz-signature")))
            b.CC = "compras@ejemplo.test"

        self.registrar(antes_de_armar=lambda op, datos, opc: vistos.append(("antes", op, sorted(datos))),
                       con_cuerpo=cuerpo,
                       despues_de_armar=lambda op, b, opc: vistos.append(("despues", op)) or [],
                       antes_de_despachar=lambda b: vistos.append(("despachar",)),
                       cuenta_por_defecto=lambda opc: "ventas@ejemplo.test")
        self.ad.nuevo("bruno@ejemplo.test", "Pedido", "x", draft=True, tipo_pedido="RFQ")
        datos = ["attachments", "bcc", "cc", "cuerpo", "to"]
        self.assertEqual(vistos, [("antes", "enviar", datos), ("antes", "crear", datos), ("cuerpo", "crear", 1)])
        (msg,) = self.tb.en_carpeta("account1://Drafts").values()
        self.assertEqual(msg["Cc"], "compras@ejemplo.test")
        self.assertIn("ventas@ejemplo.test", msg["From"])

    def test_puntos_de_responder_y_reenviar_como_en_outlook(self):
        vistos = []

        def despues(op, b, opc):
            vistos.append(("despues", op, list(b.cc), opc))
            b.CC = b.CC + "; compras@ejemplo.test" if b.CC else "compras@ejemplo.test"
            return ["[copia a compras]"]

        self.registrar(antes_de_armar=lambda op, datos, opc: vistos.append(("antes", op)),
                       con_cuerpo=lambda op, b, opc: vistos.append(("cuerpo", op, list(b.cc))),
                       despues_de_armar=despues)
        i = self.id_de("Pedido de cotización 001")
        r = self.ad.responder(i, "x", responder_a_todos=True, quitar=["bruno"], draft=True, tipo_pedido="RFQ")
        self.assertTrue(r.endswith("[fuera del hilo: Bruno Ensayo <bruno@ejemplo.test>]  [copia a compras]"), r)
        self.assertEqual(vistos, [("antes", "responder"), ("cuerpo", "responder", ["Bruno Ensayo <bruno@ejemplo.test>"]),
                                  ("despues", "responder", [], {"tipo_pedido": "RFQ"})])
        vistos.clear()
        self.ad.reenviar(i, "dario@ejemplo.test", "x", cc="bruno@ejemplo.test", quitar=["bruno"], draft=True)
        self.assertEqual(vistos, [("antes", "reenviar"), ("cuerpo", "reenviar", []), ("despues", "reenviar", [], {})])
        with self.assertRaisesRegex(TypeError, "sin una política"):
            politicas.registrar(None)
            self.ad.reenviar(i, "dario@ejemplo.test", "x", draft=True, tipo_pedido="RFQ")
        self.assertEqual(sorted(str(m["Cc"]) for m in self.tb.en_carpeta("account1://Drafts").values()),
                         ["compras@ejemplo.test", "compras@ejemplo.test"])

    def test_la_casa_frena_antes_de_abrir_la_ventana(self):
        def frena(op, datos, opc):
            raise ValueError("falta el número de pedido")
        self.registrar(antes_de_armar=frena)
        with self.assertRaisesRegex(ValueError, "número de pedido"):
            self.ad.responder(self.id_de("Lista de precios"), "x", draft=True)
        self.assertEqual(self.tb.pedidos("redactar"), [])

    def test_si_la_casa_frena_con_la_ventana_abierta_se_cierra_sin_guardar(self):
        def frena(op, b, opc):
            raise RuntimeError("enlace interno a un externo")
        self.registrar(con_cuerpo=frena)
        with self.assertRaisesRegex(RuntimeError, "enlace interno"):
            self.ad.nuevo("bruno@ejemplo.test", "x", "x")
        self.assertEqual(self.tb.redacciones, {})
        self.assertEqual(len(self.tb.pedidos("descartar_redaccion")), 1)
        self.assertEqual(self.tb.en_carpeta("account1://Drafts"), {})

    def test_cuerpo_html_de_la_casa_en_la_respuesta(self):
        self.registrar(cuerpo_html=lambda texto, opc: f"<p class='casa'>{texto}</p>")
        self.ad.responder(self.id_de("Lista de precios"), "Hola", draft=True)
        (msg,) = self.tb.en_carpeta("account1://Drafts").values()
        self.assertIn("<p class='casa'>Hola</p>", B.parte_html(msg).get_content())


class TestCambiosAUnBorrador(Base):
    def setUp(self):
        super().setUp()
        self.ad.responder(self.id_de("Pedido de cotización 001"), "Texto original.", draft=True)
        self.bid = self.id_de("Re: Pedido de cotización 001", "borradores")

    def borrador(self):
        (msg,) = self.tb.en_carpeta("account1://Drafts").values()
        return msg

    def test_editar_el_cuerpo_conserva_firma_cita_y_sobre(self):
        r = self.ad.editar_borrador(self.bid, "Texto corregido.")
        self.assertNotEqual(r["entry_id"], self.bid)
        self.assertEqual(r["para"], "ana@ejemplo.test")
        msg = self.borrador()
        h = B.parte_html(msg).get_content()
        self.assertIn("Texto corregido.", h)
        self.assertNotIn("Texto original.", h)
        self.assertIn("moz-signature", h)
        self.assertIn("10 unidades", h)
        self.assertTrue(msg["In-Reply-To"])
        self.assertIsNone(msg["X-Mozilla-Status"])
        papelera = self.tb.en_carpeta("account1://Trash")
        self.assertEqual([str(m["Subject"]) for m in papelera.values()], ["Re: Pedido de cotización 001"])
        with self.assertRaises(LookupError):
            self.ad.leer(self.bid)

    def test_reemplazo_literal_y_asunto(self):
        r = self.ad.editar_borrador(self.bid, reemplazar="original", por="corregido", nuevo_asunto="Re: Cotización")
        self.assertEqual(r["asunto"], "Re: Cotización")
        self.assertIn("Texto corregido.", B.parte_html(self.borrador()).get_content())
        with self.assertRaisesRegex(RuntimeError, "exactamente una vez"):
            self.ad.editar_borrador(r["entry_id"], reemplazar="no está", por="x")

    def test_validaciones_como_en_outlook(self):
        for kw, error in [({"cuerpo": "x", "reemplazar": "a", "por": "b"}, "elegi"), ({"cuerpo": " "}, "vacio"),
                          ({"cuerpo": "x", "por": "b"}, "--por"), ({"cuerpo": "x", "nuevo_asunto": " "}, "asunto")]:
            with self.assertRaisesRegex(ValueError, error):
                self.ad.editar_borrador(self.bid, **kw)

    def test_solo_borradores_y_cerrados(self):
        with self.assertRaisesRegex(RuntimeError, "no es un borrador"):
            self.ad.editar_borrador(self.id_de("Lista de precios"), "x")
        self.ad.responder(self.id_de("Lista de precios"), "abierto", draft=False)
        bid = self.id_de("Re: Lista de precios", "borradores")
        with self.assertRaisesRegex(RuntimeError, "abierto en una ventana"):
            self.ad.editar_borrador(bid, "x")

    def test_si_la_verificacion_falla_queda_el_original(self):
        original = B.cambiar_destinatarios

        def rompe(msg, to=None, cc=None):
            original(msg, to, cc)
            B.cambiar_asunto(msg, "otro asunto")
        with mock.patch.object(B, "cambiar_destinatarios", rompe):
            with self.assertRaisesRegex(RuntimeError, "no quedó como se esperaba"):
                self.ad.cambiar_destinatarios(self.bid, to="elena@ejemplo.test")
        self.assertEqual(str(self.borrador()["To"]), "Ana Prueba <ana@ejemplo.test>")
        self.assertEqual([str(m["Subject"]) for m in self.tb.en_carpeta("account1://Trash").values()],
                         ["otro asunto"])

    def test_destinatarios(self):
        r = self.ad.cambiar_destinatarios(self.bid, to="elena@ejemplo.test, fede@ejemplo.test", cc="")
        self.assertEqual(r["para"], ["elena@ejemplo.test", "fede@ejemplo.test"])
        self.assertEqual(r["cc"], [])
        with self.assertRaisesRegex(ValueError, "no puede quedar vacio"):
            self.ad.cambiar_destinatarios(r["entry_id"], to="")
        with self.assertRaisesRegex(ValueError, "nada que cambiar"):
            self.ad.cambiar_destinatarios(r["entry_id"])

    def test_adjuntos_de_un_borrador(self):
        a = os.path.join(self.tmp, "anexo.txt")
        b = os.path.join(self.tmp, "anexo-v2.txt")
        for ruta in (a, b):
            with open(ruta, "w", encoding="utf-8") as fh:
                fh.write(ruta)
        r = self.ad.agregar_adjunto(self.bid, a)
        self.assertEqual(r["adjuntos"], ["anexo.txt"])
        i = self.id_de("Re: Pedido de cotización 001", "borradores")
        with self.assertRaisesRegex(RuntimeError, "ya tiene un adjunto"):
            self.ad.agregar_adjunto(i, a)
        r = self.ad.reemplazar_adjunto(i, b, nombre="ANEXO.txt")
        self.assertEqual((r["reemplazado"], r["nuevo"], r["adjuntos"]), ("ANEXO.txt", "anexo-v2.txt", ["anexo-v2.txt"]))
        i = self.id_de("Re: Pedido de cotización 001", "borradores")
        with self.assertRaisesRegex(RuntimeError, "exactamente 1 adjunto"):
            self.ad.quitar_adjunto(i, "no-esta.txt")
        self.assertEqual(self.ad.quitar_adjunto(i, "anexo-v2.txt")["adjuntos"], [])


class TestLineaDeComandos(Base):
    def correr(self, *argv):
        from mail import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                cli.main(list(argv), cliente="thunderbird")
                codigo = 0
            except SystemExit as e:
                codigo = e.code
        return codigo, out.getvalue(), err.getvalue()

    def test_listar_imprime_como_outlook(self):
        codigo, out, _ = self.correr("listar", "--n", "2")
        self.assertEqual(codigo, 0)
        lineas = out.splitlines()
        self.assertEqual(lineas[0], "(2 mails)")
        self.assertRegex(lineas[1], r"^\d{4}-\d\d-\d\d \d\d:\d\d \| leido    \| Ana Prueba {18} \| Re: Consulta de plazo$")
        self.assertRegex(lineas[2], r"^    id: \d+\.[0-9a-f]{8}$")
        self.assertIn("[2 adj]", lineas[3])

    def test_lo_que_no_puede_sale_con_codigo_3(self):
        codigo, _, err = self.correr("actualizar")
        self.assertEqual(codigo, 3)
        self.assertIn("thunderbird: actualizar no está disponible", err)
        codigo, _, _ = self.correr("enviar-borrador", "1.00000000")
        self.assertEqual(codigo, 3)

    def test_capacidades(self):
        codigo, out, _ = self.correr("capacidades")
        self.assertEqual(codigo, 0)
        self.assertIn("cliente: thunderbird", out)
        self.assertIn("envio                no: el complemento no tiene ese permiso", out)

    def test_responder_por_la_linea_de_comandos(self):
        cuerpo = os.path.join(self.tmp, "cuerpo.txt")
        with open(cuerpo, "w", encoding="utf-8") as fh:
            fh.write("Gracias, ¿lo vemos el lunes?")
        i = self.id_de("Pedido de cotización 001")
        codigo, out, _ = self.correr("--json", "responder", i, "--body-file", cuerpo, "--draft")
        self.assertEqual(codigo, 0, out)
        self.assertIn('"estado": ">> respuesta en BORRADORES', out)
        (msg,) = self.tb.en_carpeta("account1://Drafts").values()
        self.assertIn("¿lo vemos el lunes?", B.parte_html(msg).get_content())


class TestBorradorEnPython(unittest.TestCase):
    def test_reemplazar_propio_falla_si_no_hay_texto_arriba_de_la_cita(self):
        doc = '<html><body><div class="moz-cite-prefix">X escribió:</div><blockquote type="cite">a</blockquote>' \
              '<p>abajo</p></body></html>'
        with self.assertRaisesRegex(RuntimeError, "no hay texto propio"):
            B.reemplazar_propio(doc, "<p>nuevo</p>")
        sin_marca = "<html><body><p>viejo</p></body></html>"
        self.assertEqual(B.reemplazar_propio(sin_marca, "<p>nuevo</p>"), "<html><body><p>nuevo</p></body></html>")

    def test_alias_de_outlook_en_el_borrador(self):
        b = B.Borrador({"to": ["a@ejemplo.test"], "cc": [], "subject": "x", "body": "<body></body>"}, "nuevo")
        b.CC = "b@ejemplo.test; c@ejemplo.test"
        b.Subject = "y"
        self.assertEqual(b.cambios()["cc"], ["b@ejemplo.test", "c@ejemplo.test"])
        self.assertEqual((b.To, b.Subject), ("a@ejemplo.test", "y"))

    def test_redaccion_en_texto_plano(self):
        b = B.Borrador({"isPlainText": True, "plainTextBody": "-- \nFirma"}, "nuevo")
        b.poner_cuerpo("<p>Hola</p><p>Chau</p>")
        self.assertEqual(b.cambios()["plainTextBody"], "Hola\n\nChau\n\n-- \nFirma")
        self.assertNotIn("body", b.cambios())


# --------------------------------------------------------------------------- el borrador con la forma del MailItem
IRT = "http://schemas.microsoft.com/mapi/proptag/0x1042001F"
REFS = "http://schemas.microsoft.com/mapi/proptag/0x1039001F"
EJEMPLO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ejemplo", "fachadas",
                       "politicas_de_la_casa.py")


def _borrador(operacion="responder", **detalles):
    base = {"to": ["Cliente Prueba <cliente@cliente.test>", "catchall@ejemplo.test"],
            "cc": ["Bruno Ensayo <bruno@ejemplo.test>"], "bcc": ["archivo@ejemplo.test"],
            "replyTo": ["catchall@ejemplo.test", "persona@ejemplo.test"], "subject": "Re: x", "body": "<body></body>",
            "plainTextBody": "Hola.", "type": "reply",
            "relatedHeaders": {"messageId": "<p1@cliente.test>", "inReplyTo": "<a1.gestion-venta@ejemplo.test>",
                               "references": "<a1.gestion-venta@ejemplo.test>"}}
    base.update(detalles)
    return B.Borrador(base, operacion)


class TestBorradorComoMailItem(unittest.TestCase):
    """Lo que una política escrita para el `MailItem` de Outlook le pide al borrador (CONTRATO §7.2, «Políticas»):
    una prueba por cada cosa que usa."""

    def test_recipients_count_item_desde_1_address_name_y_type(self):
        r = _borrador().Recipients
        self.assertEqual(r.Count, 4)
        self.assertEqual(len(r), 4)
        vistos = [(r.Item(i).Address, r.Item(i).Name, r.Item(i).Type) for i in range(1, r.Count + 1)]
        self.assertEqual(vistos, [("cliente@cliente.test", "Cliente Prueba", 1),
                                  ("catchall@ejemplo.test", "catchall@ejemplo.test", 1),
                                  ("bruno@ejemplo.test", "Bruno Ensayo", 2),
                                  ("archivo@ejemplo.test", "archivo@ejemplo.test", 3)])
        self.assertEqual([d.Address for d in r], [v[0] for v in vistos])
        for fuera in (0, 5):
            with self.assertRaises(IndexError):
                r.Item(fuera)

    def test_remove_quita_de_su_lista_aunque_crucen_listas(self):
        b = _borrador()
        b.Recipients.Remove(3)                       # el primero de CC
        self.assertEqual((b.para, b.cc, b.cco), (["Cliente Prueba <cliente@cliente.test>", "catchall@ejemplo.test"],
                                                 [], ["archivo@ejemplo.test"]))
        b.Recipients.Remove(1)
        self.assertEqual(b.para, ["catchall@ejemplo.test"])
        self.assertEqual(b.Recipients.Count, 2)

    def test_add_agrega_como_para_y_type_lo_mueve_de_lista(self):
        b = _borrador()
        nuevo = b.Recipients.Add("dario@ejemplo.test")
        self.assertEqual((nuevo.Type, b.para[-1]), (1, "dario@ejemplo.test"))
        nuevo.Type = 2
        self.assertNotIn("dario@ejemplo.test", b.para)
        self.assertEqual(b.cc[-1], "dario@ejemplo.test")
        nuevo.Type = 3
        self.assertEqual((b.cc, b.cco[-1]), (["Bruno Ensayo <bruno@ejemplo.test>"], "dario@ejemplo.test"))
        b.Recipients.Item(1).Type = 1                # al mismo tipo: no cambia nada
        self.assertEqual(b.para[0], "Cliente Prueba <cliente@cliente.test>")
        with self.assertRaises(ValueError):
            nuevo.Type = 4
        with self.assertRaises(ValueError):
            b.Recipients.Add("  ")
        self.assertTrue(b.Recipients.ResolveAll())
        self.assertTrue(nuevo.Resolve() and nuevo.Resolved)

    def test_el_patron_de_outlook_para_pasar_a_cc(self):
        """`Remove` de mayor a menor y después `Add(dir).Type = 2`, como lo escribe una política de Outlook."""
        b = _borrador()
        recs = b.Recipients
        mover = [(i, recs.Item(i).Address) for i in range(1, recs.Count + 1)
                 if "catchall@" in recs.Item(i).Address and recs.Item(i).Type != 2]
        for i, _ in sorted(mover, reverse=True):
            recs.Remove(i)
        for _, d in mover:
            recs.Add(d).Type = 2
        recs.ResolveAll()
        self.assertEqual(b.cambios()["to"], ["Cliente Prueba <cliente@cliente.test>"])
        self.assertEqual(b.cambios()["cc"], ["Bruno Ensayo <bruno@ejemplo.test>", "catchall@ejemplo.test"])

    def test_reply_recipients_sobre_reply_to(self):
        b = _borrador()
        rr = b.ReplyRecipients
        self.assertEqual([rr.Item(i).Address for i in range(1, rr.Count + 1)],
                         ["catchall@ejemplo.test", "persona@ejemplo.test"])
        rr.Remove(1)
        rr.Add("ventas@ejemplo.test")
        self.assertEqual(b.cambios()["replyTo"], ["persona@ejemplo.test", "ventas@ejemplo.test"])
        with self.assertRaisesRegex(ValueError, "Reply-To"):
            rr.Item(1).Type = 2
        self.assertEqual(B.Borrador({}, "crear").cambios()["replyTo"], [])

    def test_body_es_el_texto_plano(self):
        b = _borrador()
        self.assertEqual(b.Body, "Hola.")
        b.Body = None
        self.assertEqual(b.texto, "")

    def test_property_accessor_da_el_hilo_del_borrador(self):
        b = _borrador()
        pa = b.PropertyAccessor
        self.assertEqual(pa.GetProperty(IRT), "<p1@cliente.test>")
        self.assertEqual(pa.GetProperty(REFS), "<a1.gestion-venta@ejemplo.test> <p1@cliente.test>")
        self.assertEqual(pa.GetProperty("0x1042001f"), "<p1@cliente.test>")      # la proptag sola, sin mayúsculas
        pa.SetProperty(REFS, "  <p1@cliente.test>\r\n ")
        pa.DeleteProperty(IRT)
        with self.assertRaises(B.PropiedadInexistente):
            pa.GetProperty(IRT)
        self.assertEqual(b.hilo_cambiado(), {"In-Reply-To": None, "References": "<p1@cliente.test>"})
        self.assertNotIn("References", b.cambios())          # no viaja por setComposeDetails: la API no deja
        with self.assertRaises(B.PropiedadNoSoportada):
            pa.GetProperty("http://schemas.microsoft.com/mapi/proptag/0x0037001F")
        with self.assertRaises(B.PropiedadNoSoportada):
            pa.SetProperty("0x0037001F", "x")

    def test_sin_hilo_en_un_mail_nuevo(self):
        b = B.Borrador({"type": "new"}, "crear")
        for prop in (IRT, REFS):
            with self.assertRaises(B.PropiedadInexistente):
                b.PropertyAccessor.GetProperty(prop)
        self.assertEqual(b.hilo_cambiado(), {})

    def test_un_reenvio_tiene_el_message_id_del_reenviado_en_las_dos(self):
        b = _borrador("reenviar", type="forward")
        self.assertEqual(b.PropertyAccessor.GetProperty(IRT), "<p1@cliente.test>")
        self.assertEqual(b.PropertyAccessor.GetProperty(REFS), "<p1@cliente.test>")
        self.assertEqual(b.hilo_cambiado(), {})
        sin_tipo = B.hilo_de_la_redaccion({"relatedHeaders": {"messageId": "p@x.test"}}, "reenviar")
        self.assertEqual(sin_tipo, {"In-Reply-To": "<p@x.test>", "References": "<p@x.test>"})
        sin_mid = B.hilo_de_la_redaccion({"type": "forward", "relatedHeaders": {"messageId": ""}}, "reenviar")
        self.assertEqual(sin_mid, {"In-Reply-To": None, "References": None})

    def test_references_largas_van_enteras(self):
        refs = " ".join(f"<r{i}@x.test>" for i in range(40))
        h = B.hilo_de_la_redaccion({"type": "reply", "relatedHeaders": {"messageId": "<p@x.test>",
                                                                        "references": refs}}, "responder")
        self.assertEqual(len(h["References"].split()), 41)

    def test_el_hilo_de_una_respuesta_como_lo_arma_thunderbird(self):
        h = B.hilo_de_la_redaccion
        con_refs = {"type": "reply", "relatedHeaders": {"messageId": "<p@x.test>", "inReplyTo": "<a@x.test>",
                                                        "references": "<r@x.test>\r\n <a@x.test>"}}
        self.assertEqual(h(con_refs, "responder"), {"In-Reply-To": "<p@x.test>",
                                                    "References": "<r@x.test> <a@x.test> <p@x.test>"})
        solo_irt = {"type": "reply", "relatedHeaders": {"messageId": "p@x.test", "inReplyTo": "<a@x.test>"}}
        self.assertEqual(h(solo_irt, "responder"), {"In-Reply-To": "<p@x.test>",
                                                    "References": "<a@x.test> <p@x.test>"})
        sin_mid = {"type": "reply", "relatedHeaders": {"messageId": "", "references": "<a@x.test>"}}
        self.assertEqual(h(sin_mid, "responder"), {"In-Reply-To": None, "References": "<a@x.test>"})
        self.assertEqual(h({"type": "reply"}, "responder"), {"In-Reply-To": None, "References": None})


class TestHiloEnThunderbird(Base):
    """Las cabeceras del hilo del borrador sobre el simulado, y su escritura cuando una política las cambia (CONTRATO
    §7.2, «Cambios a un borrador»)."""

    def setUp(self):
        super().setUp()
        inbox = "account1://Inbox"
        self.abuelo = "<a1.gestion-venta@ejemplo.test>"
        self.padre = "<p1@cliente.test>"
        self.tb.agregar(inbox, eml("Cotización 77", de="Sistema de Gestión <ventas@ejemplo.test>",
                                   para="Cliente Prueba <cliente@cliente.test>", message_id=self.abuelo, dias=4))
        self.tb.agregar(inbox, eml("Re: Cotización 77", de="Cliente Prueba <cliente@cliente.test>",
                                   message_id=self.padre, dias=1,
                                   extra={"In-Reply-To": self.abuelo, "References": self.abuelo,
                                          "Reply-To": "Cliente Prueba <cliente@cliente.test>, catchall@ejemplo.test"}))
        self.tb.reply_to = ["catchall@ejemplo.test", "persona@ejemplo.test"]

    def borradores(self):
        return list(self.tb.en_carpeta("account1://Drafts").values())

    def test_hilo_de_tres_mensajes_in_reply_to_es_el_padre(self):
        vistos = {}

        def mira(op, b, opc):
            vistos["irt"] = b.PropertyAccessor.GetProperty(IRT)
            vistos["refs"] = b.PropertyAccessor.GetProperty(REFS)

        politicas.registrar(types.SimpleNamespace(despues_de_armar=mira))
        self.ad.responder(self.id_de("Re: Cotización 77"), "Gracias.", draft=True)
        self.assertEqual(vistos["irt"], self.padre)
        self.assertNotEqual(vistos["irt"], self.abuelo)
        self.assertEqual(vistos["refs"], f"{self.abuelo} {self.padre}")
        (msg,) = self.borradores()                    # sin cambios en el hilo: no se reescribe
        self.assertEqual((str(msg["In-Reply-To"]), " ".join(str(msg["References"]).split())),
                         (vistos["irt"], vistos["refs"]))
        self.assertEqual(self.tb.pedidos("importar"), [])

    def test_politicas_del_ejemplo_catchall_a_cc(self):
        politicas.cargar_archivo(EJEMPLO)
        self.ad.responder(self.id_de("Re: Cotización 77"), "Gracias.", draft=True)
        (msg,) = self.borradores()
        self.assertEqual(str(msg["To"]), "Cliente Prueba <cliente@cliente.test>")
        self.assertEqual(str(msg["Cc"]), "catchall@ejemplo.test")
        self.assertEqual(str(msg["References"]), f"{self.abuelo} {self.padre}")     # sin la opción, el hilo queda
        self.assertEqual(self.tb.pedidos("importar"), [])

    def test_politicas_del_ejemplo_fuera_del_sistema_reescribe_el_hilo(self):
        politicas.cargar_archivo(EJEMPLO)
        r = self.ad.responder(self.id_de("Re: Cotización 77"), "Gracias.", fuera_del_sistema=True)
        self.assertIn("[fuera del sistema de gestión]", r)
        self.assertIn("[hilo del borrador reescrito: References]", r)
        (msg,) = self.borradores()                    # el guardado por la ventana fue a la Papelera
        self.assertEqual(str(msg["To"]), "Cliente Prueba <cliente@cliente.test>")
        self.assertIsNone(msg["Cc"])
        self.assertEqual(str(msg["Reply-To"]), "persona@ejemplo.test")
        self.assertEqual(str(msg["In-Reply-To"]), self.padre)
        self.assertEqual(str(msg["References"]), self.padre)                         # solo se fue el de gestion-
        self.assertIn("Gracias.", B.parte_html(msg).get_content())
        self.assertEqual(len(self.tb.en_carpeta("account1://Trash")), 1)
        self.assertEqual(self.tb.redacciones, {})     # la ventana se cerró: si no, pisaría el borrador nuevo
        self.assertEqual(self.tb.pedidos("guardar_redaccion")[0]["cerrar"], True)
        nuevo = next(n for n, m in self.tb.mensajes.items() if m["carpeta"] == "account1://Drafts")
        self.assertEqual(self.tb.abiertos, [nuevo])   # y se muestra el borrador nuevo

    def test_respuesta_al_mensaje_del_sistema_se_queda_sin_hilo(self):
        politicas.cargar_archivo(EJEMPLO)
        r = self.ad.responder(self.id_de("Cotización 77"), "Hola.", draft=True, fuera_del_sistema=True)
        self.assertIn("In-Reply-To, References", r)
        (msg,) = self.borradores()
        self.assertIsNone(msg["In-Reply-To"])
        self.assertIsNone(msg["References"])
        self.assertEqual(self.tb.abiertos, [])        # con --draft no se abre

    def test_si_no_se_puede_escribir_el_hilo_se_dice_y_queda_el_guardado(self):
        politicas.cargar_archivo(EJEMPLO)
        importar = self.tb.o_importar

        def otro_hilo(carpeta, b64, propiedades=None):
            msg = B.leer_eml(base64.b64decode(b64))
            del msg["References"]
            msg["References"] = "<otro@ejemplo.test>"
            return importar(carpeta, base64.b64encode(B.a_bytes(msg)).decode(), propiedades)

        with mock.patch.object(self.tb, "o_importar", otro_hilo):
            with self.assertRaisesRegex(RuntimeError, "no lo envíes así"):
                self.ad.responder(self.id_de("Re: Cotización 77"), "Gracias.", draft=True, fuera_del_sistema=True)
        (msg,) = self.borradores()
        self.assertEqual(" ".join(str(msg["References"]).split()), f"{self.abuelo} {self.padre}")
        self.assertEqual(len(self.tb.en_carpeta("account1://Trash")), 1)          # el reescrito, a la Papelera

    def test_reenvio_con_el_hilo_del_reenviado(self):
        vistos = []

        def mira(op, b, opc):
            for prop in (IRT, REFS):
                try:
                    vistos.append(b.PropertyAccessor.GetProperty(prop))
                except B.PropiedadInexistente:
                    vistos.append(None)

        politicas.registrar(types.SimpleNamespace(despues_de_armar=mira))
        self.ad.reenviar(self.id_de("Re: Cotización 77"), "dario@ejemplo.test", "Va.", draft=True)
        self.assertEqual(vistos, [self.padre, self.padre])
        (msg,) = self.borradores()                    # lo que guardó «Thunderbird» coincide: no se reescribe
        self.assertEqual((str(msg["In-Reply-To"]), str(msg["References"])), (self.padre, self.padre))
        self.assertEqual(self.tb.pedidos("importar"), [])


class TestArbolYHuellas(Base):
    """`arbol` y `huellas` (CONTRATO §3.1): el formato de Outlook, sobre el mail crudo."""

    ITEM = ["carpeta", "message_id", "fecha_utc", "entrega_utc", "de", "sender", "para", "asunto_sha1", "clase",
            "sent", "unsent", "leido", "sensitivity", "n_adjuntos", "cuerpo", "adjuntos"]

    def setUp(self):
        super().setUp()
        self.tb.agregar("account1://Sent", eml("Enviado a Bruno", de=f"Persona Prueba <{PERSONA}>",
                                               para="Bruno Ensayo <bruno@ejemplo.test>", dias=4), leido=True)
        self.tb.agregar("account1://Drafts", eml("A medio escribir", de=f"Persona Prueba <{PERSONA}>", dias=0),
                        leido=True)
        self.tb.agregar("account2://Archivo", eml("Guardado hace tiempo", dias=40), leido=True)
        self.tb.agregar("account2://Unsent Messages", eml("Esperando salir", dias=0))

    def censo(self):
        return self.ad.propio("arbol")

    def huellas(self, **kw):
        kw.setdefault("store", PERSONA)
        return self.ad.propio("huellas").huellas(**kw)

    def test_arbol_con_las_claves_de_outlook_y_sin_la_raiz(self):
        (s,) = self.censo().arbol()
        self.assertEqual(set(s), {"store", "smtp", "archivo", "bytes", "hasta_utc", "carpetas"})
        self.assertEqual((s["store"], s["smtp"], s["archivo"], s["bytes"]), (PERSONA, PERSONA, "", None))
        self.assertEqual([(c["ruta"], c["n"], c["tipo"]) for c in s["carpetas"]], [
            ("Bandeja de entrada", 3, "correo"), ("Bandeja de entrada/Proveedores", 1, "correo"),
            ("Borradores", 1, "correo"), ("Enviados", 1, "correo"), ("Papelera", 0, "correo"),
            ("Clientes", 0, "correo")])
        for c in s["carpetas"]:
            self.assertEqual(set(c), {"ruta", "n", "tipo"})

    def test_arbol_de_todas_las_casillas(self):
        censo = self.censo().arbol(todas=True)
        self.assertEqual([s["store"] for s in censo], [PERSONA, "Carpetas locales"])
        locales = {c["ruta"]: c["n"] for c in censo[1]["carpetas"]}
        self.assertEqual(locales, {"Papelera": 0, "Bandeja de salida": 1, "Archivo": 1})
        self.assertEqual(censo[1]["smtp"], "")

    def test_arbol_sin_tope_de_profundidad_ni_de_cantidad(self):
        padre, ruta = "account1://Clientes", []
        for i in range(1, 31):
            id_ = f"{padre}/n{i}"
            self.tb.carpetas.append(_carpeta(id_, "account1", f"n{i}", "/Clientes/" + "/".join(ruta + [f"n{i}"]), (),
                                             padre, i + 1))
            padre = id_
            ruta.append(f"n{i}")
        for i in range(45):
            self.tb.agregar(padre, eml(f"Mail {i}", dias=i % 9))
        filas = {c["ruta"]: c["n"] for c in self.censo().arbol()[0]["carpetas"]}
        profunda = "Clientes/" + "/".join(f"n{i}" for i in range(1, 31))
        self.assertEqual(filas[profunda], 45)
        self.assertEqual(len(filas), 6 + 30)

    def test_arbol_pide_los_conteos_de_nuevo_cada_vez(self):
        self.censo().arbol()
        self.tb.agregar("account1://Clientes", eml("Nuevo"))
        filas = {c["ruta"]: c["n"] for c in self.censo().arbol()[0]["carpetas"]}
        self.assertEqual(filas["Clientes"], 1)

    def test_arbol_lo_que_thunderbird_no_tiene_sale_como_no_soportado(self):
        for kw in ({"pst": "x.pst", "casilla": PERSONA}, {"clases": True}, {"hasta": "2026-11-28T00:00:00Z"}):
            with self.assertRaises(NoSoportado, msg=str(kw)):
                self.censo().arbol(**kw)

    def test_lo_propio_de_outlook_sigue_siendo_de_outlook(self):
        for que in ("marcas", "favorito", "verificaciones de la firma"):
            with self.assertRaisesRegex(NoSoportado, "es propio de Outlook"):
                self.ad.propio(que)

    def test_arbol_diff_es_el_de_outlook(self):
        antes = self.censo().arbol()
        self.tb.agregar("account1://Clientes", eml("Nuevo"))
        despues = self.censo().arbol()
        self.assertEqual(self.censo().arbol_diff(antes, despues), ["conteo  " + PERSONA + " :: Clientes: 0 -> 1"])
        self.assertEqual(self.censo().arbol_diff(antes, antes), [])

    def test_huellas_con_las_claves_de_outlook(self):
        h = self.huellas()
        self.assertEqual(list(h), ["store", "archivo", "montado_por_huellas", "raiz", "carpetas", "items", "errores"])
        self.assertEqual((h["store"], h["archivo"], h["montado_por_huellas"], h["raiz"], h["errores"]),
                         (PERSONA, "", False, [], []))
        self.assertEqual([c["niveles"] for c in h["carpetas"]][:3],
                         [["Bandeja de entrada"], ["Bandeja de entrada", "Proveedores"], ["Borradores"]])
        for c in h["carpetas"]:
            self.assertEqual(list(c), ["niveles", "ruta", "n", "tipo", "por_defecto"])
        self.assertEqual({c["ruta"]: c["por_defecto"] for c in h["carpetas"]},
                         {"Bandeja de entrada": True, "Bandeja de entrada/Proveedores": False, "Borradores": True,
                          "Enviados": True, "Papelera": True, "Clientes": False})
        self.assertEqual(len(h["items"]), 6)
        for i in h["items"]:
            self.assertEqual(list(i), self.ITEM)

    def test_una_huella_es_la_del_mail_crudo(self):
        h = self.huellas(raiz=["Bandeja de entrada"])
        self.assertEqual([c["niveles"] for c in h["carpetas"]], [["Proveedores"]])
        (i,) = h["items"]
        crudo = self.tb.mensajes[4]["eml"]
        esperado = huella_eml.huella_item(crudo, ["Proveedores"], leido=False)
        self.assertEqual(i, esperado)
        self.assertEqual((i["de"], i["para"], i["clase"], i["message_id"] is not None), (
            "dario@ejemplo.test", [PERSONA], "IPM.Note", True))

    def test_leido_sent_y_unsent_salen_de_la_marca_y_de_la_carpeta(self):
        por_asunto = {}
        for i in self.huellas()["items"]:
            por_asunto[tuple(i["carpeta"])] = por_asunto.get(tuple(i["carpeta"]), []) + [i]
        entrada = {i["asunto_sha1"]: i for i in por_asunto[("Bandeja de entrada",)]}
        self.assertEqual(sorted(i["leido"] for i in entrada.values()), [False, False, True])
        (enviado,) = por_asunto[("Enviados",)]
        self.assertEqual((enviado["sent"], enviado["unsent"], enviado["leido"]), (True, False, True))
        (borrador,) = por_asunto[("Borradores",)]
        self.assertEqual((borrador["sent"], borrador["unsent"]), (False, True))
        self.assertTrue(all(i["sent"] and not i["unsent"] for i in por_asunto[("Bandeja de entrada",)]))

    def test_la_bandeja_de_salida_se_lee_como_sin_enviar(self):
        h = self.huellas(store="Carpetas locales")
        self.assertEqual([c["ruta"] for c in h["carpetas"]], ["Papelera", "Bandeja de salida", "Archivo"])
        (salida,) = [i for i in h["items"] if i["carpeta"] == ["Bandeja de salida"]]
        self.assertEqual((salida["sent"], salida["unsent"]), (False, True))
        self.assertEqual([c["por_defecto"] for c in h["carpetas"]], [True, True, False])

    def test_huellas_solo_lee(self):
        antes = {n: (m["leido"], m["bandera"], m["carpeta"]) for n, m in self.tb.mensajes.items()}
        self.tb.llamadas.clear()
        self.huellas()
        self.assertEqual({n: (m["leido"], m["bandera"], m["carpeta"]) for n, m in self.tb.mensajes.items()}, antes)
        self.assertTrue({o for o, _ in self.tb.llamadas} <= {"cuentas", "carpetas", "listar", "crudo"})

    def test_huellas_sin_tope_de_cantidad(self):
        for i in range(40):
            self.tb.agregar("account1://Clientes", eml(f"Pedido {i}", dias=i % 7))
        h = self.huellas()
        self.assertEqual(len([i for i in h["items"] if i["carpeta"] == ["Clientes"]]), 40)
        self.assertEqual(h["errores"], [])

    def test_huellas_de_adjuntos_con_el_formato_de_outlook(self):
        self.tb.agregar("account1://Clientes", eml("Con adjuntos", adjuntos=[("a.bin", b"uno"), ("b.bin", b"dos")]))
        (i,) = [x for x in self.huellas()["items"] if x["carpeta"] == ["Clientes"]]
        self.assertEqual([(a["nombre"], a["bytes"], a["nivel"], a["tipo"]) for a in i["adjuntos"]],
                         [("a.bin", 3, 0, 1), ("b.bin", 3, 0, 1)])
        self.assertEqual(i["adjuntos"][0]["sha256"], hashlib.sha256(b"uno").hexdigest())
        self.assertEqual(i["n_adjuntos"], 2)

    def test_un_mail_que_no_se_puede_leer_queda_en_errores_y_no_corta(self):
        crudo = self.tb.o_crudo

        def falla(id):
            if id == 2:
                raise ErrorSimulado("Message not found: 2.")
            return crudo(id)

        with mock.patch.object(self.tb, "o_crudo", falla):
            h = self.huellas()
        self.assertEqual(len(h["items"]), 5)
        (e,) = h["errores"]
        self.assertEqual((e["carpeta"], e["indice"]), (["Bandeja de entrada"], 2))
        self.assertIn("Message not found", e["error"])

    def test_si_el_conteo_y_la_lista_no_coinciden_se_dice(self):
        lista = self.tb.o_listar

        def corta(carpeta, n=20, noLeidos=False):
            return lista(carpeta, n, noLeidos)[:-1] if carpeta == "account1://Inbox" else lista(carpeta, n, noLeidos)

        with mock.patch.object(self.tb, "o_listar", corta):
            h = self.huellas()
        (e,) = h["errores"]
        self.assertEqual(e["carpeta"], ["Bandeja de entrada"])
        self.assertIn("dice 3", e["error"])

    def test_huellas_pide_lo_que_corresponde(self):
        with self.assertRaises(NoSoportado):
            self.huellas(pst="x.pst", store=None)
        with self.assertRaisesRegex(ValueError, "pasá la casilla"):
            self.huellas(store=None)
        with self.assertRaisesRegex(ValueError, "no existe la carpeta 'Nada'"):
            self.huellas(raiz=["Nada"])
        with self.assertRaisesRegex(ValueError, "no hay una casilla"):
            self.huellas(store="nadie@ejemplo.test")

    def test_progreso_cada_tantos_items(self):
        vistos = []
        with mock.patch("mail.thunderbird.adaptador.PROGRESO_CADA", 2):
            self.huellas(progreso=vistos.append)
        self.assertEqual(vistos, [2, 4, 6])

    def test_json_sin_asuntos_ni_cuerpos(self):
        texto = json.dumps(self.huellas(), ensure_ascii=False)
        for secreto in ("Pedido de cotización", "Lista de precios", "¿Precio por 10 unidades?"):
            self.assertNotIn(secreto, texto)

    def test_por_la_linea_de_comandos(self):
        out_arbol = os.path.join(self.tmp, "arbol.json")
        codigo, out, _ = self.correr_cli("arbol", "--json", out_arbol)
        self.assertEqual(codigo, 0)
        self.assertIn(f"== {PERSONA} | store: {PERSONA} | sin archivo local | 6 carpetas | 6 items", out)
        self.assertIn("correo", out)
        with open(out_arbol, encoding="utf-8") as fh:
            guardado = json.load(fh)
        codigo, out, _ = self.correr_cli("arbol", "--diff", out_arbol)
        self.assertEqual((codigo, "0 diferencia(s)" in out), (0, True))
        self.assertEqual(guardado[0]["carpetas"][0]["ruta"], "Bandeja de entrada")
        out_h = os.path.join(self.tmp, "huellas.json")
        codigo, out, _ = self.correr_cli("huellas", "--store", PERSONA, "--json", out_h)
        self.assertEqual(codigo, 0)
        self.assertIn(f"== {PERSONA} | (sin archivo): 6 carpetas · 6 items · 2 adjuntos hasheados · 0 errores", out)
        with open(out_h, encoding="utf-8") as fh:
            self.assertEqual(len(json.load(fh)["items"]), 6)
        codigo, _, err = self.correr_cli("marcas", "--json", os.path.join(self.tmp, "m.json"))
        self.assertEqual(codigo, 3)
        codigo, _, err = self.correr_cli("arbol", "--clases")
        self.assertEqual(codigo, 3)
        self.assertIn("arbol --clases no está disponible", err)

    def test_capacidades_dice_que_hay_arbol_y_huellas(self):
        codigo, out, _ = self.correr_cli("capacidades")
        self.assertEqual(codigo, 0)
        self.assertIn(f"{'propio':20} arbol y huellas", out)

    def correr_cli(self, *argv):
        from mail import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                cli.main(list(argv), cliente="thunderbird")
                codigo = 0
            except SystemExit as e:
                codigo = e.code
        return codigo, out.getvalue(), err.getvalue()


class ConArbolDeEml(Base):
    """Un árbol de `.eml` inventado en un directorio temporal, para probar `importar`."""

    def setUp(self):
        super().setUp()
        self.origen = os.path.join(self.tmp, "arbol")
        os.makedirs(self.origen)
        self.n = 0
        patch = mock.patch("mail.thunderbird.adaptador.ESPERA_CONTEO", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def mail(self, carpeta, asunto, **kw):
        """Escribe un `.eml` inventado en el directorio `carpeta` (ya saneado, con '/' entre niveles)."""
        self.n += 1
        d = os.path.join(self.origen, *carpeta.split("/")) if carpeta else self.origen
        os.makedirs(d, exist_ok=True)
        kw.setdefault("dias", self.n % 30)
        if not kw.get("sin_message_id"):
            kw.setdefault("message_id", f"<imp{self.n}@ejemplo.test>")
        datos = eml(asunto, **kw)
        with open(os.path.join(d, f"{self.n:04d}.eml"), "wb") as fh:
            fh.write(datos)
        return datos

    def arbol_de_tres(self):
        """3 carpetas y 20 mails: 12 en una carpeta nueva de la raíz, 6 en una subcarpeta suya y 2 en una carpeta que
        ya existe (la de proveedores, debajo de la entrada)."""
        for i in range(12):
            self.mail("Obra Norte", f"Obra {i}")
        for i in range(6):
            self.mail("Obra Norte/Planos", f"Plano {i}")
        for i in range(2):
            self.mail("Bandeja de entrada/Proveedores", f"Pedido {i}")

    def por_ruta(self, r):
        return {f["ruta"]: f for f in r["carpetas"]}

    def en(self, carpeta_id):
        return sorted(str(m["Subject"]) for m in self.tb.en_carpeta(carpeta_id).values())



class TestImportar(ConArbolDeEml):
    """`importar` (CONTRATO §2.6): un árbol de `.eml` a las carpetas de la casilla, sin duplicar."""

    def test_el_ensayo_cuenta_y_no_toca_nada(self):
        self.arbol_de_tres()
        self.tb.llamadas.clear()
        r = self.ad.importar(self.origen)
        self.assertTrue(r["ok"])
        self.assertFalse(r["aplicar"])
        f = self.por_ruta(r)
        self.assertEqual([c["ruta"] for c in r["carpetas"]],
                         ["Bandeja de entrada", "Bandeja de entrada/Proveedores", "Obra Norte", "Obra Norte/Planos"])
        self.assertEqual((f["Obra Norte"]["en_arbol"], f["Obra Norte"]["entrarian"], f["Obra Norte"]["existe"]),
                         (12, 12, False))
        self.assertEqual((f["Obra Norte/Planos"]["en_arbol"], f["Obra Norte/Planos"]["existe"]), (6, False))
        self.assertEqual((f["Bandeja de entrada/Proveedores"]["entrarian"], f["Bandeja de entrada/Proveedores"]["antes"]),
                         (2, 1))
        self.assertEqual(r["totales"], {"en_arbol": 20, "repetidos": 0, "ya_estan": 0, "entrarian": 20})
        self.assertTrue({o for o, _ in self.tb.llamadas} <= {"cuentas", "carpetas", "listar"}, self.tb.llamadas)
        self.assertEqual(len(self.tb.mensajes), 4)

    def test_aplicar_crea_las_carpetas_importa_y_relee_el_conteo(self):
        self.arbol_de_tres()
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        f = self.por_ruta(r)
        self.assertEqual((f["Obra Norte"]["creada"], f["Obra Norte"]["importados"], f["Obra Norte"]["despues"]),
                         (True, 12, 12))
        self.assertEqual((f["Obra Norte/Planos"]["creada"], f["Obra Norte/Planos"]["despues"]), (True, 6))
        self.assertEqual((f["Bandeja de entrada/Proveedores"]["creada"], f["Bandeja de entrada/Proveedores"]["despues"]),
                         (False, 3))
        self.assertEqual(r["totales"]["importados"], 20)
        self.assertEqual(len(self.tb.mensajes), 24)
        self.assertEqual({repr(p["propiedades"]) for p in self.tb.pedidos("importar")}, {"{'read': True}"})
        # El conteo relevado por la API es el que dice el informe.
        rutas = {c["ruta"]: c["n"] for c in self.ad.carpetas("raiz", profundidad=3)}
        self.assertEqual((rutas["Obra Norte"], rutas["Obra Norte/Planos"]), (12, 6))
        # Entran leídos: un archivo restaurado no enciende los no leídos.
        self.assertTrue(all(m["leido"] for m in self.tb.mensajes.values() if m["carpeta"].startswith("account1://Obra")))

    def test_repetir_no_duplica(self):
        self.arbol_de_tres()
        self.ad.importar(self.origen, aplicar=True)
        self.tb.llamadas.clear()
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(r["totales"], {"en_arbol": 20, "repetidos": 0, "ya_estan": 20, "entrarian": 0,
                                        "importados": 0})
        self.assertEqual(self.tb.pedidos("importar"), [])
        self.assertEqual(self.tb.pedidos("crear_carpeta"), [])
        self.assertEqual(len(self.tb.mensajes), 24)
        r = self.ad.importar(self.origen)
        self.assertEqual((r["totales"]["ya_estan"], r["totales"]["entrarian"]), (20, 0))

    def test_los_que_ya_estan_se_reconocen_por_message_id(self):
        previo = eml("Ya estaba", message_id="<viejo@ejemplo.test>")
        self.tb.agregar("account1://Clientes", previo)
        self.mail("Clientes", "Ya estaba", message_id="<viejo@ejemplo.test>")
        self.mail("Clientes", "Nuevo")
        r = self.ad.importar(self.origen, aplicar=True)
        (f,) = r["carpetas"]
        self.assertEqual((f["en_arbol"], f["ya_estan"], f["importados"], f["antes"], f["despues"]), (2, 1, 1, 1, 2))
        self.assertTrue(r["ok"])

    def test_dos_veces_el_mismo_message_id_en_una_carpeta_entra_una(self):
        self.mail("Clientes", "Uno", message_id="<igual@ejemplo.test>")
        self.mail("Clientes", "Uno otra vez", message_id="<igual@ejemplo.test>")
        r = self.ad.importar(self.origen, aplicar=True)
        (f,) = r["carpetas"]
        self.assertEqual((f["en_arbol"], f["repetidos"], f["entrarian"], f["importados"], f["despues"]),
                         (2, 1, 1, 1, 1))
        self.assertTrue(r["ok"])

    def test_el_mismo_message_id_en_otra_carpeta_entra(self):
        self.mail("Clientes", "Uno", message_id="<igual@ejemplo.test>")
        self.mail("Obras", "Uno", message_id="<igual@ejemplo.test>")
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(r["totales"]["importados"], 2)

    def test_carpetas_con_barra_y_porcentaje_en_el_nombre(self):
        self.mail("Ofertas%2F2026", "Una")
        self.mail("Ofertas%2F2026/100%25 listo", "Dos")
        self.mail("Ofertas%2F2026/%20borde%2E", "Tres")
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual([c["niveles"] for c in r["carpetas"]],
                         [["Ofertas/2026"], ["Ofertas/2026", " borde."], ["Ofertas/2026", "100% listo"]])
        nombres = sorted(c["nombre"] for c in self.tb.carpetas if c["cuenta"] == "account1")
        self.assertIn("Ofertas∕2026", nombres)       # «/» → «∕»: con «/» Thunderbird no la encuentra después
        self.assertNotIn("Ofertas/2026", nombres)
        self.assertIn("100% listo", nombres)
        self.assertIn(" borde.", nombres)
        self.assertEqual(self.tb.pedidos("crear_carpeta")[0]["nombre"], "Ofertas∕2026")
        # Y se encuentran de nuevo por su nombre exacto, sin crearlas otra vez.
        self.tb.llamadas.clear()
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertEqual((r["totales"]["ya_estan"], r["totales"]["importados"]), (3, 0))
        self.assertEqual(self.tb.pedidos("crear_carpeta"), [])

    def test_una_carpeta_vacia_del_arbol_se_crea(self):
        os.makedirs(os.path.join(self.origen, "Vacia"))
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual((r["carpetas"][0]["creada"], r["carpetas"][0]["despues"]), (True, 0))

    def test_sin_message_id_se_compara_por_asunto_fecha_y_remitente(self):
        self.mail("Clientes", "Sin id uno", sin_message_id=True)
        self.mail("Clientes", "Sin id dos", sin_message_id=True, de="Carla Inventada <carla@ejemplo.test>")
        self.mail("Clientes", "Con id")
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(r["carpetas"][0]["importados"], 3)
        # Repetir no duplica: se reconocen por su huella aunque el cliente les ponga un Message-ID propio, y para eso
        # se lee el crudo de lo que ya está en el destino.
        self.tb.llamadas.clear()
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual((r["carpetas"][0]["ya_estan"], r["carpetas"][0]["importados"]), (3, 0))
        self.assertEqual(len(self.tb.pedidos("crudo")), 3)
        self.assertEqual(len([1 for m in self.tb.mensajes.values() if m["carpeta"] == "account1://Clientes"]), 3)

    def test_sin_message_id_thunderbird_no_contesta_y_se_relee_la_carpeta(self):
        self.mail("Clientes", "Sin id", sin_message_id=True)
        esperas = []
        llamar = self.tb.llamar

        def con_espera(orden, args=None, espera=None):
            if orden == "importar":
                esperas.append(espera)
            return llamar(orden, args, espera)

        with mock.patch.object(self.tb, "llamar", con_espera):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(esperas, [A.ESPERA_SIN_MID])
        self.assertEqual(r["carpetas"][0]["importados"], 1)

    def test_sin_message_id_si_no_contesta_y_no_esta_es_un_error(self):
        self.mail("Clientes", "Sin id", sin_message_id=True)

        def se_pierde(carpeta, b64, propiedades=None):
            from mail.thunderbird import puente
            raise puente.ErrorComplemento("thunderbird: importar: no contestó", "Tiempo")

        with mock.patch.object(self.tb, "o_importar", se_pierde):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertFalse(r["ok"])
        self.assertIn("no está en la carpeta", " ".join(r["errores"]))

    def test_dos_sin_message_id_con_distinta_huella_no_se_confunden(self):
        self.mail("Clientes", "Sin id", sin_message_id=True, dias=1)
        self.tb.agregar("account1://Clientes", eml("Sin id", sin_message_id=True, dias=2))
        r = self.ad.importar(self.origen)
        self.assertEqual((r["carpetas"][0]["ya_estan"], r["carpetas"][0]["entrarian"]), (0, 1))

    def test_las_carpetas_especiales_se_fusionan_con_la_politica_de_la_casa(self):
        politicas.cargar_archivo(EJEMPLO)
        self.mail("Elementos enviados", "Enviado viejo")
        self.mail("Elementos enviados/Obras", "Enviado de obra")
        self.mail("Elementos eliminados", "Borrado viejo")
        self.mail("Proyectos", "Otro")
        r = self.ad.importar(self.origen)                                # el ensayo dice a dónde va
        f = self.por_ruta(r)
        self.assertEqual((f["Elementos enviados"]["especial"], f["Elementos enviados"]["destino"],
                          f["Elementos enviados"]["existe"]), ("sent", "Enviados", True))
        self.assertEqual((f["Elementos eliminados"]["especial"], f["Elementos eliminados"]["destino"]),
                         ("trash", "Papelera"))
        self.assertIsNone(f["Proyectos"]["especial"])
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(self.en("account1://Sent"), ["Enviado viejo"])
        self.assertEqual(self.en("account1://Trash"), ["Borrado viejo"])
        sub = next(c for c in self.tb.carpetas if c["nombre"] == "Obras")
        self.assertEqual(sub["padre"], "account1://Sent")             # lo de abajo cuelga de la especial
        nombres = [c["nombre"] for c in self.tb.carpetas if c["cuenta"] == "account1"]
        self.assertNotIn("Elementos enviados", nombres)
        self.assertNotIn("Elementos eliminados", nombres)

    def test_dos_carpetas_fusionadas_en_el_mismo_destino_se_verifican_juntas(self):
        politicas.registrar(types.SimpleNamespace(
            carpetas_especiales=lambda: {"Elementos enviados": "sent", "Enviados viejos": "sent"}))
        self.mail("Elementos enviados", "Uno")
        self.mail("Elementos enviados", "En las dos", message_id="<doble@ejemplo.test>")
        self.mail("Enviados viejos", "Dos")
        self.mail("Enviados viejos", "En las dos", message_id="<doble@ejemplo.test>")
        antes = len(self.en("account1://Sent"))
        r = self.ad.importar(self.origen)
        self.assertEqual(r["totales"]["entrarian"], 3, r["carpetas"])     # el que está en las dos entra una vez
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(r["totales"]["importados"], 3)
        self.assertEqual(len(self.en("account1://Sent")), antes + 3)
        self.assertEqual([f["despues"] for f in r["carpetas"]], [antes + 3, antes + 3])

    def test_una_carpeta_que_no_se_puede_recorrer_es_un_error(self):
        self.mail("Clientes", "Uno")
        self.mail("Clientes/Cerrada", "Dos")
        walk = os.walk

        def sin_permiso(top, onerror=None, **kw):
            for ruta, dirs, archivos in walk(top, onerror=onerror, **kw):
                if os.path.basename(ruta) == "Cerrada":
                    onerror(PermissionError(13, "Permiso denegado", ruta))
                    continue
                yield ruta, [d for d in dirs], archivos

        with mock.patch("mail.adaptador.os.walk", sin_permiso):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertFalse(r["ok"])
        self.assertIn("no se pudo recorrer «Clientes", " ".join(r["errores"]))
        self.assertIn("PermissionError", " ".join(r["errores"]))

    def test_sin_la_carpeta_especial_no_se_inventa(self):
        politicas.registrar(types.SimpleNamespace(carpetas_especiales=lambda: {"Correo no deseado": "junk"}))
        self.mail("Correo no deseado", "Spam viejo")
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertFalse(r["ok"])
        self.assertIn("todavía no tiene su carpeta especial «junk»", " ".join(r["errores"]))
        self.assertEqual(self.tb.pedidos("crear_carpeta"), [])

    def test_una_carpeta_especial_que_no_existe_es_un_error_de_la_politica(self):
        politicas.registrar(types.SimpleNamespace(carpetas_especiales=lambda: {"Salida": "outbox"}))
        self.mail("Salida", "Uno")
        with self.assertRaisesRegex(ValueError, "no es una carpeta especial"):
            self.ad.importar(self.origen)

    def test_raiz_elige_donde_cuelga_el_arbol(self):
        self.mail("Obra", "Una")
        r = self.ad.importar(self.origen, raiz="Clientes", aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        hijo = next(c for c in self.tb.carpetas if c["nombre"] == "Obra")
        self.assertEqual(hijo["padre"], "account1://Clientes")
        self.assertEqual(r["raiz"], "Clientes")
        with self.assertRaises(CarpetaInexistente):
            self.ad.importar(self.origen, raiz="No existe")

    def test_otra_cuenta(self):
        self.mail("Archivo", "Una")
        r = self.ad.importar(self.origen, cuenta="Carpetas locales", aplicar=True)
        self.assertTrue(r["ok"], r["errores"])
        self.assertEqual(r["carpetas"][0]["creada"], False)            # la carpeta «Archivo» de esa cuenta ya estaba
        self.assertEqual(self.en("account2://Archivo"), ["Una"])

    def test_los_nombres_se_buscan_sin_mayusculas(self):
        self.mail("bandeja DE entrada/proveedores", "Una")
        r = self.ad.importar(self.origen, aplicar=True)
        self.assertEqual([c["creada"] for c in r["carpetas"]], [False, False])
        self.assertEqual(len([c for c in self.tb.carpetas if c["cuenta"] == "account1"]), 7)

    def test_la_bandeja_de_salida_no_se_importa(self):
        self.mail("Bandeja de salida", "Una")
        r = self.ad.importar(self.origen, cuenta="Carpetas locales", aplicar=True)
        self.assertFalse(r["ok"])
        self.assertIn("Bandeja de salida", r["errores"][0])
        self.assertEqual(self.tb.pedidos("importar"), [])

    def test_un_mail_que_falla_deja_al_resto_y_el_conteo_no_da(self):
        self.mail("Clientes", "Uno")
        self.mail("Clientes", "Dos")
        self.mail("Clientes", "Tres")
        original = self.tb.o_importar

        def falla_el_segundo(carpeta, b64, propiedades=None):
            if "Dos" in base64.b64decode(b64).decode("utf-8", "replace"):
                raise ErrorSimulado("no se pudo")
            return original(carpeta, b64, propiedades)
        with mock.patch.object(self.tb, "o_importar", falla_el_segundo):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertFalse(r["ok"])
        (f,) = r["carpetas"]
        self.assertEqual((f["importados"], f["despues"], f["ok"]), (2, 2, False))
        self.assertIn("0002.eml", r["errores"][0])
        self.assertEqual(self.en("account1://Clientes"), ["Tres", "Uno"])

    def test_si_la_relectura_no_da_lo_dice(self):
        self.mail("Clientes", "Uno")
        self.mail("Clientes", "Dos")
        original = self.tb.o_carpetas

        def cuenta_de_menos(cuenta, conteo=False):
            filas = original(cuenta, conteo)
            for f in filas:
                if f["id"] == "account1://Clientes" and f["total"]:
                    f["total"] -= 1
            return filas
        with mock.patch.object(self.tb, "o_carpetas", cuenta_de_menos):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertFalse(r["ok"])
        self.assertIn("el conteo da 1 y tendría que dar 2", r["errores"][0])

    def test_el_conteo_que_tarda_se_espera(self):
        self.mail("Clientes", "Uno")
        original = self.tb.o_carpetas
        veces = []

        def tarde(cuenta, conteo=False):
            filas = original(cuenta, conteo)
            veces.append(1)
            if len(veces) < 4:                 # la planificación lee una vez; luego dos relecturas viejas
                for f in filas:
                    if f["id"] == "account1://Clientes" and f["total"]:
                        f["total"] -= 1
            return filas
        with mock.patch.object(self.tb, "o_carpetas", tarde):
            r = self.ad.importar(self.origen, aplicar=True)
        self.assertTrue(r["ok"], r["errores"])

    def test_mails_sueltos_en_el_origen_y_otros_archivos(self):
        self.mail("", "Suelto")
        self.mail("Clientes", "Uno")
        with open(os.path.join(self.origen, "manifiesto.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        r = self.ad.importar(self.origen)
        self.assertFalse(r["ok"])
        self.assertEqual((r["sin_carpeta"], r["ignorados"]), (1, 1))

    def test_un_origen_que_no_existe(self):
        with self.assertRaises(NotADirectoryError):
            self.ad.importar(os.path.join(self.tmp, "nada"))

    def test_sin_el_puente_se_propaga(self):
        from mail.thunderbird import puente
        self.mail("Clientes", "Uno")
        with mock.patch.object(self.tb, "o_importar", side_effect=puente.PuenteAusente("caído")):
            with self.assertRaises(puente.PuenteAusente):
                self.ad.importar(self.origen, aplicar=True)

    def test_el_arbol_del_archivo_se_lee_con_el_saneo_revertido(self):
        from mail.adaptador import leer_arbol_eml, nombre_de_carpeta
        self.assertEqual(nombre_de_carpeta("a%3Ab%22c%7Cd%3F%2A%3C%3E%5C%2F%25"), 'a:b"c|d?*<>\\/%')
        self.assertEqual(nombre_de_carpeta("%43ON"), "CON")
        self.assertEqual(nombre_de_carpeta("%C3x"), "%C3x")          # no lo escribió el saneo
        self.assertEqual(nombre_de_carpeta("Año"), "Año")
        self.mail("B%2FC/Hija", "Una")
        self.mail("A", "Otra")
        t = leer_arbol_eml(self.origen)
        self.assertEqual([c["niveles"] for c in t["carpetas"]], [["A"], ["B/C"], ["B/C", "Hija"]])

    def test_progreso(self):
        for i in range(3):
            self.mail("Clientes", f"M{i}")
        avisos = []
        with mock.patch("mail.thunderbird.adaptador.PROGRESO_CADA", 2):
            self.ad.importar(self.origen, aplicar=True, progreso=avisos.append)
        self.assertEqual(avisos, [2])


class TestImportarPorLaLineaDeComandos(ConArbolDeEml):
    """La salida de `importar` y sus códigos: 0 si el conteo da, 1 si no, 3 si el cliente no importa."""

    def correr_cli(self, *argv):
        from mail import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("mail.thunderbird.puente.Cliente", lambda *a, **k: self.tb), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                cli.main(list(argv), cliente="thunderbird")
                codigo = 0
            except SystemExit as e:
                codigo = e.code
        return codigo, out.getvalue(), err.getvalue()

    def test_ensayo_y_aplicar(self):
        self.arbol_de_tres()
        codigo, out, _ = self.correr_cli("importar", "--origen", self.origen)
        self.assertEqual(codigo, 0)
        self.assertIn("ENSAYO: no se toca nada", out)
        self.assertIn("carpeta nueva", out)
        self.assertIn(">> entrarían 20 de 20 (ya están 0, repetidos en el árbol 0)", out)
        self.assertEqual(len(self.tb.mensajes), 4)
        codigo, out, _ = self.correr_cli("importar", "--origen", self.origen, "--aplicar")
        self.assertEqual(codigo, 0)
        self.assertIn(">> importados 20 de 20", out)
        self.assertIn("el conteo de cada carpeta da", out)
        self.assertEqual(len(self.tb.mensajes), 24)
        codigo, out, _ = self.correr_cli("importar", "--origen", self.origen, "--aplicar")
        self.assertEqual(codigo, 0)
        self.assertIn(">> importados 0 de 20 (ya estaban 20", out)

    def test_json_y_codigo_de_salida(self):
        self.mail("Clientes", "Uno")
        self.mail("Clientes", "Dos")
        codigo, out, _ = self.correr_cli("--json", "importar", "--origen", self.origen, "--aplicar", "--raiz", "raiz")
        self.assertEqual(codigo, 0)
        r = json.loads(out)
        self.assertTrue(r["ok"])
        self.assertEqual(r["totales"]["importados"], 2)
        with mock.patch.object(self.tb, "o_importar", side_effect=ErrorSimulado("no")):
            self.mail("Clientes", "Tres")
            codigo, out, err = self.correr_cli("importar", "--origen", self.origen, "--aplicar")
        self.assertEqual(codigo, 1)
        self.assertIn("!! Clientes: 0003.eml", err)
        self.assertIn("EL CONTEO NO DA", out)

    def test_capacidades_dice_que_importa(self):
        _, out, _ = self.correr_cli("capacidades")
        self.assertIn(f"{'importar':20} un árbol de .eml", out)

    def test_outlook_no_importa(self):
        from ayuda import correr
        _, err, codigo = correr(["importar", "--origen", self.origen])
        self.assertEqual(codigo, 3)
        self.assertIn("importar no está disponible", err)
        out, _, _ = correr(["capacidades"])
        self.assertIn("importar", out)


if __name__ == "__main__":
    unittest.main()
