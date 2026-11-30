"""Políticas de una casa inventada, de ejemplo (CONTRATO §5), y la ubicación del componente para sus fachadas.

Una instalación real pone acá lo suyo: qué casillas son generales, desde cuál sale un mail según su contenido, qué
valida antes de dejar un borrador. Este ejemplo suma una opción `--referencia` (el código de un caso, que va al final
del asunto) y ordena las casillas personales antes que las generales.

También trae un sistema de gestión inventado que engancha los hilos con una casilla `catchall@` y con `Message-ID` que
llevan `gestion-`. Está escrito como para el `MailItem` de Outlook (`Recipients`, `ReplyRecipients`,
`PropertyAccessor`), y el borrador de Thunderbird responde igual (CONTRATO §7.2, «Políticas»):

- en una respuesta, `catchall@` pasa de Para a CC (`catchall_a_cc`);
- con `--fuera-del-sistema`, la respuesta sale del sistema: `catchall@` sale de Para, CC y Reply-To, y de
  In-Reply-To y References se quitan solo los ids de `gestion-` (`desvincular`).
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
_ANCLA_DEL_SISTEMA = re.compile(r"<[^<>]*gestion-[^<>]*>")
# Las proptag MAPI de In-Reply-To y References, como las pide una política escrita para Outlook.
PROPTAGS_DEL_HILO = ("http://schemas.microsoft.com/mapi/proptag/0x1042001F",
                     "http://schemas.microsoft.com/mapi/proptag/0x1039001F")
CC = 2                                   # OlMailRecipientType: 1 Para, 2 CC, 3 CCO


def opciones(comando):
    out = []
    if comando in ("nuevo", "responder"):
        out.append((("--referencia",), dict(help="código del caso (AB-1234): va al final del asunto")))
    if comando == "responder":
        out.append((("--fuera-del-sistema",), dict(action="store_true", default=None,
                                                   help="la respuesta sale del sistema de gestión: sin catchall "
                                                        "ni sus ids en el hilo")))
    return out


def _es_del_sistema(destinatario):
    direccion = destinatario.Address or destinatario.Name or ""
    return direccion.strip().lower().startswith("catchall@")


def catchall_a_cc(borrador):
    """`catchall@` en Para o CCO pasa a CC. Devuelve las direcciones movidas."""
    recs = borrador.Recipients
    mover = [(i, recs.Item(i).Address) for i in range(1, recs.Count + 1)
             if _es_del_sistema(recs.Item(i)) and recs.Item(i).Type != CC]
    for i, _ in sorted(mover, reverse=True):       # de mayor a menor: quitar no corre los índices que faltan
        recs.Remove(i)
    for _, direccion in mover:
        recs.Add(direccion).Type = CC
    if mover:
        recs.ResolveAll()
    return [d for _, d in mover]


def desvincular(borrador):
    """Saca `catchall@` de los destinatarios y de Reply-To, y del hilo solo los ids de `gestion-`."""
    for recs in (borrador.Recipients, borrador.ReplyRecipients):
        for i in range(recs.Count, 0, -1):
            if _es_del_sistema(recs.Item(i)):
                recs.Remove(i)
    acceso = borrador.PropertyAccessor
    for prop in PROPTAGS_DEL_HILO:
        try:
            antes = str(acceso.GetProperty(prop) or "")
        except Exception:
            continue                             # sin esa cabecera: un mail que no es respuesta
        limpio = " ".join(_ANCLA_DEL_SISTEMA.sub("", antes).split())
        if limpio != antes:
            if limpio:
                acceso.SetProperty(prop, limpio)
            else:
                acceso.DeleteProperty(prop)


def carpetas_especiales():
    """Las carpetas de un árbol restaurado de Outlook en castellano que van a la carpeta especial de Thunderbird."""
    return {"Bandeja de entrada": "inbox", "Elementos enviados": "sent", "Borradores": "drafts",
            "Elementos eliminados": "trash", "Correo electrónico no deseado": "junk"}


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
    notas = []
    if operacion == "responder" and (opciones or {}).get("fuera_del_sistema"):
        desvincular(borrador)
        notas.append("[fuera del sistema de gestión]")
    ref = (opciones or {}).get("referencia")
    if ref:
        borrador.Subject = f"{borrador.Subject} [{ref}]"
        notas.append(f"[referencia {ref}]")
    return notas


def con_cuerpo(operacion, borrador, opciones):
    if operacion == "crear":
        despues_de_armar(operacion, borrador, opciones)
    elif operacion == "responder":
        catchall_a_cc(borrador)


from mail import politicas as _politicas  # noqa: E402
_politicas.registrar(sys.modules[__name__])
