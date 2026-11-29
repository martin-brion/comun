r"""headers.py - helpers GENERICOS de lectura de un `email.message.Message` ya parseado: decodificar
headers MIME, sacar direcciones, extraer el cuerpo en texto plano y leer las marcas de antispam/boletin.
NINGUNA logica de negocio del archivo de correo (eso es `ingerir.py`/`clasificar.py`): esto solo lee lo
que YA esta en el mensaje, igual que hace cualquier otro toolbelt que abre un .eml o un IMAP FETCH.

La extraccion de cuerpo usa un `html.parser.HTMLParser` de verdad y no una regex sobre el HTML: mas tolerante a
HTML mal formado, que es lo que trae un backlog de años de correo real.

    python -c "from archivo.nucleo import headers as h; print(h.decodificar('=?UTF-8?Q?asdf?='))"
"""
import email
import email.policy
import hashlib
import re
from email.header import Header, decode_header, make_header
from email.message import Message
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

# Content-Type de un mensaje o adjunto CIFRADO/protegido: el cuerpo no se puede leer en claro.
# pkcs7-mime = S/MIME opaco; rpmsg = IRM de Microsoft 365 (el adjunto .rpmsg es el mensaje real).
TIPOS_CIFRADOS = {"application/pkcs7-mime", "application/x-pkcs7-mime",
                  "application/x-microsoft-rpmsg-message"}

# PR_SENSITIVITY (MAPI) tal como lo escribe el header `Sensitivity` cuando SI viaja en el .eml
# (mensajes recibidos: lo puso el cliente de quien lo compuso). Ver ingerir.py sobre por que lo
# ENVIADO por el dueño de la casilla necesita ademas el cruce con marcas_outlook.json.
_SENSIBILIDAD = {"normal": 0, "personal": 1, "private": 2, "company-confidential": 3}


def _bytes_a_texto(crudo):
    """Bytes de 8 bits sin charset declarado: UTF-8 si lo es; si no, cp1252 (el latin-1 de los clientes
    viejos, que es lo que trae el correo de años)."""
    try:
        return crudo.decode("utf-8")
    except UnicodeDecodeError:
        return crudo.decode("cp1252", errors="replace")


def _sin_sustitutos(texto):
    """`str` sin surrogates sueltos (`\\udcXX`, bytes crudos que `email` no pudo decodificar): revientan
    al escribir UTF-8 (JSON, SQLite). Se recuperan los bytes y pasan por `_bytes_a_texto`."""
    return _bytes_a_texto(texto.encode("utf-8", "surrogateescape"))


def _a_texto(valor):
    """Valor de header de `compat32` como `str`. Un header con bytes de 8 bits SIN codificar vuelve
    como `email.header.Header`, cuyo `str()` ya los cambió por U+FFFD: los bytes originales se recuperan
    con `decode_header()`, que para ese caso devuelve `[(bytes, 'unknown-8bit')]`."""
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
    """Header `nombre` de `msg` como `str` ("" si no viene). Con `compat32`, un header con bytes crudos
    vuelve como `email.header.Header` y no como `str`: TODA lectura de un header que después haga
    `.lower()`/`.strip()`/regex pasa por acá (un lote real trajo uno así)."""
    v = msg.get(nombre)
    return "" if v is None else _a_texto(v)


def decodificar(valor):
    """Header MIME (`=?UTF-8?Q?...?=`) a `str` legible. Nunca revienta: valor crudo si no decodifica."""
    if valor is None:
        return ""
    texto = _a_texto(valor)
    try:
        return _sin_sustitutos(str(make_header(decode_header(texto))))
    except Exception:
        return texto


def decodificar_como_cliente(valor):
    """Header no estructurado (Subject) decodificado como lo hace un cliente de correo (Outlook): RFC 2047
    estricto -- conserva el espacio entre texto llano y una palabra codificada, ignora el blanco entre dos
    palabras codificadas plegadas en líneas distintas. `decodificar` (make_header) pega '…xxx(yyy' y deja sin
    decodificar algunas palabras plegadas (medido en varios asuntos reales): sirve para la clave de la
    ingesta, que NO se toca, pero no para comparar contra lo que muestra Outlook. Nunca revienta."""
    if valor is None:
        return ""
    if isinstance(valor, Header):
        return decodificar(valor)
    texto = _sin_sustitutos(str(valor))
    try:
        from email import policy
        return str(policy.default.header_factory("subject", re.sub(r"\r?\n(?=[ \t])", "", texto)))
    except Exception:
        return decodificar(valor)


def segmentos_invalidos(msg, campo):
    """[forma compacta, ...] de los segmentos de To/Cc que traen '@', NO son una dirección válida tal como
    están escritos (una dirección mal escrita en el original: 'a@dominio ejemplo. uy') y `direcciones` no los
    devuelve para ese header. Forma compacta = sin comillas ni blancos, en minúsculas: es lo que un cliente
    guarda al tomarla igual ('a@dominioejemplo.uy'). Solo lectura: no cambia qué es participante."""
    out = []
    for texto in _todos(msg, campo):
        extraidas = {a.lower() for a in _extraer([texto])}
        for segmento in re.split(r"[;,]", texto):
            if "@" not in segmento or any(a.lower() in extraidas for a in _extraer([segmento])):
                continue                    # sin '@', o el parser ya sacó de acá una dirección ('Juan (j@x.com)')
            angulo = re.search(r"<([^<>]*@[^<>]*)>", segmento)
            base = (angulo.group(1) if angulo else segmento).strip().strip("'\"").strip()
            compacta = re.sub(r"\s+", "", base).strip("'\"").lower()
            if compacta and not _RE_VALIDA.match(base) and compacta not in extraidas:
                out.append(compacta)
    return out


_RE_EVENTO = re.compile(r"^(BEGIN|END):(\S+)$", re.I)


def resumenes_calendario(msg):
    """[SUMMARY, ...] de los VEVENT de cada parte `text/calendar` (las líneas iCalendar desplegadas y con el
    escape de RFC 5545 deshecho; sin decodificar palabras RFC 2047 que pudiera traer). Es el asunto que Outlook
    le pone a una convocatoria (`IPM.Schedule.Meeting.*`). [] si no hay calendario."""
    return valores_evento_calendario(msg, "SUMMARY")


def valores_evento_calendario(msg, propiedad):
    """Valores de una propiedad de VEVENT; despliega líneas y excluye VALARM y otros componentes.
    El separador ':' puede aparecer dentro de un parámetro entre comillas (p. ej. CN)."""
    out = []
    for parte in msg.walk():
        if parte.get_content_type() != "text/calendar":
            continue
        try:
            datos = parte.get_payload(decode=True) or b""
            texto = datos.decode(parte.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        pila = []
        for linea in re.sub(r"\r?\n[ \t]", "", texto).splitlines():
            m = _RE_EVENTO.match(linea.strip())
            if m:
                if m.group(1).upper() == "BEGIN":
                    pila.append(m.group(2).upper())
                elif pila:
                    pila.pop()
                continue
            prop = re.match(r'((?:[^:"]|"[^"]*")*):(.*)', linea)
            if prop is None:
                continue
            nombre, valor = prop.groups()
            if pila and pila[-1] == "VEVENT" and nombre.split(";")[0].strip().upper() == propiedad.upper():
                out.append(re.sub(r"\\([\\;,nN])", lambda x: "\n" if x.group(1) in "nN" else x.group(1), valor))
    return out


def direcciones(msg, campo):
    """[addr, ...] del header `campo` (To/Cc/Bcc), juntando headers repetidos (`_extraer`). Devuelve el
    `addr` sin normalizar a minusculas: esa normalizacion es UNICA de
    `comun/modelo.py._normalizar_direccion`, no se duplica acá."""
    return _extraer(_todos(msg, campo))


def _todos(msg, campo):
    return [_a_texto(v) for v in (msg.get_all(campo, []) or [])]


_RE_ANGULO = re.compile(r"<\s*([^<>\s]+@[^<>\s]+?)\s*>")
_RE_SUELTA = re.compile(r"[^\s<>\"',;:()\[\]]+@[^\s<>\"',;:()\[\]]+")
_RE_VALIDA = re.compile(r"[^\s<>\"',;:()\[\]@]+@[^\s<>\"',;:()\[\]@]+\.[^\s<>\"',;:()\[\]@]+\Z")


def _extraer(textos):
    """[addr, ...] de los valores crudos de un header de direcciones. Primero `getaddresses` (RFC 5322).
    Si algo no da una dirección, cada segmento separado por `,` o `;` va por regex (`<addr>` o la
    dirección suelta). Es lo que hace falta con lo que `readpst` escribe en ENVIADOS de un PST de POP
    (medido en un lote real): `From: a@x <a@x>` (el nombre visible es la dirección, sin comillas: getaddresses
    devuelve vacío), `To: 'a@x'` (comillas simples) y `Cc: a@x; b@y` (separado por `;`, como lo muestra
    Outlook). Sin esto el remitente y los Cc de lo enviado se perdían como participantes."""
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


def direcciones_de_texto(texto):
    """[addr, ...] de UN valor de header de direcciones ya en `str` (o de una dirección suelta como la
    devuelve Outlook): el mismo parser que `direcciones()`. Lo usa `reconstruir.py` para normalizar con
    el MISMO criterio los dos lados de la comparación (el `.eml` y lo que Outlook tomó literal de él)."""
    return _extraer([texto or ""])


def remitente(msg):
    """El `addr` del primer From (una direccion; un mensaje real trae una sola), o None."""
    vistos = _extraer(_todos(msg, "From"))
    return vistos[0] if vistos else None


def direccion_normalizada(valor):
    """`addr` en minusculas de una direccion cruda ('"Nombre" <a@B.com>' -> 'a@b.com'). MISMA
    normalizacion que aplica `outlook_read._smtp_de`/`_fila_marca` (`.lower()` sobre la direccion ya
    resuelta) para que la clave de respaldo de un .eml y la de `marcas_outlook.json` comparen igual;
    NO es la identidad de negocio (SAM/lista/externa/desconocida) -- esa sigue siendo, únicamente,
    `comun/modelo.identidad_de`."""
    return (parseaddr(valor or "")[1] or "").strip().lower()


_WS = re.compile(r"\s+")


def normalizar_message_id(valor):
    r"""Message-ID comparable: sin espacios/plegado de header, siempre envuelto en `<...>`. None si
    viene vacio. MISMA normalizacion para el `Message-ID` de un .eml y el de `marcas_outlook.json`
    (si difieren, el cruce por Message-ID de la clave de dedupe se rompe en silencio)."""
    if not valor:
        return None
    v = _WS.sub("", str(valor)).strip()
    if not v:
        return None
    if not (v.startswith("<") and v.endswith(">")):
        v = "<" + v.strip("<>") + ">"
    return v if v != "<>" else None


def sensitivity_de_header(msg):
    """0-3 (PR_SENSITIVITY) leido del header `Sensitivity` del propio .eml, o None si no viene (caso
    tipico: lo ENVIADO por el dueño de la casilla -- ver docstring de TIPOS_CIFRADOS arriba)."""
    valor = valor_header(msg, "Sensitivity").strip().lower()
    return _SENSIBILIDAD.get(valor)


def tiene_etiqueta_purview(msg):
    """True si aparece `msip_labels` (etiquetas de confidencialidad de Microsoft Purview). Informativo
    nomas -- el informe de cada lote CUENTA si aparece alguna, no cambia área/válvula (eso lo decide
    unicamente Sensitivity vía `modelo.valvula`)."""
    return bool(valor_header(msg, "msip_labels"))


def es_boletin(msg, precedence_valores=("bulk", "list")):
    """List-Unsubscribe presente, o Precedence en `precedence_valores` (RFC 2076/3834: bulk|list)."""
    if valor_header(msg, "List-Unsubscribe"):
        return True
    prec = valor_header(msg, "Precedence").strip().lower()
    return prec in {p.strip().lower() for p in precedence_valores}


def puntaje_spamassassin(msg):
    """(marcado, score) de `X-Spam-Status` ('Yes, score=5.2 ...' / 'No, score=...', formato cPanel/
    SpamAssassin -- 05_Correo_Hosting.md). (None, None) si el header no viene."""
    valor = valor_header(msg, "X-Spam-Status")
    if not valor:
        return None, None
    marcado = valor.strip().lower().startswith("yes")
    score = None
    for tok in valor.replace(",", " ").split():
        if tok.lower().startswith("score="):
            try:
                score = float(tok.split("=", 1)[1])
            except ValueError:
                pass
    return marcado, score


_RE_SPAMD_RESULT = re.compile(r"\[\s*(-?\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)\s*\]")


def puntaje_rspamd(msg):
    """Score de Rspamd: `X-Rspamd-Score` (float directo) o, si falta, el primer numero de
    `X-Spamd-Result` ('default: True [12.30 / 15.00]' -> 12.30). None si ninguno de los dos aparece
    (los campos que informa la captura son los de `campos_spam` del proveedor)."""
    valor = valor_header(msg, "X-Rspamd-Score")
    if valor:
        try:
            return float(valor.strip())
        except ValueError:
            pass
    valor = valor_header(msg, "X-Spamd-Result")
    if valor:
        m = _RE_SPAMD_RESULT.search(valor)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                return None
    return None


class _HTMLaTexto(HTMLParser):
    """HTML -> texto MINIMO: junta el texto de cada nodo, salta `<script>/<style>`, y separa por un
    salto de linea en cada tag de bloque (p/div/tr/li/h1-6/br). No preserva formato: alcanza para
    full-text search, no para leer el mail como si fuera Outlook."""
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
        crudo = "".join(self._piezas)
        lineas = (" ".join(l.split()) for l in crudo.split("\n"))
        return "\n".join(l for l in lineas if l)


def html_a_texto(html_src):
    """Envoltorio de `_HTMLaTexto`: nunca revienta con HTML roto (mail real trae de todo)."""
    parser = _HTMLaTexto()
    try:
        parser.feed(html_src or "")
        parser.close()
    except Exception:
        pass
    return parser.texto()


def cuerpo_texto(msg, limite=64 * 1024):
    """Cuerpo en texto plano: usa la parte `text/plain` si trae algo; si no, convierte la `text/html`
    con `html_a_texto`. Recorta a `limite` BYTES utf-8 (nunca corta un caracter multibyte a la mitad).
    Nunca abre partes que son adjuntos (con nombre de archivo): eso es `adjuntos()`."""
    plano, html_src = "", ""
    for parte in msg.walk():
        if parte.is_multipart() or parte.get_filename():
            continue
        tipo = parte.get_content_type()
        if tipo not in ("text/plain", "text/html"):
            continue
        try:
            datos = parte.get_payload(decode=True) or b""
            texto = datos.decode(parte.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if tipo == "text/plain" and not plano.strip():
            plano = texto
        elif tipo == "text/html" and not html_src.strip():
            html_src = texto
    if not plano.strip() and html_src.strip():
        plano = html_a_texto(html_src)
    crudo = plano.strip()
    datos = crudo.encode("utf-8")
    if len(datos) > limite:
        crudo = datos[:limite].decode("utf-8", errors="ignore")
    return crudo


# Header de PARTE que pone parser/rtf_cuerpo.py en lo que deriva del RTF de Outlook (rtf-html, rtf-texto,
# rtf-plano: el cuerpo recuperado; rtf-conservado: el adjunto rtf-body.rtf que quedó). La clave de dedupe ignora
# esas partes: un .eml re-parseado da la misma clave que el de antes del arreglo.
MARCA_CUERPO = "X-Correo-Archivo-Cuerpo"


def partes_propias(msg):
    """Partes hoja del mensaje, en orden, SIN bajar a los mensajes adjuntos (`message/rfc822`)."""
    if msg.get_content_type() == "message/rfc822":
        return
    if msg.is_multipart():
        for parte in msg.get_payload() or ():
            yield from partes_propias(parte)
    else:
        yield msg


def _es_parte_cuerpo(parte):
    return (parte.get_content_type() in ("text/plain", "text/html") and not _nombre_archivo(parte)
            and "attachment" not in valor_header(parte, "Content-Disposition").lower())


def _partes_cuerpo(msg):
    """Las hojas que forman el cuerpo: la primera text/plain o text/html propia que no es adjunto y, si está en
    un multipart/alternative, todas las de esa alternativa. Una text/plain suelta MÁS ADELANTE (un adjunto
    inline sin nombre, que readpst escribe después del cuerpo) no es el cuerpo."""
    if msg.get_content_type() == "message/rfc822":
        return []
    if msg.is_multipart():
        if msg.get_content_type() == "multipart/alternative":
            return [h for h in partes_propias(msg) if _es_parte_cuerpo(h)]
        for parte in msg.get_payload() or ():
            hojas = _partes_cuerpo(parte)
            if hojas:
                return hojas
        return []
    return [msg] if _es_parte_cuerpo(msg) else []


def texto_cuerpo_propio(msg):
    """(hay_cuerpo, texto) del mensaje mismo, sin sus mensajes adjuntos: `hay_cuerpo` = trae una parte text/plain
    o text/html de cuerpo (`_partes_cuerpo`; aunque esté vacía: es lo estructural); `texto` = la text/plain si
    dice algo, si no la text/html pasada por `html_a_texto`. Es la huella del cuerpo de la regeneración y el conteo de la
    ingesta."""
    plano = html_src = None
    for parte in _partes_cuerpo(msg):
        try:
            datos = parte.get_payload(decode=True) or b""
            texto = datos.decode(parte.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            texto = ""
        if parte.get_content_type() == "text/plain":
            plano = texto if plano is None else plano
        else:
            html_src = texto if html_src is None else html_src
    hay = plano is not None or html_src is not None
    if plano and plano.strip():
        return hay, plano
    return hay, html_a_texto(html_src) if html_src else (plano or "")


def mensajes_adjuntos(msg):
    """Los mensajes adjuntos (`message/rfc822`) del primer nivel, como `Message`. readpst escribe el mensaje
    adjunto empezando con una línea `>From "…" <fecha>` (separador mbox): `email` no la acepta como header
    (MissingHeaderBodySeparatorDefect) y deja todo como cuerpo de un mensaje sin headers; acá se saca esa línea
    y se vuelve a parsear."""
    out = []

    def bajar(parte):
        if parte.get_content_type() == "message/rfc822":
            sub = parte.get_payload()
            sub = sub[0] if isinstance(sub, list) and sub else None
            if sub is not None:
                out.append(_reparsear_embebido(sub))
            return
        if parte.is_multipart():
            for p in parte.get_payload() or ():
                bajar(p)

    for p in (msg.get_payload() or ()) if msg.is_multipart() else ():
        bajar(p)
    return out


def _reparsear_embebido(sub):
    crudo = sub.get_payload()
    if not sub.keys() and isinstance(crudo, str):
        datos = crudo.encode("utf-8", "surrogateescape")      # los bytes de 8 bits vuelven como eran
        if datos.startswith((b">From ", b"From ")):
            datos = datos.split(b"\n", 1)[1] if b"\n" in datos else b""
        return email.message_from_bytes(datos, policy=email.policy.compat32)
    return sub


def _nombre_archivo(parte):
    """`get_filename()` con los bytes crudos recuperados: por dentro lee el header con `str()`, que en un
    `Header` de 8 bits ya cambió los acentos por U+FFFD (ver `_a_texto`)."""
    nombre = parte.get_filename()
    if nombre and "�" in nombre:
        aux = Message()
        for campo in ("Content-Disposition", "Content-Type"):
            valor = valor_header(parte, campo)
            if valor:
                aux[campo] = valor
        nombre = aux.get_filename() or nombre
    return nombre


def adjuntos(msg, con_sha256=False):
    """[{"nombre", "tipo", "bytes", "cifrado"?, "sha256"?}, ...]: toda parte con nombre de archivo, o
    `Content-Disposition: attachment` sin nombre, o de un tipo cifrado (TIPOS_CIFRADOS) aunque no
    tenga nombre (el adjunto ES el mensaje real, IRM/S-MIME). Nunca cuenta el cuerpo (text/plain o
    text/html SIN nombre de archivo) como adjunto. `con_sha256`: agrega el SHA-256 del contenido
    decodificado (la huella que `reconstruir.py` compara contra el PST regenerado; el índice no la usa)."""
    out = []
    for parte in msg.walk():
        if parte.is_multipart():
            continue
        nombre = _nombre_archivo(parte)
        tipo = (parte.get_content_type() or "").lower()
        disposicion = valor_header(parte, "Content-Disposition").lower()
        cifrado = tipo in TIPOS_CIFRADOS or (nombre or "").lower().endswith(".rpmsg")
        es_cuerpo = tipo in ("text/plain", "text/html") and not nombre
        if es_cuerpo:
            continue
        if not nombre and "attachment" not in disposicion and not cifrado:
            continue
        try:
            datos = parte.get_payload(decode=True) or b""
        except Exception:
            datos = b""
        fila = {"nombre": decodificar(nombre) if nombre else "", "tipo": parte.get_content_type(),
                "bytes": len(datos)}
        if cifrado:
            fila["cifrado"] = True
        if con_sha256:
            fila["sha256"] = hashlib.sha256(datos).hexdigest()
        out.append(fila)
    return out


def mensaje_cifrado(msg, lista_adjuntos):
    """True si el mensaje entero es opaco (Content-Type de nivel superior en TIPOS_CIFRADOS) o si
    algun adjunto ya vino marcado `cifrado` por `adjuntos()` (se le pasa la lista ya calculada para
    no recorrer el mensaje dos veces)."""
    if (msg.get_content_type() or "").lower() in TIPOS_CIFRADOS:
        return True
    return any(a.get("cifrado") for a in lista_adjuntos)
