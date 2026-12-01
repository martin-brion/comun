"""La configuración de una instalación: claves, tipos y valores por defecto (CONTRATO §3).

Dos fuentes, que no se mezclan:
- **por código:** el módulo de la casa llama a `registrar(dic)` antes de importar cualquier módulo del motor;
- **por archivo:** `ARCHIVO_CONFIG` apunta a un `.toml` (Python 3.11 o más nuevo) o a un `.json`, que se lee la
  primera vez que se pide un valor. Si hay registro por código, el archivo se ignora.

El diccionario puede venir anidado (`{"permisos": {"smb": {"servidor": ...}}}`), con claves con punto
(`{"permisos": {"smb.servidor": ...}}`) o plano (`{"permisos.smb.servidor": ...}`). La sección `[textos]` tiene una
sola clave, `textos`: el diccionario clave de texto → texto de la instalación (`archivo.textos`).

    BASE = config.valor("servicio.base", None)        # al importar: sin configuración, None
    raiz = config.valor("servicio.base")              # al usarla: sin configuración, ConfigError (código 2)

Una clave desconocida o de otro tipo es `ConfigError` al registrar. Las tablas de este módulo son las de
CONTRATO §3.2: `tests/test_config.py` exige que sean exactamente las mismas.
"""
import json
import os

from .errores import ConfigError

FALTA = object()   # sin valor por defecto
_SIN = object()

# sección -> ((clave relativa, tipo, defecto), ...), en el orden del contrato.
SECCIONES = {
    "proveedores": (
        ("directorio", "str", FALTA),
        ("permisos", "str", FALTA),
        ("almacen", "str", FALTA),
        ("captura", "str", FALTA),
        ("fuente", "list[str]", []),
        ("destino", "str", "eml"),
        ("comparacion", "str", FALTA),
        ("aviso", "str", "ninguno"),
    ),
    "directorio": (
        ("roles.direccion.id", "str", "direccion"),
        ("roles.direccion.campo", "str", "direccion"),
        ("roles.mando_medio.id", "str", "mando_medio"),
        ("roles.mando_medio.campo", "str", "mando_medio"),
        ("roles.operativo.id", "str", "operativo"),
        ("prefijo_lista", "str", "DL-"),
        ("prefijo_grupo", "str", "lectores-"),
        ("plantilla_cuenta_vista", "str", "{sam}"),
        ("grupo_area.colectivo", "str", FALTA),
        ("piloto.grupo_area_colectivo", "str", ""),
        ("piloto.prefijo_doble", "str", "prueba-"),
        ("ad.dominio_dns", "str", FALTA),
        ("ad.ou_grupos", "str", FALTA),
        ("ad.ou_usuarios_prueba", "str", FALTA),
        ("ad.ou_cuentas_servicio", "str", FALTA),
        ("ad.descripcion_cuenta_servicio", "str", "Cuenta de servicio del archivo de correo"),
    ),
    "permisos": (
        ("base_raiz", "list[Ace]", FALTA),
        ("principal_listar", "str", FALTA),
        ("principales_conocidos", "dict[str, str]", {}),
        ("grupo_admins", "str", FALTA),
        ("dominio_netbios", "str", FALTA),
        ("credencial", "str", FALTA),
        ("cuenta_servicio", "str", FALTA),
        ("smb.servidor", "str", FALTA),
        ("smb.share", "str", FALTA),
        ("smb.raiz", "str", FALTA),
        ("servidor.raiz_subida", "str", FALTA),
        ("servidor.raiz_local", "str", FALTA),
        ("servidor.padre_local", "str", FALTA),
        ("carpeta_respaldos", "str", "_acl"),
    ),
    "almacen": (
        ("raiz", "str", FALTA),
        ("smb.aviso_montaje", "str", "el montaje"),
        ("smb.tipos_cifs", "list[str]", ["cifs", "smb3"]),
    ),
    "servicio": (
        ("base", "str", FALTA),
        ("dueno_lock", "str", ""),
        ("runtime", "str", ""),
        ("hilos_relectura", "int", 4),
    ),
    "captura": (
        ("host", "str", FALTA),
        ("puerto", "int", 993),
        ("timeout", "int", 90),
        ("etiquetas_dominio", "dict[str, str]", {}),
        ("locales_archivo", "list[str]", ["archivo"]),
        ("pendiente_horas", "float", 48),
        ("dias_purga", "int", 7),
    ),
    "antivirus": (
        ("destino", "str", "127.0.0.1:3310"),
        ("edad_max_firmas_dias", "int", 3),
    ),
    "ingesta": (
        ("reintentos_red", "list[int]", [30, 90, 180, 300, 600, 600]),
    ),
    "clasificacion": (
        ("ruta", "str", FALTA),
    ),
    "aprobacion": (
        ("formato_iniciales", "str", "[A-Z]{2,4}"),
        ("dispensa_por", "list[str]", FALTA),
    ),
    "restore": (
        ("carpeta_recibidos", "str", "Recibidos"),
        ("carpeta_enviados", "str", "Enviados"),
    ),
    "lotes": (
        ("base", "str", FALTA),
        ("base_servidor", "str", FALTA),
        ("nombre", "str", "{fecha} correo {casilla} de {iniciales}"),
    ),
    "outlook": (
        ("perfil", "str", "archivo-regenerado"),
        ("cuenta", "str", "regenerado@regenerado.test"),
        ("usuario", "str", "regenerado"),
        ("clave", "str", "x"),
        ("raiz_imap", "str", "Regenerado"),
        ("dialogos", "dict", {"titulo": "Correo electrónico de Internet", "clase": "rctrl_renwnd32",
                              "id_usuario": 355, "id_clave": 350, "id_guardar": 351, "id_aceptar": 1}),
        ("carpetas_sistema", "list[str]", ["Carpetas de búsqueda", "Search Folders"]),
        ("proceso", "str", "OUTLOOK"),
        ("imap_efimero.distro", "str", FALTA),
        ("imap_efimero.raiz", "str", "/srv/regenerado"),
        ("imap_efimero.nombre", "str", "regenerado"),
        ("imap_efimero.usuario_sistema", "str", "regenerado"),
        ("nombre_cuenta", "str", "Archivo regenerado"),
        ("pc.carpeta_foto", "str", "C:\\ProgramData\\archivo\\foto"),
        ("pc.tarea_carpeta", "str", "\\archivo\\"),
        ("pc.tarea_prefijo", "str", "archivo-foto-"),
        ("pc.tarea_censo", "str", "archivo-censo"),
        ("pc.carpeta_censo", "str", "archivo\\censo"),
        ("pc.espera", "dict", {"desde": "18:00", "hasta": "23:30", "cada_s": 120, "chequeos": 2, "pausa_s": 300,
                               "max_h": 16}),
    ),
    "aviso": (
        ("host", "str", FALTA),
        ("puerto", "int", 465),
        ("para", "list[str]", FALTA),
        ("credencial", "str", FALTA),
        ("log", "str", FALTA),
        ("estado", "str", FALTA),
    ),
    "consulta": (
        ("raiz", "str", FALTA),
    ),
    "textos": (
        ("textos", "dict[str, str]", {}),
    ),
}


def _completa(seccion, clave):
    return clave if seccion == "textos" else f"{seccion}.{clave}"


#: clave completa -> (tipo, defecto)
CLAVES = {_completa(s, c): (t, d) for s, filas in SECCIONES.items() for c, t, d in filas}

HERENCIAS = ("ContainerInherit,ObjectInherit", "None")

_codigo = None          # lo registrado por código (dict plano), o None
_archivo = None         # lo leído de ARCHIVO_CONFIG (dict plano), o None si no se leyó
_ruta_archivo = None


def _es_texto(v):
    return isinstance(v, str)


def _es_entero(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _es_ace(v):
    return (isinstance(v, dict) and set(v) == {"grupo", "mascara", "herencia"} and _es_texto(v["grupo"])
            and _es_entero(v["mascara"]) and v["herencia"] in HERENCIAS)


TIPOS = {
    "str": _es_texto,
    "int": _es_entero,
    "float": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "list[str]": lambda v: isinstance(v, (list, tuple)) and all(_es_texto(x) for x in v),
    "list[int]": lambda v: isinstance(v, (list, tuple)) and all(_es_entero(x) for x in v),
    "list[Ace]": lambda v: isinstance(v, (list, tuple)) and all(_es_ace(x) for x in v),
    "dict[str, str]": lambda v: isinstance(v, dict) and all(_es_texto(k) and _es_texto(x) for k, x in v.items()),
    "dict": lambda v: isinstance(v, dict),
}


def _aplanar(dic, prefijo=""):
    """`{"permisos": {"smb": {"servidor": x}}}` → `{"permisos.smb.servidor": x}`. Se corta en cada clave conocida:
    los valores de tipo `dict` quedan enteros."""
    if not isinstance(dic, dict):
        raise ConfigError("La configuración es un diccionario")
    plano = {}
    for k, v in dic.items():
        if not isinstance(k, str) or not k:
            raise ConfigError(f"Clave de configuración inválida: {k!r}")
        clave = f"{prefijo}.{k}" if prefijo else k
        if clave in CLAVES:
            if clave in plano:
                raise ConfigError(f"Clave de configuración repetida: {clave}")
            plano[clave] = v
        elif isinstance(v, dict) and any(c.startswith(clave + ".") for c in CLAVES):
            for c, x in _aplanar(v, clave).items():
                if c in plano:
                    raise ConfigError(f"Clave de configuración repetida: {c}")
                plano[c] = x
        else:
            raise ConfigError(f"Clave de configuración desconocida: {clave}")
    return plano


def validar(dic):
    """El diccionario plano y validado de `dic`; `ConfigError` ante una clave desconocida, de otro tipo o un texto
    que no corresponde."""
    plano = _aplanar(dic)
    for clave, v in plano.items():
        tipo = CLAVES[clave][0]
        if not TIPOS[tipo](v):
            raise ConfigError(f"{clave}: se espera {tipo}")
    if "textos" in plano:
        from . import textos
        textos.validar(plano["textos"])
    return {c: (list(v) if isinstance(v, tuple) else v) for c, v in plano.items()}


def registrar(dic):
    """Registra la configuración por código (reemplaza un registro anterior). Valida todo antes de registrar."""
    global _codigo
    _codigo = validar(dic)


def reiniciar():
    """Vuelve al estado de recién importado: sin registro y sin archivo leído (lo usan las pruebas)."""
    global _codigo, _archivo, _ruta_archivo
    _codigo, _archivo, _ruta_archivo = None, None, None


def leer_archivo(ruta):
    """El diccionario plano y validado de un `.toml` o un `.json`."""
    if ruta.lower().endswith(".toml"):
        try:
            import tomllib
        except ImportError:
            raise ConfigError(f"{ruta}: leer un .toml necesita Python 3.11 o más nuevo; usá un .json") from None
        try:
            with open(ruta, "rb") as fh:
                crudo = tomllib.load(fh)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"{ruta}: no se pudo leer ({type(exc).__name__})") from None
    elif ruta.lower().endswith(".json"):
        try:
            with open(ruta, encoding="utf-8") as fh:
                crudo = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"{ruta}: no se pudo leer ({type(exc).__name__})") from None
    else:
        raise ConfigError(f"{ruta}: ARCHIVO_CONFIG va a un .toml o a un .json")
    return validar(crudo)


def _vigente():
    global _archivo, _ruta_archivo
    if _codigo is not None:
        return _codigo, "código"
    ruta = os.environ.get("ARCHIVO_CONFIG")
    if not ruta:
        return {}, "defecto"
    if _archivo is None or _ruta_archivo != ruta:
        _archivo, _ruta_archivo = leer_archivo(ruta), ruta
    return _archivo, "archivo"


def valor(clave, defecto=_SIN):
    """El valor de `clave`: el registrado, el del archivo o el defecto del contrato. Una clave sin defecto que no
    está da `ConfigError`, salvo que se pase `defecto` (lo usan las constantes de módulo al importar)."""
    if clave not in CLAVES:
        raise ConfigError(f"Clave de configuración desconocida: {clave}")
    datos, _ = _vigente()
    if clave in datos:
        return datos[clave]
    por_contrato = CLAVES[clave][1]
    if por_contrato is not FALTA:
        return json.loads(json.dumps(por_contrato))   # una copia: nadie modifica el defecto
    if defecto is not _SIN:
        return defecto
    raise ConfigError(f"Falta la clave de configuración {clave}")


def origen(clave):
    """De dónde sale `clave`: `"código"`, `"archivo"`, `"defecto"` o `"falta"`."""
    if clave not in CLAVES:
        raise ConfigError(f"Clave de configuración desconocida: {clave}")
    datos, fuente = _vigente()
    if clave in datos:
        return fuente
    return "falta" if CLAVES[clave][1] is FALTA else "defecto"


def mostrar():
    """Las líneas de `python -m archivo config`: la fuente y cada clave con su valor y su origen. Los secretos no
    están en la configuración (solo sus nombres), así que no hay nada que tapar."""
    lineas = []
    ruta = os.environ.get("ARCHIVO_CONFIG")
    if _codigo is not None:
        lineas.append("Configuración registrada por código.")
        if ruta:
            lineas.append(f"ARCHIVO_CONFIG ({ruta}) se ignora: hay configuración registrada por código.")
    elif ruta:
        lineas.append(f"Configuración del archivo {ruta}.")
    else:
        lineas.append("Sin configuración: valores por defecto.")
    for clave in CLAVES:
        o = origen(clave)
        v = "—" if o == "falta" else json.dumps(valor(clave), ensure_ascii=False, sort_keys=True)
        lineas.append(f"{clave} = {v}  ({o})")
    return lineas
