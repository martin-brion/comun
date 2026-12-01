"""El armado de los scripts de PowerShell desde sus marcadores (CONTRATO §2.5).

Un marcador se reemplaza por el valor de esa clave de configuración. El marcador dice en qué comillas está, y el
armado comprueba, recorriendo la línea, que de verdad esté ahí:

- `{{s:clave}}` dentro de comillas simples. Se rechaza un valor con comilla simple (o sus variantes tipográficas,
  que PowerShell también toma como comilla), retorno o salto de línea.
- `{{d:clave}}` dentro de comillas dobles. Se rechaza un valor con comilla doble (o sus variantes), `$`, comilla
  invertida, retorno o salto de línea.
- `{{l:clave}}` para el valor de una línea de un archivo de texto sin comillas (`.conf`, `.prf`): no depende de las
  comillas que lo rodeen. Se rechaza un valor con retorno, salto de línea o NUL.

Un marcador fuera de comillas, en otras comillas que las declaradas, de otro tipo, o con el nombre de una clave sin
tipo (`{{clave}}`) es un error de la plantilla: `ConfigError`, con la línea. Lo que se sube es el script ya armado; su
SHA-256 va en el resultado (`sha256`).
"""
import hashlib
import re

from . import config
from .errores import ConfigError

SIMPLES = "'‘’‚‛"          # ' ‘ ’ ‚ ‛
DOBLES = '"“”„'                 # " “ ” „
PROHIBIDOS = {"s": set(SIMPLES) | {"\r", "\n"},
              "d": set(DOBLES) | {"$", "`", "\r", "\n"},
              "l": {"\r", "\n", "\x00"}}
DONDE = {"s": "entre comillas simples", "d": "entre comillas dobles", "l": "en una línea"}
RE_MARCADOR = re.compile(r"\{\{([A-Za-z]+):([^{}]*)\}\}")
RE_TABLA = re.compile(r"^([ \t]*)\{\{p:([^{}]*)\}\}[ \t]*(\r?\n|\Z)")
TABLAS = ("permisos.principales_conocidos",)
RE_SIN_TIPO = re.compile(r"\{\{([a-z][a-z0-9_.]*)\}\}")


def _estado_en(linea):
    """Recorre `linea` y devuelve, para cada posición, en qué comillas está: `"s"`, `"d"` o `None` (afuera o en un
    comentario)."""
    estados = [None] * (len(linea) + 1)
    estado, i = None, 0
    while i < len(linea):
        c = linea[i]
        estados[i] = estado
        if estado is None:
            if c in SIMPLES:
                estado = "s"
            elif c in DOBLES:
                estado = "d"
            elif c == "#" and (i == 0 or linea[i - 1] in " \t;"):
                for j in range(i, len(linea)):
                    estados[j] = None
                return estados                      # comentario: el resto queda afuera
        elif estado == "s":
            if c in SIMPLES:
                if i + 1 < len(linea) and linea[i + 1] in SIMPLES:
                    estados[i + 1] = "s"
                    i += 2
                    continue
                estado = None
                estados[i] = None
        else:  # "d"
            if c == "`" and i + 1 < len(linea):
                estados[i + 1] = "d"
                i += 2
                continue
            if c in DOBLES:
                if i + 1 < len(linea) and linea[i + 1] in DOBLES:
                    estados[i + 1] = "d"
                    i += 2
                    continue
                estado = None
                estados[i] = None
        i += 1
    return estados


def _valor(clave, valores):
    if valores is not None:
        if clave not in valores:
            raise ConfigError(f"plantilla: falta el valor de {clave}")
        v = valores[clave]
    else:
        v = config.valor(clave)
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise ConfigError(f"plantilla: {clave} no es un texto")
    return str(v)


def _ramas_principales(tabla, indentacion, fin, nombre, n):
    """Una rama de `switch` por cada principal conocido: `'<nombre>' { '<SID>' }`, o, si el valor empieza con `-` (un
    RID relativo al dominio), `'<nombre>' { $dominioSid+'<RID>' }`. Un nombre o un valor vacío, o con retorno, salto
    de línea o NUL, es `ConfigError`."""
    if not isinstance(tabla, dict):
        raise ConfigError(f"{nombre}:{n}: la tabla de principales conocidos es un diccionario")

    def simple(texto):
        return "'" + texto.replace("'", "''") + "'"

    lineas = []
    for principal, valor in tabla.items():
        for texto in (principal, valor):
            if not isinstance(texto, str) or not texto or set(texto) & {"\r", "\n", "\x00"}:
                raise ConfigError(f"{nombre}:{n}: un principal o un SID vacío o con salto de línea")
        sid = "$dominioSid+" + simple(valor) if valor.startswith("-") else simple(valor)
        lineas.append(f"{indentacion}{simple(principal)} {{ {sid} }}")
    return "".join(linea + (fin or "\n") for linea in lineas)


def armar(texto, valores=None, nombre="plantilla"):
    """El script armado desde `texto`. Los valores salen de `valores` (clave → valor) o, sin ellos, de la
    configuración vigente. Una línea que solo dice `{{p:permisos.principales_conocidos}}` se reemplaza por una rama
    de `switch` por cada principal conocido (`_ramas_principales`)."""
    salida = []
    for n, linea in enumerate(texto.splitlines(keepends=True), 1):
        tabla = RE_TABLA.match(linea)
        if tabla:
            clave = tabla.group(2)
            if clave not in TABLAS:
                raise ConfigError(f"{nombre}:{n}: tabla desconocida ({clave})")
            if valores is not None and clave not in valores:
                raise ConfigError(f"plantilla: falta el valor de {clave}")
            contenido = valores[clave] if valores is not None else config.valor(clave)
            salida.append(_ramas_principales(contenido, tabla.group(1), tabla.group(3), nombre, n))
            continue
        if any(m.group(1) in config.CLAVES for m in RE_SIN_TIPO.finditer(linea)):
            raise ConfigError(f"{nombre}:{n}: marcador sin tipo de comillas")
        marcadores = list(RE_MARCADOR.finditer(linea))
        if not marcadores:
            salida.append(linea)
            continue
        estados = _estado_en(linea)
        partes, desde = [], 0
        for m in marcadores:
            tipo, clave = m.group(1), m.group(2)
            if tipo not in PROHIBIDOS:
                raise ConfigError(f"{nombre}:{n}: marcador de tipo desconocido ({tipo})")
            if clave not in config.CLAVES:
                raise ConfigError(f"{nombre}:{n}: clave de configuración desconocida ({clave})")
            if tipo != "l" and (estados[m.start()] != tipo or estados[m.end() - 1] != tipo):
                raise ConfigError(f"{nombre}:{n}: el marcador de {clave} no está dentro de comillas "
                                  + ("simples" if tipo == "s" else "dobles"))
            v = _valor(clave, valores)
            if PROHIBIDOS[tipo] & set(v):
                raise ConfigError(f"{nombre}:{n}: el valor de {clave} tiene un carácter que no puede ir " + DONDE[tipo])
            partes += [linea[desde:m.start()], v]
            desde = m.end()
        partes.append(linea[desde:])
        salida.append("".join(partes))
    return "".join(salida)


def leer(ruta, valores=None):
    """Arma la plantilla del archivo `ruta` (UTF-8, con los finales de línea tal cual)."""
    with open(ruta, encoding="utf-8", newline="") as fh:
        texto = fh.read()
    return armar(texto, valores, nombre=str(ruta))


def sha256(texto):
    """El SHA-256 del script armado, tal como se sube (UTF-8)."""
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()
