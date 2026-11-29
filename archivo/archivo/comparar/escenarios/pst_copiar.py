"""Escenarios de `pst_copiar` (diseño §4.4): `copiar` (`--permitir-no-unc`, `--foto`, `--censo`, `--via-local`),
`verificar`, `borrar` con cada gate y `cerrar-automatico`.

El `.pst` es un texto de juguete en `pst/ana.pst`; la base del share es `share/`; Outlook se ve cerrado por el doble de
`tasklist`. Los gates de `borrar` (el cuadre en verde y la aprobación) y las evidencias del cierre automático se arman
en un paso de la cadena, con la huella que la herramienta les exige.
"""
from .. import casos
from .ingesta_viva import _paso

LOTE = casos.LOTE_PST
LOTE_DIR = "{mundo}/share/" + LOTE
COPIAR = ["copiar", "--pst", "{mundo}/pst/ana.pst", "--lote", LOTE, "--base", "{mundo}/share", "--permitir-no-unc"]


def _copiar(*extra, aplicar=True):
    return {"clase": "modulo", "argv": COPIAR + list(extra) + (["--aplicar"] if aplicar else [])}


GATES = '''
import hashlib, json, os
os.makedirs(os.path.join(mundo, "trabajo_lote"), exist_ok=True)
cuadre = {"modo": "lote", "lote": %(lote)r, "verde": %(verde)r, "motivos": [],
          "totales": {"sin_explicar": 0, "conciliacion_sin_explicar": 0}}
ruta = os.path.join(mundo, "trabajo_lote", "cuadre.json")
datos = json.dumps(cuadre).encode("utf-8")
open(ruta, "wb").write(datos)
if %(aprobacion)r:
    aprob = {"lote": %(lote)r, "pst_regenerado_sha256": "a" * 64, "aprobado_por": "ANA", "fecha": "2026-01-15T10:00:00",
             "comparar": "verde", "cuadre_sha256": hashlib.sha256(datos).hexdigest()}
    json.dump(aprob, open(os.path.join(mundo, "trabajo_lote", "aprobacion_regeneracion.json"), "w"))
open(os.path.join(mundo, "lote_staging.tar"), "wb").write(b"staging")
open(os.path.join(mundo, %(lote)r + " staging.tar"), "wb").write(b"staging")
'''

EVIDENCIAS = '''
import hashlib, json, os
carpeta = os.path.join(mundo, "evidencias")
os.makedirs(carpeta, exist_ok=True)
manifiesto = json.load(open(os.path.join(mundo, "share", %(lote)r, "manifest_lote.json")))
verde = {"ok": True, "registro": 14, "indice": 14, "faltan": 0, "sobran": 0, "area_distinta": 0, "repetidas": 0,
         "bucket_distinto": 0, "registro_incoherente": 0}
docs = {"estado": {"ok": True, "error": None, "sin_explicar": 0, "pendientes_meta": 0, "identidades_sin_grupo": [],
                   "indice": verde},
        "limpieza": {"ok": True, "indice": verde},
        "conciliacion": {"lote": manifiesto["lote"], "antivirus": {"corrido": True, "sin_escanear": []},
                         "totales": {"sin_explicar": 0, "pendiente_meta": 0, "error_parser": 0},
                         "marcas": {"sin_cruzar_con_sensitivity": %(marcas)d}, "carpetas": []}}
hashes = {}
for rol, doc in docs.items():
    datos = json.dumps(doc, sort_keys=True).encode("utf-8")
    open(os.path.join(carpeta, rol + ".json"), "wb").write(datos)
    hashes[rol + ".json"] = hashlib.sha256(datos).hexdigest()
resumen = {"ok": True, "limpieza_indices_verificada": True, "archivos_sha256": hashes}
open(os.path.join(carpeta, "resumen.json"), "wb").write(json.dumps(resumen).encode("utf-8"))
'''


def _evidencias(marcas=0):
    return _paso(EVIDENCIAS % {"lote": LOTE, "marcas": marcas})


# `--dispensado-por` solo acepta una persona de la casa (el parser de argumentos lo fija): el valor se lee de su propio
# mensaje de error, para no escribirlo acá
CERRAR = '''
import contextlib, io, os, re, sys
import pst_copiar
buf = io.StringIO()
try:
    with contextlib.redirect_stderr(buf):
        pst_copiar.main(["cerrar-automatico", "--lote-dir", "x", "--dispensado-por", "?", "--motivo", "m",
                         "--fecha-dispensa", "2026-01-15", "--evidencia", "estado=x"])
except SystemExit:
    pass
quien = re.search(r"choose from ([^)]*)[)]", buf.getvalue()).group(1).split(",")[0].strip(chr(39) + chr(34) + " ")
argv = ["cerrar-automatico", "--lote-dir", os.path.join(mundo, "share", %(lote)r), "--dispensado-por", quien,
        "--motivo", "prueba del comparador", "--fecha-dispensa", "2026-01-15"]
for rol in %(roles)r:
    argv += ["--evidencia", rol + "=" + os.path.join(mundo, "evidencias", rol + ".json")]
if %(aplicar)r:
    argv.append("--aplicar")
sys.exit(pst_copiar.main(argv))
'''


def _cerrar(*roles, aplicar=False):
    return _paso(CERRAR % {"lote": LOTE, "roles": list(roles), "aplicar": aplicar})


def _gates(verde=True, aprobacion=True):
    return _paso(GATES % {"lote": LOTE, "verde": verde, "aprobacion": aprobacion})


def _borrar(*extra, aplicar=False, trabajo=True):
    return {"clase": "modulo", "argv": ["borrar", "--lote-dir", LOTE_DIR, "--permitir-no-unc"]
            + (["--trabajo", "{mundo}/trabajo_lote"] if trabajo else []) + list(extra)
            + (["--aplicar"] if aplicar else [])}


ESCENARIOS = [
    {"id": "pst_copiar.copiar ensayo", "modulo": "pst_copiar", "mundo": "pst", "argv": COPIAR,
     "espera": {"salida": 0, "efecto": [{"linea": "ENSAYO: no se copio nada"}, {"llamada": "programa.tasklist"}]}},
    {"id": "pst_copiar.copiar aplicar", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar()],
     "espera": {"salida": [0], "efecto": [{"linea": "OK  sha256"}, {"archivo": "share/" + LOTE + "/manifest_lote.json"}]}},
    {"id": "pst_copiar.copiar aplicar con censo", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar("--censo", "{mundo}/censo/censo.json")],
     "espera": {"salida": [0], "efecto": [{"archivo": "share/" + LOTE + "/censo_outlook.json"}]}},
    {"id": "pst_copiar.copiar aplicar via local", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar("--via-local", "{mundo}/foto_local")],
     "espera": {"salida": [0], "efecto": [{"linea": "foto local lista en"}, {"archivo": "share/" + LOTE + "/manifest_lote.json"}]}},
    {"id": "pst_copiar.copiar aplicar con la foto de otra PC", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar("--foto", "{mundo}/pst/manifest_foto.json")],
     "espera": {"salida": [0], "efecto": [{"linea": "foto   : de PC01"}, {"archivo": "share/" + LOTE + "/manifest_lote.json"}]}},
    {"id": "pst_copiar.copiar con Outlook abierto", "modulo": "pst_copiar", "mundo": ["outlook_abierto", "pst"],
     "argv": COPIAR,
     "espera": {"salida": 1, "efecto": [{"linea": "Outlook esta abierto"}]}},
    {"id": "pst_copiar.copiar aplicar con Outlook abierto", "modulo": "pst_copiar", "mundo": ["outlook_abierto", "pst"],
     "argv": COPIAR + ["--aplicar"],
     "espera": {"salida": 1, "efecto": [{"linea": "no se aplica con problemas pendientes"}]}},
    {"id": "pst_copiar.copiar con la carpeta del lote repetida", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _copiar(aplicar=False)],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "la carpeta del lote ya existe"}]}},
    {"id": "pst_copiar.copiar con la base inexistente", "modulo": "pst_copiar", "mundo": "pst",
     "argv": ["copiar", "--pst", "{mundo}/pst/ana.pst", "--lote", LOTE, "--base", "{mundo}/no_existe",
              "--permitir-no-unc"],
     "espera": {"salida": 1, "efecto": [{"linea": "la base no existe en el share"}]}},
    {"id": "pst_copiar.copiar con la base que no es UNC", "modulo": "pst_copiar", "mundo": "pst",
     "argv": ["copiar", "--pst", "{mundo}/pst/ana.pst", "--lote", LOTE, "--base", "{mundo}/share"],
     "espera": {"salida": 1, "efecto": [{"linea": "la base tiene que ser una ruta UNC"}]}},
    {"id": "pst_copiar.copiar con el nombre del lote invalido", "modulo": "pst_copiar", "mundo": "pst",
     "argv": ["copiar", "--pst", "{mundo}/pst/ana.pst", "--lote", "sin fecha", "--base", "{mundo}/share",
              "--permitir-no-unc"],
     "espera": {"salida": 1, "efecto": [{"linea": "--lote es el NOMBRE de la carpeta nueva"}]}},
    {"id": "pst_copiar.verificar", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), {"clase": "modulo", "argv": ["verificar", "--lote-dir", LOTE_DIR]}],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "OK "}]}},
    {"id": "pst_copiar.verificar con el pst cambiado", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _paso("import os\nopen(os.path.join(mundo, 'share', %r, 'ana.pst'), 'ab').write(b'cambio')\n" % LOTE),
               {"clase": "modulo", "argv": ["verificar", "--lote-dir", LOTE_DIR]}],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "MAL "}]}},
    # --- borrar: los dos gates y el staging
    {"id": "pst_copiar.borrar ensayo", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _gates(), _borrar("--staging", "{mundo}/" + LOTE + " staging.tar")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "ENSAYO"}]}},
    {"id": "pst_copiar.borrar aplicar", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _gates(), _borrar("--staging", "{mundo}/lote_staging.tar", aplicar=True)],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "--staging"}]}},
    {"id": "pst_copiar.borrar aplicar con staging del lote", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(),
               _paso("import os\nos.makedirs(os.path.join(mundo, 'trabajo_lote'), exist_ok=True)\n"
                     "open(os.path.join(mundo, %r + ' staging.tar'), 'wb').write(b'staging')\n" % LOTE),
               _gates(),
               _borrar("--staging", "{mundo}/" + LOTE + " staging.tar", aplicar=True)],
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "borrad"}]}},
    {"id": "pst_copiar.borrar sin el cuadre", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _borrar(aplicar=True)],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "cuadre.json"}]}},
    {"id": "pst_copiar.borrar con el cuadre en rojo", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _gates(verde=False), _borrar(aplicar=True)],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "NO está en verde"}]}},
    {"id": "pst_copiar.borrar sin la aprobacion", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _gates(aprobacion=False), _borrar(aplicar=True)],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "aprobacion_regeneracion.json"}]}},
    {"id": "pst_copiar.borrar con la aprobacion de otro cuadre", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _gates(),
               _paso("import json, os\nruta = os.path.join(mundo, 'trabajo_lote', 'cuadre.json')\n"
                     "d = json.load(open(ruta))\nd['totales']['sin_explicar'] = 0\nd['extra'] = 1\njson.dump(d, open(ruta, 'w'))\n"),
               _borrar(aplicar=True)],
     "espera": {"salida": [0, 0, 0, 1], "efecto": [{"linea": "cuadre_sha256"}]}},
    # --- cierre automático
    {"id": "pst_copiar.cerrar automatico ensayo", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _evidencias(), _cerrar("estado", "limpieza", "resumen", "conciliacion")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "ENSAYO: evidencias verdes"}]}},
    {"id": "pst_copiar.cerrar automatico aplicar", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _evidencias(), _cerrar("estado", "limpieza", "resumen", "conciliacion", aplicar=True)],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "OK cierre archivado y releído"},
                                                {"archivo": "share/" + LOTE + "/cierre_automatico.json"}]}},
    {"id": "pst_copiar.cerrar automatico y borrar con el cierre", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _evidencias(), _cerrar("estado", "limpieza", "resumen", "conciliacion", aplicar=True),
               {"clase": "modulo", "argv": ["borrar", "--lote-dir", LOTE_DIR, "--permitir-no-unc",
                                             "--cierre-automatico", LOTE_DIR + "/cierre_automatico.json", "--aplicar"]}],
     "espera": {"salida": [0, 0, 0, 0], "efecto": [{"linea": "borrad"}]}},
    {"id": "pst_copiar.cerrar automatico con evidencias que faltan", "modulo": "pst_copiar", "clase": "cadena",
     "mundo": "pst",
     "pasos": [_copiar(), _evidencias(), _cerrar("estado", "resumen")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "!! falta evidencia limpieza"}]}},
    {"id": "pst_copiar.cerrar automatico con marcas sin cruzar", "modulo": "pst_copiar", "clase": "cadena", "mundo": "pst",
     "pasos": [_copiar(), _evidencias(marcas=2), _cerrar("estado", "limpieza", "resumen", "conciliacion")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "conciliación/antivirus/marcas del lote pendientes"}]}},
    {"id": "pst_copiar.ayuda", "modulo": "pst_copiar", "clase": "ayuda"},
    {"id": "pst_copiar.ayuda de borrar", "modulo": "pst_copiar", "clase": "ayuda", "argv": ["borrar", "--help"]},
]
