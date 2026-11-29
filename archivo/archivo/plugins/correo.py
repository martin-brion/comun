"""correo: el proveedor de `archivo.aviso/1` que manda el aviso por SMTP con TLS y usuario (CONTRATO §2.3).

Lee de la configuración `aviso.host`, `aviso.puerto` y `aviso.para`, y de los secretos `<aviso.credencial>_USER` y
`<aviso.credencial>_PASS` (el remitente es el usuario). Importarlo no tiene efectos: nada se lee hasta que se avisa.

Además de lo que pide el punto (`nombre`, `avisar`), ofrece `enviar(asunto, cuerpo, usuario, clave)`, para quien ya
leyó las credenciales (el motor, en `aviso.mandar`).
"""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .. import config, secretos
from ..errores import ConfigError

nombre = "correo"


def enviar(asunto, cuerpo, usuario, clave):
    """Un mensaje de `usuario` a `aviso.para`. Falla con la excepción del canal (red, TLS, autenticación)."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = usuario, ", ".join(config.valor("aviso.para")), asunto
    m["Date"], m["Message-ID"] = formatdate(localtime=True), make_msgid(domain=usuario.split("@")[1])
    m.set_content(cuerpo)
    with smtplib.SMTP_SSL(config.valor("aviso.host"), config.valor("aviso.puerto"),
                          context=ssl.create_default_context(), timeout=60) as s:
        s.login(usuario, clave)
        s.send_message(m)


def avisar(asunto, cuerpo):
    credencial = config.valor("aviso.credencial")
    usuario, clave = secretos.obtener(credencial + "_USER"), secretos.obtener(credencial + "_PASS")
    if not usuario or not clave:
        raise ConfigError(f"Faltan los secretos {credencial}_USER y {credencial}_PASS del aviso")
    enviar(asunto, cuerpo, usuario, clave)
