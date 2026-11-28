"""mail: una interfaz para el correo de una persona, con un adaptador por cliente (CONTRATO.md).

    from mail import abrir
    c = abrir("outlook")            # o "thunderbird", o "doble"
    for m in c.listar("inbox", n=10):
        print(m["fecha"], m["de"], m["asunto"], m["entry_id"])

Solo biblioteca estándar al importar: lo de cada cliente (pywin32, el puente de Thunderbird) se carga recién al usarlo.
"""
from .adaptador import Adaptador, NoSoportado

__all__ = ["abrir", "Adaptador", "NoSoportado", "CLIENTES"]

CLIENTES = ("outlook", "thunderbird", "doble")


def abrir(cliente=None, **kw):
    """El adaptador de `cliente`. Sin cliente, el de la configuración (`MAIL_CONFIG`), o Outlook."""
    if cliente is None:
        from .config import leer
        conf = leer()
        cliente = conf.get("cliente") or "outlook"
        if conf.get("politicas"):
            from . import politicas
            if politicas.registrada() is None:
                politicas.cargar_archivo(conf["politicas"])
    if cliente == "outlook":
        from .outlook import Adaptador as A
    elif cliente == "thunderbird":
        from .thunderbird import Adaptador as A
    elif cliente == "doble":
        from .doble import Adaptador as A
    else:
        raise ValueError(f"cliente desconocido: {cliente!r}. Hay: {', '.join(CLIENTES)}")
    return A(**kw)
