"""Los errores comunes del componente (CONTRATO §2.3) y el código de salida de cada uno (CONTRATO §4).

Un proveedor que falla lanza la excepción que corresponda; el motor nunca sigue en silencio.
"""


class ArchivoError(Exception):
    """La base de los errores del componente."""


class ExtensionError(ArchivoError, ValueError):
    """Un plugin, un punto o un proveedor inválido, duplicado, ausente o incompatible (código 2)."""


class ConfigError(ArchivoError):
    """Una clave de configuración desconocida, de otro tipo, o que hace falta y no está (código 2). También una
    plantilla mal armada (CONTRATO §2.5)."""


class NoAplica(ArchivoError):
    """El proveedor configurado no tiene la capacidad que el verbo necesita (código 3).

    `punto` es el punto (`archivo.directorio`), `que` la capacidad que falta y `proveedor` el nombre del proveedor
    configurado, si se sabe."""

    def __init__(self, punto, que, proveedor=None):
        self.punto, self.que, self.proveedor = punto, que, proveedor
        super().__init__(punto, que, proveedor)

    def __str__(self):
        quien = self.proveedor if self.proveedor else "ninguno"
        return f"{self.punto}: el proveedor configurado ({quien}) no tiene «{self.que}»"


#: Código de salida de cada error, para cualquier verbo (CONTRATO §4). Lo demás conserva el de la herramienta.
CODIGOS = ((NoAplica, 3), (ConfigError, 2), (ExtensionError, 2))


def codigo_de(exc):
    """El código de salida de `exc`, o `None` si no es uno de los errores comunes."""
    for clase, codigo in CODIGOS:
        if isinstance(exc, clase):
            return codigo
    return None
