"""El registro de puntos de extensión y de proveedores, y la resolución por nombre (CONTRATO §2.1, §2.2).

Un plugin declara qué puntos implementa; el motor elige el proveedor de cada punto por el nombre que dice la
configuración (`archivo.puntos.proveedor`). El código de un plugin nunca se importa por un nombre leído de un archivo:
el proveedor perezoso es el nombre de un módulo escrito como literal en el código del plugin.

Importar este módulo no tiene efectos: los plugins incluidos se registran con `cargar_incluidos()`.
"""
from dataclasses import dataclass
import importlib
import re

from .errores import ExtensionError

RE_PLUGIN = re.compile(r"[a-z][a-z0-9_]{0,40}")
RE_PUNTO = re.compile(r"[a-z][a-z0-9_.]{0,79}")
RE_MODULO = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


@dataclass(frozen=True)
class PuntoExtension:
    """Un contrato con nombre y versión. `validar(proveedor)` mira la forma sin ejecutarlo: lanza o devuelve `False`
    si no cumple."""
    id: str
    version: int
    validar: object


@dataclass(frozen=True)
class Extension:
    """Un proveedor de un punto. `proveedor` es el objeto, o el nombre de su módulo (perezoso)."""
    punto: str
    version: int
    nombre: str
    proveedor: object

    @property
    def perezoso(self):
        return isinstance(self.proveedor, str)


@dataclass(frozen=True)
class Plugin:
    nombre: str
    extensiones: tuple = ()
    puntos_extension: tuple = ()


PUNTOS = {}         # (id, version) -> (plugin, PuntoExtension)
PROVEEDORES = {}    # (punto, version, nombre) -> (plugin, Extension)
PLUGINS = {}        # nombre -> Plugin
_CARGADOS = {}      # (punto, version, nombre) -> el proveedor ya importado


def _validar(plugin):
    """Todo el plugin, antes de registrar nada."""
    if not isinstance(plugin, Plugin) or not isinstance(plugin.nombre, str) or not RE_PLUGIN.fullmatch(plugin.nombre):
        raise ExtensionError("Plugin inválido")
    if plugin.nombre in PLUGINS:
        raise ExtensionError(f"Plugin duplicado: {plugin.nombre}")
    if not isinstance(plugin.extensiones, tuple) or not isinstance(plugin.puntos_extension, tuple):
        raise ExtensionError(f"Plugin {plugin.nombre}: extensiones y puntos van en tuplas")
    puntos, proveedores = set(), set()
    for p in plugin.puntos_extension:
        if (not isinstance(p, PuntoExtension) or not isinstance(p.id, str) or not RE_PUNTO.fullmatch(p.id)
                or type(p.version) is not int or p.version < 1 or not callable(p.validar)):
            raise ExtensionError(f"Plugin {plugin.nombre}: contrato de extensión inválido")
        clave = (p.id, p.version)
        if clave in puntos or clave in PUNTOS:
            raise ExtensionError(f"Contrato de extensión duplicado: {p.id}/{p.version}")
        puntos.add(clave)
    for e in plugin.extensiones:
        if (not isinstance(e, Extension) or not isinstance(e.punto, str) or not RE_PUNTO.fullmatch(e.punto)
                or type(e.version) is not int or e.version < 1
                or not isinstance(e.nombre, str) or not RE_PLUGIN.fullmatch(e.nombre)
                or (e.perezoso and not RE_MODULO.fullmatch(e.proveedor)) or e.proveedor is None):
            raise ExtensionError(f"Plugin {plugin.nombre}: proveedor de extensión inválido")
        clave = (e.punto, e.version, e.nombre)
        if clave in proveedores or clave in PROVEEDORES:
            raise ExtensionError(f"Proveedor de extensión duplicado: {e.punto}/{e.version}/{e.nombre}")
        proveedores.add(clave)


def registrar(plugin):
    """Registra un plugin entero o nada (`ExtensionError`). Devuelve el plugin."""
    _validar(plugin)
    for p in plugin.puntos_extension:
        PUNTOS[p.id, p.version] = (plugin.nombre, p)
    for e in plugin.extensiones:
        PROVEEDORES[e.punto, e.version, e.nombre] = (plugin.nombre, e)
    PLUGINS[plugin.nombre] = plugin
    return plugin


def quitar(nombre):
    """Saca todo lo que registró el plugin `nombre` (lo usan las pruebas)."""
    for registro in (PUNTOS, PROVEEDORES):
        for clave in [k for k, (dueno, _) in registro.items() if dueno == nombre]:
            del registro[clave]
            _CARGADOS.pop(clave, None)
    PLUGINS.pop(nombre, None)


def _cargar(extension):
    """El proveedor de `extension`: el objeto, o el módulo perezoso importado (una vez)."""
    clave = (extension.punto, extension.version, extension.nombre)
    if not extension.perezoso:
        return extension.proveedor
    if clave not in _CARGADOS:
        try:
            _CARGADOS[clave] = importlib.import_module(extension.proveedor)
        except Exception as exc:
            raise ExtensionError(f"No se pudo importar {extension.proveedor} "
                                 f"(proveedor de {extension.punto}/{extension.version}/{extension.nombre}): "
                                 f"{type(exc).__name__}") from exc
    return _CARGADOS[clave]


def _validar_proveedor(contrato, proveedor):
    try:
        resultado = contrato.validar(proveedor)
    except Exception:
        resultado = False
    if resultado is False:
        raise ExtensionError("Proveedor incompatible con el contrato")


def resolver(punto, version, nombre):
    """El proveedor `nombre` del punto `punto/version`, ya validado contra el contrato."""
    contrato = PUNTOS.get((punto, version))
    registro = PROVEEDORES.get((punto, version, nombre))
    if contrato is None:
        raise ExtensionError(f"Punto de extensión ausente: {punto}/{version}")
    if registro is None:
        raise ExtensionError(f"Nadie registró el proveedor {nombre!r} de {punto}/{version}")
    proveedor = _cargar(registro[1])
    _validar_proveedor(contrato[1], proveedor)
    return proveedor


def diagnosticos():
    """Cada proveedor registrado contra su punto. Importa los perezosos, nunca llama a un miembro. Una lista de
    textos; vacía si todo cierra."""
    errores = []
    for (punto, version, nombre), (_, extension) in sorted(PROVEEDORES.items()):
        etiqueta = f"{punto}/{version}/{nombre}"
        contrato = PUNTOS.get((punto, version))
        if contrato is None:
            errores.append(f"{etiqueta}: el punto no está registrado")
            continue
        try:
            proveedor = _cargar(extension)
        except ExtensionError:
            errores.append(f"{etiqueta}: no se pudo importar {extension.proveedor}")
            continue
        try:
            _validar_proveedor(contrato[1], proveedor)
        except ExtensionError:
            errores.append(f"{etiqueta}: incompatible con el contrato")
    return errores


def cargar_incluidos():
    """Registra los puntos del motor (`archivo.puntos`) y los plugins incluidos (`archivo.plugins.INCLUIDOS`), una
    sola vez. No importa ningún módulo de plugin."""
    from . import plugins, puntos
    for plugin in (puntos.PLUGIN,) + plugins.INCLUIDOS:
        if PLUGINS.get(plugin.nombre) is not plugin:
            registrar(plugin)
