"""La configuración de la instalación: un archivo TOML con la ruta en `MAIL_CONFIG` (CONTRATO §6).

Claves: `cliente` ("outlook" | "thunderbird" | "doble") y `politicas` (ruta a un .py). Sin archivo, nada: manda el
default de quien llama. El archivo vive en la instalación, nunca dentro del componente.
"""
import os


def _toml_simple(texto):
    """Lo justo de TOML para este archivo, si el Python no trae `tomllib` (antes de 3.11): `clave = "valor"`,
    `clave = 'valor'`, `true`/`false` y comentarios."""
    out = {}
    for linea in texto.splitlines():
        linea = linea.split("#", 1)[0].strip() if not linea.strip().startswith(("'", '"')) else linea.strip()
        if not linea or "=" not in linea:
            continue
        clave, valor = (s.strip() for s in linea.split("=", 1))
        if valor[:1] in ("'", '"') and valor[-1:] == valor[:1]:
            valor = valor[1:-1]
        elif valor in ("true", "false"):
            valor = valor == "true"
        out[clave] = valor
    return out


def leer(ruta=None):
    ruta = ruta or os.environ.get("MAIL_CONFIG")
    if not ruta:
        return {}
    with open(ruta, "rb") as fh:
        crudo = fh.read()
    try:
        import tomllib
        return tomllib.loads(crudo.decode("utf-8"))
    except ImportError:
        return _toml_simple(crudo.decode("utf-8"))
