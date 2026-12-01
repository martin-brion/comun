"""Lectura de una operación del catálogo (`toolbelt.json`) para las herramientas que la usan. Pura: recibe el dict.

El catálogo es el del motor: la lista de operaciones que aprueba quien opera el bot. Estas herramientas no agregan
otro catálogo; leen la misma entrada y unas pocas claves propias que el motor ignora (CONTRATO.md §4):

- `recibe_lote: true`  la operación acepta un lote de archivos del chat (`script_lote`), con `--carpeta <ruta>`.
- `entrega: "pdf"`     la operación arma un PDF que se adjunta en el chat privado (`script_pdf`), con `--out <ruta>`.
- `entrega: "mail"`    la operación arma un mail que pasa por el circuito de mail del motor (`script_mail`).
- `fijos: [...]`       argumentos que aprobó quien opera el bot y van siempre, después de los del pedido.
- `reservados_extra`   flags propios de la operación que el pedido no puede escribir (además de los del catálogo).
- `aplicar`            el flag con que `script_operacion` aplica la operación (`--aplicar` o `--apply`), tras la tarjeta.
                       Pide `escribe: true`.
- `credenciales`, `dependencias`, `destinos`, `entorno`: lo que recibe el script en el ejecutor aislado del motor,
                       con las mismas reglas que en un `bot.json` (contrato.py). Sin declararlas, como el catálogo del
                       motor: el par de Odoo de la persona, los destinos de la instancia y ninguna variable.
- `corrige: {...}`     cómo se corrige o se deshace la operación: `{"deshacer": "<operación>", "ventana_min": N}`. La
                       corrección es otra operación aplicable del catálogo y pasa por la misma tarjeta. Una operación que
                       entrega algo o recibe material no puede declararla: lo que sale de la casa no se deshace.
                       Mal declarada, la operación entera se rechaza: no corre por ninguna de estas herramientas.

Lo que el motor ya define se respeta igual: `script` (o el de arriba), `verbo` (el nombre de la operación va primero),
`dependencias` y `reservados` del catálogo.
"""
import re

from . import contrato

NOMBRE = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}")
FLAG = re.compile(r"--[a-z0-9][a-z0-9-]*")
ENTREGAS = ("pdf", "mail")


class CatalogoError(ValueError):
    pass


def _ruta_relativa(rel):
    return (isinstance(rel, str) and bool(rel) and "\\" not in rel and not rel.startswith("/")
            and not any(p in ("", ".", "..") for p in rel.split("/")))


def _repo(valor):
    return _ruta_relativa(valor) and "/" not in valor


def operacion(cfg, nombre):
    """La operación `nombre` normalizada, o CatalogoError con el motivo para la persona:

        {"nombre", "repo", "script", "verbo", "escribe", "dependencias", "reservados", "fijos", "recibe_lote", "entrega",
         "aplicar", "corrige"}
    """
    if not isinstance(nombre, str) or not NOMBRE.fullmatch(nombre):
        raise CatalogoError("Indicá el nombre de una operación del catálogo.")
    if not isinstance(cfg, dict) or not isinstance(cfg.get("operaciones"), dict):
        raise CatalogoError("El catálogo de operaciones no está configurado en este bot.")
    op = cfg["operaciones"].get(nombre)
    if not isinstance(op, dict):
        raise CatalogoError(f"La operación «{nombre}» no está en el catálogo aprobado.")
    script = op.get("script", cfg.get("script"))
    if not (isinstance(script, list) and len(script) == 2 and _repo(script[0]) and _ruta_relativa(script[1])
            and script[1].startswith("apps/") and script[1].endswith(".py")):
        raise CatalogoError(f"La operación «{nombre}» no declara un script válido bajo apps/.")
    dependencias = cfg.get("dependencias", [])
    if not isinstance(dependencias, list) or not all(_repo(r) for r in dependencias):
        raise CatalogoError("Las dependencias del catálogo no son una lista de repos.")
    reservados = cfg.get("reservados", {})
    if not isinstance(reservados, dict) or not all(isinstance(f, str) and FLAG.fullmatch(f) for f in reservados):
        raise CatalogoError("Los reservados del catálogo no son flags.")
    extra = op.get("reservados_extra", [])
    if not isinstance(extra, list) or not all(isinstance(f, str) and FLAG.fullmatch(f) for f in extra):
        raise CatalogoError(f"La operación «{nombre}» declara reservados_extra inválidos.")
    fijos = op.get("fijos", [])
    if not isinstance(fijos, list) or not all(isinstance(a, str) and a and "\n" not in a for a in fijos) or len(fijos) > 20:
        raise CatalogoError(f"La operación «{nombre}» declara fijos inválidos.")
    verbo, escribe, recibe_lote = op.get("verbo", False), op.get("escribe", False), op.get("recibe_lote", False)
    entrega = op.get("entrega")
    if not all(isinstance(x, bool) for x in (verbo, escribe, recibe_lote)) or (entrega is not None and entrega not in ENTREGAS):
        raise CatalogoError(f"La operación «{nombre}» tiene una declaración inválida.")
    aplicar = op.get("aplicar")
    if aplicar is not None and (aplicar not in FLAGS_APLICAR or not escribe or entrega is not None or recibe_lote):
        raise CatalogoError(f"La operación «{nombre}» declara mal con qué flag se aplica.")
    if "corrige" in op:
        _validar_corrige(cfg, nombre, op)
    donde = f"La operación «{nombre}»"
    try:
        credenciales = contrato.validar_credenciales(op["credenciales"], donde) if "credenciales" in op else None
        propias = contrato.validar_dependencias(op.get("dependencias", []), donde, script[0])
        destinos = contrato.validar_destinos(op["destinos"], donde) if "destinos" in op else None
        entorno = contrato.validar_entorno(op["entorno"], donde) if "entorno" in op else None
    except contrato.ContratoError as exc:
        raise CatalogoError(str(exc)) from None
    return {"nombre": nombre, "repo": script[0], "script": script[1], "verbo": verbo, "escribe": escribe,
            "dependencias": list(dict.fromkeys(r for r in list(dependencias) + propias if r != script[0])),
            "credenciales": credenciales, "destinos": destinos, "entorno": entorno,
            "reservados": sorted(set(reservados) | set(extra)), "fijos": list(fijos),
            "recibe_lote": recibe_lote, "entrega": entrega, "aplicar": aplicar,
            "corrige": dict(op["corrige"]) if "corrige" in op else None}


FLAGS_APLICAR = ("--aplicar", "--apply")
VENTANA_MAX_MIN = 24 * 60
CLAVES = ("entrega", "recibe_lote", "fijos", "reservados_extra", "aplicar", "corrige", "credenciales", "dependencias",
          "destinos", "entorno")


def _validar_corrige(cfg, nombre, op):
    """CatalogoError si la declaración `corrige` no vale: otra operación aplicable del catálogo, con su ventana, y nunca
    en algo que sale de la casa o recibe material."""
    d = op.get("corrige")
    malo = f"La operación «{nombre}» declara mal cómo se corrige: no corre."
    if not isinstance(d, dict) or set(d) != {"deshacer", "ventana_min"}:
        raise CatalogoError(malo)
    if type(d["ventana_min"]) is not int or not 1 <= d["ventana_min"] <= VENTANA_MAX_MIN:
        raise CatalogoError(malo)
    if op.get("entrega") is not None or op.get("recibe_lote"):
        raise CatalogoError(f"La operación «{nombre}» entrega algo o recibe material: lo que sale no se deshace.")
    if op.get("aplicar") not in FLAGS_APLICAR:
        raise CatalogoError(malo)
    inversa = d["deshacer"]
    if not isinstance(inversa, str) or not NOMBRE.fullmatch(inversa) or inversa == nombre:
        raise CatalogoError(malo)
    otra = cfg["operaciones"].get(inversa)
    if not isinstance(otra, dict) or "corrige" in otra:      # una corrección no se corrige a su vez (y no hay recursión)
        raise CatalogoError(malo)
    try:
        normal = operacion(cfg, inversa)                      # la corrección entera, con la misma validación
    except CatalogoError:
        raise CatalogoError(malo) from None
    if not normal["aplicar"]:
        raise CatalogoError(malo)


def invalidas(cfg):
    """[(operación, motivo)] de las operaciones con claves de estas herramientas que no valen: para el aviso al cargar."""
    salida = []
    for nombre, op in sorted(((cfg or {}).get("operaciones") or {}).items()):
        if isinstance(op, dict) and any(k in op for k in CLAVES):
            try:
                operacion(cfg, nombre)
            except CatalogoError as exc:
                salida.append((nombre, str(exc)))
    return salida


def argv_base(op, args_pedido):
    """Los argumentos del script: el verbo (si la operación lo usa), los del pedido ya validados y los fijos."""
    return ([op["nombre"]] if op["verbo"] else []) + list(args_pedido) + list(op["fijos"])


def escrituras_de(cfg, op):
    """0.1.0-dev.4: los nombres de las operaciones del catálogo que aplican el MISMO script que `op` (para decirle al agente
    cuál es el camino de escritura cuando pide aplicar una que no escribe, o cuando ensaya). Las que no valen, no cuentan."""
    nombres = []
    for nombre in sorted(((cfg or {}).get("operaciones") or {})):
        try:
            otra = operacion(cfg, nombre)
        except CatalogoError:
            continue
        if otra["aplicar"] and (otra["repo"], otra["script"]) == (op["repo"], op["script"]):
            nombres.append(nombre)
    return nombres
