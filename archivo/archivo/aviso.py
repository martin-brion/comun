r"""aviso.py - el aviso de la falla de la corrida, en UN solo aviso.

Un aviso por incidente y por día como mucho. Si el monitor de la instalación está sano, el que avisa es él y acá no se
manda nada. Si no, este módulo manda el suyo (el aviso de respaldo): tres partes (qué pasa, qué impacto, qué hacer) y,
abajo, el final del log de la corrida saneado: sin direcciones, sin caracteres de control ni de marcado, y nunca
contenido de un correo.

El canal sale del proveedor de `archivo.aviso/1` (`proveedores.aviso`): `correo` manda por SMTP con TLS y usuario,
`ninguno` no manda nada. Lo propio de una instalación se suma desde afuera:

- `vigia_sano(ahora)` -> `(sano, motivo)`: si el monitor de la instalación está mirando. Sin él, nunca lo está.
- `armar(motivo, lineas, ahora)` -> `(asunto, cuerpo)`: el aviso armado con los textos de la instalación. Sin él, el
  genérico (`aviso.asunto`, `aviso.cuerpo`, `aviso.cola` de `[textos]`).

    python -m archivo aviso [--log <ruta>] [--estado <ruta>] [--ahora <epoch>]
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from . import config, puntos, secretos, textos


def _ruta(clave):
    valor = config.valor(clave, None)
    return Path(valor) if valor else None


def _destinatarios():
    para = config.valor("aviso.para", None)
    return ", ".join(para) if para else None


BASE = _ruta("servicio.base")
LOG = _ruta("aviso.log")
ESTADO_ALERTA = _ruta("aviso.estado")
PARA = _destinatarios()
HOST = config.valor("aviso.host", None)
RECORDATORIO_S = 24 * 3600       # un aviso por día como mucho
COLA = 30
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")

#: El gestor de secretos de la instalación (`archivo.secretos`).
get_secret = secretos.obtener


def sanear(linea, largo=200):
    """Una línea del log apta para el aviso: sin direcciones, sin caracteres de control ni de marcado."""
    t = EMAIL.sub("(direccion)", str(linea))
    t = re.sub(r"[^\w .,:;/%()\[\]=+\-·¿?*'\"]", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:largo]


def cola(ruta=None, n=COLA):
    """Las últimas `n` líneas no vacías del log, saneadas. Sin log o sin poder leerlo, `[]`."""
    ruta = LOG if ruta is None else ruta
    if ruta is None:
        return []
    try:
        with open(ruta, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(f.tell() - 64 * 1024, 0))
            lineas = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [sanear(l) for l in lineas[-n:] if l.strip()]


def _leer_json(ruta):
    if ruta is None:
        return None
    try:
        return json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sin_vigia(ahora):
    """Sin monitor en la instalación: nunca hay quien avise por el motor."""
    return False, ""


def _armar_generico(motivo, lineas, ahora):
    """(asunto, cuerpo) del aviso de respaldo con los textos de `[textos]`."""
    hora = time.strftime("%d/%m %H:%M", time.localtime(ahora))
    partes = [textos.t("aviso.cuerpo", hora=hora, motivo=motivo)]
    if lineas:
        partes += [textos.t("aviso.cola", n=len(lineas))] + [f"  {l}" for l in lineas]
    return textos.t("aviso.asunto"), "\n".join(partes) + "\n"


def mandar(asunto, cuerpo, u, p):
    """Entrega el aviso con el proveedor configurado. Con usuario y clave ya leídos y un proveedor que los acepta
    (`enviar`), los usa; si no, el proveedor los lee solo (`avisar`). Falla con la excepción del canal."""
    prov = puntos.proveedor("aviso")
    enviar = getattr(prov, "enviar", None)
    if u and p and enviar is not None:
        return enviar(asunto, cuerpo, u, p)
    return prov.avisar(asunto, cuerpo)


def decidir(ahora, sano, estado_alerta):
    """'vigia' (avisa el monitor) | 'ya' (el aviso de respaldo ya salió hoy) | 'mandar'."""
    if sano:
        return "vigia"
    ult = (estado_alerta or {}).get("ultimo_aviso")
    if isinstance(ult, (int, float)) and ahora - ult < RECORDATORIO_S:
        return "ya"
    return "mandar"


def main(ahora=None, enviar=None, sano_fn=None, estado=None, log=None):
    """Decide y, si hace falta, avisa. Devuelve 0; sale con el texto de `aviso.sin_credenciales` si faltan los
    secretos del canal. `enviar(asunto, cuerpo, usuario, clave)` y `sano_fn(ahora)` se pueden reemplazar."""
    ahora = ahora or time.time()
    enviar = enviar or mandar
    sano_fn = sano_fn or globals().get("vigia_sano") or _sin_vigia
    estado = ESTADO_ALERTA if estado is None else estado
    sano, motivo = sano_fn(ahora)
    que = decidir(ahora, sano, _leer_json(estado))
    hora = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ahora))
    if que == "vigia":
        print(f"{hora} " + textos.t("aviso.avisa_el_monitor", motivo=motivo))
        return 0
    if que == "ya":
        print(f"{hora} " + textos.t("aviso.ya_aviso", motivo=motivo))
        return 0
    u = p = None
    credencial = config.valor("aviso.credencial", None)
    if credencial:
        u, p = get_secret(credencial + "_USER"), get_secret(credencial + "_PASS")
        if not u or not p:
            sys.exit(textos.t("aviso.sin_credenciales", credencial=credencial))
    armar = globals().get("armar") or _armar_generico
    asunto, cuerpo = armar(motivo, cola(log) if log else cola(), ahora)
    enviar(asunto, cuerpo, u, p)
    if estado is not None:
        try:
            Path(estado).write_text(json.dumps({"ultimo_aviso": ahora}), encoding="utf-8")
        except OSError:
            pass
    print(f"{hora} " + textos.t("aviso.mandada", para=PARA or "", motivo=motivo))
    return 0


def como_script(argv=None):
    """Lo que hacía el programa de la instalación: `sys.exit(main())`. Las opciones son del verbo `aviso`; lo que no
    se reconoce se ignora, como antes."""
    ap = argparse.ArgumentParser(prog="aviso", description="Avisa de la falla de la corrida (un aviso por incidente).")
    ap.add_argument("--log", help="el log de la corrida (por defecto aviso.log)")
    ap.add_argument("--estado", help="el estado del aviso (por defecto aviso.estado)")
    ap.add_argument("--ahora", type=float, help="la hora en segundos desde 1970 (por defecto la de ahora)")
    args, _ = ap.parse_known_args(sys.argv[1:] if argv is None else argv)
    sys.exit(main(ahora=args.ahora, estado=args.estado, log=args.log))
