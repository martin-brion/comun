"""Lectura y cambios de Outlook por COM: el corazón del adaptador de Outlook (ver CONTRATO §7.1)."""
import argparse
import hashlib
import json
import os
import re
import sys

from .. import politicas
from . import ventana as outlook_ui   # Display con watchdog: ningun proceso queda rehen de una ventana de Outlook

# Carpetas por defecto de MAPI (olDefaultFolders). Alias -> constante.
_DEFAULT_FOLDERS = {
    "inbox": 6, "bandeja": 6, "entrada": 6,
    "enviados": 5, "sent": 5,
    "borradores": 16, "drafts": 16,
    "eliminados": 3, "papelera": 3, "deleted": 3,
    "salida": 4, "outbox": 4,
    "junk": 23, "spam": 23, "no deseado": 23, "correo electrónico no deseado": 23,
}
_OL_MAIL = 43          # olMail (saltea reuniones/notificaciones)


def _ns():
    """Namespace MAPI del Outlook de escritorio (perfil default ya logueado)."""
    import win32com.client as win32
    return win32.Dispatch("Outlook.Application").GetNamespace("MAPI")


def _store_de_cuenta(ns, cuenta):
    """Devuelve el Store cuyo SmtpAddress (o DisplayName) coincide con `cuenta`. `cuenta=None`
    -> None (= store default del perfil que corre). Un perfil puede tener varias casillas POP3,
    cada una su propio store (la personal suele ser el default; las generales son stores
    aparte) -> sin esto solo se leia el default. Falla ruidoso si no la encuentra."""
    if not cuenta:
        return None
    c = cuenta.strip().lower()
    for acc in ns.Accounts:
        try:
            if (acc.SmtpAddress or "").lower() == c:
                return acc.DeliveryStore
        except Exception:
            pass
    for st in ns.Stores:                       # fallback: por nombre visible del store
        try:
            if (st.DisplayName or "").lower() == c:
                return st
        except Exception:
            pass
    disponibles = [a.SmtpAddress for a in ns.Accounts]
    raise ValueError(f"casilla/store no encontrada: {cuenta!r}. Disponibles: {disponibles}")


def carpetas(raiz="inbox", cuenta=None, profundidad=3):
    """Arbol de subcarpetas de `raiz` (default inbox) con el conteo de items de cada una. Devuelve
    [{ruta, n}] en orden de recorrido; `ruta` es RELATIVA a la raiz -> se pega tal cual en
    `mover --carpeta`. Sin esto, archivar es a ciegas: la taxonomia de buckets numerados anida las
    carpetas de entidad ('02 Proveedores/Empresa') y el nombre suelto ya no resuelve."""
    ns = _ns()
    base = _carpeta(ns, raiz, cuenta)
    out = []

    def bajar(f, prefijo, nivel):
        for sub in f.Folders:
            try:
                nombre = sub.Name or "?"
                ruta = f"{prefijo}/{nombre}" if prefijo else nombre
                out.append({"ruta": ruta, "n": sub.Items.Count})
                if nivel < profundidad:
                    bajar(sub, ruta, nivel + 1)
            except Exception:
                continue

    bajar(base, "", 1)
    return out


_TIPOS_ITEM = {0: "correo", 1: "calendario", 2: "contactos", 3: "tareas", 4: "diario",
               5: "notas", 6: "post", 7: "listas"}      # Folder.DefaultItemType (olItemType)


def _stores_a_censar(ns, cuenta=None, todas=False):
    """[(store, smtp)]: el de `cuenta` (o el default) o TODOS los archivos de datos del perfil,
    incluidos los PST agregados a mano (archivos viejos): no son casilla de nadie y por eso se
    olvidan en un recambio o en un backfill. `smtp` = casilla que entrega en ese store, o ''."""
    entrega = {}
    for acc in ns.Accounts:
        try:
            entrega[acc.DeliveryStore.StoreID] = acc.SmtpAddress or ""
        except Exception:
            pass
    if todas:
        return [(st, entrega.get(st.StoreID, "")) for st in ns.Stores]
    st = _store_de_cuenta(ns, cuenta) or ns.DefaultStore
    return [(st, entrega.get(st.StoreID, ""))]


def _stores_o_copia(ns, cuenta=None, todas=False, pst=None, casilla=None):
    """([(store, smtp)], store_a_desmontar | None). Con `pst`, una COPIA de un PST de otra PC: no es la entrega
    de ninguna cuenta del perfil (y su nombre visible puede repetir el de una casilla propia), así que se monta
    por ruta y el dueño se declara en `casilla`, que queda como `smtp` del censo."""
    if not pst:
        return _stores_a_censar(ns, cuenta, todas), None
    st, montado = montar_pst(ns, pst)
    return [(st, (casilla or "").strip().lower())], (st if montado else None)


_CLASES = {"nota": "IPM.Note%", "reporte": "REPORT.%", "reunion": "IPM.Schedule%"}   # PR_MESSAGE_CLASS
_PR_CREATION_TIME = "http://schemas.microsoft.com/mapi/proptag/0x30070040"            # UTC via PropertyAccessor


def _familia(clase):
    c = (clase or "").upper()
    if c.startswith("IPM.NOTE"):
        return "nota"
    if c.startswith("REPORT."):
        return "reporte"
    if c.startswith("IPM.SCHEDULE"):
        return "reunion"
    return "otro"


def _creado_utc(it):
    """Cuándo entró el ítem a ESTE store, en UTC ('AAAA-MM-DDTHH:MM:SSZ'): PR_CREATION_TIME (bajada por
    POP, guardado de un enviado). Mover no lo cambia; un ítem sin la propiedad devuelve None."""
    try:
        return it.PropertyAccessor.GetProperty(_PR_CREATION_TIME).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _llegados_despues(carpeta, hasta_utc):
    """(n, {familia: n}) de los ítems que entraron a la carpeta DESPUÉS de `hasta_utc`. Recorre del más
    nuevo al más viejo y corta en el primero anterior: solo toca lo nuevo. Sirve para censar un store
    tal como estaba al copiarlo aunque Outlook ya haya bajado correo nuevo (corte exacto en UTC, sin
    depender del formato de fecha regional de un filtro)."""
    items = carpeta.Items
    items.Sort("[ReceivedTime]", True)
    n, por = 0, {}
    for it in items:
        t = _creado_utc(it)
        if t is None or t <= hasta_utc:
            break
        n += 1
        fam = _familia(getattr(it, "MessageClass", ""))
        por[fam] = por.get(fam, 0) + 1
    return n, por


def _por_clase(carpeta, total):
    """Conteo de una carpeta de correo por familia de MessageClass (DASL del lado del PST, sin abrir
    items). `otro` = el resto. Explica por que un exportador que solo toma correo (readpst -t e) deja
    afuera convocatorias o avisos: sin esto la conciliacion los veria como faltantes."""
    out = {}
    for nombre, patron in _CLASES.items():
        filtro = f"@SQL=\"http://schemas.microsoft.com/mapi/proptag/0x001A001F\" LIKE '{patron}'"
        out[nombre] = carpeta.Items.Restrict(filtro).Count
    out["otro"] = total - sum(out.values())
    return out


def arbol(cuenta=None, todas=False, clases=False, hasta=None, pst=None, casilla=None):
    """Censo COMPLETO de uno o de todos los stores: archivo de datos (ruta y bytes) y cada carpeta
    desde la raiz, sin limite de profundidad, con {ruta, n, tipo} (+ `clases` por familia de
    MessageClass en las carpetas de correo, si se pide). Es la foto que vuelve verificable un recambio
    de PC y la conciliacion del archivo de correo (cada item del PST termina guardado,
    duplicado o descartado por una regla con nombre). Solo lectura: no abre items. Con `pst` censa esa
    copia (ver `_stores_o_copia`) y la desmonta al final si la montó."""
    ns = _ns()
    stores, a_desmontar = _stores_o_copia(ns, cuenta, todas, pst, casilla)
    out = []
    try:
        for st, smtp in stores:
            try:
                archivo = st.FilePath or ""
            except Exception:
                archivo = ""
            filas = []

            def bajar(f, prefijo):
                for sub in f.Folders:
                    try:
                        ruta = f"{prefijo}/{sub.Name}" if prefijo else sub.Name
                        fila = {"ruta": ruta, "n": sub.Items.Count,
                                "tipo": _TIPOS_ITEM.get(sub.DefaultItemType, str(sub.DefaultItemType))}
                        if clases and fila["tipo"] == "correo":
                            fila["clases"] = _por_clase(sub, fila["n"])
                        if hasta and fila["tipo"] == "correo" and not _es_salida(sub):
                            nuevos, por = _llegados_despues(sub, hasta)
                            if nuevos:
                                fila["n"] -= nuevos
                                fila["llegados_despues"] = nuevos
                                for fam, k in por.items():
                                    if "clases" in fila:
                                        fila["clases"][fam] -= k
                        filas.append(fila)
                        bajar(sub, ruta)
                    except Exception as e:          # una carpeta rota no corta el censo: queda anotada
                        filas.append({"ruta": f"{prefijo}/?", "n": None, "tipo": f"error: {e}"})

            bajar(st.GetRootFolder(), "")
            out.append({"store": st.DisplayName, "smtp": smtp, "archivo": archivo,
                        "bytes": os.path.getsize(archivo) if archivo and os.path.isfile(archivo) else None,
                        "hasta_utc": hasta, "carpetas": filas})
    finally:
        if a_desmontar is not None:
            desmontar_pst(ns, a_desmontar)
    return out


_PR_INTERNET_MESSAGE_ID = "http://schemas.microsoft.com/mapi/proptag/0x1035001F"
_PR_SMTP_ADDRESS = "http://schemas.microsoft.com/mapi/proptag/0x39FE001F"
_PR_CLIENT_SUBMIT_TIME = "http://schemas.microsoft.com/mapi/proptag/0x00390040"   # UTC via PropertyAccessor
_PREFIJOS_ASUNTO = re.compile(r"^((re|rv|res|fw|fwd|reenv)\s*:\s*)+", re.I)


def asunto_sha1(asunto):
    """Huella del asunto normalizado (sin Re:/RV:/Fw:…, minúsculas, espacios colapsados). Es parte de la
    clave de respaldo del archivo de correo cuando falta el Message-ID (lo enviado por POP no lo guarda):
    la ingesta calcula la misma huella sobre el .eml. Cambiar la normalización rompe el cruce.
    Un asunto con un surrogate suelto (medido en un PST regenerado: Outlook devolvió
    5 asuntos que empiezan con media pareja UTF-16) se hashea con `surrogatepass` en vez de cortar las huellas
    del ítem; para todo texto válido la huella es la misma de siempre."""
    limpio = _PREFIJOS_ASUNTO.sub("", (asunto or "").strip())
    return hashlib.sha1(" ".join(limpio.lower().split()).encode("utf-8", "surrogatepass")).hexdigest()


_PALABRA = re.compile(r"\w+")
_URL = re.compile(r"<?\b(?:https?|ftp|mailto|file|cid):[^\s<>\"]*>?", re.I)


def huella_cuerpo(texto):
    """Huella del cuerpo sin contenido: {"palabras": n} (palabras \\w+ del texto plano, en minúsculas, sin las URL).
    La verificación del archivo de correo la toma de los dos lados -- `Body` de Outlook acá, el texto del .eml
    en el lado del archivo -- y marca desvío si uno está vacío y el otro no, o si los largos
    son muy distintos. Un conteo, no un hash: Outlook arma su `Body` de un HTML a su manera (le suma cada enlace
    como `<url>`: por eso las URL no cuentan)."""
    return {"palabras": len(_PALABRA.findall(_URL.sub(" ", texto or "").lower()))}


def _huella_cuerpo_item(it):
    try:
        return huella_cuerpo(it.Body or "")
    except Exception:
        return None                                                   # sin Body legible: el comparador lo dice


def _smtp_de(rec):
    """SMTP de un Recipient: en cuentas POP `Address` ya es el mail; si no, PR_SMTP_ADDRESS."""
    addr = rec.Address or ""
    if "@" not in addr:
        try:
            addr = rec.PropertyAccessor.GetProperty(_PR_SMTP_ADDRESS) or addr
        except Exception:
            pass
    return addr.lower()


def _fila_marca(it, ruta):
    try:
        mid = it.PropertyAccessor.GetProperty(_PR_INTERNET_MESSAGE_ID) or None
    except Exception:
        mid = None
    cco, para = [], []
    try:
        for r in it.Recipients:
            (cco if r.Type == 3 else para).append(_smtp_de(r))        # 3 = olBCC; 1/2 = To/CC
    except Exception:
        pass
    try:                     # UTC de verdad: SentOn llega en hora local rotulada como UTC por pywin32
        fecha = it.PropertyAccessor.GetProperty(_PR_CLIENT_SUBMIT_TIME).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        fecha = None
    try:
        n_adj = it.Attachments.Count
    except Exception:
        n_adj = None
    return {"carpeta": ruta, "message_id": mid, "sensitivity": int(getattr(it, "Sensitivity", 0) or 0),
            "cco": sorted(cco), "de": (getattr(it, "SenderEmailAddress", "") or "").lower(),
            "para": sorted(para), "fecha_utc": fecha,
            "asunto_sha1": asunto_sha1(getattr(it, "Subject", "")), "n_adjuntos": n_adj}


def marcas(cuenta=None, todas=False, hasta=None, pst=None, casilla=None, remitentes=None):
    """Lo que `readpst` no conserva en lo ENVIADO y el archivo de correo necesita para decidir quién lee:
    la marca Privado/Confidencial (`Sensitivity` > 0, en cualquier ítem) y el Cco (en lo que mandó el
    dueño de la casilla, esté en la carpeta que esté). Devuelve SOLO esos ítems, sin asunto ni cuerpo:
    {store, carpeta, message_id, sensitivity, cco, de, fecha}. Solo lectura (Restrict del lado del PST).
    Con `pst` lee esa copia (ver `_stores_o_copia`); `remitentes` suma otras direcciones del dueño cuyo
    Cco hay que buscar (un PST que archiva lo que mandó desde varias casillas)."""
    ns = _ns()
    stores, a_desmontar = _stores_o_copia(ns, cuenta, todas, pst, casilla)
    out = []
    try:
        for st, smtp in stores:
            vistos = set()
            del_dueno = [smtp] if smtp else []
            for r in remitentes or ():
                r = r.strip().lower()
                if r and r not in del_dueno:
                    del_dueno.append(r)

            def bajar(f, prefijo):
                for sub in f.Folders:
                    ruta = f"{prefijo}/{sub.Name}" if prefijo else sub.Name
                    try:
                        if sub.DefaultItemType == 0 and not _es_salida(sub):
                            filtros = ["[Sensitivity] > 0"]
                            filtros += [f"[SenderEmailAddress] = '{r}'" for r in del_dueno]
                            for filtro in filtros:
                                for it in sub.Items.Restrict(filtro):
                                    try:
                                        clave = it.EntryID
                                        if clave in vistos:
                                            continue
                                        if hasta and (_creado_utc(it) or "") > hasta:
                                            continue           # entró después de la copia: no es del lote
                                        fila = _fila_marca(it, ruta)
                                        if fila["sensitivity"] or fila["cco"]:
                                            vistos.add(clave)
                                            out.append({"store": st.DisplayName, **fila})
                                    except Exception:
                                        continue
                    except Exception as e:
                        out.append({"store": st.DisplayName, "carpeta": ruta, "error": str(e)})
                    bajar(sub, ruta)

            bajar(st.GetRootFolder(), "")
    finally:
        if a_desmontar is not None:
            desmontar_pst(ns, a_desmontar)
    return out


def arbol_diff(antes, despues):
    """Compara dos censos de `arbol` por (casilla o store, ruta): carpetas que faltan, que sobran o
    cuyo conteo cambio. Lista vacia = mismo arbol y mismos conteos."""
    def indice(censo):
        return {(s.get("smtp") or s.get("store"), c["ruta"]): c["n"]
                for s in censo for c in s["carpetas"]}
    a, d = indice(antes), indice(despues)
    difs = [f"falta   {k[0]} :: {k[1]} ({a[k]} items)" for k in sorted(a.keys() - d.keys())]
    difs += [f"sobra   {k[0]} :: {k[1]} ({d[k]} items)" for k in sorted(d.keys() - a.keys())]
    difs += [f"conteo  {k[0]} :: {k[1]}: {a[k]} -> {d[k]}"
             for k in sorted(a.keys() & d.keys()) if a[k] != d[k]]
    return difs


# ----------------------------- huellas de un PST (solo lectura) ----------------------------------------
# Sirven para contrastar un PST
# regenerado contra lo esperado. Nada de asunto ni cuerpo: huellas, direcciones, fechas y hashes.

_PR_MESSAGE_DELIVERY_TIME = "http://schemas.microsoft.com/mapi/proptag/0x0E060040"   # UTC via PropertyAccessor
_PR_MESSAGE_FLAGS = "http://schemas.microsoft.com/mapi/proptag/0x0E070003"
_PR_SENDER_SMTP_ADDRESS = "http://schemas.microsoft.com/mapi/proptag/0x5D01001F"
_PR_SENT_REPRESENTING_SMTP_ADDRESS = "http://schemas.microsoft.com/mapi/proptag/0x5D02001F"   # el From
_PR_SENT_REPRESENTING_EMAIL_ADDRESS = "http://schemas.microsoft.com/mapi/proptag/0x0065001F"
_MSGFLAG_UNSENT = 0x8
_OL_STORE_UNICODE = 2            # AddStoreEx: olStoreUnicode (3 es olStoreANSI: tope 2 GB)
_OL_BY_REFERENCE = 4             # Attachment.Type
_OL_EMBEDDED_ITEM = 5
_OL_DISCARD = 1                  # Item.Close(olDiscard)
_CARPETAS_POR_DEFECTO = (3, 4, 5, 6, 16, 23)    # eliminados, salida, enviados, entrada, borradores, no deseado
CARPETAS_POR_DEFECTO = _CARPETAS_POR_DEFECTO      # alias público (CONTRATO §7.1); el nombre con guion bajo queda


def outlook_pids():
    """PIDs de OUTLOOK.EXE, sin COM (tasklist)."""
    import csv
    import subprocess
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OUTLOOK.EXE", "/FO", "CSV", "/NH"],
                       capture_output=True, text=True, errors="replace")
    pids = []
    for fila in csv.reader(r.stdout.splitlines()):
        if len(fila) >= 2 and fila[0].strip().lower() == "outlook.exe":
            try:
                pids.append(int(fila[1]))
            except ValueError:
                pass
    return pids


def ns_sin_arrancar():
    """Namespace MAPI del Outlook QUE YA CORRE. Nunca deja que el COM lo arranque: con Outlook cerrado,
    `Dispatch` lo lanza y la llamada no vuelve (gotcha conocido). Con dos instancias, rehúsa."""
    pids = outlook_pids()
    if not pids:
        raise RuntimeError("Outlook no está abierto: abrilo antes (Start-Process outlook.exe) -- el COM nunca lo "
                           "arranca")
    if len(pids) > 1:
        raise RuntimeError(f"hay {len(pids)} procesos OUTLOOK.EXE: cerralos y abrí uno solo")
    import win32com.client as win32
    return win32.Dispatch("Outlook.Application").GetNamespace("MAPI")


def store_por_archivo(ns, ruta):
    """El Store montado cuyo FilePath es `ruta`, o None."""
    objetivo = os.path.normcase(os.path.abspath(ruta))
    for st in ns.Stores:
        try:
            fp = st.FilePath or ""
        except Exception:
            continue
        if fp and os.path.normcase(os.path.abspath(fp)) == objetivo:
            return st
    return None


def montar_pst(ns, ruta):
    """(store, montado_ahora): el PST ya montado, o lo monta con `AddStoreEx` (Unicode). OJO: una ruta que
    Outlook ya tuvo montada envenena `AddStoreEx` (gotcha): a un PST nuevo, nombre nuevo."""
    ruta = os.path.abspath(ruta)
    if not os.path.isfile(ruta):
        raise FileNotFoundError(f"no existe el PST {ruta}")
    st = store_por_archivo(ns, ruta)
    if st is not None:
        return st, False
    ns.AddStoreEx(ruta, _OL_STORE_UNICODE)
    st = store_por_archivo(ns, ruta)
    if st is None:
        raise RuntimeError(f"AddStoreEx no dejó montado {ruta}")
    return st, True


def desmontar_pst(ns, store):
    """`RemoveStore`. Outlook NO libera el lock del .pst hasta cerrarse (gotcha): hashear/copiar después."""
    ns.RemoveStore(store.GetRootFolder())


def _normalizar_mid(valor):
    """Misma normalización que la del lado del archivo de correo: sin espacios, en <...>."""
    v = re.sub(r"\s+", "", str(valor or "")).strip()
    if not v:
        return None
    if not (v.startswith("<") and v.endswith(">")):
        v = "<" + v.strip("<>") + ">"
    return v if v != "<>" else None


def _utc_prop(it, tag):
    try:
        return it.PropertyAccessor.GetProperty(tag).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _remitente_smtp(it):
    try:
        if (getattr(it, "SenderEmailType", "") or "").upper() == "EX":
            v = it.PropertyAccessor.GetProperty(_PR_SENDER_SMTP_ADDRESS)
            if v:
                return v.lower()
    except Exception:
        pass
    try:
        return (it.SenderEmailAddress or "").lower()
    except Exception:
        return ""


def _remitente_from(it):
    """El From del mensaje (PR_SENT_REPRESENTING_*). `SenderEmailAddress` es el header Sender cuando viene uno
    distinto (Google Calendar, Mailgun: medido en 10 mails) y la huella tiene que comparar contra
    el From. Sin la propiedad (o sin '@', una dirección EX), cae al Sender como antes."""
    for tag in (_PR_SENT_REPRESENTING_SMTP_ADDRESS, _PR_SENT_REPRESENTING_EMAIL_ADDRESS):
        try:
            v = it.PropertyAccessor.GetProperty(tag)
        except Exception:
            v = None
        if v and "@" in str(v):
            return str(v).lower()
    return _remitente_smtp(it)


def _sha_archivo(ruta):
    h = hashlib.sha256()
    n = 0
    with open(ruta, "rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
            n += len(bloque)
    return n, h.hexdigest()


def _adjuntos_huella(it, ns, tmp, contador, nivel=0):
    """[{nombre, bytes, sha256, tipo, nivel, embebido?, error?}]: cada adjunto por `SaveAsFile` a `tmp` (se
    borra enseguida). Un mensaje adjunto (olEmbeddeditem) se abre de su .msg con `OpenSharedItem` (que sí
    anda con .msg) y sus adjuntos van a continuación con `nivel` + 1: es como los lista el .eml."""
    out = []
    try:
        adjs = it.Attachments
        n = adjs.Count
    except Exception:
        return out
    for i in range(1, n + 1):
        a = adjs.Item(i)
        tipo = int(getattr(a, "Type", 0) or 0)
        try:
            nombre = a.FileName or ""
        except Exception:
            nombre = getattr(a, "DisplayName", "") or ""
        fila = {"nombre": nombre, "tipo": tipo, "nivel": nivel, "bytes": None, "sha256": None}
        internos = []
        if tipo == _OL_BY_REFERENCE:
            fila["error"] = "adjunto por referencia (no hay bytes)"
        else:
            contador[0] += 1
            ruta = os.path.join(tmp, f"{contador[0]}.{'msg' if tipo == _OL_EMBEDDED_ITEM else 'bin'}")
            try:
                a.SaveAsFile(ruta)
                fila["bytes"], fila["sha256"] = _sha_archivo(ruta)
            except Exception as e:
                fila["error"] = f"SaveAsFile: {type(e).__name__}"
            if tipo == _OL_EMBEDDED_ITEM:
                fila["embebido"] = True
                if nivel < 2 and os.path.isfile(ruta):
                    try:
                        interno = ns.OpenSharedItem(ruta)
                        try:
                            fila["cuerpo"] = _huella_cuerpo_item(interno)
                            internos = _adjuntos_huella(interno, ns, tmp, contador, nivel + 1)
                        finally:
                            interno.Close(_OL_DISCARD)
                    except Exception as e:
                        fila["error_interno"] = f"OpenSharedItem: {type(e).__name__}"
            try:
                os.remove(ruta)
            except OSError:
                pass
        out.append(fila)
        out.extend(internos)
    return out


def _huella_item(it, niveles, ns, tmp, contador):
    try:
        mid = _normalizar_mid(it.PropertyAccessor.GetProperty(_PR_INTERNET_MESSAGE_ID))
    except Exception:
        mid = None
    para = []
    try:
        for r in it.Recipients:
            if r.Type in (1, 2):                                      # olTo / olCC (el Cco no viaja)
                para.append(_smtp_de(r))
    except Exception:
        pass
    try:
        flags = int(it.PropertyAccessor.GetProperty(_PR_MESSAGE_FLAGS) or 0)
    except Exception:
        flags = 0
    try:
        sent = bool(it.Sent)
    except Exception:
        sent = None                                                   # p. ej. un ReportItem no tiene Sent
    try:
        leido = not bool(it.UnRead)
    except Exception:
        leido = None
    try:
        n_adj = it.Attachments.Count
    except Exception:
        n_adj = None
    return {"carpeta": list(niveles), "message_id": mid,
            "fecha_utc": _utc_prop(it, _PR_CLIENT_SUBMIT_TIME), "entrega_utc": _utc_prop(it, _PR_MESSAGE_DELIVERY_TIME),
            "de": _remitente_from(it), "sender": _remitente_smtp(it), "para": sorted(para), "asunto_sha1": asunto_sha1(getattr(it, "Subject", "")),
            "clase": getattr(it, "MessageClass", "") or "", "sent": sent, "unsent": bool(flags & _MSGFLAG_UNSENT),
            "leido": leido, "sensitivity": int(getattr(it, "Sensitivity", 0) or 0), "n_adjuntos": n_adj,
            "cuerpo": _huella_cuerpo_item(it), "adjuntos": _adjuntos_huella(it, ns, tmp, contador)}


def huellas(pst=None, store=None, raiz=None, ns=None, progreso=None):
    """Huella de CADA ítem de un store (por ruta de PST o por nombre visible), recorriendo todo el árbol desde la
    raíz (o desde `raiz`: lista de nombres de carpeta, un nivel por elemento). Solo lectura: no marca leído ni
    mueve; los adjuntos se hashean desde una copia temporal que se borra. Si el PST no estaba montado lo monta
    y al final lo desmonta (el lock del archivo sigue hasta cerrar Outlook).

    {"store", "archivo", "montado_por_huellas", "raiz", "carpetas": [{"niveles", "ruta", "n", "tipo",
     "por_defecto"}], "items": [{"carpeta" (niveles), "message_id", "fecha_utc" (PR_CLIENT_SUBMIT_TIME),
     "entrega_utc" (PR_MESSAGE_DELIVERY_TIME), "de" (el From), "sender" (SenderEmailAddress), "para" (To+Cc), "asunto_sha1", "clase", "sent",
     "unsent", "leido", "sensitivity", "n_adjuntos", "cuerpo": {"palabras"} | None (`huella_cuerpo` del Body),
     "adjuntos": [{"nombre", "bytes", "sha256", "tipo", "nivel", "embebido"?, "cuerpo"? (el del mensaje
     adjunto)}]}], "errores": [...]}"""
    import shutil
    import tempfile
    if bool(pst) == bool(store):
        raise ValueError("huellas: pasá el PST (ruta) o el store (nombre), uno solo")
    ns = ns or ns_sin_arrancar()
    if pst:
        st, montado = montar_pst(ns, pst)
    else:
        st, montado = _store_de_cuenta(ns, store), False
    nombre_store, archivo = st.DisplayName, getattr(st, "FilePath", "") or ""   # antes de desmontar
    tmp = tempfile.mkdtemp(prefix="huellas_")
    carpetas_out, items_out, errores = [], [], []
    contador = [0]
    try:
        por_defecto = set()
        for k in _CARPETAS_POR_DEFECTO:
            try:
                por_defecto.add(st.GetDefaultFolder(k).EntryID)
            except Exception:
                pass
        base = st.GetRootFolder()
        for nombre in raiz or ():
            base = next((f for f in base.Folders if f.Name == nombre), None)
            if base is None:
                raise ValueError(f"no existe la carpeta {nombre!r} bajo la raíz pedida")

        def bajar(f, niveles):
            for sub in f.Folders:
                niv = niveles + [sub.Name]
                try:
                    items = sub.Items
                    n = items.Count
                    carpetas_out.append({"niveles": niv, "ruta": "/".join(niv), "n": n,
                                         "tipo": _TIPOS_ITEM.get(sub.DefaultItemType, str(sub.DefaultItemType)),
                                         "por_defecto": sub.EntryID in por_defecto})
                    if n and _es_salida(sub):   # leerlos les quita la marca de envio
                        errores.append({"carpeta": niv, "error": f"Bandeja de salida: {n} items sin leer a proposito"})
                        n = 0
                    for i in range(1, n + 1):
                        try:
                            items_out.append(_huella_item(items.Item(i), niv, ns, tmp, contador))
                        except Exception as e:
                            errores.append({"carpeta": niv, "indice": i, "error": f"{type(e).__name__}: {e}"[:200]})
                        if progreso and len(items_out) % 250 == 0:
                            progreso(len(items_out))
                except Exception as e:
                    errores.append({"carpeta": niv, "error": f"{type(e).__name__}: {e}"[:200]})
                bajar(sub, niv)

        bajar(base, [])
    finally:
        if montado:
            try:
                desmontar_pst(ns, st)
            except Exception as e:
                errores.append({"carpeta": None, "error": f"RemoveStore: {type(e).__name__}"})
        shutil.rmtree(tmp, ignore_errors=True)
    return {"store": nombre_store, "archivo": archivo, "montado_por_huellas": montado,
            "raiz": list(raiz or []), "carpetas": carpetas_out, "items": items_out, "errores": errores}


def _carpeta(ns, nombre, cuenta=None):
    """Resuelve una carpeta por alias ('inbox', 'enviados', ...) o por ruta tipo
    'Bandeja de entrada/Proveedores' (subcarpetas separadas por '/'). Default: inbox.
    `cuenta` = SmtpAddress de la casilla (None = store default); las carpetas estandar se
    resuelven DENTRO de ese store con `Store.GetDefaultFolder`, asi anda en cualquier idioma.

    Una carpeta puede llevar '/' EN el nombre (caso real: 'Soporte / IT') y el split de la
    ruta la parte en dos tramos -> el descenso es GREEDY: en cada nivel prueba primero la
    union mas larga de tramos como nombre literal y recien despues el tramo suelto. Evita
    crear carpetas con '/' igual: es ambiguedad gratuita."""
    store = _store_de_cuenta(ns, cuenta)
    def default_folder(const):
        return store.GetDefaultFolder(const) if store is not None else ns.GetDefaultFolder(const)
    if not nombre:
        return default_folder(6)
    clave = nombre.strip().lower()
    if clave in _DEFAULT_FOLDERS:
        return default_folder(_DEFAULT_FOLDERS[clave])
    # ruta explicita: arranca en inbox salvo que el primer tramo sea un alias conocido
    tramos = [t for t in nombre.replace("\\", "/").split("/") if t.strip()]
    if tramos and tramos[0].strip().lower() in _DEFAULT_FOLDERS:
        carpeta = default_folder(_DEFAULT_FOLDERS[tramos[0].strip().lower()])
        tramos = tramos[1:]
    else:
        carpeta = default_folder(6)
    # El primer tramo puede ser el NOMBRE LOCALIZADO de la carpeta raiz ('Bandeja de entrada/01
    # Clientes/Empresa'): es la ruta que uno copia de Outlook, pero el alias del dict es 'bandeja', no
    # 'bandeja de entrada' -> caia al default (inbox) y despues buscaba 'Bandeja de entrada' DENTRO
    # del inbox, que no existe. Si el tramo es el nombre de la carpeta en la que ya estamos, se
    # consume. (19 mails no se archivaron por esto, todos con el mismo error opaco de COM.)
    try:
        if tramos and tramos[0].strip().lower() == (carpeta.Name or "").strip().lower():
            tramos = tramos[1:]
    except Exception:
        pass
    i = 0
    while i < len(tramos):
        for j in range(len(tramos), i, -1):   # greedy: del join mas largo al tramo suelto
            try:
                carpeta = carpeta.Folders["/".join(tramos[i:j])]
                break
            except Exception:
                if j == i + 1:   # ni el tramo suelto existe -> falla ruidoso, como siempre
                    raise
        i = j
    return carpeta


# --- Resolución de casilla por ROL (agnóstico: SIN cablear la dirección de nadie). Tipo y
#     prioridad de cada casilla los decide la política de la casa (`politicas.casilla`,
#     `politicas.prioridad`); ese orden es el de lectura por defecto cuando no se indica casilla. ---


def cuentas():
    """Las casillas del perfil que corre, YA ORDENADAS por la prioridad de lectura por defecto.
    Agnóstico: tipo y prioridad los decide la política (`politicas.casilla`, `politicas.prioridad`)
    y el store default rompe empates. Cada item: {smtp, store, tipo, pais}. Sirve para elegir `--cuenta`."""
    ns = _ns()
    try:
        default_id = ns.DefaultStore.StoreID
    except Exception:
        default_id = None
    out = []
    for acc in ns.Accounts:
        smtp = getattr(acc, "SmtpAddress", "") or ""
        try:
            st = acc.DeliveryStore
            store, es_def = st.DisplayName, (default_id is not None and st.StoreID == default_id)
        except Exception:
            store, es_def = "?", False
        tipo, pais = politicas.casilla(smtp)
        out.append({"smtp": smtp, "store": store, "tipo": tipo, "pais": pais, "_def": es_def})
    out.sort(key=lambda f: (politicas.prioridad(f["tipo"], f["pais"]),
                            0 if f["_def"] else 1, f["smtp"]))
    for f in out:
        f.pop("_def", None)
    return out


def gal(nombre, n=10):
    """Resuelve el EMAIL de una persona contra la LIBRETA de Outlook (GAL + Contactos). Devuelve
    [{nombre, email, libreta}].

    La casa del mail de una persona es la libreta, no un documento aparte. Y el patrón
    `nombre.apellido@` NO se puede deducir -> "Juan Carlos Pérez" puede ser `juan.perez@`, no
    `juancarlos.perez@`. Un mail deducido manda la invitación (o el mail) al vacío, sin avisar:
    buscalo acá ANTES de escribirlo (y rompé fuerte si te pasan un nombre suelto).

    `nombre` = uno o más términos: matchea la entrada que los contiene TODOS (case-insensitive,
    en cualquier orden), así "perez" y "juan perez" pegan igual."""
    ns = _ns()
    terminos = [t.lower() for t in (nombre or "").split() if t]
    if not terminos:
        raise ValueError("gal(): pasá al menos un término de búsqueda (nombre o apellido).")
    out = []
    for al in ns.AddressLists:
        try:
            entradas = al.AddressEntries
        except Exception:
            continue                      # libreta no legible (LDAP caído, etc.) -> seguí con la próxima
        for e in entradas:
            nm = getattr(e, "Name", "") or ""
            low = nm.lower()
            if all(t in low for t in terminos):
                out.append({"nombre": nm, "email": _smtp_de_entrada(e), "libreta": al.Name})
                if len(out) >= n:
                    return out
    return out


def _smtp_de_entrada(entry):
    """SMTP real de un AddressEntry. Un usuario de Exchange trae el DN X.500 en `.Address` (no sirve
    para mandar) -> hay que pedirle el PrimarySmtpAddress; un Contacto local, el Email1Address."""
    for saca in (lambda: entry.GetExchangeUser().PrimarySmtpAddress,
                 lambda: entry.GetContact().Email1Address):
        try:
            v = saca()
            if v:
                return v
        except Exception:
            pass
    return getattr(entry, "Address", "") or ""


FLAG_MARCADO = 2   # olFlagMarked: la bandera roja "para hoy" con la que el usuario deja la cola del agente


def _meta(it):
    """Metadatos de un MailItem -> dict liviano (sin cuerpo)."""
    try:
        rt = it.ReceivedTime.strftime("%Y-%m-%d %H:%M")
    except Exception:
        rt = "?"
    try:
        de = it.SenderName or ""
    except Exception:
        de = ""
    return {
        "fecha": rt,
        "no_leido": bool(getattr(it, "UnRead", False)),
        "flagueado": int(getattr(it, "FlagStatus", 0) or 0) == FLAG_MARCADO,
        "de": de,
        "asunto": it.Subject or "",
        "adjuntos": int(it.Attachments.Count) if it.Attachments else 0,
        "entry_id": it.EntryID,
    }


def _es_mail(it):
    try:
        return it.Class == _OL_MAIL
    except Exception:
        return False


def _ordenar_desc(items):
    """Mas nuevos primero (in-place sobre la coleccion Items)."""
    try:
        items.Sort("[ReceivedTime]", True)
    except Exception:
        pass
    return items


def en_todas(fn, n=50, **kw):
    """Corre `fn` (listar/buscar) en TODAS las casillas del perfil y devuelve los resultados
    juntos, mas nuevos primero, con la casilla de origen en cada fila (`m['casilla']`).

    Existe porque el default de una sola casilla te miente por omision: ver `--todas` en el
    docstring del modulo. Una carpeta que no existe en una casilla NO es un error (las de area
    -p.ej. una carpeta de un area- viven en una sola): se saltea y se deja constancia en
    `m['_avisos']` de la primera fila / stderr en la CLI, para que la omision quede a la vista
    y no parezca cobertura completa."""
    out, avisos = [], []
    for c in cuentas():
        try:
            for m in fn(n=n, cuenta=c["smtp"], **kw):
                m["casilla"] = c["smtp"]
                out.append(m)
        except Exception as e:
            # El com_error de "no existe esa carpeta" es opaco y con el codepage roto: se
            # traduce, porque un aviso ilegible es casi lo mismo que no avisar.
            motivo = ("no tiene la carpeta pedida" if e.__class__.__name__ == "com_error"
                      else f"{e.__class__.__name__}: {str(e)[:60]}")
            avisos.append(f"{c['smtp']} ({motivo})")
    out.sort(key=lambda m: m.get("fecha", ""), reverse=True)
    out = out[:n]
    if avisos:
        if not out:
            out = [{"_avisos": avisos}]
        else:
            out[0]["_avisos"] = avisos
    return out


_REFRESCO = {"ultimo": 0.0}
_REFRESCO_MIN_SEG = 120   # una busqueda en loop no dispara un Enviar y recibir por iteracion


def actualizar_correo(timeout=60, forzar=False):
    """«Enviar y recibir todas las carpetas» (F9): baja ya lo que el ciclo automatico de
    Outlook traeria recien en su proxima vuelta (las casillas son POP3: hasta ~15 min de atraso
    contra el celular). Espera el fin real de la sincronizacion (evento SyncEnd de cada grupo),
    con `timeout` de techo. Devuelve {'corrio', 'segundos', 'errores'}.

    Tambien despacha lo que ya esta en la Bandeja de salida, pero eso lo haria igual el ciclo
    automatico: no es una decision nueva. Los diferidos («No entregar antes de») esperan su hora.
    No se lee la Bandeja de salida para «chequearla»: tocar un item ahi por COM le quita la
    marca de envio (ver `_es_salida`).

    Sin `forzar`, no corre si ya corrio hace menos de `_REFRESCO_MIN_SEG` en este proceso."""
    import time
    if not forzar and time.time() - _REFRESCO["ultimo"] < _REFRESCO_MIN_SEG:
        return {"corrio": False, "segundos": 0, "errores": []}
    import pythoncom
    import win32com.client as win32
    ns = _ns()
    pendientes, errores = set(), []

    def evento(i):
        class Ev:
            def OnSyncEnd(self):
                pendientes.discard(i)

            def OnOnError(self, code, desc):
                errores.append(str(desc)[:120])
        return Ev

    t0 = time.time()
    grupos = []
    try:
        for i in range(1, ns.SyncObjects.Count + 1):
            so = win32.DispatchWithEvents(ns.SyncObjects.Item(i), evento(i))
            pendientes.add(i)
            grupos.append(so)
            so.Start()
        while pendientes and time.time() - t0 < timeout:
            pythoncom.PumpWaitingMessages()
            time.sleep(0.2)
        if pendientes:
            errores.append(f"la sincronizacion no termino en {timeout}s")
    except Exception as e:   # sin eventos: el F9 a secas y una espera fija
        errores.append(f"sin eventos de sync ({e.__class__.__name__}): espera fija")
        ns.SendAndReceive(False)
        time.sleep(min(15, timeout))
    _REFRESCO["ultimo"] = time.time()
    return {"corrio": True, "segundos": round(time.time() - t0, 1), "errores": errores}


def _es_salida(folder):
    """True si `folder` es la Bandeja de salida de su casilla. Ahi NO se leen items por COM:
    leer un mail en cola (aunque sea solo una propiedad) le quita la marca de envio y queda
    sin salir, tambien el diferido (medido con un mail a la propia casilla)."""
    try:
        return folder.EntryID == folder.Store.GetDefaultFolder(4).EntryID
    except Exception:
        return False


def _sin_filas(out):
    return not any(m.get("entry_id") for m in out)


def _con_refresco(fn, actualizar, cubre_hoy, **kw):
    """Corre la busqueda; `actualizar=True` refresca antes, `None` (auto) refresca y repite
    una vez si vino vacia y el rango llega a hoy. `False` nunca refresca."""
    if actualizar:
        actualizar_correo()
    out = fn(**kw)
    if actualizar is None and cubre_hoy and _sin_filas(out):
        r = actualizar_correo()
        if r["corrio"]:
            out = fn(**kw)
            nota = f"actualice el correo (Enviar y recibir, {r['segundos']}s) y repeti la busqueda"
            if r["errores"]:
                nota += ": " + "; ".join(r["errores"])
            if out and out[0].get("_avisos") is not None:
                out[0]["_avisos"].append(nota)
            elif out:
                out[0]["_avisos"] = [nota]
            else:
                out = [{"_avisos": [nota]}]
    return out


def listar(carpeta="inbox", n=20, no_leidos=False, cuenta=None, todas=False, actualizar=False):
    """Devuelve hasta `n` mails (mas nuevos primero) de la carpeta, como lista de dicts.
    no_leidos=True filtra solo los no leidos. `cuenta` = SmtpAddress de la casilla
    (None = store default; ver `cuentas()` para las disponibles). `todas=True` barre
    TODAS las casillas del perfil (ver `en_todas`) -- usalo cuando no sepas donde esta el mail.
    `actualizar=True` hace un Enviar y recibir antes (ver `actualizar_correo`): usalo cuando
    esperas un mail recien llegado; listar no sabe que buscas, asi que no refresca solo."""
    if actualizar:
        actualizar_correo()
    return _listar(carpeta=carpeta, n=n, no_leidos=no_leidos, cuenta=cuenta, todas=todas)


def _listar(carpeta="inbox", n=20, no_leidos=False, cuenta=None, todas=False):
    if todas:
        return en_todas(_listar, carpeta=carpeta, n=n, no_leidos=no_leidos)
    folder = _carpeta(_ns(), carpeta, cuenta)
    if _es_salida(folder):
        raise ValueError("la Bandeja de salida no se lee por COM: leer un mail en cola lo deja sin salir")
    items = _ordenar_desc(folder.Items)
    out = []
    for it in items:
        if not _es_mail(it):
            continue
        if no_leidos and not getattr(it, "UnRead", False):
            continue
        out.append(_meta(it))
        if len(out) >= n:
            break
    return out


def _dasl(de=None, asunto=None, desde=None, hasta=None, no_leidos=None, con_adjuntos=None):
    """Arma un filtro DASL (@SQL) combinando condiciones con AND. LIKE para 'contiene'
    (universal, no exige indice de contenido). Devuelve None si no hay condiciones.

    OJO: la BANDERA no entra aca. `Items.Restrict` NO filtra por FlagStatus en este store: ni
    `[FlagStatus] = 2` ni el proptag DASL `0x10900003` -- devuelven 0 SIN tirar excepcion (o sea,
    el fallback por except tampoco te salva: te comes un falso "no hay flagueados"). El unico
    camino confiable es escanear y mirar `it.FlagStatus` a mano -> lo hace `buscar()`."""
    P = {
        "subject": "urn:schemas:httpmail:subject",
        "fromname": "urn:schemas:httpmail:fromname",
        "fromemail": "urn:schemas:httpmail:fromemail",
        "received": "urn:schemas:httpmail:datereceived",
        "read": "urn:schemas:httpmail:read",
        "hasattach": "urn:schemas:httpmail:hasattachment",
    }
    cond = []
    if de:
        s = de.replace("'", "''")
        cond.append(f"(\"{P['fromname']}\" LIKE '%{s}%' OR \"{P['fromemail']}\" LIKE '%{s}%')")
    if asunto:
        s = asunto.replace("'", "''")
        cond.append(f"\"{P['subject']}\" LIKE '%{s}%'")
    if desde:
        cond.append(f"\"{P['received']}\" >= '{desde} 00:00'")
    if hasta:
        cond.append(f"\"{P['received']}\" <= '{hasta} 23:59'")
    if no_leidos:
        cond.append(f"\"{P['read']}\" = 0")
    if con_adjuntos:
        cond.append(f"\"{P['hasattach']}\" = 1")
    if not cond:
        return None
    return "@SQL=" + " AND ".join(cond)


def _coincide_busqueda(it, m, de=None, asunto=None, desde=None, hasta=None,
                       no_leidos=None, con_adjuntos=None):
    """Reaplica las condiciones también si el store rechaza Restrict."""
    if de:
        remitente = m.get("de", "") + " " + (getattr(it, "SenderEmailAddress", "") or "")
        if de.casefold() not in remitente.casefold():
            return False
    if asunto and asunto.casefold() not in m.get("asunto", "").casefold():
        return False
    fecha = m.get("fecha", "")[:10]
    if (desde or hasta) and (len(fecha) != 10 or fecha[4:5] != "-"):
        return False
    if desde and fecha < desde:
        return False
    if hasta and fecha > hasta:
        return False
    if no_leidos and not m.get("no_leido"):
        return False
    if con_adjuntos and not m.get("adjuntos"):
        return False
    return True


def _filtrar(folder, filtro, flagueados, n, ruta="", criterios=None):
    """Aplica el filtro a UNA carpeta y devuelve hasta `n` metas (mas nuevas primero)."""
    if _es_salida(folder):
        raise ValueError("la Bandeja de salida no se lee por COM: leer un mail en cola lo deja sin salir")
    items = folder.Items
    sel = items
    if filtro:
        try:
            sel = items.Restrict(filtro)
        except Exception:
            sel = items  # fallback: filtra a mano abajo
    _ordenar_desc(sel)
    out = []
    for it in sel:
        if not _es_mail(it):
            continue
        m = _meta(it)
        if criterios and not _coincide_busqueda(it, m, **criterios):
            continue
        if flagueados and not m["flagueado"]:
            continue
        if ruta:
            m["carpeta"] = ruta
        out.append(m)
        if len(out) >= n:
            break
    return out


def buscar(de=None, asunto=None, desde=None, hasta=None, no_leidos=None,
           con_adjuntos=None, flagueados=None, carpeta="inbox", n=50, cuenta=None,
           todas=False, recursivo=False, actualizar=None):
    """Busca server-side (Items.Restrict, rapido) en la carpeta. `de`/`asunto` = 'contiene';
    `desde`/`hasta` = fechas AAAA-MM-DD; `no_leidos`/`con_adjuntos` = flags. Devuelve dicts
    (mas nuevos primero). Si Restrict falla (store raro), cae a un scan manual.
    `cuenta` = SmtpAddress de la casilla (None = store default; ver `cuentas()`).
    **`todas=True` barre TODAS las casillas** y marca el origen en `m['casilla']` (ver
    `en_todas`): es el modo correcto cuando la pregunta es *"existe este mail?"* y no
    *"que hay en esta casilla?"*.

    `flagueados=True` = la COLA DEL AGENTE: la bandera roja con que el usuario marca "esto es para hoy".
    Se procesa y se cierra con `desmarcar()` + `mover()` (ver el docstring de `desmarcar`).
    Este filtro NO va por Restrict (no funciona con FlagStatus -- ver `_dasl`): se escanea la
    carpeta y se mira `it.FlagStatus`. Por eso combinalo con la carpeta acotada (default: inbox,
    que es donde vive la cola), no lo tires contra un archivo historico de 10k mails.

    **`recursivo=True` baja a las SUBCARPETAS** de la carpeta base y marca en `m['carpeta']` la
    ruta donde aparecio cada mail. El default mira SOLO la carpeta pedida -> un mail ya archivado
    en su carpeta de entidad ('01 Clientes/Empresa') no sale en el inbox y el "0
    mails" MIENTE igual que el de la casilla equivocada (caso: un mail 'Presupuesto ...' existia, pero
    archivado). Combinalo con `todas=True` para barrer todas las casillas enteras.

    **Correo atrasado contra el celular:** las casillas son POP3 y Outlook las baja cada ~15 min.
    Con `actualizar=None` (default) una busqueda VACIA cuyo rango llega a hoy (`hasta` vacio o
    >= hoy) hace un Enviar y recibir (`actualizar_correo`) y se repite una vez; queda dicho en
    `_avisos`. `True` refresca antes de buscar; `False` nunca (p. ej. un barrido historico)."""
    import datetime
    cubre_hoy = not hasta or str(hasta)[:10] >= datetime.date.today().isoformat()
    if str(carpeta).lower() in ("borradores", "drafts"):
        cubre_hoy = False   # los borradores son locales: refrescar no trae ninguno
    return _con_refresco(_buscar, actualizar, cubre_hoy, de=de, asunto=asunto, desde=desde,
                         hasta=hasta, no_leidos=no_leidos, con_adjuntos=con_adjuntos,
                         flagueados=flagueados, carpeta=carpeta, n=n, cuenta=cuenta,
                         todas=todas, recursivo=recursivo)


def _buscar(de=None, asunto=None, desde=None, hasta=None, no_leidos=None,
            con_adjuntos=None, flagueados=None, carpeta="inbox", n=50, cuenta=None,
            todas=False, recursivo=False):
    if todas:
        return en_todas(_buscar, de=de, asunto=asunto, desde=desde, hasta=hasta,
                        no_leidos=no_leidos, con_adjuntos=con_adjuntos,
                        flagueados=flagueados, carpeta=carpeta, n=n, recursivo=recursivo)
    base = _carpeta(_ns(), carpeta, cuenta)
    filtro = _dasl(de, asunto, desde, hasta, no_leidos, con_adjuntos)
    criterios = dict(de=de, asunto=asunto, desde=desde, hasta=hasta,
                     no_leidos=no_leidos, con_adjuntos=con_adjuntos)
    if not recursivo:
        return _filtrar(base, filtro, flagueados, n, criterios=criterios)

    out = list(_filtrar(base, filtro, flagueados, n, ruta=base.Name or "", criterios=criterios))

    def bajar(f, prefijo):
        for sub in f.Folders:
            try:
                ruta = f"{prefijo}/{sub.Name}" if prefijo else (sub.Name or "?")
                out.extend(_filtrar(sub, filtro, flagueados, n, ruta=ruta, criterios=criterios))
                bajar(sub, ruta)
            except Exception:
                continue  # carpeta ilegible: se saltea, no aborta el barrido

    bajar(base, base.Name or "")
    out.sort(key=lambda m: m.get("fecha", ""), reverse=True)
    return out[:n]


def _por_id(entry_id, cuenta=None):
    """Resuelve un EntryID también cuando pertenece a un almacén secundario."""
    ns = _ns()
    if cuenta:
        store = _store_de_cuenta(ns, cuenta)
        return ns.GetItemFromID(entry_id, store.StoreID)
    ultima = None
    for store in ns.Stores:
        try:
            return ns.GetItemFromID(entry_id, store.StoreID)
        except Exception as e:
            ultima = e
    if ultima is not None:
        raise ultima
    return ns.GetItemFromID(entry_id)


def leer(entry_id, cuerpo=True, limite=None):
    """Abre un mail por EntryID y devuelve dict con headers + (opcional) cuerpo en texto
    plano. `limite` recorta el cuerpo a N chars (None = entero)."""
    it = _por_id(entry_id)
    d = _meta(it)
    try:
        d["para"] = it.To or ""
        d["cc"] = it.CC or ""
        d["remitente_email"] = it.SenderEmailAddress or ""
    except Exception:
        pass
    try:   # `To` trae solo el nombre visible; la direccion real dice a quien se mando de verdad
        d["para_emails"] = [_smtp_de(r) for r in it.Recipients if r.Type == 1]
        d["cc_emails"] = [_smtp_de(r) for r in it.Recipients if r.Type == 2]
    except Exception:
        d["para_emails"], d["cc_emails"] = [], []
    d["adjuntos_nombres"] = [a.FileName for a in it.Attachments] if it.Attachments else []
    if cuerpo:
        body = it.Body or ""
        d["cuerpo"] = body[:limite] if limite else body
        d["truncado"] = bool(limite and len(body) > limite)
    return d


def tablas(entry_id, min_filas=2):
    """Extrae las TABLAS del cuerpo HTML del mail como filas de celdas (texto).

    Por que existe: `leer` devuelve `it.Body`, el texto plano que arma Outlook, y ahi una tabla
    HTML queda APLASTADA -- cada celda en su propia linea, sin filas ni columnas. Cuando el dato
    que se necesita ES la tabla (una planilla de direcciones IP, una lista de precios, un
    cronograma), el texto plano es inservible y el dato parece no estar. Paso con las IPs de
    una planta: la planilla de equipos y señales venia en el cuerpo, no
    como adjunto. Devuelve [[celda, ...], ...] por tabla, salteando las de menos de `min_filas`
    filas (el HTML de una firma corporativa son tablas de layout, no datos). Solo stdlib."""
    from html.parser import HTMLParser
    from html import unescape

    class _T(HTMLParser):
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
                txt = " ".join("".join(self.celda).split())
                self.fila.append(txt)
                self.en_celda = False
            elif tag == "tr" and self.fila is not None and self.pila:
                if any(c for c in self.fila):
                    self.pila[-1].append(self.fila)
                self.fila = None
            elif tag == "table" and self.pila:
                t = self.pila.pop()
                # una tabla anidada va a la de afuera igual: se devuelven todas por separado
                self.tablas.append(t)

        def handle_data(self, data):
            if self.en_celda:
                self.celda.append(data)

    it = _por_id(entry_id)
    p = _T()
    p.feed(unescape(it.HTMLBody or ""))
    return [t for t in p.tablas if len(t) >= min_filas]


def mover(entry_id, carpeta, cuenta=None):
    """Archiva un mail (por EntryID) en otra carpeta del perfil. `carpeta` = alias ('inbox',
    'enviados', ...) o ruta tipo 'Bandeja de entrada/Proveedor' (subcarpetas por '/'); `cuenta` =
    SmtpAddress de la casilla destino (None = store default). Devuelve {asunto, carpeta, entry_id}
    (el EntryID cambia si el move cruza de store). Uso habitual: al TERMINAR de procesar el mail
    de un proveedor (ej. su respuesta con un precio), se mueve a la carpeta de ese proveedor
    -> cierra el hilo y deja la bandeja limpia. Falla ruidoso si la carpeta destino no existe."""
    ns = _ns()
    it = _por_id(entry_id)           # el origen puede estar en una casilla secundaria (una casilla general)
    asunto = it.Subject or ""
    destino = _carpeta(ns, carpeta, cuenta)
    try:
        movido = it.Move(destino)
    except Exception as e:
        # Un BORRADOR creado con Reply() es un "elemento de correo de respuesta en linea" y Outlook
        # rehusa Move() sobre el (COM 0x80004005, "No se puede usar este metodo con un elemento de
        # correo de respuesta en linea"). Para descartarlo, Delete() si funciona y lo manda a
        # Elementos eliminados: si el destino ES esa carpeta, se usa ese camino. Caso testigo:
        # borradores de respuesta a un proveedor. La papelera se compara contra la del store
        # del PROPIO item y contra la del default: con `cuenta` de una casilla secundaria el
        # destino es la papelera de ESE store y la comparacion solo contra el default fallaba
        # (caso testigo: un borrador en una casilla secundaria).
        papeleras = {ns.GetDefaultFolder(3).EntryID}
        try:
            papeleras.add(it.Parent.Store.GetDefaultFolder(3).EntryID)
        except Exception:
            pass
        # Delete() sobre algo que YA está en Elementos eliminados lo borra para siempre: solo si se sabe que no está.
        if destino.EntryID in papeleras and _es_respuesta_en_linea(e) and _fuera_de_las_papeleras(it, papeleras):
            it.Delete()
            return {"asunto": asunto, "carpeta": destino.Name, "entry_id": None}
        raise
    try:
        nuevo_id = movido.EntryID
    except Exception:
        nuevo_id = None
    return {"asunto": asunto, "carpeta": destino.Name, "entry_id": nuevo_id}


def crear_carpeta(ruta, cuenta=None):
    """Crea una subcarpeta de mail. `ruta` = ruta COMPLETA del destino ('01 Clientes/Empresa/Planta'):
    el ultimo tramo es la carpeta nueva y el resto es el padre, que TIENE que existir (si no existe,
    falla ruidoso: crear un arbol entero a ciegas es como se ensucia la taxonomia de buckets).
    Idempotente: si la carpeta ya existe la devuelve tal cual, sin duplicar.

    Existe porque `mover` falla si el destino no existe, y una taxonomia de carpetas abre carpeta
    propia cuando aparece una entidad nueva -- p. ej. una segunda razon social del mismo grupo
    ('01 Clientes/Empresa' -> subcarpeta 'Planta'). Devuelve {carpeta, ruta, creada}."""
    ns = _ns()
    tramos = [t for t in (ruta or "").split("/") if t.strip()]
    if len(tramos) < 2:
        raise ValueError("Pasa la ruta completa del destino, con el padre: '01 Clientes/Empresa/Planta'")
    nombre = tramos[-1].strip()
    padre = _carpeta(ns, "/".join(tramos[:-1]), cuenta)
    try:
        f = padre.Folders[nombre]
        creada = False
    except Exception:
        f = padre.Folders.Add(nombre)
        creada = True
    return {"carpeta": f.Name, "ruta": f"{padre.Name}/{f.Name}", "creada": creada}


def favorito(carpeta, cuenta=None, aplicar=False):
    """Consulta o agrega una carpeta EXISTENTE a Favoritos, sin duplicados.

    Por defecto solo informa el plan. Requiere un explorador abierto de Outlook.
    La identidad es StoreID + EntryID; no se compara por nombre visible.
    API: https://learn.microsoft.com/en-us/office/vba/outlook/how-to/navigation/add-a-folder-to-the-favorite-folders-group
    """
    ns = _ns()
    destino = _carpeta(ns, carpeta, cuenta)
    explorador = ns.Application.ActiveExplorer()
    if explorador is None:
        raise RuntimeError("Abri la ventana principal de Outlook para acceder a Favoritos")
    modulo = explorador.NavigationPane.Modules.GetNavigationModule(0)  # olModuleMail
    grupo = modulo.NavigationGroups.GetDefaultNavigationGroup(4)  # olFavoriteFoldersGroup

    def presente():
        for nodo in grupo.NavigationFolders:
            f = nodo.Folder
            if f.StoreID == destino.StoreID and f.EntryID == destino.EntryID:
                return True
        return False

    existia = presente()
    if aplicar and not existia:
        grupo.NavigationFolders.Add(destino)
    verificado = presente()
    if aplicar and not verificado:
        raise RuntimeError("Outlook no confirma la carpeta en Favoritos")
    return {"carpeta": destino.FolderPath, "entry_id": destino.EntryID,
            "en_favoritos": verificado, "agregada": aplicar and not existia,
            "agregaria": not aplicar and not existia}


def desmarcar(entry_id):
    """Saca la bandera roja de un mail (por EntryID). Es la MITAD DEL CIERRE de la rutina
    'procesa el mail flagueado': el usuario marca con bandera lo que el agente tiene que resolver hoy;
    cuando el trabajo esta hecho, el mail se DESMARCA y se MUEVE a su carpeta (`mover`) -> sale
    de la cola y la bandeja queda limpia. Desmarcar sin haber hecho el trabajo es perder el pedido.

    `ClearTaskFlag()` es el metodo del Object Model (Outlook 2007+); si el store no lo expone,
    cae a FlagStatus = 0 (olNoFlag). Devuelve {asunto, flagueado} releyendo el item (verificacion,
    no suposicion). Idempotente: desmarcar un mail sin bandera no rompe."""
    it = _por_id(entry_id)
    asunto = it.Subject or ""
    try:
        it.ClearTaskFlag()
    except Exception:
        it.FlagStatus = 0
    it.Save()
    it = _por_id(entry_id)   # releer: el estado que reportamos es el del store, no el que asumimos
    return {"asunto": asunto, "flagueado": _meta(it)["flagueado"]}


def marcar_leido(entry_id, leido=True):
    """Marca un mail (por EntryID) como leido (default) o como no leido (`leido=False`). Existe para
    el caso de las COPIAS EN CCO A UNO MISMO: cuando se manda desde otra maquina (POP3 no replica
    Enviados) uno se pone en CCO para no perder el saliente, y esas copias entran al inbox como no
    leidas -> se marcan leidas y se mueven a 'enviados' con `mover`. Devuelve {asunto, no_leido}
    releyendo el item (el estado reportado es el del store, no el asumido). Idempotente."""
    it = _por_id(entry_id)
    asunto = it.Subject or ""
    it.UnRead = not leido
    it.Save()
    it = _por_id(entry_id)
    return {"asunto": asunto, "no_leido": bool(getattr(it, "UnRead", False))}


def guardar_adjuntos(entry_id, dest, solo=None):
    """Baja los adjuntos del mail a la carpeta `dest` (la crea si no existe). `solo` = lista
    de nombres a filtrar (None = todos). Devuelve las rutas guardadas.

    Los nombres REPETIDOS se desambiguan con sufijo (`image.png`, `image_2.png`, ...): un mail
    con capturas pegadas en el cuerpo trae N adjuntos llamados todos `image.png` y, guardandolos
    tal cual, cada uno PISA al anterior -> se pierden en silencio los primeros (paso con unas
    capturas de pantalla: 4 adjuntos, 1 archivo)."""
    it = _por_id(entry_id)
    os.makedirs(dest, exist_ok=True)
    rutas = []
    for a in it.Attachments:
        if solo and a.FileName not in solo:
            continue
        base, ext = os.path.splitext(a.FileName)
        ruta, n = os.path.join(dest, a.FileName), 1
        while os.path.exists(ruta):
            n += 1
            ruta = os.path.join(dest, f"{base}_{n}{ext}")
        a.SaveAsFile(ruta)
        rutas.append(ruta)
    return rutas


def guardar_mail(entry_id, dest, nombre=None):
    """Guarda el mail ENTERO (headers, cuerpo, adjuntos) como `.msg` en `dest` (la crea si no
    existe). Es el complemento de `guardar_adjuntos` para el mail que ES el documento y no trae
    adjunto que valga por si solo: la cotizacion de un proveedor escrita en el cuerpo, el OK del
    cliente, una condicion comercial. Casa: la carpeta del lote en el servidor de archivos
    (`AAAAMMDD <que trae> <de quien>`), nunca el repo. `nombre` = nombre del archivo sin
    extension (default: `AAAAMMDD_HHMM <asunto>` saneado). No modifica el mail. Devuelve la ruta."""
    it = _por_id(entry_id)
    os.makedirs(dest, exist_ok=True)
    if not nombre:
        m = _meta(it)
        fecha = re.sub(r"[^0-9]", "", m["fecha"][:10]) + "_" + re.sub(r"[^0-9]", "", m["fecha"][11:16])
        asunto = re.sub(r'[\\/:*?"<>|\r\n]+', " ", m["asunto"] or "mail").strip()
        nombre = f"{fecha} {asunto}".strip("_ ")
    if nombre.lower().endswith(".msg"):   # el CLI dice `--nombre ARCHIVO`: sin esto queda `.msg.msg`
        nombre = nombre[:-4]
    # MAX_PATH: SaveAs por COM falla con "Error en la operacion" si la ruta completa pasa de ~250
    # caracteres (carpeta de lote larga + asunto largo). Se recorta el nombre, no la carpeta.
    tope = max(20, 250 - len(os.path.abspath(dest)) - 5)
    ruta = os.path.join(dest, nombre[:min(120, tope)].rstrip(". ") + ".msg")
    it.SaveAs(ruta, 3)          # 3 = olMSG (formato Outlook, conserva headers, cuerpo y adjuntos)
    if not os.path.isfile(ruta):
        raise RuntimeError(f"Outlook no dejo el archivo: {ruta}")
    return ruta


def _adjuntar_largo(item, ruta):
    from .redaccion import agregar_adjunto      # tolera rutas de 260+ caracteres
    return agregar_adjunto(item, ruta)


def reemplazar_adjunto(entry_id, archivo, nombre=None):
    """Reemplaza UN adjunto de un borrador existente y conserva el resto del MailItem intacto.

    `nombre` identifica el adjunto actual; si se omite usa el basename de `archivo`. Exige una
    coincidencia exacta para no borrar por accidente el logo inline de la firma ni otro documento.
    Nunca opera sobre un mail ya enviado. Devuelve el estado releyendo el borrador guardado."""
    ruta = os.path.abspath(archivo)
    if not os.path.isfile(ruta):
        raise FileNotFoundError(f"adjunto nuevo no encontrado: {ruta}")
    objetivo = nombre or os.path.basename(ruta)
    it = _por_id(entry_id)
    if bool(getattr(it, "Sent", False)):
        raise RuntimeError("el mail ya fue enviado: no se modifican adjuntos de Enviados")
    if _abierto_en_ventana(it):
        raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                           "(con la ventana abierta Outlook rehace los adjuntos y la verificacion falla)")
    antes = [it.Attachments.Item(i).FileName or "" for i in range(1, it.Attachments.Count + 1)]
    coincidencias = [i for i, n in enumerate(antes, 1) if n.casefold() == objetivo.casefold()]
    if len(coincidencias) != 1:
        raise RuntimeError(
            f"esperaba exactamente 1 adjunto llamado {objetivo!r}; encontre "
            f"{len(coincidencias)}. Adjuntos actuales: {antes}"
        )
    viejo = it.Attachments.Item(coincidencias[0])
    # Add puede fallar por el límite del servidor: conservar el original hasta que se agregue el nuevo.
    quitado = False
    try:
        _adjuntar_largo(it, ruta)
    except Exception as error:
        if 'mas grande de lo que permite el servidor' not in str(error).lower().replace('á', 'a'):
            raise
        # Solo el limite por convivencia de ambas revisiones habilita este camino.
        # Respaldar los bytes antes de retirar el original; restaurarlo si tampoco
        # entra el nuevo por si solo. No tocar ningun otro adjunto ni los headers.
        import tempfile
        carpeta_respaldo = tempfile.mkdtemp(prefix='mail-adjunto-')
        respaldo = os.path.join(carpeta_respaldo, os.path.basename(objetivo))
        viejo.SaveAsFile(respaldo)
        viejo.Delete()
        quitado = True
        try:
            _adjuntar_largo(it, ruta)
            it.Save()
        except Exception:
            try:
                it.Attachments.Add(respaldo)
                it.Save()
            except Exception as restauracion:
                raise RuntimeError('No se pudo restaurar el adjunto; respaldo conservado en '
                                   + respaldo) from restauracion
            os.remove(respaldo)
            os.rmdir(carpeta_respaldo)
            raise
        os.remove(respaldo)
        os.rmdir(carpeta_respaldo)
    # Se borra por referencia, no por índice: al agregar, Outlook puede reordenar la colección y el
    # índice tomado antes apuntar a otro adjunto del mismo borrador.
    if not quitado:
        viejo.Delete()
    it.Save()
    ver = leer(entry_id, cuerpo=False)
    esperado = sorted([n.casefold() for i, n in enumerate(antes, 1) if i != coincidencias[0]]
                      + [os.path.basename(ruta).casefold()])
    if sorted((n or "").casefold() for n in ver["adjuntos_nombres"]) != esperado:
        raise RuntimeError(f"los adjuntos no quedaron como se esperaba: antes {antes}, "
                           f"ahora {ver['adjuntos_nombres']}")
    return {"asunto": ver["asunto"], "reemplazado": objetivo,
            "nuevo": os.path.basename(ruta), "adjuntos": ver["adjuntos_nombres"]}


def quitar_adjunto(entry_id, nombre):
    """Quita UN adjunto de un borrador existente por su nombre exacto y conserva el resto.

    Mismo cuidado que :func:`reemplazar_adjunto`: coincidencia exacta (no se lleva el logo de
    la firma por un nombre parecido), borrado por referencia y no por índice, y verificación de
    que la lista final sea la de antes sin ese nombre. Nunca opera sobre un mail enviado.
    Sirve, por ejemplo, cuando el envío pasa de adjuntos a un link que se mantiene al día."""
    it = _por_id(entry_id)
    if bool(getattr(it, "Sent", False)):
        raise RuntimeError("el mail ya fue enviado: no se modifican adjuntos de Enviados")
    if _abierto_en_ventana(it):
        raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                           "(con la ventana abierta Outlook rehace los adjuntos y la verificacion falla)")
    antes = [it.Attachments.Item(i).FileName or "" for i in range(1, it.Attachments.Count + 1)]
    coincidencias = [i for i, n in enumerate(antes, 1) if n.casefold() == nombre.casefold()]
    if len(coincidencias) != 1:
        raise RuntimeError(f"esperaba exactamente 1 adjunto llamado {nombre!r}; encontre "
                           f"{len(coincidencias)}. Adjuntos actuales: {antes}")
    it.Attachments.Item(coincidencias[0]).Delete()
    it.Save()
    ver = leer(entry_id, cuerpo=False)
    esperado = sorted(n.casefold() for i, n in enumerate(antes, 1) if i != coincidencias[0])
    if sorted((n or "").casefold() for n in ver["adjuntos_nombres"]) != esperado:
        raise RuntimeError(f"los adjuntos no quedaron como se esperaba: antes {antes}, "
                           f"ahora {ver['adjuntos_nombres']}")
    return {"asunto": ver["asunto"], "quitado": nombre, "adjuntos": ver["adjuntos_nombres"]}


def agregar_adjunto(entry_id, archivo):
    """Agrega UN archivo a un borrador existente y conserva el MailItem intacto.

    Rehúsa duplicar un nombre ya adjunto y nunca opera sobre un mail enviado. Devuelve el estado
    releyendo el borrador guardado, para que el llamador verifique el resultado.
    """
    ruta = os.path.abspath(archivo)
    if not os.path.isfile(ruta):
        raise FileNotFoundError(f"adjunto no encontrado: {ruta}")
    nuevo = os.path.basename(ruta)
    it = _por_id(entry_id)
    if bool(getattr(it, "Sent", False)):
        raise RuntimeError("el mail ya fue enviado: no se agregan adjuntos a Enviados")
    if _abierto_en_ventana(it):
        raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                           "(con la ventana abierta Outlook rehace los adjuntos y la verificacion falla)")
    actuales = [it.Attachments.Item(i).FileName for i in range(1, it.Attachments.Count + 1)]
    if any((n or "").casefold() == nuevo.casefold() for n in actuales):
        raise RuntimeError(f"el borrador ya tiene un adjunto llamado {nuevo!r}: {actuales}")
    _adjuntar_largo(it, ruta)
    it.Save()
    ver = leer(entry_id, cuerpo=False)
    if sum(n.casefold() == nuevo.casefold() for n in ver["adjuntos_nombres"]) != 1:
        raise RuntimeError(f"el adjunto nuevo no quedó guardado una sola vez: {ver['adjuntos_nombres']}")
    return {"asunto": ver["asunto"], "nuevo": nuevo, "adjuntos": ver["adjuntos_nombres"]}


def _inicio_firma_outlook(html, inicio):
    """Ubica el bloque de AutoSig, incluso cuando EndCompose abarca texto escrito a mano."""
    firma = re.search(r'<a\b[^>]*\bname\s*=\s*[\'"]?_MailAutoSig\b', html[inicio:], re.I)
    if not firma:
        return None
    pos = inicio + firma.start()
    pila = []
    for tag in re.finditer(r'<(/?)(div|table|p)\b[^>]*>', html[inicio:pos], re.I):
        nombre = tag.group(2).lower()
        if tag.group(1):
            for i in range(len(pila) - 1, -1, -1):
                if pila[i][0] == nombre:
                    pila = pila[:i]
                    break
        else:
            pila.append((nombre, inicio + tag.start(), inicio + tag.end()))
    tablas = [x for x in pila if x[0] == 'table']
    parrafos = [x for x in pila if x[0] == 'p']
    bloque = tablas[0] if tablas else (parrafos[-1] if parrafos else None)
    if not bloque:
        raise RuntimeError('AutoSig sin bloque de firma reconocible')
    fin = bloque[1]
    # Conserva también los wrappers vacíos de la tabla de firma.
    for nombre, start, end in reversed(pila):
        if nombre == 'div' and end <= fin and not html[end:fin].strip():
            fin = start
    if any(nombre == 'div' and start < fin for nombre, start, end in pila):
        raise RuntimeError('AutoSig dentro de un wrapper compartido con texto: corte ambiguo')
    return fin


def _html_editado(html, cuerpo):
    """Devuelve ``(html_nuevo, modo)`` con ``cuerpo`` en lugar del texto propio del borrador.

    Primero el FRAGMENTO: texto antes del primer ``<html>``. Es la estructura de todo borrador
    armado por esta herramienta y todavia no re-serializado por Outlook: ``redaccion --draft``
    (fragmento + firma HTML) y ``responder``/``reenviar`` (fragmento + documento del Reply, que
    trae su propio WordSection1 con la AutoSig). Tiene que ganarle al modo firma: si no, el texto
    nuevo entra en el WordSection1 del Reply y el fragmento viejo queda arriba -> el borrador sale
    con los DOS textos (caso real: dos RFQ con la potencia vieja y la nueva).
    Despues ``_MailAutoSig`` (en borradores manuales ``_MailEndCompose`` puede abarcar el texto
    propio), despues EndCompose y por ultimo la tabla de la firma propia con su logo
    `cid:sig<n>_` (borrador de esta herramienta editado y guardado a mano en Outlook). Si no reconoce
    ninguna, falla ruidoso: nunca adivina el corte.
    """
    documento = re.search(r"<html\b", html, re.I)
    prefijo = html[:documento.start()] if documento else ""
    if re.sub(r"<!DOCTYPE[^>]*>|<!--.*?-->|\s", "", prefijo, flags=re.I | re.S):
        if re.search(r"</?(?:html|head|body)\b", prefijo, re.I):
            raise RuntimeError("el fragmento anterior a la firma contiene estructura de documento inesperada")
        return _cuerpo_html(cuerpo) + html[documento.start():], "fragmento"

    body = re.search(r"<body\b[^>]*>", html, re.I)
    seccion = None if not body else re.search(
        r"<div\b[^>]*\bclass\s*=\s*(?:['\"])?WordSection1(?:['\"])?[^>]*>",
        html[body.end():], re.I,
    )
    if not (body and seccion):
        raise RuntimeError(
            "el borrador no tiene _MailEndCompose ni la estructura fragmento + firma HTML; "
            "no se puede separar el texto propio con seguridad"
        )
    inicio = body.end() + seccion.end()
    fin_firma = _inicio_firma_outlook(html, inicio)
    if fin_firma is not None:
        return html[:inicio] + _cuerpo_html(cuerpo) + html[fin_firma:], "firma"
    marcador = re.search(
        r"<a\b[^>]*\bname\s*=\s*(?:['\"])?_MailEndCompose(?:['\"])?",
        html[inicio:], re.I,
    )
    if not marcador:
        # Borrador nuevo de esta herramienta que la persona EDITO y guardo en Outlook: el fragmento
        # se fundio en el WordSection1 y la firma propia (no la AutoSig de Outlook) quedo
        # como la tabla que lleva el logo incrustado `cid:sig<n>_` (_incrustar_imagenes_locales).
        # El corte es esa tabla, y solo si antes hay parrafos sueltos: cualquier otra estructura
        # (otra tabla, un div, una cita) es ambigua y falla.
        logo = re.search(r"src\s*=\s*['\"]?cid:sig\d+_", html[inicio:], re.I)
        tabla = html.rfind("<table", inicio, inicio + logo.start()) if logo else -1
        if tabla >= inicio and "</table" not in html[tabla:inicio + logo.start()].lower() \
                and not re.search(r"<(?:table|div|blockquote)\b", html[inicio:tabla], re.I):
            return html[:inicio] + _cuerpo_html(cuerpo) + html[tabla:], "logo"
        raise RuntimeError(
            "el borrador no tiene el marcador _MailEndCompose; no se puede separar "
            "el texto propio de la firma/cita con seguridad"
        )
    fin = html.rfind("<p", inicio, inicio + marcador.start())
    if fin < inicio:
        raise RuntimeError("no se encontro el comienzo del bloque de firma de Outlook")
    return html[:inicio] + _cuerpo_html(cuerpo) + html[fin:], "marcador"


def enviar_borrador(entry_id, cuenta=None):
    """Despacha el borrador ya revisado, sin recrearlo. Requiere OK humano previo.
    Aplica la misma guarda de destinatarios y links que los otros envios.
    """
    from .redaccion import confirmar_despacho_item
    it = _por_id(entry_id, cuenta)
    if getattr(it, "Class", None) != 43 or bool(getattr(it, "Sent", False)):
        raise RuntimeError("el item no es un borrador de correo sin enviar")
    if _abierto_en_ventana(it):
        raise RuntimeError("cerra el borrador guardando antes de enviarlo")
    if not int(it.Recipients.Count) or not it.Recipients.ResolveAll():
        raise RuntimeError("el borrador tiene destinatarios vacios o sin resolver")
    confirmar_despacho_item(it)
    resultado = {"asunto": it.Subject or "", "para": it.To or ""}
    it.Send()
    return resultado


def _reemplazo_literal_html(html, antes, despues):
    """Cambia un texto literal unico, sin reconstruir firma ni documento Word."""
    from html import escape
    if not antes or despues is None:
        raise ValueError("el reemplazo exige texto anterior no vacio y texto nuevo")
    viejo, nuevo = escape(antes, quote=False), escape(despues, quote=False)
    if html.count(viejo) != 1:
        raise RuntimeError("el texto anterior debe aparecer exactamente una vez en el HTML; "
                           "no se reemplazan textos ambiguos ni partidos por formato")
    return html.replace(viejo, nuevo, 1)


def editar_borrador(entry_id, cuerpo=None, cuenta=None, nuevo_asunto=None,
                    reemplazar=None, por=None):
    """Reemplaza SOLO el texto propio de un borrador existente y conserva firma, cita,
    destinatarios y adjuntos; mantiene el asunto salvo ``nuevo_asunto`` explícito. El corte lo decide :func:`_html_editado` (fragmento de
    esta herramienta, AutoSig o EndCompose; si no reconoce ninguno, falla ruidoso). Nunca opera sobre
    Enviados. ``cuerpo`` acepta texto plano o HTML, igual que :func:`responder`.
    """
    if reemplazar is not None and cuerpo:
        raise ValueError("elegi cuerpo completo o reemplazo literal")
    if reemplazar is None and not (cuerpo or "").strip():
        raise ValueError("el cuerpo nuevo esta vacio")
    if reemplazar is None and por is not None:
        raise ValueError("--por requiere --reemplazar")
    if nuevo_asunto is not None and (not nuevo_asunto.strip() or "\n" in nuevo_asunto or "\r" in nuevo_asunto):
        raise ValueError("el asunto nuevo debe ser una línea no vacía")

    it = _por_id(entry_id, cuenta)
    if bool(getattr(it, "Sent", False)):
        raise RuntimeError("el mail ya fue enviado: no se modifica el cuerpo de Enviados")
    if _abierto_en_ventana(it):
        raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                           "(si no, al guardar o enviar desde ahi pisa el cambio)")

    if reemplazar is not None:
        html_nuevo = _reemplazo_literal_html(it.HTMLBody or "", reemplazar, por)
        modo = "reemplazo"
    else:
        html_nuevo, modo = _html_editado(it.HTMLBody or "", cuerpo)

    asunto = nuevo_asunto.strip() if nuevo_asunto is not None else (it.Subject or "")
    para, cc, cco = it.To or "", it.CC or "", it.BCC or ""
    adjuntos = [it.Attachments.Item(i).FileName
                for i in range(1, it.Attachments.Count + 1)]

    it.HTMLBody = html_nuevo
    if nuevo_asunto is not None:
        it.Subject = asunto
    it.Save()

    # Verificacion sobre el item guardado: editar el texto no puede alterar el sobre ni los
    # adjuntos (incluidos los inline de firma/cita).
    ver = _por_id(entry_id, cuenta)
    adjuntos_ver = [ver.Attachments.Item(i).FileName
                    for i in range(1, ver.Attachments.Count + 1)]
    invariantes = {
        "asunto": (ver.Subject or "") == asunto,
        "para": (ver.To or "") == para,
        "cc": (ver.CC or "") == cc,
        "cco": (ver.BCC or "") == cco,
        "adjuntos": adjuntos_ver == adjuntos,
        "estructura": ("_MailAutoSig" in (ver.HTMLBody or "")) if modo == "firma" else
                       ("_MailEndCompose" in (ver.HTMLBody or "")) if modo == "marcador" else
                       bool(re.search(r"cid:sig\d+_", ver.HTMLBody or "")) if modo == "logo"
                       else bool(re.search(r"<html\b", ver.HTMLBody or "", re.I)),
    }
    if not all(invariantes.values()):
        raise RuntimeError(f"el borrador se guardo pero fallo la verificacion: {invariantes}")
    return {
        "asunto": asunto,
        "para": para,
        "cc": cc,
        "cco": cco,
        "adjuntos": adjuntos_ver,
        "entry_id": entry_id,
    }


def _abierto_en_ventana(it):
    """True si el item esta abierto en un Inspector: lo que se guarde por COM lo pisa esa ventana
    cuando la persona guarda o envia desde ella."""
    try:
        for insp in it.Application.Inspectors:
            try:
                if insp.CurrentItem.EntryID == it.EntryID:
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def cambiar_destinatarios(entry_id, to=None, cc=None, cuenta=None):
    """Reemplaza Para y/o CC de un borrador y conserva cuerpo, asunto, CCO y adjuntos.

    ``to``/``cc`` aceptan lo mismo que ``_direcciones`` (lista o string con ';'/','); ``None`` deja
    el campo como esta y ``""`` vacia el CC. Nunca opera sobre Enviados y rehusa si el borrador
    esta abierto en una ventana. Verifica releyendo el item guardado: destinatarios por SMTP
    contra lo pedido y el resto del sobre y el cuerpo intactos.
    """
    if to is None and cc is None:
        raise ValueError("nada que cambiar: pasar to y/o cc")
    para_nuevo = _direcciones(to) if to is not None else None
    cc_nuevo = _direcciones(cc) if cc is not None else None
    if para_nuevo is not None and not para_nuevo:
        raise ValueError("el Para no puede quedar vacio")

    it = _por_id(entry_id, cuenta)
    if bool(getattr(it, "Sent", False)):
        raise RuntimeError("el mail ya fue enviado: no se cambian destinatarios en Enviados")
    if _abierto_en_ventana(it):
        raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                           "(si no, al guardar o enviar desde ahi pisa el cambio)")

    asunto, cuerpo, cco = it.Subject or "", it.HTMLBody or "", it.BCC or ""
    adjuntos = [it.Attachments.Item(i).FileName for i in range(1, it.Attachments.Count + 1)]
    if para_nuevo is not None:
        it.To = "; ".join(para_nuevo)
    if cc_nuevo is not None:
        it.CC = "; ".join(cc_nuevo)
    it.Recipients.ResolveAll()
    it.Save()

    ver = _por_id(entry_id, cuenta)
    por_tipo = {1: [], 2: []}
    for r in ver.Recipients:
        if r.Type in por_tipo:
            por_tipo[r.Type].append(_smtp_de(r))
    adjuntos_ver = [ver.Attachments.Item(i).FileName for i in range(1, ver.Attachments.Count + 1)]
    invariantes = {
        "asunto": (ver.Subject or "") == asunto,
        "cuerpo": (ver.HTMLBody or "") == cuerpo,
        "cco": (ver.BCC or "") == cco,
        "adjuntos": adjuntos_ver == adjuntos,
    }
    if para_nuevo is not None:
        invariantes["para"] = sorted(por_tipo[1]) == sorted(d.lower() for d in para_nuevo)
    if cc_nuevo is not None:
        invariantes["cc"] = sorted(por_tipo[2]) == sorted(d.lower() for d in cc_nuevo)
    if not all(invariantes.values()):
        raise RuntimeError(f"el borrador se guardo pero fallo la verificacion: {invariantes}")
    return {"asunto": asunto, "para": por_tipo[1], "cc": por_tipo[2],
            "adjuntos": adjuntos_ver, "entry_id": entry_id}


def quitar_destinatarios(item, patrones):
    """Saca del item los destinatarios que matcheen alguno de `patrones` (substring sobre direccion
    o nombre). Devuelve los sacados. Es la valvula de confidencialidad (montos, datos reservados)
    sobre un ReplyAll: el hilo hereda a TODOS los del original, y a veces uno de esos NO tiene que
    ver el mail que estamos por mandar (p. ej. el programador en un mail con importes). El otro caso
    tipico: responder un mail PROPIO de Enviados -- el ReplyAll mete tu propia casilla en el To.
    CASA UNICA del criterio: los despachos atados a un sistema externo delegan aca."""
    pats = [p.strip().lower() for p in _lista(patrones) if p and p.strip()]
    if not pats:
        return []
    recs = item.Recipients
    sacar = []
    for i in range(1, recs.Count + 1):
        r = recs.Item(i)
        try:
            addr = r.Address or ""
        except Exception:
            addr = ""
        blob = (addr + " " + (r.Name or "")).lower()
        if any(p in blob for p in pats):
            sacar.append((i, r.Name or addr))
    for i, _ in sorted(sacar, key=lambda t: t[0], reverse=True):
        recs.Remove(i)                       # de mayor a menor: no reindexa mal
    if sacar:
        try:
            recs.ResolveAll()
        except Exception:
            pass
    return [n for _, n in sacar]


def _cuerpo_html(cuerpo, opciones=None):
    """Mismo contrato de formato que redaccion.crear: si `cuerpo` es prosa en TEXTO PLANO
    (sin tags), lo convierte con texto_a_html -parrafos por linea en blanco-. Sin esto los \\n\\n
    se meten crudos en el HTMLBody, HTML los colapsa y la respuesta sale en UN SOLO PARRAFO
    (paso 2 veces en mails reales). responder/reenviar comparten este cuello de botella, asi que
    la robustez de formato vale para los tres. `opciones` son las de la casa de esa operación."""
    if not cuerpo:
        return ""
    if re.search(r"</?(div|p|br|ul|ol|li|table|tr|td|h[1-6]|b|strong|i|em|span|a)\b", cuerpo, re.I):
        return cuerpo
    return politicas.cuerpo_html(cuerpo, opciones or {})


def _logo_inline(item):
    """Incrusta como `cid:` OCULTO las imagenes LOCALES del cuerpo (el logo de la firma que
    insertamos del disco, que `firma_html` referencia como `src="file:///...Signatures/...logo.png"`).
    Mismo trato en ventana, borrador y Send() -- ver _incrustar_imagenes_locales.

    POR QUE ACA: un `file:///` apunta a un archivo de ESTA maquina. Las imagenes del mail CITADO
    llegan bien (Outlook las hereda ya como `cid:`), pero el logo de NUESTRA firma queda colgando
    de una ruta local que el destinatario no tiene -> le llega el recuadro roto. El mail NUEVO
    (`redaccion.crear`) y la respuesta atada a un sistema externo ya lo incrustaban; a
    responder/reenviar les faltaba, y por eso el logo salia "a veces si y a veces no" segun el
    camino por el que se hubiera armado el mail (verificado 4/4 en mails reales).
    Es el mismo helper, aplicado en el tercer camino: la logica NO se duplica."""
    from .redaccion import _incrustar_imagenes_locales
    return _incrustar_imagenes_locales(item)


def _firma_respuesta(item):
    """Firma de RESPUESTA leida del DISCO para un Reply()/Forward() recien construido -- o "" si
    Outlook YA la auto-inserto en el item (pasa cuando el registro tiene 'Reply-Forward Signature'
    configurada, como la deja el instalador de firmas; insertarla igual la duplicaba). Sin esa
    config el Reply()/Forward() por COM nace SIN firma y la respuesta programatica salia PELADA
    Deteccion, mecanica y eleccion de casilla:
    redaccion.firma_respuesta_html."""
    from .redaccion import firma_respuesta_html
    return firma_respuesta_html(item)


def responder(entry_id, cuerpo, responder_a_todos=False, attachments=None,
              send=False, draft=False, cc=None, desde_casilla=None, diferir=None, quitar=None,
              **opciones):
    """Responde un mail (Reply/ReplyAll) con tu cuerpo ARRIBA de la firma de respuesta (insertada
    del disco; ver _firma_respuesta) y del original citado. Por DEFECTO deja
    el BORRADOR en la carpeta Borradores Y lo abre en una ventana independiente (Save + Display),
    como redaccion.enviar -> queda a la vista y no se pierde. La respuesta sale por la casilla
    que recibio el original (Outlook la rutea sola; la politica de la casa puede ajustarlo). `cuerpo` acepta TEXTO
    PLANO o HTML (mismo contrato que redaccion.crear): la prosa con \\n\\n se convierte sola.
    `desde_casilla` (SmtpAddress) FUERZA otra casilla de salida: el caso tipico es el mail que entro por la
    casilla GENERAL y que el usuario quiere contestar desde su casilla PERSONAL, para que
    el cliente le siga escribiendo a el. Cambia el remitente y la firma, NO el hilo (la respuesta
    sigue siendo Reply/ReplyAll del original). Si el perfil no tiene esa casilla, sale por la del
    original (ver redaccion.usar_cuenta).
    send=True manda directo; draft=True SOLO guarda en Borradores (sin abrir).
    Lo que la politica de la casa quiera ajustar en los destinatarios heredados del hilo corre en
    `politicas.despues_de_armar` (conviene responder_a_todos=True para que el hilo traiga a todos).
    `cc` suma copias que el hilo no traia, sin pisar las heredadas: el caso tipico es la casilla que
    el cliente exige en un acuse (p.ej. su administracion, que no escribio el hilo).
    `quitar=[...]` es la inversa: saca del hilo heredado a quien NO corresponde (p.ej. el que
    ejecuta sale del CC de un mail con importes) y, sobre un mail PROPIO de Enviados, tu propia
    casilla, que el ReplyAll mete en el To (ver quitar_destinatarios).
    `diferir` ("AAAA-MM-DD HH:MM" o datetime) = entrega diferida en HORA LOCAL de pared, igual que
    redaccion.crear: recien actua al ENVIAR (el mail espera en el Outbox hasta esa hora), asi que
    se combina con draft/ventana sin romper el human-in-the-loop -- el Enviar lo sigue dando el humano."""
    politicas.antes_de_armar("responder", dict(cuerpo=cuerpo, attachments=attachments, cc=cc), opciones)
    it = _por_id(entry_id)
    r = it.ReplyAll() if responder_a_todos else it.Reply()
    if desde_casilla:                                  # casilla de salida ANTES del HTMLBody: la
        from .redaccion import usar_cuenta           # firma se resuelve por SendUsingAccount
        usar_cuenta(r, desde_casilla)
    # tu texto + firma de respuesta + cita. La firma se inserta SOLO si Outlook no la puso ya
    # en el Reply() (depende de la config del registro) -- ver _firma_respuesta.
    r.HTMLBody = _cuerpo_html(cuerpo, opciones) + _firma_respuesta(r) + (r.HTMLBody or "")
    politicas.con_cuerpo("responder", r, opciones)
    quitados = quitar_destinatarios(r, quitar)         # los del hilo que NO van (confidencialidad / mail propio)
    for d in _direcciones(cc):                         # copias extra (las del hilo ya vienen del Reply/ReplyAll)
        if d.lower() not in (r.CC or "").lower():
            r.CC = f"{r.CC}; {d}" if r.CC else d
    notas = politicas.despues_de_armar("responder", r, opciones)
    _logo_inline(r)
    from .redaccion import agregar_adjunto            # tolera rutas de 260+ caracteres
    for a in _lista(attachments):
        agregar_adjunto(r, a)
    if diferir:                                        # hora LOCAL de pared via OLE float (nunca un datetime)
        from .redaccion import _ole_date_local       # casa unica del gotcha: ver `redaccion._ole_date_local`
        r.DeferredDeliveryTime = _ole_date_local(diferir)
    fuera = f"  [fuera del hilo: {', '.join(quitados)}]" if quitados else ""
    fuera += "".join("  " + n for n in notas)
    if send:
        # guarda POR CODIGO (misma que `redaccion --send`): a externos exige consola (SI);
        # un agente corre sin tty -> aborta solo y queda el camino default (borrador + ventana).
        from .redaccion import confirmar_despacho_item
        confirmar_despacho_item(r)
        # el asunto se lee ANTES del Send: despues el item ya se movio a Enviados y tocarlo tira
        # "Se movio o elimino el elemento" -> el mail salia OK pero la funcion moria al reportar.
        asunto = r.Subject
        r.Send()
        return f">> RESPUESTA ENVIADA: {asunto}{fuera}"
    if draft:
        r.Save()
        return f">> respuesta en BORRADORES (revisala en Outlook): {r.Subject}{fuera}"
    r.Save()           # queda en Borradores aunque cierres la ventana (no se pasa por alto)
    # ventana no-modal para revisar y dar Enviar, con watchdog (ver ventana)
    outlook_ui.mostrar(r, aviso=f">> respuesta guardada en BORRADORES (revisala en Outlook): {r.Subject}{fuera}")
    return f">> respuesta en BORRADORES y ABIERTA en ventana (revisa y dale Enviar): {r.Subject}{fuera}"


def reenviar(entry_id, to, cuerpo="", attachments=None, send=False, draft=False, desde_casilla=None,
             quitar=None, cc=None, **opciones):
    """Reenvia un mail a `to` con un cuerpo opcional arriba. Mismo contrato human-in-the-loop que
    responder(): por DEFECTO deja el borrador en Borradores Y lo abre en una ventana independiente
    (Save + Display). send=True manda directo; draft=True SOLO guarda en Borradores (sin abrir).
    `cuerpo` acepta TEXTO PLANO o HTML (ver _cuerpo_html). `desde_casilla` (SmtpAddress) fuerza la casilla
    de salida, igual que en responder(). `quitar=[...]` saca destinatarios ya puestos (mismo criterio
    que responder(): ver quitar_destinatarios). `cc` = copias (el Forward no hereda ninguna). Caso
    tipico: el acuse de una orden de compra que el cliente pide "reenviando su correo" a su area de compras."""
    politicas.antes_de_armar("reenviar", dict(cuerpo=cuerpo, attachments=attachments, to=to, cc=cc), opciones)
    it = _por_id(entry_id)
    f = it.Forward()
    if desde_casilla:
        from .redaccion import usar_cuenta
        usar_cuenta(f, desde_casilla)
    f.To = "; ".join(_direcciones(to))   # PUNTO Y COMA: es el separador que Outlook parsea siempre
    if cc:
        f.CC = "; ".join(_direcciones(cc))
    # FUERA de un `if cuerpo`: la firma va SIEMPRE (un reenvio "seco" a mano tambien la lleva),
    # pero solo se inserta si Outlook no la puso ya en el Forward() -- ver _firma_respuesta.
    f.HTMLBody = _cuerpo_html(cuerpo, opciones) + _firma_respuesta(f) + (f.HTMLBody or "")
    quitados = quitar_destinatarios(f, quitar)
    fuera = f"  [fuera: {', '.join(quitados)}]" if quitados else ""
    politicas.con_cuerpo("reenviar", f, opciones)
    fuera += "".join("  " + n for n in politicas.despues_de_armar("reenviar", f, opciones))
    _logo_inline(f)
    from .redaccion import agregar_adjunto            # tolera rutas de 260+ caracteres
    for a in _lista(attachments):
        agregar_adjunto(f, a)
    if send:
        # guarda POR CODIGO (misma que `redaccion --send`; ver responder)
        from .redaccion import confirmar_despacho_item
        confirmar_despacho_item(f)
        destino, asunto = f.To, f.Subject   # antes del Send: despues el item ya no es accesible
        f.Send()
        return f">> REENVIADO a {destino}: {asunto}{fuera}"
    if draft:
        f.Save()
        return f">> reenvio en BORRADORES: {f.Subject}{fuera}"
    f.Save()           # queda en Borradores aunque cierres la ventana (no se pasa por alto)
    # ventana no-modal para revisar y dar Enviar, con watchdog (ver ventana)
    outlook_ui.mostrar(f, aviso=f">> reenvio guardado en BORRADORES (revisalo en Outlook): {f.Subject}{fuera}")
    return f">> reenvio en BORRADORES y ABIERTO en ventana (revisa y dale Enviar): {f.Subject}{fuera}"


def _lista(x):
    if x is None:
        return []
    if isinstance(x, str):
        return [s.strip() for s in x.split(",") if s.strip()] if "," in x else [x]
    return list(x)


def _direcciones(x):
    """Destinatarios normalizados (';' o ',' como separador de entrada). Casa unica del criterio:
    redaccion._direcciones -- import lazy, como el resto de los cruces entre estos modulos.
    Lo que se le asigna a un campo de Outlook (To/CC) se junta con '; ', nunca con ','."""
    from .redaccion import _direcciones as _d
    return _d(x)


# ----------------------------- CLI ------------------------------------------


def _papelera_de(it, ns):
    """La Papelera del archivo de datos del propio mail (la de una casilla secundaria es otra que la del perfil)."""
    try:
        return it.Parent.Store.GetDefaultFolder(3)
    except Exception:
        return ns.GetDefaultFolder(3)


def _es_respuesta_en_linea(error):
    """El error con que Outlook rehúsa `Move()` sobre un borrador de respuesta en línea (y no otro cualquiera)."""
    s = str(error).lower()
    return "respuesta en l" in s or "inline response" in s


def _fuera_de_las_papeleras(it, papeleras):
    """True solo si se puede leer la carpeta del item y no es una Papelera: `Delete()` sobre algo que ya está en
    Elementos eliminados lo borra para siempre. Ante la duda, False."""
    try:
        return it.Parent.EntryID not in papeleras
    except Exception:
        return False


def borrar(entry_id):
    """Manda un mail a la Papelera de su casilla. Nunca borra para siempre: un mail que ya está en la Papelera se
    rehúsa (`Delete()` ahí lo eliminaría sin vuelta). Un borrador de respuesta en línea no acepta `Move()`: ese
    va con `Delete()`, que en Outlook es mandarlo a la Papelera. Devuelve {asunto, carpeta, entry_id}."""
    ns = _ns()
    it = _por_id(entry_id)
    asunto = it.Subject or ""
    papelera = _papelera_de(it, ns)
    papeleras = {papelera.EntryID}
    try:
        papeleras.add(ns.GetDefaultFolder(3).EntryID)
    except Exception:
        pass
    try:
        origen = it.Parent.EntryID
    except Exception:
        raise RuntimeError("no se pudo leer la carpeta del mail: no se toca (podría estar ya en la Papelera)")
    if origen in papeleras:
        raise RuntimeError("el mail ya está en la Papelera: vaciarla queda en manos de la persona")
    try:
        movido = it.Move(papelera)
    except Exception as e:
        if _es_respuesta_en_linea(e) and _fuera_de_las_papeleras(it, papeleras):
            it.Delete()
            return {"asunto": asunto, "carpeta": papelera.Name, "entry_id": None}
        raise
    try:
        nuevo_id = movido.EntryID
    except Exception:
        nuevo_id = None
    return {"asunto": asunto, "carpeta": papelera.Name, "entry_id": nuevo_id}


def marcar(entry_id):
    """Pone la bandera (la inversa de `desmarcar`). Devuelve {asunto, flagueado} releyendo el item."""
    it = _por_id(entry_id)
    asunto = it.Subject or ""
    try:
        it.MarkAsTask(0)          # olMarkToday
    except Exception:
        it.FlagStatus = FLAG_MARCADO
    it.Save()
    it = _por_id(entry_id)
    return {"asunto": asunto, "flagueado": _meta(it)["flagueado"]}


def abrir(entry_id):
    """Abre un mail o un borrador en su ventana, con la vigilancia de `ventana.mostrar`."""
    it = _por_id(entry_id)
    asunto = it.Subject or ""
    outlook_ui.mostrar(it, aviso=f">> Outlook no abrió la ventana; el mail sigue ahí: {asunto}", codigo=1)
    return f">> abierto en ventana: {asunto}"


from ..cli import _cuerpo_cli, _print_filas, _validar_copia  # noqa: E402,F401  (los nombres de siempre)


def _main(argv=None):
    from ..cli import main
    return main(argv, cliente="outlook", programa="outlook_read")


if __name__ == "__main__":
    _main()
