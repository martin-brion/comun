r"""smb: el proveedor de `archivo.almacen/1` para un store en un recurso compartido SMB (CONTRATO §2.3, §7).

En Windows la raíz es una ruta UNC (`\\servidor\recurso\...`). En Linux es un punto de montaje CIFS que figura en
`/proc/self/mounts`: un directorio local con el mismo nombre (el montaje falló y quedó la carpeta vacía) no vale,
porque escribir ahí es copiar y no archivar. Montar y desmontar es del servicio de la instalación (no declara la
capacidad `montar`).

Importarlo no tiene efectos: la configuración se lee al validar.
"""
import os

from .. import config
from ..nucleo import store_fs

capacidades = frozenset()


def validar_raiz(ruta, permitir_local=False, mounts=None):
    """`None` si `ruta` vale como raíz del store; si no, el motivo. Nunca lanza. `permitir_local` es solo para
    pruebas."""
    if permitir_local:
        return None
    if store_fs.es_unc(ruta):
        return None
    if os.name != "nt" and store_fs.montaje_cifs(ruta, mounts=mounts) is not None:
        return None
    if os.name == "nt":
        return f"tiene que ser una ruta UNC del share (\\\\servidor\\...), no {str(ruta)!r}"
    return (f"{str(ruta)!r} no es un montaje CIFS (¿falló {config.valor('almacen.smb.aviso_montaje')}?): no se "
            "escribe en un directorio local que se llama igual")
