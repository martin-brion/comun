"""Pide la foto de cada servidor y la deja limpia. La foto llega de otra máquina: se reconstruye campo por campo, con tipos
y tamaños fijos, y lo que no se conoce no pasa. Una foto ausente, ilegible o vieja deja al servidor en «desconocido»."""
import json
import os
import re
import subprocess
from datetime import datetime, timezone

from . import foto as _foto

MAX_BYTES = 4 << 20
_TEXTO = re.compile(r"^[\w .:/@+~()\[\],=-]{0,300}$")
_ID = re.compile(r"^sha256:[0-9a-f]{64}$")


class FotoError(Exception):
    pass


def _t(valor, largo=300):
    """Texto corto de caracteres llanos, o None."""
    if valor is None:
        return None
    if not isinstance(valor, str) or len(valor) > largo or not _TEXTO.fullmatch(valor):
        raise FotoError("texto fuera de forma")
    return valor


def _r(valor, largo=300):
    """Texto obligatorio: un elemento de una lista nunca es nulo."""
    if valor is None:
        raise FotoError("elemento nulo")
    return _t(valor, largo)


def _lista(valor, tope):
    if not isinstance(valor, list) or len(valor) > tope:
        raise FotoError("lista fuera de forma")
    return valor


def limpiar(cruda, ahora, vigencia_s):
    """La foto, reconstruida. FotoError si no tiene la forma esperada o no es de ahora."""
    if not isinstance(cruda, dict) or cruda.get("esquema") != _foto.ESQUEMA:
        raise FotoError("esquema desconocido")
    tomada = cruda.get("tomada")
    if type(tomada) is not int or abs(ahora - tomada) > vigencia_s:
        raise FotoError("foto vencida")
    s = cruda.get("sistema")
    if not isinstance(s, dict):
        raise FotoError("falta el sistema")
    paquetes = None
    if s.get("paquetes") is not None:
        paquetes = [{"nombre": _r(p.get("nombre"), 120), "origen": _t(p.get("origen"), 200), "a": _t(p.get("a"), 120),
                     "de": _t(p.get("de"), 120), "seguridad": p.get("seguridad") is True}
                    for p in _lista(s["paquetes"], _foto.MAX_PAQUETES) if isinstance(p, dict)]
    sistema = {"id": _t(s.get("id"), 60), "version": _t(s.get("version"), 60), "nombre": _t(s.get("nombre"), 120),
               "kernel_en_uso": _t(s.get("kernel_en_uso"), 120),
               "kernels": None if s.get("kernels") is None else [_r(k, 120) for k in _lista(s["kernels"], 50)],
               "reinicio_pedido": s.get("reinicio_pedido") is True, "paquetes": paquetes,
               "listas_al": s["listas_al"] if type(s.get("listas_al")) is int and _representable(s["listas_al"]) else None,
               "desatendidas": s["desatendidas"] if isinstance(s.get("desatendidas"), bool) else None,
               "arrancado": s["arrancado"] if type(s.get("arrancado")) is int and s["arrancado"] > 0 else None}
    contenedores = None
    if cruda.get("contenedores") is not None:
        contenedores = []
        for c in _lista(cruda["contenedores"], _foto.MAX_CONTENEDORES):
            if not isinstance(c, dict) or not _ID.fullmatch(str(c.get("imagen_id"))):
                raise FotoError("contenedor fuera de forma")
            contenedores.append({k: _t(c.get(k)) or "" for k in
                                 ("nombre", "imagen_ref", "imagen_id", "creado", "estado", "salud", "proyecto", "servicio")})
    imagenes = {}
    crudas = cruda.get("imagenes") or {}
    if not isinstance(crudas, dict) or len(crudas) > _foto.MAX_CONTENEDORES:
        raise FotoError("imágenes fuera de forma")
    for clave, i in crudas.items():
        if not _ID.fullmatch(str(clave)) or not isinstance(i, dict):
            raise FotoError("imagen fuera de forma")
        rotulos = i.get("etiquetas") or {}
        if not isinstance(rotulos, dict):
            raise FotoError("imagen fuera de forma")
        imagenes[clave] = {"tags": [_r(t) for t in _lista(i.get("tags") or [], 20)],
                           "digests": [_r(d) for d in _lista(i.get("digests") or [], 20)],
                           "creada": _t(i.get("creada"), 40) or "",
                           "etiquetas": {k: _t(rotulos[k]) for k in _foto.ETIQUETAS if rotulos.get(k) is not None}}
    docker = cruda.get("docker") if isinstance(cruda.get("docker"), dict) else {}
    errores = [_r(e) for e in _lista(cruda.get("errores") or [], 20)]
    return {"tomada": tomada, "sistema": sistema, "docker": {"version": _t(docker.get("version"), 60)},
            "contenedores": contenedores, "imagenes": imagenes, "errores": errores}


def _remota(lector, tope=180):
    """Corre el lector (por ejemplo, un ssh a la hoja) dándole el archivo de la foto por la entrada."""
    with open(_foto.__file__, "rb") as f:
        fuente = f.read()
    try:
        p = subprocess.run(lector, input=fuente, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=tope,
                           env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        raise FotoError("el lector no respondió") from None
    if p.returncode != 0 or len(p.stdout) > MAX_BYTES:
        raise FotoError("el lector falló")
    try:
        return json.loads(p.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise FotoError("foto ilegible") from None


def tomar(servidor, ahora, vigencia_s, remota=_remota, local=_foto.tomar):
    """{"nombre", "estado": "ok" | "desconocido", "motivo", "foto"} de un servidor de la configuración."""
    try:
        cruda = local() if servidor["lector"] == "local" else remota(servidor["lector"])
        return {"nombre": servidor["nombre"], "estado": "ok", "motivo": "", "foto": limpiar(cruda, ahora, vigencia_s)}
    except FotoError as e:
        return {"nombre": servidor["nombre"], "estado": "desconocido", "motivo": str(e), "foto": None}


# --- 0.6.0, etapa 3: la lectura de un equipo que se actualiza por su vía (CONTRATO §11). Llega de otra máquina, como la
# foto: se reconstruye campo por campo, y un campo de más, de menos o fuera de forma invalida la lectura entera. ---
EQUIPO = ("esquema", "tomada", "version", "disponible", "pendientes", "reinicio_pedido", "automaticas",
          "ultima_instalacion")
MAX_PENDIENTES = 500
MAX_EQUIPO = 1 << 20


def _sino(valor):
    if valor is not None and not isinstance(valor, bool):
        raise FotoError("sí o no fuera de forma")
    return valor


def _representable(segundos):
    """¿Se puede escribir como fecha, como la escribe la ficha? Una hora fuera de rango cortaría la corrida entera."""
    try:
        datetime.fromtimestamp(segundos, timezone.utc)
        return True
    except (OverflowError, OSError, ValueError):
        return False


def _segundos(valor):
    if valor is not None and (type(valor) is not int or valor <= 0 or not _representable(valor)):
        raise FotoError("hora fuera de forma")
    return valor


def limpiar_equipo(cruda, ahora, vigencia_s):
    """La lectura de un equipo, reconstruida. FotoError si no tiene exactamente la forma de `esquema: 1` o no es de
    ahora. `null` es «no se pudo medir»."""
    if not isinstance(cruda, dict) or set(cruda) != set(EQUIPO):
        raise FotoError("la lectura no tiene los campos esperados")
    if type(cruda["esquema"]) is not int or cruda["esquema"] != 1:
        raise FotoError("esquema desconocido")
    tomada = cruda["tomada"]
    if type(tomada) is not int or abs(ahora - tomada) > vigencia_s:
        raise FotoError("lectura vencida")
    pendientes = None
    if cruda["pendientes"] is not None:
        pendientes = []
        for p in _lista(cruda["pendientes"], MAX_PENDIENTES):
            if not isinstance(p, dict) or set(p) != {"nombre", "seguridad"} or not isinstance(p["seguridad"], bool):
                raise FotoError("pendiente fuera de forma")
            pendientes.append({"nombre": _r(p["nombre"], 200), "seguridad": p["seguridad"]})
    return {"tomada": tomada, "version": _t(cruda["version"], 120), "disponible": _t(cruda["disponible"], 120),
            "pendientes": pendientes, "reinicio_pedido": _sino(cruda["reinicio_pedido"]),
            "automaticas": _sino(cruda["automaticas"]), "ultima_instalacion": _segundos(cruda["ultima_instalacion"])}


def _leer_equipo(argv, tope):
    """(código, salida) del lector de un equipo, o (None, b"") si no existe o no terminó. La salida va a un archivo
    temporal y se leen hasta `MAX_EQUIPO` bytes y uno más: lo que pase de ahí no es una lectura."""
    import tempfile
    with tempfile.TemporaryFile() as salida:
        try:
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=salida, stderr=subprocess.DEVNULL, timeout=tope)
        except (OSError, subprocess.TimeoutExpired):
            return None, b""
        salida.seek(0)
        return p.returncode, salida.read(MAX_EQUIPO + 1)


def tomar_equipo(equipo, ahora, vigencia_s, leer=_leer_equipo):
    """{"nombre", "estado": "ok" | "desconocido", "motivo", "lectura"} de un equipo de la configuración."""
    try:
        try:
            rc, crudo = leer(list(equipo["lector"]), equipo["tope_s"])
        except Exception:
            raise FotoError("el lector falló") from None
        if rc is None:
            raise FotoError("el lector no respondió")
        if rc != 0 or not isinstance(crudo, bytes) or len(crudo) > MAX_EQUIPO:
            raise FotoError("el lector falló")
        try:
            cruda = json.loads(crudo.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise FotoError("lectura ilegible") from None
        return {"nombre": equipo["nombre"], "estado": "ok", "motivo": "",
                "lectura": limpiar_equipo(cruda, ahora, vigencia_s)}
    except FotoError as e:
        return {"nombre": equipo["nombre"], "estado": "desconocido", "motivo": str(e), "lectura": None}
