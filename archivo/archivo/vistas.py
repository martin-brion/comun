r"""vistas.py - shards del indice (`_indice/colectivo`, `_indice/reservado`) y vistas
personales (`_vistas/<SAM>`) del archivo de correo (modelo de acceso: `nucleo/modelo.py`): SQLite FTS5 por
año, deterministas, construidos SIEMPRE en local (`--salida`) y copiados a la raíz del archivo recién
con `--publicar` -- nunca se escribe directo en el servidor de archivos.

Entrada (contratos en CONTRATO.md, sección 5):
    `indice_filas.jsonl` (`ingerir.py`, staging local) + `buckets.json` (`ingerir.py`) +
    `padron_correo.json` (lo arma la instalación; se lee con `nucleo/modelo.py`, `cargar_padron`).

CORRECCIÓN al contrato de los índices: la tabla `mensajes` documentada no tiene columna `cuerpo`, pero la tabla
virtual `texto USING fts5(asunto, cuerpo, de, para, content='mensajes', ...)` la necesita como "content table"
externa -- sin ella, `INSERT INTO texto(texto) VALUES('rebuild')` revienta con "no such column: T.cuerpo" (probado:
sqlite 3.49). Esa misma prueba mostró que FTS5 matchea las columnas del content table por NOMBRE, no por posición
(un content table con las columnas en cualquier orden, con `cuerpo` en cualquier lugar, funciona igual) -- por eso
`SCHEMA_MENSAJES` de abajo la agrega sin tener que reordenar el resto.

Qué hace (el modelo de acceso -- acá, `nucleo/modelo.py` -- decide quién lee qué; este módulo solo lo traduce a
archivos):
  - `_indice/colectivo/` y `_indice/reservado/`: el maestro partido por área, un `.sqlite` por
    año con TODAS las filas de esa área (no se duplica por persona).
  - `_vistas/<SAM>/`: para un operativo, las filas de todo bucket donde es miembro REAL
    (`nucleo/modelo.py`, `miembros_grupo(id, sombra=False, ...)` -- ver nota en `miembros_reales_bucket`);
    para un mando medio, solo las `reservado` de su cadena (lo colectivo ya lo lee en el
    índice compartido). La dirección no tiene vista.
  - `--sombra` (piloto en sombra): NO cambia el contenido de ninguna
    vista ni shard (eso lo fija el organigrama real, piloto o no) -- solo decide CUÁLES
    vistas se materializan (solo las de identidades con doble en `padron["dobles"]`) y a qué
    cuenta le corresponde la ACE de cada una (el doble, en vez de la cuenta de la persona); eso queda
    escrito en `vistas.json` para que lo consuma `acl.py`.
  - `cobertura.json`: por vista (`_vistas/<SAM>/cobertura.json`, ACL de la persona) y global
    (`_indice/cobertura.json`, ACL de la dirección) -- desde/hasta, casillas-fuente, lotes. También
    va embebida dentro de cada `current.json` (misma función, un solo cálculo).
  - `--publicar <raíz>`: copia los `.sqlite` de versión NUEVA (nunca reescribe uno publicado:
    ver `publicar_scope`) y recién AL FINAL reescribe `current.json`. Rehúsa si `<raíz>` no
    la acepta el proveedor de `almacen` salvo `--permitir-no-unc` (para pruebas contra un temp
    local -- nunca se escribe en el servidor real desde esta herramienta sin que alguien lo pida a
    propósito). Sobre una carpeta que YA tiene `current.json` rehúsa salvo `--reemplazar`: una
    publicación completa arma los shards SOLO con las filas de este `indice_filas.jsonl`, así que
    borraría del índice todo lo publicado antes (otro lote, la captura viva).
  - `--incremental --publicar <raíz> [--actualizadas indice_actualizadas.jsonl]` (`publicar_incremental`):
    lo de todos los días. Por cada carpeta tocada (`_indice/<area>`, `_vistas/<SAM>`) y año tocado:
    copia a local el shard PUBLICADO, le aplica las filas nuevas y las actualizadas (fuente nueva,
    otro bucket u otra área: se borra de donde ya no corresponde), reconstruye su FTS y lo publica
    como versión nueva; los años no tocados siguen apuntando a su archivo de siempre y
    `current.json` se reescribe al final. La cobertura se FUNDE con la anterior. Lo publicado por el
    backfill sigue siendo válido: es la base sobre la que se suma. Se guardan las últimas
    `RETENER_VERSIONES` versiones de cada año (las más viejas, ya sin `current.json` que las
    nombre, se borran: si no, un shard por día acumularía decenas de GB por año).
    `--cuerpos indice_cuerpos.jsonl` (de `reemplazar.py`; sin `--filas` ni `--buckets`): solo cambia la
    columna `cuerpo` de filas ya publicadas, en su `_indice/<area>` y en cada vista donde se ven.

Uso:
    python -m archivo vistas --filas indice_filas.jsonl --buckets buckets.json --padron padron_correo.json \
        --salida <carpeta LOCAL de trabajo> [--sombra] [--publicar <raiz del archivo>]
    python -m archivo vistas --filas indice_filas.jsonl --buckets buckets.json --padron padron_correo.json \
        --salida <carpeta LOCAL> [--sombra] --incremental --publicar <raiz> [--actualizadas <jsonl>]
    python -m archivo vistas --padron padron_correo.json --salida <carpeta LOCAL> --incremental \
        --publicar <raiz> --cuerpos indice_cuerpos.jsonl
"""
import argparse
import collections
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote

from . import config, textos
from .nucleo import lock_store, modelo, store_fs

HERE = Path(__file__).resolve().parent

PREFIJO_GRUPO = config.valor("directorio.prefijo_grupo")
AREAS = ("colectivo", "reservado")

# CONTRATO §5.6: "adjuntos solo por nombre y tipo (sin bytes)" -- se descarta "bytes" aunque
# indice_filas.jsonl lo traiga (ahí sirve para otra cosa: reporte/depuración de la ingesta).
_ADJUNTOS_CAMPOS = ("nombre", "tipo")


# ------------------------------------------------------------------------------------------
# Lectura de insumos (I/O minima; los formatos ya estan congelados por ingerir.py/padron.py)
# ------------------------------------------------------------------------------------------

def leer_filas(ruta):
    """`indice_filas.jsonl`: una fila JSON por línea (staging local de `ingerir.py`)."""
    filas = []
    with open(ruta, encoding="utf-8") as fh:
        for linea in fh:
            linea = linea.strip()
            if linea:
                filas.append(json.loads(linea))
    return filas


def leer_buckets(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


# ------------------------------------------------------------------------------------------
# Membresia real por bucket -- SIEMPRE sombra=False (el modelo de acceso: "miembro real")
# ------------------------------------------------------------------------------------------

def identidades_no_socio(identidades, padron):
    """Los ids de un bucket que tienen grupo propio (excluye socios), pelados del prefijo
    de grupo (`directorio.prefijo_grupo`) -- reusa `modelo.grupos_de_bucket` (NUNCA se recalcula esa regla acá) y
    deshace el nombre de grupo para poder llamar `miembros_grupo` con el id."""
    return [g[len(PREFIJO_GRUPO):] for g in modelo.grupos_de_bucket(identidades, padron)]


def miembros_reales_bucket(identidades, padron):
    """Quién lee este bucket por SU PROPIO grupo (además de la dirección por la raíz, y de los mandos
    medios por la ACE de área si es colectivo -- ninguna de esas dos pasa por acá): la unión
    de `cadena(id)` de cada id no-socio del bucket. SIEMPRE `sombra=False`: el `--sombra` de
    este script decide QUÉ VISTAS SE MATERIALIZAN (`identidades_con_vista`), nunca qué
    contenido tiene cada una -- eso lo fija el organigrama real, haya piloto o no."""
    miembros = set()
    for id_ in identidades_no_socio(identidades, padron):
        miembros.update(modelo.miembros_grupo(id_, False, padron))
    return miembros


def miembros_reales_por_bucket(buckets, padron):
    return {b["bucket"]: miembros_reales_bucket(b["identidades"], padron) for b in buckets}


# ------------------------------------------------------------------------------------------
# Shards del indice por area+anio (el modelo de acceso: "el maestro partido por área")
# ------------------------------------------------------------------------------------------

# Un mail sin fecha legible (Date ausente o roto: 2 de 4.049 en el lote UY) va al shard "0": consulta.py compara
# las claves como texto, asi que queda fuera de una busqueda con `desde` y dentro de una sin fecha.
ANIO_SIN_FECHA = 0


def _anio(f):
    return f["anio"] if f.get("anio") is not None else ANIO_SIN_FECHA


def shards_area(filas, area):
    """{anio: [filas...]} de un área (colectivo|reservado), sin ordenar -- el orden
    determinista para el `.sqlite` lo impone `construir_sqlite`, no esta función."""
    por_anio = {}
    for f in filas:
        if f["area"] != area:
            continue
        por_anio.setdefault(_anio(f), []).append(f)
    return por_anio


# ------------------------------------------------------------------------------------------
# Vistas personales (el modelo de acceso/§7)
# ------------------------------------------------------------------------------------------

def rol_de(sam, padron):
    """El rol de dirección | el de mando medio | el operativo (`directorio.roles.*`), con la API PUBLICA de
    modelo.py nada más: `identidades_con_rol` acepta cualquier valor de `_rol` (no solo los de dirección y mando
    medio), así que el operativo funciona igual de bien -- no hace falta tocar el índice privado `_personas` para
    enumerar gente por rol."""
    if sam in modelo.identidades_con_rol(modelo.ROL_DIRECCION, padron):
        return modelo.ROL_DIRECCION
    if sam in modelo.identidades_con_rol(modelo.ROL_MANDO_MEDIO, padron):
        return modelo.ROL_MANDO_MEDIO
    return modelo.ROL_OPERATIVO


def identidades_con_vista(padron, sombra):
    """SAM que reciben vista personal: todo no-socio (la dirección no tiene vista); en `--sombra` (piloto) solo quienes tienen doble en `padron["dobles"]` -- el resto
    se omite (no se materializa una vista sin cuenta a la que darle ACL)."""
    candidatos = (modelo.identidades_con_rol(modelo.ROL_MANDO_MEDIO, padron)
                  + modelo.identidades_con_rol(modelo.ROL_OPERATIVO, padron))
    if not sombra:
        # En producción la vista la lee la cuenta de la persona (`directorio.plantilla_cuenta_vista`): una persona
        # dada de baja, alguien sin cuenta en el directorio todavía o una cuenta deshabilitada no tiene quién la lea.
        personas = {p["sam"]: p for p in padron.get("personas", [])}
        return sorted(s for s in candidatos
                      if personas.get(s, {}).get("activo", True) and personas.get(s, {}).get("cuenta_ad", True))
    dobles = padron.get("dobles", {})
    return sorted(s for s in candidatos if s in dobles)


def filas_para_vista(sam, rol, filas, miembros_por_bucket):
    """Filas visibles para `sam` (el modelo de acceso): un operativo ve TODO bucket del que es
    miembro real, en las dos áreas (no puede abrir `_indice/colectivo`: NTFS se lo niega); un
    mando medio ve SOLO lo `reservado` de su cadena (lo colectivo ya lo lee en el índice
    compartido con los mandos medios, no hace falta duplicarlo en su vista)."""
    resultado = []
    for f in filas:
        if sam not in miembros_por_bucket.get(f["bucket"], ()):
            continue
        if rol == modelo.ROL_MANDO_MEDIO and f["area"] != "reservado":
            continue
        resultado.append(f)
    return resultado


def cuenta_acl_vista(sam, padron, sombra):
    """A qué cuenta le corresponde la ACE de `_vistas/<sam>` (el modelo de acceso):
    el doble en sombra, la cuenta de la persona (`directorio.plantilla_cuenta_vista`) en
    producción. `None` si en sombra `sam` no tiene doble -- ese caso ya está filtrado antes por
    `identidades_con_vista` (esta función no decide SI se genera la vista, solo a quién se le
    da acceso una vez que sabemos que sí)."""
    if sombra:
        return padron.get("dobles", {}).get(sam)
    return config.valor("directorio.plantilla_cuenta_vista").format(sam=sam)


# ------------------------------------------------------------------------------------------
# Cobertura (el modelo de acceso: "toda respuesta cita el borde del corpus")
# ------------------------------------------------------------------------------------------

def calcular_cobertura(filas):
    """desde/hasta (fecha_utc min/max) + casillas-fuente + lotes, leídos de `fuentes[].casilla`
    y `fuentes[].lote` de cada fila."""
    fechas = sorted(f["fecha_utc"] for f in filas if f.get("fecha_utc"))
    casillas, lotes = set(), set()
    for f in filas:
        for fu in f.get("fuentes") or ():
            if fu.get("casilla"):
                casillas.add(fu["casilla"])
            if fu.get("lote"):
                lotes.add(fu["lote"])
    return {
        "desde": fechas[0] if fechas else None,
        "hasta": fechas[-1] if fechas else None,
        "casillas_fuente": sorted(casillas),
        "lotes": sorted(lotes),
    }


# ------------------------------------------------------------------------------------------
# Construccion del .sqlite -- esquema del CONTRATO + la correccion `cuerpo` (ver docstring)
# ------------------------------------------------------------------------------------------

SCHEMA_MENSAJES = """
CREATE TABLE mensajes(
    clave TEXT PRIMARY KEY,
    message_id, fecha_utc, de, para, cc, asunto, cuerpo, clase, area, bucket, archivo,
    adjuntos, fuentes
)
"""

SCHEMA_FTS = """
CREATE VIRTUAL TABLE texto USING fts5(
    asunto, cuerpo, de, para,
    content='mensajes', content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
)
"""

INDICES_BUSQUEDA = {
    "mensajes_fecha_filtros": ("fecha_utc", "de", "para", "clase"),
    "mensajes_message_id": ("message_id",),
}


def indices_busqueda_completos(con):
    return all(tuple(r[2] for r in con.execute(f"PRAGMA index_info({nombre})")) == columnas
               for nombre, columnas in INDICES_BUSQUEDA.items())


def crear_indices_busqueda(con):
    """El primer filtro de la consulta debe recorrer metadatos, no páginas con cuerpos por SMB."""
    for nombre, columnas in INDICES_BUSQUEDA.items():
        cols = ", ".join(c + (" DESC" if c == "fecha_utc" else "") for c in columnas)
        con.execute(f"CREATE INDEX IF NOT EXISTS {nombre} ON mensajes({cols})")
    if not indices_busqueda_completos(con):
        raise RuntimeError("índice de búsqueda existente con una definición inesperada")


def _fila_a_row(f):
    adjuntos = [{k: a.get(k) for k in _ADJUNTOS_CAMPOS} for a in (f.get("adjuntos") or [])]
    return (
        f["clave"], f.get("message_id"), f.get("fecha_utc"), f.get("de"),
        ", ".join(f.get("para") or []), ", ".join(f.get("cc") or []),
        f.get("asunto"), f.get("cuerpo"), f.get("clase"), f.get("area"), f.get("bucket"),
        f.get("archivo"),
        json.dumps(adjuntos, ensure_ascii=False, sort_keys=True),
        json.dumps(f.get("fuentes") or [], ensure_ascii=False, sort_keys=True),
    )


def construir_sqlite(ruta, filas):
    r"""Escribe un `.sqlite` FRESCO en `ruta` (que NO puede existir todavía: nunca se reescribe
    un shard ya construido -- ese invariante es justamente lo que hace seguro a `publicar_scope`
    más abajo). Ordena `filas` por `clave` ANTES de insertar: es lo único que, a igualdad de
    insumo, podría variar entre dos corridas (el orden de `indice_filas.jsonl`), así que
    ordenar acá adentro -- una sola vez, para todo caller -- es lo que garantiza que dos
    corridas con las mismas filas den el MISMO archivo byte a byte (`tests/test_vistas.py`)."""
    ruta = Path(ruta)
    if ruta.exists():
        raise FileExistsError(f"vistas.py: no se reescribe un shard ya construido: {ruta}")
    ruta.parent.mkdir(parents=True, exist_ok=True)
    filas_ordenadas = sorted(filas, key=lambda f: f["clave"])
    con = sqlite3.connect(str(ruta))
    try:
        con.execute("PRAGMA journal_mode=DELETE")   # nunca WAL por SMB (el modelo de acceso)
        con.execute(SCHEMA_MENSAJES)
        con.execute(SCHEMA_FTS)
        con.executemany(
            "INSERT INTO mensajes(clave, message_id, fecha_utc, de, para, cc, asunto, cuerpo, "
            "clase, area, bucket, archivo, adjuntos, fuentes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [_fila_a_row(f) for f in filas_ordenadas],
        )
        # Puebla la FTS5 desde el content table -- acá es donde revienta sin la columna
        # `cuerpo` (ver la correccion documentada arriba).
        con.execute("INSERT INTO texto(texto) VALUES('rebuild')")
        crear_indices_busqueda(con)
        con.commit()
    finally:
        con.close()
    return ruta


# ------------------------------------------------------------------------------------------
# Build LOCAL del arbol completo (_indice/*, _vistas/<SAM>, vistas.json, cobertura global)
# ------------------------------------------------------------------------------------------

def _escribir_carpeta_shards(carpeta, filas_por_anio, generado, cobertura, cobertura_aparte):
    """Un `.sqlite` por año + `current.json` (el modelo de acceso árbol). `cobertura_aparte`
    escribe además `cobertura.json` sciolto en la carpeta -- SOLO para `_vistas/<SAM>`: los
    árboles `_indice/colectivo` y `_indice/reservado` la llevan nada más que embebida en
    `current.json` (la global combinada vive un nivel arriba, `_indice/cobertura.json`)."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    shards = {}
    for anio in sorted(filas_por_anio):
        nombre = f"{anio}.sqlite"
        construir_sqlite(carpeta / nombre, filas_por_anio[anio])
        shards[anio] = nombre
    current = {"version": "local", "generado": generado, "shards": shards, "cobertura": cobertura}
    with open(carpeta / "current.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(current, fh, ensure_ascii=False, indent=1)
    if cobertura_aparte:
        with open(carpeta / "cobertura.json", "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cobertura, fh, ensure_ascii=False, indent=1)


def construir_local(salida, filas, buckets, padron, sombra, generado):
    r"""Arma en `salida` (carpeta LOCAL; se crea si hace falta, tiene que estar libre de
    shards previos) `_indice/colectivo/`, `_indice/reservado/`, un `_vistas/<SAM>/` por
    identidad con vista, `vistas.json` y `_indice/cobertura.json` (global).

    Devuelve {"indice": {area: Path}, "vistas": {sam: Path}, "cobertura_global": {...},
    "vistas_meta": [...]} -- lo que necesita `--publicar` para saber qué copiar."""
    salida = Path(salida)
    miembros_por_bucket = miembros_reales_por_bucket(buckets, padron)

    indice = {}
    for area in AREAS:
        por_anio = shards_area(filas, area)
        carpeta = salida / "_indice" / area
        cobertura_area = calcular_cobertura([f for fs in por_anio.values() for f in fs])
        _escribir_carpeta_shards(carpeta, por_anio, generado, cobertura_area, cobertura_aparte=False)
        indice[area] = carpeta

    vistas, vistas_meta = {}, []
    for sam in identidades_con_vista(padron, sombra):
        rol = rol_de(sam, padron)
        filas_sam = filas_para_vista(sam, rol, filas, miembros_por_bucket)
        por_anio = {}
        for f in filas_sam:
            por_anio.setdefault(_anio(f), []).append(f)
        carpeta = salida / "_vistas" / sam
        cobertura_sam = calcular_cobertura(filas_sam)
        _escribir_carpeta_shards(carpeta, por_anio, generado, cobertura_sam, cobertura_aparte=True)
        vistas[sam] = carpeta
        vistas_meta.append({"sam": sam, "rol": rol, "n": len(filas_sam),
                            "cuenta_acl": cuenta_acl_vista(sam, padron, sombra)})

    salida.mkdir(parents=True, exist_ok=True)
    with open(salida / "vistas.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"sombra": sombra, "generado": generado, "vistas": vistas_meta}, fh,
                   ensure_ascii=False, indent=1)

    cobertura_global = calcular_cobertura(filas)
    with open(salida / "_indice_cobertura_global.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(cobertura_global, fh, ensure_ascii=False, indent=1)

    return {"indice": indice, "vistas": vistas, "cobertura_global": cobertura_global,
            "vistas_meta": vistas_meta}


# ------------------------------------------------------------------------------------------
# Publicacion: copia shards de version nueva, current.json SIEMPRE al final
# ------------------------------------------------------------------------------------------

def _sha256_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def version_siguiente(current_anterior):
    """`current_anterior` es el dict de un `current.json` YA LEIDO en el destino (o `None` si
    la carpeta todavía no tiene uno): 1 para el primer publish de esa carpeta, si no
    `version`+1 -- un contador por carpeta (cada `_indice/<area>` y cada `_vistas/<SAM>` lleva
    el suyo, son artefactos independientes)."""
    if not current_anterior:
        return 1
    return int(current_anterior["version"]) + 1


def publicar_scope(carpeta_local, carpeta_destino, cobertura, escribir_cobertura_json):
    r"""Copia los shards de `carpeta_local` (ya armada por `construir_local`) a
    `carpeta_destino` y recién AL FINAL reescribe `current.json` ahí -- si la corrida se corta
    a mitad de copiar shards, el `current.json` VIEJO (que sigue apuntando a shards intactos,
    nunca tocados) queda válido: nada queda a medio publicar de forma visible.

    `carpeta_destino` tiene que colgar de una BASE que ya existe (00_Convenciones_ICM §10,
    "copiar no es archivar": esta herramienta no arma árboles nuevos) -- la carpeta hoja
    (`_indice/colectivo`, `_vistas/<SAM>`) sí se crea si es la primera vez que se publica ahí.
    Nunca modifica un `.sqlite` publicado: si el nombre de destino ya existe, o el contenido es
    idéntico (no-op) o se rehúsa (colisión real de versión).

    Devuelve el `current.json` nuevo ya escrito."""
    carpeta_local = Path(carpeta_local)
    carpeta_destino = Path(carpeta_destino)
    if not carpeta_destino.parent.is_dir():
        raise FileNotFoundError(
            f"vistas.py: la base {carpeta_destino.parent} no existe -- no se crea "
            "(00_Convenciones_ICM §10: copiar no es archivar, hay que buscar la casa real)")
    carpeta_destino.mkdir(exist_ok=True)

    ruta_current = carpeta_destino / "current.json"
    anterior = None
    if ruta_current.is_file():
        with open(ruta_current, encoding="utf-8") as fh:
            anterior = json.load(fh)
    version = version_siguiente(anterior)

    with open(carpeta_local / "current.json", encoding="utf-8") as fh:
        local_current = json.load(fh)

    shards_nuevos = {}
    for anio, nombre_local in sorted(local_current["shards"].items()):
        origen = carpeta_local / nombre_local
        nombre_destino = f"{anio}_{version}.sqlite"
        destino = carpeta_destino / nombre_destino
        if destino.exists():
            if _sha256_archivo(destino) != _sha256_archivo(origen):
                raise RuntimeError(
                    f"vistas.py: {destino} ya existe con OTRO contenido -- nunca se modifica "
                    "un .sqlite publicado (¿version repetida por una corrida concurrente?)")
        else:
            _copiar_publicado(origen, destino, copiar=shutil.copy2)
        shards_nuevos[anio] = nombre_destino

    if escribir_cobertura_json:
        with open(carpeta_destino / "cobertura.json", "w", encoding="utf-8", newline="\n") as fh:
            json.dump(cobertura, fh, ensure_ascii=False, indent=1)

    nuevo_current = {"version": version, "generado": local_current["generado"],
                     "shards": shards_nuevos, "cobertura": cobertura}
    with open(ruta_current, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(nuevo_current, fh, ensure_ascii=False, indent=1)
    return nuevo_current


def publicar_todo(raiz, local):
    """Publica el resultado de `construir_local` completo: cada área del índice, cada vista, y
    por último `_indice/cobertura.json` (global, ACL de la dirección)."""
    raiz = Path(raiz)
    for area, carpeta_local in sorted(local["indice"].items()):
        cobertura = json.loads((carpeta_local / "current.json").read_text(encoding="utf-8"))["cobertura"]
        publicar_scope(carpeta_local, raiz / "_indice" / area, cobertura, escribir_cobertura_json=False)
    for sam, carpeta_local in sorted(local["vistas"].items()):
        cobertura = json.loads((carpeta_local / "current.json").read_text(encoding="utf-8"))["cobertura"]
        publicar_scope(carpeta_local, raiz / "_vistas" / sam, cobertura, escribir_cobertura_json=True)
    with open(raiz / "_indice" / "cobertura.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(local["cobertura_global"], fh, ensure_ascii=False, indent=1)


# ------------------------------------------------------------------------------------------
# Publicación INCREMENTAL: shard publicado + filas nuevas/actualizadas -> versión nueva
# ------------------------------------------------------------------------------------------

COLUMNAS = ("clave", "message_id", "fecha_utc", "de", "para", "cc", "asunto", "cuerpo", "clase", "area",
            "bucket", "archivo", "adjuntos", "fuentes")
RETENER_VERSIONES = 3


def _row_dict(f):
    return dict(zip(COLUMNAS, _fila_a_row(f)))


def fundir_cobertura(anterior, nueva):
    """Cobertura de lo publicado + la de las filas que se suman: desde/hasta extremos, casillas y lotes unidos.
    (Una fila que SALE de una vista no achica la cobertura: el borde queda igual o más ancho, nunca miente
    diciendo que se cubrió menos.)"""
    anterior = anterior or {}
    fechas = [x for x in (anterior.get("desde"), anterior.get("hasta"), nueva.get("desde"), nueva.get("hasta")) if x]
    return {
        "desde": min(fechas) if fechas else None,
        "hasta": max(fechas) if fechas else None,
        "casillas_fuente": sorted(set(anterior.get("casillas_fuente") or ()) | set(nueva.get("casillas_fuente") or ())),
        "lotes": sorted(set(anterior.get("lotes") or ()) | set(nueva.get("lotes") or ())),
    }


def _copiar_publicado(origen, final, copiar=None):
    """Copia un `.sqlite` a su nombre publicado sin dejarlo nunca a medias: primero `<nombre>.parcial` y después
    un rename. Una copia cortada (24/11: ENOMEM del montaje CIFS a mitad de la escritura) dejaba el nombre final
    con otro contenido y la recuperación, con razón, se negaba a pisarlo."""
    final = Path(final)
    parcial = final.with_name(final.name + ".parcial")
    (copiar or shutil.copyfile)(origen, parcial)
    os.replace(parcial, final)


def _leer_current(carpeta):
    ruta = Path(carpeta) / "current.json"
    if not ruta.is_file():
        return None
    return json.loads(ruta.read_text(encoding="utf-8"))


class _Shards:
    """Copias LOCALES de shards publicados (nunca se abre ni se toca el publicado): una por (carpeta, año)."""

    def __init__(self, raiz, trabajo):
        self.raiz = Path(raiz)
        self.trabajo = Path(trabajo)
        self._currents = {}
        self._copias = {}

    def current(self, scope):
        if scope not in self._currents:
            self._currents[scope] = _leer_current(self.raiz.joinpath(*scope))
        return self._currents[scope]

    def copia(self, scope, anio):
        """Ruta local con la copia del shard publicado de (scope, anio), o None si ese año no tiene shard."""
        clave = (scope, str(anio))
        if clave not in self._copias:
            cur = self.current(scope)
            nombre = ((cur or {}).get("shards") or {}).get(str(anio))
            if not nombre:
                self._copias[clave] = None
            else:
                local = self.trabajo.joinpath("base", *scope, nombre)
                local.parent.mkdir(parents=True, exist_ok=True)
                if not local.exists():
                    shutil.copyfile(self.raiz.joinpath(*scope, nombre), local)
                self._copias[clave] = local
        return self._copias[clave]

    def fila(self, scope, anio, clave):
        ruta = self.copia(scope, anio)
        if ruta is None:
            return None
        con = sqlite3.connect(str(ruta))          # la copia LOCAL; el publicado nunca se abre acá
        try:
            r = con.execute(f"SELECT {', '.join(COLUMNAS)} FROM mensajes WHERE clave = ?", (clave,)).fetchone()
        finally:
            con.close()
        return dict(zip(COLUMNAS, r)) if r else None

    def localizar(self, areas, anio, clave):
        """El año entrante es una pista, no el del shard ya publicado. No cambia fechas.
        Busca los otros años si falta; una clave repetida en varios shards exige reparación."""
        for area in dict.fromkeys(areas):
            row = self.fila(("_indice", area), anio, clave)
            if row is not None:
                return str(anio), row
        encontrados = []
        for area in dict.fromkeys(areas):
            scope = ("_indice", area)
            for otro in sorted(((self.current(scope) or {}).get("shards") or {})):
                if otro == str(anio):
                    continue
                row = self.fila(scope, otro, clave)
                if row is not None:
                    encontrados.append((otro, row))
        if len(encontrados) > 1:
            raise RuntimeError(f"clave repetida en varios shards: {clave[:16]}")
        return encontrados[0] if encontrados else (str(anio), None)


def _anio_clave(anio):
    return str(ANIO_SIN_FECHA if anio is None else anio)


def planear_incremental(filas_nuevas, actualizadas, padron, sombra, shards, cuerpos=()):
    r"""{(scope, anio): {"upsert": {clave: row}, "delete": set()}} + problemas. `scope` = ("_indice", area) o
    ("_vistas", sam). Las actualizadas de una clave que es NUEVA en esta misma corrida (dos lotes de la
    corrida la trajeron) se aplican sobre la fila nueva; las demás buscan su contenido en el índice publicado
    (área previa, después la nueva: una corrida anterior cortada a mitad pudo haberla movido ya).
    `cuerpos` (`reemplazar.py` → `indice_cuerpos.jsonl`: {clave, anio, area, identidades, cuerpo}): solo cambia
    la columna `cuerpo` de una fila ya publicada, en el índice de su área y en cada vista donde se ve."""
    nuevas = {f["clave"]: dict(f) for f in filas_nuevas}
    previas = []
    for u in actualizadas:
        if u["clave"] in nuevas:
            nuevas[u["clave"]].update({k: u[k] for k in ("area", "bucket", "archivo", "identidades", "fuentes")})
        else:
            previas.append(u)

    con_vista = identidades_con_vista(padron, sombra)
    roles = {sam: rol_de(sam, padron) for sam in con_vista}
    cache = {}

    def miembros(identidades):
        k = tuple(sorted(identidades or ()))
        if k not in cache:
            cache[k] = miembros_reales_bucket(list(k), padron)
        return cache[k]

    def visible(sam, identidades, area):
        return sam in miembros(identidades) and not (roles[sam] == modelo.ROL_MANDO_MEDIO and area != "reservado")

    ops = collections.defaultdict(lambda: {"upsert": {}, "delete": set()})
    problemas = []

    for f in nuevas.values():
        anio, row = _anio_clave(f.get("anio")), _row_dict(f)
        ops[(("_indice", f["area"]), anio)]["upsert"][f["clave"]] = row
        for sam in con_vista:
            if visible(sam, f.get("identidades"), f["area"]):
                ops[(("_vistas", sam), anio)]["upsert"][f["clave"]] = row

    for u in previas:
        anio, clave = _anio_clave(u.get("anio")), u["clave"]
        anio, row = shards.localizar([u["area_previa"], u["area"]], anio, clave)
        if row is None:
            problemas.append({"clave": clave, "motivo": "fila_no_publicada",
                              "detalle": f"no está en _indice/{u['area_previa']} ni _indice/{u['area']} ({anio})"})
            continue
        row = dict(row, area=u["area"], bucket=u["bucket"], archivo=u["archivo"],
                   fuentes=json.dumps(u["fuentes"] or [], ensure_ascii=False, sort_keys=True))
        if u["area_previa"] != u["area"]:
            ops[(("_indice", u["area_previa"]), anio)]["delete"].add(clave)
        ops[(("_indice", u["area"]), anio)]["upsert"][clave] = row
        for sam in con_vista:
            antes = visible(sam, u.get("identidades_previas"), u["area_previa"])
            ahora = visible(sam, u.get("identidades"), u["area"])
            if ahora:
                ops[(("_vistas", sam), anio)]["upsert"][clave] = row
            elif antes:
                ops[(("_vistas", sam), anio)]["delete"].add(clave)

    for c in cuerpos or ():
        anio, clave = _anio_clave(c.get("anio")), c["clave"]
        tocadas = [op for (_scope, an), op in list(ops.items()) if an == anio and clave in op["upsert"]]
        if tocadas:                                   # la misma corrida ya la sube: se le cambia el cuerpo ahí
            for op in tocadas:
                op["upsert"][clave] = dict(op["upsert"][clave], cuerpo=c["cuerpo"])
            continue
        row = shards.fila(("_indice", c["area"]), anio, clave)
        if row is None:
            problemas.append({"clave": clave, "motivo": "fila_no_publicada",
                              "detalle": f"cuerpo: no está en _indice/{c['area']} ({anio})"})
            continue
        row = dict(row, cuerpo=c["cuerpo"])
        ops[(("_indice", c["area"]), anio)]["upsert"][clave] = row
        for sam in con_vista:
            if visible(sam, c.get("identidades"), c["area"]):
                ops[(("_vistas", sam), anio)]["upsert"][clave] = row
    return ops, problemas


def _aplicar_ops_shard(ruta_base, ruta_nueva, upsert, delete):
    """Shard nuevo LOCAL = copia del publicado (o vacío) + deletes + upserts, FTS reconstruida."""
    ruta_nueva = Path(ruta_nueva)
    ruta_nueva.parent.mkdir(parents=True, exist_ok=True)
    if ruta_nueva.exists():
        ruta_nueva.unlink()
    if ruta_base is not None:
        shutil.copyfile(ruta_base, ruta_nueva)
    else:
        construir_sqlite(ruta_nueva, [])
    con = sqlite3.connect(str(ruta_nueva))
    try:
        con.execute("PRAGMA journal_mode=DELETE")
        con.executemany("DELETE FROM mensajes WHERE clave = ?", [(c,) for c in sorted(delete)])
        con.executemany(
            f"INSERT OR REPLACE INTO mensajes ({', '.join(COLUMNAS)}) VALUES ({', '.join('?' * len(COLUMNAS))})",
            [tuple(upsert[c][k] for k in COLUMNAS) for c in sorted(upsert)])
        con.execute("INSERT INTO texto(texto) VALUES('rebuild')")
        crear_indices_busqueda(con)
        con.commit()
        n = con.execute("SELECT COUNT(*) FROM mensajes").fetchone()[0]
    finally:
        con.close()
    return n


def _podar_versiones(carpeta, current, retener=RETENER_VERSIONES):
    """Borra `<anio>_<v>.sqlite` que `current` ya no nombra y que tienen `v` <= versión actual - `retener`."""
    nombrados = set((current.get("shards") or {}).values())
    version = int(current["version"])
    borrados = []
    for ruta in Path(carpeta).glob("*_*.sqlite"):
        if ruta.name in nombrados:
            continue
        try:
            v = int(ruta.stem.rsplit("_", 1)[1])
        except (IndexError, ValueError):
            continue
        if v <= version - retener:
            ruta.unlink()
            borrados.append(ruta.name)
    return sorted(borrados)


def publicar_incremental(raiz, filas_nuevas, actualizadas, padron, sombra, generado, trabajo,
                         al_crear_carpeta=None, cuerpos=()):
    r"""Publica en `raiz` (la raíz del archivo) las filas nuevas y actualizadas SOBRE lo ya publicado.

    `al_crear_carpeta(ruta_relativa)`: se llama con la carpeta recién creada (p. ej. `_vistas\ACS`, la primera
    vez que alguien tiene vista) ANTES de copiar nada adentro: `ingesta_viva.py` le pone ahí su ACE y la relee.
    Si falla, no se publica nada en esa carpeta (lo que no tiene ACL propia hereda solo la base: fail-closed).

    Devuelve {"carpetas": {ruta_rel: {"version", "anios", "filas"}}, "creadas": [...], "problemas": [...],
    "podados": n}."""
    raiz, trabajo = Path(raiz), Path(trabajo)
    shards = _Shards(raiz, trabajo)
    ops, problemas = planear_incremental(filas_nuevas, actualizadas, padron, sombra, shards, cuerpos)
    resultado = _publicar_ops(raiz, shards, ops, problemas, generado, trabajo, al_crear_carpeta)
    shutil.rmtree(trabajo / "base", ignore_errors=True)       # copias con contenido de correo: no quedan
    shutil.rmtree(trabajo / "nuevo", ignore_errors=True)
    return resultado


def _publicar_ops(raiz, shards, ops, problemas, generado, trabajo, al_crear_carpeta=None):
    """Publica `ops` {(scope, anio): {"upsert", "delete"}} sobre lo publicado: una versión nueva por scope, nunca se
    modifica un `.sqlite` publicado, `current.json` atómico, cobertura fundida. No borra las copias de trabajo."""
    por_scope = collections.defaultdict(dict)
    for (scope, anio), op in ops.items():
        if op["upsert"] or op["delete"]:
            por_scope[scope][anio] = op

    resultado = {"carpetas": {}, "creadas": [], "problemas": problemas, "podados": 0}
    cobertura_global = {}
    for scope in sorted(por_scope):
        destino = raiz.joinpath(*scope)
        rel = store_fs.relativa(*scope)
        if not destino.parent.is_dir():
            raise FileNotFoundError(f"vistas.py: la base {destino.parent} no existe -- no se crea "
                                    "(00_Convenciones_ICM §10)")
        anterior = shards.current(scope)
        if not destino.is_dir():
            destino.mkdir()
            resultado["creadas"].append(rel)
            if al_crear_carpeta is not None:
                al_crear_carpeta(rel)
        version = version_siguiente(anterior)
        shards_pub = dict((anterior or {}).get("shards") or {})
        filas_scope = []
        for anio, op in sorted(por_scope[scope].items()):
            base = shards.copia(scope, anio)
            local = trabajo.joinpath("nuevo", *scope, f"{anio}.sqlite")
            _aplicar_ops_shard(base, local, op["upsert"], op["delete"])
            nombre = f"{anio}_{version}.sqlite"
            final = destino / nombre
            if final.exists():
                if store_fs.sha256_archivo(final) != store_fs.sha256_archivo(local):
                    raise RuntimeError(f"vistas.py: {final} ya existe con OTRO contenido -- nunca se modifica un "
                                       ".sqlite publicado (¿una corrida concurrente sin lock?)")
            else:
                _copiar_publicado(local, final)
            shards_pub[anio] = nombre
            filas_scope.extend(op["upsert"].values())
        cob_nueva = calcular_cobertura([{"fecha_utc": r["fecha_utc"], "fuentes": json.loads(r["fuentes"] or "[]")}
                                        for r in filas_scope])
        cobertura = fundir_cobertura((anterior or {}).get("cobertura"), cob_nueva)
        cobertura_global = fundir_cobertura(cobertura_global, cob_nueva)
        if scope[0] == "_vistas":
            with open(destino / "cobertura.json", "w", encoding="utf-8", newline="\n") as fh:
                json.dump(cobertura, fh, ensure_ascii=False, indent=1)
        nuevo = {"version": version, "generado": generado, "shards": dict(sorted(shards_pub.items())),
                 "cobertura": cobertura}
        tmp = destino / "current.json.tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(nuevo, fh, ensure_ascii=False, indent=1)
        tmp.replace(destino / "current.json")
        # Una versión anterior con filas retiradas permitiría seguir leyendo el correo revocado
        # por SMB aunque current.json ya no lo muestre. No retener esas copias del índice/vista.
        retener = 0 if any(op["delete"] for op in por_scope[scope].values()) else RETENER_VERSIONES
        resultado["podados"] += len(_podar_versiones(destino, nuevo, retener=retener))
        resultado["carpetas"][rel] = {"version": version, "anios": sorted(por_scope[scope]),
                                      "filas": len(filas_scope)}

    if por_scope:
        ruta_global = raiz / "_indice" / "cobertura.json"
        previa = json.loads(ruta_global.read_text(encoding="utf-8")) if ruta_global.is_file() else None
        with open(ruta_global, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(fundir_cobertura(previa, cobertura_global), fh, ensure_ascii=False, indent=1)
    return resultado


def _claves_de_shard(ruta):
    con = sqlite3.connect(str(ruta))
    try:
        return {r[0] for r in con.execute("SELECT clave FROM mensajes")}
    finally:
        con.close()


def _filas_de_buckets(ruta, buckets):
    """Filas (dict de COLUMNAS) de la copia LOCAL de un shard cuyo `bucket` está en `buckets`."""
    if not buckets:
        return []
    con = sqlite3.connect(str(ruta))
    try:
        con.execute("CREATE TEMP TABLE b(bucket TEXT PRIMARY KEY)")
        con.executemany("INSERT INTO b VALUES (?)", [(x,) for x in sorted(buckets)])
        return [dict(zip(COLUMNAS, r)) for r in con.execute(
            f"SELECT {', '.join('m.' + c for c in COLUMNAS)} FROM mensajes m JOIN b ON m.bucket = b.bucket")]
    finally:
        con.close()


def materializar_vistas(raiz, buckets, padron, sombra, generado, trabajo, solo=None, al_crear_carpeta=None):
    r"""Rearma `_vistas\<SAM>` de cada identidad con vista DESDE el índice publicado (`_indice\<area>`), con la misma
    regla que `filas_para_vista`: un operativo ve todo bucket del que es miembro real; un mando medio solo lo
    `reservado` (lo colectivo lo lee en `_indice\colectivo`). La vista queda IGUAL al modelo: suma lo que falta y
    saca lo que ya no le corresponde. Es el paso del go-live (vistas de todos, `sombra=False`) y sirve para una
    identidad nueva (`solo`). `buckets`: los del store entero (`ingesta_viva.py registro buckets`). Una identidad a la
    vez: nunca tiene el índice entero en memoria. Quien llama tiene el lock.

    Devuelve lo de `publicar_incremental` + "vistas" (el bloque de `vistas.json` para `acl.py plan --vistas`)."""
    raiz, trabajo = Path(raiz), Path(trabajo)
    shards = _Shards(raiz, trabajo)
    miembros = miembros_reales_por_bucket(buckets, padron)
    fuentes = []
    for area in AREAS:
        cur = shards.current(("_indice", area)) or {}
        for anio in sorted(cur.get("shards") or {}):
            fuentes.append((area, anio, shards.copia(("_indice", area), anio)))
    total = {"carpetas": {}, "creadas": [], "problemas": [], "podados": 0, "vistas": []}
    try:
        for sam in identidades_con_vista(padron, sombra):
            if solo and sam not in solo:
                continue
            rol = rol_de(sam, padron)
            visibles = {b for b, m in miembros.items() if sam in m}
            ops = collections.defaultdict(lambda: {"upsert": {}, "delete": set()})
            for area, anio, ruta in fuentes:
                if rol == modelo.ROL_MANDO_MEDIO and area != "reservado":
                    continue
                for row in _filas_de_buckets(ruta, visibles):
                    ops[(("_vistas", sam), anio)]["upsert"][row["clave"]] = row
            scope = ("_vistas", sam)
            for anio in sorted((shards.current(scope) or {}).get("shards") or {}):
                sobran = _claves_de_shard(shards.copia(scope, anio)) - set(ops[(scope, anio)]["upsert"])
                ops[(scope, anio)]["delete"] |= sobran
            n = len({c for op in ops.values() for c in op["upsert"]})
            r = _publicar_ops(raiz, shards, ops, total["problemas"], generado, trabajo, al_crear_carpeta)
            total["carpetas"].update(r["carpetas"])
            total["creadas"].extend(r["creadas"])
            total["podados"] += r["podados"]
            total["vistas"].append({"sam": sam, "rol": rol, "n": n, "cuenta_acl": cuenta_acl_vista(sam, padron, sombra)})
            shutil.rmtree(trabajo / "nuevo", ignore_errors=True)
    finally:
        shutil.rmtree(trabajo / "base", ignore_errors=True)   # copias con contenido de correo: no quedan
        shutil.rmtree(trabajo / "nuevo", ignore_errors=True)
    return total


# ------------------------------------------------------------------------------------------
# Cuadre registro <-> índice (lo verifica la ingesta viva en cada corrida; `ingesta_viva.py indice`)
# ------------------------------------------------------------------------------------------

def uri_solo_lectura(ruta):
    r"""URI SQLite `?mode=ro&immutable=1` de un archivo local, montado o UNC. UNC: autoridad vacía y el UNC entero
    como path (`file:////servidor/share/…`; `file://servidor/…` falla con *invalid uri authority*)."""
    p = str(ruta).replace("\\", "/")
    if p.startswith("//"):
        return "file://" + quote(p, safe="/:") + "?mode=ro&immutable=1"
    if not p.startswith("/"):
        p = "/" + p
    return "file:" + quote(p, safe="/:") + "?mode=ro&immutable=1"


def _consultar_ro(ruta, sql):
    con = sqlite3.connect(uri_solo_lectura(ruta), uri=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def cuadre_indice(raiz):
    r"""Lo que el registro (`_log\registro.sqlite`) dice que está guardado contra lo que publican los shards
    vigentes de `_indice\<area>` (los que nombra cada `current.json`). Solo claves y áreas: `SELECT clave` usa el
    índice de la PRIMARY KEY y no lee cuerpos. Se corre con el lock tomado (si no, una publicación en curso da un
    desvío transitorio). Devuelve {"ok", "registro", "indice", "faltan", "sobran", "area_distinta", "repetidas",
    "bucket_distinto", "registro_incoherente"} (las seis últimas, listas de claves ordenadas): faltan = guardadas y
    no indexadas; sobran = indexadas y no guardadas; area_distinta = en el índice del área que no es la del
    registro; repetidas = en dos shards; bucket_distinto = el `bucket` de la fila del índice no es el de la carpeta
    de su `archivo` en el registro; registro_incoherente = filas del registro cuyo `area`/`bucket` no son los de la
    carpeta de su `archivo` o cuya carpeta no es la de (area, identidades) (`modelo.incoherencia_de_fila`)."""
    raiz = Path(raiz)
    ruta_registro = raiz / "_log" / "registro.sqlite"
    filas = {}
    if ruta_registro.is_file():
        for clave, area, bucket, archivo, identidades in _consultar_ro(
                ruta_registro, "SELECT clave, area, bucket, archivo, identidades FROM mensajes"):
            filas[clave] = {"area": area, "bucket": bucket, "archivo": archivo,
                            "identidades": json.loads(identidades)}
    registro = {c: f["area"] for c, f in filas.items()}
    registro_incoherente = sorted(c for c, f in filas.items() if modelo.incoherencia_de_fila(c, f))
    en_indice, bucket_en_indice, repetidas = {}, {}, set()
    for area in AREAS:
        cur = _leer_current(raiz / "_indice" / area) or {}
        for _anio_shard, nombre in sorted((cur.get("shards") or {}).items()):
            for clave, bucket in _consultar_ro(raiz / "_indice" / area / nombre, "SELECT clave, bucket FROM mensajes"):
                if clave in en_indice:
                    repetidas.add(clave)
                en_indice[clave] = area
                bucket_en_indice[clave] = bucket
    faltan = sorted(set(registro) - set(en_indice))
    sobran = sorted(set(en_indice) - set(registro))
    area_distinta = sorted(c for c in set(registro) & set(en_indice) if registro[c] != en_indice[c])
    bucket_distinto = []
    for c in sorted(set(registro) & set(en_indice)):
        ubicacion = modelo.ubicacion_de_fila(filas[c]["archivo"])
        if ubicacion is not None and bucket_en_indice[c] != ubicacion[1]:
            bucket_distinto.append(c)
    return {"ok": not (faltan or sobran or area_distinta or repetidas or bucket_distinto or registro_incoherente),
            "registro": len(registro), "indice": len(en_indice), "faltan": faltan, "sobran": sobran,
            "area_distinta": area_distinta, "repetidas": sorted(repetidas), "bucket_distinto": bucket_distinto,
            "registro_incoherente": registro_incoherente}


def _ahora_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _huella_filas_sql(con):
    h, n = hashlib.sha256(), 0
    for row in con.execute(f"SELECT {', '.join(COLUMNAS)} FROM mensajes ORDER BY clave"):
        h.update(json.dumps(row, ensure_ascii=True, separators=(",", ":")).encode() + b"\n")
        n += 1
    return n, h.hexdigest()


def optimizar_indices(raiz, trabajo, aplicar=False):
    """Publica índices auxiliares en versiones nuevas, sin cambiar filas, cobertura ni permisos.

    Caller con lock. Nunca modifica un SQLite publicado. El ensayo solo lee esquema; aplicar verifica
    copia, huella de todas las filas y quick_check antes de publicar current.json atómicamente.
    """
    raiz, trabajo = Path(raiz), Path(trabajo)
    if raiz.resolve() == trabajo.resolve() or raiz.resolve() in trabajo.resolve().parents:
        raise ValueError("el trabajo debe estar fuera del store")
    scopes = [raiz / "_indice" / a for a in AREAS]
    if (raiz / "_vistas").is_dir():
        scopes += sorted(p for p in (raiz / "_vistas").iterdir() if p.is_dir())
    plan = []
    for scope in scopes:
        cur = _leer_current(scope)
        if not cur:
            continue
        if scope.is_symlink():
            raise ValueError("scope inesperado")
        pendientes = []
        for anio, nombre in sorted(cur["shards"].items()):
            p = scope / nombre
            if (not str(anio).isdigit() or Path(nombre).name != nombre or not nombre.endswith(".sqlite")
                    or not p.is_file() or p.is_symlink()):
                raise ValueError("shard vigente no válido")
            con = sqlite3.connect(uri_solo_lectura(p), uri=True)
            try:
                if not indices_busqueda_completos(con):
                    pendientes.append((anio, nombre))
            finally:
                con.close()
        if pendientes:
            plan.append((scope, cur, pendientes))
    reporte = {"ok": True, "aplicado": aplicar,
               "shards_pendientes": sum(len(x[2]) for x in plan), "publicados": []}
    if not aplicar:
        return reporte
    if trabajo.exists():
        raise FileExistsError("usar una carpeta de trabajo nueva")
    trabajo.mkdir(parents=True)
    for scope, cur, pendientes in plan:
        version = version_siguiente(cur)
        nuevo = dict(cur, version=version, generado=_ahora_iso(), shards=dict(cur["shards"]))
        rel = scope.relative_to(raiz)
        for anio, nombre in pendientes:
            origen = scope / nombre
            local = trabajo / rel / nombre
            local.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with origen.open("rb") as fi, local.open("xb") as fo:
                for chunk in iter(lambda: fi.read(8 * 1048576), b""):
                    h.update(chunk); fo.write(chunk)
            if _sha256_archivo(local) != h.hexdigest():
                raise RuntimeError("copia local distinta del shard original")
            con = sqlite3.connect(str(local))
            try:
                antes = _huella_filas_sql(con)
                crear_indices_busqueda(con); con.commit()
                if _huella_filas_sql(con) != antes or con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("las filas cambiaron o falló la integridad")
            finally:
                con.close()
            nombre_nuevo = f"{anio}_{version}.sqlite"
            final = scope / nombre_nuevo
            if final.exists():
                raise FileExistsError("la versión destino ya existe")
            _copiar_publicado(local, final)
            sha = _sha256_archivo(local)
            if _sha256_archivo(final) != sha:
                raise RuntimeError("shard nuevo distinto al releer en destino")
            nuevo["shards"][anio] = nombre_nuevo
            reporte["publicados"].append({"scope": str(rel), "anio": anio,
                "archivo": nombre_nuevo, "filas": antes[0], "filas_sha256": antes[1], "sha256": sha})
            local.unlink()
            print(f"optimizado {rel}/{anio}: {antes[0]} filas intactas", flush=True)
        if _leer_current(scope) != cur:
            raise RuntimeError("cambió current.json durante el mantenimiento")
        tmp = scope / "current.json.tmp"
        tmp.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(scope / "current.json")
        if _leer_current(scope) != nuevo:
            raise RuntimeError("current.json distinto al releer")
    reporte["indice"] = cuadre_indice(raiz)
    reporte["ok"] = reporte["indice"]["ok"]
    (trabajo / "optimizacion.json").write_text(json.dumps(reporte, ensure_ascii=True, indent=1), encoding="utf-8")
    return reporte


def main():
    try:
        return _main()
    except lock_store.LockOcupado as ex:
        sys.exit(f"vistas.py: --publicar rehusado -- {ex}")


def _main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--filas", help="indice_filas.jsonl (ingerir.py); requerido salvo --incremental con --cuerpos")
    ap.add_argument("--buckets", help="buckets.json (ingerir.py); requerido salvo con --incremental")
    ap.add_argument("--padron", help=textos.t("vistas.ayuda_padron"))
    ap.add_argument("--salida", required=True, help="carpeta LOCAL de trabajo (nunca el fileserver)")
    ap.add_argument("--sombra", action="store_true", help="piloto: solo vistas de identidades con doble")
    ap.add_argument("--publicar", help=textos.t("vistas.ayuda_publicar"))
    ap.add_argument("--permitir-no-unc", action="store_true",
                    help="SOLO pruebas: deja que --publicar apunte a una carpeta local, no UNC")
    ap.add_argument("--incremental", action="store_true",
                    help="suma estas filas a lo ya publicado (exige --publicar); el modo de todos los días")
    ap.add_argument("--actualizadas", help="indice_actualizadas.jsonl de ingerir.py (con --incremental)")
    ap.add_argument("--cuerpos", help="indice_cuerpos.jsonl de reemplazar.py (con --incremental): solo el cuerpo "
                                      "de filas ya publicadas")
    ap.add_argument("--reemplazar", action="store_true",
                    help="publicación completa sobre un índice que ya existe (BORRA del índice lo de otros lotes)")
    ap.add_argument("--materializar", action="store_true",
                    help="rearma _vistas/<SAM> desde el índice publicado (go-live o identidad nueva); exige --publicar, "
                         "--buckets del store entero y --padron; deja vistas.json en --salida para acl.py plan --vistas")
    ap.add_argument("--solo", help="con --materializar: SAM separados por coma (default: todas las identidades con vista)")
    ap.add_argument("--optimizar-indices", action="store_true", help="índices auxiliares sobre shards existentes; ensayo por defecto")
    ap.add_argument("--aplicar", action="store_true", help="aplica --optimizar-indices")
    a = ap.parse_args()

    if a.optimizar_indices:
        if not a.publicar or any((a.filas, a.buckets, a.incremental, a.cuerpos, a.actualizadas, a.reemplazar)):
            ap.error("--optimizar-indices requiere --publicar y no combina ingestas")
        motivo = store_fs.validar_raiz(a.publicar, permitir_local=a.permitir_no_unc)
        if motivo:
            ap.error(motivo)
        with lock_store.tomar(a.publicar, proceso="vistas-optimizar"):
            if not cuadre_indice(a.publicar)["ok"]:
                raise RuntimeError("registro e índice no concilian; no optimizar")
            r = optimizar_indices(a.publicar, a.salida, a.aplicar)
        print(json.dumps(r, ensure_ascii=True))
        return 0 if r["ok"] else 1
    if not a.padron or a.aplicar:
        ap.error("el modo habitual requiere --padron; --aplicar solo combina --optimizar-indices")

    if a.materializar:
        if not a.publicar or not a.buckets or any((a.filas, a.incremental, a.cuerpos, a.actualizadas, a.reemplazar)):
            ap.error("--materializar requiere --publicar, --buckets y --padron, y no combina ingestas")
        motivo = store_fs.validar_raiz(a.publicar, permitir_local=a.permitir_no_unc)
        if motivo:
            sys.exit(f"vistas.py: --publicar {motivo} -- para pruebas, sumá --permitir-no-unc")
        padron = modelo.cargar_padron(a.padron)
        solo = {s.strip() for s in a.solo.split(",") if s.strip()} if a.solo else None
        generado = _ahora_iso()
        with lock_store.tomar(a.publicar, proceso="vistas-materializar"):
            r = materializar_vistas(a.publicar, leer_buckets(a.buckets), padron, a.sombra, generado, a.salida, solo)
        Path(a.salida).mkdir(parents=True, exist_ok=True)
        with open(Path(a.salida) / "vistas.json", "w", encoding="utf-8", newline="\n") as fh:
            json.dump({"sombra": a.sombra, "generado": generado, "vistas": r["vistas"]}, fh, ensure_ascii=False, indent=1)
        for v in r["vistas"]:
            d = r["carpetas"].get(f"_vistas\\{v['sam']}") or r["carpetas"].get(f"_vistas/{v['sam']}") or {}
            print(f"  _vistas/{v['sam']} ({v['rol']}): {v['n']} mensaje(s) · versión {d.get('version', '-')} -> ACL {v['cuenta_acl']}")
        print(f"OK -- materializadas {len(r['vistas'])} vista(s) ({'sombra' if a.sombra else 'produccion'}), "
              f"{len(r['creadas'])} carpeta(s) nueva(s): ACL con acl.py plan --vistas {Path(a.salida) / 'vistas.json'}")
        return 0

    if not a.filas and not (a.incremental and a.cuerpos):
        sys.exit("vistas.py: falta --filas")
    if not a.buckets and not a.incremental:
        sys.exit("vistas.py: falta --buckets")
    padron = modelo.cargar_padron(a.padron)
    filas = leer_filas(a.filas) if a.filas else []
    buckets = leer_buckets(a.buckets) if a.buckets else []

    if a.publicar:
        motivo = store_fs.validar_raiz(a.publicar, permitir_local=a.permitir_no_unc)
        if motivo:
            sys.exit(f"vistas.py: --publicar {motivo} -- para pruebas, sumá --permitir-no-unc")
    if a.incremental:
        if not a.publicar:
            sys.exit("vistas.py: --incremental necesita --publicar (suma sobre lo publicado)")
        actualizadas = leer_filas(a.actualizadas) if a.actualizadas else []
        cuerpos = leer_filas(a.cuerpos) if a.cuerpos else []
        with lock_store.tomar(a.publicar, proceso="vistas.py"):
            r = publicar_incremental(a.publicar, filas, actualizadas, padron, a.sombra, _ahora_iso(), a.salida,
                                     cuerpos=cuerpos)
        for rel, d in sorted(r["carpetas"].items()):
            print(f"  {rel}: versión {d['version']} · años {', '.join(d['anios'])} · {d['filas']} fila(s)")
        for p in r["problemas"]:
            print(f"  !! {p['clave'][:16]}… {p['motivo']}: {p['detalle']}")
        print(f"OK -- incremental en {a.publicar}: {len(r['carpetas'])} carpeta(s), {len(r['creadas'])} nueva(s) "
              f"(ACL: acl.py plan --vistas), {r['podados']} versión(es) vieja(s) podada(s)")
        return 1 if r["problemas"] else 0

    if a.publicar and not a.reemplazar:
        existentes = [r for r in ("_indice/colectivo", "_indice/reservado")
                      if (Path(a.publicar) / r / "current.json").is_file()]
        if existentes:
            sys.exit(f"vistas.py: {', '.join(existentes)} ya tiene(n) un índice publicado y esta publicación lo "
                     "armaría SOLO con las filas de este lote (borraría lo de otros lotes y de la captura viva). "
                     "Usá --incremental; --reemplazar solo si de verdad es eso lo que querés.")

    local = construir_local(a.salida, filas, buckets, padron, a.sombra, _ahora_iso())
    print(f"OK -- local en {a.salida}: {len(local['vistas'])} vista(s) "
          f"({'sombra' if a.sombra else 'produccion'}), {len(local['indice'])} area(s) de indice")
    for meta in local["vistas_meta"]:
        print(f"  _vistas/{meta['sam']} ({meta['rol']}): {meta['n']} mensaje(s) -> ACL {meta['cuenta_acl']}")

    if not a.publicar:
        print("(sin --publicar: nada copiado al fileserver)")
        return 0

    with lock_store.tomar(a.publicar, proceso="vistas.py"):
        publicar_todo(a.publicar, local)
    print(f"OK -- publicado en {a.publicar}")
    return 0


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
