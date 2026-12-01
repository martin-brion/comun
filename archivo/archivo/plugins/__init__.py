"""Las declaraciones de los plugins incluidos, todas juntas (CONTRATO §2.1).

Cada `Extension` lleva un proveedor perezoso: el nombre de su módulo, escrito acá como literal. El módulo es el
proveedor: sus atributos de nivel superior son los miembros del punto. Importar este paquete no importa ningún módulo
de plugin; cada uno se importa la primera vez que se resuelve (`archivo.puntos.proveedor`). Los `__init__.py` de cada
plugin quedan vacíos.

Un plugin de una instalación expone su `PLUGIN` en su propio módulo y lo registra su módulo de la casa por código.
"""
from ..extensiones import Extension, Plugin

D, P, AL, CA, FU, DE, CO, AV = ("archivo.directorio", "archivo.permisos", "archivo.almacen", "archivo.captura",
                                "archivo.fuente", "archivo.destino", "archivo.comparacion", "archivo.aviso")

INCLUIDOS = (
    Plugin(nombre="ad", extensiones=(
        Extension(D, 1, "ad", "archivo.plugins.ad.directorio"),
        Extension(P, 1, "ad", "archivo.plugins.ad.permisos"),
        Extension(FU, 1, "ad", "archivo.plugins.ad.foto_remota"),
    )),
    Plugin(nombre="archivo_fijo", extensiones=(
        Extension(D, 1, "archivo_fijo", "archivo.plugins.archivo_fijo"),
    )),
    Plugin(nombre="ninguno", extensiones=(
        Extension(P, 1, "ninguno", "archivo.plugins.ninguno"),
        Extension(CA, 1, "ninguno", "archivo.plugins.ninguno"),
        Extension(AV, 1, "ninguno", "archivo.plugins.ninguno"),
    )),
    Plugin(nombre="smb", extensiones=(
        Extension(AL, 1, "smb", "archivo.plugins.smb"),
    )),
    Plugin(nombre="local", extensiones=(
        Extension(AL, 1, "local", "archivo.plugins.local"),
    )),
    Plugin(nombre="mailcow", extensiones=(
        Extension(CA, 1, "mailcow", "archivo.plugins.mailcow.captura"),
    )),
    Plugin(nombre="pst", extensiones=(
        Extension(FU, 1, "pst", "archivo.plugins.pst.parsear"),
    )),
    Plugin(nombre="outlook", extensiones=(
        Extension(FU, 1, "outlook", "archivo.plugins.outlook.fuente"),
        Extension(DE, 1, "outlook", "archivo.plugins.outlook.destino"),
        Extension(CO, 1, "outlook", "archivo.plugins.outlook.comparacion"),
    )),
    Plugin(nombre="thunderbird", extensiones=(
        Extension(DE, 1, "thunderbird", "archivo.plugins.thunderbird.destino"),
        Extension(CO, 1, "thunderbird", "archivo.plugins.thunderbird.comparacion"),
    )),
    Plugin(nombre="eml", extensiones=(
        Extension(DE, 1, "eml", "archivo.plugins.eml"),
    )),
    Plugin(nombre="correo", extensiones=(
        Extension(AV, 1, "correo", "archivo.plugins.correo"),
    )),
)
