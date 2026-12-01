"""Escenarios de `reconstruir` (diseño §4.4): `arbol` por lote y por persona, `esperado`, `comparar --huellas`,
`excepciones`, `aprobar` y `pst --ensayo`. El `--help` de `reconstruir` fija el orden de los subverbos.

Se parte de un store ya ingerido (la cadena de `casos.cadena_store`). Las huellas del PST se arman en un paso a partir
del `esperado.json` del propio árbol (lo que el PST regenerado tendría si saliera perfecto) y se alteran donde el
escenario lo pide. La regeneración con Outlook y el IMAP local (`pst` completo, `comparar` por COM, `imap`) no tiene
escenario: necesita un cliente de correo de verdad y lo prueban las pruebas de la casa (cobertura, motivos).
"""
from .. import casos
from .ingesta_viva import _paso

ARBOL_LOTE = {"clase": "modulo", "argv": [
    "arbol", "--registro", "{mundo}/store/_log/registro.sqlite", "--store", "{mundo}/store", "--destino", "{mundo}/arbol",
    "--lote", casos.LOTE, "--censo", "{mundo}/censo_outlook.json", "--conciliacion", "{mundo}/trabajo/conciliacion.json",
    "--clasificacion", "{mundo}/clasificacion.json"]}


def _arbol_sam(*extra, destino="arbol"):
    return {"clase": "modulo", "argv": [
        "arbol", "--registro", "{mundo}/store/_log/registro.sqlite", "--store", "{mundo}/store",
        "--destino", "{mundo}/" + destino, "--sam", "DAN", "--padron", "{mundo}/padron_correo.json",
        "--clasificacion", "{mundo}/clasificacion.json"] + list(extra)}


def _r(*argv):
    return {"clase": "modulo", "argv": list(argv)}


HUELLAS = '''
import json, os
d = os.path.join(mundo, "arbol")
esperado = json.load(open(os.path.join(d, "esperado.json"), encoding="utf-8"))["items"]
nodos = json.load(open(os.path.join(d, "carpetas.json"), encoding="utf-8"))["carpetas"]
propios = ("clave", "carpeta", "en_enviados", "remitente_es_dueno", "es_enviado")
items = [dict({k: v for k, v in it.items() if k not in propios}, carpeta=list(it["carpeta"]["niveles"]), leido=True, sent=True, clase="IPM.Note")
         for it in esperado]
carpetas = [{"niveles": list(n["niveles"]), "n": n["n_arbol"]} for n in nodos if n.get("creada")]
%(cambio)s
json.dump({"items": items, "carpetas": carpetas}, open(os.path.join(mundo, "huellas.json"), "w"))
open(os.path.join(mundo, "pst_regenerado.pst"), "wb").write(b"pst regenerado de juguete")
'''


def _huellas(cambio="pass"):
    return _paso(HUELLAS % {"cambio": cambio})


COMPARAR = _r("comparar", "--arbol", "{mundo}/arbol", "--pst", "{mundo}/pst_regenerado.pst", "--huellas", "{mundo}/huellas.json")
DESVIO_ASUNTO = "items[0]['asunto_sha1'] = '0' * 40"
FALTA_UNO = "items.pop()"
OTRA_CARPETA = "items[0]['carpeta'] = ['Carpeta que no existe']"
CUERPO_DISTINTO = "items[1]['cuerpo'] = dict(items[1]['cuerpo'], palabras=items[1]['cuerpo'].get('palabras', 0) + 50)"

STORE = casos.cadena_store


def _con_arbol(*pasos):
    return STORE(ARBOL_LOTE, *pasos)


def _aprobar(*extra):
    return _r("aprobar", "--arbol", "{mundo}/arbol", "--pst", "{mundo}/pst_regenerado.pst", *extra)


ESCENARIOS = [
    {"id": "reconstruir.arbol por lote", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "Árbol regenerado: lote"}, {"archivo": "arbol/cuadre.json"},
                                                 {"archivo": "arbol/esperado.json"}]}},
    {"id": "reconstruir.arbol por lote sin conciliacion", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": STORE(_r("arbol", "--registro", "{mundo}/store/_log/registro.sqlite", "--store", "{mundo}/store",
                       "--destino", "{mundo}/arbol", "--lote", casos.LOTE, "--censo", "{mundo}/censo_outlook.json",
                       "--clasificacion", "{mundo}/clasificacion.json")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "sin --conciliacion"}]}},
    {"id": "reconstruir.arbol por persona", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": STORE(_arbol_sam("--solo-mias")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "Árbol regenerado: --sam DAN"}, {"archivo": "arbol/manifiesto.json"}]}},
    {"id": "reconstruir.arbol por persona con todo lo visible y desde", "modulo": "reconstruir", "clase": "cadena",
     "mundo": "ingesta",
     "pasos": STORE(_arbol_sam("--todo-lo-visible", "--desde", "20260110", "--censo", "{mundo}/censo_outlook.json")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "Árbol regenerado: --sam DAN"}]}},
    {"id": "reconstruir.arbol de un mando medio", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": STORE({"clase": "modulo", "argv": [
         "arbol", "--registro", "{mundo}/store/_log/registro.sqlite", "--store", "{mundo}/store",
         "--destino", "{mundo}/arbol", "--sam", "BEA", "--padron", "{mundo}/padron_correo.json",
         "--clasificacion", "{mundo}/clasificacion.json", "--todo-lo-visible"]}),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "Árbol regenerado: --sam BEA"}]}},
    {"id": "reconstruir.arbol sin modo", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": STORE(_r("arbol", "--registro", "{mundo}/store/_log/registro.sqlite", "--store", "{mundo}/store",
                       "--destino", "{mundo}/arbol", "--clasificacion", "{mundo}/clasificacion.json")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "elegí un modo"}]}},
    {"id": "reconstruir.arbol sobre un destino con contenido", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(ARBOL_LOTE),
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "ya existe y no está vacía"}]}},
    {"id": "reconstruir.esperado en ensayo y aplicado", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_r("esperado", "--arbol", "{mundo}/arbol"), _r("esperado", "--arbol", "{mundo}/arbol", "--aplicar")),
     "espera": {"salida": [0, 0, 0, 0, 0], "efecto": [{"linea": "esperado"}]}},
    {"id": "reconstruir.comparar con las huellas iguales", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(), COMPARAR),
     "espera": {"salida": [0, 0, 0, 0, 0], "efecto": [{"archivo": "arbol/comparacion.json"}]}},
    {"id": "reconstruir.comparar con un desvio del asunto", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(DESVIO_ASUNTO), COMPARAR),
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"archivo": "arbol/comparacion.json"}]}},
    {"id": "reconstruir.comparar con un mensaje que falta", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(FALTA_UNO), COMPARAR),
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"archivo": "arbol/comparacion.json"}]}},
    {"id": "reconstruir.comparar con un mensaje en otra carpeta", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(OTRA_CARPETA), COMPARAR),
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"archivo": "arbol/comparacion.json"}]}},
    {"id": "reconstruir.comparar con el cuerpo distinto", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(CUERPO_DISTINTO), COMPARAR),
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"archivo": "arbol/comparacion.json"}]}},
    {"id": "reconstruir.comparar sin el pst", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_r("comparar", "--arbol", "{mundo}/arbol", "--pst", "{mundo}/no_existe.pst", "--huellas",
                            "{mundo}/huellas.json")),
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "no existe el PST"}]}},
    # --- excepciones: el desvío aceptado uno por uno
    {"id": "reconstruir.excepciones ensayo", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(DESVIO_ASUNTO), COMPARAR,
                         _r("excepciones", "--arbol", "{mundo}/arbol", "--motivo", "revisado a mano")),
     "espera": {"salida": [0, 0, 0, 0, 1, 0], "efecto": [{"linea": "ENSAYO: no se escribió nada"}]}},
    {"id": "reconstruir.excepciones aplicadas y comparar con ellas", "modulo": "reconstruir", "clase": "cadena",
     "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(DESVIO_ASUNTO), COMPARAR,
                         _r("excepciones", "--arbol", "{mundo}/arbol", "--motivo", "revisado a mano", "--aprobado-por",
                            "ANA", "--aplicar", "--campo", "asunto"),
                         _r("comparar", "--arbol", "{mundo}/arbol", "--pst", "{mundo}/pst_regenerado.pst", "--huellas",
                            "{mundo}/huellas.json", "--excepciones", "{mundo}/arbol/excepciones.json")),
     "espera": {"salida": [0, 0, 0, 0, 1, 0, 0], "efecto": [{"archivo": "arbol/excepciones.json"}]}},
    {"id": "reconstruir.excepciones sin comparacion", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_r("excepciones", "--arbol", "{mundo}/arbol", "--motivo", "x")),
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "falta comparacion.json"}]}},
    {"id": "reconstruir.excepciones con un aprobado por invalido", "modulo": "reconstruir", "clase": "cadena",
     "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(DESVIO_ASUNTO), COMPARAR) + [
         _r("excepciones", "--arbol", "{mundo}/arbol", "--motivo", "revisado", "--aprobado-por", p) for p in
         ("ABCDE", "abc", "AB1", "AB\n")],
     "espera": {"salida": [0, 0, 0, 0, 1, 2, 2, 2, 2], "efecto": [{"linea": "--aprobado-por son las iniciales"}]}},
    # --- aprobar: el gate de `pst_copiar borrar`
    {"id": "reconstruir.aprobar en ensayo", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(), COMPARAR, _aprobar()),
     "espera": {"salida": [0, 0, 0, 0, 0, 1], "efecto": [{"linea": "ENSAYO: no se escribió nada"}]}},
    {"id": "reconstruir.aprobar con huellas de archivo", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(), COMPARAR, _aprobar("--aprobado-por", "ANA")),
     "espera": {"salida": [0, 0, 0, 0, 0, 1], "efecto": [{"linea": "un --huellas de archivo no aprueba"}]}},
    {"id": "reconstruir.aprobar con las iniciales mal escritas", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_huellas(), COMPARAR) + [_aprobar("--aprobado-por", p) for p in ("ABCDE", "abc", "AB1", "AB\n")],
     "espera": {"salida": [0, 0, 0, 0, 0, 1, 1, 1, 1], "efecto": [{"linea": "NO se escribe la aprobación"}]}},
    {"id": "reconstruir.aprobar sin comparacion", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "pasos": _con_arbol(_aprobar("--aprobado-por", "ANA")),
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "falta comparacion.json"}]}},
    # --- la regeneración del PST, solo el ensayo
    {"id": "reconstruir.pst en ensayo", "modulo": "reconstruir", "clase": "cadena", "mundo": ["ingesta", {"carpetas": ["pst_dir"]}],
     "dobles": {"programas": {"wsl": [{"rc": 1, "error": "no hay distribucion"}], "tasklist": [{"rc": 0, "salida": ""}],
                              "powershell": [{"rc": 0, "salida": ""}]}},
     "pasos": _con_arbol(_r("pst", "--arbol", "{mundo}/arbol", "--pst-dir", "{mundo}/pst_dir", "--ensayo")),
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "ENSAYO: no se subió nada"}]}},
    {"id": "reconstruir.pst sin arbol en condiciones", "modulo": "reconstruir", "clase": "cadena",
     "mundo": ["ingesta", {"carpetas": ["pst_dir"]}],
     "pasos": _con_arbol(_paso("import os\nos.remove(os.path.join(mundo, 'arbol', 'cuadre.json'))\n"),
                         _r("pst", "--arbol", "{mundo}/arbol", "--pst-dir", "{mundo}/pst_dir", "--ensayo")),
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"linea": "el árbol no está en condiciones de regenerarse"}]}},
    {"id": "reconstruir.imap estado sin el servidor", "modulo": "reconstruir", "clase": "cadena", "mundo": "ingesta",
     "dobles": {"programas": {"wsl": [{"rc": 1, "error": "no hay distribucion"}]}},
     "pasos": [_r("imap", "estado")],
     "espera": {"salida": [2], "efecto": [{"linea": "ERROR"}]}},
    {"id": "reconstruir.ayuda", "modulo": "reconstruir", "clase": "ayuda"},
    {"id": "reconstruir.ayuda de arbol", "modulo": "reconstruir", "clase": "ayuda", "argv": ["arbol", "--help"]},
    {"id": "reconstruir.ayuda de aprobar", "modulo": "reconstruir", "clase": "ayuda", "argv": ["aprobar", "--help"]},
]
