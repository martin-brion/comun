r"""pst_copiar.py - copia cruda TRANSITORIA de un archivo de datos (.pst) al servidor de archivos, con SHA-256 releído en
el destino.

Primer paso de la carga histórica del archivo de correo: protege el historial mientras el lote se parsea y se concilia.
NO es el archivo: el archivo es el correo destilado del store. La copia se borra cuando el lote queda verificado
(conciliación en verde y regeneración aprobada, o cierre automático con dispensa explícita).

Invariantes que impone el código (no hace falta recordarlos):
  - Destino = una carpeta NUEVA dentro de una base que YA existe en el recurso compartido UNC. Nunca crea el árbol de
    arriba: un comando que "crea lo que falta" puede escribir en un árbol local y reportar éxito (copiar no es
    archivar).
  - Cliente de correo cerrado, y el origen no cambia durante la copia (tamaño y fecha antes = después).
  - Hash en una pasada durante la copia + relectura completa del destino. Si no coinciden, borra el parcial y falla.
  - Ensayo por defecto; escribe solo con --aplicar.

Uso (con `python -m archivo pst-copiar` o con la fachada de la instalación):
    pst-copiar copiar --pst "<ruta .pst>" --lote "AAAAMMDD correo <casilla> de <quién>" [--censo censo.json]
                      [--via-local D:\fotos] [--aplicar]
      (--via-local: con una red lenta la copia directa tarda una hora con el cliente cerrado y cualquier apertura la
       invalida; la foto local tarda minutos y después se sube sin tocar el origen)
    pst-copiar copiar --pst "\\<PC>\C$\<carpeta de la foto>\<sello>\<archivo>.pst"
                      --foto "\\<PC>\C$\<carpeta de la foto>\<sello>\manifest_foto.json" --lote "..." [--aplicar]
      (--foto: el .pst es la foto congelada que sacó `foto-remota` en OTRA PC: no se mira el cliente de esta, el
       SHA-256 de la subida tiene que ser el del manifiesto y el corte del lote es el de la foto)
    pst-copiar verificar --lote-dir "<carpeta del lote>"     # re-hashea el .pst y lo compara con el manifiesto
    pst-copiar borrar --lote-dir "<carpeta del lote>" --trabajo "<carpeta de trabajo local del lote>"
                      [--staging "<ruta local del lote>" ...] [--aplicar]
    pst-copiar cerrar-automatico --lote-dir "<lote>" --dispensado-por <quién> --fecha-dispensa AAAA-MM-DD
                      --motivo "<decisión explícita>" --evidencia estado=<json> --evidencia resumen=<json>
                      --evidencia limpieza=<json> --evidencia conciliacion=<json> [--evidencia fuentes=<json>]
                      [--aplicar]
    pst-copiar borrar --lote-dir "<lote>" --cierre-automatico "<lote>\cierre_automatico.json" [--aplicar]

El --censo es la salida de `outlook_read.py arbol --todas --json`: se guarda junto al lote la parte del store copiado
(base de la conciliación).

`borrar` (último paso): rehúsa salvo que en --trabajo estén los DOS gates:
  - `cuadre.json` en verde de `reconstruir.py arbol --lote ... --conciliacion ...` (del mismo lote);
  - `aprobacion_regeneracion.json` (lo escribe el flujo tras el OK humano sobre el archivo regenerado):
        {"lote", "pst_regenerado_sha256" (64 hex), "aprobado_por", "fecha" (ISO 8601),
         "comparar": "verde", "cuadre_sha256" (SHA-256 del cuadre.json aprobado)}
Ensayo por defecto. Con --aplicar borra el .pst del lote (la copia cruda) y cada --staging (local, y cuyo nombre
empieza con el del lote: el .tar, la carpeta de trabajo, el árbol regenerado...), relee que no existan, anota los
gates y el borrado en `manifest_lote.json` y devuelve huella/tamaño/fecha para la instancia. La carpeta del lote queda
con su manifiesto y el censo (sin contenido de correo).
Con dispensa humana expresa, --cierre-automatico sustituye los gates de la regeneración por evidencias de ingesta,
integridad/índice, conciliación o fuentes exactas y limpieza. Se releen sus huellas y su pertenencia al cierre
conjunto antes de borrar; queda registrada la modalidad sin afirmar regeneración ni muestreo.

Las instalaciones configuran: `lotes.base` (la carpeta de lotes), `aprobacion.dispensa_por` (quiénes pueden dar una
dispensa) y, por el punto `archivo.fuente/1`, cómo se sabe si el cliente está abierto (`cliente_abierto`).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys

from . import config, puntos, textos
from .errores import ConfigError
from .nucleo import rutas

#: La carpeta de lotes del recurso compartido (`lotes.base`). Sin configurar, `None`: `copiar` y `borrar` piden
#: `--base` o dan `ConfigError`.
BASE_DEFAULT = config.valor("lotes.base", None)
BLOQUE = 8 * 1024 * 1024
MANIFIESTO = "manifest_lote.json"
CUADRE = "cuadre.json"
APROBACION = "aprobacion_regeneracion.json"
CIERRE_AUTOMATICO = "cierre_automatico.json"
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

#: Los textos genéricos de las claves que todavía no están en `archivo.textos` (pedido P7-a-T2): mientras no estén, se
#: usan estos; cuando estén, los de `textos.py` mandan.
_GENERICOS = {
    "pst_copiar.borrar_fuera_de_base": "solo se borran copias transitorias directamente bajo la carpeta de lotes",
    "pst_copiar.gates_cierre": ("gates  : cierre automático con dispensa {estado} · regeneración y muestreo no "
                                "repetidos"),
}


def _texto(clave, **valores):
    """El texto de la instalación o el genérico (`archivo.textos`); si la clave todavía no está allí, el de `_GENERICOS`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        if clave not in _GENERICOS:
            raise
        return _GENERICOS[clave].format(**valores)


def _base_lotes():
    """`lotes.base` o `ConfigError`: sin carpeta de lotes configurada no hay dónde copiar ni qué borrar."""
    if not BASE_DEFAULT:
        raise ConfigError("Falta la clave de configuración lotes.base")
    return BASE_DEFAULT


def _outlook_abierto():
    """¿Está abierto el cliente que tiene el archivo de datos en este equipo? Se lo pregunta al primer proveedor del
    punto `archivo.fuente/1` que declara `cliente_abierto`. Sin ninguno, ante la duda, `True`: `copiar` solo sigue con
    `--foto` (la foto ya es la copia congelada de otro equipo)."""
    proveedor = puntos.primero_con("fuente", "cliente_abierto")
    return True if proveedor is None else bool(proveedor.cliente_abierto())


def _dueno(ruta):
    """Identidad con la que quedo escrito el archivo en el share (tiene que ser la cuenta de dominio)."""
    try:
        import win32security
        sd = win32security.GetFileSecurity(ruta, win32security.OWNER_SECURITY_INFORMATION)
        nombre, dominio, _ = win32security.LookupAccountSid(None, sd.GetSecurityDescriptorOwner())
        return f"{dominio}\\{nombre}"
    except Exception as e:
        return f"? ({e})"


def _sha256(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for b in iter(lambda: f.read(BLOQUE), b""):
            h.update(b)
    return h.hexdigest()


def _copiar_con_hash(origen, destino, total):
    h = hashlib.sha256()
    hecho, aviso = 0, 1 << 30
    with open(origen, "rb") as fi, open(destino, "xb") as fo:
        for b in iter(lambda: fi.read(BLOQUE), b""):
            h.update(b)
            fo.write(b)
            hecho += len(b)
            if hecho >= aviso:
                print(f"   ... {hecho / 1e9:.1f} / {total / 1e9:.1f} GB", flush=True)
                aviso += 1 << 30
        fo.flush()
        os.fsync(fo.fileno())
    return h.hexdigest()


def _foto_de(ruta_manifiesto, pst):
    """La entrada de `pst` en el manifest_foto.json de la foto remota, que tiene que estar en su misma carpeta
    (la foto y su manifiesto viajan juntos: un manifiesto de otra foto no avala este archivo)."""
    ruta_manifiesto = os.path.abspath(ruta_manifiesto)
    if os.path.normcase(os.path.dirname(ruta_manifiesto)) != os.path.normcase(os.path.dirname(pst)):
        sys.exit(f"--foto tiene que ser el manifiesto de la carpeta de la foto ({os.path.dirname(pst)})")
    with open(ruta_manifiesto, encoding="utf-8-sig") as fh:
        man = json.load(fh)
    entradas = [e for e in man.get("pst") or [] if (e.get("archivo") or "").lower() == os.path.basename(pst).lower()]
    if len(entradas) != 1 or not _HEX64.match(entradas[0].get("sha256") or ""):
        sys.exit(f"el manifiesto {ruta_manifiesto} no trae una foto terminada de {os.path.basename(pst)}")
    return man, entradas[0]


def cmd_copiar(a):
    pst = os.path.abspath(a.pst)
    if not (os.path.isfile(pst) and pst.lower().endswith(".pst")):
        sys.exit(f"no es un .pst existente: {pst}")
    if a.base is None:
        _base_lotes()
        a.base = BASE_DEFAULT
    if not a.permitir_no_unc and not a.base.startswith("\\\\"):
        sys.exit(f"la base tiene que ser una ruta UNC del share (\\\\servidor\\...), no {a.base!r}")
    man_foto, foto = _foto_de(a.foto, pst) if a.foto else (None, None)
    if not os.path.isdir(a.base):
        sys.exit(f"la base no existe en el share: {a.base} -- no se crea: buscar la casa real")
    if any(s in a.lote for s in ("\\", "/")) or a.lote.strip() != a.lote or not a.lote[:8].isdigit():
        sys.exit("--lote es el NOMBRE de la carpeta nueva: 'AAAAMMDD <que trae> de <quien>', sin separadores")
    lote_dir = os.path.join(a.base, a.lote)
    destino = os.path.join(lote_dir, os.path.basename(pst))
    total = os.path.getsize(pst)
    libre = shutil.disk_usage(a.base).free
    print(f"origen : {pst} ({total / 1e9:.2f} GB)")
    print(f"destino: {destino}")
    print(f"libre en el share: {libre / 1e9:.1f} GB")
    problemas = []
    if os.path.exists(lote_dir):
        problemas.append(f"la carpeta del lote ya existe: {lote_dir}")
    if libre < total * 1.1:
        problemas.append("no hay espacio con 10 % de margen")
    if foto:
        # la foto ya es la copia congelada de otra PC: ningun cliente de esta la tiene abierta
        print(f"foto   : de {man_foto.get('pc')} ({foto.get('origen')}), corte {man_foto.get('corte_utc')}")
        if foto.get("bytes") != total:
            problemas.append(f"la foto no pesa lo que dice su manifiesto ({total} != {foto.get('bytes')})")
        if a.via_local:
            problemas.append("--foto y --via-local no van juntos: la foto ya es la copia congelada")
    elif _outlook_abierto():
        problemas.append(textos.t("pst_copiar.cliente_abierto"))
    snapshot = None
    if a.via_local:
        snapshot = os.path.join(a.via_local, os.path.basename(pst))
        print(f"via    : foto local {snapshot} (Outlook cerrado solo mientras se saca)")
        if a.via_local.startswith("\\\\") or not os.path.isdir(a.via_local):
            problemas.append(f"--via-local tiene que ser una carpeta LOCAL existente: {a.via_local}")
        elif shutil.disk_usage(a.via_local).free < total * 1.1:
            problemas.append("no hay espacio local para la foto con 10 % de margen")
        if os.path.exists(snapshot) or os.path.exists(snapshot + ".parcial"):
            problemas.append(f"ya hay una foto local del mismo archivo: {snapshot}")
    for p in problemas:
        print(f"  !! {p}")
    if not a.aplicar:
        print("ENSAYO con problemas: resolverlos antes de --aplicar." if problemas
              else "ENSAYO: no se copio nada. Repetir con --aplicar.")
        return 1 if problemas else 0
    if problemas:
        sys.exit("no se aplica con problemas pendientes")

    st0 = os.stat(pst)
    t0 = datetime.datetime.now()
    fuente, sha_origen = pst, None

    def _origen_intacto():
        st1 = os.stat(pst)
        if (st1.st_size, st1.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns):
            raise RuntimeError("el origen cambio durante la copia (¿se abrio Outlook?)")

    if snapshot:
        # Foto local primero (disco local: minutos): es lo UNICO que necesita el cliente cerrado. Despues
        # se sube la foto, que ya no cambia, y el cliente se puede volver a abrir.
        try:
            sha_origen = _copiar_con_hash(pst, snapshot + ".parcial", total)
            _origen_intacto()
        except BaseException:
            if os.path.exists(snapshot + ".parcial"):
                os.remove(snapshot + ".parcial")
            raise
        os.rename(snapshot + ".parcial", snapshot)
        print(f"foto local lista en {round((datetime.datetime.now() - t0).total_seconds())} s "
              f"(sha256 {sha_origen[:16]}…): Outlook ya se puede abrir.", flush=True)
        fuente = snapshot

    os.mkdir(lote_dir)                       # solo la carpeta del lote: la base ya existia
    parcial = destino + ".parcial"
    try:
        sha_copia = _copiar_con_hash(fuente, parcial, total)
        if snapshot:
            if sha_copia != sha_origen:
                raise RuntimeError(f"HASH DISTINTO: foto {sha_origen} / subida {sha_copia}")
        else:
            _origen_intacto()
            sha_origen = sha_copia
            if foto and sha_copia != foto["sha256"]:
                raise RuntimeError(f"HASH DISTINTO: manifiesto de la foto {foto['sha256']} / subida {sha_copia}")
        print("releyendo el destino ...", flush=True)
        sha_destino = _sha256(parcial)
        if sha_destino != sha_origen:
            raise RuntimeError(f"HASH DISTINTO: origen {sha_origen} / destino {sha_destino}")
    except BaseException:
        if os.path.exists(parcial):
            os.remove(parcial)
        os.rmdir(lote_dir)
        if snapshot:
            print(f"  !! la foto local queda en {snapshot} para reintentar la subida sin cerrar Outlook "
                  "(o borrarla a mano)", file=sys.stderr)
        raise
    os.rename(parcial, destino)

    manifiesto = {
        "lote": a.lote,
        "origen": pst,
        "archivo": os.path.basename(pst),
        "bytes": total,
        "sha256": sha_origen,
        "copiado": t0.isoformat(timespec="seconds"),
        "duracion_s": round((datetime.datetime.now() - t0).total_seconds()),
        "dueno_en_destino": _dueno(destino),
        "via_local": bool(snapshot),
        "transitoria": True,
        "gates_borrado": {"conciliacion": None, "regeneracion": None},
    }
    if foto:
        # el corte del lote es el inicio de la foto en la otra PC, no esta subida
        manifiesto.update(origen=foto["origen"], pc=man_foto.get("pc"), corte_utc=man_foto.get("corte_utc"),
                          foto={"sello": man_foto.get("sello"), "ruta": pst, "sha256": foto["sha256"]})
    with open(os.path.join(lote_dir, MANIFIESTO), "w", encoding="utf-8") as fh:
        json.dump(manifiesto, fh, ensure_ascii=False, indent=1)
    if a.censo:
        with open(a.censo, encoding="utf-8") as fh:
            censo = json.load(fh)
        del_store = [s for s in censo if os.path.normcase(s.get("archivo") or "") == os.path.normcase(pst)]
        if del_store:
            with open(os.path.join(lote_dir, "censo_outlook.json"), "w", encoding="utf-8") as fh:
                json.dump(del_store, fh, ensure_ascii=False, indent=1)
        else:
            print(f"  !! el censo {a.censo} no trae el store de {pst}: no se guardo")
    if snapshot:
        os.remove(snapshot)                  # la copia transitoria vive en el share, no en la PC
    print(f"OK  sha256 {sha_origen}")
    print(f"    {manifiesto['duracion_s']} s · escrito como {manifiesto['dueno_en_destino']}")
    print(f"    📁 {lote_dir}")
    return 0


def cmd_verificar(a):
    with open(os.path.join(a.lote_dir, MANIFIESTO), encoding="utf-8") as fh:
        m = json.load(fh)
    ruta = os.path.join(a.lote_dir, m["archivo"])
    sha = _sha256(ruta)
    ok = sha == m["sha256"] and os.path.getsize(ruta) == m["bytes"]
    print(f"{'OK ' if ok else 'MAL'} {ruta}\n    manifiesto {m['sha256']}\n    releido    {sha}")
    return 0 if ok else 1


# ------------------------------------------------------------------------------------------
# borrar: gates de regeneracion o cierre automatico con dispensa, copia cruda y staging
# ------------------------------------------------------------------------------------------

def _leer_gate(ruta):
    """(dict o None, sha256 de los bytes o None, error o None)."""
    if not os.path.isfile(ruta):
        return None, None, "no existe"
    with open(ruta, "rb") as fh:
        crudo = fh.read()
    try:
        datos = json.loads(crudo.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return None, hashlib.sha256(crudo).hexdigest(), f"JSON ilegible ({e})"
    if not isinstance(datos, dict):
        return None, hashlib.sha256(crudo).hexdigest(), "no es un objeto JSON"
    return datos, hashlib.sha256(crudo).hexdigest(), None


def validar_cuadre(c, lote):
    errores = []
    if c.get("modo") != "lote":
        errores.append(f"no es un cuadre de `reconstruir.py arbol --lote` (modo {c.get('modo')!r})")
    if c.get("lote") != lote:
        errores.append(f"es de otro lote ({c.get('lote')!r})")
    tot = c.get("totales") or {}
    if c.get("verde") is not True or tot.get("sin_explicar") != 0 or tot.get("conciliacion_sin_explicar") != 0 \
            or c.get("motivos"):
        errores.append(f"NO está en verde (sin explicar {tot.get('sin_explicar')!r}, conciliación "
                       f"{tot.get('conciliacion_sin_explicar')!r}, motivos {len(c.get('motivos') or [])})")
    return errores


def validar_aprobacion(a, lote, cuadre_sha256):
    """Esquema mínimo de `aprobacion_regeneracion.json` (README, contratos)."""
    errores = []
    if a.get("lote") != lote:
        errores.append(f"es de otro lote ({a.get('lote')!r})")
    if not _HEX64.match(str(a.get("pst_regenerado_sha256") or "")):
        errores.append("pst_regenerado_sha256 no es un SHA-256 (64 hex en minúscula)")
    if not str(a.get("aprobado_por") or "").strip():
        errores.append("falta aprobado_por (quién dio el OK humano)")
    try:
        datetime.datetime.fromisoformat(str(a.get("fecha") or "").replace("Z", "+00:00"))
    except ValueError:
        errores.append(f"fecha no es ISO 8601 ({a.get('fecha')!r})")
    if a.get("comparar") != "verde":
        errores.append(f"el resultado de comparar no es 'verde' ({a.get('comparar')!r})")
    if a.get("cuadre_sha256") != cuadre_sha256:
        errores.append("cuadre_sha256 no es el del cuadre.json presente (¿se volvió a correr reconstruir.py "
                       "arbol después del OK?)")
    return errores


def _indice_verde(i):
    return (isinstance(i, dict) and i.get("ok") is True and isinstance(i.get("registro"), int)
            and i.get("registro") == i.get("indice")
            and all(i.get(k) == 0 or i.get(k) == [] for k in (
                "faltan", "sobran", "area_distinta", "repetidas", "bucket_distinto", "registro_incoherente")))


def validar_cierre_automatico(c, manifiesto):
    """Dispensa explícita de la regeneración, atada al PST y a evidencias automáticas releídas.

    Nunca se convierte en aprobacion_regeneracion.json. El cierre de fuentes o la
    conciliación identifican el lote; el índice global por sí solo no lo habilita.
    """
    errores = []
    if c.get("modo") != "cierre_automatico_con_dispensa" or c.get("version") != 1:
        errores.append("modalidad de cierre desconocida")
    for k in ("lote", "bytes", "sha256"):
        if c.get(k) != manifiesto.get(k):
            errores.append(f"{k} no coincide con el manifiesto del PST")
    if c.get("regeneracion_realizada") is not False or c.get("muestreo_realizado") is not False:
        errores.append(textos.t("pst_copiar.cierre_sin_regeneracion"))
    d = c.get("dispensa") or {}
    quienes = config.valor("aprobacion.dispensa_por")
    if d.get("por") not in quienes or not str(d.get("motivo") or "").strip():
        errores.append(textos.t("pst_copiar.falta_dispensa", por=" o ".join(quienes)))
    try:
        datetime.datetime.fromisoformat(d.get("fecha") or "")
    except (TypeError, ValueError):
        errores.append("fecha de dispensa inválida")
    pruebas = {}
    for rol, ref in (c.get("evidencias") or {}).items():
        if not isinstance(ref, dict):
            errores.append(f"evidencia {rol} inválida")
            continue
        p, sha, err = _leer_gate(ref.get("ruta") or "")
        if err or not _HEX64.fullmatch(str(ref.get("sha256") or "")) or sha != ref.get("sha256"):
            errores.append(f"evidencia {rol} ausente o modificada")
        else:
            pruebas[rol] = p
    for rol in ("estado", "limpieza", "resumen"):
        if rol not in pruebas:
            errores.append(f"falta evidencia {rol}")
    estado = pruebas.get("estado", {})
    if (estado.get("ok") is not True or estado.get("error") or estado.get("sin_explicar") != 0
            or estado.get("pendientes_meta") != 0 or estado.get("identidades_sin_grupo") != []
            or not _indice_verde(estado.get("indice"))):
        errores.append("estado de ingesta/integridad/ACL/índice pendiente")
    limpieza = pruebas.get("limpieza", {})
    if limpieza.get("ok") is not True or not _indice_verde(limpieza.get("indice")):
        errores.append("limpieza e índice sin verificar")
    resumen = pruebas.get("resumen", {})
    if resumen.get("ok") is not True or resumen.get("limpieza_indices_verificada") is not True:
        errores.append("cierre conjunto incompleto")
    # Los recibos individuales deben pertenecer al manifiesto del cierre conjunto.
    hashes = resumen.get("archivos_sha256") or {}
    for rol, ref in (c.get("evidencias") or {}).items():
        if rol != "resumen" and isinstance(ref, dict):
            if hashes.get(os.path.basename(ref.get("ruta") or "")) != ref.get("sha256"):
                errores.append(f"evidencia {rol} ajena al cierre conjunto")
    conciliacion, fuentes = pruebas.get("conciliacion"), pruebas.get("fuentes")
    if not conciliacion and not fuentes:
        errores.append("falta conciliación del lote o cierre exacto de sus fuentes")
    for rol, p in (("conciliacion", conciliacion), ("fuentes", fuentes)):
        if p is not None and p.get("lote") != manifiesto.get("lote"):
            errores.append(f"{rol} es de otro lote")
    if conciliacion:
        av, tot = conciliacion.get("antivirus") or {}, conciliacion.get("totales") or {}
        if (tot.get("sin_explicar") != 0 or tot.get("pendiente_meta") != 0 or tot.get("error_parser") != 0
                or av.get("corrido") is not True or av.get("sin_escanear") != []
                or (conciliacion.get("marcas") or {}).get("sin_cruzar_con_sensitivity", 0) != 0
                or any(f.get("sin_explicar") != 0 for f in conciliacion.get("carpetas", []))):
            errores.append("conciliación/antivirus/marcas del lote pendientes")
    if fuentes:
        if (fuentes.get("ok") is not True or fuentes.get("sin_explicar") != 0
                or not isinstance(fuentes.get("fuentes_reales"), int)
                or fuentes.get("fuentes_esperadas") != fuentes.get("fuentes_reales")
                or any(f.get("sin_explicar") != 0 for f in fuentes.get("carpetas", []))):
            errores.append("fuentes del lote sin conciliar")
    return errores


def cmd_cerrar_automatico(a):
    with open(os.path.join(a.lote_dir, MANIFIESTO), encoding="utf-8") as fh:
        m = json.load(fh)
    evidencias = {}
    for valor in a.evidencia:
        rol, sep, ruta = valor.partition("=")
        if not sep or rol not in {"estado", "limpieza", "resumen", "conciliacion", "fuentes"} or rol in evidencias:
            sys.exit("--evidencia requiere rol=ruta, sin repetir roles")
        ruta = os.path.abspath(ruta)
        _, sha, err = _leer_gate(ruta)
        if err:
            sys.exit(f"evidencia {rol}: {err}")
        evidencias[rol] = {"ruta": ruta, "sha256": sha}
    c = {"version": 1, "modo": "cierre_automatico_con_dispensa",
         **{k: m[k] for k in ("lote", "bytes", "sha256")},
         "dispensa": {"por": a.dispensado_por, "motivo": a.motivo, "fecha": a.fecha_dispensa},
         "regeneracion_realizada": False, "muestreo_realizado": False, "evidencias": evidencias}
    errores = validar_cierre_automatico(c, m)
    for e in errores:
        print(f"  !! {e}")
    if errores:
        return 1
    destino = os.path.join(a.lote_dir, CIERRE_AUTOMATICO)
    print(f"cierre automático verificado: {m['lote']} · {m['bytes']} bytes · dispensa de {a.dispensado_por}")
    if a.aplicar:
        with open(destino + ".parcial", "w", encoding="utf-8") as fh:
            json.dump(c, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(destino + ".parcial", destino)
        releido, _, err = _leer_gate(destino)
        if err or releido != c:
            raise RuntimeError("cierre automático distinto al releer")
        print(f"OK cierre archivado y releído: {destino}")
    else:
        print("ENSAYO: evidencias verdes; no se escribió el cierre ni se borró nada.")
    return 0


def _tamano(ruta):
    if os.path.isfile(ruta):
        return os.path.getsize(ruta)
    total = 0
    for base, _dirs, archivos in os.walk(ruta):
        for n in archivos:
            try:
                total += os.path.getsize(os.path.join(base, n))
            except OSError:
                pass
    return total


def validar_staging(staging, lote, lote_dir):
    problemas, objetivos = [], []
    for r in staging or ():
        p = os.path.abspath(r)
        if rutas.es_remota(p):
            problemas.append(f"--staging tiene que ser LOCAL (el staging es de la PC), no {r}")
        elif os.path.dirname(p) == p:
            problemas.append(f"--staging no puede ser la raíz de una unidad: {r}")
        elif not os.path.basename(p).startswith(lote):
            problemas.append(f"--staging {r}: su nombre no empieza con el del lote (así nunca se borra otra cosa)")
        elif os.path.normcase(p).startswith(os.path.normcase(os.path.abspath(lote_dir))):
            problemas.append(f"--staging {r} está dentro de la carpeta del lote del fileserver")
        elif not os.path.exists(p):
            problemas.append(f"--staging no existe: {r}")
        else:
            objetivos.append({"ruta": p, "tipo": "carpeta" if os.path.isdir(p) else "archivo",
                              "bytes": _tamano(p)})
    return problemas, objetivos


def _quitar_solo_lectura(funcion, ruta, _exc):
    os.chmod(ruta, stat.S_IWRITE)
    funcion(ruta)


def _borrar_carpeta(ruta):
    if sys.version_info >= (3, 12):
        shutil.rmtree(rutas.ruta_larga(ruta), onexc=_quitar_solo_lectura)
    else:
        shutil.rmtree(rutas.ruta_larga(ruta), onerror=_quitar_solo_lectura)


def cmd_borrar(a):
    lote_dir = os.path.abspath(a.lote_dir) if a.permitir_no_unc else a.lote_dir
    if not a.permitir_no_unc and not lote_dir.startswith("\\\\"):
        sys.exit(f"--lote-dir tiene que ser la ruta UNC del share (\\\\servidor\\...), no {lote_dir!r}")
    ruta_manifiesto = os.path.join(lote_dir, MANIFIESTO)
    if not os.path.isfile(ruta_manifiesto):
        sys.exit(f"no hay {MANIFIESTO} en {lote_dir}: no es la carpeta de un lote")
    with open(ruta_manifiesto, encoding="utf-8") as fh:
        m = json.load(fh)
    lote = m.get("lote")
    if not lote or os.path.basename(os.path.normpath(lote_dir)) != lote:
        sys.exit(f"el manifiesto es del lote {lote!r} y la carpeta se llama "
                 f"{os.path.basename(os.path.normpath(lote_dir))!r}")
    problemas = []
    archivo = m.get("archivo") or ""
    if (not archivo or os.path.basename(archivo) != archivo or not archivo.lower().endswith(".pst")
            or m.get("transitoria") is not True):
        sys.exit("el manifiesto no identifica una copia PST transitoria segura")
    if not a.permitir_no_unc:
        base = os.path.normcase(os.path.realpath(_base_lotes()))
        destino = os.path.normcase(os.path.realpath(lote_dir))
        if os.path.dirname(destino) != base:
            sys.exit(_texto("pst_copiar.borrar_fuera_de_base"))

    cierre, sha_cierre = None, None
    cuadre, sha_cuadre, aprob, sha_aprob = None, None, None, None
    if a.cierre_automatico:
        cierre, sha_cierre, err = _leer_gate(a.cierre_automatico)
        if err:
            problemas.append(f"cierre automático: {err}")
        else:
            problemas += validar_cierre_automatico(cierre, m)
    elif not a.trabajo:
        sys.exit("borrar requiere --trabajo o --cierre-automatico")

    if not a.cierre_automatico:
        cuadre, sha_cuadre, aprob, sha_aprob, p_gates = _gates_regeneracion(a.trabajo, lote)
        problemas += p_gates

    pst = os.path.join(lote_dir, archivo)
    if os.path.normcase(os.path.dirname(os.path.realpath(pst))) != os.path.normcase(os.path.realpath(lote_dir)):
        sys.exit("el PST resuelve fuera de la carpeta del lote")
    pst_presente = os.path.isfile(pst)
    if pst_presente and os.path.getsize(pst) != m["bytes"]:
        problemas.append(f"el .pst del lote no pesa lo que dice el manifiesto ({os.path.getsize(pst)} ≠ {m['bytes']})")
    if not pst_presente and not m.get("borrado"):
        problemas.append("la copia cruda falta sin constancia de borrado")
    p_staging, objetivos = validar_staging(a.staging, lote, lote_dir)
    problemas += p_staging

    print(f"lote   : {lote}")
    print(f"copia  : {pst} ({m['bytes'] / 1e9:.2f} GB, sha256 {m['sha256']})" + ("" if pst_presente else " -- ya no está"))
    for o in objetivos:
        print(f"staging: {o['ruta']} ({o['tipo']}, {o['bytes'] / 1e9:.2f} GB)")
    if not a.staging:
        print("staging: (ningún --staging: solo se borraría la copia cruda)")
    if a.cierre_automatico:
        print(_texto("pst_copiar.gates_cierre", estado="OK" if cierre and not problemas else "NO"))
    else:
        print(f"gates  : cuadre {'OK' if cuadre and not validar_cuadre(cuadre, lote) else 'NO'} · aprobación "
              f"{'OK' if aprob and not validar_aprobacion(aprob, lote, sha_cuadre) else 'NO'}")
    for p in problemas:
        print(f"  !! {p}")
    if not a.aplicar:
        print("ENSAYO con problemas: el borrado se rehúsa hasta resolverlos." if problemas
              else textos.t("pst_copiar.borrar_ensayo"))
        return 1 if problemas else 0
    if problemas:
        sys.exit("no se borra nada con gates o problemas pendientes")

    fecha = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    if pst_presente:
        os.remove(pst)
    if os.path.exists(pst):
        raise RuntimeError(f"el .pst sigue existiendo después de borrarlo: {pst}")
    for o in objetivos:
        if o["tipo"] == "carpeta":
            _borrar_carpeta(o["ruta"])
        else:
            os.remove(o["ruta"])
        if os.path.exists(o["ruta"]):
            raise RuntimeError(f"el staging sigue existiendo después de borrarlo: {o['ruta']}")

    m["gates_borrado"] = ({"modalidad": "cierre_automatico_con_dispensa",
                           "cierre_automatico": dict(cierre, cierre_sha256=sha_cierre)} if cierre else {
        "conciliacion": {"cuadre_sha256": sha_cuadre, "verde": True, "totales": cuadre.get("totales")},
        "regeneracion": dict(aprob, aprobacion_sha256=sha_aprob),
    })
    m["borrado"] = m.get("borrado") or {"fecha_utc": fecha, "archivo": m["archivo"], "sha256": m["sha256"],
                                        "bytes": m["bytes"], "estaba": pst_presente}
    m["borrado"]["staging"] = m["borrado"].get("staging", []) + [{"ruta": o["ruta"], "bytes": o["bytes"]}
                                                               for o in objetivos]
    parcial = ruta_manifiesto + ".parcial"
    with open(parcial, "w", encoding="utf-8") as fh:
        json.dump(m, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(parcial, ruta_manifiesto)
    with open(ruta_manifiesto, encoding="utf-8") as fh:
        if json.load(fh) != m:
            raise RuntimeError(f"el manifiesto releído no coincide con lo escrito: {ruta_manifiesto}")

    print(f"OK  copia cruda borrada (releído: no existe) · sha256 {m['sha256']} · {m['bytes']} bytes · "
          f"{m['borrado']['fecha_utc']}")
    for o in objetivos:
        print(f"    staging borrado (releído): {o['ruta']} ({o['bytes']} bytes)")
    print(f"    gates anotados en {ruta_manifiesto}")
    return 0


def _gates_regeneracion(trabajo, lote):
    problemas = []
    cuadre, sha_cuadre, err = _leer_gate(os.path.join(trabajo, CUADRE))
    if err:
        problemas.append(f"gate 1 (conciliación): {CUADRE} en {trabajo}: {err} -- lo escribe "
                         "`reconstruir.py arbol --lote ... --conciliacion ...` y tiene que dar verde")
    else:
        problemas += [f"gate 1 (conciliación): {CUADRE} {e}" for e in validar_cuadre(cuadre, lote)]
    aprob, sha_aprob, err = _leer_gate(os.path.join(trabajo, APROBACION))
    if err:
        problemas.append(textos.t("pst_copiar.gate_regeneracion", aprobacion=APROBACION, trabajo=trabajo, error=err))
    else:
        problemas += [f"gate 2 (regeneración): {APROBACION} {e}" for e in validar_aprobacion(aprob, lote, sha_cuadre)]

    return cuadre, sha_cuadre, aprob, sha_aprob, problemas



def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Copia cruda transitoria de un .pst al fileserver (SHA-256 releido).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("copiar", help="copia el .pst a una carpeta de lote nueva (ensayo sin --aplicar)")
    p.add_argument("--pst", required=True)
    p.add_argument("--lote", required=True, help="'AAAAMMDD correo <casilla> de <quien>'")
    p.add_argument("--base", default=BASE_DEFAULT, help=f"carpeta existente del share (default {BASE_DEFAULT})")
    p.add_argument("--censo", help="salida de `outlook_read.py arbol --todas --json`")
    p.add_argument("--via-local", help="carpeta LOCAL para una foto previa: Outlook cerrado solo mientras se saca")
    p.add_argument("--foto", help="manifest_foto.json de foto_remota.py: el --pst es esa foto congelada de otra PC")
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--permitir-no-unc", action="store_true", help=argparse.SUPPRESS)  # SOLO tests
    p = sub.add_parser("verificar", help="re-hashea el .pst de un lote y lo compara con su manifiesto")
    p.add_argument("--lote-dir", required=True)
    p = sub.add_parser("borrar", help="borra la copia cruda y el staging del lote (gates: cuadre verde + "
                                      "regeneración aprobada; ensayo sin --aplicar)")
    p.add_argument("--lote-dir", required=True, help="carpeta UNC del lote (la que tiene manifest_lote.json)")
    p.add_argument("--trabajo",
                   help=f"carpeta de trabajo local del lote: tiene {CUADRE} y {APROBACION}")
    p.add_argument("--cierre-automatico", help=textos.t("pst_copiar.ayuda_cierre_automatico"))
    p.add_argument("--staging", action="append",
                   help="ruta LOCAL a borrar cuyo nombre empieza con el del lote (repetible): .tar, trabajo, árbol...")
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--permitir-no-unc", action="store_true", help=argparse.SUPPRESS)  # SOLO tests
    p = sub.add_parser("cerrar-automatico", help=textos.t("pst_copiar.ayuda_cerrar_automatico"))
    p.add_argument("--lote-dir", required=True)
    p.add_argument("--dispensado-por", required=True, choices=config.valor("aprobacion.dispensa_por", None))
    p.add_argument("--motivo", required=True)
    p.add_argument("--fecha-dispensa", required=True, help="fecha ISO de la decisión humana")
    p.add_argument("--evidencia", action="append", required=True, help="rol=ruta JSON; estado, resumen, limpieza, conciliacion o fuentes")
    p.add_argument("--aplicar", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "borrar" and a.cierre_automatico and a.trabajo:
        ap.error("--trabajo y --cierre-automatico son modalidades excluyentes")
    return {"copiar": cmd_copiar, "verificar": cmd_verificar, "borrar": cmd_borrar,
            "cerrar-automatico": cmd_cerrar_automatico}[a.cmd](a)


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())
