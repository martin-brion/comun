r"""store_fs.py - la raíz del store vista desde la PC o desde el servicio, sin lógica de negocio.

    validar_raiz(ruta, permitir_local)   la raíz tiene que ser la que el proveedor de `almacen` configurado dice que
                                         vale (CONTRATO §2.3): con `smb`, el SHARE de verdad (UNC en Windows, un
                                         punto de montaje CIFS en Linux; una carpeta local con el mismo nombre, porque
                                         el montaje falló y quedó el directorio vacío, NO sirve: escribir ahí es
                                         "copiar no es archivar"); con `local`, una carpeta que existe.
    montaje_cifs(ruta, mounts=None)      la entrada de /proc/self/mounts (fstype cifs/smb3) que contiene `ruta`, o None.
    es_unc(ruta)                         True si la ruta es UNC (`\\servidor\...` o `//servidor/...`).
    en_raiz(raiz, relativa)              une la raíz con una ruta del registro (`store\<area>\<bucket>\<xx>\<clave>.eml`,
                                         separador `\` aunque se lea en Linux) sin dejar que se salga de la raíz.
    relativa(*partes)                    la forma canónica (separador `\`) de una ruta del registro.
    sha256_archivo(ruta)                 huella releída de un archivo.

Las rutas del registro se escriben SIEMPRE con `\` (lo publicó así el backfill desde Windows): en Linux un
`Path("/mnt/x") / "store\\colectivo\\..."` sería UN nombre de archivo con barras invertidas adentro.
"""
import hashlib
import os
import posixpath
from pathlib import Path, PurePosixPath, PureWindowsPath

from .. import config

#: Los tipos de sistema de archivos de /proc/self/mounts que valen como montaje SMB (`almacen.smb.tipos_cifs`).
TIPOS_CIFS = tuple(config.valor("almacen.smb.tipos_cifs"))


def relativa(*partes):
    """Ruta relativa canónica del store: partes unidas con `\\` (como las escribe Windows)."""
    return "\\".join(str(p).strip("\\/") for p in partes if str(p).strip("\\/"))


def partes_de(rel):
    """Partes de una ruta relativa del registro, venga con `\\` o con `/`. Rechaza `..` y rutas absolutas."""
    p = PureWindowsPath(str(rel))
    if p.anchor or p.drive:
        raise ValueError(f"ruta del store absoluta, se esperaba relativa a la raíz: {rel!r}")
    partes = [x for x in p.parts if x not in ("", ".")]
    if any(x == ".." for x in partes):
        raise ValueError(f"ruta del store con '..': {rel!r}")
    return partes


def en_raiz(raiz, rel):
    """`raiz` + ruta relativa del registro, con el separador del sistema que corre."""
    return Path(raiz).joinpath(*partes_de(rel))


def _desescapar_mounts(campo):
    # /proc/mounts escapa espacio, tab, \n y \ como \040 \011 \012 \134
    return (campo.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n")
            .replace("\\134", "\\"))


def montaje_cifs(ruta, mounts=None):
    """{"origen", "punto", "tipo", "opciones"} del montaje CIFS más específico que contiene `ruta`, o None.
    `mounts` = el texto de /proc/self/mounts (inyectable en las pruebas); sin él se lee del sistema."""
    if mounts is None:
        try:
            with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
                mounts = fh.read()
        except OSError:
            return None
    objetivo = PurePosixPath(posixpath.normpath(str(ruta)))
    mejor = None
    for linea in mounts.splitlines():
        campos = linea.split()
        if len(campos) < 4:
            continue
        origen, punto, tipo, opciones = (_desescapar_mounts(c) for c in campos[:4])
        p = PurePosixPath(punto)
        if objetivo != p and p not in objetivo.parents:
            continue
        if mejor is None or len(p.parts) > len(PurePosixPath(mejor["punto"]).parts):
            mejor = {"origen": origen, "punto": punto, "tipo": tipo, "opciones": opciones}
    if mejor and mejor["tipo"] in TIPOS_CIFS:
        return mejor
    return None


def es_unc(ruta):
    s = str(ruta)
    return s.startswith("\\\\") or s.startswith("//")


def validar_raiz(ruta, permitir_local=False, mounts=None):
    """None si `ruta` es una raíz válida del store; si no, el motivo (str). `permitir_local` = SOLO pruebas.

    Delega en el `validar_raiz` del proveedor de `almacen` configurado (CONTRATO §2.3); sin proveedor configurado
    es `ConfigError`, salvo con `permitir_local`, que no consulta a nadie."""
    if permitir_local:
        return None
    from .. import puntos
    return puntos.proveedor("almacen").validar_raiz(ruta, permitir_local, mounts)


def sha256_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()
