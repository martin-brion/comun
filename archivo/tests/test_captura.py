"""captura: `listar`, `rebotes`, `bajar` y `purgar` sobre una casilla IMAP en memoria (sin red ni credenciales reales).

Prueba el lote `<lote>.tar` (CONTRATO §5.2, `fuente: "captura"`), el estado incremental (no repite un UID ya bajado;
detecta UIDVALIDITY distinta), el determinismo, los gates de `purgar` y que sin la capacidad `imap` el verbo sale con
`NoAplica` (código 3). `captura.conectar` se sustituye por el doble, como hacen las pruebas de la herramienta en uso.
"""
import argparse
import contextlib
import datetime
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import __main__ as principal  # noqa: E402
from archivo import captura, config, ingerir, secretos  # noqa: E402
from archivo.errores import NoAplica  # noqa: E402
from archivo.nucleo import bitacora, modelo, store_fs  # noqa: E402

CASILLA = "archivo@prueba.ejemplo.test"
CONFIG = {
    "proveedores": {"captura": "mailcow"},
    "captura": {"host": "imap.ejemplo.test", "etiquetas_dominio": {"ejemplo.test": "EJ", "otro.test": "OT"}},
}


def instalar(caso, textos_casa=None, **extra):
    """La configuración de una instalación inventada, y `captura` recargado para que lea sus constantes."""
    import importlib
    config.reiniciar()
    dic = json.loads(json.dumps(CONFIG))
    for k, v in extra.items():
        dic.setdefault(k, {}).update(v)
    if textos_casa:
        dic["textos"] = dict(textos_casa)
    config.registrar(dic)
    importlib.reload(captura)

    def volver():
        secretos.registrar(None)
        config.reiniciar()
        importlib.reload(captura)
    caso.addCleanup(volver)


def _msg(message_id=None, delivered_to=None, spam=False, asunto="asunto de prueba", cuerpo="hola."):
    """RFC822 mínimo pero válido: from/to/cc/subject/date y lo que cada prueba necesite variar."""
    lineas = [
        "From: alguien@prueba.ejemplo.test",
        "To: otro@prueba.ejemplo.test",
        "Cc: tercero@prueba.ejemplo.test, cuarto@prueba.ejemplo.test",
        "Subject: " + asunto,
        "Date: Mon, 27 Sep 2026 10:00:00 -0300",
    ]
    if message_id:
        lineas.append(f"Message-ID: <{message_id}>")
    if delivered_to:
        lineas.append(f"Delivered-To: {delivered_to}")
        lineas.append(f"X-Original-To: {delivered_to}")
    if spam:
        lineas.append("X-Spam-Flag: YES")
        lineas.append("X-Spamd-Result: default: True [12.30 / 15.00]")
    return ("\r\n".join(lineas) + "\r\n\r\n" + cuerpo).encode("utf-8")


# Cuatro mensajes: con subdirección, sin Message-ID, marcado spam y uno normal.
MSGS_INBOX = [
    (101, _msg(message_id="m1@prueba", delivered_to="archivo+bea@prueba.ejemplo.test")),
    (102, _msg(message_id=None)),
    (103, _msg(message_id="m3@prueba", spam=True)),
    (104, _msg(message_id="m4@prueba", delivered_to="archivo@prueba.ejemplo.test")),
]


def _sin_comillas(nombre):
    n = nombre or ""
    if n.startswith('"') and n.endswith('"') and len(n) >= 2:
        n = n[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return n


class FakeIMAP:
    """Doble mínimo de `imaplib.IMAP4_SSL`: lo que usa `captura` (list, select, status, uid SEARCH y FETCH, logout).
    No implementa STORE ni EXPUNGE a propósito: `bajar` y `listar` no los necesitan."""

    def __init__(self, buzones):
        self._buzones = buzones      # {carpeta: {"sep": ".", "uidvalidity": N, "msgs": [(uid, bytes), ...]}}
        self._actual = None

    def socket(self):
        return mock.Mock(settimeout=lambda *_a, **_k: None)

    def login(self, user, pwd):
        return "OK", [b"ok"]

    def list(self):
        return "OK", [f'(\\HasNoChildren) "{d["sep"]}" "{n}"'.encode() for n, d in self._buzones.items()]

    def select(self, nombre, readonly=True):
        n = _sin_comillas(nombre)
        if n not in self._buzones:
            return "NO", [b"no existe"]
        self._actual = n
        return "OK", [str(len(self._buzones[n]["msgs"])).encode()]

    def status(self, nombre, items):
        n = _sin_comillas(nombre)
        return "OK", [f'"{n}" (UIDVALIDITY {self._buzones.get(n, {}).get("uidvalidity", 1)})'.encode()]

    def uid(self, comando, *args):
        comando = comando.upper()
        msgs = self._buzones[self._actual]["msgs"]
        if comando == "SEARCH":
            return "OK", [" ".join(str(u) for u, _ in msgs).encode()]
        if comando == "FETCH":
            pedidos = {int(x) for x in str(args[0]).split(",") if x}
            resp = []
            for uid, crudo in msgs:
                if uid in pedidos:
                    resp.append((f"{uid} (UID {uid} RFC822.SIZE {len(crudo)} BODY[] {{0}}".encode(), crudo))
                    resp.append(b")")
            return "OK", resp
        return "NO", [b"comando no soportado en el doble"]

    def logout(self):
        return "OK", [b"bye"]


def _buzones_base():
    return {"INBOX": {"sep": ".", "uidvalidity": 111, "msgs": [(u, c) for u, c in MSGS_INBOX]}}


def _conectar_falso(buzones):
    return mock.patch.object(captura, "conectar", return_value=(FakeIMAP(buzones), CASILLA))


class Bajar(unittest.TestCase):
    def setUp(self):
        instalar(self)

    def _bajar(self, out, lote, estado=None, buzones=None):
        args = argparse.Namespace(casilla=CASILLA, lote=lote, out=str(out), estado=str(estado) if estado else None)
        with _conectar_falso(buzones if buzones is not None else _buzones_base()), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = captura.cmd_bajar(args)
        self.assertIn(rc, (0, 1))
        return Path(out) / f"{lote}.tar", rc

    def test_prefijo_de_la_credencial_sale_del_proveedor(self):
        self.assertEqual(captura._pref_de("archivo@ejemplo.test"), "MAIL_ARCHIVO_EJ")
        self.assertEqual(captura._pref_de("archivo@otro.test"), "MAIL_ARCHIVO_OT")
        self.assertEqual(captura._pref_de("archivo@prueba.ejemplo.test"), "MAIL_ARCHIVO_PRUEBA")
        self.assertEqual(captura._pref_de("archivo+bea@sin.etiqueta.test"), "MAIL_ARCHIVO_BEA_SIN")

    def test_contrato_del_tar(self):
        with tempfile.TemporaryDirectory() as d:
            ruta, rc = self._bajar(d, "20260927 captura prueba")
            self.assertEqual(rc, 0)
            with tarfile.open(ruta) as tf:
                nombres = tf.getnames()
                for f in ("lote.json", "censo_fuente.json", "mensajes.jsonl", "herramienta.log"):
                    self.assertIn(f, nombres)
                self.assertEqual(len([n for n in nombres if n.startswith("eml/")]), 4)
                self.assertEqual(nombres, sorted(nombres), "miembros del tar en orden alfabético (CONTRATO §5.2)")
                lote = json.loads(tf.extractfile("lote.json").read())
                self.assertEqual((lote["fuente"], lote["origen"], lote["sha256_origen"]), ("captura", CASILLA, None))
                self.assertEqual((lote["n_eml"], lote["n_errores"]), (4, 0))
                self.assertEqual(lote["opciones"], {"casilla": CASILLA, "host": "imap.ejemplo.test", "n_folders": 1})
                self.assertEqual(json.loads(tf.extractfile("censo_fuente.json").read()),
                                 [{"carpeta": "INBOX", "n_eml": 4}])
                filas = [json.loads(x) for x in tf.extractfile("mensajes.jsonl").read().decode("utf-8").splitlines()]
                self.assertEqual(len(filas), 4)
                self.assertEqual(len([f for f in filas if f["message_id"]]), 3)
                for f in filas:
                    self.assertEqual(set(f), {"archivo", "carpeta", "bytes", "sha256", "message_id", "fecha"})
                    crudo = tf.extractfile(f["archivo"]).read()
                    self.assertEqual((f["bytes"], f["sha256"]), (len(crudo), hashlib.sha256(crudo).hexdigest()))

    def test_estado_incremental(self):
        with tempfile.TemporaryDirectory() as d:
            out, estado = Path(d), Path(d) / "estado.json"
            self._bajar(out, "lote-1", estado=estado)
            e = json.loads(estado.read_text(encoding="utf-8"))
            self.assertEqual(e["casilla"], CASILLA)
            self.assertEqual(sorted(e["carpetas"]["INBOX"]["uids"]), [101, 102, 103, 104])
            ruta2, rc2 = self._bajar(out, "lote-2", estado=estado)          # nada nuevo: tar vacío pero válido
            self.assertEqual(rc2, 0)
            with tarfile.open(ruta2) as tf:
                self.assertEqual(json.loads(tf.extractfile("lote.json").read())["n_eml"], 0)
            buzones = _buzones_base()
            buzones["INBOX"]["msgs"].append((105, _msg(message_id="m5@prueba")))
            ruta3, _ = self._bajar(out, "lote-3", estado=estado, buzones=buzones)     # solo se baja el nuevo
            with tarfile.open(ruta3) as tf:
                filas = [json.loads(x) for x in tf.extractfile("mensajes.jsonl").read().decode("utf-8").splitlines()]
                self.assertEqual([f["archivo"] for f in filas], ["eml/INBOX/00001.eml"])
            self.assertEqual(sorted(json.loads(estado.read_text(encoding="utf-8"))["carpetas"]["INBOX"]["uids"]),
                             [101, 102, 103, 104, 105])

    def test_uidvalidity_distinta_recaptura_la_carpeta(self):
        with tempfile.TemporaryDirectory() as d:
            out, estado = Path(d), Path(d) / "estado.json"
            self._bajar(out, "lote-1", estado=estado)
            buzones = _buzones_base()
            buzones["INBOX"]["uidvalidity"] = 222
            ruta2, _ = self._bajar(out, "lote-2", estado=estado, buzones=buzones)
            with tarfile.open(ruta2) as tf:
                self.assertEqual(json.loads(tf.extractfile("lote.json").read())["n_eml"], 4)
                self.assertIn(b"UIDVALIDITY cambio", tf.extractfile("herramienta.log").read())
            self.assertEqual(json.loads(estado.read_text(encoding="utf-8"))["carpetas"]["INBOX"]["uidvalidity"], 222)

    def test_no_pisa_un_lote_ni_acepta_el_estado_de_otra_casilla(self):
        with tempfile.TemporaryDirectory() as d:
            self._bajar(d, "mismo-lote")
            with self.assertRaises(SystemExit):
                self._bajar(d, "mismo-lote")
            estado = Path(d) / "otro.json"
            estado.write_text(json.dumps({"casilla": "otra@prueba.ejemplo.test", "carpetas": {}}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                self._bajar(d, "lote-x", estado=estado)
            with self.assertRaises(SystemExit):
                self._bajar(d, "a/b")

    def test_determinismo(self):
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            r1, _ = self._bajar(d1, "det-1")
            r2, _ = self._bajar(d2, "det-2")
            with tarfile.open(r1) as t1, tarfile.open(r2) as t2:
                self.assertEqual(t1.getnames(), t2.getnames())
                for n in t1.getnames():
                    if n != "lote.json":      # `lote.json` trae el nombre del lote y `generado`
                        self.assertEqual(t1.extractfile(n).read(), t2.extractfile(n).read(), n)

    def test_listar_no_baja_cuerpos(self):
        buf = io.StringIO()
        with _conectar_falso(_buzones_base()), contextlib.redirect_stdout(buf):
            rc = captura.cmd_listar(argparse.Namespace(casilla=CASILLA, n=50))
        salida = buf.getvalue()
        self.assertEqual(rc, 0)
        for esperado in ("archivo+bea@prueba.ejemplo.test", "mid:NO", "spam:X-Spam-Flag", "4 mensaje(s)"):
            self.assertIn(esperado, salida)
        self.assertNotIn("cuerpo", salida)

    def test_las_cabeceras_de_antispam_son_las_del_proveedor(self):
        self.assertEqual(captura.CAMPOS_SPAM[0], "X-Spam-Flag")
        self.assertIn("X-RSPAMD-SCORE", captura.CAMPOS_HEADER)
        self.assertIn("CAMPOS_SPAM", dir(captura))


class Credenciales(unittest.TestCase):
    def setUp(self):
        instalar(self)

    def test_conecta_con_el_gestor_de_secretos_y_el_host_del_proveedor(self):
        secretos.registrar({"MAIL_ARCHIVO_EJ_USER": " archivo@ejemplo.test ", "MAIL_ARCHIVO_EJ_PASS": "clave"}.get)
        imap = mock.MagicMock()
        with mock.patch.object(captura.imaplib, "IMAP4_SSL", return_value=imap) as conexion:
            M, user = captura.conectar("archivo@ejemplo.test")
        conexion.assert_called_once_with("imap.ejemplo.test", 993)
        imap.socket.return_value.settimeout.assert_called_once_with(90)
        imap.login.assert_called_once_with("archivo@ejemplo.test", "clave")
        self.assertEqual((M, user), (imap, "archivo@ejemplo.test"))

    def test_otro_host_y_otro_prefijo(self):
        secretos.registrar({"OTRO_USER": "x", "OTRO_PASS": "y"}.get)
        with mock.patch.object(captura.imaplib, "IMAP4_SSL", return_value=mock.MagicMock()) as conexion:
            captura.conectar("archivo@ejemplo.test", "imap2.ejemplo.test", "OTRO")
        conexion.assert_called_once_with("imap2.ejemplo.test", 993)

    def test_sin_credenciales_sale_con_el_texto_de_la_instalacion(self):
        secretos.registrar({}.get)
        with self.assertRaises(SystemExit) as cm:
            captura.conectar("archivo@ejemplo.test")
        self.assertEqual(cm.exception.code, "[MAIL_ARCHIVO_EJ] sin credenciales de archivo@ejemplo.test en el gestor "
                                            "de secretos")
        instalar(self, textos_casa={"captura.sin_credenciales": "falta {prefijo} para {casilla}"})
        secretos.registrar({}.get)
        with self.assertRaises(SystemExit) as cm:
            captura.conectar("archivo@ejemplo.test")
        self.assertEqual(cm.exception.code, "falta MAIL_ARCHIVO_EJ para archivo@ejemplo.test")


class SinIMAP(unittest.TestCase):
    """Con un proveedor sin la capacidad `imap`, cada verbo sale con `NoAplica` (código 3) antes de tocar nada."""

    def setUp(self):
        instalar(self, proveedores={"captura": "ninguno"})

    def test_cada_verbo_levanta_noaplica(self):
        for argv in (["listar", "--casilla", CASILLA], ["rebotes", "--casilla", CASILLA, "--desde", "2026-01-01"],
                     ["bajar", "--casilla", CASILLA, "--lote", "L", "--out", "x"],
                     ["purgar", "--casilla", CASILLA, "--bitacora", "b", "--store", "s"]):
            with self.subTest(argv[0]), mock.patch.object(sys, "argv", ["captura.py"] + argv):
                with self.assertRaises(NoAplica) as cm:
                    captura.main()
                self.assertEqual(cm.exception.que, "imap")

    def test_el_verbo_del_motor_sale_con_el_codigo_3(self):
        salida, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(error):
            codigo = principal.main(["captura", "listar", "--casilla", CASILLA])
        self.assertEqual(codigo, 3)
        self.assertIn("«imap»", error.getvalue())

    def test_la_ayuda_no_necesita_imap(self):
        with mock.patch.object(sys, "argv", ["captura.py", "--help"]), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                captura.main()
        self.assertEqual(cm.exception.code, 0)


class IMAPConBorrado:
    """Doble de IMAP con lo que usa `purgar`: list, status, select, uid FETCH, STORE, EXPUNGE y SEARCH UID, y las
    capacidades del saludo y las de después del login."""

    def __init__(self, msgs, uidplus=True):
        self.msgs = dict(msgs)
        # como Dovecot: el saludo (lo que imaplib deja en `capabilities`) no trae UIDPLUS; lo anuncia el CAPABILITY ya
        # autenticado
        self.capabilities = ("IMAP4REV1", "AUTH=PLAIN")
        self._post_login = "IMAP4rev1 IDLE MOVE" + (" UIDPLUS" if uidplus else "")
        self.borrados, self.marcados, self.readonly = [], set(), True
        self.fetch_cuerpos = 0
        self.expunges = 0

    def capability(self):
        return "OK", [self._post_login.encode()]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "." "INBOX"']

    def status(self, nombre, items):
        return "OK", [b'"INBOX" (UIDVALIDITY 7)']

    def select(self, nombre, readonly=True):
        self.readonly = readonly
        return "OK", [str(len(self.msgs)).encode()]

    def uid(self, comando, *args):
        comando = comando.upper()
        if comando == "FETCH":
            if args[0] == "1:*":
                return "OK", [f"{i} (UID {u} RFC822.SIZE {len(b)})".encode()
                              for i, (u, b) in enumerate(sorted(self.msgs.items()), 1)]
            u = int(args[0])
            self.fetch_cuerpos += 1
            return "OK", [(f"1 (UID {u} BODY[] {{{len(self.msgs[u])}}}".encode(), self.msgs[u]), b")"]
        if comando == "STORE":
            assert not self.readonly, "STORE con la carpeta en solo lectura"
            self.marcados |= {int(x) for x in args[0].split(",")}
            return "OK", []
        if comando == "EXPUNGE":
            uids = {int(x) for x in args[0].split(",")}
            assert uids <= self.marcados
            for u in uids:
                del self.msgs[u]
                self.borrados.append(u)
            self.expunges += 1
            return "OK", []
        if comando == "SEARCH" and args[0] == "UID":
            pedidos = {int(x) for x in args[1].split(",")}
            return "OK", [" ".join(str(u) for u in sorted(pedidos & set(self.msgs))).encode()]
        return "NO", []

    def logout(self):
        return "OK", []


class Purgar(unittest.TestCase):
    def setUp(self):
        instalar(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.store = d / "store"
        for sub in ("store/colectivo", "store/reservado", "_indice", "_vistas", "_cuarentena", "_log"):
            (self.store / sub).mkdir(parents=True)
        self.bita = d / "ingesta.sqlite"
        self.ahora = datetime.datetime(2026, 10, 20, 7, 0, tzinfo=datetime.timezone.utc)
        hace8, hace1 = "2026-10-12T07:00:00+00:00", "2026-10-19T07:00:00+00:00"
        self.msgs = {101: b"ok guardado", 102: b"ok cuarentena", 103: b"alterado en el store", 104: b"reciente",
                     105: b"ajeno que no es de la bitacora"}
        registro = {}
        con = bitacora.abrir(self.bita)
        defs = [(101, "guardado", hace8, True), (102, "cuarentena", hace8, True), (103, "guardado", hace8, False),
                (104, "guardado", hace1, True)]
        meta = [{"archivo": f"eml/INBOX/{u}.eml", "carpeta": "INBOX", "bytes": len(self.msgs[u]),
                 "sha256": hashlib.sha256(self.msgs[u]).hexdigest(), "message_id": f"<{u}@x.test>"} for u, *_ in defs]
        bitacora.registrar_lote(con, lote="L1", casilla=CASILLA, tar="L1.tar", generado=hace8, mensajes_meta=meta,
                                ahora=hace8)
        for (u, destino, cuando, sano), m in zip(defs, meta):
            clave = f"{u:064x}"
            datos = self.msgs[u]
            if destino == "cuarentena":
                ruta = self.store / "_cuarentena" / "L1" / f"{clave}.eml"
            else:
                b1 = modelo.bucket_id("colectivo", [])
                rel = ingerir._ruta_relativa("colectivo", b1, clave)
                registro[clave] = {"area": "colectivo", "bucket": b1, "archivo": rel, "identidades": [], "fuentes": []}
                ruta = store_fs.en_raiz(self.store, rel)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(datos)
            sha_store = hashlib.sha256(datos).hexdigest()
            if not sano:
                ruta.write_bytes(datos + b" tocado")
            fila = {"lote": "L1", "archivo": m["archivo"], "destino": destino, "regla": None, "clave": clave,
                    "sha256_store": sha_store, "meta": "completo"}
            bitacora.cerrar_mensajes(con, [fila], cuando)
        ingerir.registro_escribir(self.store / "_log" / "registro.sqlite", registro)
        con.close()

    def _purgar(self, imap, aplicar, dias=7):
        a = argparse.Namespace(casilla=CASILLA, bitacora=str(self.bita), store=str(self.store), dias=dias,
                               aplicar=aplicar, permitir_store_local=True, ahora=self.ahora)
        with mock.patch.object(captura, "conectar", return_value=(imap, CASILLA)), \
                contextlib.redirect_stdout(io.StringIO()):
            return captura.cmd_purgar(a)

    def test_ensayo_no_borra(self):
        imap = IMAPConBorrado(self.msgs)
        self.assertEqual(self._purgar(imap, False), 0)
        self.assertEqual(imap.borrados, [])

    def test_aplicar_borra_solo_lo_verificado(self):
        imap = IMAPConBorrado(self.msgs)
        self.assertEqual(self._purgar(imap, True), 0)
        self.assertEqual(sorted(imap.borrados), [101, 102])
        self.assertEqual(sorted(imap.msgs), [103, 104, 105], "alterado, reciente y ajeno quedan en la casilla")
        con = bitacora.abrir(self.bita)
        purgados = sorted(r["archivo"] for r in con.execute("SELECT archivo FROM mensajes WHERE purgado IS NOT NULL"))
        con.close()
        self.assertEqual(purgados, ["eml/INBOX/101.eml", "eml/INBOX/102.eml"])
        imap2 = IMAPConBorrado(imap.msgs)
        self._purgar(imap2, True)
        self.assertEqual(imap2.borrados, [], "lo purgado no se vuelve a buscar")

    def test_sin_uidplus_no_borra_nada(self):
        imap = IMAPConBorrado(self.msgs, uidplus=False)
        with self.assertRaises(SystemExit):
            self._purgar(imap, True)
        self.assertEqual((imap.borrados, imap.marcados), ([], set()))
        self.assertEqual(imap.fetch_cuerpos, 0, "sin UIDPLUS rehúsa antes de bajar cuerpos")

    def test_uidplus_anunciado_recien_tras_login(self):
        # el saludo no trae UIDPLUS y la purga rehusaba; vale el CAPABILITY autenticado
        imap = IMAPConBorrado(self.msgs)
        self.assertNotIn("UIDPLUS", imap.capabilities)
        self.assertEqual(self._purgar(imap, True), 0)
        self.assertEqual(sorted(imap.borrados), [101, 102])

    def test_borra_en_tandas(self):
        imap = IMAPConBorrado(self.msgs)
        with mock.patch.object(captura, "TANDA_PURGA", 1):
            self.assertEqual(self._purgar(imap, True), 0)
        self.assertEqual((sorted(imap.borrados), imap.expunges), ([101, 102], 2))

    def test_los_dias_salen_de_la_configuracion(self):
        self.assertEqual(captura.DIAS_PURGA, 7)
        instalar(self, captura={"dias_purga": 3})
        self.assertEqual(captura.DIAS_PURGA, 3)

    def test_una_raiz_que_no_vale_rehusa(self):
        a = argparse.Namespace(casilla=CASILLA, bitacora=str(self.bita), store=str(self.store), dias=7, aplicar=True,
                               permitir_store_local=False, ahora=self.ahora)
        with self.assertRaises(SystemExit) as cm:
            with mock.patch.object(store_fs, "validar_raiz", return_value="no es el share"):
                captura.cmd_purgar(a)
        self.assertEqual(cm.exception.code, "purgar: --store no es el share")


class Ayuda(unittest.TestCase):
    def test_la_ayuda_trae_el_texto_generico(self):
        instalar(self)
        for argv, esperado in ((["--help"], "captura viva"), (["listar", "--help"], "direccion de la casilla"),
                               (["purgar", "--help"], "nucleo/bitacora.py")):
            salida = io.StringIO()
            with mock.patch.object(sys, "argv", ["captura.py"] + argv), contextlib.redirect_stdout(salida):
                with self.assertRaises(SystemExit):
                    captura.main()
            self.assertIn(esperado.lower(), " ".join(salida.getvalue().lower().split()))


if __name__ == "__main__":
    unittest.main()
