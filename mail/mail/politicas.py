"""Políticas de la casa: lo propio de cada instalación, llamado en puntos fijos (CONTRATO §5).

Una instalación registra un módulo suyo con `registrar(modulo)` o con la ruta de su configuración. Cada punto es
opcional: el que el módulo no define usa el comportamiento genérico de acá. Una política que falla frena el comando;
nunca se sigue en silencio.
"""
import importlib.util
import os

_modulo = None


def registrar(modulo):
    """Registra el módulo de políticas de la instalación (o `None` para quitarlo). Devuelve el anterior."""
    global _modulo
    anterior, _modulo = _modulo, modulo
    return anterior


def registrada():
    return _modulo


def cargar_archivo(ruta):
    """Carga un módulo de políticas desde un archivo .py y lo registra."""
    ruta = os.path.abspath(ruta)
    if not os.path.isfile(ruta):
        raise FileNotFoundError(f"no existe el módulo de políticas: {ruta}")
    import sys
    spec = importlib.util.spec_from_file_location("mail_politicas_de_la_casa", ruta)
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modulo          # el módulo puede registrarse a sí mismo al importarse
    spec.loader.exec_module(modulo)
    registrar(modulo)
    return modulo


def _punto(nombre):
    return getattr(_modulo, nombre, None) if _modulo is not None else None


def opciones(comando):
    """Opciones propias de la casa para `comando` (`nuevo`, `responder`, `reenviar`): [(nombres, kwargs)]."""
    f = _punto("opciones")
    return [(tuple(n) if isinstance(n, (list, tuple)) else (n,), dict(kw)) for n, kw in (f(comando) or [])] if f else []


def casilla(smtp):
    """(tipo, pais) de una casilla del perfil. Sin política, los dos vacíos."""
    f = _punto("casilla")
    if not f:
        return "", ""
    tipo, pais = f(smtp)
    return tipo or "", pais or ""


def prioridad(tipo, pais):
    """Orden de lectura de una casilla: la menor encabeza. Sin política, todas iguales (manda la del perfil)."""
    f = _punto("prioridad")
    return f(tipo, pais) if f else 0


#: Las carpetas especiales a las que `importar` puede fusionar una carpeta del árbol (CONTRATO §2.6). La Bandeja de
#: salida no está: no se importa.
USOS_ESPECIALES = ("inbox", "sent", "drafts", "trash", "junk", "archives", "templates")


def carpetas_especiales():
    """`{nombre de una carpeta del primer nivel del árbol: carpeta especial del cliente}` para `importar`, sin
    mayúsculas ni blancos de borde. Sin política, vacío: cada carpeta va por su nombre."""
    f = _punto("carpetas_especiales")
    if not f:
        return {}
    out = {}
    for nombre, uso in dict(f() or {}).items():
        if uso not in USOS_ESPECIALES:
            raise ValueError(f"carpetas_especiales: «{nombre}» va a «{uso}», que no es una carpeta especial "
                             f"({', '.join(USOS_ESPECIALES)})")
        out[str(nombre).strip().casefold()] = uso
    return out


def cuenta_por_defecto(opciones):
    """Casilla de salida de un mail nuevo cuando no se pidió una, o None (la del perfil)."""
    f = _punto("cuenta_por_defecto")
    return f(opciones) if f else None


def antes_de_armar(operacion, datos, opciones):
    """Antes de tocar el cliente. La casa frena con ValueError. Sin política, una opción desconocida es un error."""
    f = _punto("antes_de_armar")
    if f:
        f(operacion, datos, opciones)
        return
    sobran = sorted(k for k, v in (opciones or {}).items() if v is not None and v is not False)
    if sobran:
        raise TypeError(f"{operacion}: opciones sin una política de la casa que las reciba: {', '.join(sobran)}")


def con_cuerpo(operacion, borrador, opciones):
    """Con el cuerpo y la firma ya puestos en el borrador, antes de los cambios genéricos de destinatarios."""
    f = _punto("con_cuerpo")
    if f:
        f(operacion, borrador, opciones)


def despues_de_armar(operacion, borrador, opciones):
    """Con el borrador armado, antes de los adjuntos y de guardarlo. Devuelve notas para la línea de estado."""
    f = _punto("despues_de_armar")
    return [str(n) for n in (f(operacion, borrador, opciones) or [])] if f else []


def antes_de_despachar(borrador):
    """Antes de la guarda de envío. La casa frena con una excepción."""
    f = _punto("antes_de_despachar")
    if f:
        f(borrador)


def cuerpo_html(texto, opciones):
    """Texto plano → HTML. Sin política, el armado genérico del componente."""
    f = _punto("cuerpo_html")
    if f:
        return f(texto, opciones or {})
    from .texto import texto_a_html
    return texto_a_html(texto, nota_ia=bool((opciones or {}).get("nota_ia")))


def prueba(chiste=None):
    """(asunto, cuerpo HTML, nota para la línea de estado) del mail de prueba de acceso."""
    f = _punto("prueba")
    if f:
        asunto, cuerpo, nota = f(chiste)
        return asunto, cuerpo, nota or ""
    from .texto import texto_a_html
    cuerpo = texto_a_html("Esta es una prueba de acceso al correo.\n\n"
                          "Si te llegó este mail, la herramienta puede leer y mandar correo con tu cuenta.\n\n"
                          "Saludos.")
    return "Prueba de acceso al correo", cuerpo, ""
