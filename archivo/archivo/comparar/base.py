"""La base portada: la huella de cada definición de la herramienta en uso, tal como se portó (diseño §5).

    {"_base": {"esquema": 1, "huella": "..."},
     "ingerir.py": {"<imports y sentencias sueltas>": "<sha256>", "REINTENTOS_RED": "<sha256>", ...},
     "comun/modelo.py": {...},
     "acl-correo.ps1": {"<archivo>": "<sha256 del texto con fin de línea \\n>"}}

- `.py`: `huellas_de_funciones`, la de `mail` sin cambios: un `def`, una `class` o una asignación a un solo nombre de
  nivel superior dan una huella cada uno (`ast.dump` sin docstrings: no cuentan ni la prosa ni los comentarios); lo
  demás va junto a `<imports y sentencias sueltas>`.
- Lo demás (`.ps1`, `.conf`, `.prf`): SHA-256 del texto entero con los fines de línea pasados a `\\n`.
- La clave de un archivo es relativa a los módulos del lado, o `"<alias>:<rel>"` con un alias de la receta (`lados`).
- Un nombre que la compuerta del repo rechaza se guarda como `"#<sha256(nombre)[:16]>"`, y se verifica igual.
"""
import ast
import hashlib
import json
import os

AQUI = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(AQUI, "base_portada.json")
SUELTAS = "<imports y sentencias sueltas>"
ARCHIVO = "<archivo>"
ESQUEMA = {"esquema": 1, "huella": "sha256(ast.dump) por definición de nivel superior, sin docstrings"}


def huellas_de_funciones(ruta):
    """{nombre: sha256} de cada definición de nivel superior, sin docstrings: cambia si cambia el código, no la prosa."""
    with open(ruta, encoding="utf-8") as fh:
        arbol = ast.parse(fh.read())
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
                resto.append(ast.dump(nodo))
            continue
        for n in ast.walk(nodo):
            cuerpo = getattr(n, "body", None)
            if isinstance(cuerpo, list) and cuerpo and isinstance(cuerpo[0], ast.Expr) \
                    and isinstance(getattr(cuerpo[0], "value", None), ast.Constant) and isinstance(cuerpo[0].value.value, str):
                n.body = cuerpo[1:] or [ast.Pass()]
        out[nombre] = hashlib.sha256(ast.dump(nodo).encode("utf-8")).hexdigest()
    out[SUELTAS] = hashlib.sha256("\n".join(resto).encode("utf-8")).hexdigest()
    return out


def huella_texto(ruta):
    with open(ruta, "rb") as fh:
        datos = fh.read()
    return {ARCHIVO: hashlib.sha256(datos.replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()}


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
