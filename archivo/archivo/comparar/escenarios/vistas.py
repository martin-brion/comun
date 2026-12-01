"""Escenarios de `vistas` (diseño §4.4): índices y vistas personales, local, publicados, incrementales."""
from .. import casos

BUCKETS = ["--filas", "{mundo}/trabajo/indice_filas.jsonl", "--buckets", "{mundo}/trabajo/buckets.json",
           "--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/vistas_local"]
PUBLICAR = ["--publicar", "{mundo}/store", "--permitir-no-unc"]
SEGUNDO_LOTE = {"clase": "modulo", "script": "ingerir",
                "argv": ["--tar", "{mundo}/lotes/L2.tar", "--padron", "{mundo}/padron_correo.json", "--casilla",
                         casos.CASILLA, "--lote", "L2", "--clasificacion", "{mundo}/clasificacion.json",
                         "--trabajo", "{mundo}/trabajo2", "--store", "{mundo}/store", "--aplicar",
                         "--permitir-store-local"]}


CODIGO_CUERPOS = '''
import json, os
with open(os.path.join(mundo, "trabajo", "indice_filas.jsonl"), encoding="utf-8") as fh:
    f = json.loads(fh.readline())
nueva = {"clave": f["clave"], "anio": 2026, "area": f["area"], "identidades": f["identidades"],
         "cuerpo": "cuerpo nuevo recuperado"}
with open(os.path.join(mundo, "indice_cuerpos.jsonl"), "w", encoding="utf-8") as fh:
    fh.write(json.dumps(nueva) + chr(10))
'''


def _materializar(*extra):
    return {"clase": "modulo", "script": "vistas",
            "argv": ["--buckets", "{mundo}/trabajo/buckets.json", "--padron", "{mundo}/padron_correo.json",
                     "--salida", "{mundo}/vistas_mat", "--sombra"] + PUBLICAR + ["--materializar"] + list(extra)}


def _optimizar(*extra):
    return {"clase": "modulo", "script": "vistas",
            "argv": ["--salida", "{mundo}/vistas_opt", "--padron", "{mundo}/padron_correo.json"] + PUBLICAR
            + ["--optimizar-indices"] + list(extra)}


ESCENARIOS = [
    {"id": "vistas.local", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": [casos.paso_ingerir(aplicar=False), {"clase": "modulo", "argv": BUCKETS}],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "OK -- local en"}, {"archivo": "vistas_local/vistas.json"}]}},
    {"id": "vistas.local en sombra", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": [casos.paso_ingerir(aplicar=False), {"clase": "modulo", "argv": BUCKETS + ["--sombra"]}],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "sombra"}, {"archivo": "vistas_local/vistas.json"}]}},
    {"id": "vistas.publicar", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(),
     "espera": {"salida": [0, 0], "efecto": [{"linea": "OK -- publicado en"},
                                             {"archivo": "store/_indice/colectivo/current.json"}]}},
    {"id": "vistas.publicar sin store valido", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": [casos.paso_ingerir(aplicar=False), {"clase": "modulo", "argv": BUCKETS + ["--publicar", "{mundo}/store"]}],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "--permitir-no-unc"}]}},
    {"id": "vistas.publicar sobre un indice existente", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(casos.paso_vistas(salida="vistas_local_b")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "--incremental"}]}},
    {"id": "vistas.reemplazar", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(casos.paso_vistas(extra=["--reemplazar"], salida="vistas_local_b")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "OK -- publicado en"}]}},
    {"id": "vistas.incremental con actualizadas", "modulo": "vistas", "clase": "cadena",
     "mundo": ["ingesta", "lote_segundo"],
     "pasos": casos.cadena_store(
         SEGUNDO_LOTE,
         {"clase": "modulo", "script": "vistas",
          "argv": ["--filas", "{mundo}/trabajo2/indice_filas.jsonl", "--buckets", "{mundo}/trabajo2/buckets.json",
                   "--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/vistas_local2", "--sombra",
                   "--incremental", "--actualizadas", "{mundo}/trabajo2/indice_actualizadas.jsonl"] + PUBLICAR}),
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "OK -- incremental en"}]}},
    {"id": "vistas.incremental con cuerpos", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         {"clase": "codigo", "codigo": CODIGO_CUERPOS},
         {"clase": "modulo", "script": "vistas",
          "argv": ["--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/vistas_local3", "--sombra",
                   "--incremental", "--cuerpos", "{mundo}/indice_cuerpos.jsonl"] + PUBLICAR}),
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "OK -- incremental en"}]}},
    {"id": "vistas.materializar", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_materializar()),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "materializadas"}, {"archivo": "vistas_mat/vistas.json"}]}},
    {"id": "vistas.materializar solo", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_materializar("--solo", "DAN,BEA")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "materializadas"}]}},
    {"id": "vistas.optimizar indices ensayo", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_optimizar()),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"ok\": true"}]}},
    {"id": "vistas.optimizar indices aplicar", "modulo": "vistas", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_optimizar("--aplicar")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"ok\": true"}]}},
    {"id": "vistas.sin filas", "modulo": "vistas", "argv": ["--padron", "{mundo}/padron_correo.json",
                                                            "--salida", "{mundo}/vistas_local"],
     "mundo": "ingesta", "espera": {"salida": 1, "efecto": [{"linea": "falta --filas"}]}},
    {"id": "vistas.ayuda", "modulo": "vistas", "clase": "ayuda"},
]
