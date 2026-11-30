r"""rtf_cuerpo.py - recupera el cuerpo de los mensajes que `readpst` solo puede dar como RTF.

Por qué existe (medido en un lote real): Outlook guarda el cuerpo de algunos ítems SOLO como
PR_RTF_COMPRESSED (sin PR_BODY ni PR_HTML) y calcula Body/HTMLBody al mostrarlos. `readpst` escribe
text/plain y text/html solo desde PR_BODY/PR_HTML; el RTF lo agrega como adjunto `rtf-body.rtf` (ya
descomprimido) salvo con `-b`, que lo descarta. Con `-b` esos mensajes quedaban SIN cuerpo.

Qué hace (stdlib pura, corre dentro del contenedor y en Windows para las pruebas):
  - `procesar_eml(datos)`: recorre la estructura MIME tal como la escribe readpst (boundaries
    `--boundary-LibPST-iamunique-N_-_-`, también dentro de cada mensaje adjunto `message/rfc822`) y, en cada
    nivel de mensaje que trae el `rtf-body.rtf` de readpst:
      * si el nivel YA tiene cuerpo (text/plain, text/html o multipart/alternative): saca la parte RTF entera.
        El resultado es BYTE A BYTE lo que habría escrito `readpst -b` (la parte RTF es un bloque autocontenido
        `\n--B\n...` que readpst agrega entre el cuerpo y los adjuntos; no consume `rand()`).
      * si NO tiene cuerpo: convierte el RTF (`desencapsular`) y agrega el cuerpo como PRIMERA parte del nivel,
        marcado con el header de parte `X-Correo-Archivo-Cuerpo`:
          rtf-html   HTML encapsulado (\fromhtml1, MS-OXRTFEX) -> text/html
          rtf-texto  texto encapsulado (\fromtext)             -> text/plain
          rtf-plano  RTF nativo -> su texto visible en text/plain, y el RTF queda además como adjunto
                     (`rtf-conservado`: el formato del RTF nativo no tiene otro lado donde vivir)
        Si la conversión falla, el RTF queda como adjunto con la marca `rtf-conservado` (nunca se pierde).
  - La marca deja reconstruir el `.eml` "como lo habría dado -b" (`sin_derivados`): la ingesta la usa para que
    la clave de dedupe no dependa de esta conversión.

Invariante: nunca escribe contenido de correo en stdout/stderr; solo conteos.
"""
import base64
import codecs
import re

MARCA = b"X-Correo-Archivo-Cuerpo"
ENCABEZADO_RTF = (b"Content-Type: application/rtf\nContent-Transfer-Encoding: base64\n"
                  b"Content-Disposition: attachment; \n        filename*=utf-8''rtf-body.rtf;\n"
                  b"        filename=\"rtf-body.rtf\"\n\n")
_TIPO_RTF = b"Content-Type: application/rtf\n"
_RE_BOUNDARY = re.compile(rb'boundary="(--boundary-LibPST-iamunique-(?:-?\d+)_-_-)"')
_CUERPO = (b"Content-Type: text/plain; charset=", b"Content-Type: text/html; charset=",
           b"Content-Type: multipart/alternative;")
_EMBEBIDO = b"Content-Type: message/rfc822\n\n"


# =========================================================================================
# RTF -> HTML / texto (MS-OXRTFEX para \fromhtml1 y \fromtext; texto visible para RTF nativo)
# =========================================================================================

# \fcharsetN -> página de códigos (None = la \ansicpg del documento)
_CP_DE_CHARSET = {0: None, 1: None, 2: None, 77: 10000, 128: 932, 129: 949, 130: 1361, 134: 936, 136: 950,
                  161: 1253, 162: 1254, 163: 1258, 177: 1255, 178: 1256, 186: 1257, 204: 1251, 222: 874,
                  238: 1250, 254: 437, 255: 850}
# destinos que no son texto del cuerpo (tablas, metadatos, imágenes, encabezados de página)
_SALTAR = frozenset((
    "fonttbl colortbl stylesheet info pict object listtable listoverridetable rsidtbl generator xmlnstbl "
    "themedata colorschememapping datastore latentstyles filetbl revtbl pgdsctbl header headerl headerr headerf "
    "footer footerl footerr footerf fldinst mhtmltag objdata nonshppict shpinst bkmkstart bkmkend userprops "
    "docvar ftnsep ftnsepc ftncn aftnsep aftnsepc aftncn author operator title subject keywords comment doccomm "
    "company category manager hlinkbase template atnid atnauthor atnref atndate annotation xe tc").split())
# viñetas/numeración que el RTF dibuja aparte: en el HTML encapsulado ya están como <li>/<ol> (medido contra el
# HTMLBody de Outlook, 261002); en un RTF nativo son texto visible y se conservan
_SALTAR_HTML = frozenset(("listtext", "pntext"))
_PALABRAS = {"par": "\n", "line": "\n", "tab": "\t", "emdash": "\u2014", "endash": "\u2013", "lquote": "\u2018",
             "rquote": "\u2019", "ldblquote": "\u201c", "rdblquote": "\u201d", "bullet": "\u2022",
             "emspace": "\u2003", "enspace": "\u2002", "qmspace": "\u2005", "zwj": "\u200d", "zwnj": "\u200c",
             "ltrmark": "\u200e", "rtlmark": "\u200f", "sect": "\n", "page": "\n", "cell": "\t", "row": "\n",
             "nestcell": "\t", "nestrow": "\n"}
_SIMBOLOS = {b"~": "\u00a0", b"_": "\u2011", b"\\": "\\", b"{": "{", b"}": "}", b"\n": "\n", b"\r": "\n"}
TAG_IGNORA_HTMLRTF = True        # un {\*\htmltag} dentro de una zona \htmlrtf se emite igual (a validar)
_TOKEN = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|([\r\n]+)|([^\\{}\r\n]+)",
                    re.S)


def _codec(cp):
    nombre = {10000: "mac_roman", 1361: "johab"}.get(cp, f"cp{cp}")
    try:
        codecs.lookup(nombre)
        return nombre
    except LookupError:
        return "cp1252"


def modo_rtf(rtf):
    """'html' (\\fromhtml1), 'texto' (\\fromtext) o 'rtf' (nativo), mirando solo el encabezado (antes de la
    tabla de fuentes), como pide MS-OXRTFEX."""
    fin = rtf.find(b"{\\fonttbl")
    cabeza = rtf[:fin if fin > 0 else 4096]
    if re.search(rb"\\fromhtml1?(?![A-Za-z])", cabeza):
        return "html"
    if re.search(rb"\\fromtext(?![A-Za-z])", cabeza):
        return "texto"
    return "rtf"


def desencapsular(rtf):
    """bytes RTF -> (modo, texto). En modo 'html' el texto es el HTML original (lo de los grupos
    `{\\*\\htmltagN ...}` y el texto fuera de `\\htmlrtf`); en 'texto' el texto original; en 'rtf' el texto
    visible. ValueError si no es RTF."""
    if not rtf.lstrip(b"\r\n\t \x00").startswith(b"{\\rtf"):
        raise ValueError("no es RTF")
    modo = modo_rtf(rtf)
    ansicpg = 1252
    fuentes, fuente_tbl, deff = {}, None, None
    est = {"saltar": False, "htmlrtf": False, "uc": 1, "cp": ansicpg, "tbl": False, "tag": False}
    pila = []
    salida, pend, pend_cp = [], bytearray(), [ansicpg]
    saltar_n = 0
    inicio, asterisco = False, False

    def vaciar():
        if pend:
            salida.append(bytes(pend).decode(_codec(pend_cp[0]), errors="replace"))
            pend.clear()

    def emitir_bytes(b):
        if pend and pend_cp[0] != est["cp"]:
            vaciar()
        pend_cp[0] = est["cp"]
        pend.extend(b)

    def emitir(s):
        vaciar()
        salida.append(s)

    def visible():
        if est["saltar"]:
            return False
        if modo != "html" or not est["htmlrtf"]:
            return True
        return TAG_IGNORA_HTMLRTF and est["tag"]

    pos, n = 0, len(rtf)
    while pos < n:
        m = _TOKEN.match(rtf, pos)
        if m is None:                                   # un '\' al final del archivo
            break
        pos = m.end()
        palabra, param, hexa, simbolo, llave, _salto, texto = m.groups()
        if llave is not None:
            saltar_n = 0
            if llave == b"{":
                pila.append(dict(est))
                inicio, asterisco = True, False
            else:
                if est["tbl"] and pila and not pila[-1]["tbl"] and deff in fuentes:
                    pila[-1]["cp"] = fuentes[deff] or ansicpg
                if not pila:
                    break                               # cierre del documento
                est = pila.pop()
                inicio, asterisco = False, False
            continue
        if palabra is not None:
            w = palabra.decode("ascii")
            p = int(param) if param is not None else None
            if inicio:
                if asterisco:
                    if w == "htmltag":
                        est["tag"] = True
                    else:
                        est["saltar"] = True
                elif w == "fonttbl":
                    est["tbl"], est["saltar"] = True, True
                elif w in _SALTAR or (modo == "html" and w in _SALTAR_HTML):
                    est["saltar"] = True
                inicio, asterisco = False, False
            if w == "bin":
                pos += max(p or 0, 0)
                continue
            if est["tbl"]:
                if w == "f":
                    fuente_tbl = p
                elif w == "fcharset" and fuente_tbl is not None:
                    fuentes.setdefault(fuente_tbl, _CP_DE_CHARSET.get(p))
                elif w == "cpg" and fuente_tbl is not None and p:
                    fuentes[fuente_tbl] = p
                continue
            if est["saltar"]:
                continue
            if w == "u":
                if saltar_n:
                    saltar_n -= 1
                if visible() and p is not None:
                    emitir(chr(p + 65536 if p < 0 else p))
                saltar_n = est["uc"]
                continue
            if saltar_n:
                saltar_n -= 1
                continue
            if w == "ansicpg" and p:
                ansicpg = p
                est["cp"] = p
            elif w == "deff":
                deff = p
            elif w == "htmlrtf":
                est["htmlrtf"] = p != 0
            elif w == "uc" and p is not None:
                est["uc"] = max(p, 0)
            elif w == "f" and p is not None:
                est["cp"] = fuentes.get(p) or ansicpg
            elif w in _PALABRAS and visible():
                emitir(_PALABRAS[w])
            continue
        if hexa is not None:
            inicio = False
            if est["saltar"]:
                continue
            if saltar_n:
                saltar_n -= 1
                continue
            if visible():
                emitir_bytes(bytes([int(hexa, 16)]))
            continue
        if simbolo is not None:
            if simbolo == b"*":
                if inicio:
                    asterisco = True
                continue
            inicio = False
            if est["saltar"]:
                continue
            if saltar_n:
                saltar_n -= 1
                continue
            if simbolo in _SIMBOLOS and visible():
                emitir(_SIMBOLOS[simbolo])
            continue
        if texto is not None:
            inicio = False
            if est["saltar"]:
                continue
            if saltar_n:
                quitar = min(saltar_n, len(texto))
                texto, saltar_n = texto[quitar:], saltar_n - quitar
            if texto and visible():
                emitir_bytes(texto)
            continue
        # saltos de línea crudos: no son texto en RTF
    vaciar()
    crudo = "".join(salida)
    # \uN de un par sustituto (emoji, etc.): se juntan acá
    crudo = crudo.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return modo, crudo


# =========================================================================================
# El .eml de readpst: niveles de mensaje, partes, y la parte RTF
# =========================================================================================

class _Nivel:
    """Un mensaje de readpst partido en (prefijo, partes, cola) por SU boundary: prefijo + Σ(delim + "\n" +
    parte) + cola == los bytes originales, exacto."""

    def __init__(self, datos):
        self.ok = False
        fin_hdr = datos.find(b"\n\n")
        if fin_hdr < 0:
            return
        m = None
        for m in _RE_BOUNDARY.finditer(datos, 0, fin_hdr + 1):
            pass                                         # el ÚLTIMO del bloque de headers es el de readpst
        if m is None:
            return
        self.boundary = m.group(1)
        delim = b"\n--" + self.boundary
        pos = datos.find(delim, fin_hdr)
        if pos < 0:
            return
        self.prefijo = datos[:pos]
        self.partes = []
        while True:
            fin = pos + len(delim)
            if datos[fin:fin + 2] == b"--":
                self.cola = datos[pos:]
                break
            if datos[fin:fin + 1] != b"\n":
                return                                   # algo que no es un delimitador de readpst
            sig = datos.find(delim, fin + 1)
            if sig < 0:
                return                                   # sin cierre: truncado, no se toca
            self.partes.append(datos[fin + 1:sig])
            pos = sig
        self.delim = delim
        self.ok = True

    def armar(self):
        return self.prefijo + b"".join(self.delim + b"\n" + p for p in self.partes) + self.cola


def _b64_lineas(datos):
    b = base64.b64encode(datos)
    return b"\n".join(b[i:i + 76] for i in range(0, len(b), 76)) + b"\n"


def _parte_cuerpo(tipo, texto, marca):
    return (b"Content-Type: " + tipo + b"; charset=\"utf-8\"\nContent-Transfer-Encoding: base64\n"
            + MARCA + b": " + marca + b"\n\n" + _b64_lineas(texto.encode("utf-8")))


def _rtf_conservado(parte):
    return _TIPO_RTF + MARCA + b": rtf-conservado\n" + parte[len(_TIPO_RTF):]


def _tiene_cuerpo(partes):
    return any(p.startswith(_CUERPO) for p in partes)


def _procesar(datos, contador, boundaries):
    nivel = _Nivel(datos)
    if not nivel.ok or nivel.boundary in boundaries:
        if b"rtf-body.rtf" in datos:
            contador["anomalias"] = contador.get("anomalias", 0) + 1
        return datos
    boundaries = boundaries | {nivel.boundary}
    partes = list(nivel.partes)
    for i, p in enumerate(partes):
        if p.startswith(_EMBEBIDO):
            interno = p[len(_EMBEBIDO):]
            nuevo = _procesar(interno, contador, boundaries)
            if nuevo is not interno:
                partes[i] = _EMBEBIDO + nuevo
    i_rtf = next((i for i, p in enumerate(partes) if p.startswith(ENCABEZADO_RTF)), None)
    if i_rtf is None:
        if partes == nivel.partes:
            return datos
        nivel.partes = partes
        return nivel.armar()
    if _tiene_cuerpo(partes):
        del partes[i_rtf]
        contador["rtf_descartado"] = contador.get("rtf_descartado", 0) + 1
    else:
        rtf_parte = partes[i_rtf]
        try:
            rtf = base64.b64decode(rtf_parte[len(ENCABEZADO_RTF):], validate=False)
            modo, texto = desencapsular(rtf)
        except Exception:                                 # RTF ilegible: queda como adjunto, contado
            modo, texto = None, None
        if modo == "html":
            partes[i_rtf:i_rtf + 1] = []
            partes.insert(0, _parte_cuerpo(b"text/html", texto, b"rtf-html"))
            contador["cuerpo_rtf_html"] = contador.get("cuerpo_rtf_html", 0) + 1
        elif modo == "texto":
            partes[i_rtf:i_rtf + 1] = []
            partes.insert(0, _parte_cuerpo(b"text/plain", texto, b"rtf-texto"))
            contador["cuerpo_rtf_texto"] = contador.get("cuerpo_rtf_texto", 0) + 1
        elif modo == "rtf":
            partes[i_rtf] = _rtf_conservado(rtf_parte)
            partes.insert(0, _parte_cuerpo(b"text/plain", texto.strip("\n") + "\n" if texto.strip() else "",
                                           b"rtf-plano"))
            contador["cuerpo_rtf_plano"] = contador.get("cuerpo_rtf_plano", 0) + 1
        else:
            partes[i_rtf] = _rtf_conservado(rtf_parte)
            contador["rtf_sin_convertir"] = contador.get("rtf_sin_convertir", 0) + 1
    nivel.partes = partes
    return nivel.armar()


def procesar_eml(datos):
    """(bytes nuevos, contador) de un `.eml` escrito por `readpst` SIN `-b`. Contador (solo lo que pasó):
    rtf_descartado (nivel con cuerpo: queda como con -b), cuerpo_rtf_html / cuerpo_rtf_texto / cuerpo_rtf_plano
    (nivel sin cuerpo: cuerpo recuperado), rtf_sin_convertir (queda el adjunto), anomalias (estructura que no
    es la de readpst y trae un rtf-body.rtf: no se toca). Si no hay nada que hacer devuelve los MISMOS bytes."""
    contador = {}
    if b"rtf-body.rtf" not in datos:
        return datos, contador
    return _procesar(datos, contador, frozenset()), contador


def sin_derivados(datos):
    """El `.eml` sin lo que agregó `procesar_eml` (partes con `X-Correo-Archivo-Cuerpo`): lo que habría dado
    `readpst -b`, salvo boundaries. Para calcular la clave de dedupe como antes de la conversión."""
    if MARCA not in datos:
        return datos
    nivel = _Nivel(datos)
    if not nivel.ok:
        return datos
    partes = []
    for p in nivel.partes:
        if p.startswith(_EMBEBIDO):
            p = _EMBEBIDO + sin_derivados(p[len(_EMBEBIDO):])
        fin = p.find(b"\n\n")
        if fin >= 0 and (b"\n" + MARCA + b":") in (b"\n" + p[:fin]):
            continue
        partes.append(p)
    nivel.partes = partes
    return nivel.armar()
