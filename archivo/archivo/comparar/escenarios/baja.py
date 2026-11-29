"""Escenarios de `baja` y de `verificar acceso` (diseño §4.4).

`baja` saca un mensaje de todos lados del store (el `.eml`, el registro, los shards del índice y de las vistas). Se corre
sobre un store que ya tiene la ingesta y las vistas publicadas. La clave sale del registro (la primera por orden).
"""
from .. import casos
from .ingesta_viva import _paso

CODIGO_BAJA = '''
import os, sqlite3, sys
import baja
guardada = os.path.join(mundo, "clave.txt")
if os.path.exists(guardada):
    claves = open(guardada).read().split()
else:
    con = sqlite3.connect(os.path.join(mundo, "store", "_log", "registro.sqlite"))
    claves = [r[0] for r in con.execute("SELECT clave FROM mensajes ORDER BY clave LIMIT %(n)d")]
    con.close()
    open(guardada, "w").write(" ".join(claves))
argv = ["baja.py", "--raiz", os.path.join(mundo, "store"), "--trabajo", os.path.join(mundo, "trabajo_baja")]
for c in claves:
    argv += ["--clave", c]
%(extra)s
sys.argv = argv
resultado = baja.main()
'''


def _baja(n=1, aplicar=False, extra=""):
    return _paso(CODIGO_BAJA % {"n": n, "extra": extra + ('argv.append("--aplicar")\n' if aplicar else "")})


ESCENARIOS = [
    {"id": "baja.ensayo", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_baja()),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "ENSAYO: no se escribió nada"}, {"linea": "== ubicación de 1"}]}},
    {"id": "baja.aplicar", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_baja(aplicar=True)),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "sin rastros en el store"}, {"archivo": "store/_log/bajas.jsonl"}]}},
    {"id": "baja.aplicar varias claves", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_baja(n=3, aplicar=True)),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "sin rastros en el store"}, {"archivo": "store/_log/bajas.jsonl"}]}},
    {"id": "baja.aplicar dos veces", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_baja(aplicar=True), _baja(aplicar=True)),
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "(no está en el store)"}]}},
    {"id": "baja.clave que no esta", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         _paso("import sys, baja\nsys.argv = ['baja.py', '--raiz', mundo + '/store', '--trabajo', mundo + '/tb',"
               " '--clave', 'a' * 64]\nresultado = baja.main()\n")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "(no está en el store)"}]}},
    {"id": "baja.clave invalida", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         _paso("import sys, baja\nsys.argv = ['baja.py', '--raiz', mundo + '/store', '--trabajo', mundo + '/tb',"
               " '--clave', 'corta']\nresultado = baja.main()\n")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "--clave es el sha256 completo"}]}},
    {"id": "baja.aplicar con lock ajeno", "modulo": "baja", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         _paso("import os\nos.makedirs(os.path.join(mundo, 'store', '_log'), exist_ok=True)\n"
               "import json\njson.dump({'dueno': 'otro.test:alguien', 'host': 'otro.test', 'pid': 99, 'proceso': 'backfill',"
               " 'tomado': '2026-01-15T11:30:00+00:00', 'refrescado': '2026-01-15T11:30:00+00:00'},"
               " open(os.path.join(mundo, 'store', '_log', 'ingesta.lock'), 'w'))\n"),
         _baja(aplicar=True)),
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"error": "LockOcupado"}]}},
    {"id": "baja.ayuda", "modulo": "baja", "clase": "ayuda"},
]
