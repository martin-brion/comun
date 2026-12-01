r"""captura.py - Captura viva del correo copiado (BCC) a la casilla de archivo, por IMAPS.

Cuando el servidor de correo copia cada mensaje aceptado (entrante y saliente) a una casilla de archivo (o
`archivo+<id>@` por subdireccion), este modulo baja esa casilla y arma el mismo `<lote>.tar` que produce el parser
(CONTRATO.md, seccion 5, lote). NO extrae ni concilia nada: eso es `ingerir.py`.

SOLO LECTURA en el servidor: EXAMINE (select readonly) + BODY.PEEK en todas las carpetas. Nunca hace STORE ni
EXPUNGE: no marca \Seen, no borra. `bajar` es incremental por UID (+ UIDVALIDITY: si una carpeta se recrea, sus UID
viejos ya no significan lo mismo y se recaptura entera) contra el archivo de `--estado`.

Lo propio del servidor (host, puerto, prefijo de las credenciales, cabeceras de antispam) lo da el proveedor de
`archivo.captura/1` (CONTRATO §2.3); un proveedor sin la capacidad `imap` hace salir los verbos con `NoAplica`. Las
credenciales se piden al gestor de secretos de la instalacion como `<prefijo>_USER` y `<prefijo>_PASS`.

Uso:
    python -m archivo captura listar --casilla <casilla de archivo> [--n 50]
    python -m archivo captura bajar  --casilla <casilla> --lote "<nombre>" --out <carpeta> [--estado <json>]
    [--host <servidor>] [--cred PREFIJO] en los dos: otra casilla u otro servidor.

`listar`: solo metadatos por mensaje (UID, carpeta, Delivered-To, X-Original-To, Message-ID, cantidad de
destinatarios To/Cc, headers de antispam presentes, tamaño) a stdout. NADA de cuerpos ni de asunto/from (eso ya es
contenido de correo): ni siquiera se pide. `bajar`: baja el RFC822 completo (necesario para el .eml) de lo nuevo desde
el ultimo `--estado` y arma `<lote>.tar`. `--out` es una carpeta LOCAL de staging (se crea si hace falta), no el
servidor de archivos: por eso no hay ensayo/--aplicar (esa gate es para escrituras al servidor de archivos o al de
correo; aca ambas son de solo lectura o a un scratch local descartable). Nunca pisa un `<lote>.tar` existente: cada
corrida es un lote nuevo.

La copia BCC no trae ningun header de antispam (el BCC reenvia el mensaje ORIGINAL, antes de que el servidor agregue
los suyos): el veredicto hay que traerlo de los metadatos por Message-ID. Las cabeceras de antispam se informan solo
si el mensaje ya las traia al llegar (reenvios, otra fuente).

`purgar` (cinta transportadora: vacia la casilla de lo que YA esta archivado). Es el UNICO verbo que escribe en la
casilla, y solo borra un mensaje si pasa TODOS los gates:
  1. la bitacora de la ingesta viva (`nucleo/bitacora.py`) lo da por ingerido hace mas de `--dias`;
  2. su destino se puede verificar AHORA en el store: guardado/duplicado -> la clave esta en el registro
     (`_log\registro.sqlite`) y el archivo releido tiene el SHA-256 que anoto la ingesta; cuarentena -> idem en
     `_cuarentena\<lote>\<clave>.eml`; descartado (malware, no_deseado...) -> con la regla anotada;
  3. el mensaje de la casilla es EXACTAMENTE el que se capturo: mismo tamaño y mismo SHA-256 de los bytes (se baja
     de nuevo con BODY.PEEK antes de borrar).
Borra con `UID STORE +FLAGS.SILENT (\Deleted)` + `UID EXPUNGE` de esos UID nada mas (exige UIDPLUS: un EXPUNGE
pelado se llevaria cualquier otro \Deleted) y relee que ya no esten. Ensayo por defecto.
"""
import argparse
import datetime
import email
import email.header
import hashlib
import imaplib
import io
import json
import re
import sqlite3
import sys
import tarfile
from email.utils import getaddresses
from pathlib import Path
from urllib.parse import quote

from . import config, puntos, secretos, textos
from .errores import ConfigError
from .nucleo import bitacora, store_fs

#: El gestor de secretos de la instalacion (`archivo.secretos`).
get_secret = secretos.obtener


def _texto(clave, generico, **valores):
    """El texto de la instalacion, o el generico si la clave todavia no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)

# Lo que cambia de una instalacion a otra (CONTRATO §3.2, [captura]); se lee al importar y, sin configuracion, da el
# valor neutro. Lo que se usa al conectar sale del proveedor de `captura`, al usarlo.
VERSION = "1.0"
HOST_IMAP = config.valor("captura.host", None)
PUERTO_IMAP = config.valor("captura.puerto", 993)
TIMEOUT = config.valor("captura.timeout", 90)
LOTE_FETCH = 50   # mensajes por FETCH en `listar`

TAG_DOMINIO = dict(config.valor("captura.etiquetas_dominio", {}))

#: Los nombres que el modulo viejo tenia como constantes y que ahora da el proveedor de `captura` al pedirlos.
_DEL_PROVEEDOR = ("CAMPOS_SPAM", "CAMPOS_HEADER")


def _imap():
    """El proveedor de `captura` configurado, que tiene que saber bajar por IMAP (`NoAplica` si no)."""
    prov = puntos.proveedor("captura")
    return puntos.exigir("captura", prov, "imap")


def __getattr__(nombre):
    if nombre == "CAMPOS_SPAM":
        return tuple(_imap().campos_spam)
    if nombre == "CAMPOS_HEADER":
        return _campos_header()
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")


def __dir__():
    return sorted(set(globals()) | set(_DEL_PROVEEDOR))


def _campos_header():
    return "DELIVERED-TO X-ORIGINAL-TO MESSAGE-ID TO CC DATE " + " ".join(h.upper() for h in _imap().campos_spam)


def _pref_de(direccion):
    """El prefijo de los secretos de esa casilla (`<prefijo>_USER` y `<prefijo>_PASS`): lo da el proveedor."""
    return _imap().prefijo_credencial(direccion)


def conectar(casilla, host=None, pref=None):
    """Login IMAP con las credenciales del gestor de secretos. Devuelve (M, user).
    `host`/`pref` distintos: exportar una casilla de otro servidor."""
    prov = _imap()
    pref = pref or prov.prefijo_credencial(casilla)
    host = host or HOST_IMAP or prov.host_imap
    user = (get_secret(pref + "_USER") or "").strip()
    pwd = get_secret(pref + "_PASS")
    if not user or not pwd:
        sys.exit(_texto("captura.sin_credenciales", "[{prefijo}] sin credenciales de {casilla} en el gestor de secretos",
                       prefijo=pref, casilla=casilla))
    M = imaplib.IMAP4_SSL(host, prov.puerto_imap)
    M.socket().settimeout(prov.timeout_imap)
    M.login(user, pwd)
    return M, user


def _origen(a):
    """(host, pref) del Namespace; un llamador que no los trae (p. ej. los tests) queda en el del proveedor."""
    return getattr(a, "host", None) or HOST_IMAP or _imap().host_imap, getattr(a, "cred", None)


def _q(nombre):
    """Entrecomilla un nombre de carpeta IMAP si hace falta (espacios, comillas u otros no-alfanumericos)."""
    if re.match(r"^[A-Za-z0-9_.\-]+$", nombre or ""):
        return nombre
    return '"' + nombre.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sin_comillas(nombre):
    n = nombre or ""
    if n.startswith('"') and n.endswith('"') and len(n) >= 2:
        n = n[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return n


_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+"(?P<sep>[^"]*)"\s+(?P<name>.+)$')


def _carpetas(M):
    """[(nombre_imap, separador), ...] de TODAS las carpetas seleccionables (INBOX + subcarpetas), via LIST.
    Orden estable (alfabetico) para que `bajar` procese siempre en el mismo orden (determinismo)."""
    typ, datos = M.list()
    if typ != "OK":
        sys.exit("LIST fallo: no pude enumerar las carpetas de la casilla")
    out = []
    for linea in datos or []:
        if not linea:
            continue
        m = _LIST_RE.match(linea.decode(errors="replace") if isinstance(linea, bytes) else linea)
        if not m:
            continue
        if "noselect" in m.group("flags").lower():
            continue   # carpeta contenedora, sin mensajes propios
        out.append((_sin_comillas(m.group("name").strip()), m.group("sep") or "."))
    return sorted(out)


def _normalizada(nombre, sep):
    """`carpeta` para el tar/jsonl: mismo separador '/' que usa el censo del cliente de correo (CONTRATO §5.2)."""
    return nombre.replace(sep, "/") if sep and sep != "/" else nombre


def _uidvalidity(M, nombre):
    typ, datos = M.status(_q(nombre), "(UIDVALIDITY)")
    if typ != "OK" or not datos or not datos[0]:
        return None
    m = re.search(rb"UIDVALIDITY (\d+)", datos[0])
    return int(m.group(1)) if m else None


def _uids(M, nombre):
    """UIDs de TODOS los mensajes de la carpeta, ascendente. EXAMINE: solo lectura, no toma lock de escritura."""
    typ, _sel = M.select(_q(nombre), readonly=True)
    if typ != "OK":
        return None
    typ, datos = M.uid("SEARCH", None, "ALL")
    if typ != "OK" or not datos or not datos[0]:
        return []
    return sorted(int(x) for x in datos[0].split())


def _h(msg, k):
    """Header como `str` o None: un header con bytes crudos vuelve como `email.header.Header`
    (misma trampa que `nucleo/headers.valor_header`, medida en un lote real)."""
    v = msg.get(k)
    return None if v is None else str(v)


def _meta(msg):
    """Metadatos de un mensaje ya parseado (email.message). Nada de cuerpo ni de asunto/from."""
    spam = {k: _h(msg, k) for k in _imap().campos_spam if _h(msg, k)}
    mid = (_h(msg, "Message-ID") or "").strip() or None
    return {
        "delivered_to": _h(msg, "Delivered-To"),
        "x_original_to": _h(msg, "X-Original-To"),
        "message_id": mid,
        "n_to": len(getaddresses([str(v) for v in msg.get_all("To", [])])),
        "n_cc": len(getaddresses([str(v) for v in msg.get_all("Cc", [])])),
        "spam": spam,
        "fecha": _h(msg, "Date"),
    }


def cmd_listar(a):
    casilla = (a.casilla or "").strip().lower()
    M, user = conectar(casilla, *_origen(a))
    total = 0
    try:
        for nombre, _sep in _carpetas(M):
            uids = _uids(M, nombre)
            if uids is None:
                print(f"  {nombre}: no accesible (EXAMINE fallo)")
                continue
            uids = uids[-a.n:] if a.n else uids
            for i in range(0, len(uids), LOTE_FETCH):
                lote = ",".join(str(u) for u in uids[i:i + LOTE_FETCH])
                typ, resp = M.uid("FETCH", lote, f"(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({_campos_header()})])")
                if typ != "OK":
                    continue
                for parte in resp:
                    if not isinstance(parte, tuple):
                        continue
                    cab = parte[0].decode(errors="replace")
                    uid = cab.split("UID ", 1)[1].split(None, 1)[0].strip(")") if "UID " in cab else "?"
                    tam = cab.split("RFC822.SIZE ", 1)[1].split(None, 1)[0].strip(")") if "RFC822.SIZE " in cab else "?"
                    meta = _meta(email.message_from_bytes(parte[1]))
                    total += 1
                    print(f"{nombre:30} uid:{uid:<8} {tam:>8}B  to:{meta['n_to']} cc:{meta['n_cc']}  "
                          f"mid:{'si' if meta['message_id'] else 'NO'}  spam:{','.join(meta['spam']) or '-'}  "
                          f"Delivered-To:{meta['delivered_to'] or '-'}  X-Original-To:{meta['x_original_to'] or '-'}")
        print(f"--- {user} · {total} mensaje(s) ---")
        return 0
    finally:
        try:
            M.logout()
        except Exception:
            pass


CAMPOS_DSN = ("Reporting-MTA", "Arrival-Date", "Final-Recipient", "Original-Recipient", "Action", "Status",
              "Remote-MTA", "Diagnostic-Code", "Last-Attempt-Date")
MESES_IMAP = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _campos_dsn(texto):
    """Lineas `Campo: valor` de un delivery-status (RFC 3464), con las continuaciones unidas."""
    out, previo = [], None
    for linea in texto.splitlines():
        if linea[:1] in (" ", "\t") and previo is not None:
            out[-1] = out[-1] + " " + linea.strip()
            continue
        k = linea.split(":", 1)[0].strip()
        previo = k if k in CAMPOS_DSN else None
        if previo:
            out.append(linea.strip())
    return out


def _dsn(msg):
    """(campos del delivery-status, Message-ID del original devuelto). Solo lo tecnico del rechazo: ni el texto
    del aviso ni el mail original (es contenido del area que lo mando)."""
    campos, mid_original = [], None
    for parte in msg.walk():
        tipo, nombre = parte.get_content_type(), (parte.get_filename() or "").lower()
        if tipo == "message/delivery-status":
            for sub in parte.get_payload() if parte.is_multipart() else []:
                campos += _campos_dsn(sub.as_string())
            if not parte.is_multipart():
                campos += _campos_dsn((parte.get_payload(decode=True) or b"").decode(errors="replace"))
        elif nombre == "details.txt" or (tipo == "text/plain" and nombre.endswith(".txt") and "detail" in nombre):
            campos += _campos_dsn((parte.get_payload(decode=True) or b"").decode(errors="replace"))
        elif tipo in ("message/rfc822", "text/rfc822-headers") and mid_original is None:
            if tipo == "message/rfc822" and parte.is_multipart():
                mid_original = _h(parte.get_payload(0), "Message-ID")
            else:
                cab = email.message_from_bytes(parte.get_payload(decode=True) or b"")
                mid_original = _h(cab, "Message-ID")
    return campos, (mid_original or "").strip() or None


def cmd_rebotes(a):
    """Avisos de rebote (DSN de MAILER-DAEMON) que la casilla de archivo capturo desde --desde: por aviso, quien lo
    recibio (el remitente del mail rebotado), el Message-ID del original y los campos del delivery-status. Solo
    lectura (BODY.PEEK)."""
    casilla = (a.casilla or "").strip().lower()
    d = datetime.date.fromisoformat(a.desde)
    desde = f"{d.day:02d}-{MESES_IMAP[d.month - 1]}-{d.year}"
    M, user = conectar(casilla, *_origen(a))
    total = 0
    try:
        for nombre, _sep in _carpetas(M):
            typ, _sel = M.select(_q(nombre), readonly=True)
            if typ != "OK":
                continue
            typ, datos = M.uid("SEARCH", None, "SINCE", desde, "FROM", '"MAILER-DAEMON"')
            uids = datos[0].split() if typ == "OK" and datos and datos[0] else []
            for uid in uids:
                typ, resp = M.uid("FETCH", uid, "(BODY.PEEK[])")
                crudo = next((p[1] for p in resp or [] if isinstance(p, tuple)), None) if typ == "OK" else None
                if not crudo:
                    continue
                msg = email.message_from_bytes(crudo)
                campos, mid = _dsn(msg)
                if a.grep and not any(a.grep.lower() in c.lower() for c in campos):
                    continue
                total += 1
                print(f"{nombre} uid:{uid.decode()}  {_h(msg, 'Date') or '-'}  "
                      f"para:{_h(msg, 'Delivered-To') or _h(msg, 'To') or '-'}")
                print(f"    original: {mid or '-'}")
                if not campos:
                    # Sin delivery-status no es un DSN: suele ser la RESPUESTA AUTOMATICA del receptor, que fue al
                    # Return-Path del servicio de envio, y ese la cuenta como rebote transitorio sin diagnosticCode.
                    # El asunto ("Re: <el nuestro>") alcanza para atarla al envio.
                    asunto = str(email.header.make_header(email.header.decode_header(_h(msg, "Subject") or "")))
                    campos = [f"sin delivery-status: NO es un rechazo (respuesta del receptor) · "
                              f"{msg.get_content_type()} · asunto: {asunto}"]
                for c in campos:
                    print(f"    {c[:400]}")
        print(f"--- {user} · {total} aviso(s) de rebote desde {a.desde} ---")
        return 0
    finally:
        try:
            M.logout()
        except Exception:
            pass


def _cargar_estado(ruta, casilla):
    if not ruta.is_file():
        return {"casilla": casilla, "carpetas": {}}
    try:
        e = json.loads(ruta.read_text(encoding="utf-8"))
    except (ValueError, OSError) as ex:
        sys.exit(f"{ruta}: no se pudo leer el estado ({ex})")
    if e.get("casilla") != casilla:
        sys.exit(f"{ruta} es el estado de {e.get('casilla')!r}, no de {casilla!r}: --estado apunta a otra casilla.")
    e.setdefault("carpetas", {})
    return e


def _guardar_estado(ruta, estado):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(ruta)


def _escribir_tar(destino, archivos):
    """Tar SIN comprimir, miembros en orden alfabetico, mtime fijo (determinismo): contrato de CONTRATO §5.2."""
    with tarfile.open(destino, "w") as tf:
        for ruta in sorted(archivos):
            datos = archivos[ruta]
            info = tarfile.TarInfo(name=ruta)
            info.size = len(datos)
            info.mtime = 0
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(datos))


def cmd_bajar(a):
    casilla = (a.casilla or "").strip().lower()
    if not a.lote or a.lote.strip() != a.lote or any(c in a.lote for c in "\\/"):
        sys.exit(r"--lote es el NOMBRE del lote (sin '\' ni '/', sin espacios en los bordes): se usa tal cual "
                 "para <lote>.tar")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    destino = out / f"{a.lote}.tar"
    if destino.exists():
        sys.exit(f"{destino} ya existe: elegi un --lote distinto (cada corrida de `bajar` es un lote nuevo).")
    estado_ruta = Path(a.estado) if a.estado else out / "estado_captura.json"
    estado = _cargar_estado(estado_ruta, casilla)

    M, user = conectar(casilla, *_origen(a))
    eml_bytes, mensajes, censo, logs = {}, [], [], []
    n_errores = 0
    try:
        for nombre, sep in _carpetas(M):
            uv = _uidvalidity(M, nombre)
            previo = estado["carpetas"].get(nombre) or {"uidvalidity": uv, "uids": []}
            if uv is not None and previo.get("uidvalidity") not in (None, uv):
                logs.append(f"{nombre}: UIDVALIDITY cambio ({previo.get('uidvalidity')} -> {uv}); se recaptura "
                            "la carpeta entera (los UID viejos ya no identifican los mismos mensajes).")
                previo = {"uidvalidity": uv, "uids": []}
            vistos = set(previo.get("uids") or [])
            todos = _uids(M, nombre)
            if todos is None:
                logs.append(f"{nombre}: no accesible (EXAMINE fallo), se saltea")
                continue
            nuevos = sorted(u for u in todos if u not in vistos)
            carpeta_norm = _normalizada(nombre, sep)
            contador = 0
            for uid in nuevos:
                typ, resp = M.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if typ != "OK" or not resp or not isinstance(resp[0], tuple):
                    logs.append(f"{nombre} uid {uid}: FETCH fallo, se saltea (no se marca como bajado)")
                    n_errores += 1
                    continue
                crudo = resp[0][1]
                meta = _meta(email.message_from_bytes(crudo))
                contador += 1
                archivo = f"eml/{carpeta_norm}/{contador:05d}.eml"
                eml_bytes[archivo] = crudo
                mensajes.append({
                    "archivo": archivo, "carpeta": carpeta_norm, "bytes": len(crudo),
                    "sha256": hashlib.sha256(crudo).hexdigest(),
                    "message_id": meta["message_id"], "fecha": meta["fecha"],
                })
                vistos.add(uid)
            estado["carpetas"][nombre] = {"uidvalidity": uv, "uids": sorted(vistos)}
            censo.append({"carpeta": carpeta_norm, "n_eml": contador})
    finally:
        try:
            M.logout()
        except Exception:
            pass

    lote_meta = {
        "lote": a.lote,
        "fuente": "captura",
        "origen": casilla,
        # [verificar] no aplica a fuente="captura": no hay un blob unico de origen (a diferencia de un .pst),
        # cada mensaje ya lleva su propio sha256 en mensajes.jsonl.
        "sha256_origen": None,
        "herramienta": "captura.py (imaplib, stdlib)",
        "version": VERSION,
        "opciones": {"casilla": casilla, "host": _origen(a)[0], "n_folders": len(censo)},
        "generado": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "n_eml": len(mensajes),
        "n_errores": n_errores,
    }
    jsonl = "".join(json.dumps(m, ensure_ascii=False, sort_keys=True) + "\n"
                    for m in sorted(mensajes, key=lambda m: m["archivo"]))

    archivos = dict(eml_bytes)
    archivos["lote.json"] = json.dumps(lote_meta, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    archivos["censo_fuente.json"] = json.dumps(sorted(censo, key=lambda c: c["carpeta"]),
                                               ensure_ascii=False, indent=1).encode("utf-8")
    archivos["mensajes.jsonl"] = jsonl.encode("utf-8")
    archivos["herramienta.log"] = ("\n".join(logs) + ("\n" if logs else "")).encode("utf-8")

    _escribir_tar(destino, archivos)
    _guardar_estado(estado_ruta, estado)
    print(f"OK: {destino}  ({len(mensajes)} mensaje(s) nuevo(s), {n_errores} error(es), {len(censo)} carpeta(s))")
    for l in logs:
        print("  ! " + l)
    print(f"  estado: {estado_ruta}")
    return 1 if n_errores else 0


# =========================================================================================
# purgar: vaciar archivo@ de lo que ya esta archivado y verificado (ver docstring del modulo)
# =========================================================================================

DIAS_PURGA = config.valor("captura.dias_purga", 7)
TANDA_PURGA = 500       # UID por STORE/EXPUNGE


def _registro_ro(store):
    """{clave: archivo} del registro publicado, abierto en solo lectura (nunca se escribe desde aca)."""
    ruta = Path(store) / "_log" / "registro.sqlite"
    if not ruta.is_file():
        sys.exit(f"purgar: no existe el registro del store ({ruta}): nada se puede verificar, nada se borra")
    p = ruta.absolute().as_posix()
    if p.startswith("//"):
        p = "////" + p.lstrip("/")       # UNC: file:////servidor/share/... (autoridad vacia; CONTRATO §5.6)
    elif not p.startswith("/"):
        p = "/" + p                      # C:/... -> file:/C:/...
    con = sqlite3.connect("file:" + quote(p, safe="/:") + "?mode=ro&immutable=1", uri=True)
    try:
        return dict(con.execute("SELECT clave, archivo FROM mensajes"))
    finally:
        con.close()


def verificar_en_store(fila, store, registro):
    """None si el destino del mensaje se verifica HOY en el store; si no, el motivo (no se borra)."""
    destino = fila.get("destino")
    if destino in bitacora.DESCARTES_CON_REGLA:
        return None if fila.get("regla") else "descartado sin regla anotada"
    if destino in ("guardado", "duplicado"):
        archivo = registro.get(fila.get("clave"))
        if not archivo:
            return "la clave no esta en el registro del store"
        ruta = store_fs.en_raiz(store, archivo)
    elif destino == "cuarentena":
        ruta = Path(store) / "_cuarentena" / fila["lote"] / f"{fila.get('clave')}.eml"
    else:
        return f"destino {destino!r} no purgable"
    if not fila.get("sha256_store"):
        return "sin huella del store en la bitacora"
    if not ruta.is_file():
        return "el archivo no esta en el store"
    if store_fs.sha256_archivo(ruta) != fila["sha256_store"]:
        return "el archivo del store no tiene el SHA-256 esperado"
    return None


def _uid_tamanos(M):
    """{uid: RFC822.SIZE} de la carpeta seleccionada (solo metadatos)."""
    typ, datos = M.uid("FETCH", "1:*", "(UID RFC822.SIZE)")
    out = {}
    if typ != "OK":
        return out
    for parte in datos or []:
        cab = parte[0] if isinstance(parte, tuple) else parte
        if not cab:
            continue
        txt = cab.decode(errors="replace") if isinstance(cab, bytes) else str(cab)
        mu, ms = re.search(r"UID (\d+)", txt), re.search(r"RFC822\.SIZE (\d+)", txt)
        if mu and ms:
            out[int(mu.group(1))] = int(ms.group(1))
    return out


def _capacidades(M):
    """Las capacidades del server DESPUES del login. imaplib deja en `M.capabilities` las del saludo, antes de
    autenticar, y Dovecot anuncia UIDPLUS recien autenticado: con un saludo como `IMAP4REV1 SASL-IR
    LOGIN-REFERRALS ID ENABLE IDLE LITERAL+ AUTH=PLAIN AUTH=LOGIN` la purga rehusaba siempre."""
    try:
        typ, dat = M.capability()
        if typ == "OK" and dat:
            ult = dat[-1]
            txt = ult.decode(errors="replace") if isinstance(ult, bytes) else str(ult)
            return {c.upper() for c in txt.split()}
    except (imaplib.IMAP4.error, OSError, AttributeError):
        pass
    return {c.upper() for c in (getattr(M, "capabilities", ()) or ())}


def cmd_purgar(a):
    casilla = (a.casilla or "").strip().lower()
    motivo = store_fs.validar_raiz(a.store, permitir_local=getattr(a, "permitir_store_local", False))
    if motivo:
        sys.exit(f"purgar: --store {motivo}")
    ahora = getattr(a, "ahora", None) or datetime.datetime.now(datetime.timezone.utc)
    con = bitacora.abrir(a.bitacora)
    try:
        return _purgar(a, con, casilla, ahora)
    finally:
        con.close()


def _purgar(a, con, casilla, ahora):
    corte = (ahora - datetime.timedelta(days=a.dias)).isoformat(timespec="seconds")
    candidatos = bitacora.elegibles_purga(con, casilla, corte)
    registro = _registro_ro(a.store) if candidatos else {}
    aprobados, rechazos = {}, {}
    for f in candidatos:
        m = verificar_en_store(f, a.store, registro)
        if m:
            rechazos[m] = rechazos.get(m, 0) + 1
        elif f.get("sha256_crudo") and f.get("bytes") is not None:
            aprobados[f["sha256_crudo"]] = f["bytes"]
    print(f"purgar {casilla}: {len(candidatos)} ingerido(s) hace mas de {a.dias} dia(s) sin purgar; "
          f"{len(aprobados)} verificado(s) en el store; rechazados por gate: {rechazos or '-'}")
    if not aprobados:
        return 0

    tamanos = set(aprobados.values())
    M, user = conectar(casilla, *_origen(a))
    borrados, encontrados = [], set()
    try:
        # antes de bajar nada: sin UIDPLUS no se borra, y verificar ~10 mil mensajes es bajar GB para nada
        if a.aplicar and "UIDPLUS" not in _capacidades(M):
            sys.exit("purgar: el server no anuncia UIDPLUS: sin UID EXPUNGE no se borra nada (un EXPUNGE "
                     "pelado se llevaria cualquier otro mensaje marcado)")
        for nombre, _sep in _carpetas(M):
            uv = _uidvalidity(M, nombre)
            if M.select(_q(nombre), readonly=True)[0] != "OK":
                continue
            a_borrar = []
            for uid, tam in sorted(_uid_tamanos(M).items()):
                if tam not in tamanos:
                    continue
                typ, resp = M.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if typ != "OK" or not resp or not isinstance(resp[0], tuple):
                    continue
                sha = hashlib.sha256(resp[0][1]).hexdigest()
                if sha in aprobados:
                    a_borrar.append((uid, sha))
            if not a_borrar:
                continue
            encontrados |= {s for _u, s in a_borrar}
            print(f"  {nombre}: {len(a_borrar)} mensaje(s) archivado(s) y verificado(s)"
                  + ("" if a.aplicar else " (ensayo: no se borra)"))
            if not a.aplicar:
                continue
            if M.select(_q(nombre), readonly=False)[0] != "OK" or _uidvalidity(M, nombre) != uv:
                sys.exit(f"purgar: {nombre} cambio entre la lectura y el borrado (UIDVALIDITY): no se borra nada")
            # en tandas: miles de UID en un solo comando quedan cerca del tope de linea de Dovecot (64 KB). Cada tanda
            # se relee y se anota apenas se verifico: si una siguiente falla, lo ya borrado queda anotado y lo que
            # falta se reintenta en la corrida siguiente
            for i in range(0, len(a_borrar), TANDA_PURGA):
                tanda = a_borrar[i:i + TANDA_PURGA]
                conjunto = ",".join(str(u) for u, _s in tanda)
                if M.uid("STORE", conjunto, "+FLAGS.SILENT", r"(\Deleted)")[0] != "OK":
                    sys.exit(f"purgar: STORE \\Deleted fallo en {nombre}")
                if M.uid("EXPUNGE", conjunto)[0] != "OK":
                    sys.exit(f"purgar: UID EXPUNGE fallo en {nombre} (quedaron marcados \\Deleted: revisar a mano)")
                typ, dat = M.uid("SEARCH", "UID", conjunto)
                if typ != "OK" or not dat:
                    sys.exit(f"purgar: no se pudo releer {nombre} despues del EXPUNGE (quedan sin anotar)")
                ult = dat[-1] or b""
                quedan = (ult.decode(errors="replace") if isinstance(ult, bytes) else str(ult)).split()
                if quedan:
                    sys.exit(f"purgar: despues del EXPUNGE siguen {len(quedan)} UID en {nombre}")
                borrados.extend(u for u, _s in tanda)
                bitacora.marcar_purgado(con, casilla, sorted({s for _u, s in tanda}),
                                        ahora.isoformat(timespec="seconds"))
    finally:
        try:
            M.logout()
        except Exception:
            pass
    print(f"purgar {casilla}: {'borrados' if a.aplicar else 'a borrar (ensayo)'} {len(borrados) if a.aplicar else len(encontrados)}"
          f" UID · verificados que no aparecen en la casilla: {len(set(aprobados) - encontrados)} (no se tocan)")
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Captura viva del correo BCC-copiado (mailcow) por IMAPS.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("listar", help="metadatos por mensaje, todas las carpetas (solo lectura, nada de cuerpos)")
    p.add_argument("--casilla", required=True, help=_texto("captura.ayuda_casilla", "direccion de la casilla de archivo"))
    p.add_argument("--n", type=int, default=50, help="maximo de mensajes a listar POR CARPETA (0 = todos; default 50)")

    p = sub.add_parser("rebotes", help="avisos de rebote (DSN) capturados: solo los campos tecnicos del rechazo")
    p.add_argument("--casilla", required=True)
    p.add_argument("--desde", required=True, help="AAAA-MM-DD")
    p.add_argument("--grep", default=None, help="solo los avisos con este texto en sus campos (p. ej. un dominio)")

    p = sub.add_parser("bajar", help="baja lo nuevo desde el ultimo --estado y arma <lote>.tar")
    p.add_argument("--casilla", required=True)
    p.add_argument("--lote", required=True, help="nombre del lote: se usa tal cual para <lote>.tar (no pisa uno existente)")
    p.add_argument("--out", required=True, help="carpeta LOCAL de staging (se crea si no existe)")
    p.add_argument("--estado", default=None, help="JSON de estado incremental (default <out>/estado_captura.json)")

    p = sub.add_parser("purgar", help="borra de la casilla lo ya archivado y verificado (ensayo sin --aplicar)")
    p.add_argument("--casilla", required=True)
    p.add_argument("--bitacora", required=True, help=_texto("captura.ayuda_bitacora", "ingesta.sqlite de la ingesta viva (nucleo/bitacora.py)"))
    p.add_argument("--store", required=True, help=_texto("captura.ayuda_store", "raiz del archivo (UNC o montaje CIFS)"))
    p.add_argument("--dias", type=int, default=DIAS_PURGA, help=f"antiguedad minima de la ingesta (default {DIAS_PURGA})")
    p.add_argument("--aplicar", action="store_true", help="borra de verdad (default: ensayo)")

    for p in sub.choices.values():   # otro server/credencial: exportar una casilla de otro servidor
        p.add_argument("--host", default=HOST_IMAP, help=f"server IMAP (default {HOST_IMAP})")
        p.add_argument("--cred", default=None, help=_texto("captura.ayuda_cred", "prefijo de los secretos (default: el que da el proveedor de captura)"))

    a = ap.parse_args()
    _imap()      # sin la capacidad `imap` el verbo sale con NoAplica (CONTRATO §2.3), antes de tocar nada
    return {"listar": cmd_listar, "rebotes": cmd_rebotes, "bajar": cmd_bajar, "purgar": cmd_purgar}[a.cmd](a)


def como_script():
    """Lo que hacia el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
