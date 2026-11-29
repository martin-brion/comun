"""Escenarios de `parsear` y `rtf_cuerpo` (diseño §4.4): las funciones puras sobre un árbol sintético, sin `readpst`.

El `parser/` de la casa queda como está (diseño §3.1): estos escenarios lo corren contra sí mismo. `main` va con
`correr_readpst` sustituida por una función que deja un árbol armado en el directorio de trabajo (la herramienta real
necesita el programa y su biblioteca de reloj, que acá no hay), y `LIBFAKETIME` se apunta a un archivo del mundo.
"""

PREPARAR = '''
import base64, os, sys
import ingerir
AQUI = os.path.dirname(os.path.abspath(ingerir.__file__))
sys.path.insert(0, os.path.join(AQUI, "parser"))
import parsear, rtf_cuerpo

RTF = (rb"{\\rtf1\\ansi\\ansicpg1252\\fromhtml1 \\deff0{\\fonttbl{\\f0\\fswiss\\fcharset0 Arial;}}{\\colortbl\\red0\\green0\\blue255;}\\uc1"
       rb"{\\*\\htmltag19 <html>}{\\*\\htmltag50 <body>}\\htmlrtf \\lang1034 \\htmlrtf0 {\\*\\htmltag64 <p>}\\htmlrtf {\\htmlrtf0 Hola \\'e1rbol"
       rb"\\htmlrtf\\par\\htmlrtf0}{\\*\\htmltag72 </p>}{\\*\\htmltag58 </body>}{\\*\\htmltag27 </html>}}")

def b64(d):
    b = base64.b64encode(d)
    return b"\\n".join(b[i:i + 76] for i in range(0, len(b), 76)) + b"\\n"

def eml(n, cuerpo=None, rtf=False, mid=True):
    B = b"--boundary-LibPST-iamunique-%%d_-_-" %% n
    out = b"From: a@ejemplo.test\\nTo: b@ejemplo.test\\nSubject: prueba %%d\\n" %% n
    if mid:
        out += b"Message-Id: <m%%d@ejemplo.test>\\nDate: Thu, 15 Jan 2026 09:0%%d:00 -0300\\n" %% (n, n %% 10)
    out += b"MIME-Version: 1.0\\nContent-Type: multipart/mixed;\\n\\tboundary=\\"" + B + b"\\"\\n\\n"
    if cuerpo:
        out += b"\\n--" + B + b"\\nContent-Type: text/plain; charset=\\"utf-8\\"\\n\\n" + cuerpo
    if rtf:
        out += b"\\n--" + B + b"\\n" + rtf_cuerpo.ENCABEZADO_RTF + b64(RTF) + b"\\n"
    return out + b"\\n--" + B + b"--\\n\\n"

def armar_arbol(raiz):
    """Un árbol como el que deja `readpst -e`: la carpeta del store, sus carpetas y los .eml numerados."""
    emls = {"Store/Bandeja de entrada/1.eml": eml(1, b"uno\\n"), "Store/Bandeja de entrada/2.eml": eml(2, rtf=True),
            "Store/Bandeja de entrada/10.eml": eml(10, b"diez\\n", mid=False),
            "Store/Bandeja de entrada/Subcarpeta/1.eml": eml(3, b"sub\\n"),
            "Store/Elementos enviados/1.eml": eml(4, rtf=True), "Store/Elementos enviados/notas.eml": eml(5, b"x\\n"),
            "Store/Carpeta_con_guion/1.eml": eml(6, b"g\\n"), "Store/Sin mensajes/.vacia": b"",
            "Store/Bandeja de entrada/roto.eml": b"\\xff\\xfe sin cabeceras \\x00\\n"}
    for rel, datos in emls.items():
        ruta = os.path.join(raiz, *rel.split("/"))
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        open(ruta, "wb").write(datos)
    os.remove(os.path.join(raiz, "Store", "Sin mensajes", ".vacia"))
'''.replace("%%", "%")

PURAS = PREPARAR + '''
import hashlib, json, tarfile
r = {}
r["semilla"] = parsear.semilla_de("ab" * 32), parsear.semilla_de("0" * 64)
pst = os.path.join(mundo, "ejemplo.pst")
open(pst, "wb").write(b"pst de juguete")
sha = hashlib.sha256(b"pst de juguete").hexdigest()
r["validar"] = [parsear.validar_pst(pst, None) == sha, parsear.validar_pst(pst, sha.upper()) == sha]
for nombre, args in (("falta", ("/no/existe.pst", None)), ("otro_sha", (pst, "0" * 64))):
    try:
        parsear.validar_pst(*args)
    except SystemExit as e:
        r["validar_" + nombre] = str(e)
try:
    parsear.entorno_semilla(7)
except SystemExit as e:
    r["sin_faketime"] = str(e).split(" -- ")[0].replace(parsear.LIBFAKETIME, "<libfaketime>")
parsear.LIBFAKETIME = os.path.join(mundo, "libfaketime.so")
open(parsear.LIBFAKETIME, "w").write("")
env = parsear.entorno_semilla(7, base={"PATH": "x"})
r["entorno"] = {k: env[k] for k in ("FAKETIME", "FAKETIME_FMT", "TZ", "PATH")}
r["normalizar"] = [parsear.normalizar_carpeta(x) for x in ("Store", "Store/Bandeja de entrada", "Store/Bandeja de entrada/Sub")]
r["orden"] = [parsear._orden_archivo(x) for x in ("1.eml", "10.eml", "notas.eml")]
arbol = os.path.join(mundo, "arbol")
armar_arbol(arbol)
cuerpo = parsear.procesar_cuerpos_rtf(arbol)
mensajes, errores, carpetas = parsear.escanear_arbol(arbol)
r["cuerpo_rtf"] = cuerpo
r["errores"] = errores
r["carpetas"] = sorted(carpetas)
r["mensajes"] = [{k: v for k, v in m.items() if k != "_disco"} for m in mensajes]
r["censo"] = parsear.construir_censo(mensajes, carpetas)
r["alteradas"] = parsear.detectar_carpetas_alteradas(carpetas)
lote = parsear.construir_lote_json("L1", pst, sha, ["-e"], "readpst 0.0", mensajes, errores, r["alteradas"], semilla=7, cuerpo_rtf=cuerpo)
r["lote"] = lote
r["lote_sin_semilla"] = sorted(parsear.construir_lote_json("L2", pst, sha, [], "v", [], 0, []))
ruta_tar = os.path.join(mundo, "salida.tar")
parsear.empaquetar_tar(ruta_tar, lote, r["censo"], mensajes, b"log del parser\\n")
with tarfile.open(ruta_tar) as tf:
    r["tar"] = [(m.name, m.size, m.mtime, m.mode) for m in tf.getmembers()]
r["tar_sha"] = hashlib.sha256(open(ruta_tar, "rb").read()).hexdigest()
r["quedan_en_disco"] = sum(len(f) for _d, _s, f in os.walk(arbol))
resultado = r
'''

MAIN = PREPARAR + '''
import sys
parsear.LIBFAKETIME = os.path.join(mundo, "libfaketime.so")
open(parsear.LIBFAKETIME, "w").write("")
def falso(ruta_pst, workdir, jobs, semilla):
    if %(arbol)r:
        armar_arbol(workdir)
    return ["-e", "-q", "-j", str(jobs), "-o", "<trabajo>"], b"", "readpst de juguete"
parsear.correr_readpst = falso
pst = os.path.join(mundo, "ejemplo.pst")
open(pst, "wb").write(b"pst de juguete")
os.makedirs(os.path.join(mundo, "out"), exist_ok=True)
sys.argv = ["parsear.py", "--pst", pst, "--lote", "L1", "--out", os.path.join(mundo, "out")] + %(extra)r
resultado = parsear.main()
'''


def _main(arbol=True, extra=()):
    return MAIN.replace("%(arbol)r", repr(arbol)).replace("%(extra)r", repr(list(extra)))


ESCENARIOS = [
    {"id": "parsear.funciones sobre un arbol sintetico", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "codigo": PURAS, "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "salida.tar"}]}},
    {"id": "parsear.main", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]}, "codigo": _main(),
     "espera": {"salida": 0, "efecto": [{"linea": "emls     : 8"}, {"archivo": "out/L1.tar"}, {"archivo": "out/L1.tar.sha256"}]}},
    {"id": "parsear.main con semilla y hash", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "codigo": _main(extra=["--semilla", "9", "--jobs", "2"]),
     "espera": {"salida": 0, "efecto": [{"linea": "semilla de readpst: 9 (--semilla)"}, {"archivo": "out/L1.tar"}]}},
    {"id": "parsear.main con el sha256 de otro pst", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "codigo": _main(extra=["--sha256", "0" * 64]),
     "espera": {"salida": 1, "efecto": [{"linea": "SHA-256 no coincide"}]}},
    {"id": "parsear.main sin arbol", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "codigo": _main(arbol=False),
     "espera": {"salida": 1, "efecto": [{"linea": "readpst no genero ningun arbol"}]}},
    {"id": "parsear.main con el lote repetido", "modulo": "parsear", "clase": "cadena", "mundo": {"carpetas": ["x"]},
     "pasos": [{"clase": "codigo", "codigo": _main()}, {"clase": "codigo", "codigo": _main()}],
     "espera": {"salida": [0, 1], "efecto": [{"linea": "ya existe"}]}},
    {"id": "parsear.sin readpst", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "dobles": {"programas": {"readpst": [{"rc": 0, "salida": "readpst 0.6.76\n"}]}},
     "codigo": PREPARAR + "parsear.LIBFAKETIME = os.path.join(mundo, 'f.so')\nopen(parsear.LIBFAKETIME, 'w').write('')\n"
                          "os.makedirs(os.path.join(mundo, 'trabajo'), exist_ok=True)\n"
                          "resultado = parsear.correr_readpst(os.path.join(mundo, 'x.pst'), os.path.join(mundo, 'trabajo'), 0, 5)\n",
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"llamada": "programa.readpst"}]}},
    {"id": "parsear.rtf_cuerpo", "modulo": "parsear", "clase": "codigo", "mundo": {"carpetas": ["x"]},
     "codigo": PREPARAR + '''
r = {}
for nombre, datos in (("rtf", eml(1, rtf=True)), ("con_cuerpo", eml(2, b"hola\\n", rtf=True)), ("sin_rtf", eml(3, b"x\\n"))):
    nuevo, cont = rtf_cuerpo.procesar_eml(datos)
    r[nombre] = [cont, rtf_cuerpo.sin_derivados(nuevo) == datos, len(nuevo) - len(datos)]
modo, texto = rtf_cuerpo.desencapsular(RTF)
r["desencapsular"] = [modo, texto]
r["modos"] = [rtf_cuerpo.modo_rtf(x) for x in (RTF, rb"{\\rtf1\\ansi\\fromtext hola}", rb"{\\rtf1\\ansi nativo}", b"no es rtf")]
resultado = r
''', "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
]
