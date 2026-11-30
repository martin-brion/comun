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
        self.assertIn("(ensayo) movería a «Elementos eliminados»", out)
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


class LoQueEncontroLaRevision(ConOutlook, unittest.TestCase):
    """Casos de la revisión independiente: cada uno reproduce el problema que tenía."""

    def test_la_guarda_mira_los_destinatarios_finales(self):
        import types
        from mail import politicas
        casa = types.ModuleType("casa")
        casa.antes_de_armar = lambda op, datos, opciones: None

        def con_cuerpo(op, borrador, opciones):
            if op == "crear":
                borrador.To = "externa@otro.test"
        casa.con_cuerpo = con_cuerpo
        politicas.registrar(casa)
        with self.assertRaisesRegex(RuntimeError, "DESPACHO BLOQUEADO.*externa@otro.test"):
            correr(["nuevo", "--to", "beto@ejemplo.test", "--subject", "x", "--body", "y", "--send"])
        self.assertEqual(self.app.enviados, [])

    def test_el_veto_de_la_casa_corre_en_nuevo_send(self):
        import types
        from mail import politicas
        casa = types.ModuleType("casa")

        def veto(borrador):
            raise ValueError("la casa no deja")
        casa.antes_de_despachar = veto
        politicas.registrar(casa)
        with self.assertRaisesRegex(ValueError, "la casa no deja"):
            correr(["nuevo", "--to", "beto@ejemplo.test", "--subject", "x", "--body", "y", "--send"])
        self.assertEqual(self.app.enviados, [])

    def test_interno_con_nombre_y_mayusculas(self):
        from mail.outlook import redaccion
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            redaccion._confirmar_despacho(['"Pérez, Ana" <ana@EJEMPLO.TEST>'], "Ana")
        self.assertIn("Despacho INTERNO", out.getvalue())

    def test_un_nombre_igual_a_un_dominio_propio_es_externo(self):
        from mail.outlook import redaccion
        with self.assertRaisesRegex(RuntimeError, "DESPACHO BLOQUEADO"):
            redaccion._confirmar_despacho(["ejemplo.test"], "ejemplo.test")

    def test_prueba_a_otra_casilla_pasa_por_la_guarda(self):
        from mail.outlook import redaccion
        with self.assertRaisesRegex(RuntimeError, "DESPACHO BLOQUEADO"):
            redaccion.prueba_acceso(to="prueba@otro.test")
        self.assertEqual(self.app.enviados, [])

    def test_mover_a_la_papelera_no_borra_para_siempre(self):
        r = item(self.app, COT).Reply()
        r.Save()
        papelera = self.app.ns.Stores._e[0].GetDefaultFolder(3)
        r.Parent._salir(r)
        papelera._entrar(r)                        # una respuesta en línea que ya está en la Papelera
        with self.assertRaises(Exception):
            lectura.mover(r.EntryID, "eliminados")
        self.assertNotIn("Borrado definitivo", [x[0] for x in self.app.registro])

    def test_un_file_de_la_cita_no_se_adjunta(self):
        with tempfile.TemporaryDirectory() as d:
            secreto = os.path.join(d, "secreto.txt")
            with open(secreto, "w") as fh:
                fh.write("dato local")
            it = item(self.app, COT)
            it.HTMLBody = it.HTMLBody.replace("<p>Saludos.</p>",
                                              f'<p>Saludos.</p><img src="file:///{secreto.replace(os.sep, "/")}">')
            correr(["responder", id_de(self.app, COT), "--body", "Va.", "--draft"])
        r = item(self.app, "RE: " + COT)
        self.assertNotIn("secreto.txt", [a.FileName for a in r.Attachments])
        self.assertIn("logo.png", [a.FileName for a in r.Attachments])

    def test_ensayo_comprueba_el_destino_y_la_papelera(self):
        i = id_de(self.app, "Boletín semanal")
        with self.assertRaises(Exception):
            correr(["mover", i, "--carpeta", "No existe", "--ensayo"])
        correr(["borrar", i])
        out, _, _ = correr(["borrar", id_de(self.app, "Boletín semanal"), "--ensayo"])
        self.assertIn("ya está en la Papelera: no se tocaría", out)

    def test_json_deja_la_salida_limpia(self):
        out, err, _ = correr(["--json", "nuevo", "--to", "beto@ejemplo.test", "--subject", "x", "--body", "y", "--send"])
        self.assertIn("ENVIADO", json.loads(out)["estado"])
        self.assertIn("Despacho INTERNO", err)
        out, _, _ = correr(["--json", "mover", id_de(self.app, COT), "--carpeta", "Soporte / IT", "--ensayo"])
        self.assertEqual(json.loads(out)[0]["accion"], "movería a «Soporte / IT»")

    def test_un_lote_que_falla_dice_lo_aplicado(self):
        a = id_de(self.app, "Boletín semanal")
        with self.assertRaises(Exception):
            correr(["marcar", a, "M999999" + "0" * 40])
        _, err, _ = (None, None, None)
        self.assertEqual(item(self.app, "Boletín semanal").FlagStatus, 2)
        out, err, cod = correr(["--json", "marcar", a, "M999999" + "0" * 40])
        filas = json.loads(out)
        self.assertEqual(cod, 1)
        self.assertTrue(filas[0]["flagueado"])
        self.assertIn("error", filas[1])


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


class Huellas(unittest.TestCase):
    """Las funciones de librería estables (CONTRATO §7.1): vectores fijos, y `mail.huellas` solo las reexporta."""

    def test_asunto_sha1_vectores(self):
        import hashlib
        from mail.huellas import asunto_sha1
        hola = "459567d3bde4418b7fe302ff9809c4b0befaf7dd"                 # sha1 de «hola mundo»
        for asunto in ("RE: Fw:  Hola   Mundo", "re: RE: rv:Hola mundo", "HOLA MUNDO", "  Reenv: Res : hola\tmundo "):
            self.assertEqual(asunto_sha1(asunto), hola, asunto)
        self.assertEqual(asunto_sha1(""), hashlib.sha1(b"").hexdigest())
        self.assertEqual(asunto_sha1(None), hashlib.sha1(b"").hexdigest())
        self.assertEqual(asunto_sha1("Reenv: res : Cotización M8"), "e368b79293d47f3b4178eeaaca8b40c19f2ad71d")
        self.assertEqual(asunto_sha1("Refacción"), hashlib.sha1("refacción".encode("utf-8")).hexdigest())

    def test_asunto_sha1_con_surrogate_suelto_no_corta(self):
        import hashlib
        from mail.huellas import asunto_sha1
        self.assertEqual(asunto_sha1("RE: \ud83dHola"),
                         hashlib.sha1("\ud83dhola".encode("utf-8", "surrogatepass")).hexdigest())

    def test_huella_cuerpo_vectores(self):
        from mail.huellas import huella_cuerpo
        self.assertEqual(huella_cuerpo("Hola https://x.test/y mundo, 2 veces"), {"palabras": 4})
        self.assertEqual(huella_cuerpo("Hola <https://x.test/a> mailto:a@b.test chau"), {"palabras": 2})
        self.assertEqual(huella_cuerpo(""), {"palabras": 0})
        self.assertEqual(huella_cuerpo(None), {"palabras": 0})

    def test_son_las_mismas_funciones_de_lectura(self):
        from mail import huellas
        for nombre in huellas.__all__:
            self.assertIs(getattr(huellas, nombre), getattr(lectura, nombre), nombre)

    def test_alias_de_carpetas_por_defecto(self):
        self.assertIs(lectura.CARPETAS_POR_DEFECTO, lectura._CARPETAS_POR_DEFECTO)
        self.assertEqual(lectura.CARPETAS_POR_DEFECTO, (3, 4, 5, 6, 16, 23))

    def test_sustituir_en_lectura_no_cambia_lo_reexportado(self):
        from unittest import mock
        from mail import huellas
        original = huellas.asunto_sha1
        with mock.patch.object(lectura, "asunto_sha1", lambda s: "x"):
            self.assertEqual(lectura.asunto_sha1("a"), "x")
            self.assertIs(huellas.asunto_sha1, original)


class StoresYProcesos(ConOutlook, unittest.TestCase):
    def test_store_por_archivo_sobre_el_doble(self):
        from mail.huellas import store_por_archivo
        ns = self.app.ns
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "archivo.pst")
            self.assertIsNone(store_por_archivo(ns, ruta))
            ns.AddStoreEx(ruta, 2)
            st = store_por_archivo(ns, ruta)
            self.assertIsNotNone(st)
            self.assertEqual(st.DisplayName, "archivo")
            self.assertIs(store_por_archivo(ns, os.path.join(d, ".", "archivo.pst")), st)
            self.assertIsNone(store_por_archivo(ns, os.path.join(d, "otro.pst")))

    def test_desmontar_pst_quita_el_store(self):
        from mail.huellas import desmontar_pst, store_por_archivo
        ns = self.app.ns
        antes = len(ns.Stores)
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "archivo.pst")
            ns.AddStoreEx(ruta, 2)
            self.assertEqual(len(ns.Stores), antes + 1)
            desmontar_pst(ns, store_por_archivo(ns, ruta))
            self.assertEqual(len(ns.Stores), antes)
            self.assertIsNone(store_por_archivo(ns, ruta))

    def test_outlook_pids_con_subprocess_doble(self):
        import subprocess
        from types import SimpleNamespace
        from unittest import mock
        from mail.huellas import outlook_pids
        csv = ('"OUTLOOK.EXE","4321","Console","1","100 K"\r\n"outlook.exe","77","Console","1","9 K"\r\n'
               '"otro.exe","5","x","1","1 K"\r\n')
        with mock.patch.object(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=csv)):
            self.assertEqual(outlook_pids(), [4321, 77])
        sin = "INFORMACIÓN: no hay tareas en ejecución\r\n"
        with mock.patch.object(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=sin)):
            self.assertEqual(outlook_pids(), [])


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
