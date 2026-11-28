"""El adaptador de Thunderbird contra un complemento simulado (sin Thunderbird, sin red): los diccionarios de §3,
las carpetas, los ids, las políticas de la casa y los borradores."""
import base64
import contextlib
import io
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from mail import NoSoportado, politicas
from mail.thunderbird import Adaptador, borrador as B
from mail.thunderbird.adaptador import CarpetaInexistente

from thunderbird_simulado import PERSONA, ThunderbirdSimulado, eml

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
            self.ad.propio("arbol")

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


if __name__ == "__main__":
    unittest.main()
