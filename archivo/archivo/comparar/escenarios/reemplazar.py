"""Escenarios de `reemplazar` (diseño §4.4): los `.eml` guardados sin cuerpo contra su re-parseo con cuerpo.

El mundo se arma con `preparar`, con las funciones de la herramienta que corre (`ingerir.clave_de`, `rtf_cuerpo`):
un store local con un registro y cuatro mensajes guardados, y un lote nuevo del parser (con `cuerpo_rtf` en `lote.json`).
"""

PREPARAR = r'''
import base64, email, email.policy, hashlib, io, json, os, sys, tarfile
import ingerir
from comun import modelo
AQUI = os.path.dirname(os.path.abspath(ingerir.__file__))
sys.path.insert(0, os.path.join(AQUI, "parser"))
import rtf_cuerpo

RTF_HTML = (rb"{\rtf1\ansi\ansicpg1252\fromhtml1 \deff0{\fonttbl{\f0\fswiss\fcharset0 Arial;}}{\colortbl\red0\green0\blue255;}\uc1"
            rb"{\*\htmltag19 <html>}{\*\htmltag50 <body>}\htmlrtf \lang1034 \htmlrtf0 {\*\htmltag64 <p>}\htmlrtf {\htmlrtf0 Hola \'e1rbol"
            rb"\htmlrtf\par\htmlrtf0}{\*\htmltag72 </p>}{\*\htmltag58 </body>}{\*\htmltag27 </html>}}")
PDF = (b"x.pdf", b"application/pdf", b"%PDF-1.4 prueba")

def b64(d):
    b = base64.b64encode(d)
    return b"\n".join(b[i:i + 76] for i in range(0, len(b), 76)) + b"\n"

def readpst(n, plano=None, rtf=None, adjuntos=()):
    B = b"--boundary-LibPST-iamunique-%d_-_-" % n
    out = (b"From: a@ejemplo.test\nTo: b@ejemplo.test\nSubject: prueba %d\nMessage-Id: <m%d@ejemplo.test>\n" % (n, n)
           + b"MIME-Version: 1.0\nContent-Type: multipart/mixed;\n\tboundary=\"" + B + b"\"\n\n")
    if plano:
        out += b"\n--" + B + b"\nContent-Type: text/plain; charset=\"utf-8\"\n\n" + plano
    if rtf is not None:
        out += b"\n--" + B + b"\n" + rtf_cuerpo.ENCABEZADO_RTF + b64(rtf) + b"\n"
    for nombre, tipo, datos in adjuntos:
        out += (b"\n--" + B + b"\nContent-Type: " + tipo + b"\nContent-Transfer-Encoding: base64\n"
                b"Content-Disposition: attachment; filename=\"" + nombre + b"\"\n\n" + b64(datos) + b"\n")
    return out + b"\n--" + B + b"--\n\n"

def nuevo(datos):
    return rtf_cuerpo.procesar_eml(datos)[0]

def msg(datos):
    return email.message_from_bytes(datos, policy=email.policy.compat32)

viejos = {"html": readpst(50, adjuntos=[PDF]), "ya_tenia": readpst(53, plano=b"ya tenia cuerpo\n"),
          "otro_adjunto": readpst(54, adjuntos=[PDF])}
nuevos = [nuevo(readpst(50, rtf=RTF_HTML, adjuntos=[PDF])), nuevo(readpst(53, rtf=RTF_HTML)),
          nuevo(readpst(56, rtf=RTF_HTML))]
if @RECHAZO@:
    nuevos.append(nuevo(readpst(54, rtf=RTF_HTML, adjuntos=[(b"x.pdf", b"application/pdf", b"OTRO")])))
store = os.path.join(mundo, "store")
os.makedirs(os.path.join(store, "_log"), exist_ok=True)
filas = {}
for datos in viejos.values():
    clave = ingerir.clave_de(msg(datos))[0]
    b1 = modelo.bucket_id("colectivo", ["ANA"])
    rel = "store\\colectivo\\%s\\%s\\%s.eml" % (b1, clave[:2], clave)
    ruta = os.path.join(store, *rel.split("\\"))
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "wb") as fh:
        fh.write(datos)
    filas[clave] = {"area": "colectivo", "bucket": b1, "archivo": rel, "identidades": ["ANA"],
                    "fuentes": [{"casilla": "ana@ejemplo.test", "carpeta": "Bandeja", "lote": "L0"}]}
ingerir.registro_escribir(os.path.join(store, "_log", "registro.sqlite"), filas)
mensajes = [{"archivo": "eml/Bandeja/%d.eml" % i, "carpeta": "Bandeja", "bytes": len(d),
             "sha256": hashlib.sha256(d).hexdigest(), "message_id": None, "fecha": None}
            for i, d in enumerate(nuevos, 1)]
lote = {"lote": "L9", "fuente": "pst", "origen": "p.pst", "sha256_origen": "0" * 64, "opciones": ["-e"],
        "generado": "2026-01-14T00:00:00+00:00", "n_eml": len(mensajes), "n_errores": 0, "cuerpo_rtf": @CUERPO_RTF@}
os.makedirs(os.path.join(mundo, "lotes"), exist_ok=True)
with tarfile.open(os.path.join(mundo, "lotes", "nuevo.tar"), "w", format=tarfile.GNU_FORMAT, encoding="utf-8") as tar:
    metas = (("lote.json", json.dumps(lote).encode()), ("censo_fuente.json", b"[]"),
             ("mensajes.jsonl", "".join(json.dumps(f) + "\n" for f in mensajes).encode()), ("herramienta.log", b""))
    for nombre, d in metas + tuple((f["archivo"], e) for f, e in zip(mensajes, nuevos)):
        info = tarfile.TarInfo(nombre)
        info.size = len(d)
        tar.addfile(info, io.BytesIO(d))
'''


def _mundo(rechazo=True, cuerpo_rtf=None):
    cuerpo_rtf = {} if cuerpo_rtf is None else cuerpo_rtf
    return {"preparar": [PREPARAR.replace("@RECHAZO@", repr(rechazo)).replace("@CUERPO_RTF@", repr(cuerpo_rtf))]}


ARGV = ["--tar", "{mundo}/lotes/nuevo.tar", "--store", "{mundo}/store", "--trabajo", "{mundo}/trabajo",
        "--permitir-store-local"]

ESCENARIOS = [
    {"id": "reemplazar.ensayo", "modulo": "reemplazar", "argv": ARGV, "mundo": _mundo(),
     "espera": {"salida": 1, "efecto": [{"linea": "OK (ensayo)"}, {"archivo": "trabajo/reemplazo.json"},
                                        {"linea": "rechazado"}]}},
    {"id": "reemplazar.aplicar", "modulo": "reemplazar", "argv": ARGV + ["--aplicar"], "mundo": _mundo(),
     "espera": {"salida": 1, "efecto": [{"linea": "OK (aplicado)"}, {"archivo": "trabajo/indice_cuerpos.jsonl"}]}},
    {"id": "reemplazar.aplicar sin rechazos", "modulo": "reemplazar", "argv": ARGV + ["--aplicar"],
     "mundo": _mundo(rechazo=False),
     "espera": {"salida": 0, "efecto": [{"linea": "aplicados y releídos"}]}},
    {"id": "reemplazar.aplicar con lock ajeno", "modulo": "reemplazar", "argv": ARGV + ["--aplicar"],
     "mundo": [_mundo(), "lock_fresco_ajeno"],
     "espera": {"salida": 1, "efecto": [{"linea": "--aplicar rehusado"}]}},
    {"id": "reemplazar.tar de un parser viejo", "modulo": "reemplazar", "argv": ARGV, "mundo": _mundo(cuerpo_rtf=False),
     "espera": {"salida": 1, "efecto": [{"linea": "no es de un parser de PST que conserva el RTF"}]}},
    {"id": "reemplazar.store sin registro", "modulo": "reemplazar", "argv": ARGV,
     "mundo": {"carpetas": ["store/_log"], "archivos": {"lotes/nuevo.tar": "x"}},
     "espera": {"salida": 1, "efecto": [{"linea": "no hay registro"}]}},
    {"id": "reemplazar.store que no es del share", "modulo": "reemplazar",
     "argv": ["--tar", "{mundo}/lotes/nuevo.tar", "--store", "{mundo}/store", "--trabajo", "{mundo}/trabajo"],
     "mundo": _mundo(),
     "espera": {"salida": 1, "efecto": [{"linea": "--store"}]}},
    {"id": "reemplazar.ayuda", "modulo": "reemplazar", "clase": "ayuda"},
]
