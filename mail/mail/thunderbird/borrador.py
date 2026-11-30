"""Lo que el adaptador de Thunderbird hace con un borrador en Python (CONTRATO §7.2).

- **Al armar** (`nuevo`, `responder`, `reenviar`): Thunderbird abre la redacción con la firma de la identidad y, en una
  respuesta o un reenvío, la cita y las cabeceras del hilo. El texto propio se inserta arriba de todo
  (`insertar_arriba`) y las políticas de la casa reciben un `Borrador` con los campos de la redacción.
- **Al cambiar un borrador guardado** (`editar-borrador`, `destinatarios-borrador`, `*-adjunto`): la API no deja
  editar un borrador en el lugar. Se reescribe su `.eml` (este módulo), se importa a Borradores como uno nuevo y el
  viejo va a la Papelera. Las cabeceras del hilo (`In-Reply-To`, `References`) y las de Thunderbird
  (`X-Mozilla-Draft-Info`, `X-Identity-Key`) viajan tal cual, salvo que una política cambie las del hilo
  (`cambiar_hilo`: la API de redacción no deja escribirlas); cambian el `Message-ID` y la fecha. Un mail adjunto
  (`message/rfc822`) es un adjunto indivisible: no se abre, no se lista lo de adentro y sale con sus mismos bytes.
"""
import email
import email.policy
import email.utils
import hashlib
import mimetypes
import os
import re
from datetime import datetime
from html import unescape
from html.parser import HTMLParser

from ..texto import _direcciones

POLITICA_EML = email.policy.default.clone(linesep="\r\n")

_BODY = re.compile(r"<body\b[^>]*>", re.I)
# Dónde termina el texto propio en un cuerpo armado por Thunderbird: la firma, la cabecera de la cita, el bloque
# del reenvío o la cita misma.
_FIN_PROPIO = re.compile(
    r"<(?:div|pre)\b[^>]*\bclass\s*=\s*[\"']?(?:moz-signature|moz-cite-prefix|moz-forward-container)\b"
    r"|<blockquote\b[^>]*\btype\s*=\s*[\"']?cite", re.I)
_ETIQUETAS_HTML = re.compile(r"</?(div|p|br|ul|ol|li|table|tr|td|h[1-6]|b|strong|i|em|span|a)\b", re.I)


def es_html(texto):
    return bool(_ETIQUETAS_HTML.search(texto or ""))


def insertar_arriba(documento, fragmento):
    """El texto propio al comienzo del cuerpo: la firma y la cita que puso Thunderbird quedan debajo."""
    documento = documento or ""
    m = _BODY.search(documento)
    if not m:
        return fragmento + documento
    return documento[:m.end()] + fragmento + documento[m.end():]


def _visible(html):
    return re.sub(r"\s+|&nbsp;", "", unescape(re.sub(r"<[^>]+>", "", html or "")))


def reemplazar_propio(documento, fragmento):
    """Cambia el texto propio (del comienzo del cuerpo a la firma o la cita) y conserva el resto.

    Si arriba de la firma o la cita no hay texto, el borrador se escribió debajo de la cita (o a mano, de otra
    forma): no se adivina el corte y se falla."""
    m = _BODY.search(documento)
    inicio = m.end() if m else 0
    marca = _FIN_PROPIO.search(documento, inicio)
    if marca:
        fin = marca.start()
        if not _visible(documento[inicio:fin]):
            raise RuntimeError("no hay texto propio arriba de la firma o la cita (¿se escribió debajo?): no se "
                               "puede separar con seguridad; usá --reemplazar o editalo en Thunderbird")
    else:
        cierre = documento.lower().rfind("</body>")
        fin = cierre if cierre >= inicio else len(documento)
    return documento[:inicio] + fragmento + documento[fin:]


def html_a_texto(html):
    """Texto legible de un HTML sencillo (para una redacción en texto plano)."""
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", html or "")
    t = re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = re.sub(r"(?i)</(p|div|tr|h[1-6]|li)>", "\n\n", t)
    t = unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t).strip() + "\n"


class _Tablas(HTMLParser):
    """Las tablas de un HTML como filas de celdas (el mismo criterio que `mail.outlook.lectura.tablas`)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tablas, self.pila = [], []
        self.fila, self.celda, self.en_celda = None, [], False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.pila.append([])
        elif tag == "tr" and self.pila:
            self.fila = []
        elif tag in ("td", "th") and self.fila is not None:
            self.en_celda, self.celda = True, []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.en_celda:
            self.fila.append(" ".join("".join(self.celda).split()))
            self.en_celda = False
        elif tag == "tr" and self.fila is not None and self.pila:
            if any(c for c in self.fila):
                self.pila[-1].append(self.fila)
            self.fila = None
        elif tag == "table" and self.pila:
            self.tablas.append(self.pila.pop())

    def handle_data(self, data):
        if self.en_celda:
            self.celda.append(data)


def tablas_html(html, min_filas=2):
    p = _Tablas()
    p.feed(html or "")
    return [t for t in p.tablas if len(t) >= min_filas]


# ------------------------------------------------------------------------------------- borrador en redacción
# Los tipos de destinatario del `MailItem` de COM (`OlMailRecipientType`) y la lista del borrador de cada uno.
PARA, CC, CCO = 1, 2, 3
_LISTA_DE_TIPO = {PARA: "para", CC: "cc", CCO: "cco"}
_TIPO_DE_LISTA = {v: k for k, v in _LISTA_DE_TIPO.items()}

# Las cabeceras del hilo, por la `proptag` MAPI con que las pide una política escrita para Outlook
# (`PropertyAccessor.GetProperty("http://schemas.microsoft.com/mapi/proptag/0x1042001F")`).
EN_RESPUESTA_A, REFERENCIAS = "In-Reply-To", "References"
_PROPTAG = {"0x1042001f": EN_RESPUESTA_A, "0x1039001f": REFERENCIAS}
_PREFIJO_PROPTAG = "http://schemas.microsoft.com/mapi/proptag/"


class PropiedadInexistente(LookupError):
    """El borrador no tiene esa cabecera (en Outlook, `GetProperty` también lanza)."""


class PropiedadNoSoportada(LookupError):
    """Una `proptag` que el borrador de Thunderbird no conoce: solo están las dos del hilo."""


def _cabecera_de(prop):
    clave = str(prop or "").strip()
    if clave.lower().startswith(_PREFIJO_PROPTAG):
        clave = clave[len(_PREFIJO_PROPTAG):]
    nombre = _PROPTAG.get(clave.lower())
    if nombre is None:
        raise PropiedadNoSoportada(f"el borrador de Thunderbird solo conoce las propiedades de In-Reply-To "
                                   f"(0x1042001F) y References (0x1039001F), no {prop!r}")
    return nombre


def _ids(texto):
    """Los `<id>` de una cabecera de hilo, en orden y sin repetir."""
    out = []
    for i in re.findall(r"<[^<>\s]+>", texto or ""):
        if i not in out:
            out.append(i)
    return out


def _con_angulos(mid):
    mid = (mid or "").strip()
    if not mid:
        return ""
    return mid if mid.startswith("<") else f"<{mid.strip('<>')}>"


def hilo_de_la_redaccion(detalles, operacion):
    """In-Reply-To y References del borrador, como los arma Thunderbird al abrir la redacción.

    En una respuesta: In-Reply-To es el `Message-ID` del mensaje respondido, y References son las References del
    respondido (o su In-Reply-To, si no trae References: Thunderbird arma así el hilo de su base) más su `Message-ID`
    (RFC 5322 §3.6.4). En un reenvío, las dos son el `Message-ID` del reenviado: así las guarda Thunderbird 161
    (medido en real, README «Cómo se comprueba Thunderbird»). Un mail nuevo no tiene. Las References largas no se
    recortan: Thunderbird las recorta al guardar según el largo de la cabecera. `relatedHeaders` lo trae el
    complemento (`redactar`)."""
    hilo = {EN_RESPUESTA_A: None, REFERENCIAS: None}
    rel = detalles.get("relatedHeaders") or {}
    tipo = detalles.get("type") or {"responder": "reply", "reenviar": "forward"}.get(operacion)
    if tipo == "forward":
        mid = _con_angulos(rel.get("messageId"))
        if mid:
            hilo[EN_RESPUESTA_A] = hilo[REFERENCIAS] = mid
        return hilo
    if tipo != "reply":
        return hilo
    mid = _con_angulos(rel.get("messageId"))
    previas = _ids(rel.get("references")) or _ids(rel.get("inReplyTo"))[:1]
    if mid:
        hilo[EN_RESPUESTA_A] = mid
        previas = [i for i in previas if i != mid] + [mid]
    if previas:
        hilo[REFERENCIAS] = " ".join(previas)
    return hilo


class Destinatario:
    """Un destinatario de `Recipients` o `ReplyRecipients`, como el `Recipient` de COM: `Address`, `Name` y `Type`
    (1 Para, 2 CC, 3 CCO). Cambiar `Type` lo pasa a esa lista del borrador. Es una vista: lee y escribe en el
    borrador."""

    def __init__(self, borrador, lista, texto):
        self._b, self._lista, self._texto = borrador, lista, texto

    @property
    def Address(self):
        return email.utils.parseaddr(self._texto)[1] or self._texto.strip()

    @property
    def Name(self):
        nombre, dire = email.utils.parseaddr(self._texto)
        return nombre or dire or self._texto.strip()

    @property
    def Type(self):
        return _TIPO_DE_LISTA.get(self._lista, PARA)

    @Type.setter
    def Type(self, tipo):
        if self._lista not in _TIPO_DE_LISTA:
            raise ValueError("un destinatario de Reply-To no tiene tipo: se agrega o se quita")
        destino = _LISTA_DE_TIPO.get(int(tipo))
        if destino is None:
            raise ValueError(f"tipo de destinatario {tipo!r}: va 1 (Para), 2 (CC) o 3 (CCO)")
        if destino == self._lista:
            return
        origen = getattr(self._b, self._lista)
        if self._texto in origen:
            origen.remove(self._texto)
        getattr(self._b, destino).append(self._texto)
        self._lista = destino

    def Resolve(self):
        return True

    @property
    def Resolved(self):
        return True

    def __repr__(self):
        return f"<Destinatario {self._lista} {self._texto!r}>"


class Destinatarios:
    """`Recipients` (sobre Para, CC y CCO, en ese orden) o `ReplyRecipients` (sobre Reply-To), como la colección de
    COM: `Count`, `Item(i)` desde 1, `Remove(i)`, `Add(dir)` (agrega como Para, o a Reply-To, y devuelve el
    destinatario) y `ResolveAll()` (en Thunderbird no hay nada que resolver). Es una vista viva sobre las listas del
    borrador."""

    def __init__(self, borrador, listas):
        self._b, self._listas = borrador, listas

    def _todos(self):
        return [(lista, i, texto) for lista in self._listas for i, texto in enumerate(getattr(self._b, lista))]

    @property
    def Count(self):
        return len(self._todos())

    def _en(self, indice):
        todos = self._todos()
        i = int(indice)
        if not 1 <= i <= len(todos):
            raise IndexError(f"no hay destinatario {indice} (hay {len(todos)}; van desde 1)")
        return todos[i - 1]

    def Item(self, indice):
        lista, _, texto = self._en(indice)
        return Destinatario(self._b, lista, texto)

    def Remove(self, indice):
        lista, i, _ = self._en(indice)
        del getattr(self._b, lista)[i]

    def Add(self, direccion_):
        texto = str(direccion_ or "").strip()
        if not texto:
            raise ValueError("Add: falta la dirección")
        getattr(self._b, self._listas[0]).append(texto)
        return Destinatario(self._b, self._listas[0], texto)

    def ResolveAll(self):
        return True

    def __len__(self):
        return self.Count

    def __iter__(self):
        return iter([Destinatario(self._b, lista, texto) for lista, _, texto in self._todos()])


class AccesoPropiedades:
    """El `PropertyAccessor` del borrador, solo para las dos cabeceras del hilo (In-Reply-To, References).

    `GetProperty` da el valor del borrador (no el del mensaje respondido) y lanza `PropiedadInexistente` si no tiene,
    como el `MailItem`. `SetProperty` y `DeleteProperty` cambian el valor: el adaptador lo escribe en el borrador
    guardado (CONTRATO §7.2, «Cambios a un borrador»)."""

    def __init__(self, borrador):
        self._b = borrador

    def GetProperty(self, prop):
        valor = self._b.hilo[_cabecera_de(prop)]
        if not valor:
            raise PropiedadInexistente(f"el borrador no tiene {_cabecera_de(prop)}")
        return valor

    def SetProperty(self, prop, valor):
        limpio = " ".join(str(valor or "").split())
        self._b.hilo[_cabecera_de(prop)] = limpio or None

    def DeleteProperty(self, prop):
        self._b.hilo[_cabecera_de(prop)] = None


class Borrador:
    """La redacción que reciben las políticas de la casa en Thunderbird (`con_cuerpo`, `despues_de_armar`).

    Campos: `para`, `cc`, `cco`, `reply_to` (listas de direcciones), `asunto`, `html` (el documento entero, con firma
    y cita), `texto` (si la identidad redacta en texto plano), `identidad` (id de Thunderbird), `operacion` e `hilo`
    (In-Reply-To y References del borrador). Para que una política escrita para Outlook ande sin cambios, también
    responde como el `MailItem` de COM: `To`, `CC`, `BCC` (texto con `; `), `Subject`, `HTMLBody`, `Body` (el texto
    plano), `Recipients`, `ReplyRecipients` y `PropertyAccessor` (las dos cabeceras del hilo)."""

    cliente = "thunderbird"

    def __init__(self, detalles, operacion):
        self.operacion = operacion
        self.para = list(detalles.get("to") or [])
        self.cc = list(detalles.get("cc") or [])
        self.cco = list(detalles.get("bcc") or [])
        self.reply_to = list(detalles.get("replyTo") or [])
        self.asunto = detalles.get("subject") or ""
        self.html = detalles.get("body") or ""
        self.texto = detalles.get("plainTextBody") or ""
        self.texto_plano = bool(detalles.get("isPlainText"))
        self.identidad = detalles.get("identityId")
        self.hilo = hilo_de_la_redaccion(detalles, operacion)
        self._hilo_al_abrir = dict(self.hilo)

    def _texto(campo):
        return property(lambda s: "; ".join(getattr(s, campo)),
                        lambda s, v: setattr(s, campo, _direcciones(v)))

    To, CC, BCC = _texto("para"), _texto("cc"), _texto("cco")
    del _texto
    Subject = property(lambda s: s.asunto, lambda s, v: setattr(s, "asunto", v or ""))
    HTMLBody = property(lambda s: s.html, lambda s, v: setattr(s, "html", v or ""))
    # En una redacción HTML lo que se guarda es `HTMLBody`; `Body` cuenta solo si la identidad redacta en texto plano.
    Body = property(lambda s: s.texto, lambda s, v: setattr(s, "texto", v or ""))
    Recipients = property(lambda s: Destinatarios(s, ("para", "cc", "cco")))
    ReplyRecipients = property(lambda s: Destinatarios(s, ("reply_to",)))
    PropertyAccessor = property(lambda s: AccesoPropiedades(s))

    def poner_cuerpo(self, html):
        """El texto propio arriba de lo que armó Thunderbird."""
        if self.texto_plano:
            self.texto = html_a_texto(html) + "\n" + (self.texto or "")
        else:
            self.html = insertar_arriba(self.html, html)

    def cambios(self):
        """Lo que se le pasa a `compose.setComposeDetails`. Las cabeceras del hilo no van: la API no deja escribirlas
        (`hilo_cambiado`)."""
        d = {"to": self.para, "cc": self.cc, "bcc": self.cco, "replyTo": self.reply_to, "subject": self.asunto}
        if self.texto_plano:
            d["plainTextBody"] = self.texto
        else:
            d["body"] = self.html
        return d

    def hilo_cambiado(self):
        """Las cabeceras del hilo que las políticas cambiaron, `{nombre: valor}` (`None` = quitarla); vacío si
        ninguna."""
        return {k: v for k, v in self.hilo.items() if v != self._hilo_al_abrir.get(k)}


def quitar_destinatarios(borrador, patrones):
    """Saca de Para, CC y CCO a quien contenga alguno de `patrones` (dirección o nombre, sin mayúsculas). Devuelve
    los quitados. Es el mismo criterio que `quitar_destinatarios` de Outlook."""
    pats = [p.strip().lower() for p in (patrones or []) if p and p.strip()]
    if not pats:
        return []
    quitados = []
    for campo in ("para", "cc", "cco"):
        quedan = []
        for d in getattr(borrador, campo):
            if any(p in d.lower() for p in pats):
                quitados.append(d)
            else:
                quedan.append(d)
        setattr(borrador, campo, quedan)
    return quitados


def direccion(texto):
    """La dirección de un `Nombre <dir>`, en minúsculas."""
    return (email.utils.parseaddr(texto or "")[1] or (texto or "").strip()).lower()


# ------------------------------------------------------------------------------------------ borrador guardado
_SEPARA_CABECERA = re.compile(rb"\r?\n\r?\n")


def _cabecera_y_cuerpo(crudo):
    m = _SEPARA_CABECERA.search(crudo)
    return (crudo[:m.end()], crudo[m.end():]) if m else (crudo, b"")


def _partes_crudas(cuerpo, limite):
    """Los bytes de cada parte de un cuerpo multipart, sin el salto de línea que pertenece al delimitador."""
    marcas = list(re.finditer(rb"(?:\A|\r?\n)--" + re.escape(limite.encode("ascii", "surrogateescape"))
                              + rb"(--)?[ \t]*(?=\r?\n|\Z)", cuerpo))
    out = []
    for a, b in zip(marcas, marcas[1:]):
        if a.group(1):
            break
        inicio = a.end()
        salto = re.match(rb"\r?\n", cuerpo[inicio:])
        out.append(cuerpo[inicio + (salto.end() if salto else 0):b.start()])
    return out


def _cerrar_mails_adjuntos(parte, crudo):
    """Un `message/rfc822` es un adjunto indivisible: se le deja como cuerpo los bytes originales del mail adjunto,
    sin abrirlo. Así no se listan ni se tocan sus partes de adentro, y al volver a escribir el borrador salen tal cual
    entraron (`email` escribe un cuerpo de texto como está; un mail abierto lo volvería a armar)."""
    if parte.get_content_type() == "message/rfc822":
        if isinstance(parte.get_payload(), list):
            parte.set_payload(_cabecera_y_cuerpo(crudo)[1].decode("ascii", "surrogateescape"))
        return
    if not parte.is_multipart():
        return
    hijos = parte.get_payload()
    crudos = _partes_crudas(_cabecera_y_cuerpo(crudo)[1], parte.get_boundary() or "")
    if len(crudos) != len(hijos):
        if any(p.get_content_type() == "message/rfc822" for p in parte.walk()):
            raise RuntimeError("el borrador trae un mail adjunto y no se pudieron separar sus bytes: no se modifica "
                               "(se perderían los de ese mail)")
        return
    for hijo, bytes_hijo in zip(hijos, crudos):
        _cerrar_mails_adjuntos(hijo, bytes_hijo)


def leer_eml(datos):
    msg = email.message_from_bytes(datos, policy=email.policy.default)
    _cerrar_mails_adjuntos(msg, datos)
    return msg


def a_bytes(msg):
    return msg.as_bytes(policy=POLITICA_EML)


def _con_padres(msg):
    for parte in msg.iter_parts():
        yield msg, parte
        if parte.is_multipart():
            yield from _con_padres(parte)


def _nombre(parte):
    return parte.get_filename() or ("mensaje.eml" if parte.get_content_type() == "message/rfc822" else None)


def _hojas_con_nombre(msg):
    return [p for p in msg.walk() if not p.is_multipart() and _nombre(p)]


def nombres_adjuntos(msg):
    return [_nombre(p) for p in _hojas_con_nombre(msg)]


def _bytes_de(parte):
    carga = parte.get_payload()
    if parte.get_content_type() == "message/rfc822" and isinstance(carga, str):
        return carga.encode("ascii", "surrogateescape")
    return parte.get_payload(decode=True) or b""


def resumen(msg):
    """Lo que tiene que quedar igual (o cambiar a propósito) en un borrador reescrito."""
    cuerpo = parte_html(msg) or parte_texto(msg)
    return {
        "cuerpo": cuerpo.get_content().replace("\r\n", "\n").rstrip() if cuerpo is not None else "",
        "asunto": str(msg.get("Subject") or ""),
        "para": [direccion(d) for d in _lista_cabecera(msg, "To")],
        "cc": [direccion(d) for d in _lista_cabecera(msg, "Cc")],
        "cco": [direccion(d) for d in _lista_cabecera(msg, "Bcc")],
        "adjuntos": nombres_adjuntos(msg),
        "adjuntos_huellas": [hashlib.sha256(_bytes_de(p)).hexdigest() for p in _hojas_con_nombre(msg)],
        "hilo": (str(msg.get("In-Reply-To") or ""), " ".join(str(msg.get("References") or "").split())),
    }


def _lista_cabecera(msg, nombre):
    valores = msg.get_all(nombre) or []
    return [email.utils.formataddr(par) if par[0] else par[1]
            for par in email.utils.getaddresses([str(v) for v in valores]) if par[1]]


def renovar(msg):
    """Message-ID y fecha nuevos: Thunderbird no importa un mail cuyo Message-ID ya está en la carpeta. Las
    cabeceras de estado del almacén de Thunderbird (`X-Mozilla-Status*`, `X-Mozilla-Keys`) no viajan: las pone él al
    importar."""
    for interna in ("X-Mozilla-Status", "X-Mozilla-Status2", "X-Mozilla-Keys"):
        del msg[interna]
    dominio = direccion(str(msg.get("From") or "")).rpartition("@")[2] or "borrador.invalid"
    del msg["Message-ID"]
    msg["Message-ID"] = email.utils.make_msgid(domain=dominio)
    del msg["Date"]
    msg["Date"] = email.utils.format_datetime(datetime.now().astimezone())
    return msg


def parte_html(msg):
    return msg.get_body(preferencelist=("html",))


def parte_texto(msg):
    return msg.get_body(preferencelist=("plain",))


def cambiar_cuerpo(msg, html_nuevo):
    """Reemplaza el texto propio del cuerpo HTML (y del texto plano alternativo, si lo hay)."""
    p = parte_html(msg)
    if p is None:
        raise RuntimeError("el borrador es de texto plano: para cambiarlo usá --reemplazar")
    p.set_content(reemplazar_propio(p.get_content(), html_nuevo), subtype="html", charset="utf-8")
    alt = parte_texto(msg)
    if alt is not None and alt is not p:
        alt.set_content(html_a_texto(p.get_content()), charset="utf-8")


def reemplazar_literal(msg, antes, despues):
    """Un texto literal que aparece una sola vez en el cuerpo (HTML escapado, o texto plano)."""
    from html import escape
    if not antes or despues is None:
        raise ValueError("el reemplazo exige texto anterior no vacio y texto nuevo")
    p = parte_html(msg)
    if p is not None:
        html = p.get_content()
        viejo, nuevo = escape(antes, quote=False), escape(despues, quote=False)
        if html.count(viejo) != 1:
            raise RuntimeError("el texto anterior debe aparecer exactamente una vez en el HTML; "
                               "no se reemplazan textos ambiguos ni partidos por formato")
        p.set_content(html.replace(viejo, nuevo, 1), subtype="html", charset="utf-8")
        alt = parte_texto(msg)
        if alt is not None and alt is not p and alt.get_content().count(antes) == 1:
            alt.set_content(alt.get_content().replace(antes, despues, 1), charset="utf-8")
        return
    p = parte_texto(msg)
    if p is None or p.get_content().count(antes) != 1:
        raise RuntimeError("el texto anterior debe aparecer exactamente una vez en el cuerpo")
    p.set_content(p.get_content().replace(antes, despues, 1), charset="utf-8")


def cambiar_asunto(msg, asunto):
    del msg["Subject"]
    msg["Subject"] = asunto


def cambiar_destinatarios(msg, to=None, cc=None):
    if to is not None:
        del msg["To"]
        msg["To"] = ", ".join(_direcciones(to))
    if cc is not None:
        del msg["Cc"]
        lista = _direcciones(cc)
        if lista:
            msg["Cc"] = ", ".join(lista)


def cambiar_hilo(msg, cambios):
    """Escribe In-Reply-To y References (`{nombre: valor}`; `None` la quita)."""
    for nombre, valor in cambios.items():
        if nombre not in (EN_RESPUESTA_A, REFERENCIAS):
            raise ValueError(f"cabecera de hilo desconocida: {nombre!r}")
        del msg[nombre]
        if valor:
            msg[nombre] = " ".join(str(valor).split())


def agregar_adjunto(msg, ruta, nombre=None):
    nombre = nombre or os.path.basename(ruta)
    with open(ruta, "rb") as fh:
        datos = fh.read()
    tipo = mimetypes.guess_type(nombre)[0] or "application/octet-stream"
    principal, sub = tipo.split("/", 1)
    if msg.get_content_type() != "multipart/mixed":
        msg.make_mixed()
    msg.add_attachment(datos, maintype=principal, subtype=sub, filename=nombre)


def quitar_adjunto(msg, nombre):
    """Quita el único adjunto llamado exactamente `nombre` (sin distinguir mayúsculas)."""
    hallados = [(padre, p) for padre, p in _con_padres(msg)
                if not p.is_multipart() and (_nombre(p) or "").casefold() == nombre.casefold()]
    if len(hallados) != 1:
        raise RuntimeError(f"esperaba exactamente 1 adjunto llamado {nombre!r}; encontre {len(hallados)}. "
                           f"Adjuntos actuales: {nombres_adjuntos(msg)}")
    padre, parte = hallados[0]
    partes = padre.get_payload()
    for i, p in enumerate(partes):
        if p is parte:
            del partes[i]
            break
