"""Escenarios de `verificar acceso` (diseño §4.4): una muestra de rutas abiertas con la identidad en curso.

Para negarle algo a esa identidad, el último paso de la cadena le pide al doble de archivos que niegue lo que una
persona no debería abrir (`dobles.denegar`); sin eso abre todo y salen las discrepancias.
"""
from .. import casos
from .ingesta_viva import _paso

CHEQUEO = ["--raiz", "{mundo}/store", "--padron", "{mundo}/padron_correo.json",
           "--buckets", "{mundo}/trabajo/buckets.json", "--filas", "{mundo}/trabajo/indice_filas.jsonl"]

CODIGO_ACCESO = '''
import os, sys, verificar
dobles.denegar(%(niega)r)
raiz = lambda r: os.path.join(mundo, r)
sys.exit(verificar.main(["acceso", "--como", %(como)r, "--muestra", %(muestra)r, "--raiz", raiz("store"),
                            "--padron", raiz("padron_correo.json"), "--buckets", raiz("trabajo/buckets.json"),
                            "--filas", raiz("trabajo/indice_filas.jsonl")]))
'''


def _acceso(como, muestra="2"):
    return {"clase": "modulo", "argv": ["acceso", "--como", como, "--muestra", muestra] + CHEQUEO}


def _niega(como, niega, muestra="2"):
    return _paso(CODIGO_ACCESO % {"como": como, "muestra": muestra, "niega": niega})


ESCENARIOS = [
    {"id": "verificar.acceso con discrepancias", "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_acceso("DAN")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "DISCREPANCIAS para --como DAN"}]}},
    {"id": "verificar.acceso con acceso negado", "solo_windows": True, "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_niega("DAN", ["store/store/reservado*", "store/_indice/reservado*",
                                                "store/_indice/colectivo*", "store/_cuarentena*",
                                                "store/_vistas/BEA*", "store/_vistas/CAR*"])),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "DISCREPANCIAS para --como DAN (2)"}]}},
    {"id": "verificar.acceso de un mando medio", "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_niega("BEA", ["store/store/reservado*", "store/_indice/reservado*",
                                                "store/_cuarentena*", "store/_vistas/DAN*", "store/_vistas/CAR*"], "1")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "--como BEA"}]}},
    {"id": "verificar.acceso con la muestra en cero", "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_acceso("DAN", "0")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "--como DAN"}]}},
    {"id": "verificar.acceso sin publicar", "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": [casos.paso_ingerir(aplicar=False), _acceso("DAN")],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "no existe todavía"}]}},
    {"id": "verificar.acceso sin doble", "modulo": "verificar", "clase": "cadena", "mundo": "ingesta",
     "pasos": [casos.paso_ingerir(aplicar=False), _acceso("HUG")],
     "espera": {"salida": [0, 1], "efecto": [{"error": "ValueError"}]}},
    {"id": "verificar.ayuda", "modulo": "verificar", "clase": "ayuda"},
    {"id": "verificar.ayuda de acceso", "modulo": "verificar", "clase": "ayuda", "argv": ["acceso", "--help"]},
]
