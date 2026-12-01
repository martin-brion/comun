"""Proveedor `thunderbird` de `archivo.destino/1` (CONTRATO §2.3): restaurar el árbol regenerado a una casilla del
Thunderbird de quien lo corre, con `mail importar`, y tomarle las huellas con `mail huellas`.

Trae un verbo propio de `reconstruir`, `thunderbird`: el árbol (`<arbol>/arbol`) a la casilla, ensayo por defecto,
y el registro `thunderbird.json` en la carpeta del árbol (CONTRATO §5.14). Ese registro es lo que `comparar` y
`aprobar` reciben en `--pst`: `huellas` lo lee para saber de qué casilla y raíz tomar las huellas y para traducir las
carpetas de Thunderbird a las del árbol (la `∕` que `importar` puso en lugar de `/`, y la carpeta especial a la que se
fusionó una del árbol).

El adaptador de Thunderbird es el de `mail` (`mail.thunderbird.adaptador`), que habla con el complemento por su
puente; las pruebas lo sustituyen por el Thunderbird simulado de `mail`. Lo del motor se busca en
`archivo.reconstruir` al llamarlo (R2). Importar este módulo no tiene efectos: no abre el puente ni lee la
configuración.
"""
import contextlib
import datetime
import json
import os

nombre = "thunderbird"
origen_huellas = "thunderbird"
capacidades = frozenset({"restaurar", "huellas"})
REGISTRO = "thunderbird.json"
BARRA_EN_NOMBRE = "∕"      # la que `mail importar` pone en lugar de `/` en el nombre de una carpeta


class ErrorThunderbird(Exception):
    """Un problema del destino `thunderbird` que `reconstruir` muestra como «ERROR -- …» (código 2)."""


#: Los errores del destino que `reconstruir` muestra como «reconstruir.py <verbo>: ERROR -- …» (código 2).
errores = (ErrorThunderbird,)


def _r():
    from archivo import reconstruir
    return reconstruir


def _adaptador():
    """El adaptador de Thunderbird de `mail`, con el puente de la instalación (las pruebas lo sustituyen)."""
    from mail.thunderbird import adaptador as tb
    return tb.Adaptador()


@contextlib.contextmanager
def _del_cliente(que):
    """Un error de `mail` (Thunderbird cerrado, una casilla o carpeta que no existe) como error del destino."""
    try:
        yield
    except ErrorThunderbird:
        raise
    except Exception as e:
        raise ErrorThunderbird(f"Thunderbird ({que}): {type(e).__name__}: {e}") from None


def _niveles_raiz(raiz):
    """`--raiz` (la ruta de una carpeta que existe, con `/` entre niveles) como lista de niveles; [] = la raíz."""
    return [n for n in (raiz or "").split("/") if n]


def _ahora():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# =========================================================================================
# thunderbird: el árbol a la casilla
# =========================================================================================

def _importar(arbol_dir, opciones, aplicar, progreso=print):
    """El informe de `mail importar` sobre `<arbol>/arbol`, con la casilla y la raíz de `opciones`."""
    origen = os.path.join(arbol_dir, "arbol")
    if not os.path.isdir(origen):
        raise ErrorThunderbird(f"no hay árbol en {origen}: correr `reconstruir arbol` antes")
    with _del_cliente("importar"):
        return _adaptador().importar(origen, cuenta=getattr(opciones, "cuenta", None),
                                     raiz=getattr(opciones, "raiz", None) or None, aplicar=aplicar,
                                     progreso=lambda n: progreso(f"  importados: {n}…"))


def _registro(arbol_dir, opciones, informe):
    return {"ok": bool(informe.get("ok")), "aplicar": bool(informe.get("aplicar")), "generado": _ahora(),
            "arbol": os.path.abspath(arbol_dir), "cuenta": informe.get("cuenta"),
            "raiz": _niveles_raiz(getattr(opciones, "raiz", None)), "importar": informe}


def _resumen(informe, progreso=print):
    t = informe.get("totales") or {}
    for c in informe.get("carpetas") or ():
        destino = f" -> {c['destino']} ({c['especial']})" if c.get("especial") else ""
        despues = f" · después {c['despues']}" if "despues" in c else ""
        progreso(f"  {'/'.join(c['niveles'])}{destino}: {c['en_arbol']} en el árbol · {c['ya_estan']} ya estaban · "
                 f"{c['entrarian']} {'importados' if informe.get('aplicar') else 'entrarían'}{despues}")
    progreso(f"  total: {t.get('en_arbol', 0)} en el árbol · {t.get('ya_estan', 0)} ya estaban · "
             f"{t.get('importados', t.get('entrarian', 0))} {'importados' if informe.get('aplicar') else 'entrarían'}")
    for e in informe.get("errores") or ():
        progreso(f"  !! {e}")


def _descartados(informe):
    """Mails del árbol que `mail importar` no importó ni encontró ya en la casilla (por ejemplo, dos mails distintos
    del archivo que su clave de dedupe toma por el mismo): cada `.eml` del árbol es un mail distinto del archivo."""
    t = informe.get("totales") or {}
    hechos = t.get("importados", t.get("entrarian", 0)) + t.get("ya_estan", 0)
    return max(0, t.get("en_arbol", 0) - hechos)


def _con_descartes(informe):
    n = _descartados(informe)
    if n:
        informe = dict(informe, ok=False,
                       errores=list(informe.get("errores") or ()) + [
                           f"{n} mail(s) del árbol quedarían afuera (Thunderbird los toma por repetidos de otro del "
                           "árbol): el árbol trae cada mail una sola vez"])
    return informe


def ensayo(arbol, opciones):
    """Lo que haría `restaurar`, sin tocar la casilla: 0 si no hay errores, 1 si los hay."""
    informe = _con_descartes(_importar(arbol, opciones, aplicar=False))
    _resumen(informe)
    print("ENSAYO: no se importó nada." + (" Repetir con --aplicar." if informe.get("ok") else " Hay errores: NO seguir."))
    return 0 if informe.get("ok") else 1


def restaurar(arbol, opciones, progreso=print):
    """Importa el árbol a la casilla y deja `thunderbird.json` en la carpeta del árbol. Devuelve el registro."""
    informe = _con_descartes(_importar(arbol, opciones, aplicar=True, progreso=progreso))
    reg = _registro(arbol, opciones, informe)
    _r()._json(os.path.join(arbol, REGISTRO), reg)
    return reg


def limpiar(opciones):
    """Thunderbird no usa nada efímero para restaurar."""
    return {}


def cmd_thunderbird(a):
    arbol = os.path.abspath(a.arbol)
    if not a.aplicar:
        return ensayo(arbol, a)
    reg = restaurar(arbol, a)
    _resumen(reg["importar"])
    print(f"Registro: {os.path.join(arbol, REGISTRO)}")
    print("Restaurado: VERDE" if reg["ok"] else "Restaurado: con errores (ver el registro)")
    return 0 if reg["ok"] else 1


def _parser_thunderbird(sub):
    p = sub.add_parser("thunderbird", help="árbol -> una casilla de Thunderbird (mail importar) -> thunderbird.json "
                                           "(ensayo sin --aplicar)")
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol`")
    p.add_argument("--cuenta", help="la casilla de Thunderbird (dirección o nombre; default: la principal)")
    p.add_argument("--raiz", help="carpeta que ya existe en la casilla, con / entre niveles (default: la raíz)")
    p.add_argument("--aplicar", action="store_true", help="importa (sin esto, ensayo: no toca la casilla)")


verbos = {"thunderbird": (_parser_thunderbird, cmd_thunderbird)}


# =========================================================================================
# huellas
# =========================================================================================

def verificar_antes_de_aprobar(referencia, datos, comp, opciones):
    """La casilla es un destino vivo: antes de aprobar se le toman otra vez las huellas y se comparan con el árbol
    (con las mismas excepciones). `[]` si sigue igual que en la comparación verde; si no, el motivo."""
    r = _r()
    excepciones = None
    exc = comp.get("excepciones") or {}
    if exc.get("archivo"):
        excepciones, _sha = r.cargar_excepciones(exc["archivo"], datos)
    h = huellas(referencia, opciones, progreso=lambda *_: None)
    otra = r.comparar_huellas(datos["esperado"]["items"], datos["carpetas"]["carpetas"], h, excepciones)
    if otra.get("verde") is not True or otra.get("totales") != comp.get("totales"):
        return ["la casilla de Thunderbird cambió desde que se comparó: volver a correr comparar"]
    return []


def _traductor(reg):
    """niveles de Thunderbird (bajo la raíz) -> niveles del árbol: la carpeta especial a la que se fusionó una carpeta
    del primer nivel vuelve al nombre del árbol (si solo una se fusionó a ella) y `∕` vuelve a `/`."""
    fusion, repetidas = {}, set()
    for c in (reg.get("importar") or {}).get("carpetas") or ():
        if c.get("especial") and c.get("destino") and len(c.get("niveles") or ()) == 1:
            if c["destino"] in fusion and fusion[c["destino"]] != c["niveles"][0]:
                repetidas.add(c["destino"])
            fusion[c["destino"]] = c["niveles"][0]
    for d in repetidas:         # dos del árbol en la misma especial: no hay un solo nombre al que volver
        fusion.pop(d)

    def traducir(niveles):
        niveles = list(niveles)
        if niveles and niveles[0] in fusion:
            niveles[0] = fusion[niveles[0]]
        return [n.replace(BARRA_EN_NOMBRE, "/") for n in niveles]
    return traducir


def huellas(referencia, opciones, progreso=print):
    """Las huellas de la casilla restaurada (`mail huellas`), desde la raíz del registro, con las carpetas en los
    nombres del árbol. `referencia["archivo"]` es el `thunderbird.json` de `restaurar`."""
    try:
        with open(referencia["archivo"], encoding="utf-8") as fh:
            reg = json.load(fh)
    except (OSError, ValueError) as e:
        raise ErrorThunderbird(f"--pst tiene que ser el {REGISTRO} de `reconstruir thunderbird`: {e}") from None
    if not isinstance(reg, dict) or "importar" not in reg or not reg.get("cuenta"):
        raise ErrorThunderbird(f"--pst tiene que ser el {REGISTRO} de `reconstruir thunderbird --aplicar`")
    if not reg.get("aplicar"):
        raise ErrorThunderbird(f"{REGISTRO} es de un ensayo: no se importó nada que comparar")
    progreso(f"Huellas de Thunderbird: casilla {reg['cuenta']}"
             + (f", desde {'/'.join(reg['raiz'])}" if reg.get("raiz") else ""))
    with _del_cliente("huellas"):
        h = _adaptador().propio("huellas").huellas(store=reg["cuenta"], raiz=reg.get("raiz") or None,
                                                   progreso=lambda n: progreso(f"  huellas: {n} ítems…"))
    traducir = _traductor(reg)
    for c in h.get("carpetas") or ():
        c["niveles"] = traducir(c["niveles"])
        c["ruta"] = "/".join(c["niveles"])
    for it in h.get("items") or ():
        it["carpeta"] = traducir(it["carpeta"])
    for e in h.get("errores") or ():
        if isinstance(e, dict) and e.get("carpeta"):
            e["carpeta"] = traducir(e["carpeta"])
    return h
