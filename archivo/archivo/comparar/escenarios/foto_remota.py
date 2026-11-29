"""Escenarios de `foto_remota` (diseño §4.4): las decisiones puras, `terminar` y los verbos con el transporte doble.

`soporte_pc._correr` y `soporte_pc._pc_ok` van sustituidos por el doble de `equipo` (ganchos del mundo `fotos`); lo que
corre en el controlador de dominio (`_dc`) pasa por el `dc01` doble. Las respuestas del equipo remoto son JSON como
las de `foto_pst_remoto.ps1`, en el orden en que la herramienta las pide.
"""
import hashlib
import json

from .. import casos
from .ingesta_viva import _paso

N = len(casos.PST_BYTES)
SHA = hashlib.sha256(casos.PST_BYTES).hexdigest()
SELLO = "20260115_110000"
ORIGEN = "C:\\Users\\prueba\\ana.pst"
DESTINO_PC = "C:\\ProgramData\\Prueba\\foto-pst\\" + SELLO


def _gates(problemas=(), abierto=False, pst=True):
    return {"destino": DESTINO_PC, "total_bytes": N, "libre_bytes": 10 ** 10, "outlook_abierto": abierto,
            "problemas": list(problemas), "pst": [{"origen": ORIGEN, "archivo": "ana.pst", "bytes": N}] if pst else []}


def _ensayo(**kw):
    return json.dumps({"pc": casos.PC, "gates": _gates(**kw), "resultado": "ensayo hecho"})


MANIFIESTO = {"pst": [{"archivo": "ana.pst", "origen": ORIGEN, "sha256": SHA, "bytes": N, "duracion_s": 2}],
              "corte_utc": "2026-01-15T11:00:00Z", "carpeta": DESTINO_PC, "completo": True, "pc": casos.PC,
              "sello": SELLO}
APLICAR = json.dumps({"pc": casos.PC, "gates": _gates(), "manifiesto": MANIFIESTO, "resultado": "foto completa"})
ESTADO = json.dumps({"resultado": {"pc": casos.PC, "corte_utc": "2026-01-15T11:00:00Z", "sello": SELLO, "completo": True,
                                   "pst": [{"archivo": "ana.pst", "origen": ORIGEN, "ok": True, "bytes": N, "sha256": SHA, "copia_s": 2,
                                            "releido_sha256": SHA, "relectura_s": 1}]},
                     "tarea": {"estado": "Ready", "codigo": 0}, "estado": {"fase": "terminado"}})
RETIRAR = json.dumps({"tarea_existe": False, "carpeta_existe": False, "pantalla_ac": 600})
LIMPIAR = json.dumps({"existe": False, "borrado": DESTINO_PC})
RELEVAR = json.dumps({
    "pc": casos.PC, "equipo": {"dominio": "ejemplo.test", "usuario_interactivo": "prueba", "uptime_h": 5},
    "outlook": {"version": "16.0", "abierto": False},
    "pst": [{"gb": 0.01, "ruta": ORIGEN, "escrito_utc": "2026-01-10T00:00:00Z"}], "pst_total_gb": 0.01,
    "discos": [{"unidad": "C", "libre_gb": 100}],
    "perfiles_outlook": [{"usuario": "prueba", "idioma_office": "es-ES", "perfiles": [
        {"cuentas": [{"correo": casos.CASILLA, "entrega_pst": "ana.pst"}], "stores": [{"nombre": "ana", "pst": ORIGEN}]}]}],
    "energia": {"suspension_ac": 0}, "red": {"ip": "10.0.0.5"}, "errores_busqueda": ["D:\\privado"]})
CENSO = json.dumps({"stores": [{"nombre": "ana", "items": 3, "carpetas": [{"ruta": "Bandeja de entrada", "n": 3}],
                                 "bytes_archivo": N, "cuentas_que_entregan": [casos.CASILLA], "segundos": 4}]})
DC_ESTADO = json.dumps({"Sid": "S-1-5-21-1-2-3-4001", "Sddl": "D:(A;;FA;;;SY)", "Explicitas": 0})
DC_AGREGAR = json.dumps({"Explicitas": 1, "Respaldo": "respaldo-1.txt", "Problemas": None})
DC_QUITAR = json.dumps({"Igual": True, "DeLaCuenta": 0})


def _r(salida, script="foto_pst_remoto", **kw):
    return dict({"op": "correr", "script": script, "salida": salida}, **kw)


def _equipo(*respuestas, repetir=False):
    return {"dobles": {"equipo": {"respuestas": [dict(r, repetir=True) if repetir else r for r in respuestas]}}}


def _dc(*salidas):
    return {"dobles": {"transporte": {"respuestas": [{"op": "ps_local", "salida": s} for s in salidas]}}}


CODIGO = '''
import os, sys, foto_remota
argv = [x.replace("{mundo}", mundo) for x in %(argv)r]
%(antes)s
sys.exit(foto_remota.main(argv))
'''


def _fr(*argv, antes=""):
    return _paso(CODIGO % {"argv": list(argv), "antes": antes})


ESCENARIOS_PURAS = '''
import foto_remota
resultado = {"listo": [foto_remota.listo_para_foto(d, c, 2, s) for d, c, s in (
    ({"gates": {"problemas": [], "outlook_abierto": False}}, 0, False),
    ({"gates": {"problemas": [], "outlook_abierto": False}}, 1, False),
    ({"gates": {"problemas": ["Outlook abierto en la PC"], "outlook_abierto": True}}, 1, False),
    ({"gates": {"problemas": ["espacio en C: insuficiente"], "outlook_abierto": False}}, 0, False),
    ({"gates": {"problemas": ["espacio en C: insuficiente"], "outlook_abierto": False}}, 1, True),
    ({"gates": {"problemas": ["falta el .pst"], "outlook_abierto": False}}, 0, True),
    ({}, 0, False))],
    "unc": [foto_remota.unc("PC01", "C:\\\\x\\\\y.pst"), foto_remota.unc("pc02", "D:\\\\z")],
    "gb": [foto_remota._gb(None), foto_remota._gb(1500000000)]}
'''

NOMBRE_LOTE = '''
import foto_remota
resultado = {}
for de in ("ABC", "ABCDE", "abc", "AB1", "AB"):
    for archivo in ("ana.pst", "a:b.pst"):
        try:
            resultado[de + "|" + archivo] = foto_remota.nombre_lote("20260115", archivo, de)
        except SystemExit as e:
            resultado[de + "|" + archivo] = "rechazado: " + str(e)
try:
    foto_remota.nombre_lote("2026", "ana.pst", "ABC")
except SystemExit as e:
    resultado["fecha"] = "rechazado: " + str(e)
'''

# `limpiar` y `subidos` miran la carpeta de la foto en la PC (UNC) y los lotes del share: la carpeta de la PC se pone en
# el mundo y el lote de share lleva el manifiesto con el sello y la huella de la foto.
PREPARAR_LIMPIAR = '''
import json, os
import foto_remota
def aca(pc, ruta):
    return os.path.join(mundo, "pcs", pc, ruta.replace(":", "").replace("\\\\", "_"))
foto_remota.unc = aca
carpeta = aca("PC01", os.path.join(foto_remota.DESTINO, %(sello)r))
os.makedirs(carpeta, exist_ok=True)
man = {"pc": "PC01", "sello": %(sello)r, "pst": [{"archivo": "ana.pst", "sha256": %(sha)r, "bytes": %(n)d}]}
json.dump(man, open(os.path.join(carpeta, "manifest_foto.json"), "w"))
if %(subido)r:
    lote = os.path.join(mundo, "share", "20260115 correo ana de ABC")
    os.makedirs(lote, exist_ok=True)
    open(os.path.join(lote, "ana.pst"), "wb").write(b"x" * %(n)d)
    json.dump({"archivo": "ana.pst", "sha256": %(sha)r, "foto": {"sello": %(sello)r}}, open(os.path.join(lote, "manifest_lote.json"), "w"))
'''


def _limpiar(*extra, subido=True):
    antes = PREPARAR_LIMPIAR % {"sello": SELLO, "sha": SHA, "n": N, "subido": subido}
    return _fr("limpiar", casos.PC, "--sello", SELLO, "--base", "{mundo}/share", *extra, antes=antes)


# lo que deja la subida directa en el share: el .pst en su carpeta de lote
SUBIDO = '''
import os
destino = os.path.join(mundo, "share", "20260115 correo ana de ABC")
open(os.path.join(destino, "ana.pst"), "wb").write(b"x" * %d)
''' % N

PREPARAR = ["preparar", casos.PC, "--de", "ABC", "--fecha", "20260115", "--trabajo", "{mundo}/trabajo_fr",
            "--base", "{mundo}/share"]
PLAN = "{mundo}/trabajo_fr/plan_subida.json"

ESCENARIOS = [
    {"id": "foto_remota.relevar", "modulo": "foto_remota", "clase": "cadena", "mundo": ["pst", "fotos", _equipo(_r(RELEVAR))],
     "pasos": [_fr("relevar", casos.PC, "--json", "{mundo}/relevamiento.json")],
     "espera": {"salida": [0], "efecto": [{"linea": "total .pst: 0.01 GB"}, {"archivo": "relevamiento.json"},
                                           {"llamada": "equipo.correr"}]}},
    {"id": "foto_remota.relevar con la PC caida", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r("", rc=1, error="WinRM: no contesta"))],
     "pasos": [_fr("relevar", casos.PC)],
     "espera": {"salida": [1], "efecto": [{"linea": "fallo remoto"}]}},
    {"id": "foto_remota.ensayo", "modulo": "foto_remota", "clase": "cadena", "mundo": ["pst", "fotos", _equipo(_r(_ensayo()))],
     "pasos": [_fr("ensayo", casos.PC)],
     "espera": {"salida": [0], "efecto": [{"linea": "ensayo hecho"}]}},
    {"id": "foto_remota.ensayo con Outlook abierto", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(_ensayo(problemas=["Outlook abierto en la PC"], abierto=True)))],
     "pasos": [_fr("ensayo", casos.PC, "--pst", ORIGEN)],
     "espera": {"salida": [1], "efecto": [{"linea": "!! Outlook abierto"}]}},
    {"id": "foto_remota.aplicar", "solo_windows": True, "modulo": "foto_remota", "clase": "cadena", "mundo": ["pst", "fotos", _equipo(_r(APLICAR))],
     "pasos": [_fr("aplicar", casos.PC, "--json", "{mundo}/manifiesto.json")],
     "espera": {"salida": [0], "efecto": [{"linea": "foto completa"}, {"archivo": "manifiesto.json"}]}},
    {"id": "foto_remota.aplicar con problemas", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(json.dumps({"pc": casos.PC, "gates": _gates(problemas=["espacio en C: insuficiente"]),
                                                      "resultado": "no se hizo"})))],
     "pasos": [_fr("aplicar", casos.PC)],
     "espera": {"salida": [1], "efecto": [{"linea": "!! espacio en C"}]}},
    {"id": "foto_remota.censo", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(CENSO, script="censo_carpetas_remoto"))],
     "pasos": [_fr("censo", casos.PC, "--json", "{mundo}/censo_pc.json")],
     "espera": {"salida": [0], "efecto": [{"linea": "censo completo en"}, {"archivo": "censo_pc.json"}]}},
    {"id": "foto_remota.decisiones puras", "solo_windows": True, "modulo": "foto_remota", "clase": "codigo", "mundo": ["pst", "fotos"],
     "codigo": ESCENARIOS_PURAS, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "foto_remota.nombre del lote", "modulo": "foto_remota", "clase": "codigo", "mundo": ["pst", "fotos"],
     "codigo": NOMBRE_LOTE, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    # --- esperar a que la persona cierre Outlook
    {"id": "foto_remota.esperar y sacar la foto", "solo_windows": True, "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(_ensayo()), _r(_ensayo(problemas=["Outlook abierto en la PC"], abierto=True)),
                                       _r(_ensayo()), _r(_ensayo()), _r(APLICAR))],
     "pasos": [_fr("esperar", casos.PC, "--desde", "11:00", "--hasta", "13:00", "--cada", "600")],
     "espera": {"salida": [0], "efecto": [{"esperas": True}, {"linea": "saco la foto"}]}},
    {"id": "foto_remota.esperar sin foto", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(_ensayo(problemas=["Outlook abierto en la PC"], abierto=True)), repetir=True)],
     "pasos": [_fr("esperar", casos.PC, "--desde", "11:00", "--hasta", "12:30", "--cada", "600", "--pst", ORIGEN)],
     "espera": {"salida": [2], "efecto": [{"esperas": True}, {"linea": "no hubo foto"}]}},
    {"id": "foto_remota.esperar y cortar", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(_ensayo(problemas=["espacio en C: insuficiente"]), repetir=True))],
     "pasos": [_fr("esperar", casos.PC, "--desde", "11:00", "--hasta", "13:00", "--pst", ORIGEN)],
     "espera": {"salida": [1], "efecto": [{"linea": "problema que no se resuelve esperando"}]}},
    # --- subida directa al share
    {"id": "foto_remota.preparar ensayo", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr"]}, _equipo(_r(_ensayo()))],
     "pasos": [_fr(*PREPARAR)],
     "espera": {"salida": [0], "efecto": [{"linea": "ENSAYO: nada escrito"}]}},
    {"id": "foto_remota.preparar aplicar", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr"]}, _equipo(_r(_ensayo())), _dc(DC_ESTADO, DC_AGREGAR)],
     "pasos": [_fr(*PREPARAR, "--aplicar")],
     "espera": {"salida": [0], "efecto": [{"archivo": "trabajo_fr/plan_subida.json"}, {"llamada": "transporte.ps_local"}]}},
    {"id": "foto_remota.preparar con la carpeta del lote ya hecha", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr", "share/20260115 correo ana de ABC"]}, _equipo(_r(_ensayo()))],
     "pasos": [_fr(*PREPARAR)],
     "espera": {"salida": [1], "efecto": [{"linea": "!! ya existe"}]}},
    {"id": "foto_remota.terminar", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr"]},
               _equipo(_r(_ensayo()), _r(ESTADO), _r(RETIRAR)), _dc(DC_ESTADO, DC_AGREGAR, DC_QUITAR)],
     "pasos": [_fr(*PREPARAR, "--aplicar"), _paso(SUBIDO),
               _fr("terminar", casos.PC, "--subida", PLAN, "--sello", SELLO, "--aplicar")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "subida 20260115_110000 completa"},
                                                {"archivo": "share/20260115 correo ana de ABC/manifest_lote.json"}]}},
    {"id": "foto_remota.terminar en ensayo", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr"]},
               _equipo(_r(_ensayo()), _r(ESTADO)), _dc(DC_ESTADO, DC_AGREGAR)],
     "pasos": [_fr(*PREPARAR, "--aplicar"), _paso(SUBIDO), _fr("terminar", casos.PC, "--subida", PLAN, "--sello", SELLO)],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "ENSAYO: escribiria 1 manifiestos"}]}},
    {"id": "foto_remota.terminar con la DACL que no vuelve", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", {"carpetas": ["trabajo_fr"]},
               _equipo(_r(_ensayo()), _r(ESTADO), _r(RETIRAR)),
               _dc(DC_ESTADO, DC_AGREGAR, json.dumps({"Igual": False, "DeLaCuenta": 2}))],
     "pasos": [_fr(*PREPARAR, "--aplicar"), _paso(SUBIDO),
               _fr("terminar", casos.PC, "--subida", PLAN, "--sello", SELLO, "--aplicar")],
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "la DACL no volvio a la previa"}]}},
    {"id": "foto_remota.terminar con sello invalido", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos"],
     "pasos": [_fr("terminar", casos.PC, "--subida", PLAN, "--sello", "ayer")],
     "espera": {"salida": [1], "efecto": [{"linea": "--sello invalido"}]}},
    {"id": "foto_remota.limpiar ensayo", "modulo": "foto_remota", "clase": "cadena", "mundo": ["pst", "fotos"],
     "pasos": [_limpiar()],
     "espera": {"salida": [0], "efecto": [{"linea": "subido  ana.pst"}, {"linea": "ENSAYO: se borraria"}]}},
    {"id": "foto_remota.limpiar aplicar", "modulo": "foto_remota", "clase": "cadena",
     "mundo": ["pst", "fotos", _equipo(_r(LIMPIAR))],
     "pasos": [_limpiar("--aplicar")],
     "espera": {"salida": [0], "efecto": [{"linea": "OK foto borrada"}]}},
    {"id": "foto_remota.limpiar con un pst sin subir", "modulo": "foto_remota", "clase": "cadena", "mundo": ["pst", "fotos"],
     "pasos": [_limpiar("--aplicar", subido=False)],
     "espera": {"salida": [1], "efecto": [{"linea": "no se borra la foto"}]}},
    {"id": "foto_remota.ayuda", "modulo": "foto_remota", "clase": "ayuda", "mundo": ["pst", "fotos"]},
]
