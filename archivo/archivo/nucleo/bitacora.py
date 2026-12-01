r"""bitacora.py - la bitácora LOCAL de la ingesta viva (`<base>/ingesta/ingesta.sqlite`, la del servicio):
qué mensaje de qué lote de captura ya se ingirió, a dónde fue y con qué huella quedó en el store.

La escriben `ingesta_viva.py` (alta de lotes, cierre de cada mensaje) y `captura.py purgar` (marca de borrado de
`archivo@`). No reemplaza al registro del store (`_log\registro.sqlite`, la verdad de qué hay guardado): es el
estado propio del orquestador, para que dos corridas no repitan ni pierdan un mensaje, y el insumo del gate de
`purgar` (el SHA-256 que tiene que dar el archivo releído en el store).

    lotes(lote PK, casilla, tar, generado, n_eml, registrado)
    mensajes(lote, archivo PK compuesta, casilla, carpeta, sha256_crudo, bytes, message_id,
             estado 'pendiente'|'ingerido', destino, regla, clave, sha256_store, meta, ingerido, purgado)

`destino` (de `ingerir.py`, `por_mensaje`): guardado | duplicado | cuarentena | malware | no_deseado | eliminados |
borrador | error_parser. `regla` = la regla con nombre de la conciliación que lo explica (destino de descarte),
`meta` = completo | parcial | ausente | sin_message_id (con qué metadatos entró).
"""
import sqlite3
from pathlib import Path

DESCARTES_CON_REGLA = ("malware", "no_deseado", "eliminados", "borrador", "control_imap")

_ESQUEMA = (
    "CREATE TABLE IF NOT EXISTS lotes (lote TEXT PRIMARY KEY, casilla TEXT NOT NULL, tar TEXT NOT NULL, "
    "generado TEXT, n_eml INTEGER NOT NULL, registrado TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS mensajes (lote TEXT NOT NULL, archivo TEXT NOT NULL, casilla TEXT NOT NULL, "
    "carpeta TEXT, sha256_crudo TEXT, bytes INTEGER, message_id TEXT, estado TEXT NOT NULL, destino TEXT, "
    "regla TEXT, clave TEXT, sha256_store TEXT, meta TEXT, ingerido TEXT, purgado TEXT, "
    "PRIMARY KEY (lote, archivo))",
    "CREATE INDEX IF NOT EXISTS mensajes_estado ON mensajes (estado, lote)",
    "CREATE INDEX IF NOT EXISTS mensajes_sha ON mensajes (casilla, sha256_crudo)",
)


def abrir(ruta):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(ruta))
    con.row_factory = sqlite3.Row
    for sql in _ESQUEMA:
        con.execute(sql)
    con.commit()
    return con


def lote_registrado(con, lote):
    return con.execute("SELECT 1 FROM lotes WHERE lote = ?", (lote,)).fetchone() is not None


def registrar_lote(con, *, lote, casilla, tar, generado, mensajes_meta, ahora):
    """Alta de un lote de captura con TODOS sus mensajes en 'pendiente' (los de `bytes: null` -- el IMAP no
    devolvió el cuerpo -- quedan resueltos de entrada como error_parser: no hay nada que ingerir ni que purgar)."""
    con.execute("INSERT INTO lotes (lote, casilla, tar, generado, n_eml, registrado) VALUES (?,?,?,?,?,?)",
                (lote, casilla, str(tar), generado, len(mensajes_meta), ahora))
    for m in mensajes_meta:
        sin_bytes = m.get("bytes") is None
        con.execute(
            "INSERT INTO mensajes (lote, archivo, casilla, carpeta, sha256_crudo, bytes, message_id, estado, "
            "destino, regla, ingerido) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (lote, m["archivo"], casilla, m.get("carpeta"), m.get("sha256"), m.get("bytes"), m.get("message_id"),
             "ingerido" if sin_bytes else "pendiente", "error_parser" if sin_bytes else None,
             "error_parser" if sin_bytes else None, ahora if sin_bytes else None))
    con.commit()


def lotes_con_pendientes(con):
    """[{lote, casilla, tar, generado}] con al menos un mensaje pendiente, del más viejo al más nuevo."""
    filas = con.execute(
        "SELECT l.lote, l.casilla, l.tar, l.generado FROM lotes l WHERE EXISTS (SELECT 1 FROM mensajes m "
        "WHERE m.lote = l.lote AND m.estado = 'pendiente') ORDER BY l.generado, l.lote").fetchall()
    return [dict(f) for f in filas]


def pendientes(con, lote):
    return {f["archivo"] for f in con.execute(
        "SELECT archivo FROM mensajes WHERE lote = ? AND estado = 'pendiente'", (lote,))}


def pendientes_message_id(con, lote):
    """El `message_id` (tal como vino en mensajes.jsonl, None si no traía) de cada pendiente del lote."""
    return [f["message_id"] for f in con.execute(
        "SELECT message_id FROM mensajes WHERE lote = ? AND estado = 'pendiente'", (lote,))]


def cerrar_mensajes(con, filas, ahora):
    """`filas` = [{lote, archivo, destino, regla, clave, sha256_store, meta}] ya resueltos (nunca 'pendiente_meta':
    esos siguen pendientes). Idempotente: una segunda pasada con lo mismo no cambia nada."""
    for f in filas:
        con.execute(
            "UPDATE mensajes SET estado = 'ingerido', destino = ?, regla = ?, clave = ?, sha256_store = ?, meta = ?, "
            "ingerido = COALESCE(ingerido, ?) WHERE lote = ? AND archivo = ?",
            (f["destino"], f.get("regla"), f.get("clave"), f.get("sha256_store"), f.get("meta"), ahora,
             f["lote"], f["archivo"]))
    con.commit()


def conteos(con):
    out = {}
    for f in con.execute("SELECT estado, COUNT(*) n FROM mensajes GROUP BY estado"):
        out[f["estado"]] = f["n"]
    return out


def elegibles_purga(con, casilla, ingerido_antes_de):
    """Mensajes de `casilla` ya ingeridos antes de `ingerido_antes_de` (ISO UTC) y todavía no purgados: los
    candidatos de `captura.py purgar` (que igual relee cada uno en el store antes de borrar)."""
    return [dict(f) for f in con.execute(
        "SELECT * FROM mensajes WHERE casilla = ? AND estado = 'ingerido' AND purgado IS NULL "
        "AND ingerido IS NOT NULL AND ingerido <= ? AND destino IS NOT NULL AND destino != 'error_parser' "
        "ORDER BY lote, archivo", (casilla, ingerido_antes_de))]


def marcar_purgado(con, casilla, shas, ahora):
    for sha in shas:
        con.execute("UPDATE mensajes SET purgado = ? WHERE casilla = ? AND sha256_crudo = ? AND purgado IS NULL",
                    (ahora, casilla, sha))
    con.commit()
