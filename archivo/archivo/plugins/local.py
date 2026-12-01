"""local: el proveedor de `archivo.almacen/1` para un store en una carpeta local (CONTRATO §2.3, §7).

La raíz vale si es una carpeta que existe. No monta nada (no declara la capacidad `montar`). Sirve para una
instalación chica o para ensayar sin un servidor de archivos; el motor exige igual del sistema de archivos crear sin
pisar y renombrar sin pisar.

Importarlo no tiene efectos.
"""
import os

capacidades = frozenset()


def validar_raiz(ruta, permitir_local=False, mounts=None):
    """`None` si `ruta` es una carpeta que existe; si no, el motivo. Nunca lanza. `permitir_local` y `mounts` no
    cambian nada acá: están por la firma del punto."""
    try:
        if os.path.isdir(os.fspath(ruta)):
            return None
    except (TypeError, ValueError, OSError):
        pass
    return f"{str(ruta)!r} no es una carpeta que exista"
