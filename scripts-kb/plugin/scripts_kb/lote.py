"""Archivos del chat → el script de lotes que declare el catálogo. Sin lógica de lote propia y agnóstico del contenido.

Una carga masiva de fotos o documentos la maneja un solo script de lotes del KB, el mismo en la terminal y en el bot:
él arma, agrega, quita y cierra. Esta herramienta solo le pasa lo que llegó al chat: copia tal cual los archivos del
lote del bot a una carpeta de trabajo del turno, con un índice de datos (número, nombre en la carpeta, tipo, SHA-256), y
corre la operación del catálogo que declare `recibe_lote: true` con `--lote <id del bot> --carpeta <ruta>`. Qué
workflow consume ese material (facturas, productos, cualquier documento) lo decide el agente.
"""
import hashlib
import json
from pathlib import Path
import re

from . import motor

LOTE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
ARCHIVOS_MAX = 60
EXTENSION = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic",
             "application/pdf": "pdf", "audio/ogg": "ogg"}


class LoteError(ValueError):
    pass


def validar_pedido(args, operacion):
    """Forma del pedido y que la operación reciba lotes. Puro. `operacion` es la de catalogo.operacion."""
    if not isinstance(args, dict) or set(args) - {"lote_id", "operacion", "args"}:
        raise LoteError("Indicá lote_id, operacion y args (lista).")
    if not isinstance(args.get("lote_id"), str) or not LOTE_ID.fullmatch(args["lote_id"]):
        raise LoteError("lote_id inválido: es la identidad del lote del bot (L000000).")
    if not isinstance(operacion, dict) or operacion.get("recibe_lote") is not True:
        raise LoteError("Esa operación no está en el catálogo o no recibe un lote de archivos.")
    return operacion["repo"], operacion["script"]


def indice(archivos):
    """[{n, archivo, tipo, sha256, item}] de los archivos, en orden. Lee los bytes solo para la huella.

    `archivo` es el nombre en la carpeta: lo fija la herramienta (número y extensión por tipo), nunca quien mandó el
    archivo. `tipo` sale de la firma del archivo; `item`, del lote del bot (foto, audio). No filtra por contenido."""
    if not archivos or len(archivos) > ARCHIVOS_MAX:
        raise LoteError(f"Un lote lleva de 1 a {ARCHIVOS_MAX} archivos.")
    filas = []
    for n, (item, tipo, ruta) in enumerate(archivos, 1):
        ruta = Path(ruta)
        if ruta.is_symlink() or not ruta.is_file():
            raise LoteError("El lote trae un archivo que no se puede leer.")
        filas.append({"n": n, "archivo": f"{n:02d}.{EXTENSION.get(tipo, 'bin')}", "tipo": tipo,
                      "sha256": hashlib.sha256(ruta.read_bytes()).hexdigest(), "item": item})
    return filas


def escribir_indice(carpeta, lote_id, estado, filas):
    destino = Path(carpeta) / "indice.json"
    destino.write_text(json.dumps({"lote": lote_id, "estado": estado, "archivos": filas}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    return destino


async def preparar_carpeta(ctx, lote_id):
    """Copia tal cual los archivos del lote a la carpeta del turno, con el índice. Devuelve (carpeta, filas).
    Escribe con el candado de la carpeta del turno tomado (motor.cerrojo_turno): una corrida aislada que la tiene en vuelo
    la publica entera antes o después de esta copia, nunca en el medio."""
    estado, archivos = await motor.lote_de(ctx, lote_id)
    filas = indice(archivos)
    async with motor.cerrojo_turno(ctx):
        carpeta = Path(motor.carpeta_del_turno(ctx)) / f"lote-{lote_id}"
        carpeta.mkdir(parents=True, exist_ok=True)
        for viejo in carpeta.iterdir():      # la carpeta es de este pedido: nada de una corrida anterior queda adentro
            if viejo.is_file() or viejo.is_symlink():
                viejo.unlink()
        for fila, (_, _, ruta) in zip(filas, archivos):
            (carpeta / fila["archivo"]).write_bytes(Path(ruta).read_bytes())
        escribir_indice(carpeta, lote_id, estado, filas)
    return carpeta, filas
