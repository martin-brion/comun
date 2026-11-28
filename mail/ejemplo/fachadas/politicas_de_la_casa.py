"""Políticas de una casa inventada, de ejemplo (CONTRATO §5), y la ubicación del componente para sus fachadas.

Una instalación real pone acá lo suyo: qué casillas son generales, desde cuál sale un mail según su contenido, qué
valida antes de dejar un borrador. Este ejemplo suma una opción `--referencia` (el código de un caso, que va al final
del asunto) y ordena las casillas personales antes que las generales.
"""
import os
import re
import sys

_AQUI = os.path.dirname(os.path.abspath(__file__))
for _c in (os.environ.get("MAIL_COMPONENTE"), os.path.join(_AQUI, "..", "..")):
    if _c and os.path.isfile(os.path.join(_c, "mail", "__init__.py")):
        _c = os.path.abspath(_c)
        if _c not in sys.path:
            sys.path.insert(0, _c)
        break

#: Nombres propios de la casa que las fachadas suman a outlook_read y outlook_mail.
EXTRAS_LECTURA = ["GENERALES"]
EXTRAS_REDACCION = []

GENERALES = {"ventas", "info", "compras"}
_REFERENCIA = re.compile(r"[A-Z]{2}-\d{4}")


def opciones(comando):
    if comando in ("nuevo", "responder"):
        return [(("--referencia",), dict(help="código del caso (AB-1234): va al final del asunto"))]
    return []


def casilla(smtp):
    local, _, dominio = (smtp or "").lower().partition("@")
    return ("general" if local in GENERALES else "personal"), dominio.rsplit(".", 1)[-1].upper()[:2]


def prioridad(tipo, pais):
    return 0 if tipo == "personal" else 1


def antes_de_armar(operacion, datos, opciones):
    ref = (opciones or {}).get("referencia")
    if ref is not None and not _REFERENCIA.fullmatch(ref):
        raise ValueError("la referencia va como AB-1234")


def despues_de_armar(operacion, borrador, opciones):
    ref = (opciones or {}).get("referencia")
    if not ref:
        return []
    borrador.Subject = f"{borrador.Subject} [{ref}]"
    return [f"[referencia {ref}]"]


def con_cuerpo(operacion, borrador, opciones):
    if operacion == "crear":
        despues_de_armar(operacion, borrador, opciones)


from mail import politicas as _politicas  # noqa: E402
_politicas.registrar(sys.modules[__name__])
