r"""imap_local - el LADO IMAP de la regeneración de un archivo de datos de Outlook (plugin `outlook`, destino):
servidor IMAP efímero (Dovecot en WSL), subida del árbol `.eml` y vaciado. Lo usa `reconstruir pst` (y `reconstruir
imap ...`).

Por qué IMAP: `Namespace.OpenSharedItem(.eml)` no funciona en Outlook 16 (solo `.msg`). Lo que sí da ítems fieles
(enviado, leído, fecha de envío = Date al segundo, Message-ID y headers MIME, adjuntos al byte) es subir cada `.eml`
por APPEND a un IMAP local, sincronizarlo en un perfil de Outlook aparte (`outlook.perfil`) y copiar la carpeta a un
archivo de datos nuevo con `Folder.CopyTo` (eso es `outlook_regen`).

Servidor (`levantar` / `estado` / `detener`): el Dovecot 2.4 de la distro WSL `outlook.imap_efimero.distro` con la
conf armada de `imap_local/regenerado.conf.plantilla` (escucha SOLO 127.0.0.1:143, sin SSL, cualquier usuario/clave:
nada de afuera llega al puerto, por eso la clave es irrelevante). `levantar` instala la conf si difiere (sin contar
comentarios ni líneas vacías), crea el usuario de sistema y el buzón si faltan y arranca Dovecot si no está vivo. El
WSL se apaga sin un proceso vivo: `servicio()` mantiene un keepalive (`sleep`) mientras dura la corrida y lo mata al
salir (cierre garantizado). Si el puerto lo atiende OTRO servidor, rehúsa. Los nombres de la instancia (conf, pid,
logs, keepalives) salen de `outlook.imap_efimero.nombre`; el usuario de sistema, de `outlook.imap_efimero.usuario_sistema`.

Subida (`Subida`): carpetas bajo una raíz propia (`outlook.raiz_imap`: Outlook crea en el IMAP sus carpetas
especiales -- Correo no deseado, Elementos eliminados, Elementos enviados, Borrador -- y no tienen que chocar con las
del árbol), con NOMBRE IMAP SEGURO y reversible (`nombre_imap`: un nombre con `/` como 'Ventas / Norte' no puede ir
tal cual con separador `/`), SUBSCRIBE de cada una (Outlook solo muestra las suscritas), APPEND con `(\Seen)` e
INTERNALDATE = Date del mail (ahora si no tiene), reintentos que no duplican (antes de reintentar se cuenta la
carpeta) y STATUS final por carpeta. Con `sanear=True` reescribe, SOLO en la copia que se sube, los To/Cc que
`readpst` dejó en formas que Outlook toma literales (`'a@x'`, `a@x <a@x>`, `a@x; b@y`); con `convocatorias=True`, el
SUMMARY que `readpst` dejó como palabras RFC 2047 en las convocatorias enviadas (Outlook lo toma como asunto). Nunca
toca el árbol ni el store.

`vaciar` borra la raíz del árbol en el servidor (hijos primero) y la desuscribe: el correo no queda en el WSL.

Otro servidor IMAP (a futuro): `destino("host:puerto", permitir_remoto=True, cred="PREFIJO")`, credencial por el
gestor de secretos de la instalación (`archivo.secretos`: PREFIJO_USER / PREFIJO_PASS) y SSL en 993. Sin
`permitir_remoto`, solo loopback.

Nada de contenido de correo sale de acá: conteos, nombres de carpeta y rutas. Importar este módulo no tiene efectos:
lee la configuración ya registrada y no abre nada.
"""
import collections
import contextlib
import datetime
import email.parser
import email.policy
import email.utils
import hashlib
import imaplib
import ipaddress
import re
import socket
import subprocess
import time
import uuid
from email.utils import formataddr, getaddresses
from pathlib import Path

from archivo import config, plantillas, secretos, textos
from archivo.errores import ConfigError
from archivo.nucleo import headers


def _cfg(clave, defecto):
    """El valor de `clave`, o `defecto` si la clave todavía no existe en `archivo.config` (pedido P6-a-T2)."""
    if clave not in config.CLAVES:
        return defecto
    return config.valor(clave, defecto)


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


class PlantillaArmada:
    """Una plantilla del plugin vista como el archivo que reemplaza: `read_text()` da el texto ARMADO con la
    configuración vigente (CONTRATO §2.5); `ruta` es la plantilla. Así `CONF_LOCAL` y `PRF_LOCAL` siguen leyéndose
    como antes, sin escribir nada al importar."""

    def __init__(self, ruta):
        self.ruta = Path(ruta)
        self.name = self.ruta.name

    def is_file(self):
        return self.ruta.is_file()

    exists = is_file

    def read_text(self, encoding="utf-8", errors=None):
        return plantillas.leer(self.ruta)

    def __fspath__(self):
        return str(self.ruta)

    def __str__(self):
        return str(self.ruta)

    def __repr__(self):
        return f"PlantillaArmada({str(self.ruta)!r})"


HERE = Path(__file__).resolve().parent
CONF_LOCAL = PlantillaArmada(HERE / "imap_local" / "regenerado.conf.plantilla")
PRF_LOCAL = PlantillaArmada(HERE / "imap_local" / "regenerado.prf.plantilla")

DISTRO = config.valor("outlook.imap_efimero.distro", None)
_NOMBRE = _cfg("outlook.imap_efimero.nombre", "regenerado")
CONF_REMOTA = f"/etc/dovecot/{_NOMBRE}.conf"
PID_MAESTRO = f"/run/dovecot-{_NOMBRE}/master.pid"
BUZON_RAIZ = config.valor("outlook.imap_efimero.raiz", "/srv/regenerado")
USUARIO_SISTEMA = _cfg("outlook.imap_efimero.usuario_sistema", "regenerado")
KEEPALIVE_PID = f"/run/{_NOMBRE}-keepalive-{{tag}}.pid"
_KEEPALIVES = KEEPALIVE_PID.format(tag="*")
_LOG_ARRANQUE = f"/var/log/dovecot-{_NOMBRE}.arranque.log"

HOST = "127.0.0.1"
PUERTO = 143
USUARIO_F8 = config.valor("outlook.usuario", "regenerado")  # passdb static nopassword en loopback: no protegen nada
CLAVE_F8 = config.valor("outlook.clave", "x")
RAIZ_IMAP = config.valor("outlook.raiz_imap", "Regenerado")
SEPARADOR = "/"
TIMEOUT_IMAP = 120

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ErrorIMAP(Exception):
    """El lado IMAP no quedó como tenía que quedar (servidor, subida, vaciado): se corta."""


# =========================================================================================
# Nombres de carpeta IMAP: seguros y reversibles
# =========================================================================================

_SEGUROS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 -_.,;'()!@+")
_ESCAPE = "="
_RE_ESCAPE = re.compile(r"=([0-9A-F]{2})")


def nombre_imap(nombre):
    r"""Nombre de carpeta de Outlook -> nombre IMAP SEGURO y reversible (`nombre_desde_imap`): solo ASCII de
    un conjunto conservador; todo lo demás -- `/` (el separador), `%` y `*` (comodines de LIST), `&` (el
    escape UTF-7 de IMAP), `"` y `\` (comillas), `~`, `#`, acentos -- va como `=XX` por byte UTF-8, igual que
    el propio `=`. También el punto o espacio del borde. Queda legible: 'Ventas / Norte' -> 'Ventas =2F Norte'.
    Como no hay nada fuera de ASCII, ni el servidor ni Outlook tienen que codificar UTF-7."""
    if not nombre:
        raise ErrorIMAP("una carpeta sin nombre no se puede subir")
    partes = []
    for i, ch in enumerate(nombre):
        borde = (i == 0 or i == len(nombre) - 1) and ch in " ."
        if ch in _SEGUROS and not borde:
            partes.append(ch)
        else:
            partes.append("".join(f"={b:02X}" for b in ch.encode("utf-8")))
    salida = "".join(partes)
    if len(salida.encode("ascii")) > 255:
        raise ErrorIMAP(f"el nombre IMAP pasa de 255 bytes: {nombre[:40]!r}…")
    return salida


def nombre_desde_imap(nombre):
    """Inversa exacta de `nombre_imap`. Un `=` que no sea `=XX` o bytes que no son UTF-8 -> ValueError (el
    nombre no lo puso esta subida: no se adivina)."""
    salida, i = bytearray(), 0
    while i < len(nombre):
        ch = nombre[i]
        if ch == _ESCAPE:
            m = _RE_ESCAPE.match(nombre, i)
            if not m:
                raise ValueError(f"escape inválido en el nombre IMAP {nombre!r}")
            salida.append(int(m.group(1), 16))
            i += 3
        else:
            salida.extend(ch.encode("utf-8"))
            i += 1
    return salida.decode("utf-8", errors="strict")


def ruta_imap(raiz, niveles):
    """Nombre IMAP completo de una carpeta del árbol: `<raiz>/<nivel>/<nivel>…` con cada nivel seguro."""
    if not niveles:
        raise ErrorIMAP("una carpeta sin niveles no se puede subir")
    return SEPARADOR.join([raiz] + [nombre_imap(n) for n in niveles])


def _q(nombre):
    return '"' + nombre.replace("\\", "\\\\").replace('"', '\\"') + '"'


# =========================================================================================
# Lo que se sube: INTERNALDATE y saneo de destinatarios (solo en la copia)
# =========================================================================================

def internaldate(datos, ahora=None):
    """(datetime con zona, sin_fecha). Date del mail (naive = UTC, mismo criterio que `ingerir._fecha_utc`);
    sin Date legible, `ahora` (la hora de la subida) y `sin_fecha=True`."""
    msg = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(datos)
    valor = headers.valor_header(msg, "Date")
    dt = None
    if valor:
        try:
            dt = email.utils.parsedate_to_datetime(valor)
        except Exception:
            dt = None
    if dt is None:
        return (ahora or datetime.datetime.now(datetime.timezone.utc)), True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt, False


_RE_VALIDA = headers._RE_VALIDA
_RE_FIN_HEADERS = re.compile(rb"\r?\n\r?\n")
_CAMPOS_SANEABLES = (b"to", b"cc")


def _es_limpio(texto):
    """True si el valor ya es una lista RFC 5322 que Outlook lee bien: sin `;` y con cada dirección válida
    tal cual (sin comillas simples pegadas, sin la forma `a@x <a@x>` que `getaddresses` no entiende)."""
    if ";" in texto:
        return False
    pares = getaddresses([texto])
    return bool(pares) and all(_RE_VALIDA.match(addr or "") for _n, addr in pares)


def limpiar_direcciones(texto):
    """Valor To/Cc de `readpst` -> lista RFC limpia, o None si ya está limpio o no hay nada que rescatar.
    Conserva el nombre visible cuando es un nombre de verdad (no la propia dirección)."""
    t = (texto or "").strip()
    if not t or _es_limpio(t):
        return None
    segmentos = t.split(";") if ";" in t else [t]
    partes = []
    for seg in segmentos:
        if not seg.strip():
            continue
        pares = getaddresses([seg])
        crudas = [(n, (a or "").strip().strip("'\"").strip()) for n, a in pares]
        if crudas and all(_RE_VALIDA.match(a) for _n, a in crudas):
            for nombre, addr in crudas:
                nombre = headers.decodificar(nombre).strip().strip("'\"").strip()
                partes.append(("" if nombre.lower() == addr.lower() or "@" in nombre else nombre, addr))
        else:
            partes.extend(("", a) for a in headers.direcciones_de_texto(seg))
    if not partes or not all(a.isascii() for _n, a in partes):
        return None     # nada que rescatar, o una dirección no ASCII (SMTPUTF8): se deja como vino
    return [formataddr(p, charset="utf-8") for p in partes]


def sanear_destinatarios(datos):
    """(bytes, n_headers). Reescribe SOLO los headers To/Cc con formas de `readpst`, cirugía a nivel de bytes
    en el bloque de headers: el resto del mensaje (otros headers, cuerpo, adjuntos) queda byte a byte igual."""
    m = _RE_FIN_HEADERS.search(datos)
    if not m:
        return datos, 0
    bloque, resto = datos[:m.start()], datos[m.start():]
    pliegue = b",\r\n " if m.group(0).startswith(b"\r") else b",\n "   # mismo fin de línea que el mensaje
    logicos = []
    for linea in bloque.split(b"\n"):
        if logicos and linea[:1] in (b" ", b"\t"):
            logicos[-1].append(linea)
        else:
            logicos.append([linea])
    n = 0
    salida = []
    for fisicas in logicos:
        nombre, sep, _ = fisicas[0].partition(b":")
        if sep and nombre.strip().lower() in _CAMPOS_SANEABLES:
            crudo = b"".join(l.rstrip(b"\r") for l in fisicas).partition(b":")[2]
            try:
                texto = crudo.decode("utf-8")
            except UnicodeDecodeError:
                texto = crudo.decode("cp1252", errors="replace")
            nuevas = limpiar_direcciones(texto)
            if nuevas:
                fin = b"\r" if fisicas[-1].endswith(b"\r") else b""   # el \n lo pone el join de abajo
                salida.append(nombre + b": " + pliegue.join(x.encode("ascii") for x in nuevas) + fin)
                n += 1
                continue
        salida.extend(fisicas)
    if not n:
        return datos, 0
    return b"\n".join(salida) + resto, n


_RE_PALABRAS_CODIFICADAS = re.compile(r"\s*(=\?[^?\s]+\?[QqBb]\?[^?\s]*\?=\s*)+\Z")
_RE_BOUNDARY = re.compile(rb'boundary\s*=\s*(?:"([^"\r\n]+)"|([^\s;"]+))', re.I)
_RE_SUMMARY = re.compile(rb"SUMMARY[;:]", re.I)
_CTE_IDENTIDAD = (None, "7bit", "8bit", "binary")


def es_palabra_codificada(texto):
    """True si `texto` es SOLO palabras RFC 2047 ('=?utf-8?B?…?=', una o varias): lo que `readpst` deja en
    el SUMMARY de una convocatoria ENVIADA en vez del texto."""
    return bool(texto) and bool(_RE_PALABRAS_CODIFICADAS.match(texto))


def _escape_ical(texto):
    """Escape de un valor TEXT de RFC 5545 (`\\`, `;`, `,` y saltos de línea)."""
    return (texto.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _plegar_ical(linea, eol):
    """Línea iCalendar en tramos de hasta 75 octetos (continuación = fin de línea + espacio), sin partir un
    carácter UTF-8."""
    tramos, limite = [], 75
    while len(linea) > limite:
        corte = limite
        while corte > 1 and (linea[corte] & 0xC0) == 0x80:
            corte -= 1
        tramos.append(linea[:corte])
        linea, limite = linea[corte:], 74
    tramos.append(linea)
    return (eol + b" ").join(tramos)


def _cabecera_parte(lineas):
    msg = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(b"\n".join(lineas) + b"\n\n")
    cte = headers.valor_header(msg, "Content-Transfer-Encoding").strip().lower() or None
    return msg.get_content_type(), cte, msg.get_content_charset() or "utf-8"


def sanear_convocatorias(datos):
    """(bytes, n_lineas). En cada parte `text/calendar` (sin base64/QP), un `SUMMARY` cuyo valor es SOLO
    palabras RFC 2047 sin decodificar -- lo que `readpst` escribe en las convocatorias ENVIADAS -- se reescribe
    con el texto decodificado (escape y plegado de RFC 5545, en el charset de la parte): Outlook toma ese
    SUMMARY como asunto de la convocatoria y sin esto el PST la muestra ilegible. Cirugía a nivel de líneas:
    todo lo demás (headers, otras partes, adjuntos, las demás líneas del calendario) queda byte a byte; un
    SUMMARY legible no se toca. Solo en la copia que se sube: nunca en el árbol ni en el store."""
    if not re.search(rb"text/calendar", datos, re.I) or not _RE_SUMMARY.search(datos):
        return datos, 0
    delimitadores = {b"--" + (m.group(1) or m.group(2)) for m in _RE_BOUNDARY.finditer(datos)}
    lineas = datos.split(b"\n")
    salida, cabecera, n = [], [], 0
    en_cabecera, calendario, charset = True, False, "utf-8"
    i = 0
    while i < len(lineas):
        linea = lineas[i]
        limpia = linea.rstrip(b"\r")
        if en_cabecera:
            salida.append(linea)
            if limpia == b"":
                tipo, cte, charset = _cabecera_parte(cabecera)
                calendario = tipo == "text/calendar" and cte in _CTE_IDENTIDAD
                en_cabecera, cabecera = False, []
            else:
                cabecera.append(limpia)
            i += 1
            continue
        delim = limpia.rstrip()
        if delim in delimitadores or (delim.endswith(b"--") and delim[:-2] in delimitadores):
            salida.append(linea)
            en_cabecera = not delim.endswith(b"--") or delim in delimitadores
            calendario = False
            i += 1
            continue
        if calendario and _RE_SUMMARY.match(limpia):
            j = i + 1
            while j < len(lineas) and lineas[j][:1] in (b" ", b"\t"):
                j += 1
            logica = b"".join(x.rstrip(b"\r")[(1 if k else 0):] for k, x in enumerate(lineas[i:j]))
            nombre, _sep, valor = logica.partition(b":")
            try:
                texto = valor.decode(charset)
                if es_palabra_codificada(texto):
                    nuevo = nombre + b":" + _escape_ical(headers.decodificar_como_cliente(texto.strip())).encode(charset)
                    eol = b"\r" if linea.endswith(b"\r") else b""
                    salida.append(_plegar_ical(nuevo, eol + b"\n") + eol)
                    n += 1
                    i = j
                    continue
            except (LookupError, UnicodeError):
                pass
        salida.append(linea)
        i += 1
    if not n:
        return datos, 0
    return b"\n".join(salida), n


# =========================================================================================
# Conexión (loopback por defecto; otro servidor solo con permiso explícito)
# =========================================================================================

class Destino:
    def __init__(self, host, puerto, usuario, clave, ssl, loopback):
        self.host, self.puerto, self.usuario, self.clave = host, puerto, usuario, clave
        self.ssl, self.loopback = ssl, loopback

    def __repr__(self):
        return f"Destino({self.host}:{self.puerto}, ssl={self.ssl}, loopback={self.loopback})"


def _es_loopback(host):
    try:
        return ipaddress.ip_address(socket.gethostbyname(host)).is_loopback
    except (OSError, ValueError):
        return False


def destino(texto=None, permitir_remoto=False, cred=None):
    """`host:puerto` (default 127.0.0.1:143) -> Destino. Loopback: usuario/clave fijos del perfil (irrelevantes).
    Otro host: rehúsa sin `permitir_remoto`; con él exige `cred` (prefijo del gestor de secretos) y usa SSL en 993."""
    host, puerto = HOST, PUERTO
    if texto:
        host, _, p = texto.rpartition(":") if ":" in texto else (texto, "", "")
        host = host or HOST
        try:
            puerto = int(p) if p else PUERTO
        except ValueError:
            raise ErrorIMAP(f"--imap tiene que ser host:puerto, no {texto!r}") from None
    loopback = _es_loopback(host)
    if loopback and not cred:
        return Destino(host, puerto, USUARIO_F8, CLAVE_F8, False, True)
    if not loopback and not permitir_remoto:
        raise ErrorIMAP(f"{host}:{puerto} no es loopback: subir correo a otro servidor IMAP exige "
                        "--permitir-imap-remoto " + _texto("imap_local.con_credencial",
                                                           "(y --cred-imap con la credencial del gestor de secretos)"))
    if not cred:
        raise ErrorIMAP(_texto("imap_local.remoto_sin_credencial",
                               "un IMAP que no es el local de la regeneración necesita --cred-imap PREFIJO "
                               "(secretos PREFIJO_USER / PREFIJO_PASS)"))
    usuario = (secretos.obtener(cred + "_USER") or "").strip()
    clave = secretos.obtener(cred + "_PASS")
    if not usuario or not clave:
        raise ErrorIMAP(_texto("imap_local.sin_credenciales", "[{cred}] sin credenciales en el gestor de secretos",
                               cred=cred))
    return Destino(host, puerto, usuario, clave, puerto == 993, loopback)


def conectar(dest, timeout=TIMEOUT_IMAP):
    """Conexión IMAP autenticada contra `dest`."""
    if dest.ssl:
        im = imaplib.IMAP4_SSL(dest.host, dest.puerto, timeout=timeout)
    else:
        im = imaplib.IMAP4(dest.host, dest.puerto, timeout=timeout)
    im.login(dest.usuario, dest.clave)
    return im


_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?P<sep>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.*)$')


def _sin_comillas(nombre):
    n = nombre.strip()
    if len(n) >= 2 and n.startswith('"') and n.endswith('"'):
        n = re.sub(r'\\(.)', r"\1", n[1:-1])
    return n


def listar(im, patron, lsub=False):
    """[(nombre, flags)] de LIST (o LSUB) con `patron`. Tolera nombres que el servidor manda como literal."""
    typ, datos = (im.lsub if lsub else im.list)('""', _q(patron))
    if typ != "OK":
        raise ErrorIMAP(f"{'LSUB' if lsub else 'LIST'} {patron!r} falló: {typ}")
    out = []
    for linea in datos or ():
        if linea is None:
            continue
        if isinstance(linea, tuple):
            cabeza = linea[0].decode("utf-8", "replace") if isinstance(linea[0], bytes) else linea[0]
            nombre = linea[1].decode("utf-8", "replace") if isinstance(linea[1], bytes) else linea[1]
            m = _LIST_RE.match(re.sub(r"\{\d+\}$", '""', cabeza))
            if m:
                out.append((nombre, m.group("flags")))
            continue
        texto = linea.decode("utf-8", "replace") if isinstance(linea, bytes) else linea
        m = _LIST_RE.match(texto)
        if m:
            out.append((_sin_comillas(m.group("name")), m.group("flags")))
    return out


def separador(im):
    """Separador jerárquico del servidor (LIST "" "")."""
    typ, datos = im.list('""', '""')
    if typ != "OK" or not datos or not datos[0]:
        raise ErrorIMAP("LIST \"\" \"\" no devolvió el separador")
    texto = datos[0].decode("utf-8", "replace") if isinstance(datos[0], bytes) else datos[0]
    m = _LIST_RE.match(texto)
    if not m or m.group("sep") == "NIL":
        raise ErrorIMAP(f"respuesta de LIST sin separador: {texto[:80]!r}")
    return _sin_comillas(m.group("sep"))


def contar(im, nombre):
    """Mensajes de una carpeta por STATUS (no la selecciona)."""
    typ, datos = im.status(_q(nombre), "(MESSAGES)")
    if typ != "OK" or not datos or not datos[0]:
        raise ErrorIMAP(f"STATUS de {nombre!r} falló: {typ}")
    texto = datos[0].decode("utf-8", "replace") if isinstance(datos[0], bytes) else str(datos[0])
    m = re.search(r"MESSAGES (\d+)", texto)
    if not m:
        raise ErrorIMAP(f"STATUS de {nombre!r} sin MESSAGES")
    return int(m.group(1))


def _validar_raiz(raiz):
    if not raiz or raiz.upper() == "INBOX" or any(c in raiz for c in "%*\"\\/") or nombre_imap(raiz) != raiz:
        raise ErrorIMAP(f"raíz IMAP inválida: {raiz!r} (un solo nivel, ASCII seguro, nunca INBOX)")


def vaciar(im, raiz=RAIZ_IMAP):
    """Borra la raíz del árbol regenerado y todo lo que cuelga (hijos primero) y la desuscribe. Devuelve la
    cantidad de carpetas borradas. Después relee: si queda algo, error. Solo toca `raiz` y `raiz/…`."""
    _validar_raiz(raiz)
    propias = lambda n: n == raiz or n.startswith(raiz + SEPARADOR)  # noqa: E731
    nombres = {n for n, _f in listar(im, raiz) + listar(im, raiz + SEPARADOR + "*") if propias(n)}
    suscritas = {n for n, _f in listar(im, raiz, lsub=True) + listar(im, raiz + SEPARADOR + "*", lsub=True)
                 if propias(n)}
    for n in sorted(nombres, key=lambda s: (-s.count(SEPARADOR), s)):
        im.unsubscribe(_q(n))
        typ, resp = im.delete(_q(n))
        if typ != "OK":
            raise ErrorIMAP(f"DELETE {n!r} falló: {resp!r}")
    for n in suscritas - nombres:
        im.unsubscribe(_q(n))
    quedan = [n for n, _f in listar(im, raiz) + listar(im, raiz + SEPARADOR + "*") if propias(n)]
    if quedan:
        raise ErrorIMAP(f"después de vaciar quedan {len(quedan)} carpeta(s) bajo {raiz!r}")
    return len(nombres)


# =========================================================================================
# Subida
# =========================================================================================

class Subida:
    """Sube un plan `{"carpetas": [ruta IMAP…], "items": [{"ruta_imap", "archivo", "sha256"}…]}`.
    `fabrica()` devuelve una conexión IMAP autenticada (se vuelve a llamar para reconectar)."""

    def __init__(self, fabrica, raiz=RAIZ_IMAP, reintentos=3, espera=2.0, dormir=time.sleep, progreso=None,
                 ahora=None):
        _validar_raiz(raiz)
        self.fabrica, self.raiz, self.max_reintentos, self.espera = fabrica, raiz, reintentos, espera
        self.dormir, self.progreso, self.ahora = dormir, progreso, ahora
        self.im = None
        self.reintentos = 0

    def _conexion(self):
        if self.im is None:
            self.im = self.fabrica()
        return self.im

    def _reconectar_despues(self):
        """Suelta la conexión rota: la próxima operación abre una nueva (`fabrica()`)."""
        viejo, self.im = self.im, None
        if viejo is not None:
            with contextlib.suppress(Exception):
                viejo.shutdown()

    def cerrar(self):
        if self.im is not None:
            with contextlib.suppress(Exception):
                self.im.logout()
            self.im = None

    def preparar_carpetas(self, rutas):
        """Crea la raíz y cada carpeta (padres primero) y las SUSCRIBE. Rehúsa si alguna ya tiene mensajes:
        la subida va sobre una raíz vacía (vaciar antes)."""
        im = self._conexion()
        sep = separador(im)
        if sep != SEPARADOR:
            raise ErrorIMAP(f"el servidor usa el separador {sep!r}, no {SEPARADOR!r} (¿es {_el_servidor()}?)")
        existentes = {n for n, _f in listar(im, self.raiz) + listar(im, self.raiz + SEPARADOR + "*")}
        todas = sorted({self.raiz} | set(rutas), key=lambda s: (s.count(SEPARADOR), s))
        for r in todas:
            if r != self.raiz and not r.startswith(self.raiz + SEPARADOR):
                raise ErrorIMAP(f"la carpeta {r!r} no cuelga de la raíz {self.raiz!r}")
            padre = r.rpartition(SEPARADOR)[0]
            if padre and padre not in todas and padre not in existentes:
                raise ErrorIMAP(f"falta el padre de {r!r} en el plan")
            if r in existentes:
                if contar(im, r):
                    raise ErrorIMAP(f"la carpeta IMAP {r!r} ya tiene mensajes: vaciar antes de subir")
            else:
                typ, resp = im.create(_q(r))
                if typ != "OK":
                    raise ErrorIMAP(f"CREATE {r!r} falló: {resp!r}")
            typ, resp = im.subscribe(_q(r))
            if typ != "OK":
                raise ErrorIMAP(f"SUBSCRIBE {r!r} falló: {resp!r}")
        return len(todas)

    def append(self, ruta, datos, fecha, ya_subidos):
        """APPEND con `(\\Seen)` e INTERNALDATE. Ante un corte de conexión reconecta y CUENTA la carpeta antes
        de reintentar: si el mensaje llegó, no se vuelve a subir; si la cuenta no es la esperada, se corta
        (nunca se reintenta a ciegas: duplicaría)."""
        for intento in range(self.max_reintentos + 1):
            try:
                im = self._conexion()
                if intento:                      # después de un corte: ¿llegó el que se estaba subiendo?
                    n = contar(im, ruta)
                    if n == ya_subidos + 1:
                        return
                    if n != ya_subidos:
                        raise ErrorIMAP(f"{ruta!r} tiene {n} mensajes y se esperaban {ya_subidos}: no se "
                                        "reintenta a ciegas")
                typ, resp = im.append(_q(ruta), r"(\Seen)", imaplib.Time2Internaldate(fecha), datos)
            except (imaplib.IMAP4.abort, OSError) as e:
                self.reintentos += 1
                self._reconectar_despues()
                if intento == self.max_reintentos:
                    raise ErrorIMAP(f"APPEND a {ruta!r} falló {intento + 1} veces ({type(e).__name__})") from None
                self.dormir(self.espera * (intento + 1))
                continue
            if typ != "OK":
                raise ErrorIMAP(f"APPEND a {ruta!r} rechazado: {resp!r}")
            return

    def subir(self, plan, sanear=True, leer=None, convocatorias=True):
        """Sube el plan y verifica por STATUS que cada carpeta tenga exactamente lo que le toca. Cada `.eml` se
        relee del árbol y su SHA-256 tiene que ser el del manifiesto (no se sube algo que no es lo verificado).
        `sanear`: To/Cc de readpst; `convocatorias`: SUMMARY sin decodificar (los dos, solo en la copia
        que se sube). Devuelve el resumen (solo conteos)."""
        leer = leer or (lambda ruta: Path(ruta).read_bytes())
        t0 = time.monotonic()
        n_carpetas = self.preparar_carpetas(plan["carpetas"])
        por_carpeta = collections.Counter()
        res = collections.Counter()
        total = len(plan["items"])
        for i, it in enumerate(plan["items"], 1):
            datos = leer(it["archivo"])
            if hashlib.sha256(datos).hexdigest() != it["sha256"]:
                raise ErrorIMAP(f"el .eml del árbol no coincide con el manifiesto: {it['archivo']}")
            if sanear:
                datos, n = sanear_destinatarios(datos)
                if n:
                    res["saneados_mensajes"] += 1
                    res["saneados_headers"] += n
            if convocatorias:
                datos, n = sanear_convocatorias(datos)
                if n:
                    res["saneados_convocatorias"] += 1
                    res["saneados_summary"] += n
            fecha, sin_fecha = internaldate(datos, self.ahora)
            res["sin_fecha"] += sin_fecha
            self.append(it["ruta_imap"], datos, fecha, por_carpeta[it["ruta_imap"]])
            por_carpeta[it["ruta_imap"]] += 1
            res["bytes"] += len(datos)
            if self.progreso and (i % 250 == 0 or i == total):
                self.progreso(f"  subida IMAP: {i}/{total} mensajes")
        im = self._conexion()
        distintas = []
        for r in sorted({self.raiz} | set(plan["carpetas"])):
            n = contar(im, r)
            if n != por_carpeta.get(r, 0):
                distintas.append((r, por_carpeta.get(r, 0), n))
        if distintas:
            r, esp, n = distintas[0]
            raise ErrorIMAP(f"{len(distintas)} carpeta(s) IMAP no tienen lo subido (primera {r!r}: {esp} subidos, "
                            f"{n} en el servidor)")
        return {"mensajes": total, "carpetas": n_carpetas, "bytes": res["bytes"],
                "saneados_mensajes": res["saneados_mensajes"], "saneados_headers": res["saneados_headers"],
                "saneados_convocatorias": res["saneados_convocatorias"], "saneados_summary": res["saneados_summary"],
                "sin_fecha_internaldate_ahora": res["sin_fecha"], "reintentos": self.reintentos,
                "segundos": round(time.monotonic() - t0, 1)}


# =========================================================================================
# Servidor: Dovecot aislado en WSL
# =========================================================================================

def _el_servidor():
    """Cómo se nombra el IMAP efímero en los mensajes (`imap_local.el_servidor`)."""
    return _texto("imap_local.el_servidor", "el IMAP local de la regeneración")


def _wsl(args, entrada=None, timeout=120, distro=DISTRO):
    """(rc, stdout, stderr) de un comando en la distro, como root, SIN pasar por el shell por defecto
    (`--exec`: los argumentos llegan tal cual)."""
    if not distro:
        raise ConfigError("Falta la clave de configuración outlook.imap_efimero.distro")
    r = subprocess.run(["wsl", "-d", distro, "-u", "root", "--exec", *args], input=entrada,
                       capture_output=True, timeout=timeout, creationflags=_SIN_VENTANA)
    return (r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"))


def _sh(script, distro=DISTRO, timeout=120):
    """Script de `sh` por stdin (`sh -s`): sin comillas que escapar a través de wsl.exe."""
    return _wsl(["sh", "-s"], entrada=script.encode("utf-8"), timeout=timeout, distro=distro)


_popen = subprocess.Popen


def conf_normalizada(texto):
    """Líneas con contenido, sin comentarios ni espacios de borde: dos confs iguales así son la misma conf."""
    return [l.strip() for l in (texto or "").replace("\r\n", "\n").split("\n")
            if l.strip() and not l.strip().startswith("#")]


def conf_local():
    return CONF_LOCAL.read_text(encoding="utf-8").replace("\r\n", "\n")


def escucha(host=HOST, puerto=PUERTO, timeout=3.0):
    """Saludo IMAP del puerto (una línea) o None si nadie atiende."""
    try:
        with socket.create_connection((host, puerto), timeout=timeout) as s:
            s.settimeout(timeout)
            return s.recv(512).decode("utf-8", "replace").strip()
    except OSError:
        return None


_SCRIPT_ESTADO = f"""
command -v dovecot >/dev/null 2>&1 && echo dovecot=1 || echo dovecot=0
id -u {USUARIO_SISTEMA} >/dev/null 2>&1 && echo usuario=1 || echo usuario=0
test -d {BUZON_RAIZ} && echo buzon=1 || echo buzon=0
if [ -s {PID_MAESTRO} ] && kill -0 "$(cat {PID_MAESTRO})" 2>/dev/null; then echo vivo=1; else echo vivo=0; fi
echo keepalives=$(ls {_KEEPALIVES} 2>/dev/null | wc -l)
"""


def estado(distro=DISTRO):
    """Foto del servidor sin cambiar nada: dovecot instalado, usuario y buzón, el Dovecot de la instancia vivo, conf al día,
    keepalives, y quién atiende el puerto."""
    rc, salida, err = _sh(_SCRIPT_ESTADO, distro=distro)
    if rc != 0:
        raise ErrorIMAP(f"no pude consultar la distro {distro!r} (rc {rc}): {err.strip()[:200]}")
    valores = dict(l.split("=", 1) for l in salida.split() if "=" in l)
    rc_conf, remota, _ = _wsl(["cat", CONF_REMOTA], distro=distro)
    return {
        "distro": distro,
        "dovecot": valores.get("dovecot") == "1",
        "usuario": valores.get("usuario") == "1",
        "buzon": valores.get("buzon") == "1",
        "vivo": valores.get("vivo") == "1",
        "keepalives": int(valores.get("keepalives") or 0),
        "conf_instalada": rc_conf == 0,
        "conf_al_dia": rc_conf == 0 and conf_normalizada(remota) == conf_normalizada(conf_local()),
        "saludo": escucha(),
    }


def _detener_maestro(distro=DISTRO):
    _sh(f'[ -s {PID_MAESTRO} ] && kill "$(cat {PID_MAESTRO})" 2>/dev/null; exit 0', distro=distro)


def levantar(distro=DISTRO, esperar_s=30, dormir=time.sleep):
    """Deja el Dovecot de la instancia atendiendo 127.0.0.1:143 con la conf del plugin. Idempotente. Devuelve
    {"acciones": [...], "saludo"}. No instala paquetes: si falta Dovecot, lo dice."""
    est = estado(distro)
    if not est["dovecot"]:
        raise ErrorIMAP(f"Dovecot no está instalado en la distro {distro!r}: "
                        f"`wsl -d {distro} -u root -- apt-get install -y dovecot-imapd` (no se instala solo)")
    acciones = []
    if not est["conf_al_dia"]:
        rc, _o, err = _wsl(["sh", "-c", f"cat > {CONF_REMOTA}.nuevo && mv {CONF_REMOTA}.nuevo {CONF_REMOTA}"],
                           entrada=conf_local().encode("utf-8"), distro=distro)
        if rc != 0:
            raise ErrorIMAP(f"no pude instalar {CONF_REMOTA}: {err.strip()[:200]}")
        acciones.append("conf instalada")
    if not est["usuario"] or not est["buzon"]:
        rc, _o, err = _sh(f"""set -e
id -u {USUARIO_SISTEMA} >/dev/null 2>&1 || useradd --system --no-create-home --home-dir {BUZON_RAIZ} \
  --shell /usr/sbin/nologin {USUARIO_SISTEMA}
install -d -o {USUARIO_SISTEMA} -g {USUARIO_SISTEMA} -m 0700 {BUZON_RAIZ}
""", distro=distro)
        if rc != 0:
            raise ErrorIMAP(_texto("imap_local.sin_usuario", "no pude crear el usuario/buzón de la regeneración: "
                                   "{error}", error=err.strip()[:200]))
        acciones.append("usuario y buzón creados")
    vivo = est["vivo"]
    if vivo and "conf instalada" in acciones:
        _detener_maestro(distro)
        vivo = False
        acciones.append("dovecot detenido (conf nueva)")
        for _ in range(int(esperar_s)):
            if not escucha():
                break
            dormir(1)
    if not vivo:
        ajeno = escucha()
        if ajeno:
            raise ErrorIMAP(f"el puerto {PUERTO} de loopback ya lo atiende OTRO servidor ({ajeno[:60]!r}), no "
                            f"{_el_servidor()}: no se sigue")
        rc, salida, err = _sh(f"dovecot -c {CONF_REMOTA} </dev/null >{_LOG_ARRANQUE} 2>&1; "
                              "echo rc=$?", distro=distro)
        if "rc=0" not in salida:
            raise ErrorIMAP(f"dovecot -c {CONF_REMOTA} no arrancó ({salida.strip()[-80:]!r}); ver "
                            f"{_LOG_ARRANQUE} en la distro")
        acciones.append("dovecot arrancado")
    saludo = None
    for _ in range(int(esperar_s)):
        saludo = escucha()
        if saludo:
            break
        dormir(1)
    if not saludo or not saludo.startswith("* OK"):
        raise ErrorIMAP(f"{_el_servidor()} no atiende {HOST}:{PUERTO} (saludo {saludo!r})")
    im = conectar(destino())
    try:
        sep = separador(im)
    finally:
        with contextlib.suppress(Exception):
            im.logout()
    if sep != SEPARADOR:
        raise ErrorIMAP(f"el servidor de {HOST}:{PUERTO} usa el separador {sep!r}: no es {_el_servidor()}")
    return {"acciones": acciones, "saludo": saludo}


class Keepalive:
    """`sleep` dentro de la distro para que el WSL no se apague a mitad de corrida. `cerrar()` lo mata (por su
    pid dentro de la distro y el wsl.exe de este lado); el `sleep` tiene además tope propio (`segundos`)."""

    def __init__(self, segundos, distro=DISTRO):
        self.segundos, self.distro = int(segundos), distro
        self.tag = uuid.uuid4().hex[:12]
        self.proc = None

    @property
    def pidfile(self):
        return KEEPALIVE_PID.format(tag=self.tag)

    def iniciar(self, esperar_s=20, dormir=time.sleep):
        self.proc = _popen(["wsl", "-d", self.distro, "-u", "root", "--exec", "sh", "-c",
                            f"echo $$ > {self.pidfile}; exec sleep {self.segundos}"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=_SIN_VENTANA)
        for _ in range(int(esperar_s)):
            rc, _o, _e = _wsl(["test", "-s", self.pidfile], distro=self.distro)
            if rc == 0:
                return self
            dormir(1)
        self.cerrar()
        raise ErrorIMAP("el keepalive del WSL no arrancó")

    def cerrar(self):
        with contextlib.suppress(Exception):
            _sh(f'[ -s {self.pidfile} ] && kill "$(cat {self.pidfile})" 2>/dev/null; rm -f {self.pidfile}; exit 0',
                distro=self.distro)
        if self.proc is not None:
            with contextlib.suppress(Exception):
                self.proc.terminate()
                self.proc.wait(timeout=10)
            self.proc = None


def detener(distro=DISTRO):
    """Detiene el Dovecot de la instancia y todo keepalive que haya quedado."""
    _sh(f"""[ -s {PID_MAESTRO} ] && kill "$(cat {PID_MAESTRO})" 2>/dev/null
for f in {_KEEPALIVES}; do [ -s "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"; done
exit 0
""", distro=distro)


@contextlib.contextmanager
def servicio(minutos=240, distro=DISTRO):
    """Keepalive + `levantar` mientras dura el bloque; al salir (también con error) mata SU keepalive. No
    detiene Dovecot: sin keepalive el WSL se apaga solo y se lo lleva."""
    ka = Keepalive(minutos * 60, distro).iniciar()
    try:
        yield levantar(distro)
    finally:
        ka.cerrar()


def keepalive_desprendido(minutos, distro=DISTRO):
    """Keepalive que sobrevive a este proceso (tope: `minutos`); para `reconstruir imap levantar`."""
    return Keepalive(minutos * 60, distro).iniciar()
