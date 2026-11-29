"""Comparar scripts: una sola forma, para `comparar ps1` y para las llamadas al transporte (diseño §4.5, §4.7).

- PowerShell: token por token con `[System.Management.Automation.PSParser]::Tokenize`, sin los tokens `Comment` y
  sin los saltos de línea que quedan al sacarlos. Cada token se compara por su tipo y su texto tal como está en el
  script (con sus comillas), con los fines de línea pasados a `\\n`. Sin PowerShell (Linux), se saltea y se dice.
- `.conf` y `.prf`: línea por línea, sin las líneas de comentario (`#` o `;` al principio) ni las vacías, con los
  fines de línea pasados a `\\n`.

`PLANTILLAS` dice qué plantilla del componente corresponde a qué script de la herramienta en uso (diseño §1, §5).
"""
import base64
import difflib
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

#: plantilla (relativa al paquete `archivo`) → script de la herramienta en uso (relativo a sus módulos).
PLANTILLAS = (
    ("plugins/ad/ps1/acl-correo.ps1.plantilla", "acl-correo.ps1"),
    ("plugins/ad/ps1/acl-bootstrap.ps1.plantilla", "acl-bootstrap.ps1"),
    ("plugins/ad/ps1/grupos-correo.ps1.plantilla", "grupos-correo.ps1"),
    ("plugins/ad/ps1/svc-correo-ad.ps1.plantilla", "svc-correo-ad.ps1"),
    ("plugins/ad/ps1/svc-correo-acl.ps1.plantilla", "svc-correo-acl.ps1"),
    ("plugins/ad/ps1/lote-lectura-svc.ps1.plantilla", "lote-lectura-svc.ps1"),
    ("plugins/ad/ps1/lote-escritura-pc.ps1.plantilla", "lote-escritura-pc.ps1"),
    ("plugins/ad/ps1/foto_pst_remoto.ps1.plantilla", "foto_pst_remoto.ps1"),
    ("plugins/outlook/ps1/censo_carpetas_remoto.ps1.plantilla", "censo_carpetas_remoto.ps1"),
    ("plugins/outlook/ps1/censo_carpetas_usuario.ps1.plantilla", "censo_carpetas_usuario.ps1"),
    ("plugins/outlook/imap_local/regenerado.conf.plantilla", "imap_local/f8.conf"),
    ("plugins/outlook/imap_local/regenerado.prf.plantilla", "imap_local/f8.prf"),
)

_TOKENIZAR = r'''
$ErrorActionPreference = 'Stop'
foreach ($linea in [IO.File]::ReadAllLines($env:ARCHIVO_COMPARAR_TOKENS)) {
  $texto = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($linea))
  $errores = $null
  $tokens = [System.Management.Automation.PSParser]::Tokenize($texto, [ref]$errores)
  [Console]::Out.WriteLine('==')
  foreach ($t in $tokens) {
    $crudo = $texto.Substring($t.Start, $t.Length)
    [Console]::Out.WriteLine($t.Type.ToString() + "`t" + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($crudo)))
  }
  foreach ($e in $errores) {
    [Console]::Out.WriteLine("ParseError`t" + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$e.Message)))
  }
}
'''

_CACHE = {}
_EXE = []


def powershell():
    """El ejecutable de PowerShell, o None. En Linux solo `pwsh` (nunca el de Windows por la interoperabilidad)."""
    if not _EXE:
        candidatos = ("powershell", "pwsh") if os.name == "nt" else ("pwsh",)
        _EXE.append(next((shutil.which(c) for c in candidatos if shutil.which(c)), None))
    return _EXE[0]


def es_ps1(nombre):
    n = (nombre or "").lower()
    return n.endswith((".ps1", ".ps1.plantilla", ".psm1")) or not n.endswith((".conf", ".prf", ".conf.plantilla",
                                                                              ".prf.plantilla"))


def _normalizar(tokens):
    salida = []
    for tipo, texto in tokens:
        if tipo == "Comment":
            continue
        if tipo in ("NewLine", "LineContinuation"):
            texto = texto.replace("\r\n", "\n").replace("\r", "\n")
            if tipo == "NewLine" and (not salida or salida[-1][0] == "NewLine"):
                continue
        salida.append((tipo, texto))
    while salida and salida[-1][0] == "NewLine":
        salida.pop()
    return salida


def tokens(textos):
    """`[[(tipo, texto)], ...]` de cada script, ya sin comentarios; None si no hay PowerShell."""
    exe = powershell()
    if exe is None:
        return None
    faltan = [t for t in dict.fromkeys(textos) if hashlib.sha256(t.encode("utf-8")).hexdigest() not in _CACHE]
    if faltan:
        with tempfile.TemporaryDirectory(prefix="archivo_tokens_") as d:
            entrada = os.path.join(d, "scripts.txt")
            with open(entrada, "w", encoding="ascii") as fh:
                fh.write("\n".join(base64.b64encode(t.encode("utf-8")).decode("ascii") for t in faltan) + "\n")
            p = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-EncodedCommand",
                                base64.b64encode(_TOKENIZAR.encode("utf-16-le")).decode("ascii")],
                               capture_output=True, text=True, timeout=300,
                               env=dict(os.environ, ARCHIVO_COMPARAR_TOKENS=entrada))
        if p.returncode != 0:
            raise RuntimeError(f"PowerShell no pudo tokenizar ({p.returncode}): {p.stderr.strip()[:500]}")
        bloques = []
        for linea in p.stdout.splitlines():
            if linea == "==":
                bloques.append([])
            elif "\t" in linea and bloques:
                tipo, b64 = linea.split("\t", 1)
                bloques[-1].append((tipo, base64.b64decode(b64).decode("utf-8")))
        if len(bloques) != len(faltan):
            raise RuntimeError("PowerShell devolvió otra cantidad de scripts que los pedidos")
        for t, b in zip(faltan, bloques):
            _CACHE[hashlib.sha256(t.encode("utf-8")).hexdigest()] = _normalizar(b)
    return [_CACHE[hashlib.sha256(t.encode("utf-8")).hexdigest()] for t in textos]


def lineas_conf(texto):
    salida = []
    for linea in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = linea.strip()
        if not s or s.startswith(("#", ";")):
            continue
        salida.append(linea.rstrip())
    return salida


def forma(texto, nombre="script.ps1"):
    """La forma comparable de un script: lista de tokens, o de líneas para `.conf`/`.prf`; None sin PowerShell."""
    if es_ps1(nombre):
        t = tokens([texto])
        return None if t is None else [f"{a}\t{b}" for a, b in t[0]]
    return lineas_conf(texto)


def comparar(viejo, nuevo, nombre="script.ps1", limite=80):
    """`(igual, diff)`; `igual` es None si no se pudo comparar (sin PowerShell)."""
    a, b = forma(viejo, nombre), forma(nuevo, nombre)
    if a is None or b is None:
        return None, ["sin PowerShell: se saltea"]
    if a == b:
        return True, []
    return False, list(difflib.unified_diff(a, b, "anterior", "nueva", lineterm="", n=2))[:limite]


def leer(ruta):
    with open(ruta, encoding="utf-8-sig", newline="") as fh:
        return fh.read()


CODIGO_ARMAR = r'''
import os
try:
    import politicas_archivo  # noqa: F401  (registra la configuración de la casa, si la hay)
except ImportError as e:
    if getattr(e, "name", None) != "politicas_archivo":
        raise
import archivo
from archivo import plantillas
base = os.path.dirname(archivo.__file__)
resultado = {}
for rel in RELATIVAS:
    ruta = rel if os.path.isabs(rel) else os.path.join(base, *rel.split("/"))
    if not os.path.isfile(ruta):
        resultado[rel] = None
        continue
    try:
        resultado[rel] = {"texto": plantillas.leer(ruta)}
    except Exception as e:
        resultado[rel] = {"error": type(e).__name__ + ": " + str(e)}
'''


def codigo_armar(relativas):
    return "RELATIVAS = %r\n" % (list(relativas),) + CODIGO_ARMAR


def informe(pares, armados, viejo_de):
    """Compara cada `(plantilla, viejo)`. `armados[plantilla]` = `{"texto"}` | `{"error"}` | None; `viejo_de(rel)` da
    el texto viejo o None. Devuelve `[(estado, plantilla, viejo, diff)]` con estado `igual`, `DISTINTO`, `FALTA`,
    `ERROR` o `salteado`."""
    filas = []
    for plantilla, viejo in pares:
        a = armados.get(plantilla)
        tv = viejo_de(viejo)
        if a is None:
            filas.append(("FALTA", plantilla, viejo, ["la plantilla no está en el componente"]))
            continue
        if "error" in a:
            filas.append(("ERROR", plantilla, viejo, [a["error"]]))
            continue
        if tv is None:
            filas.append(("FALTA", plantilla, viejo, ["el script no está en --anterior"]))
            continue
        igual, diff = comparar(tv, a["texto"], viejo)
        filas.append(("salteado" if igual is None else ("igual" if igual else "DISTINTO"), plantilla, viejo, diff))
    return filas


def main_texto(filas, salida=None):
    salida = salida or sys.stdout
    for estado, plantilla, viejo, diff in filas:
        print(f"{estado:<9} {viejo}  ←  {plantilla}", file=salida)
        if estado not in ("igual",):
            for linea in diff[:20]:
                print("    " + linea, file=salida)
