"""El gestor de secretos de la instalación (CONTRATO §3.2).

La configuración guarda nombres de secretos, nunca valores. El valor se pide acá: la instalación registra su gestor
por código (`registrar(funcion)`); sin registrar, sale de `os.environ`.

    usuario = secretos.obtener(prefijo + "_USER")     # None si no está
"""
import os

_funcion = None


def registrar(funcion):
    """`funcion(nombre) -> str | None` pasa a ser el gestor. `None` vuelve a `os.environ`."""
    global _funcion
    if funcion is not None and not callable(funcion):
        from .errores import ConfigError
        raise ConfigError("El gestor de secretos es una función")
    _funcion = funcion


def obtener(nombre):
    """El valor del secreto `nombre`, o `None`. Se busca el gestor en el momento de la llamada."""
    if not isinstance(nombre, str) or not nombre:
        raise ValueError("nombre de secreto inválido")
    if _funcion is not None:
        return _funcion(nombre)
    return os.environ.get(nombre)
