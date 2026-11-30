"""plugins.outlook: los proveedores `outlook` de `archivo.destino/1` (`destino`, con `imap_local` y `outlook_regen`) y de
`archivo.comparacion/1` (`comparacion`), y las dos plantillas de la regeneración (`regenerado.conf`, `regenerado.prf`).
Sin Outlook, sin WSL y sin red: COM, `wsl` y el IMAP van sobre dobles.
"""
import collections
import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, extensiones as ext, plantillas, puntos, secretos, textos  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from test_reconstruir import Mundo, correr, instalar  # noqa: E402

#: Las claves de la regeneración que pide P6 a T2 (`P6-a-T2`). Sin ellas, las plantillas no se arman.
CLAVES_NUEVAS = all(c in config.CLAVES for c in ("outlook.imap_efimero.nombre", "outlook.imap_efimero.usuario_sistema",
                                                 "outlook.nombre_cuenta"))
OUTLOOK = {"perfil": "perfil-prueba", "cuenta": "regen@ejemplo.test", "usuario": "regen", "raiz_imap": "Raiz",
           "carpetas_sistema": ["Carpeta del sistema"], "imap_efimero": {"distro": "distro-prueba", "raiz": "/srv/buzon"},
           "dialogos": {"titulo": "Clave", "clase": "clase-ventana", "id_usuario": 1, "id_clave": 2, "id_guardar": 3,
                        "id_aceptar": 4}}
if CLAVES_NUEVAS:
    OUTLOOK["imap_efimero"].update(nombre="inst", usuario_sistema="buzonero")
    OUTLOOK["nombre_cuenta"] = "Cuenta de prueba"


def modulos():
    return SimpleNamespace(**{n: importlib.import_module("archivo.plugins.outlook." + n)
                              for n in ("imap_local", "outlook_regen", "destino", "comparacion")})


class _Caso(unittest.TestCase):
    def setUp(self):
        self.clasificacion = "clasificacion.json"
        self.r = instalar(self, outlook=OUTLOOK)
        self.o = modulos()


class Validacion(_Caso):
    def test_los_dos_proveedores_validan(self):
        self.assertIs(puntos.proveedor("destino"), self.o.destino)
        self.assertIs(puntos.proveedor("comparacion"), self.o.comparacion)
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "/outlook" in d], [])

    def test_lo_que_declara_el_destino(self):
        d = self.o.destino
        self.assertEqual((d.nombre, d.origen_huellas), ("outlook", "com"))
        self.assertEqual(d.capacidades, frozenset({"restaurar", "huellas"}))
        self.assertEqual(list(d.verbos), ["pst", "imap"])
        self.assertEqual(d.errores, (self.o.imap_local.ErrorIMAP, self.o.outlook_regen.ErrorOutlook))

    def test_importar_no_trae_nada_de_windows(self):
        raiz = os.path.dirname(AQUI)
        codigo = (f"import sys; sys.path[:0] = [{raiz!r}, {os.path.join(raiz, '..', 'mail')!r}]; "
                  "import archivo.plugins.outlook.destino, archivo.plugins.outlook.comparacion; "
                  "malos = [m for m in sys.modules if m.split('.')[0] in ('win32com', 'win32gui', 'win32con', "
                  "'pythoncom', 'pywintypes', 'win32process')]; assert not malos, malos")
        p = subprocess.run([sys.executable, "-I", "-B", "-c", codigo], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)


class Configuracion(_Caso):
    def test_imap_local_lee_la_configuracion(self):
        il = self.o.imap_local
        self.assertEqual((il.DISTRO, il.BUZON_RAIZ, il.USUARIO_F8, il.RAIZ_IMAP),
                         ("distro-prueba", "/srv/buzon", "regen", "Raiz"))
        nombre = "inst" if CLAVES_NUEVAS else "regenerado"
        self.assertEqual(il.CONF_REMOTA, f"/etc/dovecot/{nombre}.conf")
        self.assertEqual(il.PID_MAESTRO, f"/run/dovecot-{nombre}/master.pid")
        self.assertEqual(il.KEEPALIVE_PID.format(tag="t"), f"/run/{nombre}-keepalive-t.pid")
        self.assertIn(f"id -u {il.USUARIO_SISTEMA} ", il._SCRIPT_ESTADO)
        self.assertIn(f"ls /run/{nombre}-keepalive-*.pid", il._SCRIPT_ESTADO)

    def test_outlook_regen_lee_la_configuracion(self):
        o = self.o.outlook_regen
        self.assertEqual((o.PERFIL_F8, o.CUENTA_F8, o.TITULO_CLAVE, o.CLASE_VENTANA_OUTLOOK),
                         ("perfil-prueba", "regen@ejemplo.test", "Clave", "clase-ventana"))
        self.assertEqual((o.ID_USUARIO, o.ID_CLAVE, o.ID_GUARDAR, o.ID_ACEPTAR), (1, 2, 3, 4))
        self.assertEqual(o.NOMBRES_SISTEMA, {"Carpeta del sistema"})
        self.assertEqual(self.o.comparacion.carpetas_sistema(), {"Carpeta del sistema"})

    def test_sin_distro_wsl_no_corre(self):
        r = instalar(self)                      # sin outlook.imap_efimero.distro: el de la prueba la pone; se saca
        config.reiniciar()
        config.registrar({"proveedores": {"destino": "outlook", "comparacion": "outlook"}})
        importlib.reload(self.o.imap_local)
        self.assertIsNone(self.o.imap_local.DISTRO)
        with self.assertRaises(ConfigError):
            self.o.imap_local._wsl(["true"])
        del r


@unittest.skipUnless(CLAVES_NUEVAS, "faltan las claves de la regeneración en archivo.config (pedido P6-a-T2)")
class Plantillas(_Caso):
    def test_la_conf_armada(self):
        il = self.o.imap_local
        lineas = il.conf_normalizada(il.conf_local())
        for esperada in ("listen = 127.0.0.1", "ssl = no", "base_dir = /run/dovecot-inst",
                         "state_dir = /var/lib/dovecot-inst", "log_path = /var/log/dovecot-inst.log",
                         "mail_home = /srv/buzon/%{user}", "mail_uid = buzonero", "uid = buzonero",
                         "home = /srv/buzon/%{user}", "separator = /", "mailbox_list_layout = fs"):
            self.assertIn(esperada, lineas)
        self.assertFalse(any("{{" in l for l in lineas))

    def test_el_prf_armado_sin_clave(self):
        prf = self.o.imap_local.PRF_LOCAL.read_text(encoding="utf-8")
        for esperada in ("ProfileName=perfil-prueba", "AccountName=Cuenta de prueba", "DisplayName=Cuenta de prueba",
                         "EmailAddress=regen@ejemplo.test", "IMAPUserName=regen"):
            self.assertIn(esperada, prf.splitlines())
        self.assertNotRegex(prf, r"(?im)^\s*(IMAP)?Password\s*=")
        self.assertTrue(self.o.imap_local.PRF_LOCAL.is_file())
        self.assertTrue(os.fspath(self.o.imap_local.PRF_LOCAL).endswith("regenerado.prf.plantilla"))

    def test_un_valor_que_corta_la_linea_se_rechaza(self):
        instalar(self, outlook=dict(OUTLOOK, perfil="a\nb"))
        o = modulos()
        with self.assertRaises(ConfigError):
            o.imap_local.PRF_LOCAL.read_text()

    def test_son_las_que_compara_el_comparador(self):
        from archivo.comparar import ps1
        rel = dict(ps1.PLANTILLAS)
        base = os.path.dirname(importlib.import_module("archivo").__file__)
        for plantilla in ("plugins/outlook/imap_local/regenerado.conf.plantilla",
                          "plugins/outlook/imap_local/regenerado.prf.plantilla"):
            self.assertIn(plantilla, rel)
            self.assertTrue(os.path.isfile(os.path.join(base, *plantilla.split("/"))))
            plantillas.leer(os.path.join(base, *plantilla.split("/")))


class ImapLocal(_Caso):
    def test_nombre_imap_reversible(self):
        il = self.o.imap_local
        for nombre in ("Ventas / Norte", "Año 2026", " borde.", "a=b", "100%*"):
            seguro = il.nombre_imap(nombre)
            self.assertTrue(seguro.isascii())
            self.assertEqual(il.nombre_desde_imap(seguro), nombre)
        self.assertEqual(il.ruta_imap("Raiz", ["Ventas / Norte"]), "Raiz/Ventas =2F Norte")

    def test_sanear_destinatarios_solo_toca_to_y_cc(self):
        datos = b"From: a@ejemplo.test\nTo: 'b@ejemplo.test'; c@ejemplo.test\nSubject: x\n\ncuerpo\n"
        nuevo, n = self.o.imap_local.sanear_destinatarios(datos)
        self.assertEqual(n, 1)
        self.assertIn(b"To: b@ejemplo.test,\n c@ejemplo.test\n", nuevo)
        self.assertTrue(nuevo.endswith(b"\n\ncuerpo\n"))

    def test_sanear_convocatorias(self):
        datos = (b"Content-Type: multipart/mixed; boundary=\"F\"\n\n--F\nContent-Type: text/calendar\n\n"
                 b"BEGIN:VEVENT\nSUMMARY:=?utf-8?B?UmV1bmnDs24=?=\nEND:VEVENT\n--F--\n")
        nuevo, n = self.o.imap_local.sanear_convocatorias(datos)
        self.assertEqual(n, 1)
        self.assertIn("SUMMARY:Reunión".encode("utf-8"), nuevo)

    def test_destino_loopback_y_remoto(self):
        il = self.o.imap_local
        d = il.destino()
        self.assertEqual((d.usuario, d.clave, d.loopback), ("regen", "x", True))
        with mock.patch.object(il, "_es_loopback", return_value=False):
            with self.assertRaisesRegex(il.ErrorIMAP, r"--permitir-imap-remoto \(y --cred-imap con la credencial"):
                il.destino("imap.ejemplo.test:993")
            with self.assertRaisesRegex(il.ErrorIMAP, "necesita --cred-imap"):
                il.destino("imap.ejemplo.test:993", permitir_remoto=True)
            secretos.registrar({"X_USER": "u", "X_PASS": "p"}.get)
            self.addCleanup(secretos.registrar, None)
            d = il.destino("imap.ejemplo.test:993", permitir_remoto=True, cred="X")
            self.assertEqual((d.usuario, d.clave, d.ssl), ("u", "p", True))
            with self.assertRaisesRegex(il.ErrorIMAP, r"\[Y\] sin credenciales"):
                il.destino("imap.ejemplo.test:993", permitir_remoto=True, cred="Y")

    def test_estado_con_wsl_doble(self):
        il = self.o.imap_local
        llamadas = []

        def wsl(args, entrada=None, timeout=120, distro=None):
            llamadas.append((args, entrada, distro))
            if args[:2] == ["sh", "-s"]:
                return 0, "dovecot=1 usuario=1 buzon=1 vivo=0 keepalives=2", ""
            return 0, "# comentario\n" + il.conf_local(), ""
        if not CLAVES_NUEVAS:
            self.skipTest("la conf no se arma sin las claves de P6-a-T2")
        with mock.patch.object(il, "_wsl", wsl), mock.patch.object(il, "escucha", return_value=None):
            est = il.estado()
        self.assertEqual((est["dovecot"], est["vivo"], est["keepalives"], est["conf_al_dia"]), (True, False, 2, True))
        self.assertEqual(llamadas[0][2], "distro-prueba")
        self.assertEqual(llamadas[1][0], ["cat", "/etc/dovecot/inst.conf"])

    def test_el_nombre_del_servidor_es_un_texto_de_la_instalacion(self):
        il = self.o.imap_local
        self.assertEqual(il._el_servidor(), "el IMAP local de la regeneración")
        if "imap_local.el_servidor" not in textos.TEXTOS:
            self.skipTest("falta la clave imap_local.el_servidor (pedido P6-a-T2)")
        instalar(self, outlook=OUTLOOK, textos={"imap_local.el_servidor": "el servidor de la casa"})
        il = modulos().imap_local
        self.assertEqual(il._el_servidor(), "el servidor de la casa")


class CarpetaFalsa:
    def __init__(self, nombre, items=0, hijos=(), por_defecto=False):
        self.nombre, self.items, self._hijos, self.por_defecto = nombre, items, list(hijos), por_defecto
        self.padre = None
        for h in self._hijos:
            h.padre = self

    def hijos(self):
        return list(self._hijos)

    def n_items(self):
        return self.items

    def renombrar(self, nombre):
        self.nombre = nombre

    def mover_a(self, destino):
        self.padre._hijos.remove(self)
        destino._hijos.append(self)
        self.padre = destino

    def mover_items_a(self, destino):
        destino.items += self.items
        self.items = 0

    def borrar_vacia(self):
        assert not self.items and not self._hijos
        self.padre._hijos.remove(self)


class OutlookRegen(_Caso):
    def test_acomodar_renombra_y_fusiona_con_las_por_defecto(self):
        o, il = self.o.outlook_regen, self.o.imap_local
        eliminados = CarpetaFalsa("Elementos eliminados", 0, por_defecto=True)
        raiz = CarpetaFalsa("raiz", hijos=[eliminados])
        aux = CarpetaFalsa("Raiz", hijos=[CarpetaFalsa(il.nombre_imap("Ventas / Norte"), 2),
                                          CarpetaFalsa("Elementos eliminados", 1)])
        raiz._hijos.append(aux)
        aux.padre = raiz
        reg = o.acomodar(raiz, aux, il.nombre_desde_imap)
        self.assertEqual(reg["items_fusionados"], 1)
        self.assertEqual(eliminados.items, 1)
        conteo = o.conteo_arbol(raiz)
        self.assertEqual(conteo[("Ventas / Norte",)], {"n": 2, "por_defecto": False})
        cmp = o.comparar_conteo({k: v for k, v in conteo.items() if k[0] != "Raiz"},
                                {("Ventas / Norte",): 2, ("Elementos eliminados",): 1})
        self.assertTrue(cmp["ok"], cmp)

    def test_una_carpeta_del_sistema_vacia_no_es_sobrante(self):
        o = self.o.outlook_regen
        cmp = o.comparar_conteo({("Carpeta del sistema",): {"n": 0, "por_defecto": False}}, {})
        self.assertTrue(cmp["ok"])
        self.assertEqual(cmp["por_defecto"], [["Carpeta del sistema"]])

    def test_esperar_sync_corta_por_tiempo(self):
        o = self.o.outlook_regen
        reloj = iter(range(0, 10000, 30))
        with self.assertRaisesRegex(o.ErrorOutlook, "no terminó de sincronizar"):
            o.esperar_sync(lambda: None, lambda: {("a",): 1}, {("a",): 2}, 60, reloj=lambda: next(reloj),
                           dormir=lambda s: None)

    def test_store_de_cuenta_sin_la_cuenta(self):
        o = self.o.outlook_regen
        ns = SimpleNamespace(Accounts=[SimpleNamespace(SmtpAddress="otra@ejemplo.test", DeliveryStore="s")])
        with self.assertRaisesRegex(o.ErrorOutlook, r"regen@ejemplo.test.*perfil perfil-prueba importado"):
            o.store_de_cuenta(ns)
        ns.Accounts.append(SimpleNamespace(SmtpAddress="REGEN@ejemplo.test ", DeliveryStore="el store"))
        self.assertEqual(o.store_de_cuenta(ns), "el store")

    def test_version_pst(self):
        o = self.o.outlook_regen
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "x.pst")
            with open(ruta, "wb") as fh:
                fh.write(b"!BDN" + b"\0" * 6 + (23).to_bytes(2, "little"))
            self.assertEqual(o.exigir_pst_unicode(ruta), 23)
            with open(ruta, "wb") as fh:
                fh.write(b"!BDN" + b"\0" * 6 + (15).to_bytes(2, "little"))
            with self.assertRaisesRegex(o.ErrorOutlook, "ANSI"):
                o.exigir_pst_unicode(ruta)


class Comparacion(_Caso):
    def par(self, **cambios):
        e = {"clave": "k", "message_id": "m@ejemplo.test", "fecha_utc": "2026-01-15T12:00:00Z", "de": "a@ejemplo.test",
             "para": ["b@ejemplo.test"], "asunto_sha1": "s", "adjuntos": [], "cuerpo": {"palabras": 10},
             "cuerpos_adjuntos": []}
        p = {"message_id": "m@ejemplo.test", "fecha_utc": "2026-01-15T12:00:00Z", "de": "a@ejemplo.test",
             "para": ["b@ejemplo.test"], "asunto_sha1": "s", "adjuntos": [], "cuerpo": {"palabras": 10},
             "sent": True, "clase": "IPM.Note"}
        for k, v in cambios.items():
            lado, campo = k.split("__")
            (e if lado == "e" else p)[campo] = v
        return self.o.comparacion.verificar_par(e, p)

    def test_doce_reglas_propias(self):
        reglas = self.o.comparacion.reglas()
        self.assertEqual(len(reglas), 12)
        self.assertFalse({"sin_fecha", "remitente_sin_direccion", "cuerpo_alternativo_mime"} & set(reglas))

    def test_par_igual(self):
        self.assertEqual(self.par(), [])

    def test_reglas(self):
        w = {"nombre": "winmail.dat", "bytes": 1, "sha256": "w"}
        self.assertEqual(self.par(e__adjuntos=[w]), [("adjuntos", "tnef")])
        ics = {"nombre": "invite.ics", "bytes": 1, "sha256": "i"}
        self.assertEqual(self.par(e__adjuntos=[ics], p__clase="IPM.Schedule.Meeting.Request"),
                         [("adjuntos", "convocatoria")])
        self.assertEqual(self.par(p__clase="REPORT.IPM.Note.DR", p__sent=None, p__de=None, p__para=[]),
                         [("remitente", "aviso_entrega"), ("destinatarios", "aviso_entrega"), ("enviado", "aviso_entrega")])
        self.assertEqual(self.par(e__fecha_utc=None, p__fecha_utc="2026-01-16T00:00:00Z"), [("fecha", "sin_fecha")])
        self.assertEqual(self.par(p__para=["b@ejemplo.test", "otra@ejemplo.test"]), [("destinatarios", None)])
        self.assertEqual(self.par(p__de="'a@ejemplo.test'"), [("remitente", "direcciones_readpst")])
        self.assertEqual(self.par(p__asunto_sha1="r", e__asunto_convocatoria_sha1=["r"],
                                  p__clase="IPM.Schedule.Meeting.Request"), [("asunto", "asunto_convocatoria")])
        self.assertEqual(self.par(p__cuerpo={"palabras": 200}), [("cuerpo", None)])
        self.assertEqual(self.par(p__cuerpo={"palabras": 200}, e__cuerpos_alternativos=[{"palabras": 195}]),
                         [("cuerpo", "cuerpo_alternativo_mime")])

    def test_emparejar_extra(self):
        e = [{"fecha_utc": "f", "asunto_convocatoria_sha1": ["r"]}, {"fecha_utc": "f"}]
        p = [{"fecha_utc": "f", "asunto_sha1": "r", "clase": "IPM.Schedule.Meeting.Request"},
             {"fecha_utc": "f", "asunto_sha1": "r", "clase": "IPM.Note"}]
        self.assertEqual(self.o.comparacion.emparejar_extra(e, p, {0, 1}, {0, 1}), [(0, 0, "convocatoria_fecha")])
        self.assertEqual(self.o.comparacion.emparejar_extra(e, p, {0, 1}, {1}), [])

    def test_decodificar_asunto(self):
        self.assertEqual(self.o.comparacion.decodificar_asunto("=?utf-8?q?Caf=C3=A9?="), "Café")


class Destino(Mundo):
    def setUp(self):
        super().setUp()
        self.r = instalar(self, outlook=OUTLOOK)
        self.o = modulos()
        self.arbol_lote()
        self.m.carpeta("pst_dir")

    def test_plan_subida(self):
        datos = self.r.cargar_arbol(self.ruta("arbol"))
        plan = self.o.destino.plan_subida(datos, "Raiz")
        self.assertIn("Raiz/Bandeja de entrada/Ventas =2F Norte", plan["carpetas"])
        self.assertEqual(len(plan["items"]), 4)
        self.assertEqual(plan["esperado_imap"][("Bandeja de entrada",)], 2)
        with self.assertRaises(self.r.ErrorFatal):
            self.o.destino.plan_subida(datos, "bandeja de entrada")

    def test_nombre_del_archivo_de_datos(self):
        self.assertEqual(self.o.destino._nombre_pst({"modo": "sam", "sam": "ANA"}, "T"), "restore ANA regenerado T.pst")
        with self.assertRaises(self.r.ErrorFatal):
            self.o.destino._nombre_pst({"modo": "lote", "lote": "a/b"}, "T")

    def test_pst_en_ensayo_por_el_verbo_y_por_el_miembro(self):
        il, d = self.o.imap_local, self.o.destino
        with mock.patch.object(il, "estado", side_effect=il.ErrorIMAP("sin distro")), \
                mock.patch.object(d.outlook_read, "outlook_pids", return_value=[]):
            rc, out, err = correr(self.r, "pst", "--arbol", self.ruta("arbol"), "--pst-dir", self.ruta("pst_dir"),
                                  "--ensayo")
            self.assertEqual(rc, 0, out + err)
            self.assertIn("  !! IMAP local: sin distro", out)
            self.assertIn("cerrado (se abre con el perfil perfil-prueba)", out)
            self.assertIn("ENSAYO: no se subió nada ni se tocó Outlook. Repetir sin --ensayo.", out)
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                self.assertEqual(d.ensayo(self.ruta("arbol"), {"pst_dir": self.ruta("pst_dir")}), 0)
            self.assertIn("ENSAYO: no se subió nada", salida.getvalue())
        self.assertEqual(os.listdir(self.ruta("pst_dir")), [])

    def test_r2_espacio_se_busca_en_reconstruir(self):
        llamadas = []

        def espacio(carpeta, necesario, que):
            llamadas.append(que)
            raise self.r.ErrorFatal("sin lugar")
        with mock.patch.object(self.r, "_espacio", espacio):
            rc, _, err = correr(self.r, "pst", "--arbol", self.ruta("arbol"), "--pst-dir", self.ruta("pst_dir"),
                                "--ensayo")
        self.assertEqual((rc, llamadas), (2, ["el PST nuevo"]))
        self.assertIn("reconstruir.py: ERROR -- sin lugar", err)

    def test_pst_completo_con_dobles(self):
        il, o, d = self.o.imap_local, self.o.outlook_regen, self.o.destino
        sesion = mock.Mock(perfil="perfil-prueba", abierto_por_mi=True, perfil_previo=None, ns="ns")
        sesion.dialogos_completados.return_value = 0
        subida = mock.Mock()
        subida.subir.return_value = {"mensajes": 4, "saneados_mensajes": 0, "saneados_convocatorias": 0,
                                     "sin_fecha_internaldate_ahora": 0, "reintentos": 0}

        def regenerar(ns, store, raiz, ruta, decodificar, progreso=None):
            with open(ruta, "wb") as fh:
                fh.write(b"!BDN" + b"\0" * 6 + (23).to_bytes(2, "little"))
            datos = self.r.cargar_arbol(self.ruta("arbol"))
            conteo = {tuple(c["niveles"]): {"n": c["n_arbol"], "por_defecto": False}
                      for c in datos["carpetas"]["carpetas"] if c.get("creada")}
            return {"conteo": conteo, "acomodo": {}, "copia_s": 0, "acomodo_s": 0}
        with contextlib.ExitStack() as pila:
            pila.enter_context(mock.patch.object(il, "servicio", lambda m: contextlib.nullcontext({"acciones": []})))
            pila.enter_context(mock.patch.object(il, "conectar", lambda dest: mock.Mock()))
            pila.enter_context(mock.patch.object(il, "vaciar", lambda im, raiz: 0))
            pila.enter_context(mock.patch.object(il, "Subida", lambda *a, **k: subida))
            pila.enter_context(mock.patch.object(o, "VigiaClave", mock.Mock()))
            pila.enter_context(mock.patch.object(o, "preparar", lambda *a, **k: sesion))
            pila.enter_context(mock.patch.object(o, "store_de_cuenta", lambda ns: "store"))
            pila.enter_context(mock.patch.object(o, "esperar_borrado_imap", lambda *a, **k: True))
            pila.enter_context(mock.patch.object(o, "sincronizar", lambda *a, **k: {"segundos": 0}))
            pila.enter_context(mock.patch.object(o, "regenerar_pst", regenerar))
            pila.enter_context(mock.patch.object(o, "esperar_liberado", lambda *a, **k: True))
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                registro = d.restaurar(self.ruta("arbol"), {"pst_dir": self.ruta("pst_dir")})
        self.assertTrue(registro["ok"], registro)
        self.assertEqual(registro["pst"]["version"], 23)
        self.assertIn("perfil perfil-prueba sin copia True", salida.getvalue())
        self.assertEqual(len(os.listdir(self.ruta("pst_dir"))), 1)

    def test_imap_estado_y_errores_del_destino(self):
        il = self.o.imap_local
        est = {"distro": "distro-prueba", "dovecot": True, "usuario": True, "buzon": True, "conf_al_dia": True,
               "vivo": False, "keepalives": 0, "saludo": None}
        with mock.patch.object(il, "estado", return_value=est):
            rc, out, _ = correr(self.r, "imap", "estado")
        self.assertEqual(rc, 0)
        self.assertIn("IMAP local (distro-prueba): instalado True", out)
        with mock.patch.object(il, "estado", side_effect=il.ErrorIMAP("caído")):
            rc, _, err = correr(self.r, "imap", "estado")
        self.assertEqual(rc, 2)
        self.assertIn("reconstruir.py imap: ERROR -- caído", err)

    def test_huellas_por_com_sobre_una_copia(self):
        o, d = self.o.outlook_regen, self.o.destino
        self.m.bytes("regenerado.pst", b"archivo de datos de juguete")
        pst = self.ruta("regenerado.pst")
        n, sha = self.r._sha_pst(pst)
        sesion = mock.Mock(abierto_por_mi=True, perfil_previo=None, ns="ns", vigia=None)
        vistas = []

        def huellas(pst=None, ns=None, progreso=None):
            vistas.append(pst)
            return {"items": [], "carpetas": [], "errores": []}
        referencia = {"archivo": pst, "bytes": n, "sha256": sha}
        with mock.patch.object(o, "VigiaClave", mock.Mock()), mock.patch.object(o, "preparar", lambda *a, **k: sesion), \
                mock.patch.object(d.outlook_read, "huellas", huellas), \
                mock.patch.object(o, "esperar_liberado", lambda *a, **k: True):
            h = d.huellas(referencia, SimpleNamespace(cerrar_outlook=False, copia_dir=None), progreso=lambda t: None)
        self.assertEqual(h["items"], [])
        self.assertNotEqual(vistas[0], pst)                    # se monta una copia, nunca el original
        self.assertTrue(referencia["copia_de_trabajo"]["borrada"])
        self.assertFalse(os.path.exists(vistas[0]))


if __name__ == "__main__":
    unittest.main()
