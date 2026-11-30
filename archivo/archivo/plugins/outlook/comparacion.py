"""Proveedor `outlook` de `archivo.comparacion/1` (CONTRATO §2.3): lo que difiere entre un `.eml` del árbol y lo que
Outlook guardó en el archivo de datos regenerado sin que sea una pérdida.

Las reglas son las de la herramienta en uso: TNEF, convocatorias (`IPM.Schedule.Meeting.*`), avisos de entrega
(`REPORT.*`), las formas de dirección que deja `readpst`, los adjuntos que Outlook suma, las carpetas por defecto del
archivo de datos nuevo. Las tres reglas del motor (`sin_fecha`, `remitente_sin_direccion`, `cuerpo_alternativo_mime`)
las decide `verificar_par` en su lugar de siempre, porque el orden de la lista es el de `detalle` en
`comparacion.json`; sus descripciones las da el motor.

Las funciones del motor (`_dir`, `_dirs`, `cuerpo_distinto`) se buscan en `archivo.reconstruir` al llamarlas (R2).
Importar este módulo no tiene efectos: la configuración se lee al usarla.
"""
import collections

from archivo import config
from archivo.nucleo import headers

nombre = "outlook"

#: Las reglas de Outlook, en el orden en que se evalúan.
REGLAS = {
    "fecha_offset_abreviado": "el Date original termina en zona abreviada (+HH/-HH); el PST coincide al interpretarla en horas",
    "remitente_organizador_convocatoria": "en una convocatoria reenviada Outlook expone el ORGANIZER del VEVENT original como remitente",
    "convocatoria": "text/calendar pasa a IPM.Schedule.Meeting.* y la parte calendar deja de ser adjunto "
                    "(los demás adjuntos sí se comparan)",
    "tnef": "winmail.dat: Outlook lo desarma en sus adjuntos",
    "aviso_entrega": "un aviso de entrega (REPORT.*) no expone estado de enviado, remitente ni destinatarios",
    "direcciones_readpst": "Outlook tomó literal una forma de readpst ('a@x', a@x <a@x>, sin @): coincide al "
                           "normalizar los dos lados con el mismo parser",
    "adjuntos_extra_pst": "el PST lista adjuntos que el .eml no nombra (imágenes inline sin nombre); los del .eml "
                          "están todos",
    "carpeta_por_defecto_pst": "carpeta por defecto del PST nuevo, vacía, que el árbol no trae",
    "asunto_convocatoria": "convocatoria (IPM.Schedule.Meeting.*): Outlook le pone de asunto el SUMMARY del "
                           "iCalendar, no el Subject; coincide con el SUMMARY decodificado del .eml",
    "direccion_invalida_original": "una dirección del To/Cc del .eml no es RFC válida (mal escrita en el original) "
                                   "y el PST guardó su forma compacta; todas las demás coinciden",
    "cuerpo_aviso_entrega": "aviso de entrega (REPORT.*): Outlook arma su propio texto del informe; los dos tienen "
                            "cuerpo, solo difiere el largo",
    "cuerpo_convocatoria": "convocatoria (IPM.Schedule.Meeting.*): Outlook le suma al cuerpo los datos de la reunión; "
                           "los dos tienen cuerpo, solo difiere el largo",
}

# Cuerpo (huella `huella_cuerpo`: palabras sin URL). Desvío: vacío de un lado y no del otro, o largos muy distintos:
# el menor < cuerpo_ratio del mayor Y más de cuerpo_dif_min palabras de diferencia. Calibrado contra un archivo de
# datos original de miles de pares: casi todos con razón >= 0,75, y los vacío-contra-lleno eran exactamente los
# cuerpos que perdía `readpst -b`.
cuerpo_ratio = 0.5
cuerpo_dif_min = 20
_CALENDARIO = (".ics", ".vcs")


def reglas():
    """Nombre de regla -> descripción, en el orden en que se evalúan (se suman a las del motor)."""
    return dict(REGLAS)


def decodificar_asunto(valor):
    """El asunto como lo muestra Outlook (alimenta `asunto_sha1` de `esperado.json`)."""
    return headers.decodificar_como_cliente(valor)


def carpetas_sistema():
    """Las carpetas que Outlook crea solo y que el árbol no trae (`outlook.carpetas_sistema`)."""
    return set(config.valor("outlook.carpetas_sistema"))


def _es_convocatoria(p):
    return (p.get("clase") or "").upper().startswith("IPM.SCHEDULE.MEETING")


def _asunto_de_convocatoria(e, p):
    """El PST tomó como asunto el SUMMARY (decodificado) del calendario del .eml: solo en una convocatoria."""
    return _es_convocatoria(p) and p.get("asunto_sha1") in (e.get("asunto_convocatoria_sha1") or ())


def emparejar_extra(esperados, del_cliente, libres_e, libres_c):
    """La pasada de Outlook: una convocatoria sin Message-ID cuyo asunto en el PST es el SUMMARY se empareja por
    (SUMMARY, fecha), uno a uno. Devuelve `[(i_esperado, i_cliente, "convocatoria_fecha")]`."""
    cands_e = {}
    for ie in sorted(libres_e):
        e = esperados[ie]
        if e.get("fecha_utc") and e.get("asunto_convocatoria_sha1"):
            cands_e[ie] = [ip for ip in sorted(libres_c) if del_cliente[ip].get("fecha_utc") == e["fecha_utc"]
                           and _asunto_de_convocatoria(e, del_cliente[ip])]
    por_ip = collections.Counter(ip for cs in cands_e.values() for ip in cs)
    return [(ie, cs[0], "convocatoria_fecha") for ie, cs in cands_e.items() if len(cs) == 1 and por_ip[cs[0]] == 1]


def _direccion_invalida_original(e, para_e, para_p):
    """Lo que sobra en el PST es la forma compacta de un To/Cc del .eml que NO es una dirección RFC válida
    (`para_invalidas`), y no falta ninguna: nunca perdona una dirección válida distinta."""
    from archivo import reconstruir as _r
    extra = para_p - para_e
    invalidas = set(e.get("para_invalidas") or ())
    # Una forma como <mailto:a@x.test> es inválida en To/Cc; Outlook puede guardarla literal.
    # Normalizar también esa evidencia con el MISMO parser, conservando las formas compactas previas.
    invalidas |= _r._dirs(invalidas)[0]
    return bool(extra) and not (para_e - para_p) and extra <= invalidas


def _verificar_cuerpo(e, p, clase):
    """Huella del cuerpo del mensaje y de sus mensajes adjuntos del primer nivel (`cuerpos_adjuntos` contra las
    filas `embebido` de nivel 0 del PST, ordenados por largo de los dos lados; con otra cantidad, solo cuántos
    vacíos hay de cada lado)."""
    from archivo import reconstruir as _r
    res = []
    pc = p.get("cuerpo")
    dif = _r.cuerpo_distinto((e["cuerpo"] or {}).get("palabras", 0), None if pc is None else pc.get("palabras"))
    if dif == "largo" and any(
            x.get("palabras", 0) > 0 and _r.cuerpo_distinto(x["palabras"], pc.get("palabras")) is None
            for x in e.get("cuerpos_alternativos") or ()):
        res.append(("cuerpo", "cuerpo_alternativo_mime"))
    elif dif == "largo" and clase.startswith("REPORT."):
        res.append(("cuerpo", "cuerpo_aviso_entrega"))
    elif dif == "largo" and clase.startswith("IPM.SCHEDULE.MEETING"):
        res.append(("cuerpo", "cuerpo_convocatoria"))
    elif dif:
        res.append(("cuerpo", None))
    emb_e = [x.get("palabras", 0) for x in e.get("cuerpos_adjuntos") or ()]
    emb_p = [None if a["cuerpo"] is None else a["cuerpo"].get("palabras")       # sin la clave: no se pudo abrir
             for a in p.get("adjuntos") or () if a.get("embebido") and not a.get("nivel") and "cuerpo" in a]
    if len(emb_e) == len(emb_p):
        # ordenados: el orden de los adjuntos en el PST no tiene por qué ser el del .eml
        if any(_r.cuerpo_distinto(x, y) for x, y in zip(sorted(emb_e), sorted(emb_p, key=lambda v: -1 if v is None else v))):
            res.append(("cuerpo_adjunto", None))
    elif sum(1 for x in emb_e if not x) != sum(1 for y in emb_p if not y):
        res.append(("cuerpo_adjunto", None))
    return res


def verificar_par(e, p):
    """[(campo, regla o None)] de lo que no coincide entre un ítem esperado y su par del PST (None = desvío)."""
    from archivo import reconstruir as _r
    res = []
    if e.get("asunto_sha1") != p.get("asunto_sha1"):
        res.append(("asunto", "asunto_convocatoria" if _asunto_de_convocatoria(e, p) else None))
    if not e.get("fecha_utc"):
        if p.get("fecha_utc") != e.get("fecha_utc"):
            res.append(("fecha", "sin_fecha"))
    elif p.get("fecha_utc") != e["fecha_utc"]:
        res.append(("fecha", "fecha_offset_abreviado" if p.get("fecha_utc")
                    and p["fecha_utc"] == e.get("fecha_offset_abreviado") else None))
    clase = (p.get("clase") or "").upper()
    aviso = clase.startswith("REPORT.")          # un aviso de entrega no expone remitente/destinatarios ni Sent
    de_e = _r._dir(e.get("de"))[0]
    de_p, lim_de = _r._dir(p.get("de"))
    if de_e is None:
        res.append(("remitente", "remitente_sin_direccion"))       # no hay contra qué verificarlo: se dice
    elif de_p != de_e:
        regla = "aviso_entrega" if aviso and de_p is None else None
        if _es_convocatoria(p) and de_p and de_p in (e.get("organizadores_calendario") or ()):
            regla = "remitente_organizador_convocatoria"
        res.append(("remitente", regla))
    elif lim_de:
        res.append(("remitente", "direcciones_readpst"))
    para_e = _r._dirs(e.get("para"))[0]
    para_p, lim_para = _r._dirs(p.get("para"))
    if para_p != para_e:
        if aviso and not para_p:
            res.append(("destinatarios", "aviso_entrega"))
        elif _direccion_invalida_original(e, para_e, para_p):
            res.append(("destinatarios", "direccion_invalida_original"))
        else:
            res.append(("destinatarios", None))
    elif lim_para:
        res.append(("destinatarios", "direcciones_readpst"))
    if p.get("sent") is not True:
        res.append(("enviado", "aviso_entrega" if p.get("sent") is None and aviso else None))
    if p.get("unsent"):
        res.append(("sin_enviar", None))
    esp_sha = collections.Counter(a["sha256"] for a in e.get("adjuntos") or ())
    pst_sha = collections.Counter(a["sha256"] for a in p.get("adjuntos") or ()
                                  if a.get("sha256") and not a.get("embebido"))
    faltan = esp_sha - pst_sha
    if faltan:
        faltantes = [a for a in e.get("adjuntos") or () if a["sha256"] in faltan]
        nombres = [(a.get("nombre") or "").lower() for a in faltantes]
        if clase.startswith("IPM.SCHEDULE.MEETING") and all(n == "" or n.endswith(_CALENDARIO) for n in nombres):
            res.append(("adjuntos", "convocatoria"))
        elif all(n == "winmail.dat" for n in nombres):
            res.append(("adjuntos", "tnef"))
        else:
            res.append(("adjuntos", None))
    if pst_sha - esp_sha:
        res.append(("adjuntos_extra", "adjuntos_extra_pst"))
    if "cuerpo" in e and "cuerpo" in p:       # sin la huella de algún lado lo dice comparar_huellas (motivo)
        res.extend(_verificar_cuerpo(e, p, clase))
    return res
