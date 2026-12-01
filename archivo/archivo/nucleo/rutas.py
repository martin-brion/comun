r"""rutas.py - helpers GENERICOS de rutas del sistema de archivos (sin logica de negocio).

    es_remota(ruta)   True si la ruta es UNC o cae en una unidad de red mapeada (Z:\ -> \\srv\share):
                      lo que tiene que ser staging LOCAL no puede terminar en el fileserver por una
                      letra de unidad.
    ruta_larga(ruta)  forma `\\?\` (o `\\?\UNC\`) en Windows: un arbol regenerado de Outlook pasa
                      facil los 260 caracteres de MAX_PATH (carpetas anidadas + `<sha256>.eml`).
"""
import os

_DRIVE_REMOTE = 4   # GetDriveTypeW


def es_remota(ruta):
    s = os.path.abspath(str(ruta))
    if s.startswith("\\\\") or s.startswith("//"):
        return True
    if os.name != "nt":
        return False
    unidad = os.path.splitdrive(s)[0]
    if not unidad:
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(unidad + "\\") == _DRIVE_REMOTE
    except Exception:
        return True          # sin poder preguntarle al SO, no se asume local (fail-closed)


def ruta_larga(ruta):
    s = os.path.abspath(str(ruta))
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s
