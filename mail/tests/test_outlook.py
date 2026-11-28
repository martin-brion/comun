"""El adaptador de Outlook sobre el Outlook simulado: lo que ve quien usa la línea de comandos."""
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ayuda import ConOutlook, correr, id_de, item  # noqa: E402

from mail.outlook import lectura  # noqa: E402

COT = "Cotización de tornillos M8"


class Lectura(ConOutlook, unittest.TestCase):
    def test_listar_imprime_como_siempre(self):
        out, err, cod = correr(["listar"])
        self.assertEqual(cod, 0)
        self.assertTrue(out.startswith("(4 mails)\n"))
        self.assertIn("| NO LEIDO | Pedro Prueba                 | Cotización de tornillos M8 [3 adj]", out)
        self.assertIn("    id: " + id_de(self.app, COT), out)

    def test_listar_todas_dice_la_casilla(self):
        out, _, _ = correr(["listar", "--todas"])
        self.assertIn("Licitación 45/2026 [1 adj] | ventas@ejemplo.test", out)

    def test_listar_en_json_va_antes_del_comando(self):
        out, _, _ = correr(["--json", "listar", "--n", "2"])
        filas = json.loads(out)
        self.assertEqual(len(filas), 2)
        self.assertEqual(set(filas[0]), {"fecha", "no_leido", "flagueado", "de", "asunto", "adjuntos", "entry_id"})

    def test_listar_por_remitente(self):
        out, _, _ = correr(["--json", "listar", "--orden", "remitente"])
        self.assertEqual([m["de"] for m in json.loads(out)],
                         ["Beto Interno", "Juan Carlos Pérez", "Novedades", "Pedro Prueba"])

    def test_la_bandeja_de_salida_no_se_lee(self):
        with self.assertRaisesRegex(ValueError, "Bandeja de salida no se lee"):
            correr(["listar", "--carpeta", "salida"])

    def test_buscar_sin_recursivo_no_ve_lo_archivado(self):
        out, _, _ = correr(["buscar", "--asunto", "archivado", "--sin-actualizar"])
        self.assertTrue(out.startswith("(0 mails)"))
        out, _, _ = correr(["buscar", "--asunto", "archivado", "--recursivo", "--sin-actualizar"])
        self.assertIn("    en: Bandeja de entrada/01 Clientes/Planta Norte", out)

    def test_buscar_vacio_hasta_hoy_actualiza_y_lo_dice(self):
        out, err, _ = correr(["buscar", "--asunto", "no existe nada"])
        self.assertIn("(0 mails)", out)
        self.assertIn("actualice el correo", err)
        self.assertIn(("Enviar y recibir",), self.app.registro)

    def test_flagueados_no_va_por_restrict(self):
        out, _, _ = correr(["buscar", "--flagueados", "--sin-actualizar"])
        self.assertIn("Pedido de visita a planta", out)
        self.assertIn("(1 mails)", out)

    def test_leer_recorta_y_avisa(self):
        out, _, _ = correr(["leer", id_de(self.app, "Informe largo")])
        self.assertIn("[... truncado; usa --full para el cuerpo entero ...]", out)
        out, _, _ = correr(["leer", id_de(self.app, "Informe largo"), "--full"])
        self.assertNotIn("truncado", out)

    def test_leer_separa_el_cuerpo(self):
        out, _, _ = correr(["leer", id_de(self.app, COT)])
        cabecera, cuerpo = out.split("-" * 70 + "\n", 1)
        self.assertIn("Para   : Ana Prueba  <ana@ejemplo.test>", cabecera)
        self.assertIn("Te paso la cotización", cuerpo)

    def test_tablas(self):
        out, _, _ = correr(["tablas", id_de(self.app, COT)])
        self.assertIn("   M8x20 | 10", out)

    def test_adjuntos_repetidos_no_se_pisan(self):
        with tempfile.TemporaryDirectory() as d:
            out, _, _ = correr(["adjuntos", id_de(self.app, COT), "--dest", d])
            self.assertEqual(sorted(os.listdir(d)), ["cotizacion.pdf", "image.png", "image_2.png"])
            self.assertIn(">> 3 adjunto(s) guardado(s)", out)

    def test_gal(self):
        out, _, _ = correr(["gal", "carlos pérez"])
        self.assertIn("jperez@cliente.test", out)
        out, _, _ = correr(["gal", "nadie"])
        self.assertIn("NO deduzcas el mail", out)

    def test_cuentas_sin_politica(self):
        out, _, _ = correr(["cuentas"])
        self.assertIn("(2 casillas, en orden de prioridad de lectura)", out)
        self.assertLess(out.index("ana@ejemplo.test"), out.index("ventas@ejemplo.test"))


class Cambios(ConOutlook, unittest.TestCase):
    def test_mover_por_ruta_y_nombre_con_barra(self):
        out, _, _ = correr(["mover", id_de(self.app, "Boletín semanal"), "--carpeta", "Soporte / IT"])
        self.assertIn(">> movido a «Soporte / IT»: Boletín semanal", out)
        self.assertEqual(item(self.app, "Boletín semanal").Parent.Name, "Soporte / IT")

    def test_mover_ensayo_no_toca(self):
        i = id_de(self.app, "Boletín semanal")
        out, _, _ = correr(["mover", i, "--carpeta", "eliminados", "--ensayo"])
        self.assertIn("(ensayo) movería a «eliminados»", out)
        self.assertEqual(item(self.app, "Boletín semanal").Parent.Name, "Bandeja de entrada")

    def test_borrar_va_a_la_papelera_de_su_casilla(self):
        out, _, _ = correr(["borrar", id_de(self.app, "Licitación 45/2026")])
        self.assertIn(">> a la Papelera («Elementos eliminados»): Licitación 45/2026", out)
        it = item(self.app, "Licitación 45/2026")
        self.assertEqual(it.Parent.Store.DisplayName, "ventas@ejemplo.test")
        self.assertEqual(it.Parent.Name, "Elementos eliminados")

    def test_borrar_dos_veces_no_borra_para_siempre(self):
        i = id_de(self.app, "Boletín semanal")
        correr(["borrar", i])
        with self.assertRaisesRegex(RuntimeError, "ya está en la Papelera"):
            correr(["borrar", id_de(self.app, "Boletín semanal")])
        self.assertNotIn("Borrado definitivo", [r[0] for r in self.app.registro])

    def test_borrar_borrador_de_respuesta_en_linea(self):
        r = item(self.app, COT).Reply()
        r.Save()
        out, _, _ = correr(["borrar", r.EntryID])
        self.assertIn(">> a la Papelera", out)

    def test_marcar_y_desmarcar_varios(self):
        a, b = id_de(self.app, COT), id_de(self.app, "Boletín semanal")
        out, _, _ = correr(["marcar", a, b])
        self.assertEqual(out.count(">> con bandera"), 2)
        out, _, _ = correr(["desmarcar", a, b])
        self.assertEqual(out.count(">> sin bandera"), 2)

    def test_crear_carpeta_pide_el_padre(self):
        with self.assertRaisesRegex(ValueError, "ruta completa"):
            correr(["crear-carpeta", "Sola"])
        out, _, _ = correr(["crear-carpeta", "01 Clientes/Planta Sur"])
        self.assertIn(">> creada: «01 Clientes/Planta Sur»", out)
        out, _, _ = correr(["crear-carpeta", "01 Clientes/Planta Sur"])
        self.assertIn(">> ya existía", out)


class Borradores(ConOutlook, unittest.TestCase):
    def test_nuevo_por_defecto_guarda_y_abre(self):
        out, _, _ = correr(["nuevo", "--to", "pedro@proveedor.test", "--subject", "Consulta", "--body", "Hola."])
        self.assertIn("ABIERTO en ventana", out)
        self.assertEqual(self.app.ventanas[-1].Subject, "Consulta")
        self.assertEqual(item(self.app, "Consulta").Parent.Name, "Borradores")

    def test_nuevo_lleva_la_firma_con_el_logo_incrustado(self):
        correr(["nuevo", "--to", "pedro@proveedor.test", "--subject", "Con firma", "--body", "Hola.", "--draft"])
        it = item(self.app, "Con firma")
        self.assertIn("cid:sig0_logo.png", it.HTMLBody)
        self.assertNotIn("file:", it.HTMLBody)
        logo = [a for a in it.Attachments if a.FileName == "logo.png"][0]
        self.assertTrue(logo.PropertyAccessor.GetProperty("http://schemas.microsoft.com/mapi/proptag/0x7FFE000B"))

    def test_responder_queda_en_el_hilo_con_la_cita(self):
        out, _, _ = correr(["responder", id_de(self.app, COT), "--body", "Gracias.\n\nSaludos cordiales.", "--draft"])
        self.assertIn(">> respuesta en BORRADORES", out)
        r = item(self.app, "RE: " + COT)
        self.assertLess(r.HTMLBody.index("Gracias."), r.HTMLBody.index("_MailOriginal"))
        self.assertEqual(r.PropertyAccessor.GetProperty("http://schemas.microsoft.com/mapi/proptag/0x1042001F"),
                         "<cot-m8@proveedor.test>")

    def test_responder_a_todos_y_quitar(self):
        correr(["responder", id_de(self.app, COT), "--body", "Va.", "--todos", "--quitar", "beto", "--draft"])
        r = item(self.app, "RE: " + COT)
        self.assertNotIn("beto@ejemplo.test", [x.Address for x in r.Recipients])

    def test_editar_borrador_conserva_firma_y_adjuntos(self):
        i = id_de(self.app, "Borrador a medio hacer")
        out, _, _ = correr(["editar-borrador", i, "--body", "Texto nuevo."])
        it = item(self.app, "Borrador a medio hacer")
        self.assertIn("Texto nuevo.", it.HTMLBody)
        self.assertNotIn("Texto viejo", it.HTMLBody)
        self.assertIn("Compras", it.HTMLBody)
        self.assertIn("adjuntos conservados: plano.pdf", out)

    def test_no_se_toca_un_borrador_abierto(self):
        self.app.Inspectors._e.append(type("I", (), {"CurrentItem": item(self.app, "Borrador a medio hacer")})())
        with self.assertRaisesRegex(RuntimeError, "abierto en una ventana"):
            correr(["editar-borrador", id_de(self.app, "Borrador a medio hacer"), "--body", "x"])

    def test_reemplazar_adjunto_exacto(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "plano.pdf")
            with open(ruta, "w") as fh:
                fh.write("%PDF-1.4 plano nuevo")
            out, _, _ = correr(["reemplazar-adjunto", id_de(self.app, "Borrador a medio hacer"), "--archivo", ruta])
        self.assertIn(">> reemplazado 'plano.pdf' por 'plano.pdf'", out)


class Envio(ConOutlook, unittest.TestCase):
    def test_interno_sale(self):
        out, _, _ = correr(["nuevo", "--to", "beto@ejemplo.test", "--subject", "Interno", "--body", "Hola.", "--send"])
        self.assertIn(">> ENVIADO a Beto Interno", out)
        self.assertEqual(len(self.app.enviados), 1)

    def test_externo_sin_consola_no_sale(self):
        with self.assertRaisesRegex(RuntimeError, "DESPACHO BLOQUEADO"):
            correr(["responder", id_de(self.app, COT), "--body", "Va.", "--send"])
        self.assertEqual(self.app.enviados, [])

    def test_externo_con_consola_sin_si_no_sale(self):
        viejo = sys.stdin
        sys.stdin = type("Tty", (io.StringIO,), {"isatty": lambda self: True})("no\n")
        try:
            with self.assertRaisesRegex(RuntimeError, "no se confirmo con SI"):
                correr(["nuevo", "--to", "pedro@proveedor.test", "--subject", "x", "--body", "y", "--send"])
        finally:
            sys.stdin = viejo
        self.assertEqual(self.app.enviados, [])

    def test_prueba_va_a_la_casilla_propia(self):
        out, _, _ = correr(["prueba"])
        self.assertIn(">> PRUEBA ENVIADA a ana@ejemplo.test", out)


class Capacidades(ConOutlook, unittest.TestCase):
    def test_lo_que_no_puede_sale_con_3(self):
        from unittest import mock
        import mail
        from mail.adaptador import Adaptador
        with mock.patch.object(mail, "abrir", lambda cliente=None: Adaptador()):
            out, err, cod = correr(["listar"])
        self.assertEqual(cod, 3)
        self.assertIn("listar no está disponible", err)

    def test_cliente_cerrado_sale_con_4(self):
        from unittest import mock
        import mail
        from mail.adaptador import Adaptador, ClienteAusente

        class Cerrado(Adaptador):
            def listar(self, *a, **k):
                raise ClienteAusente("el cliente no está abierto")
        with mock.patch.object(mail, "abrir", lambda cliente=None: Cerrado()):
            out, err, cod = correr(["listar"])
        self.assertEqual(cod, 4)
        self.assertIn("mail: el cliente no está abierto", err)

    def test_capacidades(self):
        out, _, _ = correr(["capacidades"])
        self.assertIn("cliente: outlook", out)


class Doble(unittest.TestCase):
    def test_el_adaptador_doble_anda_sin_outlook(self):
        from mail import abrir
        c = abrir("doble")
        try:
            self.assertEqual(c.nombre, "doble")
            self.assertEqual(len(c.listar("inbox", n=10)), 4)
            self.assertEqual(lectura.cuentas()[0]["smtp"], "ana@ejemplo.test")
        finally:
            c.cerrar()


if __name__ == "__main__":
    unittest.main()
