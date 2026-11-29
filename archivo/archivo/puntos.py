"""Los ocho puntos de extensión del motor, con sus validadores, y el proveedor configurado de cada uno (CONTRATO
§2.2, §2.3).

Cada validador mira la forma del proveedor (qué miembros tiene y de qué tipo) y nunca lo ejecuta. En un punto con
`capacidades`, exige siempre los miembros sin capacidad («—» en el contrato) y, de los demás, solo los de las
capacidades que el proveedor declara.

    prov = puntos.proveedor("directorio")              # el de [proveedores] directorio, ya validado
    puntos.exigir("directorio", prov, "grupos")        # NoAplica (código 3) si no la declara
"""
from . import config
from . import extensiones as ext
from .errores import ConfigError, ExtensionError, NoAplica

LLAMABLE, TEXTO, BOOL, ENTERO, NUMERO, CONJUNTO, DICT, TUPLA = (
    "llamable", "str", "bool", "int", "número", "frozenset", "dict", "tuple")

# punto -> {miembro: (tipo, capacidad o None)}. None = siempre obligatorio.
MIEMBROS = {
    "archivo.directorio": {
        "nombre": (TEXTO, None), "administra_grupos": (BOOL, None), "capacidades": (CONJUNTO, None),
        "estado_grupos": (LLAMABLE, "grupos"), "ejecutar_plan_grupos": (LLAMABLE, "grupos"),
        "cuenta_servicio": (LLAMABLE, "cuenta_servicio"),
    },
    "archivo.permisos": {
        "abrir_cliente": (LLAMABLE, None), "capacidades": (CONJUNTO, None),
        "correr_plan": (LLAMABLE, "plan"), "bootstrap": (LLAMABLE, "bootstrap"),
        "temporal_lote": (LLAMABLE, "temporal_lote"), "ace_servicio": (LLAMABLE, "ace_servicio"),
    },
    "archivo.almacen": {
        "validar_raiz": (LLAMABLE, None), "capacidades": (CONJUNTO, None),
        "montar": (LLAMABLE, "montar"), "desmontar": (LLAMABLE, "montar"),
    },
    "archivo.captura": {
        "cargar_metadatos": (LLAMABLE, None), "dias_disponibles": (LLAMABLE, None),
        "etiqueta_score": (TEXTO, None), "aviso_sin_metadatos": (TEXTO, None), "capacidades": (CONJUNTO, None),
        "host_imap": (TEXTO, "imap"), "puerto_imap": (ENTERO, "imap"), "timeout_imap": (ENTERO, "imap"),
        "prefijo_credencial": (LLAMABLE, "imap"), "campos_spam": (TUPLA, "imap"),
    },
    "archivo.fuente": {
        "capacidades": (CONJUNTO, None),
        **{m: (LLAMABLE, m) for m in ("cliente_abierto", "parsear", "censo", "marcas", "censo_remoto", "relevar",
                                      "foto", "subida_directa", "limpiar")},
    },
    "archivo.destino": {
        "nombre": (TEXTO, None), "origen_huellas": (TEXTO, None), "verbos": (DICT, None),
        "capacidades": (CONJUNTO, None),
        "ensayo": (LLAMABLE, "restaurar"), "restaurar": (LLAMABLE, "restaurar"), "limpiar": (LLAMABLE, "restaurar"),
        "huellas": (LLAMABLE, "huellas"),
    },
    "archivo.comparacion": {
        "nombre": (TEXTO, None), "reglas": (LLAMABLE, None), "decodificar_asunto": (LLAMABLE, None),
        "verificar_par": (LLAMABLE, None), "emparejar_extra": (LLAMABLE, None),
        "carpetas_sistema": (LLAMABLE, None), "cuerpo_ratio": (NUMERO, None), "cuerpo_dif_min": (ENTERO, None),
    },
    "archivo.aviso": {
        "nombre": (TEXTO, None), "avisar": (LLAMABLE, None),
    },
}

#: Las capacidades que puede declarar un proveedor de cada punto que las tiene.
CAPACIDADES = {p: frozenset(c for _, c in m.values() if c) for p, m in MIEMBROS.items() if "capacidades" in m}

#: Capacidades que son una bandera sin miembro propio (CONTRATO §2.3, permisos): `cliente` dice que el proveedor pone
#: permisos por SMB. `abrir_cliente` lo tiene todo proveedor (`ninguno` devuelve `None`), así que no se exige ni se
#: omite según la bandera.
BANDERAS = {"archivo.permisos": frozenset({"cliente"})}
for _punto, _banderas in BANDERAS.items():
    CAPACIDADES[_punto] = CAPACIDADES[_punto] | _banderas

#: Los puntos cuyo proveedor configurado es una lista (`[proveedores] fuente`).
VARIOS = frozenset({"archivo.fuente"})


def _es(valor, tipo):
    if tipo == LLAMABLE:
        return callable(valor)
    if tipo == TEXTO:
        return isinstance(valor, str)
    if tipo == BOOL:
        return isinstance(valor, bool)
    if tipo == ENTERO:
        return isinstance(valor, int) and not isinstance(valor, bool)
    if tipo == NUMERO:
        return isinstance(valor, (int, float)) and not isinstance(valor, bool)
    if tipo == CONJUNTO:
        return isinstance(valor, frozenset) and all(isinstance(c, str) for c in valor)
    if tipo == DICT:
        return isinstance(valor, dict)
    if tipo == TUPLA:
        return isinstance(valor, tuple) and all(isinstance(c, str) for c in valor)
    raise AssertionError(tipo)


def validador(punto):
    """La función que valida la forma de un proveedor de `punto`."""
    miembros = MIEMBROS[punto]

    def validar(proveedor):
        caps = getattr(proveedor, "capacidades", frozenset()) if "capacidades" in miembros else frozenset()
        if "capacidades" in miembros and (not _es(caps, CONJUNTO) or not caps <= CAPACIDADES[punto]):
            return False
        for miembro, (tipo, capacidad) in miembros.items():
            if capacidad is not None and capacidad not in caps:
                continue
            if not hasattr(proveedor, miembro) or not _es(getattr(proveedor, miembro), tipo):
                return False
        return True
    validar.__name__ = "validar_" + punto.rsplit(".", 1)[-1]
    return validar


#: El plugin del motor: declara los ocho puntos. Lo registra `extensiones.cargar_incluidos()`.
PLUGIN = ext.Plugin(nombre="archivo", puntos_extension=tuple(
    ext.PuntoExtension(p, 1, validador(p)) for p in MIEMBROS))


def _punto(corto):
    punto = corto if corto.startswith("archivo.") else "archivo." + corto
    if punto not in MIEMBROS:
        raise ExtensionError(f"Punto de extensión desconocido: {corto}")
    return punto


def _nombres(punto):
    clave = "proveedores." + punto.split(".", 1)[1]
    valor = config.valor(clave)
    nombres = list(valor) if punto in VARIOS else [valor]
    for n in nombres:
        if not isinstance(n, str) or not ext.RE_PLUGIN.fullmatch(n):
            raise ExtensionError(f"Nombre de proveedor inválido en {clave}")
    return nombres


def proveedor(corto):
    """El proveedor configurado de `corto` (`"directorio"` o `"archivo.directorio"`), ya validado. Sin configurar y
    sin valor por defecto: `ConfigError`; un nombre que nadie registró: `ExtensionError`."""
    punto = _punto(corto)
    if punto in VARIOS:
        raise ExtensionError(f"{punto} tiene varios proveedores: usá proveedores()")
    ext.cargar_incluidos()
    return ext.resolver(punto, 1, _nombres(punto)[0])


def proveedores(corto):
    """Los proveedores configurados de un punto con varios (`fuente`), en el orden de la configuración, como pares
    `(nombre, proveedor)`."""
    punto = _punto(corto)
    if punto not in VARIOS:
        return [(_nombres(punto)[0], proveedor(punto))]
    ext.cargar_incluidos()
    return [(n, ext.resolver(punto, 1, n)) for n in _nombres(punto)]


def nombre_configurado(corto):
    """El nombre del proveedor configurado (o los nombres, separados por coma), o `None` si falta."""
    punto = _punto(corto)
    try:
        return ", ".join(_nombres(punto))
    except (ConfigError, ExtensionError):
        return None


def exigir(corto, prov, capacidad):
    """`NoAplica` si `prov` no declara `capacidad`. Devuelve `prov`."""
    punto = _punto(corto)
    if capacidad not in getattr(prov, "capacidades", frozenset()):
        raise NoAplica(punto, capacidad, nombre_configurado(punto))
    return prov


def primero_con(corto, capacidad):
    """El primer proveedor configurado de `corto` que declara `capacidad`, o `None`."""
    for _, prov in proveedores(corto):
        if capacidad in getattr(prov, "capacidades", frozenset()):
            return prov
    return None
