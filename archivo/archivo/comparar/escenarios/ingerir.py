"""Escenarios de `ingerir` y de lo que éste usa del núcleo (diseño §4.4)."""

BASE = ["--tar", "{mundo}/lotes/L1.tar", "--padron", "{mundo}/padron_correo.json", "--casilla", "ana@ejemplo.test",
        "--lote", "L1", "--clasificacion", "{mundo}/clasificacion.json", "--trabajo", "{mundo}/trabajo",
        "--marcas", "{mundo}/marcas_outlook.json", "--censo", "{mundo}/censo_outlook.json"]
APLICAR = BASE + ["--store", "{mundo}/store", "--aplicar", "--permitir-store-local"]

# un tar que cambia entre las dos pasadas de --bytes-desde-tar: la herramienta lo tiene que notar
CODIGO_TAR_CAMBIA = '''
import os, sys
import ingerir
original = ingerir.ingerir
def envuelta(a):
    r = original(a)
    with open(a.tar, "ab") as fh:
        fh.write(b"\\0" * 512)
    return r
ingerir.ingerir = envuelta
sys.argv = ["ingerir.py"] + [x.replace("{mundo}", mundo) for x in %(argv)r]
resultado = ingerir.main()
'''

ESCENARIOS = [
    {"id": "ingerir.ensayo", "modulo": "ingerir", "argv": BASE, "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/conciliacion.json"},
                                        {"archivo": "trabajo/registro.sqlite"}]}},
    {"id": "ingerir.ensayo con malware y antivirus caido", "modulo": "ingerir", "argv": BASE,
     "mundo": "ingesta", "dobles": {"clamd": {"caido": True}},
     "espera": {"salida": 0, "efecto": [{"linea": "ensayo SIN antivirus"}]}},
    {"id": "ingerir.aplicar", "modulo": "ingerir", "argv": APLICAR, "mundo": "ingesta",
     "cuadre": [],
     "espera": {"salida": 0, "efecto": [{"linea": "OK (aplicado)"}, {"archivo": "store/_log/registro.sqlite"},
                                        {"llamada": "clamd.INSTREAM"}]}},
    {"id": "ingerir.aplicar con bytes-dir", "modulo": "ingerir", "argv": APLICAR + ["--bytes-dir", "{mundo}/staging"],
     "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "staging de --bytes-dir borrado"},
                                        {"archivo": "store/_log/registro.sqlite"}]}},
    {"id": "ingerir.aplicar con bytes-desde-tar", "modulo": "ingerir", "argv": APLICAR + ["--bytes-desde-tar"],
     "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (aplicado)"}, {"archivo": "store/_log/registro.sqlite"}]}},
    {"id": "ingerir.excluir carpeta", "modulo": "ingerir",
     "argv": BASE + ["--excluir-carpeta", "Bandeja de entrada/Archivo"], "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/conciliacion.json"}]}},
    {"id": "ingerir.eliminados entra", "modulo": "ingerir", "argv": BASE + ["--eliminados", "entra"],
     "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/indice_filas.jsonl"}]}},
    {"id": "ingerir.sin marcas ni censo", "modulo": "ingerir",
     "argv": BASE[:-4], "mundo": "ingesta",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}]}},
    {"id": "ingerir.meta con la captura", "modulo": "ingerir",
     "argv": ["--tar", "{mundo}/base/lotes/ar/C1.tar", "--padron", "{mundo}/base/padron_correo.json",
              "--casilla", "archivo@ejemplo.test", "--lote", "C1", "--clasificacion", "{mundo}/clasificacion.json",
              "--trabajo", "{mundo}/trabajo", "--meta", "{mundo}/base/meta"],
     "mundo": "viva",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/conciliacion.json"}]}},
    {"id": "ingerir.meta con la captura vencida", "modulo": "ingerir",
     "argv": ["--tar", "{mundo}/base/lotes/ar/C1.tar", "--padron", "{mundo}/base/padron_correo.json",
              "--casilla", "archivo@ejemplo.test", "--lote", "C1", "--clasificacion", "{mundo}/clasificacion.json",
              "--trabajo", "{mundo}/trabajo", "--meta", "{mundo}/base/meta", "--pendiente-horas", "1"],
     "mundo": "viva",
     "espera": {"salida": 0, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/conciliacion.json"}]}},
    {"id": "ingerir.dos lotes contra el registro", "modulo": "ingerir", "clase": "cadena", "mundo": ["ingesta", "lote_segundo"],
     "pasos": [{"clase": "modulo", "argv": APLICAR},
               {"clase": "modulo", "argv": ["--tar", "{mundo}/lotes/L2.tar", "--padron", "{mundo}/padron_correo.json",
                                            "--casilla", "ana@ejemplo.test", "--lote", "L2", "--clasificacion",
                                            "{mundo}/clasificacion.json", "--trabajo", "{mundo}/trabajo2",
                                            "--store", "{mundo}/store", "--aplicar", "--permitir-store-local"]}],
     "espera": {"salida": [0, 0], "efecto": [{"linea": "duplicados: 1"}, {"archivo": "trabajo2/conciliacion.json"}]}},
    # --- errores
    {"id": "ingerir.aplicar sin store", "modulo": "ingerir", "argv": BASE + ["--aplicar"], "mundo": "ingesta",
     "espera": {"salida": 1, "efecto": [{"linea": "--aplicar necesita --store"}]}},
    {"id": "ingerir.store no valido", "modulo": "ingerir", "argv": BASE + ["--store", "{mundo}/store", "--aplicar"],
     "mundo": "ingesta",
     "espera": {"salida": 1, "efecto": [{"linea": "--store"}]}},
    {"id": "ingerir.aplicar con antivirus caido", "modulo": "ingerir", "argv": APLICAR, "mundo": "ingesta",
     "dobles": {"clamd": {"caido": True}},
     "espera": {"salida": 0, "efecto": [{"linea": "ensayo SIN antivirus"}, {"archivo": "store/_log/registro.sqlite"}]}},
    {"id": "ingerir.lock ajeno", "modulo": "ingerir", "argv": APLICAR, "mundo": ["ingesta", "lock_fresco_ajeno"],
     "espera": {"salida": 1, "efecto": [{"linea": "--aplicar rehusado"}]}},
    {"id": "ingerir.tar que cambia", "modulo": "ingerir", "clase": "codigo",
     "codigo": CODIGO_TAR_CAMBIA % {"argv": APLICAR + ["--bytes-desde-tar"]},
     "mundo": "ingesta",
     "espera": {"salida": 1, "efecto": [{"error": "RuntimeError"}]}},
    {"id": "ingerir.ayuda", "modulo": "ingerir", "clase": "ayuda"},
]
