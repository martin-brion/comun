"""Plugin `pst` (`archivo.plugins.pst`): `parsear` (de un `.pst` a un `<lote>.tar`) y `rtf_cuerpo` (el cuerpo que
`readpst` solo da como RTF).

Sin `readpst`: se arma un árbol de `.eml` como el que deja `readpst -e` (molde de `write_normal_email`, 0.6.76) y se
ejercitan las funciones puras. Todo inventado (`.test`). Las pruebas del final cubren el proveedor de `fuente/1`, el
archivo suelto de la imagen (`Dockerfile`) y que `reemplazar` use este mismo `rtf_cuerpo`."""
import base64
import contextlib
import email
import email.policy
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from archivo import extensiones, puntos, reemplazar  # noqa: E402
from archivo.plugins.pst import parsear, rtf_cuerpo  # noqa: E402

PST = pathlib.Path(parsear.__file__).resolve().parent

# ----------------------------------------------------------------------------------------------- rtf_cuerpo
RTF_HTML = (rb"{\rtf1\ansi\ansicpg1252\fromhtml1 \deff0{\fonttbl{\f0\fswiss\fcharset0 Arial;}"
            rb"{\f1\fnil\fcharset204 Courier;}}{\colortbl\red0\green0\blue255;}\uc1"
            rb"{\*\htmltag19 <html>}{\*\htmltag34 <head>}{\*\htmltag41 </head>}{\*\htmltag50 <body>}"
            rb"\htmlrtf \lang1034 \htmlrtf0 {\*\htmltag64 <p>}\htmlrtf {\htmlrtf0 Hola \'e1rbol \u8212\'97 caf\'e9"
            rb"{\*\htmltag84 &nbsp;}\htmlrtf\par\htmlrtf0}{\*\htmltag72 </p>}"
            rb"{\listtext\pard\plain \'b7\tab}{\*\htmltag64 <li>}\htmlrtf {\htmlrtf0 uno}\htmlrtf0 {\*\htmltag72 </li>}"
            rb'{\*\mhtmltag84 <img src="cid:x">}{\*\htmltag84 <img src="y.png">}'
            rb"{\f1 \'c4\'e0}{\*\htmltag58 </body>}{\*\htmltag27 </html>}}")
HTML_ESPERADO = ("<html><head></head><body><p>Hola árbol — café&nbsp;</p><li>uno</li><img src=\"y.png\">Да"
                 "</body></html>")
RTF_TEXTO = rb"{\rtf1\ansi\ansicpg1252\fromtext \deff0{\fonttbl{\f0 Arial;}}Linea uno\par Linea \'f1and\'fa\par}"
RTF_NATIVO = (rb"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\fswiss Arial;}}{\colortbl;\red1\green2\blue3;}"
              rb"{\*\generator Riched20;}\pard Primer p\'e1rrafo\par {\pntext\'b7\tab}Vi\u241?eta\par"
              rb"{\pict\pngblip 89504e47}fin\par}")


def _b64(datos):
    b = base64.b64encode(datos)
    return b"\n".join(b[i:i + 76] for i in range(0, len(b), 76)) + b"\n"


def _adjunto(nombre, tipo, datos):
    return (b"Content-Type: " + tipo + b"\nContent-Transfer-Encoding: base64\nContent-Disposition: attachment; \n"
            b"        filename*=utf-8''" + nombre + b";\n        filename=\"" + nombre + b"\"\n\n" + _b64(datos) + b"\n")


def readpst(n, plano=None, html=None, rtf=None, adjuntos=(), embebidos=(), embebido=False, calendario=False):
    """.eml como lo escribe write_normal_email (modo -e; un mensaje adjunto va con '>From ' y modo normal)."""
    B = b"--boundary-LibPST-iamunique-%d_-_-" % n
    out = b'>From "a@ejemplo.test" Thu Jan  1 00:00:00 1970\n' if embebido else b""
    out += (b"From: a@ejemplo.test\nTo: b@ejemplo.test\nSubject: prueba %d\nMessage-Id: <m%d@ejemplo.test>\n" % (n, n)
            + b"MIME-Version: 1.0\nContent-Type: multipart/mixed;\n\tboundary=\"" + B + b"\"\n\n")
    alt = b"alt-" + B if (plano and html) else B
    if plano and html:
        out += b"\n--" + B + b"\nContent-Type: multipart/alternative;\n\tboundary=\"" + alt + b"\"\n"
    if plano:
        out += b"\n--" + alt + b"\nContent-Type: text/plain; charset=\"utf-8\"\n\n" + plano
    if html:
        out += b"\n--" + alt + b"\nContent-Type: text/html; charset=\"utf-8\"\n\n" + html
    if plano and html:
        out += b"\n--" + alt + b"--\n"
    if rtf is not None:
        out += b"\n--" + B + b"\n" + rtf_cuerpo.ENCABEZADO_RTF + _b64(rtf) + b"\n"
    if calendario:
        out += b"\n--" + B + b"\nContent-Type: text/calendar; method=\"REQUEST\"; charset=\"utf-8\"\n\nBEGIN:VCALENDAR\n"
    for nombre, tipo, datos in adjuntos:
        out += b"\n--" + B + b"\n" + _adjunto(nombre, tipo, datos)
    for e in embebidos:
        out += b"\n--" + B + b"\nContent-Type: message/rfc822\n\n" + e
    return out + b"\n--" + B + b"--\n\n"


PDF = (b"x.pdf", b"application/pdf", b"%PDF-1.4 prueba")


def _cuerpos(datos):
    """[(tipo, texto, marca)] de las partes de cuerpo del nivel principal (sin bajar a message/rfc822)."""
    msg = email.message_from_bytes(datos, policy=email.policy.compat32)
    out = []
    pila = [msg]
    while pila:
        p = pila.pop(0)
        if p.get_content_type() == "message/rfc822":
            continue
        if p.is_multipart():
            pila[0:0] = p.get_payload()
            continue
        if p.get_content_type() in ("text/plain", "text/html") and not p.get_filename():
            out.append((p.get_content_type(), p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8"),
                        p.get(rtf_cuerpo.MARCA.decode())))
    return out


class TestDesencapsular(unittest.TestCase):
    def test_html_encapsulado(self):
        modo, html = rtf_cuerpo.desencapsular(RTF_HTML)
        self.assertEqual(modo, "html")
        self.assertEqual(html, HTML_ESPERADO)

    def test_texto_encapsulado(self):
        self.assertEqual(rtf_cuerpo.desencapsular(RTF_TEXTO), ("texto", "Linea uno\nLinea ñandú\n"))

    def test_rtf_nativo_texto_visible(self):
        modo, texto = rtf_cuerpo.desencapsular(RTF_NATIVO)
        self.assertEqual(modo, "rtf")
        self.assertEqual(texto, "Primer párrafo\n·\tViñeta\nfin\n")

    def test_par_sustituto_y_uc0(self):
        rtf = rb"{\rtf1\ansi\fromtext \uc0\u-10179\u-8704 ok\uc1\u233?}"
        self.assertEqual(rtf_cuerpo.desencapsular(rtf), ("texto", "\U0001F600ok\u00e9"))

    def test_bin_se_saltea(self):
        rtf = rb"{\rtf1\ansi\fromtext a{\*\objdata \bin3 }}\}b}"
        self.assertEqual(rtf_cuerpo.desencapsular(rtf)[1], "ab")

    def test_no_rtf(self):
        with self.assertRaises(ValueError):
            rtf_cuerpo.desencapsular(b"hola")


class TestProcesarEml(unittest.TestCase):
    def test_con_cuerpo_queda_igual_que_con_b(self):
        for plano, html in ((b"hola\n", None), (None, b"<p>hola</p>\n"), (b"hola\n", b"<p>hola</p>\n")):
            con_rtf = readpst(7, plano=plano, html=html, rtf=RTF_HTML, adjuntos=[PDF])
            sin_rtf = readpst(7, plano=plano, html=html, adjuntos=[PDF])
            nuevo, c = rtf_cuerpo.procesar_eml(con_rtf)
            self.assertEqual(nuevo, sin_rtf)
            self.assertEqual(c, {"rtf_descartado": 1})

    def test_sin_rtf_devuelve_los_mismos_bytes(self):
        datos = readpst(3, plano=b"x\n", adjuntos=[PDF])
        nuevo, c = rtf_cuerpo.procesar_eml(datos)
        self.assertIs(nuevo, datos)
        self.assertEqual(c, {})

    def test_sin_cuerpo_html_recuperado(self):
        datos = readpst(9, rtf=RTF_HTML, adjuntos=[PDF])
        nuevo, c = rtf_cuerpo.procesar_eml(datos)
        self.assertEqual(c, {"cuerpo_rtf_html": 1})
        self.assertEqual(_cuerpos(nuevo), [("text/html", HTML_ESPERADO, "rtf-html")])
        self.assertNotIn(b"rtf-body.rtf", nuevo)
        msg = email.message_from_bytes(nuevo, policy=email.policy.compat32)
        self.assertEqual([p.get_filename() for p in msg.walk() if p.get_filename()], ["x.pdf"])
        # sin lo derivado = lo que habria dado -b (misma cantidad de partes, mismos bytes)
        self.assertEqual(rtf_cuerpo.sin_derivados(nuevo), readpst(9, adjuntos=[PDF]))

    def test_cuerpo_va_primero_aunque_haya_calendario(self):
        nuevo, _ = rtf_cuerpo.procesar_eml(readpst(4, rtf=RTF_HTML, calendario=True))
        msg = email.message_from_bytes(nuevo, policy=email.policy.compat32)
        self.assertEqual([p.get_content_type() for p in msg.get_payload()], ["text/html", "text/calendar"])

    def test_sin_cuerpo_texto_y_nativo(self):
        nuevo, c = rtf_cuerpo.procesar_eml(readpst(5, rtf=RTF_TEXTO))
        self.assertEqual(c, {"cuerpo_rtf_texto": 1})
        self.assertEqual(_cuerpos(nuevo), [("text/plain", "Linea uno\nLinea ñandú\n", "rtf-texto")])
        nuevo, c = rtf_cuerpo.procesar_eml(readpst(6, rtf=RTF_NATIVO))
        self.assertEqual(c, {"cuerpo_rtf_plano": 1})
        self.assertEqual(_cuerpos(nuevo)[0][2], "rtf-plano")
        msg = email.message_from_bytes(nuevo, policy=email.policy.compat32)
        [rtf] = [p for p in msg.walk() if p.get_filename() == "rtf-body.rtf"]
        self.assertEqual(rtf.get(rtf_cuerpo.MARCA.decode()), "rtf-conservado")
        self.assertEqual(rtf.get_payload(decode=True), RTF_NATIVO)
        self.assertEqual(rtf_cuerpo.sin_derivados(nuevo), readpst(6))

    def test_rtf_ilegible_se_conserva(self):
        nuevo, c = rtf_cuerpo.procesar_eml(readpst(8, rtf=b"esto no es rtf"))
        self.assertEqual(c, {"rtf_sin_convertir": 1})
        msg = email.message_from_bytes(nuevo, policy=email.policy.compat32)
        [rtf] = [p for p in msg.walk() if p.get_filename() == "rtf-body.rtf"]
        self.assertEqual(rtf.get_payload(decode=True), b"esto no es rtf")
        self.assertEqual(rtf_cuerpo.sin_derivados(nuevo), readpst(8))

    def test_mensaje_adjunto_sin_cuerpo(self):
        interno_con = readpst(21, rtf=RTF_HTML, adjuntos=[PDF], embebido=True)
        interno_sin = readpst(21, adjuntos=[PDF], embebido=True)
        datos = readpst(20, plano=b"reenvio\n", rtf=RTF_TEXTO, embebidos=[interno_con])
        nuevo, c = rtf_cuerpo.procesar_eml(datos)
        self.assertEqual(c, {"rtf_descartado": 1, "cuerpo_rtf_html": 1})
        self.assertNotIn(b"rtf-body.rtf", nuevo)
        # el mensaje adjunto (sin la linea '>From ') trae ahora su text/html
        i = nuevo.index(b"Content-Type: message/rfc822\n\n") + len(b"Content-Type: message/rfc822\n\n")
        interno = nuevo[i:].split(b"\n", 1)[1]
        self.assertEqual(_cuerpos(interno), [("text/html", HTML_ESPERADO, "rtf-html")])
        self.assertEqual(rtf_cuerpo.sin_derivados(nuevo), readpst(20, plano=b"reenvio\n", embebidos=[interno_sin]))

    def test_idempotente(self):
        nuevo, _ = rtf_cuerpo.procesar_eml(readpst(9, rtf=RTF_HTML, embebidos=[readpst(10, rtf=RTF_HTML, embebido=True)]))
        otra, c = rtf_cuerpo.procesar_eml(nuevo)
        self.assertEqual(otra, nuevo)
        self.assertEqual(c, {})

    def test_estructura_ajena_no_se_toca(self):
        datos = b"From: a@b\nSubject: x\n\nadjunto rtf-body.rtf mencionado en texto plano\n"
        nuevo, c = rtf_cuerpo.procesar_eml(datos)
        self.assertEqual(nuevo, datos)
        self.assertEqual(c, {"anomalias": 1})

    def test_truncado_no_se_toca(self):
        datos = readpst(11, rtf=RTF_HTML)
        cortado = datos[:datos.rindex(b"\n--")]
        nuevo, c = rtf_cuerpo.procesar_eml(cortado)
        self.assertEqual(nuevo, cortado)
        self.assertEqual(c, {"anomalias": 1})


# ------------------------------------------------------------------------------------------------ parsear
def _eml(message_id=None, date="Mon, 1 Sep 2025 10:00:00 -0300", asunto="prueba"):
    """.eml minimo (headers + cuerpo de prueba, SIN contenido real). message_id=None omite el
    header entero (para probar el caso "sin Message-ID" del pedido)."""
    lineas = []
    if message_id:
        lineas.append(f"Message-ID: {message_id}")
    lineas.append(f"Date: {date}")
    lineas.append("From: alguien@ejemplo.test")
    lineas.append("To: otro@ejemplo.test")
    lineas.append(f"Subject: {asunto}")
    lineas.append("")
    lineas.append("cuerpo de prueba, no es contenido real.")
    return ("\r\n".join(lineas)).encode("utf-8")


RAIZ = "Top of Personal Folders"          # carpeta raiz del store que crea readpst -e
CARPETA_VACIA = "Configuración"           # sin mensajes: tiene que aparecer igual en el censo, en 0

# (carpeta normalizada esperada, nombre de archivo, bytes del .eml) -- arbol sintetico completo.
# Cubre: carpetas con acentos y anidadas, un mail sin Message-ID y uno con header Date roto.
ARBOL = [
    ("Bandeja de entrada", "1.eml", _eml(message_id="<a1@ejemplo.test>")),
    ("Bandeja de entrada", "2.eml", _eml(message_id=None)),                            # sin Message-ID
    ("Bandeja de entrada/01 Clientes/Peña Hnos", "1.eml",
     _eml(message_id="<a3@ejemplo.test>", date="no-es-una-fecha-valida")),           # Date roto
    ("Elementos eliminados", "1.eml", _eml(message_id="<a4@ejemplo.test>")),
]


def _armar_arbol(base):
    """Crea bajo `base` el arbol que dejaria `readpst -e -o base <pst>`: base/<RAIZ>/<carpeta>/<n>.eml
    + una carpeta vacia. Devuelve la ruta de la raiz del store (base/RAIZ)."""
    raiz = pathlib.Path(base) / RAIZ
    for carpeta, nombre, datos in ARBOL:
        d = raiz / carpeta
        d.mkdir(parents=True, exist_ok=True)
        (d / nombre).write_bytes(datos)
    (raiz / CARPETA_VACIA).mkdir(parents=True, exist_ok=True)
    return raiz


class BaseArbolSintetico(unittest.TestCase):
    """Arma un workdir nuevo (con cleanup registrado) y corre escanear_arbol una vez en setUp."""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="test_parsear_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.workdir = pathlib.Path(tmp)
        _armar_arbol(self.workdir)
        self.mensajes, self.errores, self.carpetas = parsear.escanear_arbol(self.workdir)


class TestNormalizarCarpeta(unittest.TestCase):
    def test_saca_la_raiz_y_usa_barra(self):
        self.assertEqual(
            parsear.normalizar_carpeta(pathlib.PurePath("RAIZ", "Bandeja de entrada", "Clientes")),
            "Bandeja de entrada/Clientes",
        )

    def test_raiz_sola_da_vacio(self):
        self.assertEqual(parsear.normalizar_carpeta(pathlib.PurePath("RAIZ")), "")


class TestEscanearArbol(BaseArbolSintetico):
    def test_cuenta_mensajes_sin_errores(self):
        self.assertEqual(len(self.mensajes), len(ARBOL))
        self.assertEqual(self.errores, 0)

    def test_incluye_la_carpeta_vacia(self):
        # ademas de las carpetas CON mensajes y la vacia, tiene que aparecer la intermedia
        # "Bandeja de entrada/01 Clientes" -- no tiene mensajes propios (solo la subcarpeta "Peña
        # Hnos"), pero es una carpeta real del store y readpst le crea directorio igual.
        esperadas = {c for c, _, _ in ARBOL} | {CARPETA_VACIA, "Bandeja de entrada/01 Clientes"}
        self.assertEqual(self.carpetas, esperadas)

    def test_rutas_normalizadas_sin_raiz_y_siempre_con_barra(self):
        # la raiz del store no aparece en ninguna carpeta; separador SIEMPRE '/', incluso corriendo
        # en Windows (donde os.walk entrega rutas con '\\').
        for m in self.mensajes:
            self.assertNotIn(RAIZ, m["carpeta"])
            self.assertNotIn("\\", m["carpeta"])

    def test_carpeta_con_acentos_y_anidada(self):
        con_ada = [m["carpeta"] for m in self.mensajes if "Peña" in m["carpeta"]]
        self.assertEqual(con_ada, ["Bandeja de entrada/01 Clientes/Peña Hnos"])

    def test_message_id_ausente_es_null(self):
        [m] = [m for m in self.mensajes if m["archivo"] == "eml/Bandeja de entrada/2.eml"]
        self.assertIsNone(m["message_id"])

    def test_message_id_presente_es_el_header_crudo(self):
        [m] = [m for m in self.mensajes if m["archivo"] == "eml/Bandeja de entrada/1.eml"]
        self.assertEqual(m["message_id"], "<a1@ejemplo.test>")

    def test_date_roto_se_preserva_crudo_sin_crashear(self):
        [m] = [m for m in self.mensajes if "Peña Hnos" in m["carpeta"]]
        self.assertEqual(m["fecha"], "no-es-una-fecha-valida")

    def test_bytes_y_sha256_correctos(self):
        by_key = {(m["carpeta"], m["archivo"].rsplit("/", 1)[-1]): m for m in self.mensajes}
        for carpeta, nombre, datos in ARBOL:
            m = by_key[(carpeta, nombre)]
            self.assertEqual(m["bytes"], len(datos))
            self.assertEqual(m["sha256"], hashlib.sha256(datos).hexdigest())

    def test_orden_alfabetico_estable_por_carpeta_y_numero(self):
        claves = [(m["carpeta"], m["archivo"]) for m in self.mensajes]
        self.assertEqual(claves, sorted(claves))


class TestConstruirCenso(BaseArbolSintetico):
    def test_incluye_carpeta_vacia_en_cero_y_cuenta_bien_las_demas(self):
        censo = parsear.construir_censo(self.mensajes, self.carpetas)
        por_carpeta = {c["carpeta"]: c["n_eml"] for c in censo}
        self.assertEqual(por_carpeta[CARPETA_VACIA], 0)
        self.assertEqual(por_carpeta["Bandeja de entrada"], 2)
        self.assertEqual(por_carpeta["Elementos eliminados"], 1)
        self.assertEqual(por_carpeta["Bandeja de entrada/01 Clientes/Peña Hnos"], 1)

    def test_censo_ordenado_alfabeticamente(self):
        censo = parsear.construir_censo(self.mensajes, self.carpetas)
        nombres = [c["carpeta"] for c in censo]
        self.assertEqual(nombres, sorted(nombres))


class TestDetectarCarpetasAlteradas(unittest.TestCase):
    def test_marca_solo_las_que_tienen_guion_bajo(self):
        carpetas = {"Bandeja de entrada", "Proyecto_2024", "Normal/Sub_carpeta", "Otra Normal"}
        self.assertEqual(
            parsear.detectar_carpetas_alteradas(carpetas),
            sorted(["Proyecto_2024", "Normal/Sub_carpeta"]),
        )

    def test_ninguna_alterada_da_lista_vacia(self):
        self.assertEqual(parsear.detectar_carpetas_alteradas({"Bandeja de entrada", "Enviados"}), [])


class TestEmpaquetarTarDeterministico(unittest.TestCase):
    """El mismo arbol, empaquetado dos veces (con el mismo lote.json), tiene que dar el MISMO
    sha256 de tar -- es la garantia que pide el enunciado para poder confiar en re-correr un lote."""

    def _correr_una_vez(self):
        tmp = tempfile.mkdtemp(prefix="test_parsear_tar_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        entrada = pathlib.Path(tmp) / "in"
        entrada.mkdir()
        _armar_arbol(entrada)
        mensajes, errores, carpetas = parsear.escanear_arbol(entrada)
        censo = parsear.construir_censo(mensajes, carpetas)
        alteradas = parsear.detectar_carpetas_alteradas(carpetas)
        lote_json = parsear.construir_lote_json(
            "20260101 correo prueba de test", "/in/prueba.pst", "0" * 64,
            ["-e", "-t", "e"], "readpst : 0.6.76", mensajes, errores, alteradas,
        )
        # "generado" es la hora actual: para que dos corridas den el MISMO sha256 de tar hay que
        # fijarlo aca (en una corrida real da igual que cambie de un lote a otro).
        lote_json["generado"] = "2026-01-01T00:00:00+00:00"
        ruta_tar = pathlib.Path(tmp) / "salida.tar"
        parsear.empaquetar_tar(ruta_tar, lote_json, censo, mensajes, b"sin errores\n")
        return ruta_tar, entrada

    def test_dos_corridas_mismo_sha256(self):
        tar_1, _ = self._correr_una_vez()
        tar_2, _ = self._correr_una_vez()
        sha_1 = hashlib.sha256(tar_1.read_bytes()).hexdigest()
        sha_2 = hashlib.sha256(tar_2.read_bytes()).hexdigest()
        self.assertEqual(sha_1, sha_2)

    def test_borra_los_eml_del_arbol_crudo_al_empaquetar(self):
        _, entrada = self._correr_una_vez()
        self.assertEqual(list(entrada.rglob("*.eml")), [])

    def test_orden_de_miembros_metadatos_primero(self):
        ruta_tar, _ = self._correr_una_vez()
        with tarfile.open(ruta_tar) as tar:
            nombres = tar.getnames()
        self.assertEqual(nombres[:4], ["lote.json", "censo_fuente.json", "mensajes.jsonl", "herramienta.log"])
        self.assertTrue(all(n.startswith("eml/") for n in nombres[4:]))
        self.assertEqual(len(nombres), 4 + len(ARBOL))

    def test_contenido_del_tar_es_el_esperado(self):
        ruta_tar, _ = self._correr_una_vez()
        with tarfile.open(ruta_tar) as tar:
            lote_json = json.loads(tar.extractfile("lote.json").read().decode("utf-8"))
            mensajes_jsonl = tar.extractfile("mensajes.jsonl").read().decode("utf-8")
            lineas = [json.loads(l) for l in mensajes_jsonl.splitlines()]
        self.assertEqual(lote_json["n_eml"], len(ARBOL))
        self.assertEqual(lote_json["n_errores"], 0)
        self.assertEqual(lote_json["fuente"], "pst")
        self.assertEqual(len(lineas), len(ARBOL))
        for linea in lineas:
            self.assertEqual(set(linea), {"archivo", "carpeta", "bytes", "sha256", "message_id", "fecha"})

    def test_miembros_son_deterministicos_mtime_uid_gid_modo(self):
        ruta_tar, _ = self._correr_una_vez()
        with tarfile.open(ruta_tar) as tar:
            for info in tar.getmembers():
                self.assertEqual(info.mtime, 0)
                self.assertEqual((info.uid, info.gid), (0, 0))
                self.assertEqual((info.uname, info.gname), ("", ""))
                self.assertEqual(info.mode, parsear.MODO_FIJO)


class TestCuerposRtfYSemilla(unittest.TestCase):
    """Paso 2b (procesar_cuerpos_rtf) sobre un arbol con el molde de readpst SIN -b, y la semilla de rand()."""

    def test_procesa_el_arbol_y_cuenta(self):
        tmp = tempfile.mkdtemp(prefix="test_parsear_rtf_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        d = pathlib.Path(tmp) / RAIZ / "Bandeja de entrada"
        d.mkdir(parents=True)
        con_cuerpo = readpst(1, plano=b"hola\n", rtf=RTF_HTML, adjuntos=[PDF])
        sin_cuerpo = readpst(2, rtf=RTF_HTML)
        sin_rtf = readpst(3, plano=b"x\n")
        for n, datos in ((1, con_cuerpo), (2, sin_cuerpo), (3, sin_rtf)):
            (d / f"{n}.eml").write_bytes(datos)
        cont = parsear.procesar_cuerpos_rtf(tmp)
        self.assertEqual(cont, {"cuerpo_rtf_html": 1, "emls_con_cuerpo_recuperado": 1, "rtf_descartado": 1})
        self.assertEqual((d / "1.eml").read_bytes(), readpst(1, plano=b"hola\n", adjuntos=[PDF]))
        self.assertIn(b"X-Correo-Archivo-Cuerpo: rtf-html", (d / "2.eml").read_bytes())
        self.assertEqual((d / "3.eml").read_bytes(), sin_rtf)
        self.assertEqual(list(d.glob("*.tmp")), [])

    def test_semilla_y_entorno(self):
        self.assertEqual(parsear.semilla_de("0abcdef" + "0" * 57), 0x0abcdef)
        self.assertNotIn("-b", parsear.OPCIONES_READPST)
        falso = pathlib.Path(tempfile.mkdtemp(prefix="test_parsear_ft_")) / "libfaketime.so.1"
        self.addCleanup(shutil.rmtree, falso.parent, ignore_errors=True)
        falso.write_bytes(b"")
        original = parsear.LIBFAKETIME
        parsear.LIBFAKETIME = str(falso)
        try:
            env = parsear.entorno_semilla(1790553157, base={"PATH": "/usr/bin"})
        finally:
            parsear.LIBFAKETIME = original
        self.assertEqual({k: env[k] for k in ("FAKETIME", "FAKETIME_FMT", "TZ", "PATH")},
                         {"FAKETIME": "1790553157", "FAKETIME_FMT": "%s", "TZ": "UTC", "PATH": "/usr/bin"})
        self.assertEqual(env["LD_PRELOAD"], str(falso))

    def test_lote_json_lleva_semilla_y_conteo(self):
        lj = parsear.construir_lote_json("l", "/in/p.pst", "0" * 64, ["-e"], "v", [], 0, [], semilla=7,
                                         cuerpo_rtf={"cuerpo_rtf_html": 2})
        self.assertEqual((lj["semilla_readpst"], lj["cuerpo_rtf"]), (7, {"cuerpo_rtf_html": 2}))


# ------------------------------------------------------------------------------------------ el proveedor y la imagen
def _falso_readpst(arbol=True):
    """Un `correr_readpst` que deja el árbol sintético en el directorio de trabajo, sin `readpst`."""
    def falso(ruta_pst, workdir, jobs, semilla):
        if arbol:
            _armar_arbol(workdir)
        return ["-e", "-q", "-j", str(jobs), "-o", "<trabajo>"], b"", "readpst de juguete"
    return falso


class Proveedor(unittest.TestCase):
    """El plugin como proveedor de `archivo.fuente/1` y la tubería entera con `readpst` sustituido."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = self._t.name
        self.pst = os.path.join(self.d, "ejemplo.pst")
        with open(self.pst, "wb") as fh:
            fh.write(b"pst de juguete")
        self.out = os.path.join(self.d, "out")
        os.makedirs(self.out)
        libfaketime = os.path.join(self.d, "libfaketime.so")
        with open(libfaketime, "wb"):
            pass
        patcher = mock.patch.object(parsear, "LIBFAKETIME", libfaketime)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_valida_como_proveedor_de_fuente(self):
        from archivo import config
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        config.registrar({"proveedores": {"fuente": ["pst"]}})
        [(nombre, prov)] = puntos.proveedores("fuente")
        self.assertEqual((nombre, prov.capacidades), ("pst", frozenset({"parsear"})))
        self.assertIs(puntos.exigir("fuente", prov, "parsear"), prov)
        extensiones.cargar_incluidos()
        self.assertEqual([d for d in extensiones.diagnosticos() if "pst" in d], [])

    def test_parsear_devuelve_el_tar_su_hash_y_el_lote_json(self):
        with mock.patch.object(parsear, "correr_readpst", _falso_readpst()):
            r = parsear.parsear(self.pst, "L1", self.out)
        self.assertEqual(set(r), {"tar", "sha256_tar", "lote_json"})
        self.assertEqual(r["tar"], os.path.join(self.out, "L1.tar"))
        with open(r["tar"], "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), r["sha256_tar"])
        with open(os.path.join(self.out, "L1.tar.sha256"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), f"{r['sha256_tar']}  L1.tar\n")
        lote = r["lote_json"]
        self.assertEqual((lote["lote"], lote["fuente"], lote["n_eml"]), ("L1", "pst", len(ARBOL)))
        self.assertEqual(lote["semilla_readpst"], parsear.semilla_de(hashlib.sha256(b"pst de juguete").hexdigest()))
        with tarfile.open(r["tar"]) as tar:
            self.assertEqual(json.load(tar.extractfile("lote.json")), lote)

    def test_determinista_con_la_misma_semilla(self):
        shas = []
        for i in (1, 2):
            salida = os.path.join(self.d, f"o{i}")
            os.makedirs(salida)
            with mock.patch.object(parsear, "correr_readpst", _falso_readpst()):
                r = parsear.parsear(self.pst, "L1", salida, semilla=5)
            with tarfile.open(r["tar"]) as tar:
                # `generado` es la hora de la corrida: lo único que cambia de una corrida a otra
                shas.append([(m.name, hashlib.sha256(tar.extractfile(m).read()).hexdigest()) for m in tar.getmembers()
                             if m.name != "lote.json"])
        self.assertEqual(shas[0], shas[1])

    def test_parsear_no_imprime_y_main_si(self):
        with mock.patch.object(parsear, "correr_readpst", _falso_readpst()):
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                parsear.parsear(self.pst, "L1", self.out)
            self.assertEqual(salida.getvalue(), "")
            salida = io.StringIO()
            argv = ["parsear.py", "--pst", self.pst, "--lote", "L2", "--out", self.out, "--semilla", "9"]
            with contextlib.redirect_stdout(salida), mock.patch.object(sys, "argv", argv):
                self.assertEqual(parsear.main(), 0)
        texto = salida.getvalue()
        self.assertIn("semilla de readpst: 9 (--semilla)", texto)
        self.assertIn(f"emls     : {len(ARBOL)}", texto)
        self.assertTrue(texto.rstrip().endswith(os.path.join(self.out, "L2.tar")))

    def test_fallas_de_uso_antes_de_escribir(self):
        casos = (
            (dict(out=os.path.join(self.d, "no_hay")), "--out no existe o no es un directorio"),
            (dict(lote="a/b"), "--lote no puede tener separadores de ruta"),
            (dict(lote=" L1"), "--lote no puede tener separadores de ruta"),
            (dict(sha256="0" * 64), "SHA-256 no coincide"),
        )
        for extra, mensaje in casos:
            kw = dict(pst=self.pst, lote="L1", out=self.out)
            kw.update(extra)
            with mock.patch.object(parsear, "correr_readpst", _falso_readpst()):
                with self.assertRaises(SystemExit) as cm:
                    parsear.parsear(**kw)
            self.assertIn(mensaje, str(cm.exception.code))
        self.assertEqual(os.listdir(self.out), [])

    def test_no_pisa_un_lote_y_sin_arbol_no_escribe(self):
        with mock.patch.object(parsear, "correr_readpst", _falso_readpst()):
            parsear.parsear(self.pst, "L1", self.out)
            with self.assertRaises(SystemExit) as cm:
                parsear.parsear(self.pst, "L1", self.out)
        self.assertIn("ya existe", str(cm.exception.code))
        with mock.patch.object(parsear, "correr_readpst", _falso_readpst(arbol=False)):
            with self.assertRaises(SystemExit) as cm:
                parsear.parsear(self.pst, "L3", self.out)
        self.assertIn("readpst no genero ningun arbol", str(cm.exception.code))
        self.assertFalse(os.path.exists(os.path.join(self.out, "L3.tar")))

    def test_correr_readpst_pasa_las_opciones_y_la_semilla(self):
        llamadas = []

        def run(cmd, **kw):
            llamadas.append((cmd, kw))
            return subprocess.CompletedProcess(cmd, 0, stdout="readpst 0.6.76\n", stderr=b"")
        with mock.patch.object(parsear.subprocess, "run", run):
            opciones, stderr, version = parsear.correr_readpst(self.pst, self.d, 2, 7)
        self.assertEqual(version, "readpst 0.6.76")
        self.assertEqual(opciones, ["-e", "-t", "e", "-D", "-8", "-q", "-j", "2", "-o", self.d])
        self.assertEqual(llamadas[1][0], ["readpst"] + opciones + [self.pst])
        self.assertEqual(llamadas[1][1]["env"]["FAKETIME"], "7")
        self.assertNotIn("-b", opciones)


class Imagen(unittest.TestCase):
    """`Dockerfile` copia `parsear.py` y `rtf_cuerpo.py` solos a `/app`: tienen que andar sin el componente."""

    def test_el_dockerfile_copia_los_dos_archivos_que_existen(self):
        with open(PST / "Dockerfile", encoding="utf-8") as fh:
            texto = fh.read()
        [copiados] = re.findall(r"^COPY (?:--chown=\S+ )?(.+) /app/$", texto, re.M)
        self.assertEqual(sorted(copiados.split()), ["parsear.py", "rtf_cuerpo.py"])
        for nombre in copiados.split():
            self.assertTrue((PST / nombre).is_file())
        self.assertIn('ENTRYPOINT ["python3", "/app/parsear.py"]', texto)

    def test_suelto_con_su_vecino_sin_el_componente(self):
        with tempfile.TemporaryDirectory() as d:
            for nombre in ("parsear.py", "rtf_cuerpo.py"):
                shutil.copy(PST / nombre, d)
            codigo = ("import runpy, sys; sys.argv = ['parsear.py', '--help']\n"
                      "try:\n    runpy.run_path('parsear.py', run_name='__main__')\n"
                      "except SystemExit as e:\n    print('salida', e.code)\n"
                      "print('archivo' in sys.modules)")
            r = subprocess.run([sys.executable, "-I", "-B", "-c", codigo], cwd=d, capture_output=True, text=True,
                               encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage: parsear.py", r.stdout)
        self.assertTrue(r.stdout.rstrip().endswith("salida 0\nFalse"), r.stdout)

    def test_no_importa_nada_del_componente(self):
        for nombre in ("parsear.py", "rtf_cuerpo.py"):
            with open(PST / nombre, encoding="utf-8") as fh:
                texto = fh.read()
            self.assertNotRegex(texto, r"(?m)^\s*(from|import)\s+archivo\b")
            self.assertNotRegex(texto, r"(?m)^\s*from\s+\.\.")

    def test_reemplazar_usa_este_rtf_cuerpo(self):
        self.assertIs(reemplazar.rtf_cuerpo, rtf_cuerpo)
        self.assertEqual(reemplazar.rtf_cuerpo.MARCA, b"X-Correo-Archivo-Cuerpo")


if __name__ == "__main__":
    unittest.main(verbosity=2)
