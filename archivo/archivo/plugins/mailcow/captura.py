"""mailcow: el proveedor de `archivo.captura/1` para un servidor de correo con Rspamd y Postfix (CONTRATO §2.3).

Tiene toda la superficie del punto. `cargar_metadatos` y `dias_disponibles` delegan en `metadatos.py` (los archivos
diarios `AAAAMMDD.jsonl`, §5.9). Lo propio del servidor para bajar la copia por IMAP (host, puerto, timeout,
prefijo de las credenciales, cabeceras de antispam) sale de la configuración `[captura]` y de este módulo.

Los miembros que dependen de la configuración o de los textos de la instalación se leen al pedirlos, no al
importar el módulo. `captura.host` sin configurar da `ConfigError` al pedir `host_imap`.
"""
import re

from ... import config, textos
from . import metadatos

capacidades = frozenset({"imap"})

#: El nombre con que la clasificación anota el puntaje que vino de los metadatos.
etiqueta_score = "rspamd(metadatos)"

#: Cabeceras de antispam que mailcow/Rspamd suelen agregar; `listar` y `bajar` informan las que el mensaje trae.
campos_spam = ("X-Spam-Flag", "X-Spam-Status", "X-Spamd-Result", "X-Spam-Score",
               "X-Rspamd-Score", "X-Rspamd-Queue-Id", "X-Rspamd-Server")


def __getattr__(clave):
    if clave == "host_imap":
        return config.valor("captura.host")
    if clave == "puerto_imap":
        return config.valor("captura.puerto")
    if clave == "timeout_imap":
        return config.valor("captura.timeout")
    if clave == "aviso_sin_metadatos":
        return textos.t("captura.aviso_sin_metadatos")
    raise AttributeError(clave)


def cargar_metadatos(fuente, desde_dia=None):
    return metadatos.cargar_metadatos(fuente, desde_dia)


def dias_disponibles(fuente):
    return metadatos.dias_disponibles(fuente)


def prefijo_credencial(casilla):
    """`MAIL_<LOCAL>_<ETIQUETA>`: la etiqueta sale de `captura.etiquetas_dominio` y, sin ella, es el primer label del
    dominio en mayúsculas."""
    local, _, dom = casilla.partition("@")
    tag = config.valor("captura.etiquetas_dominio").get(dom) or dom.split(".")[0].upper()
    return "MAIL_" + re.sub(r"[^A-Z0-9]+", "_", local.upper()).strip("_") + "_" + tag
