"""`python -m archivo <verbo> ...` (CONTRATO §4).

El verbo es el nombre del módulo con `-` en lugar de `_`. Despacha al `como_script()` de ese módulo con el resto de
los argumentos y con `sys.argv[0]` = el archivo del módulo, para que `argparse` dé el mismo `prog` que la herramienta
en uso. Códigos comunes: 2 ante `ConfigError` o `ExtensionError`, 3 ante `NoAplica`.

Verbos propios: `plugins` (puntos, proveedores, el configurado de cada punto y los diagnósticos; 1 con
diagnósticos), `config` (la configuración vigente, sin secretos) y `version`.
"""
import importlib
import sys

from . import __version__
from .errores import ArchivoError, codigo_de

#: verbo -> módulo, escrito en código (nunca se importa un nombre leído de afuera).
VERBOS = {
    "ingerir": "archivo.ingerir",
    "ingesta-viva": "archivo.ingesta_viva",
    "vistas": "archivo.vistas",
    "captura": "archivo.captura",
    "baja": "archivo.baja",
    "reemplazar": "archivo.reemplazar",
    "verificar": "archivo.verificar",
    "consultar": "archivo.consultar",
    "acl": "archivo.acl",
    "acl-smb": "archivo.acl_smb",
    "grupos": "archivo.grupos",
    "pst-copiar": "archivo.pst_copiar",
    "foto-remota": "archivo.plugins.ad.foto_remota",
    "parsear": "archivo.plugins.pst.parsear",
    "reconstruir": "archivo.reconstruir",
    "aviso": "archivo.aviso",
}
PROPIOS = ("plugins", "config", "version")


def _uso():
    return ("uso: python -m archivo <verbo> [...]\nverbos: " + ", ".join(list(VERBOS) + list(PROPIOS)))


def _plugins():
    from . import extensiones as ext, puntos
    ext.cargar_incluidos()
    print("Puntos:")
    for (pid, version) in sorted(ext.PUNTOS):
        print(f"  {pid}/{version}  (configurado: {puntos.nombre_configurado(pid) or '—'})")
    print("Proveedores:")
    for (punto, version, nombre), (plugin, e) in sorted(ext.PROVEEDORES.items()):
        donde = e.proveedor if e.perezoso else type(e.proveedor).__name__
        print(f"  {punto}/{version}/{nombre}  (plugin {plugin}: {donde})")
    diag = ext.diagnosticos()
    print("Diagnósticos:" if diag else "Diagnósticos: ninguno")
    for d in diag:
        print("  " + d)
    return 1 if diag else 0


def _config():
    from . import config
    for linea in config.mostrar():
        print(linea)
    return 0


def _correr(verbo, args):
    if verbo == "version":
        print(__version__)
        return 0
    if verbo == "plugins":
        return _plugins()
    if verbo == "config":
        return _config()
    try:
        modulo = importlib.import_module(VERBOS[verbo])
    except ImportError as exc:
        print(f"archivo: el verbo {verbo} no está disponible ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 2
    sys.argv = [getattr(modulo, "__file__", None) or verbo] + list(args)
    resultado = modulo.como_script()
    return resultado if isinstance(resultado, int) else 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(_uso())
        return 0 if argv else 2
    verbo, args = argv[0], argv[1:]
    if verbo not in VERBOS and verbo not in PROPIOS:
        print(f"archivo: verbo desconocido: {verbo}\n{_uso()}", file=sys.stderr)
        return 2
    try:
        return _correr(verbo, args)
    except ArchivoError as exc:
        codigo = codigo_de(exc)
        if codigo is None:
            raise
        print(f"archivo: {exc}", file=sys.stderr)
        return codigo


if __name__ == "__main__":
    sys.exit(main())
