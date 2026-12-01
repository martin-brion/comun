r"""reemplazar.py - reemplaza en el store los .eml guardados SIN cuerpo por su versión re-parseada CON cuerpo.

Por qué: hasta el 261002 el parser corría `readpst -b`, que descarta el RTF comprimido de Outlook; los ítems que
Outlook guarda solo como RTF quedaron en el store sin cuerpo (en un lote real: decenas de mails y de mensajes adjuntos). Un
re-parseo con el parser actual los trae con cuerpo, pero `ingerir.py` los descarta como duplicados (misma clave):
este verbo es el camino explícito para cambiarlos.

Qué hace (ensayo por defecto; contrato en CONTRATO §6):
  1. Lee el registro del store (bajo el lock con --aplicar) y recorre el `<lote>.tar` NUEVO en streaming. Solo mira
     los .eml donde el parser derivó algo del RTF (header de parte `X-Correo-Archivo-Cuerpo`) y cuya clave ya está
     en el registro (primera ocurrencia de cada clave, como la ingesta).
  2. Candidato = el guardado NO tiene cuerpo y el nuevo SÍ (`cuerpo`), o lo mismo en un mensaje adjunto con la misma
     cantidad de mensajes adjuntos y ninguno que empeore (`cuerpo_adjunto`). Y además el resto es igual: el nuevo
     sin lo derivado (`rtf_cuerpo.sin_derivados`) es byte a byte el guardado (`exacto`: misma semilla de readpst), o
     al menos coinciden los headers (salvo el boundary del Content-Type), la clave y los adjuntos por SHA-256, del
     mensaje y de cada mensaje adjunto (`estructural`). Una convocatoria difiere además en el `DTSTAMP` de sus partes
     `text/calendar` (readpst escribe ahí la hora del parseo): se le pone el del guardado y tiene que quedar `exacto`
     (`dtstamp_del_guardado`). Si no, queda rechazado con su motivo.
  3. `--aplicar`: por cada candidato relee que el guardado siga teniendo su SHA-256, escribe el nuevo en el MISMO
     archivo (escritura atómica: `.parcial` + replace, hereda la ACL del bucket) y relee su SHA-256; al final suma
     cada reemplazo hecho a la tabla `reemplazos` del registro (clave, lote, regla, sha256 previo y nuevo, fecha) y
     publica el registro releído. Las filas de `mensajes` del registro no cambian (misma clave, mismo archivo).
  4. Deja en `--trabajo`: `reemplazo.json` (la conciliación: cada reemplazo con la regla `cuerpo_recuperado_rtf` y
     cada rechazo con su motivo; sin contenido) e `indice_cuerpos.jsonl` (el cuerpo nuevo de cada fila del índice
     que cambia: lo publica `vistas.py --incremental --cuerpos`, con el lock de la sesión).

Solo para lotes de PST (`fuente: "pst"`) de un parser que ya conserva el RTF (`cuerpo_rtf` en lote.json): la captura
viva no pasa por readpst.

Uso:
    python -m archivo reemplazar --tar "<lote nuevo>.tar" --store "<raíz del store>" --trabajo "<dir local>"
    python -m archivo reemplazar ... --aplicar          # con el ensayo revisado y el OK de quien aprueba
"""
import argparse
import datetime
import email
import email.policy
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

from . import ingerir, textos
from .nucleo import headers, lock_store, store_fs
from .plugins.pst import rtf_cuerpo  # casa única de lo que se deriva del RTF y de cómo sacarlo

HERE = Path(__file__).resolve().parent

REGLA = "cuerpo_recuperado_rtf"


def _msg(datos):
    return email.message_from_bytes(datos, policy=email.policy.compat32)


def _hay(msg):
    return headers.texto_cuerpo_propio(msg)[0]


def _headers_sin_boundary(msg):
    out = []
    for k, v in msg.items():
        if k.lower() == "content-type":
            out.append((k.lower(), msg.get_content_type()))
        else:
            out.append((k.lower(), headers._a_texto(v)))
    return out


def _adjuntos(msg):
    return sorted((a["nombre"], a["sha256"]) for a in headers.adjuntos(msg, con_sha256=True))


def _hojas(msg):
    """(tipo, nombre, SHA-256 del contenido decodificado) de cada parte hoja, en orden, sin bajar a los mensajes
    adjuntos (se comparan aparte): también las inline sin nombre (un text/calendar), que `_adjuntos` no ve."""
    out, pila = [], [msg]
    while pila:
        p = pila.pop(0)
        if p.get_content_type() == "message/rfc822":
            continue
        if p.is_multipart():
            pila[0:0] = p.get_payload()
            continue
        out.append((p.get_content_type(), p.get_filename() or "", _sha(p.get_payload(decode=True) or b"")))
    return out


def _igual_estructural(viejo, nuevo_sd):
    """Mismos headers (salvo el boundary), mismas hojas (tipo, nombre y SHA-256 de cada parte, adjunto o inline) y
    mismos adjuntos, y lo mismo en cada mensaje adjunto: solo pueden cambiar los boundaries."""
    def igual(a, b):
        return (_headers_sin_boundary(a) == _headers_sin_boundary(b) and _adjuntos(a) == _adjuntos(b)
                and _hojas(a) == _hojas(b))
    if not igual(viejo, nuevo_sd):
        return False
    ev, en = headers.mensajes_adjuntos(viejo), headers.mensajes_adjuntos(nuevo_sd)
    return len(ev) == len(en) and all(igual(a, b) for a, b in zip(ev, en))


def evaluar(datos_viejo, datos_nuevo, clave):
    """(motivo, exacto) si el nuevo reemplaza al viejo; (None, motivo de rechazo) si no. Sin contenido."""
    viejo, nuevo = _msg(datos_viejo), _msg(datos_nuevo)
    base, mid = ingerir.clave_de(viejo)
    variante = (ingerir.clave_variante_message_id(mid, ingerir.firma_message_id(viejo, datos_viejo))
                if mid else None)
    if clave not in (base, variante):
        return None, "clave_distinta_en_store"
    hv, hn = _hay(viejo), _hay(nuevo)
    if hv and not hn:
        return None, "el_nuevo_pierde_cuerpo"
    ev, en = headers.mensajes_adjuntos(viejo), headers.mensajes_adjuntos(nuevo)
    if len(ev) != len(en):
        return None, "otra_cantidad_de_mensajes_adjuntos"
    pares = [(_hay(a), _hay(b)) for a, b in zip(ev, en)]
    if any(a and not b for a, b in pares):
        return None, "un_mensaje_adjunto_pierde_cuerpo"
    if not hv and hn:
        motivo = "cuerpo"
    elif any(not a and b for a, b in pares):
        motivo = "cuerpo_adjunto"
    else:
        return None, "sin_mejora"
    sd = rtf_cuerpo.sin_derivados(datos_nuevo)
    if sd == datos_viejo:
        return motivo, True
    if _igual_estructural(viejo, _msg(sd)):
        return motivo, False
    return None, "distinto_fuera_del_cuerpo"


def _sha(datos):
    return hashlib.sha256(datos).hexdigest()


_DTSTAMP = re.compile(rb"(?m)^DTSTAMP(?:;[^:\r\n]*)?:[^\r\n]*")


def conservar_dtstamp(nuevo, viejo):
    """El nuevo con las líneas `DTSTAMP` del guardado, en el mismo orden, o None si no hay nada que conservar (sin
    DTSTAMP, otra cantidad, o ya iguales). En una convocatoria readpst escribe como DTSTAMP la HORA DEL PARSEO (no un
    dato del mail): dos parseos del mismo PST difieren solo ahí. Quien llama vuelve a exigir que el resultado, sin lo
    derivado, sea byte a byte el guardado: si había cualquier otra diferencia, sigue rechazado."""
    dn, dv = _DTSTAMP.findall(nuevo), _DTSTAMP.findall(viejo)
    if not dn or len(dn) != len(dv) or dn == dv:
        return None
    lineas = iter(dv)
    return _DTSTAMP.sub(lambda _m: next(lineas), nuevo)


def planear(tar, store, registro):
    """Recorre el tar y arma el plan contra `registro` ({clave: fila}) y los archivos del store. Devuelve
    {"lote_json", "candidatos": [...], "rechazados": [...], "totales": {...}} -- los candidatos llevan los bytes
    nuevos en "_datos" (no salen a ningún JSON)."""
    candidatos, rechazados, vistos = [], [], set()
    tot = {"emls": 0, "con_derivado_rtf": 0, "no_en_registro": 0, "repetidos": 0, "sin_mejora": 0}
    with ingerir._lote_en_streaming(tar) as (crudos, tf, it):
        lote_json = json.loads(crudos["lote.json"])
        mensajes = [json.loads(x) for x in crudos["mensajes.jsonl"].decode("utf-8").split("\n") if x.strip()]
        meta_de = {m["archivo"]: m for m in mensajes}
        for miembro in it:
            meta = meta_de.get(miembro.name)
            if meta is None or meta.get("bytes") is None:
                continue
            tot["emls"] += 1
            datos = tf.extractfile(miembro).read()
            if rtf_cuerpo.MARCA not in datos:
                continue
            tot["con_derivado_rtf"] += 1
            msg = _msg(datos)
            clave, _mid = ingerir.clave_de(msg, meta.get("message_id"))
            if _mid:
                variante = ingerir.clave_variante_message_id(_mid, ingerir.firma_message_id(msg, datos))
                if variante in registro:
                    clave = variante
            if clave in vistos:
                tot["repetidos"] += 1
                continue
            vistos.add(clave)
            fila = registro.get(clave)
            if fila is None:
                tot["no_en_registro"] += 1
                continue
            ruta = store_fs.en_raiz(store, fila["archivo"])
            if not ruta.is_file():
                rechazados.append({"clave": clave, "archivo": fila["archivo"], "motivo": "falta_en_store"})
                continue
            viejo = ruta.read_bytes()
            motivo, detalle = evaluar(viejo, datos, clave)
            if detalle == "sin_mejora":            # el guardado ya tenía cuerpo (p. ej. RTF conservado): nada que hacer
                tot["sin_mejora"] = tot.get("sin_mejora", 0) + 1
                continue
            dtstamp = False
            if detalle == "distinto_fuera_del_cuerpo":
                con_dtstamp = conservar_dtstamp(datos, viejo)
                if con_dtstamp is not None:
                    motivo2, detalle2 = evaluar(viejo, con_dtstamp, clave)
                    if motivo2 is not None and detalle2 is True:      # solo si queda EXACTO
                        datos, motivo, detalle, dtstamp = con_dtstamp, motivo2, detalle2, True
                        msg = _msg(datos)
            if motivo is None:
                rechazados.append({"clave": clave, "archivo": fila["archivo"], "motivo": detalle})
                continue
            fecha = ingerir._fecha_utc(headers.valor_header(msg, "Date"))
            cuerpo_nuevo, cuerpo_viejo = headers.cuerpo_texto(msg), headers.cuerpo_texto(_msg(viejo))
            candidatos.append({
                "clave": clave, "archivo": fila["archivo"], "motivo": motivo, "regla": REGLA, "exacto": detalle,
                "dtstamp_del_guardado": dtstamp,
                "carpeta_tar": meta.get("carpeta"), "sha256_previo": _sha(viejo), "bytes_previo": len(viejo),
                "sha256_nuevo": _sha(datos), "bytes_nuevo": len(datos),
                "indice_cambia": cuerpo_nuevo != cuerpo_viejo,
                "_datos": datos,
                "_indice": {"clave": clave, "anio": int(fecha[:4]) if fecha else None, "area": fila["area"],
                            "bucket": fila["bucket"], "archivo": fila["archivo"], "identidades": fila["identidades"],
                            "cuerpo": cuerpo_nuevo},
            })
    tot.update(candidatos=len(candidatos), rechazados=len(rechazados),
               por_motivo={m: sum(1 for c in candidatos if c["motivo"] == m) for m in ("cuerpo", "cuerpo_adjunto")},
               exactos=sum(1 for c in candidatos if c["exacto"]),
               dtstamp_del_guardado=sum(1 for c in candidatos if c["dtstamp_del_guardado"]))
    return {"lote_json": lote_json, "candidatos": candidatos, "rechazados": rechazados, "totales": tot}


def aplicar(plan, store, trabajo, registro_base, registro_publicado, lote, lock=None, ahora=None):
    """Escribe cada candidato sobre su archivo (releyendo antes y después) y publica el registro (`registro_base`, la
    copia leída bajo el lock, + la historia nueva). Devuelve la lista de reemplazos hechos (filas de la tabla
    `reemplazos`). Lo hecho queda en el registro aunque una escritura del medio falle (finally)."""
    fecha = (ahora or datetime.datetime.now(datetime.timezone.utc)).isoformat(timespec="seconds")
    hechos = []
    try:
        for i, c in enumerate(plan["candidatos"]):
            ruta = store_fs.en_raiz(store, c["archivo"])
            if store_fs.sha256_archivo(ruta) != c["sha256_previo"]:
                c["aplicado"], c["error"] = False, "el archivo del store cambió desde el ensayo"
                continue
            ingerir._escribir_archivo(ruta, c["_datos"])
            c["aplicado"] = True
            c["releido"] = store_fs.sha256_archivo(ruta) == c["sha256_nuevo"]
            if not c["releido"]:
                raise RuntimeError(f"{c['archivo']}: escrito pero no relee su SHA-256")
            hechos.append({"clave": c["clave"], "lote": lote, "regla": REGLA, "sha256_previo": c["sha256_previo"],
                           "sha256_nuevo": c["sha256_nuevo"], "fecha": fecha})
            if lock is not None and (i + 1) % ingerir.REFRESCO_LOCK == 0:
                lock.refrescar()
    finally:
        if hechos:
            filas = ingerir.registro_leer(registro_base)
            previos = ingerir.registro_leer_reemplazos(registro_base)
            local = Path(trabajo) / "registro.sqlite"
            ingerir.registro_escribir(local, filas, previos + hechos)
            datos = local.read_bytes()
            ingerir.publicar_registro(store, datos, lock)
            if store_fs.sha256_archivo(registro_publicado) != _sha(datos):
                raise RuntimeError("el registro publicado no relee igual")
    return hechos


def _salidas(plan, a, registro_sha, hechos=None):
    trabajo = Path(a.trabajo)
    publicos = [{k: v for k, v in c.items() if not k.startswith("_")} for c in plan["candidatos"]]
    lj = plan["lote_json"]
    doc = {"lote": lj.get("lote"), "tar": {"archivo": str(Path(a.tar).resolve()), "sha256_origen": lj.get("sha256_origen"),
                                         "generado": lj.get("generado"), "cuerpo_rtf": lj.get("cuerpo_rtf")},
           "store": str(a.store), "registro_sha256": registro_sha, "aplicar": bool(a.aplicar),
           "regla": {REGLA: "el .eml guardado no tenía cuerpo (readpst -b descartaba el RTF de Outlook) y el "
                            "re-parseo lo trae; todo lo demás igual (exacto o estructural; en una convocatoria, "
                            "exacto conservando el DTSTAMP del guardado: readpst pone ahí la hora del parseo)"},
           "totales": dict(plan["totales"], aplicados=len(hechos or ())), "reemplazos": publicos,
           "rechazados": plan["rechazados"]}
    with open(trabajo / "reemplazo.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=True)
    with open(trabajo / "indice_cuerpos.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for c in plan["candidatos"]:
            if c["indice_cambia"] and (not a.aplicar or c.get("aplicado")):
                fh.write(json.dumps(c["_indice"], ensure_ascii=False, sort_keys=True) + "\n")
    return doc


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tar", required=True, help="<lote>.tar del parser nuevo (con cuerpo_rtf en lote.json)")
    ap.add_argument("--store", required=True, help=textos.t("reemplazar.ayuda_store"))
    ap.add_argument("--trabajo", required=True, help="carpeta LOCAL de salida (se crea si no existe)")
    ap.add_argument("--aplicar", action="store_true", help="escribe al store (default: ensayo)")
    ap.add_argument("--permitir-store-local", action="store_true",
                    help="acepta una copia local del store (ensayo o pruebas; nunca el store de verdad)")
    a = ap.parse_args(argv)

    motivo = store_fs.validar_raiz(a.store, a.permitir_store_local)
    if motivo:
        sys.exit(f"reemplazar.py: --store {motivo}")
    trabajo = Path(a.trabajo)
    trabajo.mkdir(parents=True, exist_ok=True)
    registro_publicado = Path(a.store) / "_log" / "registro.sqlite"
    if not registro_publicado.is_file():
        sys.exit(f"reemplazar.py: no hay registro en {registro_publicado}")
    if not a.aplicar:
        return _correr(a, trabajo, registro_publicado, None)
    try:
        with lock_store.tomar(a.store, proceso="reemplazar.py") as lk:
            return _correr(a, trabajo, registro_publicado, lk)
    except lock_store.LockOcupado as ex:
        sys.exit(f"reemplazar.py: --aplicar rehusado -- {ex}")


def _correr(a, trabajo, registro_publicado, lock):
    copia = trabajo / "registro_base.sqlite"            # se lee una copia: nunca el .sqlite del share abierto
    shutil.copyfile(registro_publicado, copia)
    registro_sha = store_fs.sha256_archivo(copia)
    plan = planear(a.tar, a.store, ingerir.registro_leer(copia))
    lj = plan["lote_json"]
    if lj.get("fuente") != "pst" or not isinstance(lj.get("cuerpo_rtf"), dict):
        sys.exit("reemplazar.py: el tar no es de un parser de PST que conserva el RTF (falta cuerpo_rtf en lote.json): "
                 "re-parsear el .pst con el parser actual")
    hechos = None
    if a.aplicar:
        if store_fs.sha256_archivo(registro_publicado) != registro_sha:
            sys.exit("reemplazar.py: el registro cambió mientras se planeaba: volver a correr")
        hechos = aplicar(plan, a.store, trabajo, copia, registro_publicado, lj.get("lote"), lock=lock)
    doc = _salidas(plan, a, registro_sha, hechos)
    t = doc["totales"]
    print(("OK (aplicado)" if a.aplicar else "OK (ensayo)") + f" -- lote {doc['lote']}")
    print(f"  .eml en el tar: {t['emls']} · con algo derivado del RTF: {t['con_derivado_rtf']} · repetidos {t['repetidos']}"
          f" · no están en el registro: {t['no_en_registro']} · el guardado ya tenía cuerpo: {t['sin_mejora']}")
    print(f"  a reemplazar: {t['candidatos']} ({t['por_motivo']}; exactos {t['exactos']}) · rechazados: {t['rechazados']}"
          + (f" · aplicados y releídos: {t['aplicados']}" if a.aplicar else ""))
    for r in plan["rechazados"]:
        print(f"  - rechazado {r['clave'][:16]}… {r['motivo']}")
    n_idx = sum(1 for l in (trabajo / "indice_cuerpos.jsonl").read_text(encoding="utf-8").split("\n") if l.strip())
    print(f"  filas de índice con cuerpo nuevo: {n_idx}"
          + (" -> vistas.py --incremental --publicar <store> --cuerpos indice_cuerpos.jsonl" if a.aplicar and n_idx else ""))
    print(f"  \U0001F4C1 {trabajo}")
    return 0 if not plan["rechazados"] else 1



def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
