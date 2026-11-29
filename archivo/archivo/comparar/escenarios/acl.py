"""Escenarios de `acl` (diseño §4.4): el plan, y `ensayar` / `aplicar` / `verificar` / `bootstrap` sobre el `dc01` doble.

Lo que se compara de las corridas por el transporte es el script (por tokens, sin comentarios), sus parámetros, el plan
que se sube, lo que se imprime y los archivos de resultado (`*_ensayo.json`, `*_aplicar.json`).
"""
import json

from .. import casos

DIAGNOSTICO = [{"Ruta": "", "Existe": True, "Faltan": []},
               {"Ruta": "store\\colectivo", "Existe": True, "Faltan": ["Mandos Medios"]},
               {"Ruta": "store\\reservado\\bucket-nuevo", "Existe": False, "Faltan": ["FS-Correo-DAN"]}]
ENSAYAR = json.dumps({"Mode": "Ensayar", "Bloques": 3, "ConFaltantes": 2, "Diagnostico": DIAGNOSTICO})
VERIFICAR = json.dumps({"Mode": "Verificar", "Bloques": 3, "ConFaltantes": 0, "Diagnostico": []})
APLICAR = json.dumps({"Mode": "Aplicar", "Applied": True, "Backup": "acl-respaldo.txt", "Cambios": 2,
                      "Diagnostico": [{"Ruta": "", "Existe": True, "Faltan": []}]})
BOOT_ENSAYO = json.dumps({"Mode": "Ensayar", "Raiz": "C:\\Fileserver\\Archivo", "Existe": False, "Protegida": False,
                          "Faltan": ["store", "_indice", "_vistas", "_log"], "BaseQueQueda": ["SYSTEM", "FS-Admins"],
                          "HerenciaQueSeCorta": ["Usuarios"], "CuentaQueCorre": "svc-prueba", "ConservaAcceso": True})
BOOT_APLICAR = json.dumps({"Mode": "Aplicar", "Creada": True, "Subcarpetas": ["store", "_indice"],
                           "Reglas": [{"Quien": "SYSTEM", "Derechos": "FullControl"}]})
FALLA = {"op": "runfile", "script": "acl-correo", "rc": 1, "error": "no se pudo leer la DACL"}


def _resp(*salidas, op="runfile", script="acl-correo"):
    return [{"op": op, "script": script, "salida": s} for s in salidas]


def _mundo(*salidas, script="acl-correo"):
    return {"dobles": {"transporte": {"respuestas": _resp(*salidas, script=script)}}}


def _plan(extra=()):
    return {"clase": "modulo", "argv": ["plan", "--padron", "{mundo}/padron_correo.json",
                                        "--buckets", "{mundo}/trabajo/buckets.json", "--salida",
                                        "{mundo}/acl/plan_acl.json"] + list(extra)}


def _paso(verbo):
    return {"clase": "modulo", "argv": [verbo, "--plan", "{mundo}/acl/plan_acl.json"]}


ING = casos.paso_ingerir(aplicar=False)
VISTAS_LOCAL = {"clase": "modulo", "script": "vistas",
                "argv": ["--filas", "{mundo}/trabajo/indice_filas.jsonl", "--buckets", "{mundo}/trabajo/buckets.json",
                         "--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/vistas_local", "--sombra"]}

ESCENARIOS = [
    {"id": "acl.plan en sombra", "modulo": "acl", "clase": "cadena", "mundo": "ingesta",
     "pasos": [ING, _plan(["--sombra"])],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "(sombra=True"}, {"archivo": "acl/plan_acl.json"}]}},
    {"id": "acl.plan en produccion", "modulo": "acl", "clase": "cadena", "mundo": "ingesta",
     "pasos": [ING, _plan()],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "(sombra=False"}, {"archivo": "acl/plan_acl.json"}]}},
    {"id": "acl.plan con vistas", "modulo": "acl", "clase": "cadena", "mundo": "ingesta",
     "pasos": [ING, VISTAS_LOCAL, _plan(["--sombra", "--vistas", "{mundo}/vistas_local/vistas.json"])],
     "espera": {"salida": [0, 0, 0], "efecto": [{"archivo": "acl/plan_acl.json"}]}},
    {"id": "acl.ensayar", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(ENSAYAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"llamada": "transporte.runfile"}, {"llamada": "transporte.put"},
                                                {"archivo": "acl/plan_acl_ensayo.json"}, {"linea": "ENSAYO ok"}]}},
    {"id": "acl.ensayar con la DACL ilegible", "modulo": "acl", "clase": "cadena",
     "mundo": ["ingesta", {"dobles": {"transporte": {"respuestas": [FALLA]}}}],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "error (ExitCode 1)"}, {"archivo": "acl/plan_acl_ensayo.json"}]}},
    {"id": "acl.ensayar con la subida fallida", "modulo": "acl", "clase": "cadena",
     "mundo": ["ingesta", {"dobles": {"transporte": {"respuestas": [{"op": "put", "rc": 3, "error": "sin espacio"}]}}}],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "falló subiendo el plan"}]}},
    {"id": "acl.aplicar", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(ENSAYAR, APLICAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar"), _paso("aplicar")],
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"archivo": "acl/plan_acl_aplicar.json"}, {"linea": "Aplicar: 2 ACE"}]}},
    {"id": "acl.aplicar sin ensayo", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(APLICAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("aplicar")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "falta la huella del ensayo"}]}},
    {"id": "acl.aplicar con el plan cambiado", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(ENSAYAR, APLICAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar"), _plan(), _paso("aplicar")],
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"linea": "no corresponde a un ensayo EXITOSO"}]}},
    {"id": "acl.aplicar repetido", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(ENSAYAR, APLICAR, APLICAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("ensayar"), _paso("aplicar"), _paso("aplicar")],
     "espera": {"salida": [0, 0, 0, 0, 1], "efecto": [{"linea": "ya hay evidencia de un intento"}]}},
    {"id": "acl.verificar", "modulo": "acl", "clase": "cadena", "mundo": ["ingesta", _mundo(VERIFICAR)],
     "pasos": [ING, _plan(["--sombra"]), _paso("verificar")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "Verificar: 3 carpeta(s) del plan"}]}},
    {"id": "acl.bootstrap ensayo", "modulo": "acl", "mundo": _mundo(BOOT_ENSAYO, script="acl-bootstrap"),
     "argv": ["bootstrap"],
     "espera": {"salida": 0, "efecto": [{"linea": "carpetas a crear: store, _indice, _vistas, _log"},
                                        {"llamada": "transporte.runfile"}]}},
    {"id": "acl.bootstrap aplicar", "modulo": "acl", "mundo": _mundo(BOOT_APLICAR, script="acl-bootstrap"),
     "argv": ["bootstrap", "--aplicar", "--evidencia", "{mundo}/evidencia.json"],
     "espera": {"salida": 0, "efecto": [{"linea": "OK (releído)"}, {"archivo": "evidencia.json"}]}},
    {"id": "acl.bootstrap con error", "modulo": "acl",
     "mundo": {"dobles": {"transporte": {"respuestas": [{"op": "runfile", "script": "acl-bootstrap", "rc": 2,
                                                          "error": "acceso denegado"}]}}},
     "argv": ["bootstrap"],
     "espera": {"salida": 2, "efecto": [{"linea": "error (ExitCode 2): acceso denegado"}]}},
    {"id": "acl.ayuda", "modulo": "acl", "clase": "ayuda"},
    {"id": "acl.ayuda de plan", "modulo": "acl", "clase": "ayuda", "argv": ["plan", "--help"]},
]
