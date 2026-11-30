"""Huella de un mensaje `.eml` (CONTRATO §3.1): pura, sin red, sin disco y sin cliente de correo.

Es el cálculo que `mail huellas` hace en Thunderbird sobre el mensaje crudo (`getRaw`) y que el archivo de correo hace
sobre cada `.eml` de su árbol: los dos lados usan estas mismas reglas, así que una diferencia entre ellos es del
mensaje y no del cálculo. Lo que sale tiene el formato de `mail huellas` de Outlook (`lectura.huellas`), con las
mismas claves y la misma normalización: `Message-ID` entre `<>` y sin espacios, fecha UTC al segundo, direcciones en
minúsculas, huella del asunto (`asunto_sha1`), huella del cuerpo (`huella_cuerpo`) y SHA-256 de cada adjunto.

Dos funciones públicas:

- `huella_eml(datos)`: los campos base de un `.eml` (`CAMPOS_BASE`). Es el cálculo del archivo de correo sobre un
  `.eml`, portado sin cambios de resultado: la prueba de paridad del componente `archivo` compara los dos.
- `huella_item(datos, carpeta, ...)`: la fila de `mail huellas` de un mensaje, con el formato de Outlook (`clase`,
  `sent`, `unsent`, `leido`, `sensitivity`, adjuntos con `nivel` y `embebido`).

Nunca levanta por un mensaje mal formado: lo que no se puede leer queda en `None`, vacío o cero, como en Outlook.
"""
import datetime
import email
import email.policy
import hashlib
import re
from email.header import Header, decode_header, make_header
from email.message import Message
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

from .huellas import asunto_sha1, huella_cuerpo

# Los campos que `huella_eml` calcula (la prueba de paridad del archivo de correo los compara uno por uno).
CAMPOS_BASE = ("message_id", "fecha_utc", "de", "para", "asunto_sha1", "n_adjuntos", "adjuntos", "cuerpo",
               "cuerpos_adjuntos")

# Content-Type de un mensaje o adjunto cifrado: el adjunto es el mensaje real y no tiene nombre.
TIPOS_CIFRADOS = {"application/pkcs7-mime", "application/x-pkcs7-mime", "application/x-microsoft-rpmsg-message"}

# Header de PARTE que el archivo de correo pone en lo que deriva del RTF de Outlook: esas partes no cuentan como
# adjuntos ni como cuerpo (la huella de un `.eml` re-parseado es la misma que la de antes).
MARCA_CUERPO = "X-Correo-Archivo-Cuerpo"

# PR_SENSITIVITY de MAPI tal como lo escribe el header `Sensitivity:`.
_SENSIBILIDAD = {"normal": 0, "personal": 1, "private": 2, "company-confidential": 3}

_OL_BY_VALUE = 1                 # Attachment.Type de Outlook: el mismo número en las filas de Thunderbird
_OL_EMBEDDED_ITEM = 5


# --- texto de un header --------------------------------------------------------------------------------------

def _bytes_a_texto(crudo):
    """Bytes de 8 bits sin charset declarado: UTF-8 si lo es; si no, cp1252 (el latin-1 de los clientes viejos)."""
    try:
        return crudo.decode("utf-8")
    except UnicodeDecodeError:
        return crudo.decode("cp1252", errors="replace")


def _sin_sustitutos(texto):
    """`str` sin surrogates sueltos (`\\udcXX`, bytes crudos que `email` no pudo decodificar): revientan al escribir
    UTF-8 (JSON). Se recuperan los bytes y pasan por `_bytes_a_texto`."""
    return _bytes_a_texto(texto.encode("utf-8", "surrogateescape"))


def _a_texto(valor):
    """Valor de header de `compat32` como `str`. Un header con bytes de 8 bits sin codificar vuelve como
    `email.header.Header`, cuyo `str()` ya los cambió por U+FFFD: los bytes originales salen de `decode_header()`."""
    if isinstance(valor, Header):
        partes = []
        for crudo, charset in decode_header(valor):
            if isinstance(crudo, str):
                partes.append(_sin_sustitutos(crudo))
            elif charset in (None, "unknown-8bit"):
                partes.append(_bytes_a_texto(crudo))
            else:
                partes.append(crudo.decode(charset, errors="replace"))
        return "".join(partes)
    return _sin_sustitutos(str(valor))


def valor_header(msg, nombre):
    """Header `nombre` de `msg` como `str` ("" si no viene)."""
    v = msg.get(nombre)
    return "" if v is None else _a_texto(v)


def decodificar(valor):
    """Header MIME (`=?UTF-8?Q?...?=`) a `str` legible. Nunca levanta: el valor crudo si no decodifica."""
    if valor is None:
        return ""
    texto = _a_texto(valor)
    try:
        return _sin_sustitutos(str(make_header(decode_header(texto))))
    except Exception:
        return texto


def decodificar_asunto(valor):
    """El asunto como lo decodifica un cliente de correo (RFC 2047 estricto): conserva el espacio entre texto llano
    y una palabra codificada e ignora el blanco entre dos palabras codificadas plegadas en líneas distintas.
    `decodificar` (make_header) pega las palabras y deja algunas plegadas sin decodificar; esta es la que sirve para
    comparar contra lo que muestra el cliente. Nunca levanta."""
    if valor is None:
        return ""
    if isinstance(valor, Header):
        return decodificar(valor)
    texto = _sin_sustitutos(str(valor))
    try:
        return str(email.policy.default.header_factory("subject", re.sub(r"\r?\n(?=[ \t])", "", texto)))
    except Exception:
        return decodificar(valor)


# --- direcciones, Message-ID y fecha -------------------------------------------------------------------------

_RE_ANGULO = re.compile(r"<\s*([^<>\s]+@[^<>\s]+?)\s*>")
_RE_SUELTA = re.compile(r"[^\s<>\"',;:()\[\]]+@[^\s<>\"',;:()\[\]]+")
_RE_VALIDA = re.compile(r"[^\s<>\"',;:()\[\]@]+@[^\s<>\"',;:()\[\]@]+\.[^\s<>\"',;:()\[\]@]+\Z")
_WS = re.compile(r"\s+")


def _todos(msg, campo):
    return [_a_texto(v) for v in (msg.get_all(campo, []) or [])]


def _extraer(textos):
    """[dirección, ...] de los valores crudos de un header de direcciones. Primero `getaddresses` (RFC 5322); si algo no
    da una dirección, cada segmento separado por `,` o `;` va por regex (`<dir>` o la dirección suelta). Cubre lo
    que escriben las exportaciones de un PST de POP: `From: a@x <a@x>`, `To: 'a@x'` y `Cc: a@x; b@y`."""
    out = []
    for texto in textos:
        crudas = [a.strip().strip("'\"").strip() for _n, a in getaddresses([texto.replace(";", ",")])]
        if crudas and all(_RE_VALIDA.match(a) for a in crudas):
            out.extend(crudas)
            continue
        for segmento in re.split(r"[;,]", texto):
            angulos = _RE_ANGULO.findall(segmento)
            sueltas = angulos or _RE_SUELTA.findall(segmento)
            out.extend(a.strip("'\"") for a in sueltas if _RE_VALIDA.match(a.strip("'\"")))
    return out


def direcciones(msg, campo):
    """[dirección, ...] del header `campo` (To/Cc/Bcc), juntando los headers repetidos y sin pasar a minúsculas."""
    return _extraer(_todos(msg, campo))


def remitente(msg):
    """La dirección del primer From, o None."""
    vistos = _extraer(_todos(msg, "From"))
    return vistos[0] if vistos else None


def direccion_normalizada(valor):
    """La dirección en minúsculas de una cruda (`"Nombre" <a@B.com>` da `a@b.com`)."""
    return (parseaddr(valor or "")[1] or "").strip().lower()


def normalizar_message_id(valor):
    """El `Message-ID` comparable: sin espacios ni plegado, siempre entre `<...>`; None si viene vacío. Es la misma
    normalización de `lectura._normalizar_mid` de Outlook."""
    if not valor:
        return None
    v = _WS.sub("", str(valor)).strip()
    if not v:
        return None
    if not (v.startswith("<") and v.endswith(">")):
        v = "<" + v.strip("<>") + ">"
    return v if v != "<>" else None


def fecha_utc(valor_date):
    """El header `Date` como `AAAA-MM-DDTHH:MM:SSZ` en UTC al segundo, o None si no hay o no se puede leer. Un `Date`
    sin zona se toma como UTC: mejor una fecha aproximada que perder la ubicación temporal del mensaje."""
    if not valor_date:
        return None
    try:
        dt = parsedate_to_datetime(valor_date)
    except Exception:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- cuerpo --------------------------------------------------------------------------------------------------

class _HTMLaTexto(HTMLParser):
    """HTML a texto mínimo: junta el texto de cada nodo, salta `<script>` y `<style>` y separa por un salto de línea
    en cada etiqueta de bloque. No conserva formato: alcanza para contar palabras."""
    _BLOQUE = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br"}
    _OMITIR = {"script", "style"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._piezas = []
        self._omitir = 0

    def _marcar_salto(self, tag):
        if tag in self._BLOQUE:
            self._piezas.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self._OMITIR:
            self._omitir += 1
        self._marcar_salto(tag)

    def handle_startendtag(self, tag, attrs):
        self._marcar_salto(tag)

    def handle_endtag(self, tag):
        if tag in self._OMITIR and self._omitir:
            self._omitir -= 1

    def handle_data(self, data):
        if not self._omitir and data:
            self._piezas.append(data)

    def texto(self):
        lineas = (" ".join(linea.split()) for linea in "".join(self._piezas).split("\n"))
        return "\n".join(linea for linea in lineas if linea)


def html_a_texto(html_src):
    """El texto de un HTML. Nunca levanta con un HTML roto."""
    parser = _HTMLaTexto()
    try:
        parser.feed(html_src or "")
        parser.close()
    except Exception:
        pass
    return parser.texto()


def _partes_propias(msg):
    """Las hojas del mensaje, en orden, sin bajar a los mensajes adjuntos (`message/rfc822`)."""
    if msg.get_content_type() == "message/rfc822":
        return
    if msg.is_multipart():
        for parte in msg.get_payload() or ():
            yield from _partes_propias(parte)
    else:
        yield msg


def _nombre_archivo(parte):
    """`get_filename()` con los bytes crudos recuperados (por dentro lee el header con `str()`, que en un `Header` de
    8 bits ya cambió los acentos por U+FFFD)."""
    nombre = parte.get_filename()
    if nombre and "�" in nombre:
        aux = Message()
        for campo in ("Content-Disposition", "Content-Type"):
            valor = valor_header(parte, campo)
            if valor:
                aux[campo] = valor
        nombre = aux.get_filename() or nombre
    return nombre


def _es_parte_cuerpo(parte):
    return (parte.get_content_type() in ("text/plain", "text/html") and not _nombre_archivo(parte)
            and "attachment" not in valor_header(parte, "Content-Disposition").lower())


def _partes_cuerpo(msg):
    """Las hojas que forman el cuerpo: la primera `text/plain` o `text/html` propia que no es adjunto y, si está en
    un `multipart/alternative`, todas las de esa alternativa."""
    if msg.get_content_type() == "message/rfc822":
        return []
    if msg.is_multipart():
        if msg.get_content_type() == "multipart/alternative":
            return [h for h in _partes_propias(msg) if _es_parte_cuerpo(h)]
        for parte in msg.get_payload() or ():
            hojas = _partes_cuerpo(parte)
            if hojas:
                return hojas
        return []
    return [msg] if _es_parte_cuerpo(msg) else []


def texto_cuerpo(msg):
    """El texto del mensaje mismo, sin sus mensajes adjuntos: la `text/plain` si dice algo; si no, la `text/html` pasada
    por `html_a_texto`."""
    plano = html_src = None
    for parte in _partes_cuerpo(msg):
        try:
            texto = (parte.get_payload(decode=True) or b"").decode(parte.get_content_charset() or "utf-8",
                                                                  errors="replace")
        except Exception:
            texto = ""
        if parte.get_content_type() == "text/plain":
            plano = texto if plano is None else plano
        else:
            html_src = texto if html_src is None else html_src
    if plano and plano.strip():
        return plano
    return html_a_texto(html_src) if html_src else (plano or "")


def _huella_cuerpo(msg):
    return huella_cuerpo(texto_cuerpo(msg))


# --- adjuntos ------------------------------------------------------------------------------------------------

def _reparsear_embebido(sub):
    """Un mensaje adjunto que `readpst` escribió con la línea `>From ...` del mbox no tiene headers para `email`:
    se saca esa línea y se vuelve a parsear."""
    crudo = sub.get_payload()
    if not sub.keys() and isinstance(crudo, str):
        datos = crudo.encode("utf-8", "surrogateescape")
        if datos.startswith((b">From ", b"From ")):
            datos = datos.split(b"\n", 1)[1] if b"\n" in datos else b""
        return email.message_from_bytes(datos, policy=email.policy.compat32)
    return sub


def _mensaje_de(parte):
    """El `Message` que lleva una parte `message/rfc822`, o None."""
    sub = parte.get_payload()
    sub = sub[0] if isinstance(sub, list) and sub else None
    return None if sub is None else _reparsear_embebido(sub)


def mensajes_adjuntos(msg):
    """Los mensajes adjuntos (`message/rfc822`) del primer nivel, como `Message`, en orden."""
    out = []

    def bajar(parte):
        if parte.get_content_type() == "message/rfc822":
            sub = _mensaje_de(parte)
            if sub is not None:
                out.append(sub)
        elif parte.is_multipart():
            for p in parte.get_payload() or ():
                bajar(p)

    for p in (msg.get_payload() or ()) if msg.is_multipart() else ():
        bajar(p)
    return out


def _es_adjunto(parte):
    """(nombre, es_adjunto) de una parte hoja: toda parte con nombre de archivo, o `Content-Disposition: attachment`
    sin nombre, o de un tipo cifrado. El cuerpo (`text/plain` o `text/html` sin nombre) nunca es un adjunto, aunque
    venga como `attachment`: es la regla del archivo de correo, y `adjuntos` tiene que dar lo mismo que en el archivo
    (la prueba de paridad del componente `archivo`). No se cambia sin cambiar las dos."""
    nombre = _nombre_archivo(parte)
    tipo = (parte.get_content_type() or "").lower()
    disposicion = valor_header(parte, "Content-Disposition").lower()
    cifrado = tipo in TIPOS_CIFRADOS or (nombre or "").lower().endswith(".rpmsg")
    if tipo in ("text/plain", "text/html") and not nombre:
        return nombre, False
    return nombre, bool(nombre or "attachment" in disposicion or cifrado)


def _datos(parte):
    try:
        return parte.get_payload(decode=True) or b""
    except Exception:
        return b""


def _adjuntos_planos(msg):
    """[{nombre, bytes, sha256}] de todas las partes adjuntas, a cualquier profundidad (la lista de la huella de un
    `.eml`): un mensaje adjunto no es una fila, pero sus adjuntos sí."""
    out = []
    for parte in msg.walk():
        if parte.is_multipart():
            continue
        nombre, es = _es_adjunto(parte)
        if not es:
            continue
        datos = _datos(parte)
        out.append({"nombre": decodificar(nombre) if nombre else "", "bytes": len(datos),
                    "sha256": hashlib.sha256(datos).hexdigest()})
    return out


def n_adjuntos(msg):
    """Aproximación de `Attachments.Count` de Outlook: toda parte hoja que no sea la primera `text/plain` ni la primera
    `text/html` (el cuerpo). Lo que derivó el archivo de correo del RTF (`MARCA_CUERPO`) no cuenta. Las partes de un
    mensaje adjunto también cuentan (Outlook cuenta el mensaje como uno): es la cuenta con que el archivo de correo arma
    la clave de un mail sin `Message-ID`, así que cambiarla cambia la clave de lo ya archivado."""
    n = 0
    vistos = {"text/plain": False, "text/html": False}
    for parte in msg.walk():
        if parte.get(MARCA_CUERPO) is not None:
            continue
        if parte.is_multipart():
            hijos = parte.get_payload()
            if isinstance(hijos, list) and hijos and all(h.get(MARCA_CUERPO) is not None for h in hijos):
                n += 1                # sin lo derivado quedaba un multipart sin partes, que `email` cuenta como hoja
            continue
        tipo = parte.get_content_type()
        if tipo in vistos and not vistos[tipo] and not parte.get_filename():
            vistos[tipo] = True
            continue
        n += 1
    return n


def _hojas_y_mensajes(msg):
    """(parte, es_mensaje): las hojas de `msg` y, sin bajar a ellos, sus mensajes adjuntos."""
    if msg.get_content_type() == "message/rfc822":
        yield msg, True
    elif msg.is_multipart():
        for parte in msg.get_payload() or ():
            yield from _hojas_y_mensajes(parte)
    else:
        yield msg, False


def _filas_adjuntos(msg, nivel=0):
    """Los adjuntos de `msg` como los lista Outlook (`lectura.huellas`): `{nombre, tipo, nivel, bytes, sha256}`. Un
    mensaje adjunto lleva `embebido` y la huella de su `cuerpo`, y sus adjuntos van a continuación con `nivel` + 1."""
    out = []
    for parte, es_mensaje in list(_hojas_y_mensajes(msg)):
        if es_mensaje:
            sub = _mensaje_de(parte)
            nombre = _nombre_archivo(parte) or ((decodificar(sub.get("Subject")) if sub is not None else "")
                                                or "sin asunto") + ".eml"
            try:
                crudo = sub.as_bytes() if sub is not None else b""
            except Exception:
                crudo = b""
            out.append({"nombre": decodificar(nombre), "tipo": _OL_EMBEDDED_ITEM, "nivel": nivel, "bytes": len(crudo),
                        "sha256": hashlib.sha256(crudo).hexdigest(), "embebido": True,
                        "cuerpo": None if sub is None else _huella_cuerpo(sub)})
            if sub is not None:
                out.extend(_filas_adjuntos(sub, nivel + 1))
            continue
        nombre, es = _es_adjunto(parte)
        if not es:
            continue
        datos = _datos(parte)
        out.append({"nombre": decodificar(nombre) if nombre else "", "tipo": _OL_BY_VALUE, "nivel": nivel,
                    "bytes": len(datos), "sha256": hashlib.sha256(datos).hexdigest()})
    return out


# --- clase, sensibilidad y entrega ---------------------------------------------------------------------------

def _metodo_calendario(parte):
    """El `METHOD` de una parte `text/calendar` (su parámetro `method` o la línea `METHOD:` del VCALENDAR), en
    mayúsculas, o ""."""
    metodo = (parte.get_param("method") or "")
    if metodo:
        return str(metodo).strip().upper()
    try:
        texto = _datos(parte).decode(parte.get_content_charset() or "utf-8", errors="replace")
    except Exception:
        return ""
    for linea in re.sub(r"\r?\n[ \t]", "", texto).splitlines():
        if linea.strip().upper().startswith("BEGIN:VEVENT"):
            break
        m = re.match(r"\s*METHOD\s*:\s*([A-Za-z-]+)", linea)
        if m:
            return m.group(1).upper()
    return ""


def _partes_propias(msg):
    """Las partes de `msg` (él incluido) sin bajar a un mensaje adjunto: lo de adentro de un `message/rfc822` es de
    ese otro mensaje."""
    yield msg
    if msg.get_content_type() == "message/rfc822":
        return
    if msg.is_multipart():
        for parte in msg.get_payload() or ():
            if isinstance(parte, Message):
                if parte.get_content_type() == "message/rfc822":
                    yield parte
                else:
                    yield from _partes_propias(parte)


def clase(msg):
    """La clase de mensaje (`MessageClass` de Outlook): `REPORT.IPM.Note.NDR` (aviso de no entrega o demora),
    `REPORT.IPM.Note.DR` (aviso de entrega) o `REPORT.IPM.Note.IPNRN` (acuse de lectura) si es un aviso;
    `IPM.Schedule.Meeting.Request` si trae un `text/calendar` con `METHOD:REQUEST`; si no, `IPM.Note`. Mira solo las
    partes del propio mensaje: un aviso o una convocatoria adjuntos no cambian la clase del que los adjunta."""
    propias = list(_partes_propias(msg))
    tipos = [p.get_content_type() for p in propias]
    if msg.get_content_type() == "multipart/report" or "message/delivery-status" in tipos \
            or "message/disposition-notification" in tipos:
        reporte = str(msg.get_param("report-type") or "").lower()
        if reporte == "disposition-notification" or "message/disposition-notification" in tipos:
            return "REPORT.IPM.Note.IPNRN"
        acciones = set()
        for p in propias:
            if p.get_content_type() == "message/delivery-status":
                for bloque in p.get_payload() or ():
                    try:
                        accion = str(bloque.get("Action") or "").strip().lower()
                        if accion:                  # el primer bloque es del mensaje, sin acción: solo los de cada destinatario
                            acciones.add(accion)
                    except Exception:
                        pass
        entregado = acciones and acciones <= {"delivered", "relayed", "expanded"}
        return "REPORT.IPM.Note.DR" if entregado else "REPORT.IPM.Note.NDR"
    for p in propias:
        if p.get_content_type() == "text/calendar" and p.get(MARCA_CUERPO) is None \
                and _metodo_calendario(p) == "REQUEST":
            return "IPM.Schedule.Meeting.Request"
    return "IPM.Note"


def sensitivity(msg):
    """0 a 3 (`PR_SENSITIVITY`) del header `Sensitivity:`; 0 si no viene o no se conoce."""
    return _SENSIBILIDAD.get(valor_header(msg, "Sensitivity").strip().lower(), 0)


def _entrega_utc(msg):
    """La fecha del primer header `Received` (el que puso el último servidor), o None."""
    recibido = valor_header(msg, "Received")
    return fecha_utc(recibido.rsplit(";", 1)[1].strip()) if ";" in recibido else None


# --- las dos huellas -----------------------------------------------------------------------------------------

def _leer(datos):
    if isinstance(datos, Message):
        return datos
    return email.message_from_bytes(datos, policy=email.policy.compat32)


def huella_eml(datos):
    """Los campos base de un `.eml` (`CAMPOS_BASE`):

    `message_id` (normalizado o None), `fecha_utc`, `de` (la dirección o None), `para` (To y Cc, en minúsculas y
    ordenados), `asunto_sha1` (del asunto decodificado con `decodificar_asunto`), `n_adjuntos` (la cuenta de
    `n_adjuntos`), `adjuntos` (`nombre`, `bytes`, `sha256` de cada parte adjunta, a cualquier profundidad), `cuerpo`
    (`huella_cuerpo` del texto del mensaje) y `cuerpos_adjuntos` (la de cada mensaje adjunto del primer nivel)."""
    msg = _leer(datos)
    de = direccion_normalizada(remitente(msg))
    para = [direccion_normalizada(x) for x in direcciones(msg, "To") + direcciones(msg, "Cc")]
    return {
        "message_id": normalizar_message_id(valor_header(msg, "Message-ID")),
        "fecha_utc": fecha_utc(valor_header(msg, "Date")),
        "de": de or None,
        "para": sorted(p for p in para if p),
        "asunto_sha1": asunto_sha1(decodificar_asunto(msg.get("Subject"))),
        "n_adjuntos": n_adjuntos(msg),
        "adjuntos": _adjuntos_planos(msg),
        "cuerpo": _huella_cuerpo(msg),
        "cuerpos_adjuntos": [_huella_cuerpo(m) for m in mensajes_adjuntos(msg)],
    }


def huella_item(datos, carpeta, leido=None, sent=True, unsent=False):
    """La fila de `mail huellas` de un mensaje, con las claves de `lectura.huellas` de Outlook: `carpeta` (los
    nombres de carpeta, un nivel por elemento), `message_id`, `fecha_utc`, `entrega_utc`, `de` (el From; "" si no
    tiene dirección), `sender` (el `Sender:` o, si no viene, el From), `para`, `asunto_sha1`, `clase`, `sent`,
    `unsent`, `leido`, `sensitivity`, `n_adjuntos`, `cuerpo` y `adjuntos` (con `tipo`, `nivel` y, en un mensaje
    adjunto, `embebido` y su `cuerpo`).

    `sent`, `unsent` y `leido` no están en el mensaje: los da quien lo leyó (la carpeta y la marca del cliente)."""
    msg = _leer(datos)
    base = huella_eml(msg)
    de = base["de"] or ""
    sender = direccion_normalizada(remitente_sender(msg)) or de
    return {"carpeta": list(carpeta), "message_id": base["message_id"], "fecha_utc": base["fecha_utc"],
            "entrega_utc": _entrega_utc(msg), "de": de, "sender": sender, "para": base["para"],
            "asunto_sha1": base["asunto_sha1"], "clase": clase(msg), "sent": sent, "unsent": bool(unsent),
            "leido": leido, "sensitivity": sensitivity(msg), "n_adjuntos": base["n_adjuntos"],
            "cuerpo": base["cuerpo"], "adjuntos": _filas_adjuntos(msg)}


def remitente_sender(msg):
    """La dirección del header `Sender:`, o None."""
    vistos = _extraer(_todos(msg, "Sender"))
    return vistos[0] if vistos else None
