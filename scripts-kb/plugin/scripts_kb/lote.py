"""Lote de archivos del chat → un script del KB. Genérico: no sabe qué son las fotos ni qué hace el script.

Una persona manda fotos o PDF al chat; el bot las custodia como un lote (bot.lotes). Esta herramienta deja ese lote en
la carpeta de trabajo del turno, con un índice, y corre en ensayo una operación del catálogo que declare
`recibe_lote: true`, con `--carpeta <ruta>`. Lo particular de cada circuito está en su script y en su workflow.
"""
import hashlib
import json
from pathlib import Path
import re

from . import motor

LOTE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
NOMBRE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,119}")
TIPOS_IMAGEN = ("image/jpeg", "image/png", "image/webp", "image/heic")
TIPOS = TIPOS_IMAGEN + ("application/pdf",)
ARCHIVOS_MAX = 60


class LoteError(ValueError):
    pass


def validar_pedido(args, operacion):
    """Forma del pedido y que la operación admita un lote. Puro. `operacion` es la de catalogo.operacion."""
    if not isinstance(args, dict) or set(args) - {"lote_id", "operacion", "args"}:
        raise LoteError("Indicá lote_id, operacion y args (lista).")
    if not isinstance(args.get("lote_id"), str) or not LOTE_ID.fullmatch(args["lote_id"]):
        raise LoteError("lote_id inválido.")
    if not isinstance(operacion, dict) or operacion.get("recibe_lote") is not True:
        raise LoteError("Esa operación no está en el catálogo o no recibe un lote de archivos.")
    return operacion["repo"], operacion["script"]


def extension(tipo):
    """En la carpeta, una foto va normalizada (JPEG) y un PDF tal cual."""
    return "pdf" if tipo == "application/pdf" else "jpg"


def indice(archivos):
    """[{n, archivo, nombre, tipo, sha256}] de los archivos del lote, en orden. Puro salvo leer los bytes para la huella.

    El SHA-256 es el del original que mandó la persona: es lo que el script usa para atar cada lectura a su archivo
    y para no cargar dos veces lo mismo. `tipo` es el del original; `archivo`, el nombre en la carpeta (una foto queda
    como JPEG normalizado). Rehúsa lo que no es foto ni PDF, nombres raros y lotes desmedidos.
    """
    if not archivos or len(archivos) > ARCHIVOS_MAX:
        raise LoteError(f"Un lote lleva de 1 a {ARCHIVOS_MAX} archivos.")
    filas, vistos = [], set()
    for n, (nombre, tipo, ruta) in enumerate(archivos, 1):
        if not isinstance(nombre, str) or not NOMBRE.fullmatch(nombre) or nombre.lower() in vistos:
            raise LoteError("El lote trae un nombre de archivo inválido o repetido.")
        if tipo not in TIPOS:
            raise LoteError(f"El lote trae un archivo que no es foto ni PDF ({tipo}).")
        ruta = Path(ruta)
        if ruta.is_symlink() or not ruta.is_file():
            raise LoteError("El lote trae un archivo que no se puede leer.")
        vistos.add(nombre.lower())
        # `archivo` es el nombre en la carpeta de trabajo: lo fija la herramienta, no quien mandó la foto.
        filas.append({"n": n, "archivo": f"{n:02d}.{extension(tipo)}", "nombre": nombre, "tipo": tipo,
                      "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest()})
    return filas


def escribir_indice(carpeta, filas):
    destino = Path(carpeta) / "indice.json"
    destino.write_text(json.dumps({"archivos": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    return destino


async def preparar_carpeta(ctx, lote_id, consumidores):
    """Deja el lote en la carpeta del turno, con las fotos normalizadas y el índice. Devuelve (carpeta, filas)."""
    archivos = await motor.lote_de(ctx, lote_id, consumidores)
    filas = indice(archivos)
    carpeta = Path(motor.carpeta_del_turno(ctx)) / f"lote-{lote_id}"
    carpeta.mkdir(parents=True, exist_ok=True)
    for viejo in carpeta.iterdir():          # la carpeta es de este lote: nada de una corrida anterior queda adentro
        if viejo.is_file() or viejo.is_symlink():
            viejo.unlink()
    for fila, (nombre, tipo, ruta) in zip(filas, archivos):
        datos = await motor.normalizar_imagen(ctx, ruta) if tipo in TIPOS_IMAGEN else Path(ruta).read_bytes()
        (carpeta / fila["archivo"]).write_bytes(datos)
    escribir_indice(carpeta, filas)
    return carpeta, filas
