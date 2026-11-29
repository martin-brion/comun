"""El transporte a otros equipos (CONTRATO §2.4). No es un punto de extensión: lo registra la instalación por código.

El componente no trae uno: cómo llega una instalación a sus servidores y con qué credenciales es suyo. Sin transporte
registrado, lo que lo necesita levanta `NoAplica` (código 3).
"""
from pathlib import Path
from typing import Optional, Protocol, Tuple

from .errores import ExtensionError, NoAplica

#: Los niveles de cada llamada: no hay un nivel global.
NIVELES = ("directorio", "archivos")
METODOS = ("servidor", "servidor_comando", "subir", "equipo")


class Transporte(Protocol):
    def servidor(self, nivel: str, script: Path, params: Optional[dict] = None,
                 clave: Optional[str] = None) -> Tuple[int, str, str]: ...     # (código, stdout, stderr)

    def servidor_comando(self, nivel: str, texto: str) -> Tuple[int, str, str]: ...

    def subir(self, nivel: str, local: Path, carpeta_remota: str) -> int: ...

    def equipo(self, equipo: str, script: Path, *args: str) -> Tuple[Optional[str], Optional[str]]: ...


_vigente = None


def registrar(t):
    """Registra el transporte `t` (o lo quita con `None`). `ExtensionError` si le falta un método."""
    global _vigente
    if t is not None and not all(callable(getattr(t, m, None)) for m in METODOS):
        raise ExtensionError("Transporte incompatible con el contrato")
    _vigente = t


def vigente():
    """El transporte registrado; `NoAplica` si no hay."""
    if _vigente is None:
        raise NoAplica("archivo.transporte", "transporte")
    return _vigente
