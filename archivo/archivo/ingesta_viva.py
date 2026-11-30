r"""ingesta_viva.py - la ingesta DESATENDIDA de la captura viva: lotes de la casilla de archivo -> store del archivo.

`backfill` usa el mismo motor para un tar de PST en una base aislada: conserva su dueño, censo, marcas y
carpetas excluidas; usa referencias al tar en lugar de guardar los cuerpos en RAM. No aprueba la regeneración
ni borra PST. Se ejecuta con el servicio pausado durante la ventana del lote.

La corre el servicio de la instalación, después de la captura. Por cada lote de captura con mensajes pendientes
(bitácora propia, `nucleo/bitacora.py`), en orden:

  1. `ingerir.ingerir` con el padrón congelado que llega con el deploy, los metadatos de `meta/` (los da el proveedor
     de `captura`: veredicto del antispam y sobre del servidor de correo; lo que todavía no los tiene queda pendiente
     hasta `--pendiente-horas`) y solo los mensajes pendientes del lote. Una dirección propia sin identidad queda
     fail-closed (reservado) y se avisa.
  2. ACL de los buckets que se van a escribir, ANTES del primer `.eml` (`acl_smb.py`: las mismas ACE que `acl.py`, por
     SMB, releídas), si el proveedor de `permisos` abre un cliente SMB. Un grupo que no existe no se agrega (solo la
     dirección lo lee) y la identidad va a `identidades_sin_grupo` para que alguien corra `grupos`. La ingesta NO
     crea grupos ni toca el directorio. Con `permisos = ninguno` no hay cliente y este paso no hace nada.
  3. `ingerir.aplicar_store`: los `.eml`, `_cuarentena` y el registro publicado.
  4. Al final de todos los lotes: índices y vistas INCREMENTALES (`vistas.publicar_incremental`), con la ACE de
     cada vista nueva puesta antes de copiarle nada; la bitácora con la huella releída de cada mensaje en el
     store (lo que `captura.py purgar` vuelve a verificar antes de borrar de la casilla).
  5. Cuadre registro = índice (`vistas.cuadre_indice`, con el lock). Completo al empezar y al final, salvo que la
     huella del store (registro, shards vigentes y `current.json`) sea la del último cuadre verde del día: ahí vale
     ese. Uno completo por día como mínimo. Un lote cuyos pendientes siguen sin metadatos y sin vencer no se reabre.
  6. `estado_ingesta.json` en la base (lo lee el monitor): {"generado", "ok", "lotes_ingeridos", "mensajes",
     "cuarentena", "malware", "sin_explicar", "identidades_sin_grupo", "indice", "error", ...} (CONTRATO §5.10).

Un escritor a la vez: todo pasa con `_log\ingesta.lock` tomado (`nucleo/lock_store.py`). Si lo tiene otro (el
backfill de una PC) la corrida se saltea y lo dice (`omitida`); si el lock es viejo (> 6 h) es error, nunca se roba.

Ningún mail se pierde ni se duplica entre corridas: un mensaje sale de 'pendiente' en la bitácora recién cuando
su lote quedó aplicado y los índices publicados; el diario de la corrida (`ingesta/corrida/`) guarda lo que hay
que publicar ANTES de escribir el store, así que una corrida cortada se completa al arrancar la siguiente; y lo
que se reprocesa cae como duplicado contra el registro (mismo archivo, misma fuente), nunca como copia nueva.

Uso:
    python -m archivo ingesta-viva correr [--aplicar]
    python -m archivo ingesta-viva lock estado|tomar|liberar [--forzar] --store <raíz del archivo>
    python -m archivo ingesta-viva indice verificar --store <raíz>
    python -m archivo ingesta-viva indice reparar --store "<raíz>" --padron "<padron_correo.json congelado>" [--aplicar]
    python -m archivo ingesta-viva registro verificar --store <raíz>
    python -m archivo ingesta-viva registro reparar --store "<raíz>" --padron "<padron_correo.json>" [--aplicar]
    python -m archivo ingesta-viva registro buckets --store "<raíz>" --padron "<padron_correo.json>" --salida "<buckets.json>"
"""
import argparse
import contextlib
import concurrent.futures
import datetime
import hashlib
import json
import os
import shutil
import signal
import sys
import tarfile
import tempfile
import time
import traceback
from pathlib import Path

from . import acl_smb, clasificar, config, ingerir, puntos, textos, vistas
from .errores import ConfigError
from .nucleo import antivirus, bitacora, headers, lock_store, modelo, store_fs

HERE = Path(__file__).resolve().parent

# Lo que cambia de una instalación a otra (CONTRATO §3.2); se lee al importar y, sin configuración, da el valor
# neutro. Los defaults de las opciones se vuelven a pedir al armar el parser.
_BASE = config.valor("servicio.base", None)
BASE = Path(_BASE) if _BASE else None
STORE = config.valor("almacen.raiz", None)
DUENO = config.valor("servicio.dueno_lock", "")
SUBCARPETAS_STORE = ("store", "_indice", "_vistas", "_cuarentena", "_log")
DOMINIO_NETBIOS = config.valor("permisos.dominio_netbios", None)
FMT_DIA = "%Y%m%d"

#: El cliente SMB y su archivo de autenticación son del plugin `ad`: se reexportan al pedirlos, sin importarlos al
#: cargar (con otro proveedor de `permisos` ese plugin no se toca; CONTRATO §2.1 de las reglas del componente).
_DEL_CLIENTE = ("archivo_autenticacion",)


def __getattr__(nombre):
    if nombre in _DEL_CLIENTE:
        from .plugins.ad import smb_cliente
        return getattr(smb_cliente, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")


def __dir__():
    return sorted(set(globals()) | set(_DEL_CLIENTE))


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


def _ahora():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _log(msg):
    print(f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ingesta: {msg}", flush=True)


# =========================================================================================
# Lotes de captura: alta en la bitácora (lee solo la cabecera del tar)
# =========================================================================================

def leer_cabecera_tar(ruta):
    """(lote.json, [filas de mensajes.jsonl]) sin extraer. En un lote del parser son los primeros miembros; en
    uno de `captura.py` (orden alfabético) `lote.json` viene después de los `.eml`: se recorre hasta tenerlos."""
    crudos = {}
    with tarfile.open(ruta, "r|", errorlevel=1) as tar:
        for miembro in tar:
            if miembro.name in ingerir.NOMBRES_METADATA:
                crudos[miembro.name] = tar.extractfile(miembro).read()
            if all(n in crudos for n in ("lote.json", "mensajes.jsonl")):
                break
    if "lote.json" not in crudos or "mensajes.jsonl" not in crudos:
        raise ValueError(f"{ruta}: sin lote.json/mensajes.jsonl al principio (no es un lote del contrato)")
    lote = json.loads(crudos["lote.json"])
    filas = [json.loads(l) for l in crudos["mensajes.jsonl"].decode("utf-8").split("\n") if l.strip()]
    return lote, filas


def registrar_lotes_nuevos(con, dir_lotes, ahora):
    """Da de alta en la bitácora los `.tar` de `lotes/*/` que todavía no están. Devuelve los nombres nuevos."""
    nuevos, avisos = [], []
    for tar in sorted(Path(dir_lotes).glob("*/*.tar")):
        try:
            lote, filas = leer_cabecera_tar(tar)
        except (OSError, ValueError, tarfile.TarError) as ex:
            avisos.append(f"lote ilegible {tar.name}: {ex}")
            continue
        if lote.get("fuente") != "captura":
            avisos.append(f"{tar.name}: fuente {lote.get('fuente')!r}, no es captura: no se ingiere acá")
            continue
        if bitacora.lote_registrado(con, lote["lote"]):
            continue
        bitacora.registrar_lote(con, lote=lote["lote"], casilla=(lote.get("origen") or "").lower(), tar=tar,
                                generado=lote.get("generado"), mensajes_meta=filas, ahora=_iso(ahora))
        nuevos.append(lote["lote"])
    return nuevos, avisos


# =========================================================================================
# Diario de la corrida: lo que hay que publicar, guardado ANTES de escribir el store
# =========================================================================================

class Corrida:
    def __init__(self, carpeta):
        self.dir = Path(carpeta)
        self.meta = None

    @property
    def _ruta(self):
        return self.dir / "corrida.json"

    def existe(self):
        return self._ruta.is_file()

    def cargar(self):
        self.meta = json.loads(self._ruta.read_text(encoding="utf-8"))
        return self

    def nueva(self, ahora):
        if self.dir.exists():
            shutil.rmtree(self.dir)
        self.dir.mkdir(parents=True)
        self.meta = {"id": ahora.strftime("%Y%m%d_%H%M%S"), "inicio": _iso(ahora), "lotes": []}
        self._guardar()
        return self

    def _guardar(self):
        tmp = self._ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self._ruta)

    def _escribir_jsonl(self, nombre, filas):
        ruta = self.dir / nombre
        with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
            for f in filas:
                fh.write(json.dumps(f, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def _leer_jsonl(self, nombre):
        ruta = self.dir / nombre
        if not ruta.is_file():
            return []
        # split("\n") y no splitlines(): json.dumps(ensure_ascii=False) deja U+2028/U+0085 sin escapar dentro del cuerpo
        # de un mail y splitlines() parte ahí la fila (JSONDecodeError en la primera corrida real, 261002)
        return [json.loads(l) for l in ruta.read_text(encoding="utf-8").split("\n") if l.strip()]

    def guardar_lote(self, lote, resultado):
        n = len(self.meta["lotes"])
        pref = f"{n:03d}"
        self._escribir_jsonl(pref + "_filas.jsonl", resultado["indice_filas"])
        self._escribir_jsonl(pref + "_actualizadas.jsonl", resultado["actualizadas"])
        self._escribir_jsonl(pref + "_por_mensaje.jsonl",
                             [dict(pm, lote=lote) for pm in resultado["por_mensaje"] if pm["destino"] != "pendiente_meta"])
        self.meta["lotes"].append({"lote": lote, "pref": pref, "aplicado": False, "registro_sha256": None})
        self._guardar()

    def fijar_registro(self, lote, sha256):
        """La huella del registro que este lote va a publicar (antes de escribir el store)."""
        for x in self.meta["lotes"]:
            if x["lote"] == lote:
                x["registro_sha256"] = sha256
        self._guardar()

    def marcar_aplicado(self, lote):
        for x in self.meta["lotes"]:
            if x["lote"] == lote:
                x["aplicado"] = True
        self._guardar()

    def descartar_no_aplicados(self, sha_registro_publicado):
        """Recuperación tras un corte. El registro se publica al FINAL de cada lote y los lotes van en orden: si
        el publicado es el que iba a dejar el lote j, todos hasta j quedaron aplicados. Los que no, se olvidan:
        sus mensajes siguen pendientes en la bitácora y se reprocesan (lo que llegó a escribirse se reescribe
        igual, y lo que ya está en el registro cae como duplicado)."""
        hasta = -1
        for i, x in enumerate(self.meta["lotes"]):
            if x["aplicado"] or (sha_registro_publicado and x.get("registro_sha256") == sha_registro_publicado):
                hasta = i
        quedan = self.meta["lotes"][:hasta + 1]
        descartados = [x["lote"] for x in self.meta["lotes"][hasta + 1:]]
        for x in quedan:
            x["aplicado"] = True
        self.meta["lotes"] = quedan
        self._guardar()
        return descartados

    def _de_aplicados(self, sufijo):
        out = []
        for x in self.meta["lotes"]:
            if x["aplicado"]:
                out.extend(self._leer_jsonl(f"{x['pref']}_{sufijo}.jsonl"))
        return out

    def filas(self):
        return self._de_aplicados("filas")

    def actualizadas(self):
        return self._de_aplicados("actualizadas")

    def por_mensaje(self):
        return self._de_aplicados("por_mensaje")

    def cerrar(self):
        shutil.rmtree(self.dir, ignore_errors=True)     # lleva cuerpos de correo: no queda


# =========================================================================================
# ACL: buckets que se van a escribir y carpetas nuevas de índice/vista
# =========================================================================================

def buckets_a_escribir(resultado):
    """[{bucket, area, identidades}] de los mensajes que este lote escribe (nuevos + cambio de bucket)."""
    claves = {f["clave"] for f in resultado["indice_filas"]} | {c for c, _v, _n in resultado["movidas"]}
    out = {}
    for clave in claves:
        fila = resultado["guardados"][clave]
        area, bucket = ingerir._bucket_de(fila["archivo"])
        out[(area, bucket)] = {"bucket": bucket, "area": area, "identidades": sorted(fila["identidades"])}
    return [out[k] for k in sorted(out)]


def bloques_de_rutas(padron, rutas, sombra):
    """Bloques del plan de acl.py para carpetas de índice/vista recién creadas (`_indice\\<area>`, `_vistas\\<SAM>`)."""
    vistas_meta = [{"sam": r.split("\\", 1)[1], "cuenta_acl": vistas.cuenta_acl_vista(r.split("\\", 1)[1], padron, sombra)}
                   for r in rutas if r.startswith("_vistas\\")]
    plan = acl_smb.acl.construir_plan(padron, [], sombra, {"vistas": vistas_meta} if vistas_meta else None)
    todos = plan["areas"] + plan.get("vistas", [])
    return [{"ruta": b["ruta"], "aces": b["aces"]} for b in todos if b["ruta"] in set(rutas)]


class _Acumulado:
    def __init__(self):
        self.sin_grupo = set()

    def asegurar(self, bloques, cliente):
        if cliente is None:        # el proveedor de `permisos` no pone nada por SMB (`ninguno`)
            return {"carpetas": 0, "agregadas": 0, "faltan": [], "sin_grupo": []}
        r = acl_smb.asegurar(bloques, cliente, aplicar=True)
        self.sin_grupo |= {acl_smb.identidad_de_grupo(g) for g in r["sin_grupo"]}
        return r


# =========================================================================================
# La corrida
# =========================================================================================

def _estado_base(ahora):
    return {"generado": _iso(ahora), "ok": False, "lotes_ingeridos": 0, "mensajes": 0, "guardados": 0,
            "duplicados": 0, "cuarentena": 0, "malware": 0, "sin_explicar": 0, "pendientes_meta": 0,
            "sin_metadatos_vencido": 0, "identidades_sin_grupo": [], "direcciones_sin_identidad": [],
            "indices_publicados": 0, "indice": None, "avisos": [], "omitida": None, "padron_hash": None,
            "error": None}


def cuadre_para_estado(q):
    """El cuadre de `vistas.cuadre_indice` reducido a conteos (y una muestra de claves cortas, sin contenido) para
    `estado_ingesta.json`, que lee el vigía."""
    desvios = (q["faltan"] + q["sobran"] + q["area_distinta"] + q["repetidas"] + q["bucket_distinto"]
               + q["registro_incoherente"])
    return {"ok": q["ok"], "registro": q["registro"], "indice": q["indice"], "faltan": len(q["faltan"]),
            "sobran": len(q["sobran"]), "area_distinta": len(q["area_distinta"]), "repetidas": len(q["repetidas"]),
            "bucket_distinto": len(q["bucket_distinto"]), "registro_incoherente": len(q["registro_incoherente"]),
            "muestra": [c[:16] for c in desvios[:5]]}


# --- cuadre ya verificado: no se repite si nada de lo que mira cambió -------------------------------------------
# El cuadre completo lee el registro y todos los shards vigentes por SMB (crece con el archivo). Su resultado verde
# se guarda con la HUELLA del store: tamaño y mtime del registro y de cada shard vigente, y el contenido de cada
# `current.json`. Toda escritura (esta ingesta, el backfill, `baja.py`, una reparación) cambia alguno de esos datos,
# así que mientras la huella sea la misma el resultado sigue valiendo. Se rehace igual una vez por día (la primera
# corrida del día local) como control de fondo, y siempre que la huella no se pueda calcular.

def _cache_cuadre(c):
    return Path(c.base) / "ingesta" / "cuadre_verificado.json"


def _dia_local(ahora):
    return ahora.astimezone().strftime(FMT_DIA)


def huella_store(store):
    """Hash de lo que el cuadre mira, solo con stat y los `current.json` (bytes chicos). None si falta el
    registro o algo no se puede leer: entonces corresponde el cuadre completo."""
    store = Path(store)
    try:
        st = (store / "_log" / "registro.sqlite").stat()
        partes = [["registro", st.st_size, st.st_mtime_ns]]
        for area in vistas.AREAS:
            carpeta = store / "_indice" / area
            ruta = carpeta / "current.json"
            if not ruta.is_file():
                partes.append([area, None])
                continue
            crudo = ruta.read_bytes()
            partes.append([area, hashlib.sha256(crudo).hexdigest()])
            for _anio, nombre in sorted((json.loads(crudo).get("shards") or {}).items()):
                s = (carpeta / nombre).stat()
                partes.append([area, nombre, s.st_size, s.st_mtime_ns])
    except (OSError, ValueError, AttributeError):
        return None
    return hashlib.sha256(json.dumps(partes, sort_keys=True).encode("utf-8")).hexdigest()


def _cuadre_vigente(c, huella, ahora):
    """El resumen del último cuadre verde si sigue valiendo para `huella` hoy; None si hay que hacerlo."""
    if not huella:
        return None
    try:
        g = json.loads(_cache_cuadre(c).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    r = g.get("resumen") if isinstance(g, dict) else None
    if g.get("huella") != huella or g.get("dia") != _dia_local(ahora) or not isinstance(r, dict) or r.get("ok") is not True:
        return None
    return dict(r, verificado=g.get("verificado"))


def _guardar_cuadre(c, huella, resumen, ahora):
    """Solo un cuadre verde con huella calculable; si no, se borra lo guardado (la próxima corrida lo rehace)."""
    ruta = _cache_cuadre(c)
    if not huella or resumen.get("ok") is not True:
        ruta.unlink(missing_ok=True)
        return
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps({"huella": huella, "dia": _dia_local(ahora), "verificado": _iso(ahora),
                               "resumen": resumen}, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(tmp, ruta)


def _verificar_indice(c, estado, ahora=None):
    """Registro = índice, con el lock tomado y al final de la corrida. Un error al leer un shard también es un
    desvío (el vigía lo pone en rojo), pero no tumba la corrida: el store ya quedó escrito y verificado.
    Si nada de lo que el cuadre mira cambió desde el último verde de hoy, se informa ese (con `verificado`)."""
    ahora = ahora or _ahora()
    huella = huella_store(c.store)
    vigente = _cuadre_vigente(c, huella, ahora)
    if vigente is not None:
        estado["indice"] = vigente
        return
    try:
        estado["indice"] = cuadre_para_estado(vistas.cuadre_indice(c.store))
        _guardar_cuadre(c, huella, estado["indice"], ahora)
    except Exception as ex:  # noqa: BLE001
        estado["indice"] = {"ok": False, "error": f"{type(ex).__name__}: {ex}"}
        _cache_cuadre(c).unlink(missing_ok=True)
    q = estado["indice"]
    if not q["ok"]:
        estado["avisos"].append(
            "índice desfasado del registro: " + (q.get("error") or
                                                 f"faltan {q['faltan']} · sobran {q['sobran']} · área distinta "
                                                 f"{q['area_distinta']} · repetidas {q['repetidas']} · bucket "
                                                 f"distinto {q['bucket_distinto']} · filas del registro que no "
                                                 f"cuadran con su carpeta {q['registro_incoherente']}")
            + " (ingesta_viva.py indice verificar / reparar y registro verificar / reparar desde la PC)")


def _validar_base_registro(store, c=None, ahora=None):
    """Bajo el lock: una historia publicada nunca se interpreta como un store nuevo.

    Registro por delante del índice es normal tras cortar una publicación. Al revés
    significa que falta historia del registro: se conserva trabajo/diario para recuperar,
    antes de que _ingerir_lotes los limpie o publique un registro reducido.
    Con `c`: si el store no cambió desde el último cuadre verde de hoy, ese cuadre ya lo prueba (sin sobrantes y
    con registro) y no se repite; un cuadre completo verde queda guardado para el final de la corrida.
    """
    store = Path(store)
    if c is not None:
        ahora = ahora or _ahora()
        huella = huella_store(store)
        if _cuadre_vigente(c, huella, ahora) is not None:
            return
    q = vistas.cuadre_indice(store)
    if c is not None and q["ok"]:
        _guardar_cuadre(c, huella, cuadre_para_estado(q), ahora)
    if q["sobran"]:
        raise RuntimeError(
            f"registro ausente o incompleto: {q['registro']} filas frente a {q['indice']} "
            f"indexadas; {len(q['sobran'])} claves sin registro. Se conserva el trabajo "
            "anterior; recuperar el registro antes de continuar (no borrar el índice).")
    if not (store / "_log" / "registro.sqlite").is_file():
        if next((store / "store").glob("*/*/*/*.eml"), None) is not None:
            raise RuntimeError("registro ausente en un store con mensajes; se conserva el "
                               "trabajo anterior para recuperar, sin iniciar un archivo nuevo.")


def _copiar_registro(store, destino):
    publicado = Path(store) / "_log" / "registro.sqlite"
    if not publicado.is_file():
        _validar_base_registro(store)
        return None
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(publicado, destino)
    return destino


def _captura():
    """El proveedor de `archivo.captura/1` configurado: de él salen los metadatos de la captura (CONTRATO §2.3)."""
    return puntos.proveedor("captura")


def _namespace_lote(c, lote, trabajo, registro, meta, pendientes, ahora, lock, escaner, padron_ruta):
    backfill = getattr(c, "backfill", None) or {}
    return argparse.Namespace(
        tar=lote["tar"], padron=padron_ruta, marcas=backfill.get("marcas"), censo=backfill.get("censo"),
        casilla=lote["casilla"], lote=lote["lote"], excluir_carpeta=backfill.get("excluir_carpeta"),
        bytes_desde_tar=bool(backfill), firma_tar=ingerir._BytesEnTar.firma(lote["tar"]) if backfill else None,
        clasificacion=c.clasificacion, store=c.store, eliminados="no", aplicar=c.aplicar, trabajo=str(trabajo),
        registro=str(registro) if registro else None, metadatos=meta, solo_archivos=pendientes, ahora=ahora,
        pendiente_horas=c.pendiente_horas, lock=lock, escaner=escaner,
        permitir_store_local=getattr(c, "permitir_store_local", False))


def _cargar_metadatos(c, lotes, ahora):
    fechas = []
    for l in lotes:
        try:
            fechas.append(datetime.datetime.fromisoformat(str(l["generado"]).replace("Z", "+00:00")))
        except (TypeError, ValueError):
            pass
    desde = (min(fechas) if fechas else ahora) - datetime.timedelta(days=7)
    return _captura().cargar_metadatos(c.meta, desde_dia=desde.strftime(FMT_DIA))


def _huellas_bitacora(c, por_mensaje, registro, ahora):
    """SHA-256 RELEÍDO, bajo el lock. Lecturas acotadas en paralelo, salida en orden original;
    lotes de 256 futuros para no encolar el corpus entero en memoria."""
    out, problemas = [], []
    claves_mid = ingerir.ClavesMessageId(c.store, registro)
    hilos = getattr(c, "hilos_relectura", None)
    if hilos is None:
        hilos = config.valor("servicio.hilos_relectura")
    if not 1 <= hilos <= 8:
        raise ValueError("hilos de relectura fuera de 1..8")

    def verificar(pm):
        errores = []
        sha = None
        if pm["destino"] in ("guardado", "duplicado"):
            fila = registro.get(pm["clave"])
            ruta = store_fs.en_raiz(c.store, fila["archivo"]) if fila else None
            if ruta is None or not ruta.is_file():
                errores.append(f"{pm['destino']} sin archivo en el store: {pm['clave'][:16]}…")
            else:
                firma = pm.get("firma_message_id")
                if firma is not None and tuple(firma) != claves_mid.firma_guardada(pm["clave"]):
                    errores.append(f"{pm['destino']} con otra identidad de envío: {pm['clave'][:16]}…")
                sha = store_fs.sha256_archivo(ruta)
                if pm["destino"] == "guardado" and sha != pm.get("sha256"):
                    errores.append(f"guardado con otra huella en el store: {pm['clave'][:16]}…")
        elif pm["destino"] == "cuarentena":
            ruta = Path(c.store) / "_cuarentena" / pm["lote"] / f"{pm['clave']}.eml"
            if ruta.is_file():
                sha = store_fs.sha256_archivo(ruta)
            else:
                errores.append(f"cuarentena sin archivo: {pm['clave'][:16]}…")
        fila = {"lote": pm["lote"], "archivo": pm["archivo"], "destino": pm["destino"], "regla": pm.get("regla"),
                "clave": pm.get("clave"), "sha256_store": sha, "meta": pm.get("meta")}
        return fila, errores

    with concurrent.futures.ThreadPoolExecutor(max_workers=hilos) as pool:
        for inicio in range(0, len(por_mensaje), 256):
            for fila, errores in pool.map(verificar, por_mensaje[inicio:inicio + 256]):
                out.append(fila); problemas.extend(errores)
                if len(out) % 1000 == 0:
                    _log(f"relectura: {len(out)}/{len(por_mensaje)} ocurrencias · problemas {len(problemas)}")
    return out, problemas


def publicar_y_cerrar(c, corrida, con, padron, cliente, acum, estado, ahora):
    """Índices + vistas incrementales, bitácora y cierre del diario. Idempotente (se puede repetir)."""
    filas, actualizadas = corrida.filas(), corrida.actualizadas()
    trabajo = Path(c.base) / "ingesta" / "trabajo" / "indices"

    def al_crear(rel):
        if cliente is None:
            return
        bloques = bloques_de_rutas(padron, [rel], c.sombra)
        if bloques:
            acum.asegurar(bloques, cliente)

    if filas or actualizadas:
        r = vistas.publicar_incremental(c.store, filas, actualizadas, padron, c.sombra, _iso(ahora), trabajo,
                                        al_crear_carpeta=al_crear)
        estado["indices_publicados"] += len(r["carpetas"])
        for p in r["problemas"]:
            estado["avisos"].append(f"índice: {p['motivo']} {p['clave'][:16]}… ({p['detalle']})")
        if r["problemas"]:
            raise RuntimeError(f"{len(r['problemas'])} fila(s) actualizada(s) que no están en el índice publicado")
    copia = _copiar_registro(c.store, Path(c.base) / "ingesta" / "trabajo" / "registro_final.sqlite")
    registro = ingerir.registro_leer(copia) if copia else {}
    cierre, problemas = _huellas_bitacora(c, corrida.por_mensaje(), registro, ahora)
    if problemas:
        estado["avisos"].extend(problemas[:20])
        raise RuntimeError(f"{len(problemas)} mensaje(s) sin verificar en el store al releer")
    bitacora.cerrar_mensajes(con, cierre, _iso(ahora))
    corrida.cerrar()
    return len(cierre)


def lote_sigue_esperando(con, lote, meta, ahora, pendiente_horas):
    """True si reabrir el lote no cambiaría nada: su espera no venció y ningún pendiente tiene todavía sus
    metadatos completos. Es el mismo criterio con que `ingerir` deja un mensaje en `pendiente_meta` (edad desde
    el `generado` del lote; estado por el Message-ID de mensajes.jsonl). Ante la duda —un pendiente sin
    Message-ID utilizable— False: el lote se reabre como siempre."""
    pendiente_horas = ingerir.PENDIENTE_HORAS if pendiente_horas is None else pendiente_horas
    if ingerir._horas_desde(lote.get("generado"), ahora) >= pendiente_horas:
        return False
    mids = bitacora.pendientes_message_id(con, lote["lote"])
    if not mids:
        return False
    for mid in mids:
        if not mid or not headers.normalizar_message_id(mid):
            return False
        if meta.estado(mid) not in ("parcial", "ausente"):
            return False
    return True


def _ingerir_lotes(c, con, padron, cliente, acum, estado, lock, escaner, ahora):
    lotes = bitacora.lotes_con_pendientes(con)
    if not lotes:
        return None
    meta = _cargar_metadatos(c, lotes, ahora)
    if meta is not None:                  # un proveedor sin metadatos (`ninguno`): la ingesta no espera a nadie
        if meta.lineas_invalidas:
            estado["avisos"].append(f"metadatos: {meta.lineas_invalidas} línea(s) ilegible(s) en meta/")
        if meta.huecos:
            estado["avisos"].append(_texto("ingesta_viva.aviso_huecos",
                                           "metadatos: {n} hueco(s) declarado(s) por quien escribe los metadatos",
                                           n=len(meta.huecos)))
        dias = _captura().dias_disponibles(c.meta)
        if not getattr(c, "backfill", None) and (not dias or dias[-1] < (ahora - datetime.timedelta(days=2)).strftime(FMT_DIA)):
            estado["avisos"].append(f"metadatos: el más nuevo de {c.meta} es {dias[-1] if dias else 'ninguno'} "
                                    f"({_captura().aviso_sin_metadatos}): lo capturado espera y a las "
                                    f"{c.pendiente_horas:g} h entra sin sobre ni veredicto")
    if meta is not None and not getattr(c, "backfill", None):
        esperan = [l for l in lotes if lote_sigue_esperando(con, l, meta, ahora, c.pendiente_horas)]
        if esperan:
            _log(f"{len(esperan)} lote(s) siguen esperando metadatos sin cambios: no se reabren")
        lotes = [l for l in lotes if l not in esperan]
        if not lotes:
            return None
    trabajo = Path(c.base) / "ingesta" / "trabajo"
    shutil.rmtree(trabajo, ignore_errors=True)
    trabajo.mkdir(parents=True)
    registro = _copiar_registro(c.store, trabajo / "registro_base.sqlite")
    corrida = Corrida(Path(c.base) / "ingesta" / "corrida").nueva(ahora)
    for i, lote in enumerate(lotes):
        pendientes = bitacora.pendientes(con, lote["lote"])
        t_lote = trabajo / f"{i:03d}"
        t_lote.mkdir()
        a = _namespace_lote(c, lote, t_lote, registro, meta, pendientes, ahora, lock, escaner, c.padron)
        r = ingerir.ingerir(a)
        # Mantenimiento programático (un script de la instalación): reconstruye la procedencia del original
        # ANTES de planear ACL/escrituras y guardarlo en el diario recuperable.
        ajustar = getattr(c, "ajustar_resultado", None)
        if ajustar is not None:
            ajustar(a, r)
        conc = r["conciliacion"]
        (t_lote / "conciliacion.json").write_text(json.dumps(conc, ensure_ascii=False, indent=1, sort_keys=True),
                                                  encoding="utf-8")
        if conc["totales"]["sin_explicar"]:
            raise RuntimeError(f"lote {lote['lote']}: {conc['totales']['sin_explicar']} sin explicar "
                               f"(conciliación en {t_lote})")
        if conc["marcas"]["sin_cruzar_con_sensitivity"]:
            raise RuntimeError(f"lote {lote['lote']}: marca(s) Privado/Confidencial sin cruzar; nada escrito")
        if a.bytes_desde_tar and ingerir._BytesEnTar.firma(a.tar) != a.firma_tar:
            raise RuntimeError("el tar cambió durante el escaneo; nada escrito")
        estado["direcciones_sin_identidad"] = sorted(set(estado["direcciones_sin_identidad"])
                                                     | set(conc["direcciones_propias_sin_identidad_mensajes"]))
        resueltos = [pm for pm in r["por_mensaje"] if pm["destino"] != "pendiente_meta"]
        if not resueltos:
            continue                      # todo el lote sigue esperando metadatos: no hay nada que escribir
        corrida.guardar_lote(lote["lote"], r)
        if cliente is not None:           # sin cliente SMB (`ninguno`) no hay ACL que poner antes del primer `.eml`
            bloques = acl_smb.bloques_nuevos(padron, buckets_a_escribir(r), c.sombra)
            for b in bloques:
                store_fs.en_raiz(c.store, b["ruta"]).mkdir(exist_ok=True)
            acum.asegurar(bloques, cliente)
        ingerir.registro_escribir(t_lote / "registro.sqlite", r["guardados"], r["reemplazos"])
        corrida.fijar_registro(lote["lote"], store_fs.sha256_archivo(t_lote / "registro.sqlite"))
        ap = ingerir.aplicar_store(a, r, ingerir._releer_bytes_a_escribir(a, r))
        if ap["sin_bytes_para_mover"]:
            estado["avisos"].append(f"lote {lote['lote']}: {len(ap['sin_bytes_para_mover'])} cambio(s) de bucket "
                                    "sin bytes (ni en el store ni en el tar)")
        corrida.marcar_aplicado(lote["lote"])
        registro = t_lote / "registro.sqlite"
        t = conc["totales"]
        estado["lotes_ingeridos"] += 1
        estado["mensajes"] += len(resueltos)
        estado["guardados"] += t["guardados_nuevos"]
        estado["duplicados"] += t["duplicados"]
        estado["cuarentena"] += t["cuarentena"]
        estado["malware"] += t["descartado_malware"]
        estado["sin_metadatos_vencido"] += t["sin_metadatos_vencido"]
        _log(f"lote {lote['lote']}: {len(resueltos)} resuelto(s) · guardados {t['guardados_nuevos']} · "
             f"duplicados {t['duplicados']} · cuarentena {t['cuarentena']} · malware {t['descartado_malware']} · "
             f"pendientes de metadatos {t['pendiente_meta']}")
        lock.refrescar()
    return corrida


def correr(c):
    """Una corrida completa. Devuelve el estado (y con --aplicar lo escribe en `<base>/estado_ingesta.json`)."""
    inicio = time.monotonic()
    ahora = getattr(c, "ahora", None) or _ahora()
    estado = _estado_base(ahora)
    con = None
    try:
        padron = modelo.cargar_padron(c.padron)
        estado["padron_hash"] = padron.get("hash")
        con = bitacora.abrir(Path(c.base) / "ingesta" / "ingesta.sqlite")
        backfill = getattr(c, "backfill", None)
        if backfill:
            cab, mensajes = leer_cabecera_tar(backfill["tar"])
            if cab.get("fuente") != "pst" or cab.get("n_errores"):
                raise ValueError("backfill: se exige un tar de PST sin errores del parser")
            nuevo = not bitacora.lote_registrado(con, cab["lote"])
            if nuevo:
                bitacora.registrar_lote(con, lote=cab["lote"], casilla=backfill["casilla"], tar=backfill["tar"],
                                       generado=cab.get("generado"), mensajes_meta=mensajes, ahora=_iso(ahora))
            nuevos, avisos = ([cab["lote"]] if nuevo else []), []
        else:
            nuevos, avisos = registrar_lotes_nuevos(con, c.lotes, ahora)
        estado["avisos"].extend(avisos)
        if nuevos:
            _log(f"{len(nuevos)} lote(s) nuevo(s) en la bitácora")
        if not c.aplicar:
            return _ensayo(c, con, estado, ahora)

        motivo = store_fs.validar_raiz(c.store, getattr(c, "permitir_store_local", False))
        if motivo:
            raise RuntimeError(f"store: {motivo}")
        faltan = [s for s in SUBCARPETAS_STORE if not (Path(c.store) / s).is_dir()]
        if faltan:
            raise RuntimeError(f"store: faltan {', '.join(faltan)} en {c.store} (¿montaje equivocado?)")
        escaner = getattr(c, "escaner", None)
        if escaner is None:
            esc = antivirus.Escaner(c.antivirus)
            if not esc.disponible():
                raise RuntimeError(f"clamd no responde en {c.antivirus}: nada se escribe sin escanear")
            escaner = esc
        acum = _Acumulado()
        with lock_store.tomar(c.store, dueno=DUENO, proceso="ingesta_viva") as lk:
            _validar_base_registro(c.store, c, ahora)
            with _cliente_smb(c) as cliente:
                corrida = Corrida(Path(c.base) / "ingesta" / "corrida")
                if corrida.existe():
                    corrida.cargar()
                    publicado = Path(c.store) / "_log" / "registro.sqlite"
                    descartados = corrida.descartar_no_aplicados(
                        store_fs.sha256_archivo(publicado) if publicado.is_file() else None)
                    estado["avisos"].append(f"se completó la corrida cortada {corrida.meta['id']}"
                                            + (f" (lotes a reprocesar: {', '.join(descartados)})" if descartados else ""))
                    publicar_y_cerrar(c, corrida, con, padron, cliente, acum, estado, ahora)
                corrida = _ingerir_lotes(c, con, padron, cliente, acum, estado, lk, escaner, ahora)
                if corrida is not None:
                    publicar_y_cerrar(c, corrida, con, padron, cliente, acum, estado, ahora)
                _verificar_indice(c, estado, ahora)
        estado["identidades_sin_grupo"] = sorted(acum.sin_grupo)
        estado["pendientes_meta"] = bitacora.conteos(con).get("pendiente", 0)
        estado["ok"] = estado["sin_explicar"] == 0
    except lock_store.LockOcupado as ex:
        if ex.viejo:
            estado["error"] = str(ex)
        else:
            estado["ok"] = True
            estado["omitida"] = f"lock de {ex.info.get('dueno')} ({ex.info.get('proceso')}) desde {ex.info.get('tomado')}"
    except Exception as ex:  # noqa: BLE001  (todo error termina en el estado, que es lo que vigila el vigía)
        estado["error"] = f"{type(ex).__name__}: {ex}"
        traceback.print_exc()
    finally:
        if con is not None:
            con.close()
    estado["duracion_s"] = round(time.monotonic() - inicio, 1)
    if c.aplicar:
        escribir_estado(Path(c.base) / "estado_ingesta.json", estado)
    return estado


def _cliente_smb(c):
    """El administrador de contexto del cliente SMB de la corrida. No es un generador propio: devuelve el del punto
    `permisos` (o uno que entrega el cliente inyectado), así una falla al abrirlo (la credencial que falta) muestra la
    misma cantidad de marcos de traza que la herramienta en uso."""
    inyectado = getattr(c, "cliente_smb", None)
    if inyectado is not None:
        return contextlib.nullcontext(inyectado)
    # `None` = el proveedor no pone permisos por SMB (`ninguno`): ni lee la credencial ni abre nada
    return puntos.proveedor("permisos").abrir_cliente(c)


def _ensayo(c, con, estado, ahora):
    """Sin --aplicar: ingiere en memoria los lotes pendientes contra el registro publicado (si se llega) y cuenta.
    No toma el lock, no escribe el store ni la bitácora (más allá del alta de lotes) ni el estado."""
    lotes = bitacora.lotes_con_pendientes(con)
    meta = _cargar_metadatos(c, lotes, ahora) if lotes else None
    trabajo = Path(tempfile.mkdtemp(prefix="ingesta-ensayo-"))
    try:
        registro = None
        if store_fs.validar_raiz(c.store, getattr(c, "permitir_store_local", False)) is None:
            registro = _copiar_registro(c.store, trabajo / "registro.sqlite")
        for lote in lotes:
            a = _namespace_lote(c, lote, trabajo, registro, meta, bitacora.pendientes(con, lote["lote"]), ahora,
                                None, getattr(c, "escaner", None), c.padron)
            r = ingerir.ingerir(a)
            ajustar = getattr(c, "ajustar_resultado", None)
            if ajustar is not None:
                ajustar(a, r)
            t = r["conciliacion"]["totales"]
            print(f"  {lote['lote']}: pendientes {len(a.solo_archivos)} · guardaría {t['guardados_nuevos']} · "
                  f"duplicados {t['duplicados']} · cuarentena {t['cuarentena']} · siguen esperando metadatos "
                  f"{t['pendiente_meta']} · sin explicar {t['sin_explicar']}")
            estado["mensajes"] += len([p for p in r["por_mensaje"] if p["destino"] != "pendiente_meta"])
            estado["sin_explicar"] += t["sin_explicar"]
        estado["ok"] = estado["sin_explicar"] == 0
        print(f"ENSAYO: {len(lotes)} lote(s) con pendientes, {estado['mensajes']} mensaje(s) se resolverían. "
              "Para escribir: --aplicar")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)
    return estado


def escribir_estado(ruta, estado):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, ruta)


# =========================================================================================
# Índice: cuadre registro <-> índice y reindexado de lo que falta (desde el .eml del store)
# =========================================================================================

def _imprimir_cuadre(q):
    print(f"registro {q['registro']} · índice {q['indice']} · faltan {len(q['faltan'])} · sobran {len(q['sobran'])} · "
          f"área distinta {len(q['area_distinta'])} · repetidas {len(q['repetidas'])} · bucket distinto "
          f"{len(q['bucket_distinto'])} · registro incoherente {len(q['registro_incoherente'])}")
    for nombre in ("faltan", "sobran", "area_distinta", "repetidas", "bucket_distinto", "registro_incoherente"):
        for clave in q[nombre][:10]:
            print(f"  {nombre}: {clave[:16]}…")
        if len(q[nombre]) > 10:
            print(f"  {nombre}: … y {len(q[nombre]) - 10} más")


def filas_para_reindexar(store, claves, registro, padron, cfg):
    """(filas, problemas, sin_clase): la fila de índice de cada clave, rearmada desde su `.eml` del store y su fila
    del registro (`ingerir.fila_indice_de_guardado`). Problema = sin fila en el registro o sin archivo en el store."""
    filas, problemas, sin_clase = [], [], 0
    for clave in claves:
        guardado = registro.get(clave)
        ruta = store_fs.en_raiz(store, guardado["archivo"]) if guardado else None
        if ruta is None or not ruta.is_file():
            problemas.append(f"{clave[:16]}…: " + ("sin fila en el registro" if guardado is None
                                                   else "sin archivo en el store"))
            continue
        fila, clase_ok = ingerir.fila_indice_de_guardado(ruta.read_bytes(), clave, guardado, padron, cfg)
        sin_clase += not clase_ok
        filas.append(fila)
    return filas, problemas, sin_clase


def cmd_indice(a):
    motivo = store_fs.validar_raiz(a.store, a.permitir_store_local)
    if motivo:
        sys.exit(f"ingesta_viva.py indice: --store {motivo}")
    if a.accion == "verificar":
        info = lock_store.leer(a.store)
        if info:
            print(f"(lock de {info.get('dueno')} ({info.get('proceso')}) desde {info.get('tomado')}: un desvío puede "
                  "ser una publicación en curso)")
        q = vistas.cuadre_indice(a.store)
        _imprimir_cuadre(q)
        return 0 if q["ok"] else 1
    if not a.padron:
        sys.exit("ingesta_viva.py indice reparar: falta --padron (el congelado con el que se ingirió)")
    padron = modelo.cargar_padron(a.padron)
    cfg = clasificar.cargar_clasificacion(a.clasificacion)
    trabajo = Path(a.trabajo or tempfile.gettempdir()) / f"reindexado-{os.getpid()}"   # lleva cuerpos: se borra
    try:
        with (lock_store.tomar(a.store, proceso="reindexado") if a.aplicar else contextlib.nullcontext()):
            q = vistas.cuadre_indice(a.store)
            _imprimir_cuadre(q)
            copia = _copiar_registro(a.store, trabajo / "registro.sqlite")
            registro = ingerir.registro_leer(copia) if copia else {}
            filas, problemas, sin_clase = filas_para_reindexar(a.store, q["faltan"], registro, padron, cfg)
            for p in problemas:
                print(f"  !! {p}")
            print(f"filas rearmadas desde el store: {len(filas)}"
                  + (f" ({sin_clase} sin clase negocio/boletín: entran como negocio)" if sin_clase else ""))
            if q["sobran"] or q["area_distinta"] or q["repetidas"]:
                print("sobran / área distinta / repetidas: este verbo no las arregla (el registro es la verdad: "
                      "revisar a mano el shard que las trae)")
            if q["bucket_distinto"] or q["registro_incoherente"]:
                print("bucket distinto / registro incoherente: son del verbo `registro verificar | reparar`")
            if not a.aplicar:
                print("ENSAYO: nada publicado. Para publicar: --aplicar")
                return 1 if problemas else 0
            if filas:
                r = vistas.publicar_incremental(a.store, filas, [], padron, not a.produccion, _iso(_ahora()),
                                                trabajo / "indices")
                for rel, d in sorted(r["carpetas"].items()):
                    print(f"  {rel}: versión {d['version']} · años {', '.join(d['anios'])} · {d['filas']} fila(s)")
                if r["creadas"]:
                    print(f"  carpetas nuevas {', '.join(r['creadas'])}: sin ACE propia (ACL: acl.py plan --vistas)")
            q2 = vistas.cuadre_indice(a.store)
            print("después:")
            _imprimir_cuadre(q2)
            return 0 if q2["ok"] and not problemas else 1
    except lock_store.LockOcupado as ex:
        sys.exit(f"ingesta_viva.py indice reparar: {ex}")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


# =========================================================================================
# Registro: que cada fila cuadre con la carpeta donde está su .eml (y el índice con el registro)
# =========================================================================================

def clasificar_incoherencias(filas):
    """(reparables, no_reparables) de un registro `{clave: fila}`. Reparable = lo ÚNICO que está mal es la columna
    `bucket`: el `.eml` está en la carpeta que le corresponde a (area, identidades) y el `area` de la fila es el de la
    carpeta; se corrige la columna y no se mueve nada (`{clave: bucket de la carpeta}`). Todo lo demás (el `.eml` en
    el área o el bucket que no le tocan, ruta que no es del store) es `(clave, motivo)` y NO lo toca este verbo:
    hay que decidir a mano a qué carpeta va (ante la duda, la más restrictiva) y moverlo con ACL antes."""
    reparables, no_reparables = {}, []
    for clave in sorted(filas):
        f = filas[clave]
        motivo = modelo.incoherencia_de_fila(clave, f)
        if motivo is None:
            continue
        ubicacion = modelo.ubicacion_de_fila(f.get("archivo"))
        solo_el_bucket = (ubicacion is not None and ubicacion[2] == clave[:2] and ubicacion[3] == f"{clave}.eml"
                          and f.get("area") == ubicacion[0]
                          and ubicacion[1] == modelo.bucket_id(ubicacion[0], f.get("identidades") or ()))
        if solo_el_bucket:
            reparables[clave] = ubicacion[1]
        else:
            no_reparables.append((clave, motivo))
    return reparables, no_reparables


def leer_indice(store):
    """{clave: {"area", "anio" (clave del shard, '0' = sin fecha), "bucket"}} de los shards vigentes de
    `_indice\\<area>` (solo esas tres columnas: no lee cuerpos)."""
    store = Path(store)
    out = {}
    for area in vistas.AREAS:
        cur = vistas._leer_current(store / "_indice" / area) or {}
        for anio, nombre in sorted((cur.get("shards") or {}).items()):
            for clave, bucket in vistas._consultar_ro(store / "_indice" / area / nombre,
                                                       "SELECT clave, bucket FROM mensajes"):
                out[clave] = {"area": area, "anio": anio, "bucket": bucket}
    return out


def actualizadas_para_alinear(filas, indice):
    """Entradas de `indice_actualizadas` (CONTRATO §5.6) para cada fila del índice cuya (area, bucket) no es
    la de la carpeta de su `archivo` en el registro (`filas`, ya coherente). `vistas.publicar_incremental` las
    aplica sobre el shard publicado, en cada vista donde la fila se ve, y mueve la fila si cambia de área."""
    out = []
    for clave in sorted(set(filas) & set(indice)):
        f, i = filas[clave], indice[clave]
        area, bucket = modelo.ubicacion_de_fila(f["archivo"])[:2]
        if (i["area"], i["bucket"]) == (area, bucket):
            continue
        out.append({"clave": clave, "anio": None if i["anio"] == str(vistas.ANIO_SIN_FECHA) else int(i["anio"]),
                    "area_previa": i["area"], "bucket_previo": i["bucket"], "archivo_previo": f["archivo"],
                    "identidades_previas": f["identidades"], "area": area, "bucket": bucket,
                    "archivo": f["archivo"], "identidades": f["identidades"], "fuentes": f["fuentes"]})
    return out


def _imprimir_incoherencias(reparables, no_reparables, filas):
    por_clase = {}
    for clave, bucket in reparables.items():
        k = (filas[clave]["bucket"], bucket)
        por_clase[k] = por_clase.get(k, 0) + 1
    print(f"filas del registro que no cuadran con su carpeta: {len(reparables) + len(no_reparables)} "
          f"(solo la columna `bucket`: {len(reparables)} · hay que mover el .eml: {len(no_reparables)})")
    for (de, a), n in sorted(por_clase.items()):
        print(f"  bucket {de} -> {a} (la carpeta): {n} fila(s)")
    for clave, motivo in no_reparables[:10]:
        print(f"  !! {clave[:16]}…: {motivo}")
    if len(no_reparables) > 10:
        print(f"  !! … y {len(no_reparables) - 10} más")


def reparar_registro(store, padron, sombra, trabajo, aplicar, ahora=None, lock=None):
    """Alinea el registro con las carpetas y el índice con el registro (`cmd_registro reparar`). Devuelve
    `(exit, resumen)`. Con `aplicar` espera que quien llama tenga el lock del store. Idempotente: el registro
    se corrige solo si hace falta y el índice se alinea contra el registro que quedó."""
    store, trabajo = Path(store), Path(trabajo)
    publicado = store / "_log" / "registro.sqlite"
    copia = _copiar_registro(store, trabajo / "registro_base.sqlite")
    if copia is None:
        print("no hay registro en el store")
        return 1, None
    sha_base = store_fs.sha256_archivo(copia)
    filas = ingerir.registro_leer(copia)
    reemplazos = ingerir.registro_leer_reemplazos(copia)
    reparables, no_reparables = clasificar_incoherencias(filas)
    _imprimir_incoherencias(reparables, no_reparables, filas)
    resumen = {"filas": len(filas), "reparables": len(reparables), "no_reparables": len(no_reparables)}
    if no_reparables:
        print("hay filas que este verbo no repara: se mueven a mano (ACL del bucket primero); no se toca nada")
        return 1, resumen
    nuevas = {c: dict(f, bucket=reparables.get(c, f["bucket"])) for c, f in filas.items()}
    for c in reparables:                                  # lo único que cambia es la columna `bucket`
        if {k for k in nuevas[c] if nuevas[c][k] != filas[c][k]} != {"bucket"}:
            raise RuntimeError(f"{c[:16]}…: la corrección tocaría algo más que la columna bucket")
    actualizadas = actualizadas_para_alinear(nuevas, leer_indice(store))
    resumen["indice_a_alinear"] = len(actualizadas)
    print(f"filas del índice a alinear con el registro: {len(actualizadas)}")
    if not aplicar:
        print("ENSAYO: nada escrito. Para aplicar: --aplicar (toma el lock del store)")
        return 0, resumen
    ahora = ahora or _ahora()
    if reparables:
        if store_fs.sha256_archivo(publicado) != sha_base:
            sys.exit("ingesta_viva.py registro reparar: el registro cambió mientras se planeaba: volver a correr")
        respaldo = store / "_log" / f"registro_previo_{ahora.strftime('%Y%m%d_%H%M%S')}.sqlite"
        ingerir._escribir_archivo(respaldo, copia.read_bytes())
        if store_fs.sha256_archivo(respaldo) != sha_base:
            raise RuntimeError("el respaldo del registro no relee igual")
        local = trabajo / "registro_nuevo.sqlite"
        ingerir.registro_escribir(local, nuevas, reemplazos)       # rehúsa si algo sigue sin cuadrar
        datos = local.read_bytes()
        ingerir.publicar_registro(store, datos, lock)
        if store_fs.sha256_archivo(publicado) != hashlib.sha256(datos).hexdigest():
            raise RuntimeError("el registro publicado no relee igual")
        releido = ingerir.registro_leer(publicado)
        if releido != nuevas or ingerir.registro_leer_reemplazos(publicado) != reemplazos:
            raise RuntimeError("el registro publicado no es el que se armó")
        resumen["respaldo"] = respaldo.name
        print(f"registro corregido y releído: {len(reparables)} fila(s) · respaldo {respaldo.name}")
    if actualizadas:
        if lock is not None:
            lock.refrescar()
        r = vistas.publicar_incremental(store, [], actualizadas, padron, sombra, _iso(ahora), trabajo / "indices")
        for p in r["problemas"]:
            print(f"  !! índice: {p['motivo']} {p['clave'][:16]}… ({p['detalle']})")
        if r["problemas"]:
            return 1, resumen
        for rel, d in sorted(r["carpetas"].items()):
            print(f"  {rel}: versión {d['version']} · años {', '.join(d['anios'])} · {d['filas']} fila(s)")
        resumen["indices_publicados"] = sorted(r["carpetas"])
    q = vistas.cuadre_indice(store)
    print("después:")
    _imprimir_cuadre(q)
    resumen["cuadre_ok"] = q["ok"]
    return (0 if q["ok"] else 1), resumen


def cmd_registro(a):
    motivo = store_fs.validar_raiz(a.store, a.permitir_store_local)
    if motivo:
        sys.exit(f"ingesta_viva.py registro: --store {motivo}")
    if a.accion == "verificar":
        info = lock_store.leer(a.store)
        if info:
            print(f"(lock de {info.get('dueno')} ({info.get('proceso')}) desde {info.get('tomado')}: un desvío puede "
                  "ser una publicación en curso)")
        copia = _copiar_registro(a.store, Path(a.trabajo or tempfile.gettempdir()) / f"registro-{os.getpid()}.sqlite")
        try:
            filas = ingerir.registro_leer(copia) if copia else {}
            reparables, no_reparables = clasificar_incoherencias(filas)
        finally:
            if copia:
                copia.unlink(missing_ok=True)
        _imprimir_incoherencias(reparables, no_reparables, filas)
        q = vistas.cuadre_indice(a.store)
        _imprimir_cuadre(q)
        return 0 if (q["ok"] and not reparables and not no_reparables) else 1
    if a.accion == "buckets":
        if not (a.padron and a.salida):
            sys.exit("ingesta_viva.py registro buckets: faltan --padron y --salida")
        padron = modelo.cargar_padron(a.padron)
        copia = _copiar_registro(a.store, Path(a.trabajo or tempfile.gettempdir()) / f"registro-{os.getpid()}.sqlite")
        try:
            filas = ingerir.registro_leer(copia) if copia else {}
        finally:
            if copia:
                copia.unlink(missing_ok=True)
        malas = ingerir.incoherencias_registro(filas)
        if malas:
            sys.exit(f"ingesta_viva.py registro buckets: {len(malas)} fila(s) no cuadran con su carpeta: "
                     "`registro verificar | reparar` primero")
        buckets = ingerir._armar_buckets(filas, padron)     # de la RUTA de `archivo`, nunca de la columna `bucket`
        Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
        with open(a.salida, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(buckets, fh, ensure_ascii=False, indent=1)
        print(f"{len(buckets)} bucket(s) de {len(filas)} mensaje(s) -> {a.salida}")
        return 0
    if not a.padron:
        sys.exit("ingesta_viva.py registro reparar: falta --padron (el vigente: define qué vistas hay que alinear)")
    padron = modelo.cargar_padron(a.padron)
    trabajo = Path(a.trabajo or tempfile.gettempdir()) / f"registro-reparar-{os.getpid()}"   # lleva cuerpos: se borra
    trabajo.mkdir(parents=True, exist_ok=True)
    try:
        if not a.aplicar:
            rc, _ = reparar_registro(a.store, padron, not a.produccion, trabajo, False)
            return rc
        with lock_store.tomar(a.store, proceso="registro-reparar") as lk:
            rc, _ = reparar_registro(a.store, padron, not a.produccion, trabajo, True, lock=lk)
            return rc
    except lock_store.LockOcupado as ex:
        sys.exit(f"ingesta_viva.py registro reparar: {ex}")
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


# =========================================================================================
# CLI
# =========================================================================================

def cmd_lock(a):
    if a.accion == "estado":
        info = lock_store.leer(a.store)
        print("sin lock" if info is None else json.dumps(info, ensure_ascii=False, indent=1, default=str))
        return 0
    try:
        if a.accion == "tomar":
            lock_store.tomar_sesion(a.store)
            print(f"lock tomado como sesión de {lock_store.dueno_local()}: la ingesta viva se saltea hasta "
                  "`lock liberar`")
        elif a.accion == "refrescar":
            info = lock_store.refrescar_sesion(a.store)
            print("no había lock" if info is None else f"sesión refrescada ({info['refrescado']})")
        else:
            info = lock_store.liberar(a.store, forzar=a.forzar)
            print("no había lock" if info is None else f"liberado (era de {info.get('dueno')}, {info.get('proceso')})")
    except lock_store.LockOcupado as ex:
        sys.exit(f"ingesta_viva.py: {ex}")
    return 0


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("correr", help="ingiere los lotes de captura pendientes (ensayo sin --aplicar)")
    base_cfg = config.valor("servicio.base", None)
    store_cfg = config.valor("almacen.raiz", None)
    p.add_argument("--base", default=base_cfg)
    p.add_argument("--store", default=store_cfg,
                   help=_texto("ingesta_viva.ayuda_store", "raíz montada del archivo (default {store})", store=store_cfg))
    p.add_argument("--lotes", help=_texto("ingesta_viva.ayuda_lotes", "carpeta con lotes/<etiqueta>/*.tar (default <base>/lotes)"))
    p.add_argument("--meta", help="carpeta de meta/AAAAMMDD.jsonl (default <base>/meta)")
    p.add_argument("--padron", help="padrón congelado (default <base>/padron_correo.json)")
    p.add_argument("--clasificacion", help=_texto("ingesta_viva.ayuda_clasificacion",
                                                  "default: la de la configuración (clasificacion.ruta)"))
    p.add_argument("--antivirus", default=config.valor("antivirus.destino"))
    p.add_argument("--hilos-relectura", type=int, choices=range(1,9), default=config.valor("servicio.hilos_relectura"),
                   help="lecturas simultáneas al verificar hashes; default 4, máximo 8")
    p.add_argument("--produccion", action="store_true",
                   help=_texto("ingesta_viva.ayuda_produccion",
                               "ACE colectiva y vistas de producción (default: piloto en sombra)"))
    p.add_argument("--pendiente-horas", type=float, default=ingerir.PENDIENTE_HORAS)
    p.add_argument("--runtime", default=(os.environ.get("RUNTIME_DIRECTORY") or config.valor("servicio.runtime", "")
                                         or tempfile.gettempdir()),
                   help="dónde vive el archivo de autenticación SMB mientras dura la corrida")
    p.add_argument("--smb-servidor", default=config.valor("permisos.smb.servidor", None))
    p.add_argument("--smb-share", default=config.valor("permisos.smb.share", None))
    p.add_argument("--smb-raiz", default=config.valor("permisos.smb.raiz", None))
    p.add_argument("--aplicar", action="store_true")
    p = sub.add_parser("backfill", parents=[p], add_help=False,
                       help="PST en base aislada: antivirus, ACL previa, store, índices y cuadre; reanudable")
    p.add_argument("--tar", required=True)
    p.add_argument("--casilla", required=True)
    p.add_argument("--censo", required=True)
    p.add_argument("--marcas", required=True)
    p.add_argument("--excluir-carpeta", action="append", default=[])
    p = sub.add_parser("lock", help="estado | tomar (sesión del backfill de la PC) | refrescar (la sesión propia, "
                                    "en un lote de más de 6 h) | liberar [--forzar]")
    p.add_argument("accion", choices=("estado", "tomar", "refrescar", "liberar"))
    p.add_argument("--store", required=True)
    p.add_argument("--forzar", action="store_true", help="libera un lock ajeno (después de mirar de quién es)")
    p = sub.add_parser("indice", help="verificar: registro = índice · reparar [--aplicar]: reindexa lo que falta en el "
                                      "índice desde el .eml del store (con el lock)")
    p.add_argument("accion", choices=("verificar", "reparar"))
    p.add_argument("--store", required=True, help=_texto("ingesta_viva.ayuda_store_mantenimiento",
                                                         "raíz del archivo (UNC en la PC, montaje en el servidor)"))
    p.add_argument("--padron", help="reparar: el padrón congelado con el que se ingirió")
    p.add_argument("--clasificacion", help=_texto("ingesta_viva.ayuda_clasificacion",
                                                  "default: la de la configuración (clasificacion.ruta)"))
    p.add_argument("--trabajo", help="carpeta LOCAL de trabajo (default: el temporal del sistema; se borra al terminar)")
    p.add_argument("--produccion", action="store_true", help="vistas de producción (default: piloto en sombra)")
    p.add_argument("--permitir-store-local", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--aplicar", action="store_true")
    p = sub.add_parser("registro", help="verificar: cada fila del registro cuadra con su carpeta y el índice con el "
                                        "registro · reparar [--aplicar]: corrige la columna bucket y alinea el índice "
                                        "(con el lock) · buckets: buckets.json desde la ruta de `archivo`")
    p.add_argument("accion", choices=("verificar", "reparar", "buckets"))
    p.add_argument("--store", required=True, help=_texto("ingesta_viva.ayuda_store_mantenimiento",
                                                         "raíz del archivo (UNC en la PC, montaje en el servidor)"))
    p.add_argument("--padron", help="reparar: el padrón vigente · buckets: el padrón para los grupos de cada bucket")
    p.add_argument("--salida", help="buckets: dónde escribir buckets.json (carpeta LOCAL)")
    p.add_argument("--trabajo", help="carpeta LOCAL de trabajo (default: el temporal del sistema; se borra al terminar)")
    p.add_argument("--produccion", action="store_true", help="reparar: vistas de producción (default: piloto en sombra)")
    p.add_argument("--permitir-store-local", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--aplicar", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "lock":
        return cmd_lock(a)
    if a.cmd == "registro":
        return cmd_registro(a)
    if a.cmd == "indice":
        a.clasificacion = a.clasificacion or config.valor("clasificacion.ruta")
        return cmd_indice(a)
    if not a.base:
        config.valor("servicio.base")      # sin `--base` ni configuración: ConfigError (código 2)
    base = Path(a.base)
    if a.cmd == "backfill":
        base_viva = config.valor("servicio.base", None)
        if base_viva and base.resolve() == Path(base_viva).resolve():
            ap.error("backfill: --base debe ser una carpeta aislada, distinta de la captura viva")
        a.backfill = {k: getattr(a, k) for k in ("tar", "casilla", "censo", "marcas", "excluir_carpeta")}
    a.lotes = a.lotes or str(base / "lotes")
    a.meta = a.meta or str(base / "meta")
    a.padron = a.padron or str(base / "padron_correo.json")
    a.clasificacion = a.clasificacion or config.valor("clasificacion.ruta")
    a.sombra = not a.produccion
    estado = correr(a)
    if a.aplicar:
        _log(f"estado: ok={estado['ok']} · lotes {estado['lotes_ingeridos']} · mensajes {estado['mensajes']} · "
             f"cuarentena {estado['cuarentena']} · malware {estado['malware']} · pendientes de metadatos "
             f"{estado['pendientes_meta']} · sin grupo {estado['identidades_sin_grupo'] or '-'}"
             + (f" · OMITIDA: {estado['omitida']}" if estado["omitida"] else "")
             + (f" · ERROR: {estado['error']}" if estado["error"] else ""))
        for av in estado["avisos"]:
            _log(f"aviso: {av}")
    return 0 if estado["ok"] else 1


def terminar_por_senal(signum, _frame):
    # systemd manda TERM al reiniciar: desenrollar los context managers para soltar
    # el lock propio. El diario de publicación permite reanudar la corrida cortada.
    raise SystemExit(128 + signum)


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8): instala el manejador de
    SIGTERM antes de correr."""
    signal.signal(signal.SIGTERM, terminar_por_senal)
    sys.exit(main())
