"""El estado que sobrevive entre corridas: las candidatas, con la fecha en que se detectó cada una. El plazo se cuenta desde
ahí y no se reinicia porque el servicio o el servidor se reinicien.

Estados: detectada → aplicando → verificada → cerrada, con esperando (un intento falló y se volvió atrás), escalada
(hace falta una persona) y descartada (la reemplazó otra candidata, o la pieza dejó de correr). Reservados: evaluada,
ensayada, programada. Una pieza que esta corrida no pudo medir no cierra ni descarta nada.

El diario guarda la intención antes de cada efecto y su resultado después: tras un corte se sabe qué quedó a medias.
"""
import contextlib
import json
import os
import sqlite3

ABIERTOS = ("detectada", "esperando", "escalada")      # el observador las sigue; «aplicando» es del ejecutor
ORIGEN = "origen:"                  # la marca de una candidata cuyo origen cambió y cuyo plazo todavía no se reevaluó
_ESQUEMA = """
CREATE TABLE IF NOT EXISTS candidatas (
  id TEXT PRIMARY KEY, servidor TEXT NOT NULL, pieza TEXT NOT NULL, actual TEXT NOT NULL, propuesta TEXT NOT NULL,
  salto TEXT NOT NULL, estado TEXT NOT NULL, motivo TEXT NOT NULL DEFAULT '', detectada INTEGER NOT NULL,
  actualizada INTEGER NOT NULL, datos TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS corridas (ts INTEGER PRIMARY KEY, resumen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS diario (
  n INTEGER PRIMARY KEY AUTOINCREMENT, candidata TEXT NOT NULL, servidor TEXT NOT NULL, paso TEXT NOT NULL,
  datos TEXT NOT NULL, abierta INTEGER NOT NULL, resultado TEXT, detalle TEXT NOT NULL DEFAULT '', cerrada INTEGER);
CREATE TABLE IF NOT EXISTS estrenos (playbook TEXT PRIMARY KEY, ts INTEGER NOT NULL, candidata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ventanas (fecha TEXT PRIMARY KEY, servidor TEXT NOT NULL, aplicadas INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS incidentes (
  id TEXT PRIMARY KEY, clase TEXT NOT NULL, texto TEXT NOT NULL, abierto INTEGER NOT NULL, cerrado INTEGER,
  avisado INTEGER);
CREATE TABLE IF NOT EXISTS bloqueos (
  candidata TEXT PRIMARY KEY, compuerta TEXT NOT NULL, detalle TEXT NOT NULL, fechas TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS marcas (clave TEXT PRIMARY KEY, desde INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS intentos (
  n INTEGER PRIMARY KEY AUTOINCREMENT, candidata TEXT NOT NULL, servidor TEXT NOT NULL, datos TEXT NOT NULL,
  abierto INTEGER NOT NULL, resultado TEXT, cerrado INTEGER);
CREATE TABLE IF NOT EXISTS escaneos (huella TEXT PRIMARY KEY, ts INTEGER NOT NULL, resumen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sellos (
  servidor TEXT NOT NULL, clave TEXT NOT NULL, huella TEXT NOT NULL, pieza TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL,
  suspendido TEXT, PRIMARY KEY (servidor, clave));
"""
ESCANEO_S = 24 * 3600              # un escaneo de una huella vale un día: después se vuelve a mirar
# Columnas que se sumaron después: un estado de una versión anterior se completa al abrirlo, sin perder nada.
# `apertura` cuenta las veces que un incidente se abrió de nuevo: un aviso confirma exactamente la apertura que mandó.
_AGREGADAS = {"incidentes": (("tipo", "TEXT NOT NULL DEFAULT 'incidente'"), ("cierre_avisado", "INTEGER"),
                             ("apertura", "INTEGER NOT NULL DEFAULT 0"))}
_ATOMICAS = set()                  # las conexiones (por su id) que están dentro de `atomica`


def _tx(db):
    """La transacción de una escritura de este módulo: la suya (`with db`, corta) o, dentro de `atomica`, la de afuera."""
    return contextlib.nullcontext() if id(db) in _ATOMICAS else db


@contextlib.contextmanager
def atomica(db):
    """Una sola transacción, con el permiso de escritura tomado desde el principio (BEGIN IMMEDIATE): lo que se lee
    adentro no cambia hasta que termina, porque ningún otro proceso escribe en el medio (el que quiere escribir espera,
    como con cualquier escritura). Las funciones de este módulo que se llaman adentro se suman a ella. Así se valida que
    el ejecutor no se movió (`movimiento`) y se decide sobre el sello en una sola operación: el ejecutor deja su
    intención en el diario con una escritura, antes de cambiar nada."""
    db.execute("BEGIN IMMEDIATE")
    _ATOMICAS.add(id(db))
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        _ATOMICAS.discard(id(db))


def abrir(directorio):
    os.makedirs(directorio, exist_ok=True)
    db = sqlite3.connect(os.path.join(directorio, "vigia.sqlite3"), timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous = FULL")
    db.executescript(_ESQUEMA)
    for tabla, columnas in _AGREGADAS.items():
        hay = {f["name"] for f in db.execute(f"PRAGMA table_info({tabla})")}
        with _tx(db):
            for nombre, tipo in columnas:
                if nombre not in hay:
                    db.execute(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
                    if nombre == "cierre_avisado":
                        # Lo que ya estaba cerrado antes de esta versión no se anuncia ahora como cerrado.
                        db.execute("UPDATE incidentes SET cierre_avisado = cerrado WHERE cerrado IS NOT NULL")
    return db


def registrar(db, servidor, piezas, ahora):
    """Cruza las piezas medidas en un servidor con lo guardado. Devuelve {"nuevas", "cerradas", "descartadas"} (ids).
    `piezas` es None si el servidor no se pudo medir: en ese caso no cambia nada."""
    cambios = {"nuevas": [], "cerradas": [], "descartadas": []}
    if piezas is None:
        return cambios
    with _tx(db):
        # Varias imágenes pueden tener el mismo nombre de pieza (por ejemplo, una propia rehecha en un servicio y no en
        # otro): se mira cada una, y una que no se pudo medir deja todo como está.
        medidas, sin_medir = {}, {p["pieza"] for p in piezas if p["estado"] == "desconocido"}
        for p in piezas:
            if p["estado"] != "desconocido":
                medidas.setdefault(p["pieza"], []).append(p)
        vigentes = {p["candidata"]["id"]: p["candidata"] for p in piezas if p.get("candidata")}
        for c in vigentes.values():
            fila = db.execute("SELECT estado, actual FROM candidatas WHERE id = ?", (c["id"],)).fetchone()
            if fila is None:
                # Si reemplaza a otra candidata abierta de la misma pieza (salió una versión más), hereda su fecha: el
                # plazo cuenta desde que la pieza quedó atrasada, no desde la última publicación. Solo de una que parte
                # de la misma versión: si la pieza se actualizó, el atraso de antes terminó y el plazo empieza de nuevo.
                previa = db.execute("SELECT MIN(detectada) AS d FROM candidatas WHERE servidor = ? AND pieza = ? AND "
                                    "actual = ? AND estado IN (?,?,?)",
                                    (servidor, c["pieza"], c["actual"]) + ABIERTOS).fetchone()["d"]
                db.execute("INSERT INTO candidatas (id, servidor, pieza, actual, propuesta, salto, estado, detectada, "
                           "actualizada, datos) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (c["id"], servidor, c["pieza"], c["actual"], c["propuesta"], c["salto"], "detectada",
                            previa or ahora, ahora, json.dumps(c, sort_keys=True)))
                cambios["nuevas"].append(c["id"])
            elif fila["estado"] in ABIERTOS or fila["estado"] == "aplicando":
                if fila["estado"] in ABIERTOS and fila["actual"] != c["actual"]:
                    # La misma propuesta, desde otra versión (alguien la actualizó a mitad de camino): el atraso de antes
                    # terminó, y la fecha se recalcula como en una nueva.
                    previa = db.execute("SELECT MIN(detectada) AS d FROM candidatas WHERE servidor = ? AND pieza = ? AND "
                                        "actual = ? AND estado IN (?,?,?) AND id != ?",
                                        (servidor, c["pieza"], c["actual"]) + ABIERTOS + (c["id"],)).fetchone()["d"]
                    db.execute("UPDATE candidatas SET detectada = ? WHERE id = ?", (previa or ahora, c["id"]))
                    # Queda anotado, en la misma transacción, hasta que la corrida reevalúe su plazo: si el nuevo no
                    # venció, el incidente de plazo de antes se cierra (también si un corte llega en el medio).
                    db.execute("INSERT OR REPLACE INTO marcas (clave, desde) VALUES (?,?)", (ORIGEN + c["id"], ahora))
                db.execute("UPDATE candidatas SET actual = ?, actualizada = ?, datos = ? WHERE id = ?",
                           (c["actual"], ahora, json.dumps(c, sort_keys=True), c["id"]))
            else:
                # Una candidata que se había cerrado o descartado vuelve a aparecer (por ejemplo, una vuelta atrás, o
                # 16.16 → 16.17 → 16.16). Si otra de la misma pieza sigue abierta, hereda su fecha.
                previa = db.execute("SELECT MIN(detectada) AS d FROM candidatas WHERE servidor = ? AND pieza = ? AND "
                                    "actual = ? AND estado IN (?,?,?) AND id != ?",
                                    (servidor, c["pieza"], c["actual"]) + ABIERTOS + (c["id"],)).fetchone()["d"]
                db.execute("UPDATE candidatas SET estado = 'detectada', motivo = '', detectada = ?, actualizada = ?, "
                           "actual = ?, datos = ? WHERE id = ?",
                           (previa or ahora, ahora, c["actual"], json.dumps(c, sort_keys=True), c["id"]))
                cambios["nuevas"].append(c["id"])
        abiertas = db.execute("SELECT id, pieza, propuesta, datos FROM candidatas WHERE servidor = ? AND estado IN "
                              "(?,?,?)", (servidor,) + ABIERTOS).fetchall()
        corriendo = {p["pieza"] for p in piezas}
        for fila in abiertas:
            if fila["id"] in vigentes:
                continue
            lista = medidas.get(fila["pieza"])
            guardada = json.loads(fila["datos"] or "{}")
            if lista is None or fila["pieza"] in sin_medir:
                if fila["pieza"] in corriendo:
                    continue                                   # corre, pero hoy no se pudo medir: queda como está
                estado, motivo = "descartada", "la pieza ya no corre en el servidor"
            elif guardada.get("rearmada") and all(guardada.get("indice") in m.get("huellas", ()) for m in lista):
                # La misma versión, rearmada: lo que la cierra es la huella nueva, no el nombre de la versión.
                estado, motivo = "cerrada", "la pieza corre la versión rearmada"
            elif guardada.get("rearmada") and any(m.get("retiene") for m in lista):
                continue                                   # hoy no se pudo comprobar si sigue: queda como está
            elif guardada.get("rearmada") and not any(m.get("candidata") for m in lista):
                estado, motivo = "descartada", "la versión rearmada ya no se propone"
            elif all(m["estado"] == "fuera de rama" for m in lista):
                estado, motivo = "descartada", "la pieza corre fuera de su rama declarada"
            elif any(m.get("candidata") for m in lista):
                otra = next(m for m in lista if m.get("candidata"))
                estado, motivo = "descartada", f"la reemplazó {otra['candidata']['propuesta']}"
            elif all(m["actual"] == fila["propuesta"] or m["estado"] == "al día" for m in lista):
                estado, motivo = "cerrada", f"la pieza corre {lista[0]['actual']}"
            elif all(m.get("base") == fila["propuesta"] or m.get("base_al_dia") for m in lista):
                estado, motivo = "cerrada", f"la pieza corre sobre su base al día ({lista[0].get('base')})"
            else:
                continue
            db.execute("UPDATE candidatas SET estado = ?, motivo = ?, actualizada = ? WHERE id = ?",
                       (estado, motivo, ahora, fila["id"]))
            cambios["cerradas" if estado == "cerrada" else "descartadas"].append(fila["id"])
    return cambios


def detectada(db, identificador):
    fila = db.execute("SELECT detectada FROM candidatas WHERE id = ?", (identificador,)).fetchone()
    return fila["detectada"] if fila else None


def abiertas(db):
    return [dict(f, datos=json.loads(f["datos"])) for f in
            db.execute("SELECT * FROM candidatas WHERE estado IN (?,?,?) ORDER BY servidor, pieza", ABIERTOS)]


def candidata(db, identificador):
    f = db.execute("SELECT * FROM candidatas WHERE id = ?", (identificador,)).fetchone()
    return dict(f, datos=json.loads(f["datos"])) if f else None


def pasar(db, identificador, estado, motivo, ahora):
    with _tx(db):
        db.execute("UPDATE candidatas SET estado = ?, motivo = ?, actualizada = ? WHERE id = ?",
                   (estado, motivo, ahora, identificador))


def intencion(db, candidata_id, servidor, paso, datos, ahora):
    """Deja escrito lo que se va a hacer ANTES de hacerlo. Devuelve el número de la entrada."""
    with _tx(db):
        return db.execute("INSERT INTO diario (candidata, servidor, paso, datos, abierta) VALUES (?,?,?,?,?)",
                          (candidata_id, servidor, paso, json.dumps(datos, sort_keys=True), ahora)).lastrowid


def resultado(db, n, valor, detalle, ahora):
    with _tx(db):
        db.execute("UPDATE diario SET resultado = ?, detalle = ?, cerrada = ? WHERE n = ? AND resultado IS NULL",
                   (valor, detalle, ahora, n))


def a_medias(db):
    """Intenciones sin resultado: lo que un corte dejó sin saber si se hizo."""
    return [dict(f, datos=json.loads(f["datos"])) for f in
            db.execute("SELECT * FROM diario WHERE resultado IS NULL ORDER BY n")]


def diario(db, desde=0):
    return [dict(f, datos=json.loads(f["datos"])) for f in db.execute("SELECT * FROM diario WHERE n > ? ORDER BY n", (desde,))]


def estrenado(db, playbook):
    return db.execute("SELECT 1 FROM estrenos WHERE playbook = ?", (playbook,)).fetchone() is not None


def estrenar(db, playbook, candidata_id, ahora):
    with _tx(db):
        db.execute("INSERT OR IGNORE INTO estrenos (playbook, ts, candidata) VALUES (?,?,?)", (playbook, ahora, candidata_id))


def ventana(db, fecha):
    f = db.execute("SELECT servidor, aplicadas FROM ventanas WHERE fecha = ?", (fecha,)).fetchone()
    return dict(f) if f else None


def ultima_ventana(db, servidor):
    f = db.execute("SELECT MAX(fecha) AS fecha FROM ventanas WHERE servidor = ?", (servidor,)).fetchone()
    return f["fecha"] or ""


def tomar_ventana(db, fecha, servidor):
    with _tx(db):
        db.execute("INSERT OR IGNORE INTO ventanas (fecha, servidor) VALUES (?,?)", (fecha, servidor))


def contar_aplicada(db, fecha):
    with _tx(db):
        db.execute("UPDATE ventanas SET aplicadas = aplicadas + 1 WHERE fecha = ?", (fecha,))


def incidente(db, identificador, clase, texto, ahora):
    """Abre un incidente, una sola vez por identificador mientras siga abierto."""
    with _tx(db):
        f = _preservar_cierre(db, identificador, ahora)
        if f is None:
            db.execute("INSERT INTO incidentes (id, clase, texto, abierto) VALUES (?,?,?,?)", (identificador, clase, texto, ahora))
        elif f["cerrado"] is not None:
            db.execute("UPDATE incidentes SET clase = ?, texto = ?, abierto = ?, cerrado = NULL, avisado = NULL, "
                       "cierre_avisado = NULL, apertura = apertura + 1 WHERE id = ?",
                       (clase, texto, ahora, identificador))


def cerrar_incidente(db, identificador, ahora):
    with _tx(db):
        db.execute("UPDATE incidentes SET cerrado = ? WHERE id = ? AND cerrado IS NULL", (ahora, identificador))


def incidentes(db):
    return [dict(f) for f in db.execute(
        "SELECT * FROM incidentes WHERE cerrado IS NULL AND tipo = 'incidente' ORDER BY abierto")]


def abierto(db, identificador):
    return db.execute("SELECT 1 FROM incidentes WHERE id = ? AND cerrado IS NULL AND tipo = 'incidente'",
                      (identificador,)).fetchone() is not None


def cerrar_por_prefijo(db, prefijo, ahora, salvo=()):
    """Cierra los incidentes abiertos cuyo identificador empieza así, salvo los nombrados."""
    for f in db.execute("SELECT id FROM incidentes WHERE cerrado IS NULL AND tipo = 'incidente' AND id LIKE ?",
                        (prefijo.replace("%", "") + "%",)).fetchall():
        if f["id"] not in salvo:
            cerrar_incidente(db, f["id"], ahora)


def noticia(db, identificador, clase, texto, ahora):
    """Un aviso de una sola vez, sin incidente abierto (por ejemplo, una aplicación por urgencia): nada que cerrar."""
    with _tx(db):
        db.execute("INSERT OR IGNORE INTO incidentes (id, clase, texto, abierto, cerrado, tipo) VALUES (?,?,?,?,?,?)",
                   (identificador, clase, texto, ahora, ahora, "noticia"))


def por_avisar(db, ahora, cada_s=86400):
    """Los incidentes abiertos sin aviso, o avisados hace más de un día (un aviso por incidente y un recordatorio
    diario), y las noticias que todavía no salieron."""
    filas = [dict(f) for f in db.execute(
        "SELECT * FROM incidentes WHERE (tipo = 'incidente' AND cerrado IS NULL AND (avisado IS NULL OR avisado <= ?)) "
        "OR (tipo = 'noticia' AND avisado IS NULL) ORDER BY abierto", (ahora - cada_s,))]
    return filas


def avisado(db, identificador, ahora, cierre=False, *, apertura, enviado=None):
    """Anota que el aviso (o el de su cierre) salió. Se llama recién cuando el canal lo aceptó: si no, se reintenta.
    Confirma solo la apertura que se mandó: si mientras salía otro proceso cerró y volvió a abrir el incidente, la
    apertura nueva conserva su aviso pendiente.

    Y el cierre de la que salió se conserva: si era su primer aviso (`enviado`, la fila que se mandó, sin aviso previo),
    al reabrirla no se sabía que había salido y su cierre no quedó guardado. Sale ahora, como noticia aparte. Si era un
    recordatorio, su cierre ya lo guardó quien la reabrió."""
    with _tx(db):
        n = db.execute(f"UPDATE incidentes SET {'cierre_avisado' if cierre else 'avisado'} = ? WHERE id = ? AND "
                       "apertura = ?", (ahora, identificador, apertura)).rowcount
        if (n == 0 and not cierre and enviado is not None and enviado.get("tipo") == "incidente"
                and enviado.get("avisado") is None):
            db.execute("INSERT OR IGNORE INTO incidentes (id, clase, texto, abierto, cerrado, tipo) VALUES (?,?,?,?,?,?)",
                       (f"{identificador}-resuelto-a{apertura}", f"resuelto: {enviado['clase']}",
                        f"Se resolvió mientras salía su aviso: {enviado['texto']}", ahora, ahora, "noticia"))


def por_avisar_cierre(db, ahora):
    """Los incidentes que se avisaron y ya se cerraron: su cierre se avisa una vez."""
    filas = [dict(f) for f in db.execute(
        "SELECT * FROM incidentes WHERE tipo = 'incidente' AND cerrado IS NOT NULL AND avisado IS NOT NULL "
        "AND cierre_avisado IS NULL ORDER BY cerrado")]
    return filas


def bloqueo(db, candidata_id, compuerta, detalle, fecha):
    """Anota que una candidata frenó en una compuerta que solo destraba una persona. Devuelve en cuántas fechas
    distintas frenó seguido en esa misma compuerta."""
    with _tx(db):
        f = db.execute("SELECT compuerta, fechas FROM bloqueos WHERE candidata = ?", (candidata_id,)).fetchone()
        fechas = json.loads(f["fechas"]) if f and f["compuerta"] == compuerta else []
        if fecha not in fechas:
            fechas = (fechas + [fecha])[-10:]
        db.execute("INSERT OR REPLACE INTO bloqueos (candidata, compuerta, detalle, fechas) VALUES (?,?,?,?)",
                   (candidata_id, compuerta, detalle, json.dumps(fechas)))
    return len(fechas)


def desbloquear(db, candidata_id):
    with _tx(db):
        db.execute("DELETE FROM bloqueos WHERE candidata = ?", (candidata_id,))


def abrir_intento(db, candidata_id, servidor, datos, ahora):
    """El intento entero sobre una candidata, antes de su primer paso: si un corte cae ENTRE dos pasos (todos los del
    diario ya cerrados), el intento sigue abierto y la pasada siguiente lo encuentra."""
    with _tx(db):
        return db.execute("INSERT INTO intentos (candidata, servidor, datos, abierto) VALUES (?,?,?,?)",
                          (candidata_id, servidor, json.dumps(datos, sort_keys=True), ahora)).lastrowid


def cerrar_intento(db, n, valor, ahora):
    with _tx(db):
        db.execute("UPDATE intentos SET resultado = ?, cerrado = ? WHERE n = ? AND resultado IS NULL", (valor, ahora, n))


def intentos_abiertos(db):
    return [dict(f, datos=json.loads(f["datos"])) for f in db.execute("SELECT * FROM intentos WHERE resultado IS NULL "
                                                                       "ORDER BY n")]


def _preservar_cierre(db, identificador, ahora):
    """Antes de reabrir un incidente: si su cierre todavía no se pudo avisar, sale igual, como noticia aparte. Devuelve la
    fila (o None). Va dentro de la transacción de quien reabre."""
    f = db.execute("SELECT * FROM incidentes WHERE id = ?", (identificador,)).fetchone()
    if f is not None and f["cerrado"] is not None and f["avisado"] is not None and f["cierre_avisado"] is None:
        db.execute("INSERT OR IGNORE INTO incidentes (id, clase, texto, abierto, cerrado, tipo) VALUES (?,?,?,?,?,?)",
                   (f"{identificador}-resuelto-{f['cerrado']}", f"resuelto: {f['clase']}",
                    f"Se había resuelto (hora {f['cerrado']}): {f['texto']}", ahora, ahora, "noticia"))
    return f


def contar_una_vez(db, fecha, intento, ahora):
    """Cuenta una aplicación en el tope de su ventana una sola vez por intento, aunque un corte haga repetir el cierre."""
    with _tx(db):
        nueva = db.execute("INSERT OR IGNORE INTO marcas (clave, desde) VALUES (?,?)",
                           (f"contada:{intento}", ahora)).rowcount
        if nueva:
            db.execute("UPDATE ventanas SET aplicadas = aplicadas + 1 WHERE fecha = ?", (fecha,))


def marcar(db, clave, valor):
    with _tx(db):
        db.execute("INSERT OR REPLACE INTO marcas (clave, desde) VALUES (?,?)", (clave, valor))


def marca(db, clave):
    """El valor de una marca, o None si no está."""
    f = db.execute("SELECT desde FROM marcas WHERE clave = ?", (clave,)).fetchone()
    return f["desde"] if f else None


def quitar_marca(db, clave):
    with _tx(db):
        db.execute("DELETE FROM marcas WHERE clave = ?", (clave,))


def marcas_con(db, prefijo):
    return {f["clave"][len(prefijo):]: f["desde"] for f in
            db.execute("SELECT clave, desde FROM marcas WHERE clave LIKE ?", (prefijo.replace("%", "") + "%",))}


def escalar(db, candidata_id, servidor, incidente, clase, texto, ahora, sellos=()):
    """En una sola transacción: la candidata espera a una persona, el incidente se abre y el servidor queda bloqueado.
    Un corte no puede dejar una cosa sin la otra. El sello de los servicios que tocó (`sellos`: [(clave, pieza)]) queda
    suspendido hasta que se resuelva: lo que corre ahí lo cambió el vigía, y lo deja como lo deje una persona."""
    with _tx(db):
        for clave, pieza in sellos:
            db.execute("INSERT OR IGNORE INTO sellos (servidor, clave, huella, pieza, ts, suspendido) VALUES "
                       "(?,?,'',?,?,?)", (servidor, clave, pieza, ahora, incidente))
            db.execute("UPDATE sellos SET suspendido = ? WHERE servidor = ? AND clave = ?", (incidente, servidor, clave))
        db.execute("UPDATE candidatas SET estado = 'escalada', motivo = ?, actualizada = ? WHERE id = ?",
                   (clase, ahora, candidata_id))
        f = _preservar_cierre(db, incidente, ahora)
        if f is None:
            db.execute("INSERT INTO incidentes (id, clase, texto, abierto) VALUES (?,?,?,?)", (incidente, clase, texto, ahora))
        elif f["cerrado"] is not None:
            db.execute("UPDATE incidentes SET clase = ?, texto = ?, abierto = ?, cerrado = NULL, avisado = NULL, "
                       "cierre_avisado = NULL, apertura = apertura + 1 WHERE id = ?", (clase, texto, ahora, incidente))
        db.execute("INSERT OR IGNORE INTO marcas (clave, desde) VALUES (?,?)", (f"bloqueo:{servidor}:{incidente}", ahora))


def resolver(db, incidente, candidata_id, ahora):
    """Una persona dice que está resuelto, en una sola transacción: se cierra el incidente, se levanta su bloqueo y la
    candidata escalada vuelve a la vista. Se puede repetir: completa una resolución que un corte dejó a medias. False si
    no había nada que resolver."""
    with _tx(db):
        abierto = db.execute("SELECT 1 FROM incidentes WHERE id = ? AND cerrado IS NULL AND tipo = 'incidente'",
                             (incidente,)).fetchone() is not None
        claves = [f["clave"] for f in db.execute("SELECT clave FROM marcas WHERE clave LIKE 'bloqueo:%'").fetchall()
                  if f["clave"].split(":", 2)[2] == incidente]
        if not abierto and not claves:
            return False
        db.execute("UPDATE incidentes SET cerrado = ? WHERE id = ? AND cerrado IS NULL", (ahora, incidente))
        for c in claves:
            db.execute("DELETE FROM marcas WHERE clave = ?", (c,))
        db.execute("UPDATE candidatas SET estado = 'detectada', motivo = 'resuelto por una persona', actualizada = ? "
                   "WHERE id = ? AND estado = 'escalada'", (ahora, candidata_id))
    return True


def bloquear(db, servidor, incidente, ahora):
    """En ese servidor no se aplica nada más hasta que el incidente se resuelva: sobrevive entre pasadas."""
    with _tx(db):
        db.execute("INSERT OR IGNORE INTO marcas (clave, desde) VALUES (?,?)", (f"bloqueo:{servidor}:{incidente}", ahora))


def desbloquear_incidente(db, incidente):
    with _tx(db):
        for f in db.execute("SELECT clave FROM marcas WHERE clave LIKE 'bloqueo:%'").fetchall():
            if f["clave"].split(":", 2)[2] == incidente:
                db.execute("DELETE FROM marcas WHERE clave = ?", (f["clave"],))


def bloqueados(db):
    return {f["clave"].split(":", 2)[1] for f in db.execute("SELECT clave FROM marcas WHERE clave LIKE 'bloqueo:%'")}


def desde_conjunto(db, prefijo, claves, ahora):
    """Como `desde`, para un conjunto: anota cada clave presente, borra las que ya no están y devuelve la más vieja (o
    None si no queda ninguna)."""
    with _tx(db):
        for f in db.execute("SELECT clave FROM marcas WHERE clave LIKE ?", (prefijo + "%",)).fetchall():
            if f["clave"][len(prefijo):] not in claves:
                db.execute("DELETE FROM marcas WHERE clave = ?", (f["clave"],))
        for c in claves:
            db.execute("INSERT OR IGNORE INTO marcas (clave, desde) VALUES (?,?)", (prefijo + c, ahora))
        f = db.execute("SELECT MIN(desde) AS d FROM marcas WHERE clave LIKE ?", (prefijo + "%",)).fetchone()
    return f["d"]


def desde(db, clave, activa, ahora):
    """Desde cuándo sigue pasando algo (por ejemplo, un servidor que no se puede medir). Con `activa` falso se borra y
    devuelve None. Sirve para avisar solo lo que dura, no lo que se arregla solo."""
    with _tx(db):
        if not activa:
            db.execute("DELETE FROM marcas WHERE clave = ?", (clave,))
            return None
        db.execute("INSERT OR IGNORE INTO marcas (clave, desde) VALUES (?,?)", (clave, ahora))
        return db.execute("SELECT desde FROM marcas WHERE clave = ?", (clave,)).fetchone()["desde"]


def escaneo(db, huella, ahora):
    """El escaneo guardado de una imagen fijada por huella, si tiene menos de un día; si no, None."""
    f = db.execute("SELECT ts, resumen FROM escaneos WHERE huella = ?", (huella,)).fetchone()
    if f is None or not 0 <= ahora - f["ts"] < ESCANEO_S:
        return None
    return json.loads(f["resumen"])


def guardar_escaneo(db, huella, resumen, ahora):
    """Guarda un escaneo que dio resultado (uno desconocido no se guarda: se vuelve a intentar) y borra los vencidos."""
    with _tx(db):
        db.execute("DELETE FROM escaneos WHERE ts <= ?", (ahora - ESCANEO_S,))
        db.execute("INSERT OR REPLACE INTO escaneos (huella, ts, resumen) VALUES (?,?,?)",
                   (huella, ahora, json.dumps(resumen, sort_keys=True)))


def anotar_corrida(db, ahora, resumen):
    with _tx(db):
        db.execute("INSERT OR REPLACE INTO corridas (ts, resumen) VALUES (?, ?)", (ahora, json.dumps(resumen, sort_keys=True)))


def ultima_corrida(db):
    fila = db.execute("SELECT ts, resumen FROM corridas ORDER BY ts DESC LIMIT 1").fetchone()
    return (fila["ts"], json.loads(fila["resumen"])) if fila else (None, None)


# --- 0.6.0, etapa 3: el sello (CONTRATO §10). ---
def sellos(db, servidor):
    """{clave: fila} de lo sellado en un servidor (los repositorios van con servidor vacío)."""
    return {f["clave"]: dict(f) for f in db.execute("SELECT * FROM sellos WHERE servidor = ?", (servidor,))}


def todos_los_sellos(db):
    return [dict(f) for f in db.execute("SELECT * FROM sellos ORDER BY servidor, clave")]


def sellar(db, servidor, clave, huella, pieza, ahora, solo_si_nuevo=False):
    """Deja `huella` como lo sellado de esa clave y levanta su suspensión. Con `solo_si_nuevo`, solo si no había nada:
    devuelve True si lo selló (dos pasadas a la vez no anuncian dos veces el mismo sello nuevo)."""
    with _tx(db):
        if solo_si_nuevo:
            return db.execute("INSERT OR IGNORE INTO sellos (servidor, clave, huella, pieza, ts) VALUES (?,?,?,?,?)",
                              (servidor, clave, huella, pieza, ahora)).rowcount == 1
        db.execute("INSERT OR REPLACE INTO sellos (servidor, clave, huella, pieza, ts, suspendido) VALUES (?,?,?,?,?,NULL)",
                   (servidor, clave, huella, pieza, ahora))
        return True


def olvidar_sello(db, servidor, clave):
    with _tx(db):
        db.execute("DELETE FROM sellos WHERE servidor = ? AND clave = ?", (servidor, clave))


def en_curso(db, servidor):
    """¿El ejecutor tiene algo abierto en ese servidor (un intento o un paso del diario)? Lo que corre ahí puede estar
    cambiando por obra del vigía: el sello no se mira."""
    return any(movimiento(db, servidor)[2:])


def movimiento(db, servidor):
    """(último paso del diario, último intento, pasos abiertos, intentos abiertos) de un servidor: si cambia mientras se
    lo mide, el ejecutor se movió en el medio."""
    d = db.execute("SELECT MAX(n) AS n, SUM(resultado IS NULL) AS abiertos FROM diario WHERE servidor = ?",
                   (servidor,)).fetchone()
    i = db.execute("SELECT MAX(n) AS n, SUM(resultado IS NULL) AS abiertos FROM intentos WHERE servidor = ?",
                   (servidor,)).fetchone()
    return (d["n"] or 0, i["n"] or 0, d["abiertos"] or 0, i["abiertos"] or 0)


def ultimo_intento(db, candidata_id):
    f = db.execute("SELECT * FROM intentos WHERE candidata = ? ORDER BY n DESC LIMIT 1", (candidata_id,)).fetchone()
    return dict(f, datos=json.loads(f["datos"])) if f else None
