"""La base portada: la huella de cada definición de la herramienta en uso, tal como se portó (diseño §5).

    {"_base": {"esquema": 2, "huella": "..."},
     "ingerir.py": {"<imports y sentencias sueltas>": "<huella>", "REINTENTOS_RED": "<huella>", ...},
     "comun/modelo.py": {...},
     "acl-correo.ps1": {"<archivo>": "<huella del texto con fin de línea \\n>"}}

- `.py`: `huellas_de_funciones`: un `def`, una `class` o una asignación a un solo nombre de nivel superior dan una
  huella cada uno; lo demás va junto a `<imports y sentencias sueltas>`. La huella es el SHA-256 (en base32, ver `_huella`) del **texto fuente**
  de la definición (con sus decoradores), no de `ast.dump`: el volcado del árbol cambia entre versiones de Python
  (3.11 y 3.12 no dan lo mismo) y el texto no. Antes de calcularla, el texto pierde lo que no es código: los fines
  de línea pasan a `\\n`, se quitan los docstrings y los comentarios, los espacios al final de cada línea y las
  líneas en blanco (salvo las que son parte de un literal de varias líneas). Cambiar el código cambia la huella;
  cambiar la prosa, no.
- Lo demás (`.ps1`, `.conf`, `.prf`): la misma huella del texto entero con los fines de línea pasados a `\\n`.
- La clave de un archivo es relativa a los módulos del lado, o `"<alias>:<rel>"` con un alias de la receta (`lados`).
- Un nombre que la compuerta del repo rechaza se guarda como `"#<sha256(nombre)[:16]>"`, y se verifica igual.
"""
import ast
import base64
import hashlib
import io
import json
import os
import tokenize

AQUI = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(AQUI, "base_portada.json")
SUELTAS = "<imports y sentencias sueltas>"
ARCHIVO = "<archivo>"
ESQUEMA = {"esquema": 2, "huella": "sha256 (base32) del texto fuente por definición de nivel superior, sin docstrings, "
                                   "comentarios ni líneas en blanco, fines de línea \\n"}


def _col(linea, desplazamiento):
    """El desplazamiento en bytes UTF-8 de `ast` (`col_offset`) pasado a caracteres de `linea`."""
    return len(linea.encode("utf-8")[:desplazamiento].decode("utf-8", "ignore"))


def _es_docstring(nodo):
    cuerpo = getattr(nodo, "body", None)
    return (isinstance(cuerpo, list) and bool(cuerpo) and isinstance(cuerpo[0], ast.Expr)
            and isinstance(getattr(cuerpo[0], "value", None), ast.Constant) and isinstance(cuerpo[0].value.value, str))


class _Fuente:
    """El texto fuente de un archivo sin comentarios ni docstrings, con las mismas líneas que el original (lo que se
    quita deja la línea vacía, no la borra) para que las posiciones de `ast` sigan valiendo."""

    def __init__(self, texto, arbol):
        self.original = texto.split("\n")
        self.lineas = list(self.original)
        quitar = []          # (línea1, col1, línea2, col2), en caracteres, líneas desde 1
        doc = set()
        for n in ast.walk(arbol):
            if _es_docstring(n):
                e = n.body[0]
                doc.add(id(e.value))
                quitar.append((e.lineno, _col(self.original[e.lineno - 1], e.col_offset),
                               e.end_lineno, _col(self.original[e.end_lineno - 1], e.end_col_offset)))
        for tok in tokenize.generate_tokens(io.StringIO(texto).readline):
            if tok.type == tokenize.COMMENT:
                fila = tok.start[0]
                linea = self.original[fila - 1]
                col = len(linea) - len(tok.string) if linea.endswith(tok.string) else linea.rfind(tok.string)
                quitar.append((fila, col, fila, len(linea)))
        for l1, c1, l2, c2 in sorted(quitar, reverse=True):
            self.lineas[l1 - 1] = self.lineas[l1 - 1][:c1] + self.lineas[l2 - 1][c2:]
            for i in range(l1, l2):
                self.lineas[i] = ""
        # las líneas de adentro de un literal de varias líneas son datos: no se les quita nada
        self.protegidas = set()
        for n in ast.walk(arbol):
            if isinstance(n, (ast.Constant, ast.JoinedStr)) and id(n) not in doc                     and (isinstance(n, ast.JoinedStr) or isinstance(n.value, (str, bytes)))                     and n.end_lineno > n.lineno:
                self.protegidas.update(range(n.lineno, n.end_lineno))

    def texto(self, nodo):
        """El texto normalizado de `nodo` (con los decoradores, si los tiene)."""
        decoradores = getattr(nodo, "decorator_list", None) or []
        if decoradores:
            inicio = (min(d.lineno for d in decoradores), 0)
        else:
            inicio = (nodo.lineno, _col(self.original[nodo.lineno - 1], nodo.col_offset))
        fin = (nodo.end_lineno, _col(self.original[nodo.end_lineno - 1], nodo.end_col_offset))
        salida = []
        for fila in range(inicio[0], fin[0] + 1):
            linea = self.lineas[fila - 1]
            if fila == fin[0]:
                linea = linea[:fin[1]]
            if fila == inicio[0]:
                linea = linea[inicio[1]:]
            if fila not in self.protegidas:
                linea = linea.rstrip()
                if not linea:
                    continue
            salida.append(linea)
        return "\n".join(salida)


def _huella(datos):
    """SHA-256 de `datos` en base32 en minúsculas, sin relleno (52 caracteres). No es hexadecimal a propósito: una
    huella en hexadecimal puede traer, por azar, 11 dígitos seguidos con la forma de un CUIT válido, y la compuerta de
    datos inventados del repo los rechaza; en base32 los dígitos son pocos (2 a 7) y eso no pasa."""
    return base64.b32encode(hashlib.sha256(datos).digest()).decode("ascii").lower().rstrip("=")


def _sha(texto):
    """La huella del texto con el esquema por delante: una huella de otro esquema nunca coincide."""
    return _huella(f"esquema {ESQUEMA['esquema']}\n{texto}".encode("utf-8"))


def huellas_de_funciones(ruta):
    """{nombre: sha256} de cada definición de nivel superior, del texto fuente sin prosa: cambia si cambia el código,
    no los comentarios, los docstrings ni la versión de Python que la calcula."""
    with open(ruta, "rb") as fh:
        texto = fh.read().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    arbol = ast.parse(texto)
    fuente = _Fuente(texto, arbol)
    out, resto = {}, []
    for nodo in arbol.body:
        nombre = None
        if isinstance(nodo, (ast.FunctionDef, ast.ClassDef)):
            nombre = nodo.name
        elif isinstance(nodo, ast.Assign) and len(nodo.targets) == 1 and isinstance(nodo.targets[0], ast.Name):
            nombre = nodo.targets[0].id
        if nombre is None:
            # imports y demás sentencias sueltas (sin el docstring del módulo): una sola huella entre todas
            if not (isinstance(nodo, ast.Expr) and isinstance(getattr(nodo, "value", None), ast.Constant)):
                resto.append(fuente.texto(nodo))
            continue
        out[nombre] = _sha(fuente.texto(nodo))
    out[SUELTAS] = _sha("\n".join(resto))
    return out


def huella_texto(ruta):
    with open(ruta, "rb") as fh:
        datos = fh.read()
    return {ARCHIVO: _huella(datos.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))}


def huellas(ruta):
    return huellas_de_funciones(ruta) if ruta.endswith(".py") else huella_texto(ruta)


def oculto(nombre):
    return "#" + hashlib.sha256(nombre.encode("utf-8")).hexdigest()[:16]


def compuerta_del_repo():
    """La función que dice si un nombre lo rechaza la compuerta del repo (`scripts/verificar_identificadores.py`),
    o None si el componente no está dentro de su repo (por ejemplo, en una entrega)."""
    import importlib.util
    from pathlib import Path
    raiz = Path(AQUI).resolve().parents[2]
    script = raiz / "scripts" / "verificar_identificadores.py"
    manifiesto = raiz / "scripts" / "identificadores.hashes.json"
    if not (script.is_file() and manifiesto.is_file()):
        return None
    import sys
    spec = importlib.util.spec_from_file_location("_archivo_compuerta", str(script))
    m = importlib.util.module_from_spec(spec)
    antes, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # nada de __pycache__ en scripts/
    try:
        spec.loader.exec_module(m)
    finally:
        sys.dont_write_bytecode = antes
    grupos, _excepciones = m.cargar(manifiesto, raiz)
    return lambda nombre: bool(m.coincidencias(nombre, grupos))


def generar(archivo_de, claves, rechaza):
    """La base de las `claves`: `archivo_de(clave)` da la ruta. `rechaza(nombre)` dice si la compuerta lo rechaza:
    ese nombre (o la clave entera) se guarda con hash."""
    base = {"_base": dict(ESQUEMA)}
    for clave in sorted(claves):
        if rechaza(clave):
            raise ValueError(f"la compuerta rechaza el nombre de un archivo de la base ({oculto(clave)}): "
                             "un archivo se nombra por su ruta de módulo")
        ruta = archivo_de(clave)
        if not os.path.isfile(ruta):
            raise FileNotFoundError(f"{clave}: no está en --anterior")
        base[clave] = {(oculto(n) if rechaza(n) else n): h for n, h in sorted(huellas(ruta).items())}
    return base


def nombres(base, clave):
    """Los nombres de nivel superior de un archivo de la base (los ocultos, con su `#`)."""
    return [n for n in base.get(clave, {}) if n not in (SUELTAS, ARCHIVO)]


def comparar_con(base, ahora_de):
    """Lo que cambió: `ahora_de(clave)` da las huellas de hoy o None si el archivo no está."""
    cambios = []
    if (base.get("_base") or {}).get("esquema") != ESQUEMA["esquema"]:
        cambios.append("la base es de otro esquema de huellas: hay que generarla de nuevo con `base --generar`")
    for clave in sorted(k for k in base if not k.startswith("_")):
        ahora = ahora_de(clave)
        if ahora is None:
            cambios.append(f"{clave}: no está en --anterior")
            continue
        antes = base[clave]
        ocultos = {n for n in antes if n.startswith("#")}
        ahora = {(oculto(n) if oculto(n) in ocultos else n): h for n, h in ahora.items()}
        cambios += [f"{clave}: {n} es nueva" for n in sorted(set(ahora) - set(antes))]
        cambios += [f"{clave}: {n} ya no está" for n in sorted(set(antes) - set(ahora))]
        cambios += [f"{clave}: {n} cambió" for n in sorted(set(ahora) & set(antes)) if ahora[n] != antes[n]]
    return cambios


def verificar(base, archivo_de):
    def ahora_de(clave):
        ruta = archivo_de(clave)
        return huellas(ruta) if os.path.isfile(ruta) else None
    return comparar_con(base, ahora_de)


def cargar(ruta=BASE):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


def guardar(base, ruta):
    with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(base, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
