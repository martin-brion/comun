"""Escenarios de `captura` (diseño §4.4): `listar`, `rebotes`, `bajar` y `purgar` sobre la casilla IMAP de juguete.

La casilla de juguete lleva los cinco mensajes del lote de la ingesta viva más un aviso de rebote y una respuesta
automática. `purgar` va después de una ingesta viva `--aplicar` (la bitácora y el store que ésta deja).
"""
from .. import casos
from .ingesta_viva import CUADRE, _correr, _paso

SERVIDOR = {"servidor": True, "entorno": dict(casos.ENV_VIVA), "cuadre": CUADRE}
HOST = ["--host", "imap.ejemplo.test"]
CASILLA = "archivo@ejemplo.test"


def _bajar(lote, out="lotes_bajados", *extra):
    return {"clase": "modulo", "argv": ["bajar", "--casilla", CASILLA, "--lote", lote, "--out", "{mundo}/" + out]
            + HOST + list(extra)}


CODIGO_NUEVO_MENSAJE = '''
import base64
casilla = dobles.DOBLES["imap"].cuentas["archivo@ejemplo.test"]["carpetas"]["INBOX"]
crudo = ("From: nuevo@cliente.test\\nTo: dan@ejemplo.test\\nSubject: Llego despues\\nMessage-ID: <nuevo1@cliente.test>\\n"
         "Date: Thu, 15 Jan 2026 08:00:00 -0300\\n\\ncuerpo nuevo\\n").encode("utf-8")
casilla["mensajes"].append({"uid": casilla["uidnext"], "crudo": crudo, "flags": [], "fecha_interna": None})
casilla["uidnext"] += 1
'''
CODIGO_UIDVALIDITY = '''
dobles.DOBLES["imap"].cuentas["archivo@ejemplo.test"]["carpetas"]["INBOX"]["uidvalidity"] = 99
'''

CODIGO_PURGAR = '''
import argparse, os
import captura
a = argparse.Namespace(casilla="archivo@ejemplo.test", bitacora=os.path.join(mundo, "base", "ingesta", "ingesta.sqlite"),
                       store=os.path.join(mundo, "store"), dias=%(dias)r, aplicar=%(aplicar)r, permitir_store_local=True,
                       host="imap.ejemplo.test", cred=None)
resultado = captura.cmd_purgar(a)
'''


def _purgar(aplicar, dias=0):
    return _paso(CODIGO_PURGAR % {"aplicar": aplicar, "dias": dias})


ESCENARIOS = [
    {"id": "captura.listar", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "argv": ["listar", "--casilla", CASILLA, "--n", "3"] + HOST,
     "espera": {"salida": 0, "efecto": [{"linea": "mensaje(s) ---"}, {"llamada": "imap.UID FETCH"}]}},
    {"id": "captura.listar todo", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "argv": ["listar", "--casilla", CASILLA, "--n", "0"] + HOST,
     "espera": {"salida": 0, "efecto": [{"linea": "7 mensaje(s)"}]}},
    {"id": "captura.rebotes", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "argv": ["rebotes", "--casilla", CASILLA, "--desde", "2026-01-01"] + HOST,
     "espera": {"salida": 0, "efecto": [{"linea": "aviso(s) de rebote desde 2026-01-01"}, {"linea": "Status: 5.1.1"}]}},
    {"id": "captura.rebotes con filtro", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "argv": ["rebotes", "--casilla", CASILLA, "--desde", "2026-01-01", "--grep", "nadie@cliente.test"] + HOST,
     "espera": {"salida": 0, "efecto": [{"linea": "1 aviso(s) de rebote"}]}},
    {"id": "captura.bajar inicial", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_bajar("L-uno")],
     "espera": {"salida": [0], "efecto": [{"archivo": "lotes_bajados/L-uno.tar"}, {"archivo": "lotes_bajados/estado_captura.json"}]}},
    {"id": "captura.bajar incremental", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_bajar("L-uno"), _paso(CODIGO_NUEVO_MENSAJE), _bajar("L-dos")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"archivo": "lotes_bajados/L-dos.tar"}, {"linea": "1 mensaje(s) nuevo(s)"}]}},
    {"id": "captura.bajar con UIDVALIDITY cambiada", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_bajar("L-uno"), _paso(CODIGO_UIDVALIDITY), _bajar("L-dos")],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "UIDVALIDITY cambio"}]}},
    {"id": "captura.bajar con estado propio", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_bajar("L-uno", "lotes_bajados", "--estado", "{mundo}/estado_aparte.json")],
     "espera": {"salida": [0], "efecto": [{"archivo": "estado_aparte.json"}]}},
    {"id": "captura.bajar con lote repetido", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_bajar("L-uno"), _bajar("L-uno")],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "ya existe"}]}},
    {"id": "captura.bajar con nombre de lote invalido", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "argv": ["bajar", "--casilla", CASILLA, "--lote", "a/b", "--out", "{mundo}/lotes_bajados"] + HOST,
     "espera": {"salida": 1, "efecto": [{"linea": "--lote es el NOMBRE"}]}},
    {"id": "captura.bajar con estado de otra casilla", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "dobles": {"imap": {"cuentas": {"otra@ejemplo.test": {"clave": "x", "carpetas": {}}}}},
     "preparar": ["import json, os\nos.makedirs(os.path.join(mundo, 'lotes_bajados'), exist_ok=True)\n"
                  "open(os.path.join(mundo, 'lotes_bajados', 'estado_captura.json'), 'w').write("
                  "json.dumps({'casilla': 'otra@ejemplo.test', 'carpetas': {}}))"],
     "argv": ["bajar", "--casilla", CASILLA, "--lote", "L-uno", "--out", "{mundo}/lotes_bajados"] + HOST,
     "espera": {"salida": 1, "efecto": [{"linea": "es el estado de"}]}},
    {"id": "captura.sin credenciales", "modulo": "captura", "mundo": "viva", "servidor": True,
     "argv": ["listar", "--casilla", CASILLA] + HOST,
     "espera": {"salida": 1, "efecto": [{"linea": "sin credenciales"}]}},
    {"id": "captura.con casilla caida", "modulo": "captura", "mundo": "viva", **SERVIDOR,
     "dobles": {"imap": {"caido": True}},
     "argv": ["listar", "--casilla", CASILLA] + HOST,
     "espera": {"salida": 1, "efecto": [{"error": "ConnectionRefusedError"}]}},
    # --- purgar: después de una ingesta viva aplicada
    {"id": "captura.purgar ensayo", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_paso(_correr()), _purgar(False)],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "(ensayo: no se borra)"}]}},
    {"id": "captura.purgar aplicar", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_paso(_correr()), _purgar(True)],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "borrados"}, {"llamada": "imap.UID EXPUNGE"}]}},
    {"id": "captura.purgar aplicar dos veces", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_paso(_correr()), _purgar(True), _purgar(True)],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "borrados"}]}},
    {"id": "captura.purgar antes de la fecha", "modulo": "captura", "clase": "cadena", "mundo": "viva", **SERVIDOR,
     "pasos": [_paso(_correr()), _purgar(True, dias=7)],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "0 ingerido(s) hace mas de 7 dia(s)"}]}},
    {"id": "captura.purgar sin UIDPLUS", "modulo": "captura", "clase": "cadena", "mundo": "viva_sin_uidplus", **SERVIDOR,
     "pasos": [_paso(_correr()), _purgar(True)],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "UIDPLUS"}]}},
    {"id": "captura.purgar con un mensaje cambiado en la casilla", "modulo": "captura", "clase": "cadena", "mundo": "viva",
     **SERVIDOR,
     "pasos": [_paso(_correr()),
               _paso("c = dobles.DOBLES['imap'].cuentas['archivo@ejemplo.test']['carpetas']['INBOX']['mensajes']\n"
                     "c[0]['crudo'] = c[0]['crudo'].replace(b'Hola', b'Chau')\n"),
               _purgar(True)],
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "borrados"}]}},
    {"id": "captura.ayuda", "modulo": "captura", "clase": "ayuda", **SERVIDOR},
    {"id": "captura.ayuda de bajar", "modulo": "captura", "clase": "ayuda", "argv": ["bajar", "--help"], **SERVIDOR},
]
