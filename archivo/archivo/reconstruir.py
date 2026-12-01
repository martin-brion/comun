r"""reconstruir - regenera desde el store el árbol `.eml` de un LOTE o de una PERSONA (restauración), lo compara con lo
que quedó en el cliente de correo y escribe la aprobación que exige `pst_copiar borrar`.

Contratos de entrada (registro, `fuentes`, censo, conciliación) y de salida (`manifiesto.json`, `carpetas.json`,
`esperado.json`, `cuadre.json`): CONTRATO §5.13 a §5.15. Solo LEE el registro y el store; escribe en una carpeta
LOCAL nueva.

Verbos, en este orden (el de la ayuda):
    arbol        el árbol `.eml` + manifiesto + carpetas + huellas esperadas (+ cuadre en modo --lote)
    pst          (del destino `outlook`) árbol -> archivo de datos nuevo -> `pst.json`
    comparar     huellas del cliente vs `esperado.json` y `carpetas.json` -> `comparacion.json`
    excepciones  `excepciones.json` desde `comparacion.json` (ensayo sin --aplicar)
    esperado     recalcula `esperado.json` desde los .eml del árbol (ensayo sin --aplicar)
    aprobar      `aprobacion_regeneracion.json` (el gate de `pst_copiar borrar`): ensayo sin --aprobado-por
    imap         (del destino `outlook`) el IMAP local efímero: levantar | estado | vaciar | detener

Lo que depende del cliente sale de dos puntos de extensión (CONTRATO §2.3): `archivo.destino/1` (los verbos propios,
las huellas del cliente y `origen_huellas`, que exige `aprobar`) y `archivo.comparacion/1` (cómo muestra el asunto ese
cliente, las reglas con nombre, `verificar_par`, la pasada de emparejado propia y las carpetas de sistema). El motor
conserva los nombres de la herramienta en uso: los del destino y de la comparación se reexportan al pedirlos.

Modo --lote: todo mensaje con alguna fuente de ESE lote sale en CADA carpeta distinta donde el lote lo tenía; la
jerarquía es la real del cliente, resuelta con el censo del lote (y la conciliación, nivel por nivel). Con
--conciliacion hace el CUADRE por carpeta y sale != 0 con cualquier ítem sin explicar:

    esperado(carpeta) = tar_n - descartes con regla - duplicados_misma_fuente

Modo --sam X (restauración de una persona), fail-closed: nunca entra un mensaje que X no lea según `lectores(M)`
(`nucleo/modelo.py`). Lo que no tiene fuente propia de X va a `restore.carpeta_recibidos` o `restore.carpeta_enviados`.

Nada de contenido de correo en stdout: conteos, huellas y rutas.
"""
import argparse
import collections
import contextlib
import datetime
import email
import email.policy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse
from pathlib import Path

from . import clasificar, config, ingerir, pst_copiar, puntos, textos, vistas
from .errores import ArchivoError, ConfigError, ExtensionError, NoAplica, codigo_de
from .nucleo import headers, modelo, rutas

from mail.outlook import lectura as outlook_read  # noqa: E402,F401  (las huellas de un cliente Outlook por COM)
from mail.outlook.lectura import asunto_sha1, huella_cuerpo  # noqa: E402,F401  (huellas de asunto y de cuerpo)

HERE = Path(__file__).resolve().parent
RECIBIDOS = config.valor("restore.carpeta_recibidos", None)
ENVIADOS = config.valor("restore.carpeta_enviados", None)
DESCARTES = ("error_parser", "cuarentena", "malware", "no_deseado", "eliminados", "borrador", "excluida")
TIPOS_CORREO = (None, "correo")
#: La clasificación por defecto (`clasificacion.ruta`). Sin configurar, `None`: `arbol` la pide a la configuración al
#: correr y, sin ella, da `ConfigError`.
CLASIFICACION_DEFAULT = config.valor("clasificacion.ruta", None)

#: Las reglas que el motor evalúa por su cuenta (CONTRATO §2.3, `comparacion`). Las del cliente las da `reglas()`.
_REGLAS_MOTOR = {
    "cuerpo_alternativo_mime": "el PST corresponde al largo de otra representación text/plain o text/html del mismo cuerpo MIME",
    "sin_fecha": "el .eml no trae Date: la fecha del PST es la de la subida",
    "remitente_sin_direccion": "el From del .eml no trae una dirección",
}

#: Los nombres de la herramienta en uso que viven en el plugin de destino o de comparación configurado: se reexportan
#: al pedirlos, por el punto (CONTRATO §8, R1). Con otro destino, los del destino `outlook` no están.
_DEL_DESTINO = ("cmd_pst", "cmd_imap", "_ensayo_pst", "_cierre_pst", "_conteo_json", "plan_subida", "_nombre_pst",
                "_vaciar", "_args_imap", "imap_local", "outlook_regen")
_DE_LA_COMPARACION = ("verificar_par", "_verificar_cuerpo", "_es_convocatoria", "_asunto_de_convocatoria",
                      "_direccion_invalida_original", "_CALENDARIO")


def _destino():
    """El proveedor de `archivo.destino/1` configurado (por defecto `eml`)."""
    return puntos.proveedor("destino")


def _comparacion(obligatoria=True):
    """El proveedor de `archivo.comparacion/1` configurado; sin configurar, `ConfigError` (o `None` si no es
    obligatoria)."""
    if not obligatoria and puntos.nombre_configurado("comparacion") is None:
        return None
    return puntos.proveedor("comparacion")


def _reglas():
    """Las reglas con nombre: las del cliente configurado más las del motor."""
    return dict(_comparacion().reglas(), **_REGLAS_MOTOR)


def __getattr__(nombre):
    if nombre in _DEL_DESTINO:
        dest = _destino()
        if hasattr(dest, nombre):
            return getattr(dest, nombre)
    elif nombre in _DE_LA_COMPARACION:
        return getattr(_comparacion(), nombre)
    elif nombre == "REGLAS":
        return _reglas()
    elif nombre == "CUERPO_RATIO":
        return _comparacion().cuerpo_ratio
    elif nombre == "CUERPO_DIF_MIN":
        return _comparacion().cuerpo_dif_min
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")


def __dir__():
    return sorted(set(globals()) | set(_DEL_DESTINO) | set(_DE_LA_COMPARACION) | {"REGLAS", "CUERPO_RATIO",
                                                                                   "CUERPO_DIF_MIN"})


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


class ErrorFatal(Exception):
    """El arbol no se puede dar por bueno (falta un .eml, una copia no relee igual, dos carpetas chocan en
    el disco): se corta sin escribir manifiesto ni cuadre."""


def _json(ruta, datos):
    with open(rutas.ruta_larga(ruta), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(datos, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")


def _sha256_archivo(ruta):
    h = hashlib.sha256()
    with open(rutas.ruta_larga(ruta), "rb") as fh:
        for bloque in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def _norm(direccion):
    return headers.direccion_normalizada(direccion) or (direccion or "").strip().lower()


# =========================================================================================
# Registro del store, SOLO LECTURA (CONTRATO §5.5)
# =========================================================================================

def uri_solo_lectura(ruta):
    r"""URI de SQLite en solo lectura: local `file:/C:/...`; UNC `file:////servidor/share/...` (autoridad
    VACÍA y la ruta empieza con `//`). Medido con sqlite 3.49.1 en Windows:
    `file://servidor/...` falla con "invalid uri authority" (SQLite solo acepta autoridad vacía o
    `localhost`) y con cinco barras no abre."""
    p = os.path.abspath(str(ruta))
    if p.startswith("\\\\"):
        return "file://" + urllib.parse.quote("//" + p[2:].replace("\\", "/"), safe="/:") + "?mode=ro"
    cuerpo = p.replace("\\", "/")
    if not cuerpo.startswith("/"):
        cuerpo = "/" + cuerpo
    return "file:" + urllib.parse.quote(cuerpo, safe="/:") + "?mode=ro"


@contextlib.contextmanager
def instantanea_registro(ruta):
    """(copia local, sha256) del registro: se lee y se hashea la MISMA copia. Leído por SMB página a página era
    lento (decenas de segundos un `count(*)`), y el SHA-256 se tomaba al final sobre el archivo vivo, que la
    ingesta viva del servidor puede haber reemplazado entretanto."""
    if not os.path.isfile(ruta):
        sys.exit(f"reconstruir.py: no existe el registro {ruta}")
    with tempfile.TemporaryDirectory(prefix="registro_") as d:
        copia = os.path.join(d, "registro.sqlite")
        shutil.copyfile(ruta, copia)
        yield copia, _sha256_archivo(copia)


def leer_registro(ruta):
    if not os.path.isfile(ruta):
        sys.exit(f"reconstruir.py: no existe el registro {ruta}")
    con = sqlite3.connect(uri_solo_lectura(ruta), uri=True)
    try:
        filas = []
        for clave, area, bucket, archivo, identidades, fuentes in con.execute(
                "SELECT clave, area, bucket, archivo, identidades, fuentes FROM mensajes ORDER BY clave"):
            filas.append({"clave": clave, "area": area, "bucket": bucket, "archivo": archivo,
                          "identidades": json.loads(identidades), "fuentes": json.loads(fuentes)})
        return filas
    finally:
        con.close()


def ruta_en_store(store, fila):
    partes = [p for p in re.split(r"[\\/]+", fila["archivo"] or "") if p]
    if not partes or any(p in (".", "..") for p in partes) or partes[-1] != f"{fila['clave']}.eml":
        raise ErrorFatal(f"el registro trae un `archivo` inválido para la clave {fila['clave']}")
    return os.path.join(str(store), *partes)


# =========================================================================================
# Nombres de carpeta: de Outlook al disco (reversible) y jerarquia real desde el censo
# =========================================================================================

_PROHIBIDOS = set('<>:"/\\|?*%')
_RESERVADOS = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def _pct(ch):
    return "".join(f"%{b:02X}" for b in ch.encode("utf-8"))


def nombre_fs(nombre):
    r"""Nombre de carpeta de Outlook -> nombre valido en Windows, REVERSIBLE con `nombre_outlook`: se
    codifica como %XX (UTF-8) solo lo que Windows no acepta (`<>:"/\|?*`, controles), el propio `%`, los
    espacios/puntos del borde (Windows los recorta) y la primera letra de un nombre reservado (CON, NUL…)."""
    if not nombre:
        raise ErrorFatal("una carpeta de Outlook sin nombre no se puede recrear")
    partes = [_pct(ch) if (ch in _PROHIBIDOS or ord(ch) < 32 or ord(ch) == 127) else ch for ch in nombre]
    i = len(partes) - 1
    while i >= 0 and partes[i] in (" ", "."):
        partes[i] = _pct(partes[i])
        i -= 1
    if partes[0] == " ":
        partes[0] = _pct(" ")
    if "".join(partes).split(".", 1)[0].rstrip(" ").upper() in _RESERVADOS:
        partes[0] = _pct(partes[0])
    salida = "".join(partes)
    if len(salida) > 255:
        raise ErrorFatal(f"el nombre de carpeta pasa de 255 caracteres en disco: {nombre[:40]!r}…")
    return salida


def nombre_outlook(nombre_en_disco):
    return urllib.parse.unquote(nombre_en_disco, encoding="utf-8", errors="strict")


def alinear_con_tar(ruta_outlook, carpeta_tar):
    """Niveles REALES de `ruta_outlook` guiados por la carpeta del tar (`readpst` cambia `/`, `\\` y `:`
    de un nombre por `_`, pero nunca junta ni parte niveles): None si no coinciden."""
    patron = "/".join("(" + "".join("[_/\\\\:]" if ch == "_" else re.escape(ch) for ch in nivel) + ")"
                      for nivel in carpeta_tar.split("/"))
    m = re.fullmatch(patron, ruta_outlook)
    return tuple(m.groups()) if m else None


class JerarquiaCenso:
    """Jerarquía de un store del censo (`mail arbol`). El censo escribe cada carpeta como la
    ruta de nombres unidos por `/`, así que un nombre con `/` no se distingue del separador. Se resuelve:
      1. con la guía del tar (conciliación): exacta para toda carpeta con mensajes y sus ancestros;
      2. si no, el padre es el PREFIJO MÁS LARGO que es otra carpeta del censo (una `/` que no deja a la
         izquierda una carpeta existente es parte del nombre).
    `problemas` junta lo que deja la jerarquía en duda (ruta repetida, fila ilegible, tar que no alinea)."""

    def __init__(self, store_censo, guia_tar=None):
        self.problemas = []
        self.filas = {}
        for c in store_censo.get("carpetas") or ():
            ruta, tipo = c.get("ruta"), c.get("tipo")
            if ruta is None or c.get("n") is None or (isinstance(tipo, str) and tipo.startswith("error")):
                self.problemas.append(f"el censo trae una carpeta ilegible ({ruta!r}): su subárbol no se "
                                      "puede recrear con certeza")
                continue
            if ruta in self.filas:
                self.problemas.append(f"el censo repite la ruta {ruta!r} (dos carpetas con el mismo texto)")
                continue
            self.filas[ruta] = c
        self.guia = {}
        for ruta, carpeta_tar in sorted((guia_tar or {}).items()):
            niveles = alinear_con_tar(ruta, carpeta_tar)
            if niveles is None:
                self.problemas.append(f"la carpeta del tar {carpeta_tar!r} no coincide nivel por nivel con "
                                      f"la de Outlook {ruta!r}")
                continue
            for i in range(1, len(niveles) + 1):
                parcial = niveles[:i]
                previo = self.guia.setdefault("/".join(parcial), parcial)
                if previo != parcial:
                    self.problemas.append(f"jerarquía ambigua para {'/'.join(parcial)!r}")
        self._conocidas = set(self.filas) | set(self.guia)
        self._memo = {}

    def conoce(self, ruta):
        return ruta in self._conocidas

    def resolucion(self, ruta):
        return "tar" if ruta in self.guia else ("censo" if ruta in self.filas else "texto")

    def niveles(self, ruta):
        if ruta in self._memo:
            return self._memo[ruta]
        if ruta in self.guia:
            res = self.guia[ruta]
        elif ruta in self.filas:
            prefijo = None
            for i, ch in enumerate(ruta):
                if ch == "/" and ruta[:i] in self._conocidas:
                    prefijo = ruta[:i]
            res = (ruta,) if prefijo is None else self.niveles(prefijo) + (ruta[len(prefijo) + 1:],)
        else:
            res = niveles_por_texto(ruta)
        self._memo[ruta] = res
        return res


def niveles_por_texto(ruta):
    """Sin censo que la resuelva: `/` = separador. Exacto para una carpeta del tar (readpst ya cambió la
    `/` de los nombres por `_`); para una ruta de Outlook con `/` en un nombre, NO (queda marcado)."""
    return tuple(p for p in (ruta or "").split("/") if p)


# =========================================================================================
# Huella de un .eml (la que `comparar` contrasta contra el PST regenerado)
# =========================================================================================

def huella_eml(datos):
    """(huella, clave recalculada). Misma normalización que la ingesta y que `outlook_read marcas`:
    Message-ID normalizado, fecha UTC al segundo, remitente y To+Cc en minúsculas (ordenados), huella del
    asunto (`outlook_read.asunto_sha1`), cantidad de adjuntos como la cuenta la clave de respaldo
    (≈ `Attachments.Count` de MAPI), la lista de adjuntos con nombre (`headers.adjuntos`) con su SHA-256 y la
    huella del cuerpo (`outlook_read.huella_cuerpo` del texto de `headers.texto_cuerpo_propio`): la del mensaje y
    la de cada mensaje adjunto del primer nivel (`cuerpos_adjuntos`, en orden).

    La CLAVE se recalcula con el asunto como lo decodifica la ingesta (`headers.decodificar`: no se toca, o no
    da la clave registrada); la huella `asunto_sha1` que se compara contra el PST, con el asunto como lo
    decodifica el cliente de `archivo.comparacion/1` (`decodificar_asunto`; sin comparación configurada,
    `headers.decodificar_como_cliente`). Además, solo si hacen falta:
    `asunto_convocatoria_sha1` (huellas del SUMMARY de cada VEVENT, decodificado: el asunto que Outlook le pone
    a una convocatoria) y `para_invalidas` (To/Cc mal escritos en el original, en forma compacta)."""
    msg = email.message_from_bytes(datos, policy=email.policy.compat32)
    mid = headers.normalizar_message_id(headers.valor_header(msg, "Message-ID"))
    de = headers.direccion_normalizada(headers.remitente(msg))
    para = [headers.direccion_normalizada(x) for x in headers.direcciones(msg, "To") + headers.direcciones(msg, "Cc")]
    fecha = ingerir._fecha_utc(headers.valor_header(msg, "Date"))
    asunto = headers.decodificar(msg.get("Subject"))
    n_adjuntos = ingerir._n_adjuntos_clave(msg)
    clave = ingerir._hash_clave(mid or ingerir.clave_respaldo(fecha, de, para, asunto, n_adjuntos))
    huella = {
        "message_id": mid, "fecha_utc": fecha, "de": de or None, "para": sorted(p for p in para if p),
        "asunto_sha1": asunto_sha1(_decodificar_asunto(msg.get("Subject"))), "n_adjuntos": n_adjuntos,
        "adjuntos": [{"nombre": x["nombre"], "bytes": x["bytes"], "sha256": x["sha256"]}
                     for x in headers.adjuntos(msg, con_sha256=True)],
        "cuerpo": huella_cuerpo(headers.texto_cuerpo_propio(msg)[1]),
        "cuerpos_adjuntos": [huella_cuerpo(headers.texto_cuerpo_propio(m)[1]) for m in headers.mensajes_adjuntos(msg)],
    }
    resumenes = headers.resumenes_calendario(msg)
    if resumenes:
        huella["asunto_convocatoria_sha1"] = sorted({asunto_sha1(resumen_legible(r)) for r in resumenes})
    invalidas = sorted(set(headers.segmentos_invalidos(msg, "To") + headers.segmentos_invalidos(msg, "Cc")))
    if invalidas:
        huella["para_invalidas"] = invalidas
    organizadores = []
    for valor in headers.valores_evento_calendario(msg, "ORGANIZER"):
        if valor.lower().startswith("mailto:"):
            organizadores.extend(headers.direcciones_de_texto(valor[7:]))
    if organizadores:
        huella["organizadores_calendario"] = sorted({headers.direccion_normalizada(x) for x in organizadores})
    alternativas = []
    for parte in headers._partes_cuerpo(msg):
        try:
            texto = (parte.get_payload(decode=True) or b"").decode(parte.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue  # sin evidencia legible no se reconoce una representación alternativa
        if parte.get_content_type() == "text/html":
            texto = headers.html_a_texto(texto)
        alternativas.append(dict(tipo=parte.get_content_type(), **huella_cuerpo(texto)))
    if len(alternativas) > 1:
        huella["cuerpos_alternativos"] = alternativas
    date_crudo = headers.valor_header(msg, "Date")
    if re.search(r" [+-]\d{2}$", date_crudo.strip()):
        # Date inválido (-05): Python lo toma por minutos, Outlook por horas. Solo para comparar,
        # sin cambiar fecha/clave/índice del mensaje archivado.
        huella["fecha_offset_abreviado"] = ingerir._fecha_utc(date_crudo.strip() + "00")
    return huella, clave


def _decodificar_asunto(valor):
    """El asunto como lo muestra el cliente de la comparación configurada (CONTRATO §5.13)."""
    comp = _comparacion(obligatoria=False)
    return headers.decodificar_como_cliente(valor) if comp is None else comp.decodificar_asunto(valor)


_RE_PALABRAS_CODIFICADAS = re.compile(r"\s*(=\?[^?\s]+\?[QqBb]\?[^?\s]*\?=\s*)+\Z")


def resumen_legible(resumen):
    """SUMMARY de una convocatoria como lo tiene que mostrar el cliente: si `readpst` lo dejó como palabras
    RFC 2047 sin decodificar ('=?utf-8?B?…?='), decodificado; si no, tal cual. (La misma prueba que
    `plugins/outlook/imap_local.es_palabra_codificada`: el motor no importa el plugin.)"""
    if bool(resumen) and bool(_RE_PALABRAS_CODIFICADAS.match(resumen)):
        return _decodificar_asunto(resumen.strip())
    return resumen


# =========================================================================================
# Árbol en disco
# =========================================================================================

class Arbol:
    """Nodos (tupla de niveles con nombres de Outlook) -> metadatos; ítems = (clave, nodo)."""

    def __init__(self):
        self.nodos = {}

    def nodo(self, niveles, **meta):
        for i in range(1, len(niveles) + 1):
            self.nodos.setdefault(niveles[:i], {"ruta": None, "tipo": None, "n_censo": None, "en_censo": False,
                                                "casilla": None, "n_arbol": 0})
        if niveles:
            n = self.nodos[niveles]
            for k, v in meta.items():
                if v is not None:
                    n[k] = v
        return niveles

    def asignar_disco(self, raiz_rel="arbol"):
        """Nombre en disco de cada nodo a crear; rehúsa si dos hermanos chocan en un NTFS (que no
        distingue mayúsculas): nunca se funden dos carpetas de Outlook en una."""
        crear = {n for n, m in self.nodos.items() if m["tipo"] in TIPOS_CORREO + ("casilla",) or m["n_arbol"]}
        for n in list(crear):
            for i in range(1, len(n)):
                crear.add(n[:i])
        vistos = {}
        for n in sorted(self.nodos):
            m = self.nodos[n]
            m["creada"] = n in crear
            m["fs"] = None
            if not m["creada"]:
                continue
            clave = (n[:-1], nombre_fs(n[-1]).casefold())
            if clave in vistos and vistos[clave] != n[-1]:
                raise ErrorFatal(f"dos carpetas hermanas chocan en disco (difieren solo en mayúsculas): "
                                 f"{vistos[clave]!r} y {n[-1]!r}")
            vistos[clave] = n[-1]
            m["fs"] = raiz_rel + "/" + "/".join(nombre_fs(x) for x in n)
        return sorted((n for n in crear), key=lambda n: (len(n), n))


def _escribir_verificado(ruta, datos, sha):
    with open(rutas.ruta_larga(ruta), "xb") as fh:
        fh.write(datos)
        fh.flush()
        os.fsync(fh.fileno())
    with open(rutas.ruta_larga(ruta), "rb") as fh:
        releido = hashlib.sha256(fh.read()).hexdigest()
    if releido != sha:
        raise ErrorFatal(f"la copia releída no coincide con el store: {ruta} (origen {sha[:16]}…, "
                         f"destino {releido[:16]}…)")


def preparar_destino(destino):
    d = os.path.abspath(destino)
    if rutas.es_remota(d):
        sys.exit(f"reconstruir.py: --destino tiene que ser una carpeta LOCAL (staging), no una ruta de red: {d}")
    if os.path.exists(d):
        if not os.path.isdir(d):
            sys.exit(f"reconstruir.py: --destino existe y no es una carpeta: {d}")
        if os.listdir(d):
            sys.exit(f"reconstruir.py: --destino ya existe y no está vacía: {d} (el árbol va a una carpeta NUEVA)")
    else:
        if not os.path.isdir(os.path.dirname(d)):
            sys.exit(f"reconstruir.py: no existe la carpeta madre de --destino: {os.path.dirname(d)} "
                     "(no se crea un árbol a ciegas)")
        os.mkdir(d)
    return d


def materializar(arbol, items, store, destino, filas_por_clave, huellas):
    """Crea las carpetas y copia cada `.eml` (uno por ítem), releyendo cada copia. `items`: lista de
    dicts con `clave` y `niveles` (se les agrega `archivo`, `bytes`, `sha256`). Completa `huellas`
    ({clave: (huella, clave recalculada)}) sin retener los bytes: un lote real pesa decenas de GB.
    Devuelve la cantidad de mensajes distintos copiados."""
    faltantes = []
    for clave in sorted({it["clave"] for it in items}):
        ruta = ruta_en_store(store, filas_por_clave[clave])
        if not os.path.isfile(rutas.ruta_larga(ruta)):
            faltantes.append({"clave": clave, "archivo": filas_por_clave[clave]["archivo"]})
    if faltantes:
        _json(os.path.join(destino, "faltantes.json"), faltantes)
        raise ErrorFatal(f"{len(faltantes)} .eml del registro no están en el store (primera clave "
                         f"{faltantes[0]['clave']}); lista completa en {os.path.join(destino, 'faltantes.json')}. "
                         "El árbol queda INCOMPLETO (sin manifiesto): no sirve para comparar.")
    os.mkdir(rutas.ruta_larga(os.path.join(destino, "arbol")))
    for n in arbol.asignar_disco():
        os.mkdir(rutas.ruta_larga(os.path.join(destino, *arbol.nodos[n]["fs"].split("/"))))
    por_clave = collections.defaultdict(list)
    for it in items:
        por_clave[it["clave"]].append(it)
    for clave in sorted(por_clave):
        origen = ruta_en_store(store, filas_por_clave[clave])
        try:
            with open(rutas.ruta_larga(origen), "rb") as fh:
                datos = fh.read()
        except FileNotFoundError:
            raise ErrorFatal(f"el .eml de la clave {clave} desapareció del store durante la copia") from None
        sha = hashlib.sha256(datos).hexdigest()
        for it in por_clave[clave]:
            rel = arbol.nodos[it["niveles"]]["fs"] + f"/{clave}.eml"
            _escribir_verificado(os.path.join(destino, *rel.split("/")), datos, sha)
            it.update(archivo=rel, bytes=len(datos), sha256=sha)
        if clave not in huellas:
            huellas[clave] = huella_eml(datos)
    return len(por_clave)


# =========================================================================================
# Cuadre (modo --lote con conciliación)
# =========================================================================================

def calcular_cuadre(conciliacion, obtenidos, lote, casilla):
    """Por carpeta del lote: esperado = tar_n − descartes con regla − duplicados colapsados en la misma
    carpeta, contra lo que salió en el árbol. Sin explicar = |diferencia| (sumado en valor absoluto: un
    sobrante no tapa un faltante). También exige la conciliación contra el censo en cero."""
    motivos, filas = [], []
    tot = collections.Counter()
    rutas_conc = set()
    for row in sorted(conciliacion.get("carpetas") or (), key=lambda r: r.get("censo_outlook_ruta") or r["carpeta"]):
        ruta = row.get("censo_outlook_ruta") or row["carpeta"]
        rutas_conc.add(ruta)
        tar_n = int(row.get("tar_n") or 0)
        descartes = {k: int(row.get(k) or 0) for k in DESCARTES}
        guardados, duplicados = int(row.get("guardados_nuevos") or 0), int(row.get("duplicados") or 0)
        colapsados = row.get("duplicados_misma_fuente")
        esperado = tar_n - sum(descartes.values()) - int(colapsados or 0)
        obtenido = obtenidos.get(ruta, 0)
        diferencia = obtenido - esperado
        motivos_fila = []
        resto = tar_n - sum(descartes.values()) - guardados - duplicados
        if resto:
            motivos_fila.append(f"la fila de la conciliación no suma: {resto} ítem(s) del tar sin una regla "
                                "que reconstruir.py conozca")
        if diferencia and colapsados is None and duplicados:
            motivos_fila.append("la conciliación no trae duplicados_misma_fuente (volver a correr el ensayo de "
                                "ingerir.py, que ya lo cuenta)")
        conc_sin = row.get("sin_explicar")
        if conc_sin:
            motivos_fila.append(f"la conciliación contra el censo tiene {conc_sin} sin explicar")
        filas.append({
            "carpeta_outlook": ruta, "carpeta_tar": row["carpeta"], "solo_en_censo": bool(row.get("solo_en_censo")),
            "tar_n": tar_n, "descartes": descartes, "guardados_nuevos": guardados, "duplicados": duplicados,
            "duplicados_misma_fuente": colapsados, "esperado": esperado, "obtenido": obtenido,
            "diferencia": diferencia, "sin_explicar": abs(diferencia), "conciliacion_sin_explicar": conc_sin,
            "motivos": motivos_fila,
        })
        tot["tar_n"] += tar_n
        tot["descartes"] += sum(descartes.values())
        tot["duplicados_misma_fuente"] += int(colapsados or 0)
        tot["esperado"] += esperado
        tot["obtenido"] += obtenido
        tot["sin_explicar"] += abs(diferencia)
        tot["conciliacion_sin_explicar"] += abs(int(conc_sin or 0))
    sobrantes = [{"carpeta_outlook": r, "obtenido": n} for r, n in sorted(obtenidos.items())
                 if r not in rutas_conc and n]
    for s in sobrantes:
        tot["obtenido"] += s["obtenido"]
        tot["sin_explicar"] += s["obtenido"]
    if sobrantes:
        motivos.append(f"{len(sobrantes)} carpeta(s) del árbol no están en la conciliación")
    if (conciliacion.get("totales") or {}).get("sin_explicar"):
        motivos.append(f"la conciliación tiene sin_explicar = {conciliacion['totales']['sin_explicar']} en total")
        tot["conciliacion_sin_explicar"] = max(tot["conciliacion_sin_explicar"],
                                               abs(int(conciliacion["totales"]["sin_explicar"])))
    n_mal = sum(1 for f in filas if f["sin_explicar"] or f["motivos"])
    if n_mal:
        motivos.append(f"{n_mal} carpeta(s) con ítems sin explicar o con observaciones")
    return {"lote": lote, "casilla": casilla, "carpetas": filas, "sobrantes": sobrantes,
            "totales": dict(sorted(tot.items())), "motivos": motivos}


# =========================================================================================
# arbol --lote
# =========================================================================================

def _cargar_json(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


def armar_lote(a, filas, cfg):
    lote = a.lote
    filtro = _norm(a.casilla) if a.casilla else None
    seleccion, casillas = [], set()
    for f in filas:
        carpetas = set()
        for fu in f["fuentes"] or ():
            if fu.get("lote") != lote or (filtro and _norm(fu.get("casilla")) != filtro):
                continue
            casillas.add(_norm(fu.get("casilla")))
            carpetas.add(fu.get("carpeta") or "")
        if carpetas:
            seleccion.append((f, sorted(carpetas)))
    if not seleccion:
        sys.exit(f"reconstruir.py: ninguna fila del registro tiene fuentes del lote {lote!r}"
                 + (f" y la casilla {a.casilla!r}" if filtro else ""))
    if len(casillas) != 1:
        sys.exit(f"reconstruir.py: el lote tiene fuentes de {len(casillas)} casillas: pasá --casilla")
    casilla = casillas.pop()

    conciliacion = _cargar_json(a.conciliacion) if a.conciliacion else None
    guia = {}
    if conciliacion is not None:
        if conciliacion.get("lote") != lote or _norm(conciliacion.get("casilla")) != casilla:
            sys.exit(f"reconstruir.py: --conciliacion es de otro lote o casilla ({conciliacion.get('lote')!r}, "
                     f"{conciliacion.get('casilla')!r})")
        for row in conciliacion.get("carpetas") or ():
            if not row.get("solo_en_censo"):
                guia[row.get("censo_outlook_ruta") or row["carpeta"]] = row["carpeta"]
    store_censo = ingerir.cargar_censo(a.censo[0], casilla)
    if store_censo.get("smtp") and _norm(store_censo["smtp"]) != casilla:
        sys.exit(f"reconstruir.py: --censo es de otra casilla ({store_censo['smtp']!r}, el lote es de {casilla!r})")
    jer = JerarquiaCenso(store_censo, guia)

    arbol = Arbol()
    for ruta, c in jer.filas.items():
        arbol.nodo(jer.niveles(ruta), ruta=ruta, tipo=c.get("tipo"), n_censo=c.get("n"), en_censo=True)
    items = []
    for f, carpetas in seleccion:
        for ruta in carpetas:
            niveles = jer.niveles(ruta)
            if not niveles:
                raise ErrorFatal(f"la clave {f['clave']} tiene una fuente del lote sin carpeta")
            arbol.nodo(niveles, ruta=ruta)
            arbol.nodos[niveles]["n_arbol"] += 1
            en_enviados = clasificar.es_enviados(ruta, cfg)
            items.append({"clave": f["clave"], "niveles": niveles, "ruta": ruta, "casilla": casilla,
                          "resolucion": jer.resolucion(ruta), "en_enviados": en_enviados})
    return {"modo": "lote", "lote": lote, "casilla": casilla, "items": items, "arbol": arbol,
            "problemas": list(jer.problemas), "conciliacion": conciliacion, "totales": {}}


# =========================================================================================
# arbol --sam
# =========================================================================================

def puede_leer(sam, rol, fila, padron, cache_cadenas):
    """lectores(M) del Modelo §3 contra el registro: Gerencia lee todo; Mandos Medios, lo colectivo; todos,
    lo de la cadena de cada participante. Un área dudosa (columna y ruta no dicen colectivo las dos) se
    trata como reservado: fail-closed."""
    if rol == modelo.ROL_DIRECCION:
        return True
    partes = [p for p in re.split(r"[\\/]+", fila.get("archivo") or "") if p]
    colectivo = fila.get("area") == "colectivo" and len(partes) > 1 and partes[1] == "colectivo"
    if rol == modelo.ROL_MANDO_MEDIO and colectivo:
        return True
    for p in fila.get("identidades") or ():
        if p not in cache_cadenas:
            cache_cadenas[p] = set(modelo.cadena(p, padron) or ())
        if sam in cache_cadenas[p]:
            return True
    return False


def _desde_utc(texto):
    if not texto:
        return None
    try:
        return datetime.datetime.strptime(texto, "%Y%m%d").strftime("%Y-%m-%dT00:00:00Z")
    except ValueError:
        sys.exit(f"reconstruir.py: --desde tiene que ser AAAAMMDD (fecha válida), no {texto!r}")


def armar_sam(a, filas, cfg, store):
    padron = modelo.cargar_padron(a.padron)
    sam = a.sam
    if sam not in padron["_personas"]:
        sys.exit(f"reconstruir.py: --sam {sam!r} no es una persona del padrón")
    rol = vistas.rol_de(sam, padron)
    alcance = "todo_lo_visible" if a.todo_lo_visible else "solo_mias"
    desde = _desde_utc(a.desde)

    jerarquias = {}
    for ruta_censo in a.censo or ():
        for store_censo in _cargar_json(ruta_censo):
            smtp = _norm(store_censo.get("smtp"))
            if smtp and modelo.identidad_de(smtp, padron) == sam:
                if smtp in jerarquias:
                    sys.exit(f"reconstruir.py: dos --censo traen la casilla {smtp!r}: pasá uno solo por casilla")
                jerarquias[smtp] = JerarquiaCenso(store_censo)

    conteo = collections.Counter(filas_registro=len(filas))
    cache = {}
    candidatas = []
    for f in filas:
        if not puede_leer(sam, rol, f, padron, cache):
            conteo["no_visibles"] += 1
            continue
        if alcance == "solo_mias" and sam not in (f.get("identidades") or ()):
            conteo["visibles_no_propios"] += 1
            continue
        fuentes_x = sorted({(_norm(fu.get("casilla")), fu.get("carpeta") or "") for fu in f["fuentes"] or ()
                            if modelo.identidad_de(fu.get("casilla") or "", padron) == sam})
        candidatas.append((f, fuentes_x))

    # Las fechas y el remitente salen del .eml: se leen antes de armar el árbol (lectura, no copia).
    filas_por_clave = {f["clave"]: f for f, _ in candidatas}
    faltantes = [f["clave"] for f, _ in candidatas
                 if not os.path.isfile(rutas.ruta_larga(ruta_en_store(store, f)))]
    if faltantes:
        raise ErrorFatal(f"{len(faltantes)} .eml del registro no están en el store (primera clave {faltantes[0]})")
    arbol = Arbol()
    for casilla, jer in sorted(jerarquias.items()):
        arbol.nodo((casilla,), tipo="casilla", casilla=casilla)
        for ruta, c in jer.filas.items():
            arbol.nodo((casilla,) + jer.niveles(ruta), ruta=ruta, tipo=c.get("tipo"), n_censo=c.get("n"),
                       en_censo=True, casilla=casilla)
    items, huellas = [], {}
    for f, fuentes_x in candidatas:
        with open(rutas.ruta_larga(ruta_en_store(store, filas_por_clave[f["clave"]])), "rb") as fh:
            datos = fh.read()
        h, clave_calc = huella_eml(datos)
        if desde and (not h["fecha_utc"] or h["fecha_utc"] < desde):
            conteo["sin_fecha" if not h["fecha_utc"] else "anteriores_a_desde"] += 1
            continue
        huellas[f["clave"]] = (h, clave_calc)
        if fuentes_x:
            for casilla, ruta in fuentes_x:
                jer = jerarquias.get(casilla)
                niveles = (casilla,) + (jer.niveles(ruta) if jer else niveles_por_texto(ruta))
                resolucion = jer.resolucion(ruta) if jer else "texto"
                arbol.nodo((casilla,), tipo="casilla", casilla=casilla)
                arbol.nodo(niveles, ruta=ruta, casilla=casilla)
                arbol.nodos[niveles]["n_arbol"] += 1
                items.append({"clave": f["clave"], "niveles": niveles, "ruta": ruta, "casilla": casilla,
                              "resolucion": resolucion, "en_enviados": clasificar.es_enviados(ruta, cfg)})
        else:
            es_remitente = bool(h["de"]) and modelo.identidad_de(h["de"], padron) == sam
            carpeta = ENVIADOS if es_remitente else RECIBIDOS
            niveles = arbol.nodo((carpeta,), ruta=carpeta, tipo="correo")
            arbol.nodos[niveles]["n_arbol"] += 1
            items.append({"clave": f["clave"], "niveles": niveles, "ruta": carpeta, "casilla": None,
                          "resolucion": "sin_fuente_propia", "en_enviados": carpeta == ENVIADOS})
    problemas = [f"{c}: {p}" for c, j in sorted(jerarquias.items()) for p in j.problemas]
    return {"modo": "sam", "sam": sam, "rol": rol, "alcance": alcance, "desde": a.desde, "items": items,
            "arbol": arbol, "problemas": problemas, "conciliacion": None, "padron": padron,
            "huellas_previas": huellas, "totales": dict(conteo), "padron_hash": padron.get("hash")}


# =========================================================================================
# arbol (los dos modos)
# =========================================================================================

def cmd_arbol(a):
    if bool(a.lote) == bool(a.sam):
        sys.exit("reconstruir.py arbol: elegí un modo -- --lote o --sam (uno solo)")
    if a.lote:
        if not a.censo or len(a.censo) != 1:
            sys.exit("reconstruir.py arbol --lote: hace falta UN --censo (el censo_outlook.json del lote)")
        if a.padron or a.todo_lo_visible or a.solo_mias or a.desde:
            sys.exit("reconstruir.py arbol --lote: --padron/--solo-mias/--todo-lo-visible/--desde son del modo --sam")
    else:
        if not a.padron:
            sys.exit("reconstruir.py arbol --sam: hace falta --padron (padron_correo.json congelado)")
        if a.casilla or a.conciliacion:
            sys.exit("reconstruir.py arbol --sam: --casilla/--conciliacion son del modo --lote")
    if not os.path.isdir(a.store):
        sys.exit(f"reconstruir.py: --store no existe: {a.store}")
    cfg = clasificar.cargar_clasificacion(a.clasificacion or config.valor("clasificacion.ruta"))
    with instantanea_registro(a.registro) as (copia, registro_sha256):
        filas = leer_registro(copia)
    destino = preparar_destino(a.destino)

    plan = armar_lote(a, filas, cfg) if a.lote else armar_sam(a, filas, cfg, a.store)
    arbol, items = plan["arbol"], plan["items"]
    filas_por_clave = {f["clave"]: f for f in filas}
    # Huellas: una por clave (el .eml es el mismo en todas sus carpetas), más lo que depende de la carpeta.
    huellas = dict(plan.get("huellas_previas") or {})
    n_mensajes = materializar(arbol, items, a.store, destino, filas_por_clave, huellas)
    claves_distintas = sorted(c for c, (_h, calc) in huellas.items() if calc != c)
    padron = plan.get("padron")
    esperado, manifiesto = [], []
    for it in sorted(items, key=lambda x: (x["niveles"], x["clave"])):
        h, _calc = huellas[it["clave"]]
        if plan["modo"] == "lote" or it["casilla"]:
            remitente_es_dueno = bool(h["de"]) and h["de"] == it["casilla"]
        else:
            remitente_es_dueno = bool(h["de"]) and modelo.identidad_de(h["de"], padron) == plan["sam"]
        carpeta = {"ruta": it["ruta"], "niveles": list(it["niveles"]), "casilla": it["casilla"]}
        esperado.append(dict(h, clave=it["clave"], carpeta=carpeta, en_enviados=it["en_enviados"],
                             remitente_es_dueno=remitente_es_dueno,
                             es_enviado=it["en_enviados"] or remitente_es_dueno))
        manifiesto.append({"clave": it["clave"], "carpeta_outlook": dict(carpeta, resolucion=it["resolucion"]),
                           "archivo": it["archivo"], "bytes": it["bytes"], "sha256": it["sha256"]})

    nodos = [{"niveles": list(n), "ruta": m["ruta"], "casilla": m["casilla"], "tipo": m["tipo"],
              "n_censo": m["n_censo"], "en_censo": m["en_censo"], "n_arbol": m["n_arbol"],
              "creada": m["creada"], "fs": m["fs"]} for n, m in sorted(arbol.nodos.items())]
    por_texto = sum(1 for it in items if it["resolucion"] == "texto")
    cabecera = {"modo": plan["modo"], "registro": {"archivo": os.path.abspath(a.registro),
                                                   "sha256": registro_sha256},
                "store": str(a.store)}
    if plan["modo"] == "lote":
        cabecera.update(lote=plan["lote"], casilla=plan["casilla"])
    else:
        cabecera.update(sam=plan["sam"], rol=plan["rol"], alcance=plan["alcance"], desde=plan["desde"],
                        padron_hash=plan["padron_hash"])
    totales = dict(plan["totales"], items=len(items), mensajes=n_mensajes,
                   carpetas_creadas=sum(1 for n in nodos if n["creada"]),
                   carpetas_vacias=sum(1 for n in nodos if n["creada"] and not n["n_arbol"]),
                   niveles_por_texto=por_texto, claves_distintas=len(claves_distintas))
    _json(os.path.join(destino, "manifiesto.json"),
          dict(cabecera, items=manifiesto, totales=totales, problemas=plan["problemas"],
               claves_distintas=claves_distintas))
    _json(os.path.join(destino, "carpetas.json"), dict(cabecera, carpetas=nodos))
    _json(os.path.join(destino, "esperado.json"), dict(cabecera, items=esperado))

    etiqueta = f"lote {plan['lote']!r} · casilla {plan['casilla']}" if plan["modo"] == "lote" else \
        f"--sam {plan['sam']} ({plan['rol']}) · {plan['alcance']}" + (f" · desde {plan['desde']}" if plan["desde"] else "")
    print(f"Árbol regenerado: {etiqueta}")
    print(f"  ítems: {len(items)} ({n_mensajes} mensajes) en {totales['carpetas_creadas']} carpetas "
          f"({totales['carpetas_vacias']} vacías) · cada .eml releído en destino = SHA-256 del store")
    if plan["modo"] == "sam":
        print("  " + " · ".join(f"{k}: {v}" for k, v in sorted(plan["totales"].items())))
    rc = 0
    for p in plan["problemas"]:
        print(f"  !! {p}")
    if plan["problemas"]:
        rc = 1 if plan["modo"] == "lote" else rc
    if por_texto:
        print(f"  !! {por_texto} ítem(s) con la carpeta partida por '/' sin censo que la confirme "
              "(un nombre con '/' quedaría en dos niveles): pasá el --censo de esa casilla")
    if claves_distintas:
        print(f"  !! {len(claves_distintas)} .eml del store no dan la clave con la que están registrados "
              f"(primera {claves_distintas[0]})")
        rc = 1 if plan["modo"] == "lote" else rc

    if plan["conciliacion"] is not None:
        obtenidos = collections.Counter(it["ruta"] for it in items)
        cuadre = calcular_cuadre(plan["conciliacion"], obtenidos, plan["lote"], plan["casilla"])
        cuadre["modo"] = "lote"
        cuadre["conciliacion"] = {"archivo": os.path.abspath(a.conciliacion), "sha256": _sha256_archivo(a.conciliacion)}
        cuadre["registro"] = cabecera["registro"]
        cuadre["manifiesto_sha256"] = _sha256_archivo(os.path.join(destino, "manifiesto.json"))
        if plan["problemas"]:
            cuadre["motivos"].append(f"{len(plan['problemas'])} problema(s) de jerarquía del censo")
        if por_texto:
            cuadre["motivos"].append(f"{por_texto} ítem(s) sin carpeta confirmada por el censo o el tar")
        if claves_distintas:
            cuadre["motivos"].append(f"{len(claves_distintas)} .eml no dan su clave registrada")
        cuadre["verde"] = not cuadre["motivos"] and cuadre["totales"].get("sin_explicar", 0) == 0 \
            and cuadre["totales"].get("conciliacion_sin_explicar", 0) == 0
        _json(os.path.join(destino, "cuadre.json"), cuadre)
        t = cuadre["totales"]
        print(f"Cuadre: {'VERDE' if cuadre['verde'] else 'NO CUADRA'} · tar {t.get('tar_n', 0)} − descartes "
              f"{t.get('descartes', 0)} − colapsados {t.get('duplicados_misma_fuente', 0)} = esperado "
              f"{t.get('esperado', 0)} · obtenido {t.get('obtenido', 0)} · sin explicar {t.get('sin_explicar', 0)} "
              f"· conciliación sin explicar {t.get('conciliacion_sin_explicar', 0)}")
        malas = [f for f in cuadre["carpetas"] if f["sin_explicar"] or f["motivos"]]
        for f in malas[:20]:
            print(f"  !! {f['carpeta_outlook']}: esperado {f['esperado']} · obtenido {f['obtenido']}"
                  + (f" · {'; '.join(f['motivos'])}" if f["motivos"] else ""))
        for s in cuadre["sobrantes"][:20]:
            print(f"  !! {s['carpeta_outlook']}: {s['obtenido']} ítem(s) fuera de la conciliación")
        if not cuadre["verde"]:
            rc = 1
    elif plan["modo"] == "lote":
        print("  (sin --conciliacion: no hay cuadre, y sin cuadre en verde `pst_copiar.py borrar` rehúsa)")
    print(f"  \U0001F4C1 {destino}")
    return rc


# =========================================================================================
# El árbol como entrada de pst / comparar / aprobar
# =========================================================================================

ARBOL_JSON = ("manifiesto.json", "carpetas.json", "esperado.json")
PST_JSON, COMPARACION_JSON, HUELLAS_JSON = "pst.json", "comparacion.json", "huellas_pst.json"
APROBACION_JSON = pst_copiar.APROBACION
#: Las iniciales de quien aprueba (`aprobacion.formato_iniciales`, siempre la cadena entera: `.match` con `\Z`).
_INICIALES = re.compile("(?:" + config.valor("aprobacion.formato_iniciales", "[A-Z]{2,4}") + r")\Z")
_PROHIBIDOS_ARCHIVO = set('<>:"/\\|?*')


def _ahora_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _leer_largo(ruta):
    with open(rutas.ruta_larga(ruta), "rb") as fh:
        return fh.read()


def cargar_arbol(arbol_dir):
    """La salida de `arbol` (manifiesto, carpetas, esperado y, si está, cuadre) con el SHA-256 de cada json."""
    d = os.path.abspath(arbol_dir)
    if not os.path.isdir(d):
        sys.exit(f"reconstruir.py: --arbol no existe: {d}")
    datos = {"dir": d, "sha": {}}
    for nombre in ARBOL_JSON:
        ruta = os.path.join(d, nombre)
        if not os.path.isfile(ruta):
            sys.exit(f"reconstruir.py: falta {nombre} en {d} (¿es la salida de `reconstruir.py arbol`?)")
        datos[nombre.split(".")[0]] = _cargar_json(ruta)
        datos["sha"][nombre] = _sha256_archivo(ruta)
    ruta_cuadre = os.path.join(d, "cuadre.json")
    datos["cuadre"] = _cargar_json(ruta_cuadre) if os.path.isfile(ruta_cuadre) else None
    if datos["cuadre"] is not None:
        datos["sha"]["cuadre.json"] = _sha256_archivo(ruta_cuadre)
    return datos


def _cabecera(datos):
    man = datos["manifiesto"]
    cab = {"modo": man.get("modo")}
    for k in ("lote", "casilla", "sam", "rol", "alcance", "desde"):
        if man.get(k) is not None:
            cab[k] = man[k]
    return cab


def _etiqueta(datos):
    man = datos["manifiesto"]
    return f"lote {man.get('lote')!r}" if man.get("modo") == "lote" else f"--sam {man.get('sam')}"


def validar_arbol(datos):
    """Lo que tiene que cumplir un árbol para regenerarse: los tres json de la misma corrida, sin problemas de
    jerarquía ni claves distintas y, en modo lote, `cuadre.json` en verde y atado a ESTE manifiesto."""
    man = datos["manifiesto"]
    problemas = []
    for nombre in ("carpetas", "esperado"):
        otro = datos[nombre]
        if any(otro.get(k) != man.get(k) for k in ("modo", "lote", "sam")):
            problemas.append(f"{nombre}.json es de otra corrida que manifiesto.json")
    if man.get("problemas"):
        problemas.append(f"el manifiesto trae {len(man['problemas'])} problema(s) de jerarquía")
    if (man.get("totales") or {}).get("claves_distintas"):
        problemas.append("hay .eml del store que no dan su clave registrada")
    if man.get("modo") == "lote":
        cuadre = datos["cuadre"]
        if cuadre is None:
            problemas.append("modo lote sin cuadre.json: correr `arbol --lote … --conciliacion …`")
        else:
            problemas += [f"cuadre.json {e}" for e in pst_copiar.validar_cuadre(cuadre, man.get("lote"))]
            if cuadre.get("manifiesto_sha256") != datos["sha"]["manifiesto.json"]:
                problemas.append("cuadre.json es de otro manifiesto.json (el árbol cambió después del cuadre)")
    return problemas


def _dir_local(ruta, opcion):
    d = os.path.abspath(ruta)
    if rutas.es_remota(d):
        sys.exit(f"reconstruir.py: {opcion} tiene que ser una carpeta LOCAL (el PST se arma en staging), no {d}")
    if not os.path.isdir(d):
        sys.exit(f"reconstruir.py: {opcion} no existe: {d} (no se crea un árbol a ciegas)")
    return d


def _espacio(carpeta, necesario, que):
    """Rehúsa antes de empezar si la unidad de `carpeta` no tiene `necesario` bytes libres."""
    libre = shutil.disk_usage(carpeta).free
    if libre < necesario:
        raise ErrorFatal(f"no hay espacio para {que} en {carpeta}: libres {libre / 1e9:.1f} GB, hacen falta "
                         f"~{necesario / 1e9:.1f} GB")
    return libre


def _sha_pst(ruta):
    """(bytes, SHA-256) del archivo de datos regenerado. Lo usan `comparar` y el destino que lo regenera."""
    try:
        return os.path.getsize(ruta), _sha256_archivo(ruta)
    except PermissionError:
        raise ErrorFatal(f"el PST está bloqueado (¿montado en Outlook? RemoveStore no suelta el lock hasta cerrar "
                         f"Outlook): {ruta}") from None


def _bloqueado(ruta):
    try:
        with open(ruta, "r+b"):
            return False
    except PermissionError:
        return True
    except FileNotFoundError:
        return False


# =========================================================================================
# comparar: huellas del cliente vs esperado.json / carpetas.json
# =========================================================================================

def _dir(valor):
    """(dirección normalizada o None, hubo que limpiarla). Mismo parser que la ingesta sobre el `.eml`
    (`headers.direcciones_de_texto` + `direccion_normalizada`), aplicado a lo que Outlook guardó."""
    crudo = (valor or "").strip().lower()
    if not crudo:
        return None, False
    ext = headers.direcciones_de_texto(crudo)
    if not ext:
        return None, True
    norm = headers.direccion_normalizada(ext[0]) or None
    return norm, norm != crudo


def _dirs(valores):
    out, limpiadas = set(), False
    for v in valores or ():
        d, lim = _dir(v)
        limpiadas |= lim
        if d:
            out.add(d)
    return out, limpiadas


def clave_desde_huella(p):
    """Clave del registro recalculada del lado PST con las MISMAS funciones que la ingesta: SHA-256 del Message-ID
    normalizado o de la clave de respaldo (fecha UTC + de + para + asunto_sha1 + n_adjuntos). Como en
    `ingerir.indexar_marcas`, el asunto_sha1 ya calculado se inyecta en su lugar de la clave."""
    mid = headers.normalizar_message_id(p.get("message_id"))
    if mid:
        return ingerir._hash_clave(mid)
    de = _dir(p.get("de"))[0]
    para = sorted(_dirs(p.get("para"))[0])
    partes = ingerir.clave_respaldo(p.get("fecha_utc"), de, para, "", p.get("n_adjuntos") or 0).split("|")
    partes[3] = p.get("asunto_sha1") or ""
    return ingerir._hash_clave("|".join(partes))


def _firma(x):
    return (_dir(x.get("de"))[0] or "", tuple(sorted(_dirs(x.get("para"))[0])),
            tuple(sorted(a.get("sha256") or "" for a in x.get("adjuntos") or ())))


def _prioridad_mid(e, p):
    """Un MID puede identificar varios envíos: elegir la misma firma antes del orden del PST.
    Los desvíos se siguen comparando después; esto no los perdona ni fusiona ítems."""
    fechas = {e.get("fecha_utc"), e.get("fecha_offset_abreviado")}
    if e.get("fecha_utc") is not None:
        fechas.discard(None)
    return (p.get("fecha_utc") not in fechas,
            p.get("asunto_sha1") != e.get("asunto_sha1"),
            _dir(p.get("de"))[0] != _dir(e.get("de"))[0],
            _firma(p) != _firma(e))


def emparejar(esps, psts):
    """Empareja los ítems de UNA carpeta: 1) Message-ID; 2) clave de respaldo (lo que no tiene Message-ID);
    3) (asunto_sha1, fecha) con la misma cantidad en los dos lados; 4) la pasada propia del cliente
    (`comparacion.emparejar_extra`; en Outlook, una convocatoria por su SUMMARY y su fecha); 5) sin fecha en el
    .eml: asunto único en los dos lados. Devuelve (pares [(i_esp, i_pst, método)], esperados libres, pst libres)."""
    comp = _comparacion()
    pares, libres_e, libres_p = [], set(range(len(esps))), set(range(len(psts)))

    def tomar(ie, ip, metodo):
        pares.append((ie, ip, metodo))
        libres_e.discard(ie)
        libres_p.discard(ip)

    orden_p = sorted(libres_p, key=lambda i: (psts[i].get("fecha_utc") or "", i))
    por_mid = collections.defaultdict(list)
    for ip in orden_p:
        mid = headers.normalizar_message_id(psts[ip].get("message_id"))
        if mid:
            por_mid[mid].append(ip)
    for ie in sorted(libres_e, key=lambda i: (esps[i].get("fecha_utc") or "", i)):
        mid = headers.normalizar_message_id(esps[ie].get("message_id"))
        if mid and por_mid.get(mid):
            ip = min(por_mid[mid], key=lambda i: (_prioridad_mid(esps[ie], psts[i]), i))
            por_mid[mid].remove(ip)
            tomar(ie, ip, "message_id")

    por_clave = collections.defaultdict(list)
    for ip in sorted(libres_p):
        por_clave[clave_desde_huella(psts[ip])].append(ip)
    for ie in sorted(libres_e):
        if esps[ie].get("message_id"):
            continue
        cands = [ip for ip in por_clave.get(esps[ie]["clave"], ()) if ip in libres_p]
        if len(cands) == 1:
            tomar(ie, cands[0], "clave_respaldo")

    grupos_e, grupos_p = collections.defaultdict(list), collections.defaultdict(list)
    for ie in libres_e:
        if esps[ie].get("fecha_utc"):
            grupos_e[(esps[ie]["asunto_sha1"], esps[ie]["fecha_utc"])].append(ie)
    for ip in libres_p:
        grupos_p[(psts[ip].get("asunto_sha1"), psts[ip].get("fecha_utc"))].append(ip)
    for k in sorted(grupos_e):
        ge, gp = grupos_e[k], grupos_p.get(k, [])
        if len(ge) == len(gp):
            for ie, ip in zip(sorted(ge, key=lambda i: (_firma(esps[i]), i)), sorted(gp, key=lambda i: (_firma(psts[i]), i))):
                tomar(ie, ip, "asunto_fecha")

    # la pasada del cliente (CONTRATO §2.3, `emparejar_extra`), antes de la de «sin fecha», como siempre
    for ie, ip, metodo in comp.emparejar_extra(esps, psts, set(libres_e), set(libres_p)):
        if ie in libres_e and ip in libres_p:
            tomar(ie, ip, metodo)

    sin_fecha = collections.defaultdict(list)
    for ie in libres_e:
        if not esps[ie].get("fecha_utc"):
            sin_fecha[esps[ie]["asunto_sha1"]].append(ie)
    por_asunto = collections.defaultdict(list)
    for ip in libres_p:
        por_asunto[psts[ip].get("asunto_sha1")].append(ip)
    for sha, ge in sorted(sin_fecha.items()):
        gp = por_asunto.get(sha, [])
        if len(ge) == 1 and len(gp) == 1:
            tomar(ge[0], gp[0], "asunto_sin_fecha")
    return pares, sorted(libres_e), sorted(libres_p)


def cuerpo_distinto(n_eml, n_pst):
    """None si los cuerpos (palabras) se corresponden; 'vacio' si uno está vacío y el otro no (o el PST no se pudo
    leer: None); 'largo' si los largos son muy distintos (`cuerpo_ratio` y `cuerpo_dif_min` de la comparación)."""
    comp = _comparacion()
    if n_pst is None:
        return None if not n_eml else "vacio"
    if (n_eml == 0) != (n_pst == 0):
        return "vacio"
    menor, mayor = sorted((n_eml, n_pst))
    if mayor and menor < comp.cuerpo_ratio * mayor and mayor - menor > comp.cuerpo_dif_min:
        return "largo"
    return None


def comparar_huellas(esperado_items, carpetas_nodos, huellas, excepciones=None):
    """PST (huellas de `outlook_read.huellas`) contra `esperado.json` y `carpetas.json`. Verde solo si no queda
    ningún desvío sin regla ni sin excepción APROBADA, ninguna carpeta con otro conteo (incluidas las vacías) y
    las huellas no tienen errores. Lo que difiere por el cliente lo dice la comparación configurada
    (`verificar_par`, `carpetas_sistema`, `reglas`). `excepciones`: las filas ya validadas de `cargar_excepciones` (una por
    clave + carpeta + campo; solo cubre ese desvío). Sin contenido: claves, huellas y nombres de carpeta."""
    comp = _comparacion()
    descripciones = _reglas()
    sistema_cliente = set(comp.carpetas_sistema())
    esp_por, pst_por = collections.defaultdict(list), collections.defaultdict(list)
    for e in esperado_items:
        esp_por[tuple(e["carpeta"]["niveles"])].append(e)
    for p in huellas.get("items") or ():
        pst_por[tuple(p["carpeta"])].append(p)
    detalle, reglas, desvios, metodos = [], collections.Counter(), collections.Counter(), collections.Counter()
    pares_total = 0
    no_leidos = 0
    faltan_e, sobran_p = [], []
    exc = {(x["clave"], tuple(x["carpeta"]), x["campo"]): x for x in excepciones or ()}
    exc_usadas, exc_pendientes = set(), set()

    def anotar(campo, regla, carpeta, e=None, p=None):
        fila = {"tipo": "regla" if regla else "desvio", "campo": campo, "regla": regla, "carpeta": list(carpeta),
                "clave": e["clave"] if e else None}
        if p is not None and e is None:
            fila["pst"] = {"message_id": p.get("message_id"), "fecha_utc": p.get("fecha_utc"),
                           "asunto_sha1": p.get("asunto_sha1")}
        k = (e["clave"], tuple(carpeta), campo) if e and not regla else None
        if k in exc:
            if exc[k].get("aprobado_por"):
                fila.update(tipo="excepcion", aprobado_por=exc[k]["aprobado_por"])
                exc_usadas.add(k)
                detalle.append(fila)
                return
            fila["excepcion_pendiente"] = True
            exc_pendientes.add(k)
        detalle.append(fila)
        (reglas if regla else desvios)[regla or campo] += 1

    for carpeta in sorted(set(esp_por) | set(pst_por)):
        esps, psts = esp_por.get(carpeta, []), pst_por.get(carpeta, [])
        pares, libres_e, libres_p = emparejar(esps, psts)
        for ie, ip, metodo in pares:
            metodos[metodo] += 1
            pares_total += 1
            no_leidos += psts[ip].get("leido") is False
            for campo, regla in comp.verificar_par(esps[ie], psts[ip]):
                anotar(campo, regla, carpeta, esps[ie])
        faltan_e += [(carpeta, esps[i]) for i in libres_e]
        sobran_p += [(carpeta, psts[i]) for i in libres_p]

    # lo que quedó suelto: ¿está en OTRA carpeta? (mismo Message-ID) -> desvío de carpeta, no faltante+sobrante
    por_mid = collections.defaultdict(list)
    for k, (carpeta, p) in enumerate(sobran_p):
        mid = headers.normalizar_message_id(p.get("message_id"))
        if mid:
            por_mid[mid].append(k)
    usados_p, restantes_e = set(), []
    for carpeta, e in faltan_e:
        mid = headers.normalizar_message_id(e.get("message_id"))
        cands = [k for k in por_mid.get(mid, ()) if k not in usados_p] if mid else []
        if cands:
            elegido = min(cands, key=lambda k: (_prioridad_mid(e, sobran_p[k][1]), k))
            usados_p.add(elegido)
            anotar("carpeta", None, carpeta, e)
        else:
            restantes_e.append((carpeta, e))
    for carpeta, e in restantes_e:
        anotar("faltante", None, carpeta, e)
    for k, (carpeta, p) in enumerate(sobran_p):
        if k not in usados_p:
            anotar("sobrante", None, carpeta, None, p)

    esperado_c = {tuple(c["niveles"]): c["n_arbol"] for c in carpetas_nodos if c.get("creada")}
    pst_c = {tuple(c["niveles"]): c for c in huellas.get("carpetas") or ()}
    filas = []
    for niv in sorted(set(esperado_c) | set(pst_c)):
        esp, pc = esperado_c.get(niv), pst_c.get(niv)
        obt = None if pc is None else pc.get("n")
        if esp is None:
            sistema = len(niv) == 1 and niv[0] in sistema_cliente
            if not obt and (pc.get("por_defecto") or sistema):
                estado = "por_defecto"
                anotar("carpeta_extra", "carpeta_por_defecto_pst", niv)
            else:
                estado = "sobrante"
                anotar("carpeta_sobrante", None, niv)
        elif pc is None:
            estado = "faltante"
            anotar("carpeta_faltante", None, niv)
        elif obt != esp:
            estado = "conteo"
            anotar("conteo_carpeta", None, niv)
        else:
            estado = "ok"
        filas.append({"niveles": list(niv), "esperado": esp, "obtenido": obt, "estado": estado})

    errores = len(huellas.get("errores") or ())
    motivos = []
    if errores:
        motivos.append(f"las huellas del PST tienen {errores} error(es) de lectura")
    sin_cuerpo_e = sum(1 for e in esperado_items if "cuerpo" not in e)
    sin_cuerpo_p = sum(1 for p in huellas.get("items") or () if "cuerpo" not in p)
    if sin_cuerpo_e:
        motivos.append(f"{sin_cuerpo_e} ítem(s) de esperado.json sin huella del cuerpo (anterior al chequeo): "
                       "`reconstruir.py esperado --arbol … --aplicar` y volver a comparar")
    if sin_cuerpo_p:
        motivos.append(_texto("reconstruir.huellas_sin_cuerpo",
                              "{n} ítem(s) de las huellas del PST sin huella del cuerpo (un cliente anterior): "
                              "volver a tomarlas", n=sin_cuerpo_p))
    if sum(desvios.values()):
        motivos.append(f"{sum(desvios.values())} desvío(s) sin regla")
    if exc_pendientes:
        motivos.append(f"{len(exc_pendientes)} desvío(s) con una excepción preparada SIN aprobar (aprobado_por vacío)")
    return {
        "verde": not motivos,
        "excepciones_uso": {"aplicadas": len(exc_usadas), "pendientes": len(exc_pendientes),
                            "sin_uso": [{"clave": k[0], "carpeta": list(k[1]), "campo": k[2]}
                                        for k in sorted(set(exc) - exc_usadas - exc_pendientes)]},
        "totales": {"esperados": len(esperado_items), "en_pst": len(huellas.get("items") or ()),
                    "emparejados": pares_total, "faltantes": desvios["faltante"], "sobrantes": desvios["sobrante"],
                    "carpeta_distinta": desvios["carpeta"], "desvios": sum(desvios.values()),
                    "con_regla": sum(reglas.values()), "excepciones": len(exc_usadas), "no_leidos": no_leidos,
                    "errores_huellas": errores, "sin_huella_cuerpo": sin_cuerpo_e + sin_cuerpo_p,
                    "carpetas": len(filas), "carpetas_ok": sum(1 for f in filas if f["estado"] in ("ok", "por_defecto"))},
        "metodos": dict(sorted(metodos.items())),
        "desvios": dict(sorted(desvios.items())),
        "reglas": dict(sorted(reglas.items())),
        "reglas_descripcion": {k: descripciones[k] for k in sorted(reglas)},
        "carpetas": filas,
        "detalle": detalle,
        "motivos": motivos,
    }


def cargar_excepciones(ruta, datos):
    """`--excepciones`: desvíos que quien aprueba acepta uno por uno (CONTRATO §5.15). Cada fila se ata al ítem
    del árbol por la clave del registro, la carpeta y el SHA-256 del `.eml` del manifiesto, y cubre UN campo.
    Rehúsa (ErrorFatal) un archivo de otro lote o una fila que no corresponde a este árbol: una excepción
    nunca se aplica a ciegas. Devuelve (filas, sha256 del archivo)."""
    try:
        doc = _cargar_json(ruta)
    except (OSError, ValueError) as e:
        raise ErrorFatal(f"--excepciones no se puede leer: {ruta} ({e})") from None
    man = datos["manifiesto"]
    problemas = []
    if doc.get("lote") != man.get("lote"):
        problemas.append(f"es de otro lote ({doc.get('lote')!r})")
    sha_item = {(it["clave"], tuple(it["carpeta_outlook"]["niveles"])): it["sha256"] for it in man["items"]}
    filas, vistas = doc.get("excepciones"), set()
    if not isinstance(filas, list) or not filas:
        problemas.append("no trae una lista 'excepciones' con al menos una fila")
        filas = []
    for i, x in enumerate(filas, 1):
        k = (x.get("clave"), tuple(x.get("carpeta") or ()))
        if k not in sha_item:
            problemas.append(f"fila {i}: la clave no está en esa carpeta del árbol")
        elif x.get("sha256_eml") != sha_item[k]:
            problemas.append(f"fila {i}: sha256_eml no es el del .eml del árbol")
        if not x.get("campo") or not str(x.get("motivo") or "").strip():
            problemas.append(f"fila {i}: falta campo o motivo")
        if x.get("aprobado_por") is not None and not _INICIALES.match(str(x["aprobado_por"])):
            problemas.append(f"fila {i}: aprobado_por son iniciales (2 a 4 mayúsculas) o null (pendiente)")
        if (k, x.get("campo")) in vistas:
            problemas.append(f"fila {i}: repetida")
        vistas.add((k, x.get("campo")))
    if problemas:
        raise ErrorFatal(f"--excepciones {ruta}: " + "; ".join(problemas))
    return filas, _sha256_archivo(ruta)


def _imprimir_comparacion(comp):
    t = comp["totales"]
    descripciones = _reglas()
    print(f"Comparación: {'VERDE' if comp['verde'] else 'ROJO'} · esperados {t['esperados']} · en el PST {t['en_pst']} "
          f"· emparejados {t['emparejados']} ({', '.join(f'{k} {v}' for k, v in comp['metodos'].items()) or '-'})")
    print(f"  carpetas: {t['carpetas_ok']}/{t['carpetas']} con el conteo esperado (vacías incluidas)")
    for k, v in comp["desvios"].items():
        print(f"  !! desvío {k}: {v}")
    for k, v in comp["reglas"].items():
        print(f"  regla {k}: {v} -- {descripciones[k]}")
    uso = comp.get("excepciones_uso") or {}
    if comp.get("excepciones"):
        print(f"  excepciones ({comp['excepciones']['archivo']}): {uso.get('aplicadas', 0)} aplicada(s) · "
              f"{uso.get('pendientes', 0)} sin aprobar · {len(uso.get('sin_uso') or ())} sin uso")
        for f in comp["detalle"]:
            if f["tipo"] == "excepcion" or f.get("excepcion_pendiente"):
                print(f"    {'aprobada por ' + f['aprobado_por'] if f['tipo'] == 'excepcion' else '!! SIN APROBAR'}: "
                      f"{f['campo']} · clave {f['clave']} · {'/'.join(f['carpeta'])!r}")
    if t["errores_huellas"]:
        print(f"  !! {t['errores_huellas']} error(es) al leer el PST")
    malas = [f for f in comp["carpetas"] if f["estado"] not in ("ok", "por_defecto")]
    for f in malas[:20]:
        print(f"  !! carpeta {'/'.join(f['niveles'])!r}: {f['estado']} (esperado {f['esperado']}, en el PST "
              f"{f['obtenido']})")


def cmd_comparar(a):
    datos = cargar_arbol(a.arbol)
    pst = os.path.abspath(a.pst)
    if not os.path.isfile(pst):
        sys.exit(f"reconstruir.py comparar: no existe el PST {pst}")
    excepciones, exc_info = None, None
    if a.excepciones:                       # se valida ANTES de montar nada: una excepción mal atada corta acá
        ruta_exc = os.path.abspath(a.excepciones)
        excepciones, sha_exc = cargar_excepciones(ruta_exc, datos)
        exc_info = {"archivo": ruta_exc, "sha256": sha_exc, "filas": len(excepciones),
                    "aprobadas": sum(1 for x in excepciones if x.get("aprobado_por"))}
    n_bytes, sha = _sha_pst(pst)
    copia_info = None
    if a.huellas:
        origen, ruta_huellas = "archivo", os.path.abspath(a.huellas)
        h = _cargar_json(ruta_huellas)
    else:
        dest = puntos.exigir("destino", _destino(), "huellas")
        origen, ruta_huellas = dest.origen_huellas, os.path.join(datos["dir"], HUELLAS_JSON)
        referencia = {"archivo": pst, "bytes": n_bytes, "sha256": sha}
        h = dest.huellas(referencia, a, progreso=print)
        copia_info = referencia.get("copia_de_trabajo")
        _json(ruta_huellas, h)
    comp = dict(_cabecera(datos), **comparar_huellas(datos["esperado"]["items"], datos["carpetas"]["carpetas"], h,
                                                     excepciones))
    comp.update(generado=_ahora_iso(), pst={"archivo": pst, "bytes": n_bytes, "sha256": sha}, excepciones=exc_info,
                huellas={"origen": origen, "archivo": ruta_huellas, "sha256": _sha256_archivo(ruta_huellas),
                         "items": len(h.get("items") or ()), "carpetas": len(h.get("carpetas") or ())},
                arbol={"dir": datos["dir"], "esperado_sha256": datos["sha"]["esperado.json"],
                       "carpetas_sha256": datos["sha"]["carpetas.json"],
                       "cuadre_sha256": datos["sha"].get("cuadre.json")},
                copia_de_trabajo=copia_info)
    _json(os.path.join(datos["dir"], COMPARACION_JSON), comp)
    _imprimir_comparacion(comp)
    if copia_info and not copia_info["borrada"]:
        print(f"  (la copia de trabajo sigue montada/bloqueada hasta cerrar Outlook: {copia_info['archivo']})")
    print(f"  \U0001F4C4 {os.path.join(datos['dir'], COMPARACION_JSON)}")
    return 0 if comp["verde"] else 1


EXCEPCIONES_JSON = "excepciones.json"
# No se exceptúa lo que falta, sobra o cambió de carpeta: no es un par (.eml, ítem del PST) que difiere, se resuelve.
_NO_EXCEPTUABLES = frozenset({"faltante", "sobrante", "carpeta", "carpeta_sobrante", "carpeta_faltante",
                              "conteo_carpeta"})
_MOTIVO_CAMPO = {
    "adjuntos": "el PST no trae, por SHA-256, adjuntos que el .eml del store sí tiene",
    "cuerpo": "el largo del cuerpo difiere entre el .eml del store y el PST",
    "cuerpo_adjunto": "el cuerpo de un mensaje adjunto difiere de largo entre el .eml y el PST",
    "destinatarios": "los destinatarios normalizados difieren entre el .eml y el PST",
    "remitente": "el remitente normalizado difiere entre el .eml y el PST",
    "asunto": "la huella del asunto difiere entre el .eml y el PST",
    "fecha": "la fecha difiere entre el .eml y el PST",
}


def _evidencia_pares(esperado_items, huellas, claves):
    """{(clave, carpeta): evidencia} de los pares con desvío, en conteos (palabras, adjuntos, clase del PST; sin
    contenido). Vuelve a emparejar solo las carpetas involucradas, con la misma función que `comparar`."""
    carpetas = {niv for _, niv in claves}
    esp_por, pst_por = collections.defaultdict(list), collections.defaultdict(list)
    for e in esperado_items:
        if tuple(e["carpeta"]["niveles"]) in carpetas:
            esp_por[tuple(e["carpeta"]["niveles"])].append(e)
    for p in huellas.get("items") or ():
        if tuple(p["carpeta"]) in carpetas:
            pst_por[tuple(p["carpeta"])].append(p)
    ev = {}
    for niv in carpetas:
        esps, psts = esp_por[niv], pst_por[niv]
        for ie, ip, metodo in emparejar(esps, psts)[0]:
            e, p = esps[ie], psts[ip]
            if (e["clave"], niv) in claves:
                ev[(e["clave"], niv)] = {
                    "emparejado_por": metodo, "clase_pst": p.get("clase"),
                    "palabras_eml": (e.get("cuerpo") or {}).get("palabras"),
                    "palabras_pst": (p.get("cuerpo") or {}).get("palabras"),
                    "adjuntos_eml": len(e.get("adjuntos") or ()), "adjuntos_pst": p.get("n_adjuntos")}
    return ev


def cmd_excepciones(a):
    """Arma `excepciones.json` desde la `comparacion.json` del árbol: una fila por desvío de un par (clave +
    carpeta + campo, atada al SHA-256 del .eml del manifiesto), con su evidencia en conteos y el motivo del
    chequeo humano (`--motivo`). `--aprobado-por` firma TODAS las filas que salen (el OK de quien aprueba;
    `--campo` acota a los campos que aprobó); sin él quedan pendientes y `comparar` sigue en rojo. Lo que falta,
    sobra o cambió de carpeta no se exceptúa. Ensayo sin --aplicar; con --aplicar el archivo previo queda al
    lado como `excepciones.anterior.<sha12>.json`. Después: `comparar --excepciones`."""
    datos = cargar_arbol(a.arbol)
    ruta_comp = os.path.join(datos["dir"], COMPARACION_JSON)
    if not os.path.isfile(ruta_comp):
        sys.exit(f"reconstruir.py excepciones: falta {COMPARACION_JSON} en {datos['dir']}: correr `comparar` antes")
    comp, sha_comp = _cargar_json(ruta_comp), _sha256_archivo(ruta_comp)
    if (comp.get("arbol") or {}).get("esperado_sha256") != datos["sha"]["esperado.json"]:
        raise ErrorFatal("comparacion.json es de otro esperado.json: volver a correr comparar")
    if a.aprobado_por and not _INICIALES.match(a.aprobado_por):
        raise ErrorFatal("--aprobado-por son las iniciales (2 a 4 mayúsculas) de quien dio el OK")
    if not a.motivo.strip():
        raise ErrorFatal("--motivo: cómo fue el chequeo humano que respalda las excepciones (sin contenido de correo)")
    sha_item = {(it["clave"], tuple(it["carpeta_outlook"]["niveles"])): it["sha256"]
                for it in datos["manifiesto"]["items"]}
    elegidas, quedan = [], collections.Counter()
    for f in comp.get("detalle") or ():
        if f.get("tipo") not in ("desvio", "excepcion"):     # una excepción ya usada se vuelve a firmar
            continue
        if f["campo"] in _NO_EXCEPTUABLES or not f.get("clave") or (a.campo and f["campo"] not in a.campo):
            quedan[f["campo"]] += 1
            continue
        elegidas.append(f)
    claves = {(f["clave"], tuple(f["carpeta"])) for f in elegidas}
    ruta_h = (comp.get("huellas") or {}).get("archivo")
    ev = (_evidencia_pares(datos["esperado"]["items"], _cargar_json(ruta_h), claves)
          if ruta_h and os.path.isfile(ruta_h) else {})
    fecha = _ahora_iso() if a.aprobado_por else None
    filas = [{"clave": f["clave"], "carpeta": list(f["carpeta"]), "campo": f["campo"],
              "sha256_eml": sha_item.get((f["clave"], tuple(f["carpeta"]))),
              "motivo": f"{_MOTIVO_CAMPO.get(f['campo'], 'desvío ' + f['campo'])}. {a.motivo.strip()}",
              "evidencia": ev.get((f["clave"], tuple(f["carpeta"])), {}),
              "aprobado_por": a.aprobado_por, "fecha_aprobacion": fecha} for f in elegidas]
    doc = {"lote": datos["manifiesto"].get("lote"), "comparacion_sha256": sha_comp, "excepciones": filas}

    por_campo = collections.Counter(x["campo"] for x in filas)
    print(f"Excepciones: {_etiqueta(datos)} · {len(filas)} fila(s) en {len(claves)} ítem(s) · "
          f"{'firmadas por ' + a.aprobado_por if a.aprobado_por else 'PENDIENTES (sin --aprobado-por)'}")
    for k, v in sorted(por_campo.items()):
        print(f"  {k}: {v}")
    for k, v in sorted(quedan.items()):
        print(f"  !! no se exceptúa {k}: {v} (sigue en rojo hasta resolverlo)")
    if not filas:
        print("  nada que exceptuar")
        return 1
    ruta = os.path.join(datos["dir"], EXCEPCIONES_JSON)
    with tempfile.TemporaryDirectory() as tmp:          # se valida igual que la va a leer `comparar`
        prueba = os.path.join(tmp, EXCEPCIONES_JSON)
        _json(prueba, doc)
        cargar_excepciones(prueba, datos)
    if not a.aplicar:
        print(f"ENSAYO: no se escribió nada. Con --aplicar -> {ruta}")
        return 0
    if os.path.exists(ruta):
        anterior = os.path.join(datos["dir"], f"excepciones.anterior.{_sha256_archivo(ruta)[:12]}.json")
        if os.path.exists(anterior):
            raise ErrorFatal(f"ya existe {anterior}: no se pisa")
        os.replace(ruta, anterior)
        print(f"  el anterior quedó en {anterior}")
    _json(ruta, doc)
    if _cargar_json(ruta) != json.loads(json.dumps(doc)):
        raise ErrorFatal(f"{ruta} no relee igual")
    print(f"  escrito y releído: {ruta}")
    print(f"  siguiente: comparar --excepciones \"{ruta}\"")
    return 0


_CAMPOS_DEL_ARBOL = ("clave", "carpeta", "en_enviados", "remitente_es_dueno", "es_enviado")


def cmd_esperado(a):
    """Recalcula `esperado.json` desde los `.eml` del árbol (cada uno releído contra el SHA-256 del manifiesto)
    cuando cambia `huella_eml`, sin volver a leer el store ni tocar manifiesto, carpetas ni cuadre. Lo que
    depende de la carpeta (en_enviados, remitente_es_dueno) se conserva. Ensayo sin --aplicar; con --aplicar
    el anterior queda al lado como `esperado.anterior.<sha12>.json`. Una comparación hecha con el anterior
    deja de servir para `aprobar` (ata el SHA-256 de esperado.json)."""
    datos = cargar_arbol(a.arbol)
    por_item = {(it["clave"], tuple(it["carpeta_outlook"]["niveles"])): it for it in datos["manifiesto"]["items"]}
    viejos = datos["esperado"]["items"]
    nuevos, problemas, cache, cambios = [], [], {}, collections.Counter()
    for e in viejos:
        it = por_item.get((e["clave"], tuple(e["carpeta"]["niveles"])))
        if it is None:
            problemas.append(f"el ítem {e['clave']} de esperado.json no está en el manifiesto")
            continue
        if e["clave"] not in cache:
            crudo = _leer_largo(os.path.join(datos["dir"], *it["archivo"].split("/")))
            if hashlib.sha256(crudo).hexdigest() != it["sha256"]:
                problemas.append(f"el .eml de {e['clave']} no es el del manifiesto")
                continue
            cache[e["clave"]] = huella_eml(crudo)
        h, calc = cache[e["clave"]]
        if calc != e["clave"]:
            problemas.append(f"el .eml de {e['clave']} no da su clave registrada")
            continue
        nuevo = dict(h, **{k: e[k] for k in _CAMPOS_DEL_ARBOL if k in e})
        for k in sorted(set(nuevo) | set(e)):
            if nuevo.get(k) != e.get(k):
                cambios[k] += 1
        nuevos.append(nuevo)
    if len(nuevos) != len(viejos) or len(viejos) != len(por_item):
        problemas.append(f"esperado.json ({len(viejos)}) y el manifiesto ({len(por_item)}) no tienen los mismos ítems")
    print(f"esperado.json desde el árbol ({_etiqueta(datos)}): {len(nuevos)} ítem(s), {len(cache)} .eml releídos")
    print("  campos que cambian: " + (", ".join(f"{k} {v}" for k, v in sorted(cambios.items())) or "ninguno"))
    for p in problemas[:20]:
        print(f"  !! {p}")
    if problemas:
        print("NO se escribe esperado.json.")
        return 1
    if not a.aplicar:
        print("ENSAYO: no se escribió nada. Repetir con --aplicar.")
        return 0
    if not cambios:
        print("  sin cambios: esperado.json queda como está")
        return 0
    ruta = os.path.join(datos["dir"], "esperado.json")
    anterior = os.path.join(datos["dir"], f"esperado.anterior.{datos['sha']['esperado.json'][:12]}.json")
    if os.path.exists(anterior):
        raise ErrorFatal(f"ya existe {anterior}: no se pisa")
    os.replace(ruta, anterior)
    _json(ruta, dict(datos["esperado"], items=nuevos))
    if _cargar_json(ruta)["items"] != nuevos:
        raise ErrorFatal("esperado.json escrito no relee igual")
    print(f"  esperado.json reescrito y releído (el anterior: {anterior}); volver a correr `comparar`")
    return 0


# =========================================================================================
# aprobar: el gate 2 de `pst_copiar.py borrar`
# =========================================================================================

def cmd_aprobar(a):
    dest = _destino()
    if not dest.origen_huellas:          # un destino sin huellas (el árbol solo) no aprueba
        raise NoAplica("archivo.destino", "huellas", puntos.nombre_configurado("destino"))
    datos = cargar_arbol(a.arbol)
    man = datos["manifiesto"]
    if man.get("modo") != "lote":
        sys.exit("reconstruir.py aprobar: es del modo --lote (el gate de `pst_copiar.py borrar` de un lote)")
    lote = man["lote"]
    if datos["cuadre"] is None:
        sys.exit(f"reconstruir.py aprobar: falta cuadre.json en {datos['dir']}")
    ruta_comp = os.path.join(datos["dir"], COMPARACION_JSON)
    if not os.path.isfile(ruta_comp):
        sys.exit(f"reconstruir.py aprobar: falta {COMPARACION_JSON} en {datos['dir']}: correr `comparar` antes")
    comp, sha_comp = _cargar_json(ruta_comp), _sha256_archivo(ruta_comp)
    sha_cuadre = datos["sha"]["cuadre.json"]
    problemas = [f"cuadre.json {e}" for e in pst_copiar.validar_cuadre(datos["cuadre"], lote)]
    if comp.get("verde") is not True:
        problemas.append("comparacion.json no está en verde")
    if (comp.get("huellas") or {}).get("origen") != dest.origen_huellas:
        problemas.append("la comparación no tomó las huellas del PST por COM (un --huellas de archivo no aprueba)")
    if comp.get("modo") != "lote" or comp.get("lote") != lote:
        problemas.append("comparacion.json es de otro lote")
    arbol = comp.get("arbol") or {}
    if arbol.get("esperado_sha256") != datos["sha"]["esperado.json"]:
        problemas.append("comparacion.json es de otro esperado.json")
    if arbol.get("cuadre_sha256") != sha_cuadre:
        problemas.append("comparacion.json es de otro cuadre.json")
    exc = comp.get("excepciones")
    if exc:                                  # la aprobación ata también las excepciones que usó la comparación
        try:
            if _sha256_archivo(exc["archivo"]) != exc["sha256"]:
                problemas.append("el archivo de excepciones cambió desde que se comparó: volver a correr comparar")
        except OSError:
            problemas.append(f"no se puede releer el archivo de excepciones {exc['archivo']}")
        for f in comp.get("detalle") or ():
            if f.get("tipo") == "excepcion":
                print(f"  excepción aprobada por {f['aprobado_por']}: {f['campo']} · clave {f['clave']} · "
                      f"{'/'.join(f['carpeta'])!r} (revisarla en el chequeo humano)")
    pst = os.path.abspath(a.pst)
    if os.path.normcase(pst) != os.path.normcase((comp.get("pst") or {}).get("archivo") or ""):
        problemas.append("--pst no es el PST que se comparó")
    sha, n_bytes = None, None
    if not os.path.isfile(pst):
        problemas.append(f"no existe el PST {pst}")
    elif _bloqueado(pst):
        problemas.append("el PST sigue bloqueado por Outlook (RemoveStore no suelta el lock): cerrá Outlook y repetí")
    else:
        n_bytes, sha = os.path.getsize(pst), _sha256_archivo(pst)
        if sha != (comp.get("pst") or {}).get("sha256"):
            problemas.append("el PST cambió desde que se comparó (¿se abrió en Outlook? para el chequeo humano se "
                             "abre una COPIA): volver a correr comparar")
    # Un destino vivo (una casilla, no un archivo cerrado) puede cambiar después de comparar: el suyo lo vuelve a mirar.
    reverificar = getattr(dest, "verificar_antes_de_aprobar", None)
    if reverificar is not None and not problemas and comp.get("verde") is True:
        problemas.extend(reverificar({"archivo": pst}, datos, comp, a))
    doc = {"lote": lote, "pst_regenerado_sha256": sha, "aprobado_por": a.aprobado_por, "fecha": _ahora_iso(),
           "comparar": "verde" if comp.get("verde") is True else "rojo", "cuadre_sha256": sha_cuadre,
           "pst_regenerado": pst, "pst_regenerado_bytes": n_bytes, "comparacion_sha256": sha_comp,
           "excepciones": ({"archivo": exc["archivo"], "sha256": exc["sha256"],
                            "aplicadas": (comp.get("excepciones_uso") or {}).get("aplicadas", 0)} if exc else None)}
    if a.nota:                               # cómo fue el chequeo humano (sin contenido): queda en el gate
        doc["nota"] = a.nota.strip()
    destino = os.path.join(datos["dir"], APROBACION_JSON)
    print(f"Aprobación de la regeneración: lote {lote!r}")
    print(f"  PST {pst} · sha256 {sha or '?'} · comparación {doc['comparar']} · cuadre {sha_cuadre[:16]}…")
    if not a.aprobado_por:
        for p in problemas:
            print(f"  !! {p}")
        print(textos.t("reconstruir.aprobar_ensayo"))
        return 1 if problemas else 0
    if not _INICIALES.match(a.aprobado_por):
        problemas.append("--aprobado-por son las iniciales (2 a 4 mayúsculas) de quien dio el OK humano")
    if os.path.exists(destino) and not a.reemplazar:
        problemas.append(f"ya existe {APROBACION_JSON} (--reemplazar para escribir otra)")
    problemas += [f"aprobación {e}" for e in pst_copiar.validar_aprobacion(doc, lote, sha_cuadre)
                  if not any(e in p for p in problemas)]
    for p in problemas:
        print(f"  !! {p}")
    if problemas:
        print("NO se escribe la aprobación.")
        return 1
    _json(destino, doc)
    releida = _cargar_json(destino)
    errores = pst_copiar.validar_aprobacion(releida, lote, sha_cuadre)
    if errores:
        raise ErrorFatal(f"la aprobación escrita no valida: {errores}")
    print(f"  aprobación escrita y releída (la exige `pst_copiar.py borrar --trabajo \"{datos['dir']}\"`)")
    print(f"  \U0001F4C4 {destino}")
    return 0


# =========================================================================================
# main: los verbos del motor y los del destino, en el orden de siempre
# =========================================================================================

#: El orden de los subverbos en la ayuda (CONTRATO §2.3, `destino.verbos`): uno reservado para cada verbo de destino
#: conocido. Un verbo de destino sin lugar reservado va al final.
ORDEN_VERBOS = ("arbol", "pst", "comparar", "excepciones", "esperado", "aprobar", "imap")


def _parser_arbol(sub):
    p = sub.add_parser("arbol", help="árbol .eml + manifiesto + carpetas + huellas (+ cuadre del lote)")
    p.add_argument("--registro", required=True, help="registro.sqlite del store (se abre en solo lectura)")
    p.add_argument("--store", required=True, help=_texto("reconstruir.ayuda_store",
                                                         "raíz del archivo (UNC o local) para leer los .eml"))
    p.add_argument("--destino", required=True, help="carpeta LOCAL nueva (o vacía) para el árbol")
    p.add_argument("--lote", help="modo lote: el lote a regenerar")
    p.add_argument("--casilla", help="modo lote: solo las fuentes de esta casilla (si el lote trae más de una)")
    p.add_argument("--censo", action="append",
                   help=_texto("reconstruir.ayuda_censo",
                               "censo_outlook.json (mail arbol): uno en modo lote; opcional y repetible en --sam"))
    p.add_argument("--conciliacion", help="modo lote: conciliacion.json del lote -> cuadre.json")
    p.add_argument("--sam", help="modo persona: SAM del padrón")
    p.add_argument("--padron", help="modo persona: padron_correo.json congelado")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--solo-mias", action="store_true", help="modo persona (default): donde X es participante")
    g.add_argument("--todo-lo-visible", action="store_true", help="modo persona: todo lo que X lee")
    p.add_argument("--desde", help="modo persona: AAAAMMDD (UTC); deja afuera lo anterior y lo sin fecha")
    p.add_argument("--clasificacion", default=CLASIFICACION_DEFAULT,
                   help=_texto("reconstruir.ayuda_clasificacion",
                               "clasificacion.json (carpetas de Enviados; default: la de la configuración, "
                               "clasificacion.ruta)"))


def _parser_comparar(sub):
    p = sub.add_parser("comparar", help="PST regenerado vs esperado.json y carpetas.json -> comparacion.json")
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol`")
    p.add_argument("--pst", required=True, help="el PST regenerado (se hashea; se monta una COPIA)")
    p.add_argument("--cerrar-outlook", action="store_true",
                   help="si Outlook corre con otro perfil, lo cierra (solo sin ventanas de mail abiertas) y al final lo reabre")
    p.add_argument("--copia-dir", help="carpeta LOCAL para la copia de trabajo que se monta (default: la del PST)")
    p.add_argument("--huellas", help=_texto("reconstruir.ayuda_huellas",
                                            "huellas ya tomadas (`mail huellas --json`) en vez de pedírselas al "
                                            "cliente: no aprueba"))
    p.add_argument("--excepciones", help=_texto("reconstruir.ayuda_excepciones",
                                                "excepciones.json: desvíos que quien aprueba acepta uno por uno (solo "
                                                "cuentan las filas con aprobado_por); `aprobar` ata su SHA-256"))


def _parser_excepciones(sub):
    p = sub.add_parser("excepciones", help="excepciones.json desde comparacion.json (ensayo sin --aplicar)")
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol` (ahí está comparacion.json)")
    p.add_argument("--motivo", required=True, help="cómo fue el chequeo humano que las respalda (sin contenido de correo)")
    p.add_argument("--campo", action="append", help="solo los desvíos de este campo (repetible; default: todos)")
    p.add_argument("--aprobado-por", help="iniciales de quien dio el OK en el chat: firma todas las filas")
    p.add_argument("--aplicar", action="store_true", help="escribe (el previo queda como excepciones.anterior.*.json)")


def _parser_esperado(sub):
    p = sub.add_parser("esperado", help="recalcula esperado.json desde los .eml del árbol (ensayo sin --aplicar)")
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol`")
    p.add_argument("--aplicar", action="store_true", help="escribe (el anterior queda como esperado.anterior.*.json)")


def _parser_aprobar(sub):
    p = sub.add_parser("aprobar", help="aprobacion_regeneracion.json tras el OK humano (ensayo sin --aprobado-por)")
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol` (ahí están cuadre y comparacion)")
    p.add_argument("--pst", required=True, help="el PST regenerado que se comparó")
    p.add_argument("--aprobado-por", help="iniciales de quien dio el OK humano (sin esto: ensayo)")
    p.add_argument("--nota", help="cómo fue el chequeo humano (p. ej. «por muestreo de 4 mails»): se guarda en la "
                                  "aprobación; sin contenido de correo")
    p.add_argument("--reemplazar", action="store_true", help="reescribe una aprobación existente")


#: Los verbos del motor: nombre -> (armar el parser, nombre de la función que corre).
VERBOS_MOTOR = {
    "arbol": (_parser_arbol, "cmd_arbol"),
    "comparar": (_parser_comparar, "cmd_comparar"),
    "excepciones": (_parser_excepciones, "cmd_excepciones"),
    "esperado": (_parser_esperado, "cmd_esperado"),
    "aprobar": (_parser_aprobar, "cmd_aprobar"),
}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        dest = _destino()
        del_destino = dict(dest.verbos)
    except (ConfigError, ExtensionError) as e:
        print(f"reconstruir.py: {e}", file=sys.stderr)
        return codigo_de(e)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    verbos = {}
    for nombre in ORDEN_VERBOS + tuple(n for n in del_destino if n not in ORDEN_VERBOS):
        if nombre in VERBOS_MOTOR:
            armar, correr = VERBOS_MOTOR[nombre]
            correr = globals()[correr]
        elif nombre in del_destino:
            armar, correr = del_destino[nombre]
        else:
            continue
        armar(sub)
        verbos[nombre] = correr

    a, sobrantes = ap.parse_known_args(argv)
    if sobrantes:
        ap.error(f"argumentos no reconocidos: {' '.join(sobrantes)}")
    errores_destino = tuple(getattr(dest, "errores", ()))
    try:
        return verbos[a.cmd](a)
    except ErrorFatal as e:
        print(f"reconstruir.py: ERROR -- {e}", file=sys.stderr)
        return 2
    except errores_destino as e:
        print(f"reconstruir.py {a.cmd}: ERROR -- {e}", file=sys.stderr)
        return 2
    except ArchivoError as e:
        codigo = codigo_de(e)
        if codigo is None:
            raise
        print(f"reconstruir.py {a.cmd}: {e}", file=sys.stderr)
        return codigo


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())
