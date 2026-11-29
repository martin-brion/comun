r"""ingerir.py - <lote>.tar + marcas + padron -> store destilado, conciliacion, buckets.json, indice.

Contrato de ENTRADA (`<lote>.tar`, `marcas_outlook.json`, `padron_correo.json`) y de SALIDA (`buckets.json`, el
registro `_log\registro.sqlite`, `indice_filas.jsonl`): CONTRATO.md del componente, seccion 5. ESTE archivo los
CONSUME/PRODUCE, no los redefine. El modelo de que se guarda y quien lee que: `nucleo/modelo.py`.

Lee el `.tar` en STREAMING (`tarfile` modo `r|`, nunca extrae a disco: un lote puede pesar decenas de GB). Los 4
metadatos (`lote.json`, `censo_fuente.json`, `mensajes.jsonl`, `herramienta.log`) vienen SIEMPRE primero en el tar
(contrato del parser); despues, un `eml/<carpeta>/<n>.eml` por cada fila de `mensajes.jsonl` que tenga `bytes` no
nulo (una fila con `bytes: null` es un .eml que el parser no pudo ni leer: no tiene miembro en el tar, se cuenta como
error heredado, no se "pierde" aca).

Pipeline por mensaje (en el orden que importa):
  1. Clave de dedupe: `Message-ID` normalizado, o -- si falta -- la CLAVE DE RESPALDO (fecha UTC al
     segundo + de + para ordenados + `asunto_sha1` + cantidad de adjuntos; ver `clave_respaldo()`).
     El MID solo se funde si coincide su firma (fecha UTC, remitente y asunto); si se reutilizo,
     `ClavesMessageId` conserva otra clave estable. Sin fecha/remitente exige bytes exactos.
     `clave` = SHA-256 hex de esa clave de dedupe (nombre de archivo en el store).
  2. ¿La clave YA esta guardada (de antes en este mismo lote, o del registro de un lote anterior via
     `--store`)? Si -> DUPLICADO: se le suma esta fuente (casilla/carpeta/lote) y se re-funde area y
     bucket con los de esta ocurrencia (ver `_fundir_area` mas abajo: el area SOLO puede endurecerse
     de colectivo a reservado al fundir, nunca al reves -- fail-closed, y evita tener que reconstruir
     los flags originales de una ocurrencia guardada en un lote previo, que el registro no guarda).
     No: primera vez que se ve esta clave -> se CLASIFICA (`clasificar.py`): no_deseado/eliminados
     (salvo `--eliminados entra`)/borrador se descartan por regla de carpeta; si no, spam
     (SpamAssassin/Rspamd, umbrales de `clasificacion.json`) va a `cuarentena`; si no, boletin o
     negocio se GUARDAN (area/bucket por `nucleo/modelo.py`, nunca reimplementado aca).
     Antes de guardar o mandar a `cuarentena` (lo unico que se escribe al servidor de archivos) se ESCANEA con
     clamd (`nucleo/antivirus.py`): lo que detecta se descarta por la regla `malware` (firma en la
     conciliacion, nunca al store: asi el antivirus del servidor de archivos no tiene nada que poner en
     cuarentena). `--aplicar` exige clamd; el ensayo sin clamd corre igual y lo avisa.
  2b. De cada .eml se cuenta si llega sin cuerpo (el o un mensaje adjunto) y que derivo el parser del RTF del
     cliente de correo (`contar_cuerpos` -> bloque `cuerpos` de la conciliacion): un parser que pierde cuerpos salta
     en el ensayo de cada lote. La clave de dedupe ignora lo derivado del RTF (`_n_adjuntos_clave`).
  3. Se acumula todo en memoria (un lote real son miles de mensajes, no millones: entra de sobra en
     RAM) y recien al final se escriben los archivos de `--trabajo`. Con `--aplicar`, ademas, se
     escribe cada mensaje guardado al store y el spam a `_cuarentena`.

Captura viva (lote con `fuente: "captura"`, `--meta <dir>` = los `meta/AAAAMMDD.jsonl` del servidor de correo;
contrato en CONTRATO.md, "Metadatos de la captura"): la copia BCC no trae el veredicto de Rspamd ni el sobre, asi
que salen de los metadatos del servidor por Message-ID (los da el proveedor de `captura`):
  - el puntaje de Rspamd se INYECTA en `clasificar.py` cuando el mensaje no trae su header;
  - los destinatarios PROPIOS del sobre de Postfix entran a P(M) (asi entra el Cco interno) y
    a `cco` de la fila de indice si no estaban en To/Cc; los `ses_id` van a `ses_ids` de la fila;
  - la casilla de archivo NO es duena de nada (no entra a P(M), como si entra el dueno de un PST);
  - un mensaje cuyos metadatos todavia no llegaron (completo = Rspamd + Postfix) NO se ingiere: queda
    `pendiente_meta` (no se escribe nada de el) hasta `--pendiente-horas` (default 48) desde que se capturo el
    lote; vencido ese plazo entra sin ellos con la regla `sin_metadatos_vencido` en la conciliacion. Sin
    Message-ID no hay con que cruzar: entra en el acto con la regla `sin_message_id`.
  Que un mensaje no se pierda ni se duplique entre corridas lo garantiza quien llama (`ingesta_viva.py` pasa
  `solo_archivos` = los pendientes de su bitacora, y el dedupe contra el registro hace el resto).

Determinismo: NINGUN archivo de `--trabajo` lleva una marca de tiempo adentro (dos corridas con las
mismas entradas dan los mismos bytes en `conciliacion.json`/`buckets.json`/`indice_filas.jsonl`/
`informe.txt`, y las mismas FILAS -aunque no necesariamemte los mismos bytes crudos- en
`registro.sqlite`); la hora de la corrida va solo en `corrida.json`. (Con `--meta`, que queda pendiente depende
de la hora: es otra entrada.)

Lock: `--aplicar` toma `_log\ingesta.lock` del store (`nucleo/lock_store.py`) antes de leer el registro y lo
suelta al final: nunca escribe a la vez que la ingesta viva del servicio. Si el lock es de otro, rehusa.

Uso:
    python -m archivo ingerir --tar <lote>.tar --padron padron_correo.json --casilla <casilla> --lote "<lote>" \
        --clasificacion clasificacion.json --trabajo <dir local> \
        [--marcas marcas_outlook.json] [--censo censo_outlook.json] [--eliminados entra|no] \
        [--meta <dir de meta/*.jsonl> [--pendiente-horas 48]]
    # con el ensayo revisado (informe.txt) y el OK de quien decide:
    python -m archivo ingerir ... --store "<raiz del archivo>" --aplicar
"""
import argparse
import collections
import contextlib
import copy
import datetime
import email
import email.policy
import email.parser
import email.utils
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tarfile
import time
import zlib
from pathlib import Path

from . import clasificar, config, puntos, textos
from .nucleo import antivirus, headers, lock_store, modelo, store_fs
# La normalización del asunto es de `mail` (casa única: la usa también el censo de Outlook).
from mail.outlook.lectura import asunto_sha1  # noqa: E402

HERE = Path(__file__).resolve().parent

NOMBRES_METADATA = ("lote.json", "censo_fuente.json", "mensajes.jsonl", "herramienta.log")
CLASES_DESCARTABLES = ("no_deseado", "eliminados", "borrador")
AREAS = ("colectivo", "reservado")
PENDIENTE_HORAS = config.valor("captura.pendiente_horas")   # default de --pendiente-horas: espera de los metadatos de la captura viva
REFRESCO_LOCK = 200           # cada cuántos mensajes se refresca el lock del store en una corrida larga


# =========================================================================================
# Clave de dedupe (CONTRATO §5.2, clave de dedupe y clave de respaldo)
# =========================================================================================

def _fecha_utc(valor_date):
    """Header `Date` -> 'AAAA-MM-DDTHH:MM:SSZ' UTC al segundo, o None si no hay Date.

    [verificar] Un `Date` SIN offset de zona horaria (mal formado; no debería pasar con mail real) se
    trata como si YA fuera UTC en vez de descartarse: mejor una fecha aproximada -unos pocos husos de
    error, siempre mejor que nada para búsqueda- que perder por completo la ubicación temporal del
    mensaje en el índice. Eso SI puede romper el cruce por clave de respaldo contra
    `marcas_outlook.json` (que usa PR_CLIENT_SUBMIT_TIME, siempre UTC real) para ese mensaje puntual.
    """
    if not valor_date:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(valor_date)
    except Exception:
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    else:
        dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def es_control_imap(msg):
    """Ítem oculto de una cuenta IMAP de Outlook (p. ej. «Offline Message: Pending Message Delete Data»):
    el parser lo exporta como .eml, sin remitente, fecha ni Message-ID; Outlook no lo muestra ni el censo
    lo cuenta. Se exige todo junto para no descartar nunca un mail real con ese asunto."""
    asunto = headers.decodificar(msg.get("Subject")) or ""
    return (asunto.startswith("Offline Message: ")
            and not (headers.remitente(msg) or "").strip()
            and not headers.valor_header(msg, "Date")
            and not headers.valor_header(msg, "Message-ID"))


def _n_adjuntos_clave(msg):
    """Aproximación de `Attachments.Count` de Outlook (MAPI) para la clave de respaldo: toda parte MIME
    hoja que no sea la primera text/plain NI la primera text/html (el cuerpo). [verificar]: MAPI cuenta
    también imágenes inline sin nombre de archivo, que esta heurística podría no ver igual en todos los
    casos -- confirmar contra una muestra real de ENVIADOS sin Message-ID antes de confiar a ciegas en
    el cruce por clave de respaldo (headers.py.adjuntos(), que sí exige nombre/disposición/cifrado, es
    la lista que se PUBLICA en el índice; esta cuenta es solo un insumo de la clave).

    Las partes que derivó el parser del RTF de Outlook (header `headers.MARCA_CUERPO`: el cuerpo recuperado o el
    `rtf-body.rtf` conservado) no cuentan: la clave de un .eml re-parseado es la misma que la del de antes."""
    n = 0
    vistos_cuerpo = {"text/plain": False, "text/html": False}
    for parte in msg.walk():
        if parte.get(headers.MARCA_CUERPO) is not None:
            continue
        if parte.is_multipart():
            hijos = parte.get_payload()
            if isinstance(hijos, list) and hijos and all(h.get(headers.MARCA_CUERPO) is not None for h in hijos):
                n += 1     # sin lo derivado quedaba un multipart SIN partes, que `email` cuenta como una hoja
            continue
        tipo = parte.get_content_type()
        if tipo in vistos_cuerpo and not vistos_cuerpo[tipo] and not parte.get_filename():
            vistos_cuerpo[tipo] = True
            continue
        n += 1
    return n


def _n_partes_calendario(msg):
    """Partes text/calendar hoja: el parser las deja como partes MIME de un mail que lleva una convocatoria,
    pero Outlook no las cuenta en `Attachments.Count` (medido 261127 en un Enviado: Outlook 0, .eml 2)."""
    return sum(1 for p in msg.walk() if not p.is_multipart() and p.get_content_type() == "text/calendar"
               and p.get(headers.MARCA_CUERPO) is None)


def clave_respaldo(fecha_utc, de_norm, para_norm, asunto, n_adjuntos):
    """String canónico de la clave de respaldo (CONTRATO §5.2): fecha_utc + de + para ORDENADOS + asunto_sha1
    + n_adjuntos. `de_norm`/cada elemento de `para_norm` YA tienen que venir por
    `headers.direccion_normalizada` -- misma normalización de los dos lados (este .eml y
    `marcas_outlook.json`, que ya trae sus campos así) o el cruce no matchea."""
    return "|".join([
        fecha_utc or "",
        de_norm or "",
        ",".join(sorted(p for p in (para_norm or ()) if p)),
        asunto_sha1(asunto or ""),
        str(n_adjuntos),
    ])


def _hash_clave(clave_dedupe):
    return hashlib.sha256(clave_dedupe.encode("utf-8")).hexdigest()


def clave_de(msg, message_id_meta=None):
    """(clave BASE, mid normalizado o None): Message-ID
    de mensajes.jsonl o del header; si no hay, la clave de respaldo). Casa única para quien necesite ubicar un
    .eml del tar; para un MID reutilizado se necesita además `ClavesMessageId.resolver()`.
    La escritura conserva las decisiones de `por_mensaje`, no recalcula solo por MID."""
    mid_norm = headers.normalizar_message_id(message_id_meta or headers.valor_header(msg, "Message-ID"))
    if mid_norm:
        return _hash_clave(mid_norm), mid_norm
    de_norm = headers.direccion_normalizada(headers.remitente(msg))
    para_norm = [headers.direccion_normalizada(x) for x in headers.direcciones(msg, "To") + headers.direcciones(msg, "Cc")]
    fecha_utc = _fecha_utc(headers.valor_header(msg, "Date"))
    asunto = headers.decodificar(msg.get("Subject"))
    return _hash_clave(clave_respaldo(fecha_utc, de_norm, para_norm, asunto, _n_adjuntos_clave(msg))), None


def firma_message_id(msg, datos=None):
    """Identidad adicional al MID: fecha UTC, remitente y asunto. To/Cc y MIME pueden variar
    entre POP/PST/BCC del MISMO envío. Sin fecha/remitente no se presume igualdad: bytes exactos.
    Una discrepancia conserva otro envío, nunca lo descarta como duplicado."""
    fecha = _fecha_utc(headers.valor_header(msg, "Date"))
    de = headers.direccion_normalizada(headers.remitente(msg))
    firma = [fecha, de, asunto_sha1(headers.decodificar(msg.get("Subject")))]
    if not fecha or not de:
        if datos is None:
            raise ValueError("firma Message-ID incompleta: se necesitan los bytes originales")
        firma.append(hashlib.sha256(datos).hexdigest())
    return tuple(firma)


def clave_variante_message_id(mid, firma):
    return _hash_clave("message-id-reutilizado-v1|" + mid + "|" + json.dumps(firma, ensure_ascii=True))


# Lectura del store por SMB durante la clasificación (horas, desde una PC que puede ir por Wi-Fi): un corte de red
# transitorio se reintenta con espera creciente (~30 min en total) en vez de tirar la corrida; un archivo que de
# verdad no está (FileNotFoundError con la red sana) se reintenta igual y al final propaga el error, fail-closed.
REINTENTOS_RED = tuple(config.valor("ingesta.reintentos_red"))


def _con_reintentos_red(leer):
    for espera in REINTENTOS_RED + (None,):
        try:
            return leer()
        except OSError as e:
            if espera is None:
                raise
            print(f"  aviso: lectura del store falló ({e!r}); reintento en {espera} s", flush=True)
            time.sleep(espera)


def _leer_cabecera(ruta, clave):
    with ruta.open("rb") as fh:
        cab = bytearray()
        while len(cab) < 1024 * 1024:
            linea = fh.readline(1024 * 1024 + 1)
            if not linea or linea in (b"\r\n", b"\n"):
                break
            cab.extend(linea)
        else:
            raise RuntimeError(f"cabecera excesiva: {clave[:16]}")
    return cab


class ClavesMessageId:
    """Mantiene las claves históricas. Un MID reutilizado se separa por firma estable; las
    siguientes copias del mismo envío recuperan su variante. Lee cabeceras, no cuerpos salvo
    que falten datos para identificarlo. Cachea cada clave y conserva su ruta ANTERIOR al fundido."""

    def __init__(self, store, guardados):
        self.store, self.guardados = store, guardados
        self.rutas = {k: f["archivo"] for k, f in guardados.items()}
        self.firmas = {}

    def firma_guardada(self, clave):
        if clave not in self.firmas:
            if not self.store or clave not in self.rutas:
                raise RuntimeError(f"no se puede verificar la identidad guardada {clave[:16]}")
            ruta = store_fs.en_raiz(self.store, self.rutas[clave])
            cab = _con_reintentos_red(lambda: _leer_cabecera(ruta, clave))
            msg = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(bytes(cab))
            try:
                firma = firma_message_id(msg)
            except ValueError:
                firma = firma_message_id(msg, _con_reintentos_red(ruta.read_bytes))
            self.firmas[clave] = firma
        return self.firmas[clave]

    def resolver(self, msg, mid, datos):
        firma = firma_message_id(msg, datos)
        base = _hash_clave(mid)
        variante = clave_variante_message_id(mid, firma)
        if variante in self.guardados:
            if self.firma_guardada(variante) != firma:
                raise RuntimeError(f"variante Message-ID incoherente {variante[:16]}")
            return variante, firma
        if base not in self.guardados or self.firma_guardada(base) == firma:
            return base, firma
        return variante, firma


_RE_MARCA = re.compile(rb"\n" + re.escape(headers.MARCA_CUERPO.encode("ascii")) + rb": (rtf-[a-z]+)\n")


def contar_cuerpos(msg, datos, total):
    """Suma a `total` lo que hace falta para que un cuerpo perdido salte en el ensayo de cada lote: `sin_cuerpo`
    (el mensaje no trae text/plain ni text/html propios), `sin_cuerpo_adjunto` (ídem, un mensaje adjunto),
    `cuerpo_<marca>` (partes que el parser derivó del RTF de Outlook: rtf-html, rtf-texto, rtf-plano,
    rtf-conservado)."""
    if not headers.texto_cuerpo_propio(msg)[0]:
        total["sin_cuerpo"] += 1
    for sub in headers.mensajes_adjuntos(msg):
        if not headers.texto_cuerpo_propio(sub)[0]:
            total["sin_cuerpo_adjunto"] += 1
    for m in _RE_MARCA.finditer(datos):
        total["cuerpo_" + m.group(1).decode("ascii").replace("-", "_")] += 1


# =========================================================================================
# Marcas de Outlook (CONTRATO §5.8) -- indexado por Message-ID y por clave de respaldo
# =========================================================================================

def indexar_marcas(marcas):
    """(por_mid, por_respaldo): dos dict que apuntan a listas de marcas (una clave puede, en teoría,
    matchear más de una marca -- p. ej. la misma casilla escaneada en dos stores). `por_respaldo` se
    arma aplicando la MISMA `clave_respaldo()` a los campos que la marca ya trae precalculados."""
    por_mid = collections.defaultdict(list)
    por_respaldo = collections.defaultdict(list)
    for m in marcas or ():
        mid = headers.normalizar_message_id(m.get("message_id"))
        if mid:
            por_mid[mid].append(m)
        if m.get("fecha_utc"):
            clave = clave_respaldo(
                m.get("fecha_utc"), headers.direccion_normalizada(m.get("de")),
                [headers.direccion_normalizada(p) for p in (m.get("para") or ())],
                "",  # el asunto_sha1 de la marca YA viene calculado: se agrega aparte abajo
                m.get("n_adjuntos") if m.get("n_adjuntos") is not None else 0,
            )
            # clave_respaldo() mete su PROPIO asunto_sha1(""); se reconstruye la tupla a mano para
            # poder inyectar el asunto_sha1 YA CALCULADO de la marca en vez de recalcularlo de un
            # asunto que acá no se tiene (ni hace falta: nunca se lee contenido de correo de más).
            partes = clave.split("|")
            partes[3] = m.get("asunto_sha1") or ""
            por_respaldo["|".join(partes)].append(m)
    return por_mid, por_respaldo


def marcas_de(mid_norm, clave_resp, por_mid, por_respaldo, firma=None):
    vistas, out = set(), []
    for m in por_mid.get(mid_norm, ()) if mid_norm else ():
        if firma is not None and any((m.get(campo) and m.get(campo) != valor) for campo, valor in
                                     (("fecha_utc", firma[0]), ("de", firma[1]), ("asunto_sha1", firma[2]))):
            continue
        if id(m) not in vistas:
            vistas.add(id(m))
            out.append(m)
    for m in por_respaldo.get(clave_resp, ()):
        if id(m) not in vistas:
            vistas.add(id(m))
            out.append(m)
    return out


def indexar_marcas_sin_destinatarios(marcas, mensajes_meta):
    """Cruce de Cco o confidencialidad cuando readpst pierde direcciones en To/Cc.

    Solo habilita una marca sin Message-ID y con Cco o sensibilidad si su (carpeta, segundo UTC) identifica
    exactamente un .eml del tar y una marca de Outlook. El remitente y la huella del asunto se
    comprueban en la pasada de ingesta. Una colision queda sin cruzar (fail-closed).
    """
    eml_por_instante = collections.Counter()
    for meta in mensajes_meta:
        fecha = _fecha_utc(meta.get("fecha"))
        if fecha and meta.get("bytes") is not None:
            eml_por_instante[(meta.get("carpeta") or "", fecha)] += 1
    marcas_por_instante = collections.defaultdict(list)
    for marca in marcas:
        if (marca.get("cco") or marca.get("sensitivity")) and not headers.normalizar_message_id(marca.get("message_id")):
            fecha = marca.get("fecha_utc")
            if fecha:
                marcas_por_instante[(marca.get("carpeta") or "", fecha)].append(marca)
    return {instante: filas[0] for instante, filas in marcas_por_instante.items()
            if len(filas) == 1 and eml_por_instante[instante] == 1}


def marca_sin_destinatarios(carpeta, fecha_utc, de_norm, asunto, indice, n_adjuntos=None, n_calendario=0):
    """`n_calendario`: partes text/calendar del .eml, que Outlook no cuenta como adjuntos; la marca cruza con la
    cuenta completa o con la cuenta sin ellas (lo demás ya exige carpeta, segundo, remitente y asunto)."""
    marca = indice.get((carpeta, fecha_utc))
    validos = set() if n_adjuntos is None else {n_adjuntos, n_adjuntos - n_calendario}
    if (marca and headers.direccion_normalizada(marca.get("de")) == de_norm
            and marca.get("asunto_sha1") == asunto_sha1(asunto or "")
            and (marca.get("cco") or marca.get("n_adjuntos") in validos)):
        return marca
    return None


def _sensitivity_de(msg, marcas_msg):
    valores = [headers.sensitivity_de_header(msg) or 0] + [(m.get("sensitivity") or 0) for m in marcas_msg]
    return max(valores)


# =========================================================================================
# Censo de Outlook (`outlook_read.py arbol --clases`) -- selección del store + índice por carpeta
# =========================================================================================

def cargar_censo(ruta, casilla):
    """El store del censo que corresponde a `--casilla` (por `smtp`), o el único si el censo trae uno
    solo (caso típico: ya lo filtró `pst_copiar.py copiar --censo`). None si no vino `--censo`."""
    if not ruta:
        return None
    with open(ruta, encoding="utf-8") as fh:
        datos = json.load(fh)
    if not isinstance(datos, list) or not datos:
        sys.exit(f"ingerir.py: --censo {ruta} no es una lista no vacía de stores (arbol --clases)")
    if len(datos) == 1:
        return datos[0]
    casilla_norm = (casilla or "").strip().lower()
    coincidencias = [s for s in datos if (s.get("smtp") or "").strip().lower() == casilla_norm]
    if len(coincidencias) != 1:
        sys.exit(f"ingerir.py: --censo {ruta} trae {len(datos)} stores y {len(coincidencias)} "
                 f"matchean --casilla {casilla!r} por 'smtp' (tiene que matchear exactamente uno)")
    return coincidencias[0]


def indexar_censo(censo_store):
    if not censo_store:
        return {}
    return {c["ruta"]: c for c in censo_store.get("carpetas", [])}


def emparejar_carpetas(carpetas_tar, censo_por_carpeta):
    """{carpeta del tar: ruta del censo}. Igual nombre, o -- si no -- la ÚNICA ruta del censo que da esa
    carpeta al sanear sus nombres como `readpst` (`check_filename()` de libpst cambia `/`, `\\` y `:` por
    `_`). En el censo la `/` de un nombre ('ABInBev / FNC') no se distingue del separador de niveles,
    por eso la comparación es con la ruta entera: cada `_` del tar acepta `_`, `/`, `\\` o `:`."""
    out = {}
    libres = set(censo_por_carpeta) - set(carpetas_tar)
    for carpeta in carpetas_tar:
        if carpeta in censo_por_carpeta:
            out[carpeta] = carpeta
            continue
        patron = re.compile("".join("[_/\\\\:]" if ch == "_" else re.escape(ch) for ch in carpeta) + r"\Z")
        candidatas = [r for r in libres if patron.match(r)]
        if len(candidatas) == 1:
            out[carpeta] = candidatas[0]
            libres.discard(candidatas[0])
    return out


# =========================================================================================
# Registro del store (CONTRATO §5.5) -- tabla mensajes(clave,area,bucket,archivo,
# identidades,fuentes); se lee (si hay --store) y se reescribe entero, local, al final.
# =========================================================================================

CAMPOS_REEMPLAZO = ("clave", "lote", "regla", "sha256_previo", "sha256_nuevo", "fecha")


def _registro_conectar(ruta):
    con = sqlite3.connect(str(ruta))
    con.execute("CREATE TABLE IF NOT EXISTS mensajes ("
               "clave TEXT PRIMARY KEY, area TEXT NOT NULL, bucket TEXT NOT NULL, "
               "archivo TEXT NOT NULL, identidades TEXT NOT NULL, fuentes TEXT NOT NULL)")
    # `reemplazar.py --aplicar`: cada .eml del store que se reemplazó (misma clave, mismo archivo) con la huella de
    # antes y la de después. Historia, no estado: se arrastra tal cual en cada reescritura del registro.
    con.execute("CREATE TABLE IF NOT EXISTS reemplazos (clave TEXT NOT NULL, lote TEXT NOT NULL, regla TEXT NOT NULL, "
               "sha256_previo TEXT NOT NULL, sha256_nuevo TEXT NOT NULL, fecha TEXT NOT NULL, "
               "PRIMARY KEY (clave, sha256_nuevo))")
    return con


def registro_leer_reemplazos(ruta):
    """[{clave, lote, regla, sha256_previo, sha256_nuevo, fecha}] en orden; [] sin registro o sin la tabla."""
    ruta = Path(ruta) if ruta else None
    if ruta is None or not ruta.is_file():
        return []
    con = sqlite3.connect(str(ruta))
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reemplazos'").fetchone():
            return []
        return [dict(zip(CAMPOS_REEMPLAZO, r)) for r in con.execute(
            f"SELECT {', '.join(CAMPOS_REEMPLAZO)} FROM reemplazos ORDER BY fecha, clave, sha256_nuevo")]
    finally:
        con.close()


def registro_leer(ruta):
    """{clave: {"area","bucket","archivo","identidades":[...],"fuentes":[...]}}; {} si `ruta` no existe
    (store nuevo, sin lotes previos -- no es un error)."""
    ruta = Path(ruta)
    if not ruta.is_file():
        return {}
    con = _registro_conectar(ruta)
    try:
        out = {}
        for clave, area, bucket, archivo, identidades, fuentes in con.execute(
                "SELECT clave, area, bucket, archivo, identidades, fuentes FROM mensajes"):
            out[clave] = {"area": area, "bucket": bucket, "archivo": archivo,
                         "identidades": json.loads(identidades), "fuentes": json.loads(fuentes)}
        return out
    finally:
        con.close()


class RegistroIncoherente(ValueError):
    """Filas del registro cuyas columnas no cuadran con su carpeta (`modelo.incoherencia_de_fila`)."""


def incoherencias_registro(filas):
    """[(clave, motivo)] ordenado: las filas de `filas` (dict clave->row) que no cuadran con su `archivo`."""
    out = []
    for clave in sorted(filas):
        motivo = modelo.incoherencia_de_fila(clave, filas[clave])
        if motivo:
            out.append((clave, motivo))
    return out


def registro_escribir(ruta, filas, reemplazos=None):
    """Reescribe `ruta` DE CERO con `filas` (dict clave->row), insertando en orden de clave: mismo
    contenido lógico entre corridas da las mismas FILAS (el layout físico del .sqlite no se garantiza
    byte a byte -- ingerir.py no lo promete; test_ingerir.py compara filas, no bytes). `reemplazos`: la
    historia de `reemplazar.py` (la que trae el registro anterior: `registro_leer_reemplazos`), que se copia.

    **Rehúsa** (`RegistroIncoherente`, antes de tocar nada) un registro con alguna fila cuyo `area`/`bucket` no
    sea los de la carpeta de su `archivo`, o cuya carpeta no sea la del bucket de (area, identidades): el registro
    es la verdad de quién lee cada mensaje y un dato así (261004: 53 filas con el `bucket` del primer bucket del
    mensaje, antes de fundirse con otra ocurrencia) pasó meses sin que nada lo viera. Se cae acá, ANTES de que
    `aplicar_store` escriba un solo `.eml`, no después."""
    malas = incoherencias_registro(filas)
    if malas:
        raise RegistroIncoherente(
            f"{len(malas)} fila(s) del registro no cuadran con su carpeta (no se escribe nada): "
            + "; ".join(f"{c[:16]}… {m}" for c, m in malas[:5]) + (" …" if len(malas) > 5 else "")
            + " -- ingesta_viva.py registro verificar | reparar")
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if ruta.exists():
        ruta.unlink()
    con = _registro_conectar(ruta)
    try:
        for clave in sorted(filas):
            f = filas[clave]
            con.execute("INSERT INTO mensajes (clave, area, bucket, archivo, identidades, fuentes) "
                       "VALUES (?,?,?,?,?,?)",
                       (clave, f["area"], f["bucket"], f["archivo"],
                        json.dumps(f["identidades"], ensure_ascii=False, sort_keys=True),
                        json.dumps(f["fuentes"], ensure_ascii=False, sort_keys=True)))
        con.executemany(f"INSERT OR IGNORE INTO reemplazos ({', '.join(CAMPOS_REEMPLAZO)}) VALUES (?,?,?,?,?,?)",
                        [tuple(r[k] for k in CAMPOS_REEMPLAZO) for r in reemplazos or ()])
        con.commit()
    finally:
        con.close()


# =========================================================================================
# Área/bucket al FUNDIR una clave que ya estaba guardada (de este lote o de --store)
# =========================================================================================

def _fundir_area(area_previa, area_ocurrencia):
    """El área de una clave que se vuelve a ver SOLO puede volverse más restrictiva (reservado),
    nunca más laxa: si CUALQUIER ocurrencia conocida (la guardada o esta nueva) dio reservado, el
    resultado es reservado. Evita tener que reconstruir los flags `hay_externos`/`hay_desconocidos`
    de una ocurrencia guardada en un lote ANTERIOR (el registro no los persiste, el modelo
    solo pide area/bucket/identidades/fuentes) -- fail-closed en vez de adivinar."""
    return "reservado" if "reservado" in (area_previa, area_ocurrencia) else "colectivo"


def _bucket_de(archivo_rel):
    """Deriva (area, bucket) del `archivo` relativo guardado en el registro (`store\\<area>\\<bucket>\\
    <xx>\\<clave>.eml`), para poder comparar 'cambió de bucket' sin recalcular desde cero. Acepta `\\` o `/`
    (el registro lo escribe Windows; el servicio lo lee en Linux)."""
    partes = store_fs.partes_de(archivo_rel)
    return partes[1], partes[2]


def _ruta_relativa(area, bucket, clave):
    """Siempre con `\\` (CONTRATO §5.1), corra en Windows o en Linux."""
    return store_fs.relativa("store", area, bucket, clave[:2], f"{clave}.eml")


# =========================================================================================
# Un mensaje: parseo + participantes/válvula/área (nucleo/modelo.py, nunca reimplementado)
# =========================================================================================

def _ocurrencia(msg, carpeta, casilla, marcas_msg, padron, dominios_sensibles, sobre=()):
    """`casilla` es la DIRECCIÓN de la casilla-fuente (p. ej. `a.casilla`, "ana@ejemplo.test"), NO
    la identidad ya resuelta (SAM): `modelo.participantes()`/`modelo.valvula()` esperan una dirección
    en `dueno=` -- la resuelven ellos mismos, junto con de/para/cc, vía `identidad_de()` (ver
    test_modelo.py: `dueno=<dirección>`, nunca `dueno="<sam>"`). En la captura viva es None: `archivo@` no es
    dueña de nada.

    `sobre` = destinatarios PROPIOS del sobre de Postfix (captura viva): entran a P(M) como un Cco recuperado,
    por la misma vía que el Cco de las marcas de Outlook (`modelo._direcciones_del_mensaje` lee `cco`). Solo
    propios: un Cco externo no puede abrir `hay_externos` (§3 mira From/To/Cc)."""
    if sobre:
        marcas_msg = list(marcas_msg) + [{"cco": list(sobre), "sensitivity": 0}]
    de = headers.remitente(msg)
    para = headers.direcciones(msg, "To")
    cc = headers.direcciones(msg, "Cc")
    resultado = modelo.participantes(de=de, para=para, cc=cc, dueno=casilla, marcas=marcas_msg, padron=padron)
    es_valvula_total = modelo.valvula(de=de, para=para, cc=cc, dueno=casilla, marcas=marcas_msg,
                                     padron=padron, dominios_sensibles=dominios_sensibles)
    es_valvula_marca = modelo.valvula(de=de, para=para, cc=cc, dueno=casilla, marcas=marcas_msg,
                                     padron=padron, dominios_sensibles=())
    area = modelo.area(resultado, es_valvula_total, padron)
    return {
        "de": de, "para": para, "cc": cc, "identidades": set(resultado["identidades"]),
        "hay_desconocidos": resultado["hay_desconocidos"], "area": area,
        "valvula": es_valvula_total,
        "valvula_por_marca": es_valvula_marca,
        "valvula_por_dominio": es_valvula_total and not es_valvula_marca,
    }


def _fila_indice(msg, *, clave, mid_norm, fecha_utc, asunto, oc, clase, guardado, cco, sensitivity, ses_ids):
    """La fila de `indice_filas.jsonl` (contrato en CONTRATO §5.6). Casa única: la usan la ingesta y el reindexado
    (`fila_indice_de_guardado`). Área, bucket, archivo, identidades y fuentes salen de `guardado` (la fila del
    registro); el resto, del mensaje."""
    return {
        "clave": clave, "message_id": mid_norm, "fecha_utc": fecha_utc,
        "anio": int(fecha_utc[:4]) if fecha_utc else None,
        "de": oc["de"] or "", "para": oc["para"], "cc": oc["cc"], "cco": cco,
        "asunto": asunto, "cuerpo": headers.cuerpo_texto(msg),
        "adjuntos": headers.adjuntos(msg), "clase": clase, "area": guardado["area"], "bucket": guardado["bucket"],
        "archivo": guardado["archivo"], "identidades": list(guardado["identidades"]),
        "fuentes": [dict(f) for f in guardado["fuentes"]],
        "sensitivity": sensitivity,
        "in_reply_to": headers.decodificar(msg.get("In-Reply-To")) or None,
        "referencias": headers.decodificar(msg.get("References")) or None,
        "ses_ids": list(ses_ids),
    }


CLASES_INDICE = ("negocio", "boletin")


def fila_indice_de_guardado(datos, clave, guardado, padron, cfg):
    """(fila de índice, clase_rehecha) de un mensaje YA guardado, rearmada desde su `.eml` del store y su fila del
    registro (`ingesta_viva.py indice reparar`), con las mismas funciones que la ingesta. Lo que el `.eml` no trae
    (Cco de las marcas o del sobre, ids de SES, veredicto de Rspamd) no está entre las columnas del shard. La clase
    se recalcula sin el puntaje de Rspamd y por cada carpeta de sus fuentes: si ninguna da negocio o boletín (el
    mensaje igual está guardado), queda `negocio` y `clase_rehecha` = False para que se informe."""
    msg = email.message_from_bytes(datos, policy=email.policy.compat32)
    mid_norm = headers.normalizar_message_id(headers.valor_header(msg, "Message-ID"))
    fecha_utc = _fecha_utc(headers.valor_header(msg, "Date"))
    asunto = headers.decodificar(msg.get("Subject"))
    carpetas = [f.get("carpeta") or "" for f in guardado.get("fuentes") or []] or [""]
    oc = _ocurrencia(msg, carpetas[0], None, [], padron, cfg["dominios_sensibles"])
    clase = None
    for carpeta in carpetas:
        c = clasificar.clasificar_mensaje(msg, carpeta, cfg, False)["clase"]
        if c in CLASES_INDICE:
            clase = c
            break
    fila = _fila_indice(msg, clave=clave, mid_norm=mid_norm, fecha_utc=fecha_utc, asunto=asunto, oc=oc,
                        clase=clase or "negocio", guardado=guardado, cco=[], sensitivity=_sensitivity_de(msg, []),
                        ses_ids=[])
    return fila, clase is not None


# =========================================================================================
# Conciliación: contadores por carpeta
# =========================================================================================

def _fila_contador():
    return collections.Counter()


# =========================================================================================
# ingest() -- el pipeline completo sobre el tar ya abierto en streaming
# =========================================================================================

@contextlib.contextmanager
def _lote_en_streaming(ruta):
    """(metadatos, tar, iterador de los miembros `eml/`) de un lote, en streaming (`r|`, sin extraer).

    El parser escribe los 4 metadatos PRIMERO y se leen en la misma pasada. `captura.py` arma el tar en orden
    alfabético (`censo_fuente.json`, `eml/...`, `herramienta.log`, `lote.json`, `mensajes.jsonl`): ahí se hace
    una pasada para juntar los metadatos y otra para los `.eml` (un lote diario de captura es chico)."""
    with tarfile.open(ruta, "r|", errorlevel=1) as tar:
        it = iter(tar)
        crudos = {}
        for _ in NOMBRES_METADATA:
            miembro = next(it, None)
            if miembro is None or miembro.name not in NOMBRES_METADATA:
                break
            crudos[miembro.name] = tar.extractfile(miembro).read()
        if len(crudos) == len(NOMBRES_METADATA):
            yield crudos, tar, it
            return
    crudos = {}
    with tarfile.open(ruta, "r|", errorlevel=1) as tar:
        for miembro in tar:
            if miembro.name in NOMBRES_METADATA:
                crudos[miembro.name] = tar.extractfile(miembro).read()
    faltantes = [n for n in NOMBRES_METADATA if n not in crudos]
    if faltantes:
        sys.exit(f"ingerir.py: tar mal formado -- falta(n) {', '.join(faltantes)} (contrato del lote, README)")
    with tarfile.open(ruta, "r|", errorlevel=1) as tar:
        yield crudos, tar, (m for m in tar if m.name not in NOMBRES_METADATA)


def _horas_desde(iso, ahora):
    """Horas entre `iso` (lote.json `generado`) y `ahora`; infinito si no se puede leer (no se espera más)."""
    try:
        dt = datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return float("inf")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return (ahora - dt).total_seconds() / 3600.0


class CruceSinMessageId:
    r"""Lo ENVIADO por POP no guarda `Message-ID` en el PST, así que su clave de dedupe es la de respaldo; la copia
    del mismo mail que ya está en el store (la de la captura viva, o la recibida en otra casilla) tiene clave por
    `Message-ID`, y sin este cruce el lote la guardaba dos veces (medido en una instalación: los enviados de una casilla
    posteriores al inicio de la captura, que ésta ya tenía). Un mensaje de PST sin `Message-ID` **adopta** el de una fila
    publicada (`_indice\<area>` vigente del año de su fecha, en cualquiera de las dos áreas) cuando coinciden el
    remitente, la fecha al segundo y el asunto normalizado, comparten al menos un destinatario de To/Cc y el
    candidato es uno solo: así entra como duplicado de esa clave (se le suma la fuente, como a cualquier
    duplicado). Con más de un candidato no adopta nada (`ambiguo`) y el mensaje sigue por su clave de respaldo.
    Solo lectura de los shards; cada (área, año) se carga una vez."""

    def __init__(self, store):
        self.raiz = Path(store)
        self._por_anio = {}
        self.adoptados = 0
        self.ambiguos = 0

    def _cargar(self, anio):
        from . import vistas   # solo acá: vistas no importa ingerir, pero la ingesta sin --store no lo necesita
        idx = collections.defaultdict(list)
        for area in AREAS:
            cur = vistas._leer_current(self.raiz / "_indice" / area) or {}
            nombre = (cur.get("shards") or {}).get(str(anio))
            if not nombre:
                continue
            for mid, fecha, de, para, cc, asunto in vistas._consultar_ro(
                    self.raiz / "_indice" / area / nombre,
                    "SELECT message_id, fecha_utc, de, para, cc, asunto FROM mensajes "
                    "WHERE message_id IS NOT NULL AND message_id != ''"):
                destinatarios = {headers.direccion_normalizada(x) for x in
                                 ((para or "").split(", ") + (cc or "").split(", ")) if x}
                idx[(fecha, headers.direccion_normalizada(de or ""))].append(
                    (asunto_sha1(asunto or ""), destinatarios, mid))
        return idx

    def buscar(self, fecha_utc, de_norm, asunto, para_norm):
        """El `Message-ID` normalizado a adoptar, o None."""
        if not fecha_utc or not de_norm:
            return None
        anio = fecha_utc[:4]
        if anio not in self._por_anio:
            self._por_anio[anio] = self._cargar(anio)
        sha = asunto_sha1(asunto or "")
        propios = {d for d in para_norm if d}
        mids = {mid for s, dest, mid in self._por_anio[anio].get((fecha_utc, de_norm), ())
                if s == sha and (dest & propios or not (dest or propios))}
        if len(mids) == 1:
            self.adoptados += 1
            return headers.normalizar_message_id(mids.pop())
        if len(mids) > 1:
            self.ambiguos += 1
        return None


def ingerir(a):
    r"""El pipeline completo sobre un lote. `a` es el Namespace del CLI; además del CLI, quien orquesta
    (`ingesta_viva.py`) puede pasar como atributos opcionales:
        registro       ruta LOCAL del registro a usar en vez de `<store>\_log\registro.sqlite` (encadenar lotes)
        metadatos      un `Metadatos` ya cargado (el de `captura.cargar_metadatos`; en vez de `--meta <dir>`)
        solo_archivos  set de miembros `eml/...` a procesar (los demás se saltean: ya se ingirieron antes)
        ahora          datetime UTC contra el que se mide la espera de los metadatos
        lock           el `lock_store.Lock` tomado (se refresca en lotes largos)
        escaner        el cliente de clamd
    """
    padron = modelo.cargar_padron(a.padron)
    cfg = clasificar.cargar_clasificacion(a.clasificacion)

    marcas = []
    if a.marcas:
        with open(a.marcas, encoding="utf-8") as fh:
            marcas = json.load(fh)
    por_mid, por_respaldo = indexar_marcas(marcas)
    marcas_cruzadas = set()            # id() de las marcas que matchearon algún mensaje del tar

    censo_store = cargar_censo(a.censo, a.casilla)
    censo_por_carpeta = indexar_censo(censo_store)

    ruta_registro = getattr(a, "registro", None)
    if not ruta_registro and a.store:
        ruta_registro = Path(a.store) / "_log" / "registro.sqlite"
    guardados = registro_leer(ruta_registro) if ruta_registro else {}
    claves_mid = ClavesMessageId(a.store, guardados)
    claves_previas = set(guardados)   # para no reindexar lo que YA estaba antes de esta corrida
    originales = {}                   # clave previa -> su fila del registro ANTES de esta corrida (si se tocó)
    anio_de_previa = {}               # clave previa -> año del mensaje (para ubicar su shard al actualizarlo)

    solo_archivos = getattr(a, "solo_archivos", None)
    ahora = getattr(a, "ahora", None) or datetime.datetime.now(datetime.timezone.utc)
    pendiente_horas = getattr(a, "pendiente_horas", None)
    pendiente_horas = PENDIENTE_HORAS if pendiente_horas is None else pendiente_horas
    meta_idx = getattr(a, "metadatos", None)
    if meta_idx is None and getattr(a, "meta", None):
        meta_idx = puntos.proveedor("captura").cargar_metadatos(a.meta)
    lock = getattr(a, "lock", None)
    por_mensaje = []                   # [{archivo, carpeta, sha256, bytes, message_id, clave, destino, regla, meta}]

    escaner = getattr(a, "escaner", None)
    malware = []                       # [{clave, message_id, carpeta, firma}]: descartados por la regla `malware`
    sin_escanear = []                  # [{clave, message_id, carpeta, motivo}]: se guardan, sin veredicto
    indice_por_clave = {}
    eliminados_candidatos = {}         # clave -> True: única vista hasta ahora en Eliminados sin flag
    cuarentena = []                    # [(clave, archivo_relativo, datos)] para --aplicar
    movidas = []                       # [(clave, archivo_viejo, archivo_nuevo)] cambian de bucket

    por_carpeta = collections.defaultdict(_fila_contador)
    direcciones_desconocidas = collections.Counter()   # dirección -> mensajes guardados que la traen
    total = collections.Counter()
    mid_total = collections.Counter()          # n / con_mid, separado enviados/resto

    eliminados_entra = a.eliminados == "entra"
    excluidas = [c.strip("/") for c in (getattr(a, "excluir_carpeta", None) or ()) if c.strip("/")]

    with _lote_en_streaming(a.tar) as (crudos, tar, it):
        lote_json = json.loads(crudos["lote.json"])
        mensajes_meta = [json.loads(l) for l in crudos["mensajes.jsonl"].decode("utf-8").split("\n") if l.strip()]
        rutas_origen = emparejar_carpetas(
            sorted({m.get("carpeta") or "" for m in mensajes_meta}), censo_por_carpeta)
        marcas_sin_destinatarios = indexar_marcas_sin_destinatarios(marcas, mensajes_meta)

        es_captura = lote_json.get("fuente") == "captura"
        if es_captura:
            # La casilla de archivo es una cinta transportadora, no una persona: no entra a P(M) (Modelo_Acceso §2:
            # en la captura viva los participantes salen del mensaje y del sobre).
            dueno, casilla_participa = None, None
        else:
            dueno, casilla_participa = modelo.identidad_de(a.casilla, padron), a.casilla
            if dueno in (modelo.EXTERNA, modelo.DESCONOCIDA):
                sys.exit(f"ingerir.py: --casilla {a.casilla!r} no resuelve a una identidad propia del padrón "
                         f"(dueño={dueno!r}); revisar el padrón o padron_overrides.json antes de correr el lote.")
        usa_meta = es_captura and meta_idx is not None
        cruce_sin_mid = CruceSinMessageId(a.store) if (a.store and not es_captura) else None
        edad_lote = _horas_desde(lote_json.get("generado"), ahora)
        meta_vencida = edad_lote >= pendiente_horas

        for meta in mensajes_meta:
            carpeta = meta.get("carpeta") or ""
            if solo_archivos is not None and meta.get("archivo") not in solo_archivos:
                # Ya resuelto en una corrida anterior: se consume el miembro (si lo tiene) sin contarlo.
                if meta.get("bytes") is not None:
                    miembro = next(it, None)
                    if miembro is None or miembro.name != meta["archivo"]:
                        sys.exit(f"ingerir.py: el tar está desordenado respecto de mensajes.jsonl -- esperaba "
                                 f"{meta['archivo']!r}, encontré "
                                 f"{(miembro.name if miembro else 'fin de archivo')!r}")
                continue
            contador = por_carpeta[carpeta]
            contador["tar_n"] += 1
            fila_pm = {"archivo": meta.get("archivo"), "carpeta": carpeta, "sha256": meta.get("sha256"),
                       "bytes": meta.get("bytes"), "message_id": None, "clave": None, "meta": None}
            if meta.get("bytes") is None:
                contador["error_parser"] += 1
                total["error_parser"] += 1
                por_mensaje.append(dict(fila_pm, destino="error_parser", regla="error_parser"))
                continue
            miembro = next(it, None)
            if miembro is None or miembro.name != meta["archivo"]:
                sys.exit(f"ingerir.py: el tar está desordenado respecto de mensajes.jsonl -- esperaba "
                         f"{meta['archivo']!r}, encontré {(miembro.name if miembro else 'fin de archivo')!r}")
            datos = tar.extractfile(miembro).read()
            if getattr(a, "bytes_desde_tar", False):
                # Referencia al MISMO contenido leído y escaneado, sin otra copia de 60 GB en disco/RAM.
                fila_pm.update(_offset_tar=miembro.offset_data, _sha256_leido=hashlib.sha256(datos).hexdigest())
                if (len(por_mensaje) + 1) % 1000 == 0:
                    print(f"  progreso {time.strftime('%H:%M:%S')}: leyendo {len(por_mensaje) + 1}/{len(mensajes_meta)} del tar; "
                          f"{total['antivirus_escaneados']} escaneados", flush=True)
            if lock is not None and (len(por_mensaje) + 1) % REFRESCO_LOCK == 0:
                lock.refrescar()
            if excluidas and (clasificar._carpeta_matchea(carpeta, excluidas)
                              or clasificar._carpeta_matchea(rutas_origen.get(carpeta, carpeta), excluidas)):
                # El dueño la deja fuera del archivo (`--excluir-carpeta`): ni se guarda ni se suma como fuente
                # de un mensaje que ya estuviera; queda contada con su regla para el cuadre.
                contador["excluida"] += 1
                total["excluida"] += 1
                por_mensaje.append(dict(fila_pm, destino="excluida", regla="excluida"))
                continue

            msg = email.message_from_bytes(datos, policy=email.policy.compat32)
            if es_control_imap(msg):
                # Ítem oculto que Outlook deja en cada carpeta de una cuenta IMAP: no es correo y el censo
                # de Outlook no lo cuenta (medido 261127: +1 por carpeta en 73 carpetas de un PST viejo).
                contador["control_imap"] += 1
                total["control_imap"] += 1
                por_mensaje.append(dict(fila_pm, destino="control_imap", regla="control_imap"))
                continue
            mid_norm = headers.normalizar_message_id(meta.get("message_id")
                                                     or headers.valor_header(msg, "Message-ID"))
            de_norm = headers.direccion_normalizada(headers.remitente(msg))
            para_norm = [headers.direccion_normalizada(x) for x in
                        headers.direcciones(msg, "To") + headers.direcciones(msg, "Cc")]
            fecha_utc = _fecha_utc(headers.valor_header(msg, "Date"))
            asunto = headers.decodificar(msg.get("Subject"))
            n_adjuntos_clave = _n_adjuntos_clave(msg)
            clave_resp = clave_respaldo(fecha_utc, de_norm, para_norm, asunto, n_adjuntos_clave)
            mid_adoptado = (cruce_sin_mid.buscar(fecha_utc, de_norm, asunto, para_norm)
                            if (cruce_sin_mid is not None and not mid_norm) else None)
            clave_dedupe = mid_norm or mid_adoptado or clave_resp
            clave = _hash_clave(clave_dedupe)
            firma_mid = None
            if mid_norm or mid_adoptado:
                clave, firma_mid = claves_mid.resolver(msg, mid_norm or mid_adoptado, datos)
                fila_pm["firma_message_id"] = list(firma_mid)
                if clave != _hash_clave(clave_dedupe):
                    total["message_id_reutilizado"] += 1
                    fila_pm["clave_message_id_base"] = _hash_clave(clave_dedupe)
            fila_pm.update(message_id=mid_norm, clave=clave)
            contar_cuerpos(msg, datos, total)

            # --- metadatos de la captura viva (veredicto de Rspamd y sobre de Postfix) ---
            sobre_propios, ses_ids, score_meta = [], [], None
            if usa_meta:
                estado_meta = meta_idx.estado(mid_norm) if mid_norm else "sin_message_id"
                fila_pm["meta"] = estado_meta
                if estado_meta in ("parcial", "ausente") and not meta_vencida:
                    # Todavía no llegaron: no se ingiere NADA de este mensaje en esta corrida.
                    contador["pendiente_meta"] += 1
                    total["pendiente_meta"] += 1
                    por_mensaje.append(dict(fila_pm, destino="pendiente_meta", regla=None))
                    continue
                if estado_meta in ("parcial", "ausente"):
                    total["sin_metadatos_vencido"] += 1
                elif estado_meta == "sin_message_id":
                    total["sin_message_id"] += 1
                else:
                    total["metadatos_completos"] += 1
                if mid_norm:
                    score_meta = meta_idx.score(mid_norm)
                    s = meta_idx.sobre(mid_norm)
                    ses_ids = s["ses_ids"]
                    sobre_propios = [d for d in s["destinatarios"]
                                     if modelo.identidad_de(d, padron) not in (modelo.EXTERNA, modelo.SISTEMA)]
            cco_sobre = sorted(d for d in sobre_propios if d not in set(para_norm) | {de_norm})
            if cco_sobre:
                total["cco_de_sobre"] += 1

            total["tar_eml"] += 1
            es_enviados = clasificar.es_enviados(carpeta, cfg)
            mid_total["enviados_n" if es_enviados else "resto_n"] += 1
            if mid_norm:
                mid_total["enviados_con_mid" if es_enviados else "resto_con_mid"] += 1

            marcas_msg = marcas_de(mid_norm, clave_resp, por_mid, por_respaldo, firma_mid)
            if not marcas_msg:
                marca = marca_sin_destinatarios(carpeta, fecha_utc, de_norm, asunto,
                                               marcas_sin_destinatarios, n_adjuntos_clave,
                                               n_calendario=_n_partes_calendario(msg))
                if marca is not None:
                    marcas_msg = [marca]
            marcas_cruzadas.update(id(m) for m in marcas_msg)
            if any(m.get("cco") for m in marcas_msg):
                total["bcc_recuperado_de_marcas"] += 1
            if headers.tiene_etiqueta_purview(msg):
                total["etiquetas_purview"] += 1

            # readpst sanea caracteres de nombres de carpeta en el TAR. El índice conserva
            # la ruta original del cliente de correo para poder reconstruir la jerarquía al regenerar.
            carpeta_origen = rutas_origen.get(carpeta, carpeta)
            fuente = {"casilla": a.casilla, "carpeta": carpeta_origen, "lote": a.lote}

            if clave in guardados:
                # --- DUPLICADO: se funde con lo ya guardado (de este lote o de un lote anterior) ---
                oc = _ocurrencia(msg, carpeta_origen, casilla_participa, marcas_msg, padron,
                                 cfg["dominios_sensibles"], sobre=sobre_propios)
                fila = guardados[clave]
                if clave in claves_previas and clave not in originales:
                    originales[clave] = copy.deepcopy(fila)
                    anio_de_previa[clave] = int(fecha_utc[:4]) if fecha_utc else None
                area_previa, _bucket_previo = _bucket_de(fila["archivo"])
                area_final = _fundir_area(area_previa, oc["area"])
                identidades_final = sorted(set(fila["identidades"]) | oc["identidades"])
                bucket_final = modelo.bucket_id(area_final, identidades_final)
                archivo_final = _ruta_relativa(area_final, bucket_final, clave)
                if fila.get("fuentes"):
                    ya = any(fte == fuente for fte in fila["fuentes"])
                else:
                    ya = False
                fila["fuentes"] = fila.get("fuentes", []) + ([] if ya else [fuente])
                fila["identidades"] = identidades_final
                fila["area"] = area_final
                fila["bucket"] = bucket_final          # antes quedaba el viejo en el registro (archivo sí cambiaba)
                if archivo_final != fila["archivo"]:
                    movidas.append((clave, fila["archivo"], archivo_final))
                    fila["archivo"] = archivo_final
                guardados[clave] = fila
                if clave in indice_por_clave:
                    indice_por_clave[clave]["identidades"] = identidades_final
                    indice_por_clave[clave]["area"] = area_final
                    indice_por_clave[clave]["bucket"] = bucket_final
                    indice_por_clave[clave]["archivo"] = archivo_final
                    indice_por_clave[clave]["fuentes"] = fila["fuentes"]
                    indice_por_clave[clave]["sensitivity"] = max(
                        indice_por_clave[clave]["sensitivity"], _sensitivity_de(msg, marcas_msg))
                    indice_por_clave[clave]["cco"] = sorted(
                        set(indice_por_clave[clave]["cco"]) | set(cco_sobre)
                        | {d for m in marcas_msg for d in (m.get("cco") or [])})
                    indice_por_clave[clave]["ses_ids"] = sorted(set(indice_por_clave[clave]["ses_ids"]) | set(ses_ids))
                contador["duplicado"] += 1
                total["duplicados"] += 1
                por_mensaje.append(dict(fila_pm, destino="duplicado", regla="duplicado"))
                if ya:
                    # Misma casilla, carpeta y lote que una fuente ya anotada: colapsa en UN ítem de esa
                    # carpeta. Sin este conteo, el cuadre de la regeneración (`reconstruir.py arbol`) no
                    # puede explicar por qué la carpeta regenerada trae menos ítems que el tar.
                    contador["duplicado_misma_fuente"] += 1
                    total["duplicados_misma_fuente"] += 1
                continue

            # --- primera vez que se ve esta clave: clasificar ---
            resultado_clase = clasificar.clasificar_mensaje(msg, carpeta, cfg, eliminados_entra,
                                                            score_rspamd=score_meta)
            clase = resultado_clase["clase"]
            if clase == "cuarentena" and (resultado_clase.get("motivo") or "").startswith(clasificar.etiqueta_score()):
                total["spam_por_metadatos"] += 1

            if clase in CLASES_DESCARTABLES:
                contador[clase] += 1
                total[f"descartado_{clase}"] += 1
                if clase == "eliminados":
                    eliminados_candidatos[clave] = True
                por_mensaje.append(dict(fila_pm, destino=clase, regla=clase))
                continue

            # Lo que sigue se escribe al fileserver (store o _cuarentena): primero el antivirus.
            if escaner is not None:
                veredicto, detalle = escaner.escanear(datos)
                total["antivirus_escaneados"] += 1
                if veredicto == "malware":
                    contador["malware"] += 1
                    total["malware"] += 1
                    malware.append({"clave": clave, "message_id": mid_norm, "carpeta": carpeta_origen,
                                    "firma": detalle})
                    por_mensaje.append(dict(fila_pm, destino="malware", regla="malware"))
                    continue
                if veredicto == "sin_escanear":
                    total["antivirus_sin_escanear"] += 1
                    sin_escanear.append({"clave": clave, "message_id": mid_norm, "carpeta": carpeta_origen,
                                         "motivo": detalle})

            if clase == "cuarentena":
                contador["cuarentena"] += 1
                total["cuarentena"] += 1
                if a.aplicar:
                    cuarentena.append((clave, f"{clave}.eml", datos))
                por_mensaje.append(dict(fila_pm, destino="cuarentena", regla="cuarentena"))
                continue

            # negocio | boletin: se guarda
            oc = _ocurrencia(msg, carpeta_origen, casilla_participa, marcas_msg, padron, cfg["dominios_sensibles"],
                             sobre=sobre_propios)
            if oc["hay_desconocidos"]:
                direcciones_desconocidas.update({d for d in [de_norm] + para_norm + sobre_propios
                                                 if modelo.identidad_de(d, padron) == modelo.DESCONOCIDA})
            identidades = sorted(oc["identidades"])
            bucket = modelo.bucket_id(oc["area"], identidades)
            archivo = _ruta_relativa(oc["area"], bucket, clave)
            guardados[clave] = {"area": oc["area"], "bucket": bucket, "archivo": archivo,
                               "identidades": identidades, "fuentes": [fuente]}
            if firma_mid is not None:
                claves_mid.firmas[clave] = firma_mid
            indice_por_clave[clave] = _fila_indice(
                msg, clave=clave, mid_norm=mid_norm, fecha_utc=fecha_utc, asunto=asunto, oc=oc, clase=clase,
                guardado=guardados[clave],
                cco=sorted({d for m in marcas_msg for d in (m.get("cco") or [])} | set(cco_sobre)),
                sensitivity=_sensitivity_de(msg, marcas_msg), ses_ids=ses_ids)
            contador[clase] += 1
            total[clase] += 1
            total["guardados_nuevos"] += 1
            por_mensaje.append(dict(fila_pm, destino="guardado", regla=None))
            if oc["valvula"]:
                total["valvula_total"] += 1
                if oc["valvula_por_marca"]:
                    total["valvula_por_marca"] += 1
                if oc["valvula_por_dominio"]:
                    total["valvula_por_dominio"] += 1
            if oc["area"] in AREAS:
                total[f"area_{oc['area']}"] += 1

        sobrante = next(it, None)
        if sobrante is not None:
            sys.exit(f"ingerir.py: el tar trae más eml/ de los que declara mensajes.jsonl ({sobrante.name!r})")

    unicos_de_eliminados = sum(1 for clave in eliminados_candidatos if clave not in guardados)

    # Una marca que no cruzó con ningún mensaje es información perdida: si era Privado/Confidencial, el
    # mensaje quedaría en lo colectivo cuando tenía que ir a reservado (falla ABIERTA). Se cuenta acá y
    # main() rehúsa el --aplicar si hay alguna de esas (fail-closed; --marcas tiene que ser el de ESTA casilla).
    sin_cruzar = [m for m in marcas if id(m) not in marcas_cruzadas]
    resumen_marcas = {
        "total": len(marcas), "cruzadas": len(marcas) - len(sin_cruzar), "sin_cruzar": len(sin_cruzar),
        "sin_cruzar_con_sensitivity": sum(1 for m in sin_cruzar if (m.get("sensitivity") or 0) > 0),
    }

    resumen_meta = None
    if es_captura:
        resumen_meta = {
            "usados": usa_meta, "pendiente_horas": pendiente_horas, "lote_vencido": meta_vencida,
            "completos": total["metadatos_completos"], "pendiente_meta": total["pendiente_meta"],
            "sin_metadatos_vencido": total["sin_metadatos_vencido"], "sin_message_id": total["sin_message_id"],
            "cco_de_sobre": total["cco_de_sobre"], "spam_por_metadatos": total["spam_por_metadatos"],
            "huecos_en_metadatos": len(meta_idx.huecos) if meta_idx is not None else None,
        }

    if cruce_sin_mid is not None:
        mid_total["mid_adoptado"] = cruce_sin_mid.adoptados
        mid_total["mid_ambiguo"] = cruce_sin_mid.ambiguos
    conciliacion = _armar_conciliacion(
        lote=a.lote, casilla=a.casilla, dueno=dueno, fuente=lote_json.get("fuente"),
        eliminados_entra=eliminados_entra, total=total, mid_total=mid_total, por_carpeta=por_carpeta,
        censo_por_carpeta=censo_por_carpeta, direcciones_desconocidas=direcciones_desconocidas,
        unicos_de_eliminados=unicos_de_eliminados, claves_previas_n=len(claves_previas),
        marcas=resumen_marcas,
        antivirus={"corrido": escaner is not None, "escaneados": total["antivirus_escaneados"],
                   "malware": malware, "sin_escanear": sin_escanear},
        metadatos=resumen_meta, cuerpos=_resumen_cuerpos(total, lote_json))

    buckets = _armar_buckets(guardados, padron)
    actualizadas = _actualizadas(originales, guardados, anio_de_previa)

    return {
        "conciliacion": conciliacion, "buckets": buckets,
        "indice_filas": [indice_por_clave[c] for c in sorted(indice_por_clave)],
        "guardados": guardados, "cuarentena": cuarentena, "movidas": movidas,
        "lote_json": lote_json, "dueno": dueno,
        "por_mensaje": por_mensaje, "actualizadas": actualizadas,
        "reemplazos": registro_leer_reemplazos(ruta_registro),
    }


def _resumen_cuerpos(total, lote_json):
    """Bloque `cuerpos` de la conciliación: cuántos .eml del tar llegan sin cuerpo (y cuántos mensajes adjuntos),
    cuántas partes derivó el parser del RTF, y si el tar es de un parser que todavía descartaba el RTF (`-b` en
    `opciones` de lote.json: con ese parser los cuerpos que Outlook guardaba solo como RTF se perdieron)."""
    rtf_descartado = lote_json.get("fuente") == "pst" and "-b" in (lote_json.get("opciones") or [])
    return {
        "sin_cuerpo": total["sin_cuerpo"], "sin_cuerpo_adjunto": total["sin_cuerpo_adjunto"],
        "desde_rtf": {k: total[f"cuerpo_{k}"] for k in ("rtf_html", "rtf_texto", "rtf_plano", "rtf_conservado")},
        "parser": lote_json.get("cuerpo_rtf"),
        "parser_descartaba_rtf": rtf_descartado,
    }


def _actualizadas(originales, guardados, anio_de_previa):
    """Claves que YA estaban en el registro antes de esta corrida y cuya fila cambió (fuente nueva, más
    identidades, otro bucket o área): lo que el índice publicado tiene que actualizar (`vistas.py
    --incremental`). Una fila por clave, ordenada (determinismo)."""
    out = []
    for clave in sorted(originales):
        antes, ahora = originales[clave], guardados[clave]
        if all(antes.get(k) == ahora.get(k) for k in ("area", "archivo", "identidades", "fuentes")):
            continue
        area_previa, bucket_previo = _bucket_de(antes["archivo"])
        area, bucket = _bucket_de(ahora["archivo"])
        out.append({"clave": clave, "anio": anio_de_previa.get(clave),
                    "area_previa": area_previa, "bucket_previo": bucket_previo, "archivo_previo": antes["archivo"],
                    "identidades_previas": antes["identidades"],
                    "area": area, "bucket": bucket, "archivo": ahora["archivo"],
                    "identidades": ahora["identidades"], "fuentes": ahora["fuentes"]})
    return out


# =========================================================================================
# conciliacion.json / buckets.json
# =========================================================================================

def _armar_conciliacion(*, lote, casilla, dueno, fuente, eliminados_entra, total, mid_total, por_carpeta,
                        censo_por_carpeta, direcciones_desconocidas, unicos_de_eliminados, claves_previas_n,
                        marcas, antivirus=None, metadatos=None, cuerpos=None):
    antivirus = antivirus or {"corrido": False, "escaneados": 0, "malware": [], "sin_escanear": []}
    carpetas = []
    total_sin_explicar = 0
    total_no_exportado = 0
    no_nota_censo = collections.Counter()
    fuera_de_alcance = 0
    vacio = {k: 0 for k in ("tar_n", "error_parser", "negocio", "boletin", "duplicado", "cuarentena",
                            "no_deseado", "eliminados", "borrador", "malware")}
    emparejadas = emparejar_carpetas(list(por_carpeta), censo_por_carpeta)
    # Carpetas de correo del censo con ítems que NO aparecen en el tar: sin esto, una carpeta entera que
    # el parser perdiera no se contaría en ningún lado.
    solo_censo = {r: c for r, c in censo_por_carpeta.items()
                  if r not in set(emparejadas.values()) and c.get("n")}
    filas = [(carpeta, por_carpeta[carpeta], censo_por_carpeta.get(emparejadas.get(carpeta)))
             for carpeta in sorted(por_carpeta)]
    for ruta in sorted(solo_censo):
        if solo_censo[ruta].get("tipo") not in (None, "correo"):
            fuera_de_alcance += int(solo_censo[ruta]["n"])   # calendario, contactos, tareas: no entran
            continue
        filas.append((ruta, vacio, solo_censo[ruta]))
    for carpeta, c, censo in filas:
        censo_n = censo.get("n") if censo else None
        if censo is None and censo_por_carpeta:
            censo_n = 0   # hay censo y esta carpeta del tar no está en él: todo lo suyo queda sin explicar
        clases_censo = censo.get("clases") if censo else None
        # `readpst -t e` exporta como correo también convocatorias y reportes (medido 260927: tar = censo
        # carpeta por carpeta). Lo que falta del censo en el tar se explica por esas clases, con tope.
        no_nota = 0
        if clases_censo:
            no_nota = sum(int(clases_censo.get(k, 0)) for k in ("reporte", "reunion", "otro"))
            no_nota_censo.update({k: int(clases_censo.get(k, 0)) for k in ("reporte", "reunion", "otro")})
        # El ítem de control IMAP viene en el tar pero no es del censo: no tapa un faltante real.
        tar_correo = c["tar_n"] - c.get("control_imap", 0)
        no_exportado = min(max((censo_n or 0) - tar_correo, 0), no_nota)
        explicado = (c["negocio"] + c["boletin"] + c["duplicado"] + c["cuarentena"] + c.get("malware", 0)
                    + c["no_deseado"] + c["eliminados"] + c["borrador"] + c["error_parser"]
                    + c.get("pendiente_meta", 0) + c.get("excluida", 0) + no_exportado)
        if censo_n is None and fuente == "captura":
            # La captura no tiene censo de Outlook: se cuadra contra el propio tar (cada mensaje procesado tiene
            # que caer en una regla con nombre; pendiente_meta incluido).
            censo_n = c["tar_n"] - c.get("control_imap", 0)
        sin_explicar = (censo_n - explicado) if censo_n is not None else 0
        # SIN clamp: un sin_explicar NEGATIVO (el tar trae más ítems de los que el censo declaró para
        # esa carpeta) es TAN sospechoso como uno positivo -- no se oculta sumando solo lo positivo.
        total_sin_explicar += sin_explicar if censo_n is not None else 0
        total_no_exportado += no_exportado
        ruta_censo = emparejadas.get(carpeta)
        carpetas.append({
            "carpeta": carpeta, "censo_outlook_ruta": ruta_censo if ruta_censo != carpeta else None,
            "solo_en_censo": c is vacio, "sin_censo": censo is None and bool(censo_por_carpeta),
            "censo_outlook_n": censo_n, "censo_outlook_clases": clases_censo,
            "tar_n": c["tar_n"], "error_parser": c["error_parser"],
            "guardados_nuevos": c["negocio"] + c["boletin"], "duplicados": c["duplicado"],
            "duplicados_misma_fuente": c.get("duplicado_misma_fuente", 0),
            "cuarentena": c["cuarentena"], "malware": c.get("malware", 0), "no_deseado": c["no_deseado"],
            "eliminados": c["eliminados"], "borrador": c["borrador"], "no_exportado_clase": no_exportado,
            "pendiente_meta": c.get("pendiente_meta", 0), "excluida": c.get("excluida", 0),
            "control_imap": c.get("control_imap", 0),
            "sin_explicar": sin_explicar if censo_n is not None else None,
        })

    def _pct(con, n):
        return round(100.0 * con / n, 1) if n else None

    resto_n = mid_total["resto_n"]
    resto_con = mid_total["resto_con_mid"]
    enviados_n = mid_total["enviados_n"]
    enviados_con = mid_total["enviados_con_mid"]

    return {
        "lote": lote, "casilla": casilla, "dueno": dueno, "fuente": fuente,
        "eliminados_entra": eliminados_entra,
        "totales": {
            "tar_eml": total["tar_eml"], "guardados_nuevos": total["guardados_nuevos"],
            "duplicados": total["duplicados"], "duplicados_misma_fuente": total["duplicados_misma_fuente"],
            "message_id_reutilizado": total["message_id_reutilizado"],
            "cuarentena": total["cuarentena"],
            "descartado_malware": total["malware"],
            "descartado_no_deseado": total["descartado_no_deseado"],
            "descartado_eliminados": total["descartado_eliminados"],
            "descartado_borrador": total["descartado_borrador"],
            "excluida_por_el_dueno": total.get("excluida", 0),
            "control_imap": total.get("control_imap", 0),
            "no_exportado_clase": total_no_exportado, "error_parser": total["error_parser"],
            "sin_explicar": total_sin_explicar, "fuera_de_alcance_no_correo": fuera_de_alcance,
            "en_registro_antes_de_esta_corrida": claves_previas_n,
            # captura viva: reglas con nombre de los metadatos (0 en un lote de PST)
            "pendiente_meta": total["pendiente_meta"], "sin_metadatos_vencido": total["sin_metadatos_vencido"],
            "sin_message_id": total["sin_message_id"],
        },
        "metadatos": metadatos,
        "cuerpos": cuerpos,
        "carpetas": carpetas,
        "message_id": {
            "resto_pct": _pct(resto_con, resto_n), "resto_n": resto_n, "resto_con_mid": resto_con,
            "enviados_pct": _pct(enviados_con, enviados_n), "enviados_n": enviados_n,
            "enviados_con_mid": enviados_con,
            # sin Message-ID que adoptaron el de una fila publicada (CruceSinMessageId): entran como duplicados
            "adoptados_del_store": mid_total.get("mid_adoptado", 0),
            "ambiguos_en_el_store": mid_total.get("mid_ambiguo", 0),
        },
        "bcc_recuperado_de_marcas": total["bcc_recuperado_de_marcas"],
        "marcas": marcas,
        # Sin la version de las firmas (va en corrida.json): la conciliacion es determinista para las mismas
        # entradas; el veredicto de un antivirus con firmas nuevas es otra entrada.
        "antivirus": {"corrido": antivirus["corrido"], "escaneados": antivirus["escaneados"],
                      "malware": sorted(antivirus["malware"], key=lambda x: x["clave"]),
                      "sin_escanear": sorted(antivirus["sin_escanear"], key=lambda x: x["clave"])},
        "clases": {
            "negocio": total["negocio"], "boletin": total["boletin"],
            "no_deseado": total["descartado_no_deseado"], "eliminados": total["descartado_eliminados"],
            "borrador": total["descartado_borrador"], "cuarentena": total["cuarentena"],
        },
        "areas": {"colectivo": total["area_colectivo"], "reservado": total["area_reservado"]},
        "valvula": {"total": total["valvula_total"], "por_marca": total["valvula_por_marca"],
                   "por_dominio": total["valvula_por_dominio"]},
        "direcciones_propias_sin_identidad": len(direcciones_desconocidas),
        # Son direcciones de los dominios propios (no contenido): quien decide dice si cada una es alta en el
        # padrón (override) o queda reservada.
        "direcciones_propias_sin_identidad_mensajes": dict(sorted(direcciones_desconocidas.items())),
        "unicos_de_eliminados": unicos_de_eliminados,
        "no_nota_en_censo": dict(no_nota_censo),
        "etiquetas_purview": total["etiquetas_purview"],
    }


def _armar_buckets(guardados, padron):
    agrupado = collections.defaultdict(lambda: {"identidades": set(), "n": 0})
    for fila in guardados.values():
        area, bucket = _bucket_de(fila["archivo"])
        g = agrupado[(area, bucket)]
        g["identidades"] |= set(fila["identidades"])
        g["n"] += 1
    out = []
    for (area, bucket), g in sorted(agrupado.items()):
        identidades = sorted(g["identidades"])
        out.append({"bucket": bucket, "area": area, "identidades": identidades,
                   "grupos": modelo.grupos_de_bucket(identidades, padron), "n": g["n"]})
    return out


def _render_informe(c):
    L = []
    L.append(f"Lote: {c['lote']}  ·  casilla: {c['casilla']}  ·  dueño: {c['dueno']}  ·  fuente: {c['fuente']}")
    L.append(f"Elementos eliminados: {'entra' if c['eliminados_entra'] else 'no entra'}")
    L.append("")
    t = c["totales"]
    L.append(f"Total .eml en el tar: {t['tar_eml']}  (ya en el registro antes de esta corrida: "
             f"{t['en_registro_antes_de_esta_corrida']})")
    L.append(f"  guardados nuevos   : {t['guardados_nuevos']}")
    L.append(f"  duplicados         : {t['duplicados']}  (en la misma carpeta: "
             f"{t.get('duplicados_misma_fuente', 0)})")
    L.append(f"  cuarentena (spam)  : {t['cuarentena']}")
    L.append(f"  malware (ClamAV)   : {t.get('descartado_malware', 0)}")
    L.append(f"  Correo no deseado  : {t['descartado_no_deseado']}")
    L.append(f"  Elementos eliminados: {t['descartado_eliminados']}")
    L.append(f"  Borrador/Salida    : {t['descartado_borrador']}")
    if t.get("excluida_por_el_dueno"):
        L.append(f"  excluidas (dueño)  : {t['excluida_por_el_dueno']}  (--excluir-carpeta: no tocan el store)")
    L.append(f"  no exportado (parser, clase reporte/reunión/otro): {t['no_exportado_clase']}")
    L.append(f"  error del parser (bytes: null en mensajes.jsonl): {t['error_parser']}")
    md = c.get("metadatos")
    if md:
        L.append(f"  pendiente de metadatos (no se ingiere todavía): {md['pendiente_meta']}")
        L.append(f"  regla sin_metadatos_vencido (entró sin ellos, > {md['pendiente_horas']} h): "
                 f"{md['sin_metadatos_vencido']}")
        L.append(f"  regla sin_message_id (sin con qué cruzar metadatos): {md['sin_message_id']}")
    L.append(f"  SIN EXPLICAR       : {t['sin_explicar']}" + ("  <<< revisar" if t["sin_explicar"] else ""))
    L.append(f"Fuera de alcance (calendario, contactos, tareas; no entran): {t['fuera_de_alcance_no_correo']}")
    if t.get("control_imap"):
        L.append(f"Ítems ocultos de control IMAP (no son correo, el censo no los cuenta): {t['control_imap']}")
    cu = c.get("cuerpos")
    if cu:
        alerta = cu["sin_cuerpo"] or cu["sin_cuerpo_adjunto"] or cu["parser_descartaba_rtf"]
        L.append(f"Cuerpos: sin cuerpo {cu['sin_cuerpo']} · mensajes adjuntos sin cuerpo {cu['sin_cuerpo_adjunto']} · "
                 f"derivados del RTF {cu['desde_rtf']}" + ("  <<< revisar" if alerta else ""))
        if cu["parser_descartaba_rtf"]:
            L.append("  !! tar de un parser con `readpst -b`: los cuerpos que Outlook guardaba solo como RTF se "
                     "PERDIERON -- re-parsear el .pst con el parser actual (README del parser)")
        elif cu["sin_cuerpo"] or cu["sin_cuerpo_adjunto"]:
            L.append(textos.t("ingerir.informe_sin_cuerpo"))
    if md:
        L.append(f"Metadatos de la captura: usados={md['usados']} · completos {md['completos']} · Cco del sobre en "
                 f"{md['cco_de_sobre']} · spam por Rspamd de los metadatos {md['spam_por_metadatos']} · huecos "
                 f"{md['huecos_en_metadatos']}")
    L.append("")
    L.append("Por carpeta:")
    for f in c["carpetas"]:
        nota = (f"  [en Outlook: {f['censo_outlook_ruta']}]" if f["censo_outlook_ruta"] else "") \
            + ("  [solo en el censo]" if f["solo_en_censo"] else "") \
            + ("  [no está en el censo]" if f["sin_censo"] else "")
        L.append(f"  {f['carpeta']}{nota}: censo={f['censo_outlook_n']} tar={f['tar_n']} "
                 f"guardados={f['guardados_nuevos']} dup={f['duplicados']} cuarentena={f['cuarentena']} "
                 f"no_deseado={f['no_deseado']} eliminados={f['eliminados']} borrador={f['borrador']} "
                 f"no_exportado={f['no_exportado_clase']} sin_explicar={f['sin_explicar']}")
    L.append("")
    mid = c["message_id"]
    L.append(f"% con Message-ID -- resto: {mid['resto_pct']}% ({mid['resto_con_mid']}/{mid['resto_n']})"
             f"  ·  Enviados: {mid['enviados_pct']}% ({mid['enviados_con_mid']}/{mid['enviados_n']})")
    if mid.get("adoptados_del_store") or mid.get("ambiguos_en_el_store"):
        L.append(f"Sin Message-ID que ya estaban en el store (mismo remitente, segundo, asunto y destinatario): "
                 f"{mid.get('adoptados_del_store', 0)} adoptaron su Message-ID y entran como duplicados"
                 f" · {mid.get('ambiguos_en_el_store', 0)} con más de un candidato (siguen por su clave de respaldo)")
    L.append(f"Bcc recuperado de marcas: {c['bcc_recuperado_de_marcas']}")
    m = c["marcas"]
    L.append(f"Marcas de Outlook: {m['cruzadas']}/{m['total']} cruzadas · sin cruzar {m['sin_cruzar']} "
             f"(con Privado/Confidencial: {m['sin_cruzar_con_sensitivity']})"
             + ("  <<< bloquea --aplicar" if m["sin_cruzar_con_sensitivity"] else ""))
    av = c.get("antivirus") or {}
    if av.get("corrido"):
        L.append(f"Antivirus (clamd): {av['escaneados']} escaneados · malware {len(av['malware'])} · "
                 f"sin escanear {len(av['sin_escanear'])}")
        for x in av["malware"]:
            L.append(f"  - malware {x['firma']} · {x['carpeta']} · {x['message_id'] or x['clave'][:16]}")
        for x in av["sin_escanear"]:
            L.append(f"  - sin escanear ({x['motivo']}) · {x['carpeta']} · {x['message_id'] or x['clave'][:16]}")
    else:
        L.append(textos.t("ingerir.informe_antivirus_no_corrido"))
    L.append(f"Clases: {c['clases']}")
    L.append(f"Áreas: {c['areas']}")
    L.append(f"Válvula: {c['valvula']}")
    L.append(f"Direcciones propias sin identidad: {c['direcciones_propias_sin_identidad']}")
    for d, n in c["direcciones_propias_sin_identidad_mensajes"].items():
        L.append(f"  - {d}: {n} mensaje(s)")
    L.append(f"Únicos de Elementos eliminados: {c['unicos_de_eliminados']}")
    L.append(f"No-notas del censo (convocatorias = reunion; readpst las exporta como correo, entran como "
             f"cualquier mail salvo lo que falte en 'no exportado'): {c['no_nota_en_censo']}")
    L.append(f"Mensajes con etiqueta Purview: {c['etiquetas_purview']}")
    return "\n".join(L) + "\n"


# =========================================================================================
# --aplicar: escritura al store (UNC, salvo el escape hatch de prueba)
# =========================================================================================

def _validar_store(ruta, permitir_local):
    """Una raíz que vale para el proveedor de `almacen` (`nucleo/store_fs.py`); nunca un directorio local que se llama igual."""
    motivo = store_fs.validar_raiz(ruta, permitir_local)
    if motivo:
        sys.exit(f"ingerir.py: --store {motivo}")


def _escribir_archivo(ruta_final, datos):
    ruta_final = Path(ruta_final)
    ruta_final.parent.mkdir(parents=True, exist_ok=True)
    parcial = ruta_final.with_name(ruta_final.name + ".parcial")
    with open(parcial, "wb") as fh:
        fh.write(datos)
        fh.flush()
        os.fsync(fh.fileno())
    if os.path.getsize(parcial) != len(datos):
        os.remove(parcial)
        raise RuntimeError(f"tamaño no coincide al escribir {ruta_final}")
    os.replace(parcial, ruta_final)


# -----------------------------------------------------------------------------------------
# Publicación del registro: nunca `os.replace` sobre un registro existente
# -----------------------------------------------------------------------------------------
# Incidente: en un montaje CIFS, `os.replace(parcial, registro.sqlite)` con el registro
# abierto por OTRO cliente que permitía borrado (FILE_SHARE_DELETE: cualquier lector Linux CIFS, o un
# programa de Windows que lo pida) terminó en ENOENT y el registro vigente quedó en borrado pendiente:
# desapareció al cerrarse ese handle. Prueba sintética real: v2 y v4 reproducen ENOENT + pérdida; con un lector
# que niega borrado da EACCES sin pérdida. Por eso el registro se publica en dos renames hacia nombres
# AUSENTES (el cliente no tiene destino que borrar) y el vigente se aparta, no se pisa.
# Los `.eml` y la cuarentena conservan `_escribir_archivo`; esta corrección protege el registro común.

REGISTRO_PUBLICADO = "registro.sqlite"
# Terminan en `.sqlite` y empiezan con `registro`: `baja.py` también recorre los que queden tras un fallo.
PREFIJO_PUBLICACION = "registro_publicacion_"
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


class PublicacionRegistroError(RuntimeError):
    """La publicación del registro no se completó. `estado` dice qué quedó en `_log` (solo nombres)."""

    def __init__(self, mensaje, estado):
        super().__init__(f"{mensaje} · {json.dumps(estado, ensure_ascii=False, sort_keys=True)}")
        self.estado = dict(estado)


def _err(ex):
    return f"{type(ex).__name__} errno={errno.errorcode.get(ex.errno, ex.errno)}"


def _cargar_renameat2():
    if os.name == "nt":
        return None
    try:
        import ctypes
        f = ctypes.CDLL(None, use_errno=True).renameat2
        f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        f.restype = ctypes.c_int
        return f
    except (OSError, AttributeError):
        return None


_renameat2 = _cargar_renameat2()


class RenombreNoSoportado(OSError):
    """El sistema no ofrece un rename que rehúse pisar: se rehúsa publicar (fail-closed), nunca `os.rename`."""


def _renombrar_sin_pisar(origen, destino):
    """Rename que rehúsa pisar `destino` (FileExistsError si está). Windows: `os.rename` (MoveFileExW sin
    REPLACE_EXISTING). POSIX: solo `renameat2(RENAME_NOREPLACE)`; si no está o el FS no lo acepta
    (EINVAL/ENOSYS/EOPNOTSUPP), `RenombreNoSoportado` -- fail-closed, sin caer a `os.rename`, que pisaría."""
    origen, destino = os.fspath(origen), os.fspath(destino)
    if os.name == "nt":
        os.rename(origen, destino)
        return
    if _renameat2 is None:
        raise RenombreNoSoportado(errno.ENOSYS, "renameat2 no disponible: no hay rename sin pisar", origen)
    import ctypes
    if _renameat2(_AT_FDCWD, os.fsencode(origen), _AT_FDCWD, os.fsencode(destino), _RENAME_NOREPLACE) == 0:
        return
    e = ctypes.get_errno()
    if e in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
        raise RenombreNoSoportado(e, f"RENAME_NOREPLACE no soportado aquí ({os.strerror(e)})", origen, None, destino)
    raise OSError(e, os.strerror(e), origen, None, destino)


def _nombre_libre(carpeta, tipo):
    for _ in range(8):
        sello = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S")
        ruta = carpeta / f"{PREFIJO_PUBLICACION}{tipo}_{sello}_{secrets.token_hex(4)}.sqlite"
        if not os.path.lexists(ruta):
            return ruta
    raise PublicacionRegistroError(f"sin nombre libre para el {tipo}", {"carpeta": str(carpeta)})


def publicar_registro(store, datos, lock=None):
    """Publica `datos` como `<store>/_log/registro.sqlite` sin pisar nunca el vigente:

      1. parcial con nombre único (creación exclusiva) + fsync, releído por tamaño y SHA-256;
      2. si hay registro vigente, se APARTA a un previo de nombre único ausente (rename sin pisar). Si un lector
         lo tiene abierto negando el borrado, este rename falla y el vigente queda intacto;
      3. parcial -> `registro.sqlite`, sin pisar: si apareció un destino inesperado, se rechaza. Si este paso
         falla, el previo vuelve a su nombre SOLO si el destino sigue ausente; el parcial se conserva;
      4. relectura del publicado (SHA-256); si no coincide, el previo NO se retira;
      5. recién entonces se retira el previo (no se acumula una copia por lote cuando la publicación pasa).

    Devuelve el estado (`paso` = "ok"); un fallo levanta `PublicacionRegistroError` con lo que quedó en `_log`."""
    log = Path(store) / "_log"
    log.mkdir(parents=True, exist_ok=True)
    final = log / REGISTRO_PUBLICADO
    sha = hashlib.sha256(datos).hexdigest()
    estado = {"final": REGISTRO_PUBLICADO, "sha256": sha, "parcial": None, "previo": None, "paso": "parcial"}

    parcial = _nombre_libre(log, "parcial")
    with open(parcial, "xb") as fh:
        fh.write(datos)
        fh.flush()
        os.fsync(fh.fileno())
    estado["parcial"] = parcial.name
    if os.path.getsize(parcial) != len(datos) or store_fs.sha256_archivo(parcial) != sha:
        raise PublicacionRegistroError("el parcial no relee igual (se conserva; el vigente no se tocó)", estado)
    if lock is not None:
        lock.refrescar()

    previo = None
    if os.path.lexists(final):
        estado["paso"] = "previo"
        previo = _nombre_libre(log, "previo")
        try:
            _renombrar_sin_pisar(final, previo)
        except OSError as ex:
            raise PublicacionRegistroError(
                f"no se pudo apartar el registro vigente ({_err(ex)}): queda intacto; parcial conservado",
                estado) from ex
        estado["previo"] = previo.name

    estado["paso"] = "final"
    try:
        _renombrar_sin_pisar(parcial, final)
    except OSError as ex:
        estado["restaurado"] = False
        if previo is not None and not os.path.lexists(final):
            try:
                _renombrar_sin_pisar(previo, final)
                estado["restaurado"], estado["previo"] = True, None
            except OSError as ex2:
                estado["error_restaurar"] = _err(ex2)
        raise PublicacionRegistroError(f"no se pudo mover el parcial a {REGISTRO_PUBLICADO} ({_err(ex)}); "
                                       "parcial conservado", estado) from ex
    estado["parcial"] = None

    estado["paso"] = "relectura"
    try:
        releido = store_fs.sha256_archivo(final)
    except OSError as ex:
        releido = _err(ex)
    if releido != sha:
        estado["releido"] = releido
        raise PublicacionRegistroError("el registro publicado no relee igual: el previo NO se retira", estado)

    estado["paso"] = "retiro"
    if previo is not None:
        try:
            os.remove(previo)
            estado["previo"] = None
        except OSError as ex:
            estado["aviso"] = f"previo verificado pero no retirado ({_err(ex)}): {previo.name}"
            print(f"ingerir.py: aviso: {estado['aviso']}", file=sys.stderr)
    estado["paso"] = "ok"
    return estado


def aplicar_store(a, resultado, tar_eml_por_clave):
    """Escribe al store (UNC o montaje CIFS): cada mensaje guardado nuevo, los que cambiaron de bucket, el spam
    a `_cuarentena`, y publica el registro (`publicar_registro`: sin pisar el vigente).

    Cambio de bucket (CONTRATO §5.5): se COPIA al bucket nuevo y se borra el viejo -- una copia hereda la
    DACL del bucket nuevo; mover dentro del volumen conservaría la vieja. Si el mensaje ya estaba en el store
    (de un lote anterior), los bytes salen del archivo guardado (se conserva la copia original); si es nuevo de
    esta corrida, del tar. Solo si no hay ninguno de los dos queda en `sin_bytes_para_mover`."""
    store = Path(a.store)
    _validar_store(a.store, getattr(a, "permitir_store_local", False))
    for area in AREAS:
        if not (store / "store" / area).is_dir():
            sys.exit(f"ingerir.py: --aplicar rehusado -- no existe el área en el store: {store / 'store' / area}")
    lock = getattr(a, "lock", None)

    origen_movida = {}                     # clave -> archivo ANTES de la corrida (el primer 'viejo')
    for clave, archivo_viejo, _nuevo in resultado["movidas"]:
        origen_movida.setdefault(clave, archivo_viejo)

    escritos, movidos, sin_bytes = 0, 0, []
    for clave, fila in sorted(resultado["guardados"].items()):
        destino = store_fs.en_raiz(store, fila["archivo"])
        if clave in origen_movida:
            viejo = store_fs.en_raiz(store, origen_movida[clave])
            datos = viejo.read_bytes() if viejo.is_file() else tar_eml_por_clave.get(clave)
            if datos is None:
                sin_bytes.append(clave)
                continue
            _escribir_archivo(destino, datos)
            if viejo.is_file() and os.path.normcase(str(viejo)) != os.path.normcase(str(destino)):
                os.remove(viejo)
            movidos += 1
        elif clave in tar_eml_por_clave:
            _escribir_archivo(destino, tar_eml_por_clave[clave])
        else:
            continue  # ya estaba en el registro y no cambió de bucket en esta corrida: nada que escribir
        escritos += 1
        if lock is not None and escritos % REFRESCO_LOCK == 0:
            lock.refrescar()

    n_cuarentena = 0
    if resultado["cuarentena"]:
        carpeta_cuarentena = store / "_cuarentena" / a.lote
        carpeta_cuarentena.mkdir(parents=True, exist_ok=True)
        for _clave, nombre, datos in resultado["cuarentena"]:
            _escribir_archivo(carpeta_cuarentena / nombre, datos)
            n_cuarentena += 1

    # `main()` ya escribió `--trabajo/registro.sqlite` (local, completo) antes de llamar acá: se
    # publica ESE archivo tal cual, sin reconstruirlo una segunda vez, y sin `os.replace` sobre el vigente
    # (`publicar_registro`).
    registro_local = Path(a.trabajo) / "registro.sqlite"
    with open(registro_local, "rb") as fh:
        publicacion = publicar_registro(store, fh.read(), lock)

    return {"escritos": escritos, "movidos": movidos, "cuarentena": n_cuarentena, "sin_bytes_para_mover": sin_bytes,
            "registro": publicacion}


# =========================================================================================
# CLI
# =========================================================================================

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tar", required=True, help="<lote>.tar (contrato: README.md)")
    ap.add_argument("--padron", required=True, help=textos.t("ingerir.ayuda_padron"))
    ap.add_argument("--marcas", help=textos.t("ingerir.ayuda_marcas"))
    ap.add_argument("--censo", help=textos.t("ingerir.ayuda_censo"))
    ap.add_argument("--casilla", required=True, help="dirección de la casilla-fuente (su dueño sale del padrón)")
    ap.add_argument("--lote", required=True, help="mismo identificador de lote que pst_copiar.py/parsear.py")
    ap.add_argument("--clasificacion", required=True, help="clasificacion.json")
    ap.add_argument("--trabajo", required=True, help="carpeta LOCAL de salida (se crea si no existe)")
    ap.add_argument("--store", help=textos.t("ingerir.ayuda_store"))
    ap.add_argument("--eliminados", choices=("entra", "no"), default="no",
                    help="si 'Elementos eliminados' entra al store (default: no; se informan las dos cuentas)")
    ap.add_argument("--excluir-carpeta", action="append",
                    help="carpeta (ruta de Outlook o del tar, con sus subcarpetas) que el dueño deja fuera del archivo: "
                         "no toca el store; regla `excluida` en la conciliación y el cuadre (repetible)")
    ap.add_argument("--aplicar", action="store_true", help="escribe al store (default: ensayo)")
    ap.add_argument("--antivirus", default=config.valor("antivirus.destino"),
                    help=textos.t("ingerir.ayuda_antivirus", destino=config.valor("antivirus.destino")))
    ap.add_argument("--meta", help="carpeta de meta/AAAAMMDD.jsonl (captura viva: veredicto de Rspamd y sobre de "
                                   "Postfix por Message-ID); se ignora en un lote de PST")
    ap.add_argument("--pendiente-horas", type=float, default=PENDIENTE_HORAS,
                    help=f"cuánto se espera a los metadatos de un mensaje capturado (default {PENDIENTE_HORAS})")
    almacenamiento = ap.add_mutually_exclusive_group()
    almacenamiento.add_argument("--bytes-dir", help=textos.t("ingerir.ayuda_bytes_dir"))
    almacenamiento.add_argument("--bytes-desde-tar", action="store_true",
                                help="con --aplicar: relee cada mensaje desde el tar sin comprimir por offset y "
                                     "verifica su SHA-256 contra lo escaneado; evita staging adicional y RAM")
    ap.add_argument("--permitir-store-local", action="store_true", help=argparse.SUPPRESS)  # SOLO tests
    a = ap.parse_args()

    if a.aplicar and not a.store:
        sys.exit("ingerir.py: --aplicar necesita --store")
    if not a.aplicar:
        return _main_corrida(a)
    _validar_store(a.store, a.permitir_store_local)
    try:
        with lock_store.tomar(a.store, proceso="ingerir.py") as lk:
            a.lock = lk
            return _main_corrida(a)
    except lock_store.LockOcupado as ex:
        sys.exit(f"ingerir.py: --aplicar rehusado -- {ex}")


def _main_corrida(a):

    a.escaner, version_av = None, None
    esc = antivirus.Escaner(a.antivirus)
    if esc.disponible():
        a.escaner, version_av = esc, esc.version()
    elif a.aplicar and not a.permitir_store_local:
        sys.exit(textos.t("ingerir.antivirus_caido", destino=a.antivirus))
    else:
        print(f"AVISO: clamd no responde en {a.antivirus}: ensayo SIN antivirus (el informe lo marca).")

    trabajo = Path(a.trabajo)
    trabajo.mkdir(parents=True, exist_ok=True)
    if a.aplicar and getattr(a, "bytes_dir", None):
        # Antes del escaneo (horas): un --bytes-dir con contenido o sin lugar corta acá, no al final.
        _BytesEnDisco.crear(a.bytes_dir, a.tar).raiz.rmdir()

    firma_tar = _BytesEnTar.firma(a.tar) if getattr(a, "bytes_desde_tar", False) else None
    resultado = ingerir(a)
    if firma_tar is not None and _BytesEnTar.firma(a.tar) != firma_tar:
        raise RuntimeError("--bytes-desde-tar: el tar cambió durante la clasificación; no se escribe al store")
    a.firma_tar = firma_tar

    with open(trabajo / "conciliacion.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(resultado["conciliacion"], fh, ensure_ascii=False, indent=1, sort_keys=True)
    with open(trabajo / "buckets.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(resultado["buckets"], fh, ensure_ascii=False, indent=1)
    with open(trabajo / "indice_filas.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for fila in resultado["indice_filas"]:
            fh.write(json.dumps(fila, ensure_ascii=False, sort_keys=True) + "\n")
    with open(trabajo / "indice_actualizadas.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for fila in resultado["actualizadas"]:
            fh.write(json.dumps(fila, ensure_ascii=False, sort_keys=True) + "\n")
    with open(trabajo / "informe.txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(_render_informe(resultado["conciliacion"]))
    registro_escribir(trabajo / "registro.sqlite", resultado["guardados"], resultado["reemplazos"])
    with open(trabajo / "corrida.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"lote": a.lote, "casilla": a.casilla, "dueno": resultado["dueno"],
                  "fuente": resultado["lote_json"].get("fuente"), "aplicar": a.aplicar,
                  "eliminados": a.eliminados, "antivirus": version_av,
                  "generado": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")},
                 fh, ensure_ascii=False, indent=1)

    c = resultado["conciliacion"]
    print(f"OK (ensayo)" if not a.aplicar else "OK (aplicado)")
    print(f"  tar: {c['totales']['tar_eml']}  guardados: {c['totales']['guardados_nuevos']}  "
         f"duplicados: {c['totales']['duplicados']}  cuarentena: {c['totales']['cuarentena']}  "
         f"malware: {c['totales']['descartado_malware']}  sin_explicar: {c['totales']['sin_explicar']}")
    cu = c["cuerpos"]
    print(f"  sin cuerpo: {cu['sin_cuerpo']} (mensajes adjuntos: {cu['sin_cuerpo_adjunto']})  derivados del RTF: "
          f"{sum(cu['desde_rtf'].values())}" + ("  !! tar de un parser con -b: cuerpos solo-RTF perdidos"
                                                if cu["parser_descartaba_rtf"] else ""))
    print(f"  \U0001F4C1 {trabajo}")

    if a.aplicar:
        # Gate de salida (00_Convenciones_ICM §14): no se escribe un lote con ítems sin explicar ni con
        # una marca Privado/Confidencial que no cruzó (ese mensaje quedaría colectivo por error).
        motivos = []
        if c["totales"]["sin_explicar"]:
            motivos.append(f"{c['totales']['sin_explicar']} ítem(s) sin explicar en la conciliación")
        if c["marcas"]["sin_cruzar_con_sensitivity"]:
            motivos.append(f"{c['marcas']['sin_cruzar_con_sensitivity']} marca(s) Privado/Confidencial sin "
                           "cruzar (¿--marcas de otra casilla? ¿clave de respaldo distinta?)")
        if motivos:
            sys.exit("ingerir.py: --aplicar rehusado -- " + "; ".join(motivos)
                     + f". Revisá {trabajo / 'informe.txt'} y corregí antes de aplicar.")
        # Segunda pasada streaming (el tar no es seekable): se vuelve a recorrer para juntar los
        # bytes de lo que hay que ESCRIBIR (guardados nuevos + movidos de bucket) -- más simple y
        # liviano en RAM que cachear el lote entero "por las dudas" durante `ingerir()`. La
        # cuarentena ya trae sus bytes en `resultado["cuarentena"]` (se leyeron una sola vez, en la
        # primera pasada, porque `--aplicar` es la excepción: ahí SÍ hace falta escribirlos).
        tar_eml_por_clave = _releer_bytes_a_escribir(a, resultado)
        try:
            r = aplicar_store(a, resultado, tar_eml_por_clave)
        finally:
            if isinstance(tar_eml_por_clave, _BytesEnDisco):
                tar_eml_por_clave.limpiar()     # staging local con correo real: se borra siempre
                print(f"  staging de --bytes-dir borrado: {tar_eml_por_clave.raiz}")
        print(f"  aplicado: {r['escritos']} archivo(s) al store ({r['movidos']} cambiaron de bucket), "
              f"{r['cuarentena']} a _cuarentena")
        if resultado["actualizadas"]:
            print(f"  {len(resultado['actualizadas'])} fila(s) ya publicadas cambiaron (fuente/bucket): "
                  f"vistas.py --incremental --actualizadas {trabajo / 'indice_actualizadas.jsonl'}")
        if r["sin_bytes_para_mover"]:
            print(f"  !! {len(r['sin_bytes_para_mover'])} mensaje(s) cambiaron de bucket pero no están ni en el "
                 f"store ni en este tar: revisar a mano.")

    if c["totales"]["sin_explicar"]:
        return 1
    return 0


def _releer_bytes_a_escribir(a, resultado):
    """Bytes de los .eml que `aplicar_store` necesita escribir: los NUEVOS de este lote (todo lo que
    está en `indice_filas`, que solo lleva claves nuevas-de-esta-corrida) y los que cambiaron de bucket
    (`movidas`) si además son nuevos de esta corrida. Segunda pasada streaming sobre el mismo `--tar`
    (más simple y liviano en RAM que cachear el lote entero "por si acaso" durante `ingerir()`)."""
    necesarias = {f["clave"] for f in resultado["indice_filas"]} | {c for c, _v, _n in resultado["movidas"]}
    if not necesarias:
        return {}
    if getattr(a, "bytes_desde_tar", False):
        return _BytesEnTar(a.tar, resultado["por_mensaje"], necesarias, a.firma_tar)
    out = {}
    if getattr(a, "bytes_dir", None):
        out = _BytesEnDisco.crear(a.bytes_dir, a.tar)
    solo = getattr(a, "solo_archivos", None)
    decisiones = {p["archivo"]: p.get("clave") for p in resultado["por_mensaje"]
                  if p.get("destino") in ("guardado", "duplicado")}
    with _lote_en_streaming(a.tar) as (crudos, tar, it):
        mensajes_meta = {m["archivo"]: m for m in (json.loads(l) for l in
                         crudos["mensajes.jsonl"].decode("utf-8").split("\n") if l.strip())}
        for miembro in it:
            meta = mensajes_meta.get(miembro.name)
            if meta is None or meta.get("bytes") is None or (solo is not None and miembro.name not in solo):
                continue
            datos = tar.extractfile(miembro).read()
            # Usar la decisión de la PRIMERA pasada: una clave variante no se recalcula solo por MID.
            clave = decisiones.get(miembro.name)
            if clave in necesarias and clave not in out:     # la primera ocurrencia, como en ingerir()
                out[clave] = datos
    return out


class _BytesEnTar:
    """Referencias al tar SIN comprimir: cada lectura valida identidad/tamaño/mtime y SHA-256 del mensaje
    que se clasificó y escaneó en la primera pasada. No crea archivos ni mantiene cuerpos en RAM.
    La huella por mensaje también detecta una alteración que conserve tamaño y fecha del tar."""

    @staticmethod
    def firma(ruta):
        st = os.stat(ruta)
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns

    def __init__(self, tar, filas, necesarias, firma):
        self.tar, self._firma, self._refs = Path(tar), firma, {}
        if self.firma(self.tar) != firma:
            raise RuntimeError("--bytes-desde-tar: el tar cambió después del escaneo")
        for fila in sorted(filas, key=lambda f: f.get("destino") != "guardado"):
            clave = fila.get("clave")
            if (clave not in necesarias or clave in self._refs or "_offset_tar" not in fila
                    or fila.get("destino") not in (None, "guardado", "duplicado")):
                continue
            offset, largo, sha = fila["_offset_tar"], fila["bytes"], fila["_sha256_leido"]
            if offset < 0 or largo < 0 or offset + largo > firma[2] or not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise RuntimeError("--bytes-desde-tar: referencia fuera del tar o sin huella válida")
            self._refs[clave] = offset, largo, sha

    def __contains__(self, clave):
        return clave in self._refs

    def __getitem__(self, clave):
        offset, largo, sha = self._refs[clave]
        with self.tar.open("rb") as fh:
            st = os.fstat(fh.fileno())
            if (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) != self._firma:
                raise RuntimeError("--bytes-desde-tar: el tar cambió después del escaneo")
            fh.seek(offset)
            datos = fh.read(largo)
        if len(datos) != largo or hashlib.sha256(datos).hexdigest() != sha:
            raise RuntimeError(f"--bytes-desde-tar: {clave[:12]} no coincide con los bytes escaneados")
        return datos

    def get(self, clave, default=None):
        return self[clave] if clave in self else default


class _BytesEnDisco:
    """`--bytes-dir`: los bytes que `aplicar_store` va a escribir, en un directorio LOCAL en vez de la RAM.

    Por qué (un lote real de 34.651 .eml y 23,2 GiB): `_releer_bytes_a_escribir` junta en memoria TODO lo nuevo del lote,
    más de lo que la PC tiene libre (MemoryError recién después de horas de escaneo). Mismo
    contrato que el dict (`in`, `get`, `[]`, asignación): `aplicar_store` no cambia. Un archivo por clave, comprimido
    con zlib (`.z`: el antivirus de la PC no ve un .eml suelto que poner en cuarentena a mitad de la escritura -- la
    PC no tiene exclusión --, y ocupa menos), con el largo original verificado al leerlo; el directorio se crea vacío
    (rehúsa uno con contenido) y `limpiar()` lo borra al terminar, también si `aplicar_store` falla (es correo real
    fuera del store)."""

    MARGEN = 2 * 1024 ** 3

    def __init__(self, raiz):
        self.raiz = Path(raiz)
        self._largos = {}

    @classmethod
    def crear(cls, raiz, tar):
        raiz = Path(raiz)
        if raiz.exists() and any(raiz.iterdir()):
            sys.exit(f"ingerir.py: --bytes-dir {raiz} no está vacío: no se pisa (borrarlo a mano si es de una corrida "
                     "cortada)")
        raiz.mkdir(parents=True, exist_ok=True)
        libre = shutil.disk_usage(raiz).free
        necesario = os.path.getsize(tar) + cls.MARGEN       # cota: nunca se escribe más que el tar entero
        if libre < necesario:
            raiz.rmdir()
            sys.exit(f"ingerir.py: --bytes-dir {raiz}: {libre / 1024 ** 3:.1f} GiB libres, hacen falta "
                     f"{necesario / 1024 ** 3:.1f} (el tamaño del tar + 2 GiB)")
        return cls(raiz)

    def _ruta(self, clave):
        return self.raiz / clave[:2] / (clave + ".z")

    def __setitem__(self, clave, datos):
        ruta = self._ruta(clave)
        ruta.parent.mkdir(exist_ok=True)
        comprimido = zlib.compress(datos, 1)
        with open(ruta, "wb") as fh:
            fh.write(comprimido)
        if ruta.stat().st_size != len(comprimido):
            raise RuntimeError(f"--bytes-dir: tamaño distinto al escribir {ruta}")
        self._largos[clave] = len(datos)

    def __contains__(self, clave):
        return clave in self._largos

    def __getitem__(self, clave):
        if clave not in self._largos:
            raise KeyError(clave)
        datos = zlib.decompress(self._ruta(clave).read_bytes())
        if len(datos) != self._largos[clave]:
            raise RuntimeError(f"--bytes-dir: {clave[:12]} no relee con su largo original")
        return datos

    def get(self, clave, default=None):
        return self[clave] if clave in self._largos else default

    def __len__(self):
        return len(self._largos)

    def limpiar(self):
        shutil.rmtree(self.raiz, ignore_errors=True)
        if self.raiz.exists():
            print(f"  !! no se pudo borrar todo el staging de --bytes-dir: {self.raiz} (borrarlo a mano)")


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
