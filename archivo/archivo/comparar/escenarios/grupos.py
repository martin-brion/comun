"""Escenarios de `grupos` (diseño §4.4): `ensayo` y `aplicar` sobre el `dc01` doble.

El estado vivo del directorio tiene la forma que le da `ConvertTo-Json` de PowerShell 5.1 (hallazgo 5): un grupo sin
miembros llega como `{}`, uno con un miembro como el texto del DN y uno con dos o más como `{"value": [...], "Count": n}`.
Se comparan el plan, su huella (`<plan>_ensayo.json`) y la evidencia (`<plan>_aplicar.json`), byte a byte, con la forma
`{"Plan", "ExitCode", "Error", ...}`.
"""
import json

from .. import casos

DN = "CN=%s,OU=Usuarios,DC=ejemplo,DC=test"
ESTADO = json.dumps({
    "Groups": [{"SamAccountName": "FS-Correo-DAN", "SID": "S-1-5-21-1-2-3-1104", "Members": {}},
               {"SamAccountName": "FS-Correo-BEA", "SID": "S-1-5-21-1-2-3-1102", "Members": DN % "tst-bea"},
               {"SamAccountName": "FS-Correo-Piloto-MM", "SID": "S-1-5-21-1-2-3-1200",
                "Members": {"value": [DN % "tst-bea", DN % "viejo-sin-uso"], "Count": 2}}],
    "Usuarios": [{"Sam": "tst-bea", "DN": DN % "tst-bea"}, {"Sam": "tst-car", "DN": DN % "tst-car"},
                 {"Sam": "tst-dan", "DN": None}]})
ESTADO_UNO = json.dumps({"Groups": {"SamAccountName": "FS-Correo-DAN", "SID": "S-1-5-21-1-2-3-1104",
                                    "Members": DN % "tst-dan"},
                         "Usuarios": {"Sam": "tst-dan", "DN": DN % "tst-dan"}})
ESTADO_VACIO = json.dumps({"Groups": None, "Usuarios": None})
RESULTADO = json.dumps({"Aplicado": False, "Grupos": 4, "Cambios": 3})
RESULTADO_APLICADO = json.dumps({"Aplicado": True, "Grupos": 4, "Cambios": 3})


def _mundo(estado, *resultados, rc=0, error=""):
    resp = [{"op": "run", "salida": estado}]
    resp += [{"op": "runfile", "script": "grupos-correo", "salida": r, "rc": rc, "error": error} for r in resultados]
    return {"dobles": {"transporte": {"respuestas": resp}}}


ING = casos.paso_ingerir(aplicar=False)


def _ensayo(*extra):
    return {"clase": "modulo", "argv": ["ensayo", "--padron", "{mundo}/padron_correo.json",
                                        "--buckets", "{mundo}/trabajo/buckets.json", "--plan", "{mundo}/g/plan.json"]
            + list(extra)}


def _aplicar():
    return {"clase": "modulo", "argv": ["aplicar", "--plan", "{mundo}/g/plan.json"]}


ESCENARIOS = [
    {"id": "grupos.ensayo en sombra", "modulo": "grupos", "clase": "cadena", "mundo": ["ingesta", _mundo(ESTADO, RESULTADO)],
     "pasos": [ING, _ensayo("--sombra")],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "ENSAYO ok"}, {"archivo": "g/plan.json"},
                                             {"archivo": "g/plan_ensayo.json"}, {"llamada": "transporte.run"}]}},
    {"id": "grupos.ensayo en produccion", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO, RESULTADO)],
     "pasos": [ING, _ensayo()],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "ENSAYO ok"}, {"archivo": "g/plan_ensayo.json"}]}},
    {"id": "grupos.ensayo con un solo grupo", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO_UNO, RESULTADO)],
     "pasos": [ING, _ensayo("--sombra")],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "ENSAYO ok"}]}},
    {"id": "grupos.ensayo sin nada en el directorio", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO_VACIO, RESULTADO)],
     "pasos": [ING, _ensayo("--sombra")],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "CREAR"}]}},
    {"id": "grupos.ensayo con el directorio caido", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", {"dobles": {"transporte": {"respuestas": [{"op": "run", "rc": 1, "error": "sin dominio"}]}}}],
     "pasos": [ING, _ensayo("--sombra")],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "no pude leer el estado de AD"}]}},
    {"id": "grupos.ensayo con el ps1 en error", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO, RESULTADO, rc=4, error="falló Get-ADGroup")],
     "pasos": [ING, _ensayo("--sombra")],
     "espera": {"salida": [0, 4], "efecto": [{"linea": "devolvió error"}, {"archivo": "g/plan_ensayo.json"}]}},
    {"id": "grupos.aplicar", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO, RESULTADO, RESULTADO_APLICADO)],
     "pasos": [ING, _ensayo("--sombra"), _aplicar()],
     "espera": {"salida": [0, 0, 0], "efecto": [{"archivo": "g/plan_aplicar.json"}, {"llamada": "transporte.runfile"}]}},
    {"id": "grupos.aplicar sin ensayo", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", {"archivos": {"g/plan.json": "{}"}}, _mundo(ESTADO, RESULTADO_APLICADO)],
     "pasos": [_aplicar()],
     "espera": {"salida": [1], "efecto": [{"linea": "falta la huella del ensayo"}]}},
    {"id": "grupos.aplicar con el plan cambiado", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO, RESULTADO, RESULTADO_APLICADO)],
     "pasos": [ING, _ensayo("--sombra"),
               {"clase": "codigo", "codigo": "import json, os\nruta = os.path.join(mundo, 'g', 'plan.json')\n"
                                             "plan = json.load(open(ruta))\nplan['Groups'] = plan['Groups'][:-1]\n"
                                             "json.dump(plan, open(ruta, 'w'))\n"},
               _aplicar()],
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "no corresponde a un ensayo EXITOSO"}]}},
    {"id": "grupos.aplicar repetido", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", _mundo(ESTADO, RESULTADO, RESULTADO_APLICADO, RESULTADO_APLICADO)],
     "pasos": [ING, _ensayo("--sombra"), _aplicar(), _aplicar()],
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "ya hay evidencia de un intento"}]}},
    {"id": "grupos.aplicar con el ps1 en error", "modulo": "grupos", "clase": "cadena",
     "mundo": ["ingesta", {"dobles": {"transporte": {"respuestas": [
         {"op": "run", "salida": ESTADO}, {"op": "runfile", "script": "grupos-correo", "salida": RESULTADO},
         {"op": "runfile", "script": "grupos-correo", "rc": 5, "error": "no se pudo crear el grupo"}]}}}],
     "pasos": [ING, _ensayo("--sombra"), _aplicar()],
     "espera": {"salida": [0, 0, 5], "efecto": [{"archivo": "g/plan_aplicar.json"}]}},
    {"id": "grupos.funciones puras", "modulo": "grupos", "clase": "codigo", "mundo": "ingesta",
     "codigo": "import json, os\nimport grupos\nfrom comun import modelo\n"
               "padron = modelo.cargar_padron(os.path.join(mundo, 'padron_correo.json'))\n"
               "buckets = json.load(open(os.path.join(mundo, 'trabajo', 'buckets.json'))) if os.path.exists("
               "os.path.join(mundo, 'trabajo', 'buckets.json')) else []\n"
               "objetivo = grupos.construir_objetivo(padron, buckets, True)\n"
               "resultado = {'objetivo': objetivo, 'miembros': [grupos._miembros(x) for x in "
               "(None, 'cn=x', {'value': ['a', 'b'], 'Count': 2}, {})], 'lista': [grupos._lista(x) for x in "
               "(None, 'x', {'a': 1}, [1, 2])], 'descripcion': grupos._descripcion('FS-Correo-DAN')}\n",
     "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "grupos.ayuda", "modulo": "grupos", "clase": "ayuda"},
]
