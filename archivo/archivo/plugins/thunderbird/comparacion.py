"""Proveedor `thunderbird` de `archivo.comparacion/1` (CONTRATO §2.3): lo que difiere entre un `.eml` del árbol y lo
que Thunderbird guardó al importarlo.

Thunderbird guarda el `.eml` tal cual, y sus huellas (`mail huellas`) salen del mismo cálculo que `esperado.json`
(`mail.huella_eml`, en paridad con el del motor). Por eso no hay reglas sobre el mensaje: toda diferencia en asunto,
fecha, remitente, destinatarios, adjuntos o cuerpo es un desvío. La única regla es de carpeta: una carpeta por defecto
de la casilla (Entrada, Papelera, Enviados…), vacía, que el árbol no trae; el motor la anota con el nombre de siempre,
`carpeta_por_defecto_pst`, y la comparación da su descripción. Lo que Thunderbird deduce de la carpeta y no del mensaje
(enviado, sin enviar) no se compara. Las tres reglas del motor (`sin_fecha`, `remitente_sin_direccion`,
`cuerpo_alternativo_mime`) las decide `verificar_par` en su lugar de siempre. Las carpetas por defecto las marca
`mail huellas` (`por_defecto`), así que `carpetas_sistema` queda vacío.

Las funciones del motor (`_dir`, `_dirs`, `cuerpo_distinto`) se buscan en `archivo.reconstruir` al llamarlas (R2).
Importar este módulo no tiene efectos.
"""
import collections

nombre = "thunderbird"

# Cuerpo: el mismo `.eml` da la misma huella; cualquier diferencia de largo es un desvío.
cuerpo_ratio = 1.0
cuerpo_dif_min = 0


#: La regla de Thunderbird, con el nombre con que la anota el motor (es el de `comparacion.json`).
REGLAS = {
    "carpeta_por_defecto_pst": "carpeta por defecto de la casilla de Thunderbird, vacía, que el árbol no trae",
}


def reglas():
    """Las reglas de Thunderbird: solo la de la carpeta por defecto vacía."""
    return dict(REGLAS)


def decodificar_asunto(valor):
    """El asunto como lo decodifica `mail huellas` en Thunderbird (alimenta `asunto_sha1` de `esperado.json`)."""
    from mail import huella_eml
    return huella_eml.decodificar_asunto(valor)


def carpetas_sistema():
    """Las marca `mail huellas` con `por_defecto`: nada que sumar por nombre."""
    return set()


def emparejar_extra(esperados, del_cliente, libres_e, libres_c):
    """Thunderbird no arma ningún mail distinto del `.eml`: sin pasada propia."""
    return []


def _verificar_cuerpo(e, p):
    from archivo import reconstruir as _r
    res = []
    pc = p.get("cuerpo")
    dif = _r.cuerpo_distinto((e["cuerpo"] or {}).get("palabras", 0), None if pc is None else pc.get("palabras"))
    if dif == "largo" and any(
            x.get("palabras", 0) > 0 and _r.cuerpo_distinto(x["palabras"], pc.get("palabras")) is None
            for x in e.get("cuerpos_alternativos") or ()):
        res.append(("cuerpo", "cuerpo_alternativo_mime"))
    elif dif:
        res.append(("cuerpo", None))
    emb_e = sorted(x.get("palabras", 0) for x in e.get("cuerpos_adjuntos") or ())
    emb_p = sorted(-1 if a["cuerpo"] is None else a["cuerpo"].get("palabras", 0)
                   for a in p.get("adjuntos") or () if a.get("embebido") and not a.get("nivel") and "cuerpo" in a)
    if emb_e != emb_p:
        res.append(("cuerpo_adjunto", None))
    return res


def verificar_par(e, p):
    """[(campo, regla o None)] de lo que no coincide entre un ítem esperado y su par de Thunderbird (None = desvío)."""
    from archivo import reconstruir as _r
    res = []
    if e.get("asunto_sha1") != p.get("asunto_sha1"):
        res.append(("asunto", None))
    if not e.get("fecha_utc"):
        if p.get("fecha_utc") != e.get("fecha_utc"):
            res.append(("fecha", "sin_fecha"))
    elif p.get("fecha_utc") != e["fecha_utc"]:
        res.append(("fecha", None))
    de_e = _r._dir(e.get("de"))[0]
    if de_e is None:
        res.append(("remitente", "remitente_sin_direccion"))
    elif _r._dir(p.get("de"))[0] != de_e:
        res.append(("remitente", None))
    if _r._dirs(p.get("para"))[0] != _r._dirs(e.get("para"))[0]:
        res.append(("destinatarios", None))
    esp_sha = collections.Counter(a["sha256"] for a in e.get("adjuntos") or ())
    # `adjuntos` del .eml es la lista plana, a cualquier profundidad: se compara con todas las filas que no son un
    # mensaje adjunto, de cualquier nivel.
    cli_sha = collections.Counter(a["sha256"] for a in p.get("adjuntos") or ()
                                  if a.get("sha256") and not a.get("embebido"))
    if esp_sha - cli_sha:
        res.append(("adjuntos", None))
    if cli_sha - esp_sha:
        res.append(("adjuntos_extra", None))
    if "cuerpo" in e and "cuerpo" in p:       # sin la huella de algún lado lo dice comparar_huellas (motivo)
        res.extend(_verificar_cuerpo(e, p))
    return res
