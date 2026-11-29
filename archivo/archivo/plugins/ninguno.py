"""ninguno: el proveedor que no hace nada, de tres puntos a la vez (CONTRATO §2.1, §7).

- `archivo.permisos/1`: sin capacidades. `abrir_cliente` da un administrador de contexto que entrega `None` y no
  lee ningún secreto: el motor ve que no hay cliente y sigue sin poner permisos. Lo demás levanta `NoAplica`.
- `archivo.captura/1`: sin metadatos (`cargar_metadatos` devuelve `None`, `dias_disponibles` devuelve `[]`) y sin
  capacidad `imap`.
- `archivo.aviso/1`: `avisar` no manda nada.

Importarlo no tiene efectos.
"""
import contextlib

from ..errores import NoAplica
from .. import textos

nombre = "ninguno"
capacidades = frozenset()

# captura/1
etiqueta_score = "rspamd(metadatos)"


def __getattr__(clave):
    # El texto de la instalación (`captura.aviso_sin_metadatos`) se lee al pedirlo, no al importar.
    if clave == "aviso_sin_metadatos":
        return textos.t("captura.aviso_sin_metadatos")
    raise AttributeError(clave)


def cargar_metadatos(fuente, desde_dia=None):
    return None


def dias_disponibles(fuente):
    return []


# permisos/1
def abrir_cliente(opciones):
    """`with abrir_cliente(c) as cliente:` da `cliente is None`. No toca el entorno ni los secretos."""
    return contextlib.nullcontext(None)


def _no_aplica(capacidad):
    def llamar(*args, **kwargs):
        raise NoAplica("archivo.permisos", capacidad, "ninguno")
    llamar.__name__ = capacidad
    return llamar


correr_plan = _no_aplica("plan")
bootstrap = _no_aplica("bootstrap")
temporal_lote = _no_aplica("temporal_lote")
ace_servicio = _no_aplica("ace_servicio")


# aviso/1
def avisar(asunto, cuerpo):
    return None
