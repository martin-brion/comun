"""Escenarios de `ingesta_viva` (diseño §4.4): `correr`, el diario, `backfill`, `lock`, `indice` y `registro`.

`correr --aplicar` no se puede llamar por línea de comandos sobre un store local (exige UNC o montaje CIFS): se llama
la función con el `Namespace` que arma `main`, como hacen las pruebas de la herramienta, con `permitir_store_local`.
El directorio es el SMB de juguete (`rpcclient` y `smbcacls` sobre el doble) y la credencial sale del entorno.
"""
from .. import casos

ENV = dict(casos.ENV_VIVA)

CODIGO_NS = '''
import argparse, os, sys
import acl_smb
import ingesta_viva as iv
base = os.path.join(mundo, %(base)r)
a = argparse.Namespace(base=base, store=os.path.join(mundo, "store"), lotes=os.path.join(base, "lotes"),
    meta=os.path.join(base, "meta"), padron=os.path.join(%(padron)s), clasificacion=os.path.join(mundo, "clasificacion.json"),
    antivirus="127.0.0.1:3310", hilos_relectura=4, produccion=False, sombra=True, pendiente_horas=%(horas)r,
    runtime=os.path.join(mundo, "run"), smb_servidor=acl_smb.SERVIDOR, smb_share=acl_smb.SHARE,
    smb_raiz=acl_smb.RAIZ_EN_SHARE, aplicar=%(aplicar)r, permitir_store_local=True)
%(extra)s
'''
TERM = "import signal\nsignal.signal(signal.SIGTERM, iv.terminar_por_senal)\n"
CORRER = "estado = iv.correr(a)\nresultado = {k: estado[k] for k in sorted(estado)}\n"


def _correr(base="base", padron='mundo, "base", "padron_correo.json"', horas=48, aplicar=True, extra=CORRER):
    return CODIGO_NS % {"base": base, "padron": padron, "horas": horas, "aplicar": aplicar, "extra": extra}


def _paso(codigo, **kw):
    return dict({"clase": "codigo", "codigo": codigo}, **kw)


def _lock(*argv):
    return {"clase": "modulo", "argv": ["lock"] + list(argv) + ["--store", "{mundo}/store"]}


def _store_viva(*argv):
    return {"clase": "modulo", "argv": list(argv) + ["--store", "{mundo}/store", "--permitir-store-local"]}


# lo que hace falta antes de `indice reparar`: sacar el índice colectivo publicado (el registro queda)
CODIGO_SIN_INDICE = '''
import os, shutil
carpeta = os.path.join(mundo, "store", "_indice", "colectivo")
shutil.rmtree(carpeta)
os.makedirs(carpeta)
'''
# `registro reparar`: una fila cuyo bucket no es el de su carpeta
CODIGO_BUCKET_MALO = '''
import os, sqlite3
con = sqlite3.connect(os.path.join(mundo, "store", "_log", "registro.sqlite"))
con.execute("UPDATE mensajes SET bucket = 'bucket-equivocado' WHERE rowid = (SELECT min(rowid) FROM mensajes)")
con.commit()
con.close()
'''

CUADRE = [{"archivo": b + "/ingesta/cuadre_verificado.json", "store": "store", "areas": ["colectivo", "reservado"]}
          for b in ("base", "bfbase")]
SERVIDOR = {"servidor": True, "entorno": ENV, "cuadre": CUADRE}

ESCENARIOS = [
    {"id": "ingesta_viva.correr ensayo", "modulo": "ingesta_viva", "mundo": "viva", "servidor": True,
     "argv": ["correr", "--base", "{mundo}/base", "--store", "{mundo}/store",
              "--clasificacion", "{mundo}/clasificacion.json"],
     "espera": {"salida": 0, "efecto": [{"linea": "ENSAYO: 1 lote(s) con pendientes"}]}},
    {"id": "ingesta_viva.correr aplicar con store local", "modulo": "ingesta_viva", "mundo": "viva", **SERVIDOR,
     "argv": ["correr", "--aplicar", "--base", "{mundo}/base", "--store", "{mundo}/store",
              "--clasificacion", "{mundo}/clasificacion.json", "--runtime", "{mundo}/run"],
     "espera": {"salida": 1, "efecto": [{"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.correr aplicar", "modulo": "ingesta_viva", "clase": "codigo", "mundo": "viva", **SERVIDOR,
     "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"archivo": "base/estado_ingesta.json"}, {"archivo": "store/_log/registro.sqlite"},
                                        {"llamada": "smb.agregar"}, {"linea": "ingesta: lote C1"}]}},
    {"id": "ingesta_viva.correr aplicar con permisos de produccion", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": "viva", **SERVIDOR,
     "codigo": _correr(extra="a.produccion = True\na.sombra = False\n" + CORRER),
     "espera": {"salida": 0, "efecto": [{"archivo": "base/estado_ingesta.json"}, {"llamada": "smb.leer_dacl"}]}},
    {"id": "ingesta_viva.correr aplicar con lote vencido", "modulo": "ingesta_viva", "clase": "codigo", "mundo": "viva",
     **SERVIDOR, "codigo": _correr(horas=1),
     "espera": {"salida": 0, "efecto": [{"archivo": "base/estado_ingesta.json"}, {"linea": "ingesta: lote C1"}]}},
    {"id": "ingesta_viva.correr aplicar con grupos que faltan", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": "viva_sin_grupos", **SERVIDOR, "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"archivo": "base/estado_ingesta.json"}, {"llamada": "smb.resolver"}]}},
    {"id": "ingesta_viva.correr aplicar con lock libre y dos corridas", "modulo": "ingesta_viva", "clase": "cadena",
     "mundo": "viva", **SERVIDOR,
     "pasos": [_paso(_correr()), _paso(_correr())],
     "espera": {"salida": [0, 0], "efecto": [{"archivo": "base/estado_ingesta.json"}, {"linea": "ingesta: "}]}},
    {"id": "ingesta_viva.correr aplicar con lock fresco ajeno", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": ["viva", "lock_fresco_ajeno"], **SERVIDOR, "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.correr aplicar con lock viejo ajeno", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": ["viva", "lock_viejo_ajeno"], **SERVIDOR, "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.correr aplicar sin credencial", "modulo": "ingesta_viva", "clase": "codigo", "mundo": "viva",
     "servidor": True, "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.correr aplicar con antivirus caido", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": "viva", **SERVIDOR, "dobles": {"clamd": {"caido": True}}, "codigo": _correr(),
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.corte por TERM y reanudacion", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "viva",
     **SERVIDOR,
     "pasos": [_paso(_correr(extra=TERM + CORRER), senal={"en": "smb.agregar", "vez": 2, "cual": "TERM"}), _paso(_correr())],
     "espera": {"salida": [143, 0], "efecto": [{"archivo": "base/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.backfill", "modulo": "ingesta_viva", "clase": "codigo", "mundo": "backfill", **SERVIDOR,
     "codigo": _correr(base="bfbase", padron='mundo, "padron_correo.json"', extra=
                       'a.backfill = {"tar": os.path.join(mundo, "lotes", "L1.tar"), "casilla": "ana@ejemplo.test",\n'
                       '              "censo": os.path.join(mundo, "censo_outlook.json"),\n'
                       '              "marcas": os.path.join(mundo, "marcas_outlook.json"), "excluir_carpeta": []}\n'
                       + CORRER),
     "espera": {"salida": 0, "efecto": [{"archivo": "bfbase/estado_ingesta.json"}, {"archivo": "store/_log/registro.sqlite"}]}},
    {"id": "ingesta_viva.backfill con carpeta excluida", "modulo": "ingesta_viva", "clase": "codigo",
     "mundo": "backfill", **SERVIDOR,
     "codigo": _correr(base="bfbase", padron='mundo, "padron_correo.json"', extra=
                       'a.backfill = {"tar": os.path.join(mundo, "lotes", "L1.tar"), "casilla": "ana@ejemplo.test",\n'
                       '              "censo": os.path.join(mundo, "censo_outlook.json"),\n'
                       '              "marcas": os.path.join(mundo, "marcas_outlook.json"),\n'
                       '              "excluir_carpeta": ["Bandeja de entrada/Archivo"]}\n' + CORRER),
     "espera": {"salida": 0, "efecto": [{"archivo": "bfbase/estado_ingesta.json"}]}},
    {"id": "ingesta_viva.backfill ensayo", "modulo": "ingesta_viva", "mundo": "backfill", "servidor": True,
     "argv": ["backfill", "--base", "{mundo}/bfbase", "--store", "{mundo}/store", "--padron", "{mundo}/padron_correo.json",
              "--clasificacion", "{mundo}/clasificacion.json", "--tar", "{mundo}/lotes/L1.tar",
              "--casilla", "ana@ejemplo.test", "--censo", "{mundo}/censo_outlook.json",
              "--marcas", "{mundo}/marcas_outlook.json"],
     "espera": {"salida": 0, "efecto": [{"linea": "ENSAYO:"}]}},
    {"id": "ingesta_viva.backfill en la base de la captura", "modulo": "ingesta_viva", "mundo": "backfill",
     "servidor": True,
     "argv": ["backfill", "--padron", "{mundo}/padron_correo.json", "--tar", "{mundo}/lotes/L1.tar",
              "--casilla", "ana@ejemplo.test", "--censo", "{mundo}/censo_outlook.json",
              "--marcas", "{mundo}/marcas_outlook.json"],
     "espera": {"salida": 2, "efecto": [{"linea": "carpeta aislada"}]}},
    # --- lock
    {"id": "ingesta_viva.lock ciclo", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "viva",
     "pasos": [_lock("estado"), _lock("tomar"), _lock("estado"), _lock("refrescar"), _lock("liberar"),
               _lock("estado"), _lock("refrescar")],
     "espera": {"salida": [0] * 7, "efecto": [{"linea": "lock tomado como sesión"}, {"linea": "liberado"}]}},
    {"id": "ingesta_viva.lock ajeno", "modulo": "ingesta_viva", "clase": "cadena",
     "mundo": ["viva", "lock_fresco_ajeno"],
     "pasos": [_lock("estado"), _lock("tomar"), _lock("refrescar"), _lock("liberar"), _lock("liberar", "--forzar"),
               _lock("estado")],
     "espera": {"salida": [0, 1, 1, 1, 0, 0], "efecto": [{"linea": "store ocupado por"}, {"linea": "liberado (era de"}]}},
    {"id": "ingesta_viva.lock viejo ajeno", "modulo": "ingesta_viva", "clase": "cadena",
     "mundo": ["viva", "lock_viejo_ajeno"],
     "pasos": [_lock("tomar"), _lock("liberar", "--forzar")],
     "espera": {"salida": [1, 0], "efecto": [{"linea": "lock VIEJO"}]}},
    # --- indice y registro
    {"id": "ingesta_viva.indice verificar", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_store_viva("indice", "verificar")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "registro 14 · índice 14"}]}},
    {"id": "ingesta_viva.indice reparar", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         _paso(CODIGO_SIN_INDICE),
         _store_viva("indice", "verificar"),
         _store_viva("indice", "reparar", "--padron", "{mundo}/padron_correo.json",
                     "--clasificacion", "{mundo}/clasificacion.json", "--trabajo", "{mundo}/trabajo_rep"),
         _store_viva("indice", "reparar", "--padron", "{mundo}/padron_correo.json",
                     "--clasificacion", "{mundo}/clasificacion.json", "--trabajo", "{mundo}/trabajo_rep", "--aplicar"),
         _store_viva("indice", "verificar")),
     "espera": {"salida": [0, 0, 0, 1, 0, 0, 0], "efecto": [{"linea": "ENSAYO: nada publicado"}]}},
    {"id": "ingesta_viva.indice reparar sin padron", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_store_viva("indice", "reparar")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "falta --padron"}]}},
    {"id": "ingesta_viva.registro verificar", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_store_viva("registro", "verificar")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "filas del registro que no cuadran con su carpeta: 0"}]}},
    {"id": "ingesta_viva.registro buckets", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_store_viva("registro", "buckets", "--padron", "{mundo}/padron_correo.json",
                                             "--salida", "{mundo}/buckets_nuevo.json")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"archivo": "buckets_nuevo.json"}]}},
    {"id": "ingesta_viva.registro reparar", "modulo": "ingesta_viva", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(
         _paso(CODIGO_BUCKET_MALO),
         _store_viva("registro", "verificar"),
         _store_viva("registro", "reparar", "--padron", "{mundo}/padron_correo.json", "--trabajo", "{mundo}/trabajo_rep"),
         _store_viva("registro", "reparar", "--padron", "{mundo}/padron_correo.json", "--trabajo", "{mundo}/trabajo_rep",
                     "--aplicar"),
         _store_viva("registro", "verificar")),
     "espera": {"salida": [0, 0, 0, 1, 0, 0, 0], "efecto": [{"linea": "ENSAYO: nada escrito"}]}},
    {"id": "ingesta_viva.ayuda", "modulo": "ingesta_viva", "clase": "ayuda"},
    {"id": "ingesta_viva.ayuda de correr", "modulo": "ingesta_viva", "clase": "ayuda", "argv": ["correr", "--help"]},
    {"id": "ingesta_viva.ayuda de lock", "modulo": "ingesta_viva", "clase": "ayuda", "argv": ["lock", "--help"]},
]
