"""La cobertura del lado viejo: qué funciones de nivel superior de la base ningún escenario tocó (diseño §4.1).

El hijo corre el lado viejo con `trace` (biblioteca estándar) cuando se pide `--cobertura`, y devuelve las líneas
ejecutadas de cada archivo del workspace. Acá se juntan las de todos los escenarios y, por archivo de la base, se
listan las funciones y clases de nivel superior sin ninguna línea ejecutada. Quien escribe los escenarios suma uno o
anota el motivo (`motivos`: `{"<clave>": {"<función>": "<motivo>"}}`).
"""
import ast
import json
import os


def definiciones(ruta):
    """`{nombre: (primera, última)}` de cada `def`/`class` de nivel superior (las líneas del cuerpo, sin la firma ni
    los decoradores)."""
    with open(ruta, encoding="utf-8") as fh:
        arbol = ast.parse(fh.read())
    salida = {}
    for nodo in arbol.body:
        if isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            cuerpo = nodo.body
            primera = cuerpo[0].lineno
            if len(cuerpo) > 1 and isinstance(cuerpo[0], ast.Expr) and isinstance(getattr(cuerpo[0], "value", None),
                                                                                    ast.Constant):
                primera = cuerpo[1].lineno
            salida[nodo.name] = (primera, getattr(nodo, "end_lineno", None) or primera)
    return salida


def motivos_incluidos():
    """Los motivos de lo que ningún escenario toca (`escenarios/motivos.py`: `{clave: {función: motivo}}`)."""
    import importlib
    try:
        return dict(importlib.import_module(__name__.rsplit(".", 1)[0] + ".escenarios.motivos").MOTIVOS)
    except ModuleNotFoundError:
        return {}


class Cobertura:
    def __init__(self):
        self.lineas = {}

    def sumar(self, del_hijo):
        for rel, lineas in (del_hijo or {}).items():
            self.lineas.setdefault(rel, set()).update(lineas)

    def informe(self, archivos, motivos=None):
        """`archivos` = `{clave: (ruta absoluta, ruta relativa al ws)}`. Devuelve `{clave: {"lineas_ejecutadas",
        "funciones", "sin_tocar": [{"nombre", "motivo"}]}}`."""
        motivos = motivos if motivos is not None else motivos_incluidos()
        salida = {}
        for clave, (ruta, rel) in sorted(archivos.items()):
            if not ruta.endswith(".py") or not os.path.isfile(ruta):
                continue
            hechas = self.lineas.get(rel, set())
            defs = definiciones(ruta)
            sin = []
            for nombre, (a, b) in sorted(defs.items()):
                if not any(a <= n <= b for n in hechas):
                    sin.append({"nombre": nombre, "motivo": (motivos.get(clave) or {}).get(nombre)})
            salida[clave] = {"lineas_ejecutadas": len(hechas), "funciones": len(defs), "sin_tocar": sin}
        return salida


def escribir(informe, ruta):
    with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(informe, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def resumen(informe):
    lineas = []
    for clave, d in sorted(informe.items()):
        sin = [s["nombre"] + ("" if not s["motivo"] else " (" + s["motivo"] + ")") for s in d["sin_tocar"]]
        lineas.append(f"{clave}: {d['funciones'] - len(sin)}/{d['funciones']} funciones tocadas"
                      + ("" if not sin else "; sin tocar: " + ", ".join(sin)))
    return lineas
