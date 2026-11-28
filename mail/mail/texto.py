"""El armado del texto de un mail, sin ningún cliente: texto plano a HTML, destinatarios y listas.

Lo usan todos los adaptadores. El de Outlook lo vuelve a exportar con los nombres de siempre
(`redaccion.texto_a_html`, `redaccion._direcciones`).
"""
import re
import sys
from html import escape


NOTA_IA = "Este correo lo envio asistido por un agente de IA."


_URL_RE = re.compile(r'(https?://[^\s<>"]+|www\.[^\s<>"]+)')


# Markdown minimo: **negrita** -> <b>. Opt-in (el registro habitual es SIN negritas; la
# excepcion son los encabezados "Paso N" de un mail de onboarding). Sin DOTALL: el **
# tiene que abrir y cerrar en la MISMA linea -> nunca cruza un salto y no se come parrafos enteros.
_BOLD_RE = re.compile(r'\*\*(.+?)\*\*')


def _linkify(texto_escapado):
    """Convierte URLs sueltas (http/https/www) en <a href> clickeables, para UX de mail.
    Corre SOBRE texto ya escapado (escape() va antes): un & de querystring queda &amp;,
    valido dentro de href. No toca el resto del texto."""
    def _repl(m):
        url = m.group(0)
        cola = ""
        while url and url[-1] in ".,;:!?)":   # no comerse la puntuacion final pegada a la URL
            cola = url[-1] + cola
            url = url[:-1]
        if not url:
            return m.group(0)
        href = url if url.lower().startswith("http") else "https://" + url
        return f'<a href="{href}">{url}</a>{cola}'
    return _URL_RE.sub(_repl, texto_escapado)


# --- Backstop de FIRMA A MANO ---------------------------------------------------------------
# La firma la pone la HERRAMIENTA (nativa de Outlook, o la canonica en el camino SMTP): el
# cuerpo cierra en prosa y ahi termina. Un "Ana" tipeado abajo del cierre sale DUPLICADO en el
# mail real (nombre tipeado + firma corporativa tres renglones mas abajo). Esta escrito en las
# reglas de redaccion desde el principio y se cuela igual -- lo comete cualquier modelo que
# redacte, porque firmar al pie es lo natural en un mail escrito a mano y aca no lo es.
# Vive en texto_a_html a proposito: es el cuello de botella de los TRES caminos (crear/enviar de
# este modulo, el despacho atado a un sistema externo, _cuerpo_html de lectura y el armado del
# camino SMTP). Un cuerpo
# pasado ya como HTML no se chequea, igual que _aviso_verbosidad.
_CIERRE_ES = (r"(?i:saludos(?:\s+cordiales)?|abrazo|cordialmente|atentamente|"
              r"best(?:\s+regards)?|kind\s+regards|regards|cheers)")


# "gracias"/"thanks" solo valen para la variante de DOS lineas: "Gracias, Ana." en una sola linea
# suele ser un agradecimiento legitimo AL destinatario, no una firma.
_CIERRE_AMPLIO = _CIERRE_ES[:-1] + r"|gracias|muchas\s+gracias|thanks|thank\s+you)"


_NOMBRE_PROPIO = (r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+"
                  r"(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)?")


_FIRMA_INLINE = re.compile(r"^" + _CIERRE_ES + r"\s*,\s*" + _NOMBRE_PROPIO + r"\s*[.!]?$")


_SOLO_CIERRE = re.compile(r"^" + _CIERRE_AMPLIO + r"\s*[.!,]?$")


_SOLO_NOMBRE = re.compile(r"^" + _NOMBRE_PROPIO + r"\s*[.!]?$")


def _aviso_firma_a_mano(texto):
    """Aviso (NO bloqueo) si el cuerpo termina firmado a mano. Dos formas, las dos reales:
      a) el nombre solo en la ultima linea, debajo de un cierre  ("Saludos cordiales." / "Ana")
      b) el cierre y el nombre en la misma linea                 ("Saludos, Ana")"""
    lineas = [l.strip() for l in (texto or "").replace("\r\n", "\n").split("\n") if l.strip()]
    if not lineas:
        return
    ultima = lineas[-1]
    firmado = _FIRMA_INLINE.match(ultima) or (
        len(lineas) >= 2 and _SOLO_NOMBRE.match(ultima) and _SOLO_CIERRE.match(lineas[-2]))
    if firmado:
        print(f"[!] FIRMA A MANO al pie del cuerpo: \"{ultima}\"\n"
              "    La firma la pone la herramienta (nativa de Outlook / canonica en SMTP): "
              "el nombre tipeado\n"
              "    sale DUPLICADO en el mail real. El cuerpo cierra en prosa y ahi termina "
              "(\"Saludos cordiales.\",\n"
              "    en ingles \"Thanks!\" a secas). Borrar esa linea.", file=sys.stderr)


def texto_a_html(texto, nota_ia=False, linkify=True):
    """Texto plano -> HTML legible con una fuente que combina con la firma de Outlook.
    Parrafos = lineas separadas por linea en blanco; saltos simples = <br>. Las URLs sueltas
    se vuelven hipervinculos clickeables (linkify=True; UX de mail). `**texto**` -> negrita
    (markdown minimo, opt-in; el registro normal es sin negritas, salvo los encabezados Paso
    del mail de onboarding). nota_ia=True agrega el
    footer de disclosure (la practica de la casa).
    `texto` se renderiza tal cual en UTF-8: pasalo con TILDES y ¿¡ (espanol correcto).

    Avisa por stderr si el cuerpo viene FIRMADO A MANO (ver _aviso_firma_a_mano): la firma la pone
    la herramienta, no el que redacta."""
    _aviso_firma_a_mano(texto)

    def _fmt(b):
        e = escape(b)
        if linkify:
            e = _linkify(e)
        e = _BOLD_RE.sub(r"<b>\1</b>", e)   # **negrita** -> <b> (markdown minimo, opt-in)
        return e.replace("\n", "<br>\n")
    bloques = [b.strip() for b in texto.replace("\r\n", "\n").split("\n\n")]
    parr = "".join(
        "<p style='margin:0 0 10px 0'>" + _fmt(b) + "</p>"
        for b in bloques if b
    )
    if nota_ia:
        parr += ("<p style='margin:14px 0 0 0;color:#888;font-size:9pt'>--<br>\n"
                 + escape(NOTA_IA) + "</p>")
    return ('<div style="font-family:Calibri,Arial,sans-serif;font-size:11pt;color:#000">'
            + parr + "</div>")


def _lista(x):
    if x is None:
        return []
    if isinstance(x, str):
        return [s.strip() for s in x.split(",") if s.strip()] if "," in x else [x]
    return list(x)


def _direcciones(x):
    """Normaliza DESTINATARIOS a lista (casa unica; usala en vez de _lista para to/cc/bcc).

    Acepta lista, o un string con varias direcciones separadas por ';' O ','. Respeta la coma
    que va DENTRO de un display name entrecomillado ('"Perez, Ana" <ana@ejemplo.test>' es UNA sola).
    OJO -el porque de todo esto-: Outlook COM separa por PUNTO Y COMA. Un `mail.To` con comas
    puede quedar como UNA direccion sola (segun la opcion "permitir coma como separador", que
    por defecto viene APAGADA) y el mail se va a un destinatario inexistente o no sale. Por eso
    lo que se le asigna a To/CC/BCC se junta SIEMPRE con '; ' (ver `crear`). En SMTP/RFC 5322
    es al reves -la coma es el separador legal-: eso lo maneja el camino SMTP, no este modulo."""
    if x is None:
        return []
    if not isinstance(x, str):
        return [s for s in (str(i).strip() for i in x) if s]
    out, buf, comillas = [], [], False
    for ch in x:
        if ch == '"':
            comillas = not comillas
            buf.append(ch)
        elif ch in ";," and not comillas:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf).strip())
    return [s for s in out if s]
