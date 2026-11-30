r"""parsear.py - plugin `pst` de `archivo.fuente/1`: convierte un `.pst` (el archivo de datos de un cliente de correo)
en un `<lote>.tar` (CONTRATO §5.2) con `readpst`. Corre DENTRO del contenedor de `Dockerfile` (sin red) o en cualquier
equipo Linux con `readpst` y `libfaketime`.

Que hace:
  1. valida el .pst (existe, y si vino --sha256, que coincida) ANTES de tocar nada.
  2. corre `readpst` (pst-utils) para explotar el pst en un arbol <carpeta>/<n>.eml bajo un directorio
     de trabajo INTERNO (nunca en /out: eso lo pisaria antes de tener el .tar final), con la
     semilla de `rand()` fija (libfaketime): mismo .pst + misma semilla -> mismos boundaries -> mismos bytes.
  2b. cuerpo RTF (`rtf_cuerpo.py`): readpst corre SIN `-b` y cada `.eml` pasa por `procesar_eml`: donde el
     mensaje (o un mensaje adjunto) ya tiene cuerpo, la parte `rtf-body.rtf` se saca y queda byte a byte lo
     que daba `-b`; donde NO tiene, el RTF se convierte en su cuerpo (text/html o text/plain, marcado).
  3. recorre ese arbol en orden alfabetico estable, calculando bytes/sha256/Message-ID/Date de cada
     .eml (headers nomas, con el modulo `email`, tolerante a headers rotos).
  4. empaqueta todo en /out/<lote>.tar sin comprimir, deterministico, borrando cada .eml del disco
     apenas entra al tar (para no tener nunca 2x el tamano del pst en disco a la vez).

Uso:
    python3 parsear.py --pst /in/<archivo>.pst --lote "<lote>" --out /out \
        [--sha256 <sha256 esperado>] [--jobs N] [--semilla S]
    python -m archivo parsear ...        (lo mismo, con el componente instalado)

Como proveedor de `archivo.fuente/1` (capacidad `parsear`) expone `parsear(pst, lote, out, ...)`, que corre esta misma
tuberia y devuelve `{"tar", "sha256_tar", "lote_json"}`. Este archivo y `rtf_cuerpo.py` son stdlib pura y se copian
juntos a la imagen (`Dockerfile`): por eso no importan nada del componente.

Invariante: no escribe contenido de correo (asunto, cuerpo) en su propio stdout/stderr; Message-ID y
Date son metadatos de enrutamiento, no cuerpo -- igual que ya expone censo_fuente.json del contrato.

El post-proceso (arbol en disco -> jsonl/censo/tar) esta factorizado en funciones sin dependencia de
`readpst`: las pruebas las ejercitan armando un arbol sintetico, y corren en Windows.
"""
import argparse
import datetime
import email.parser
import email.policy
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile

try:
    from . import rtf_cuerpo
except ImportError:                    # suelto (`python3 /app/parsear.py` en la imagen): rtf_cuerpo.py esta al lado
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import rtf_cuerpo  # noqa: E402

#: Capacidades del proveedor de `archivo.fuente/1` (CONTRATO §2.3): este plugin solo parsea.
capacidades = frozenset({"parsear"})

BLOQUE = 8 * 1024 * 1024          # lectura en bloques para hashear (igual criterio que pst_copiar.py)
HERRAMIENTA = "readpst"
MODO_FIJO = 0o644                 # modo fijo de cada miembro del tar (determinismo)

# Opciones de `readpst` (pst-utils 0.6.76-1.1build1, man en manpages.ubuntu.com/noble/man1/readpst.1.html,
# leido 260927 via WebFetch). Cada una justificada porque el pedido las pide puntual:
#   -e       un archivo POR MENSAJE con extension segun tipo (.eml/.ics/.vcf) + arbol de carpetas como
#            en el PST. Es el modo "-M" (MH/rfc822) pero con extension; a proposito NO usamos "-r"
#            (formato Recursivo): ese modo junta TODOS los mensajes de una carpeta en un solo 'mbox',
#            justo lo opuesto de "un .eml por mensaje" que pide el contrato.
#   -t e     procesa SOLO items de tipo email (deja afuera appointment/journal/contact). La herramienta
#            SI permite filtrar por tipo, asi que no hace falta contar aparte lo que no es correo (esa
#            era la salida prevista solo si la herramienta NO lo permitiera); ademas el modelo de acceso (CONTRATO §5)
#            establece que lo no-correo no entra al archivo, sigue solo en el PST de la PC.
#   -D       incluye Elementos eliminados -- la decision de que entra la toma la ingesta, no el parser.
#   (sin -b) -b descarta el RTF comprimido (PR_RTF_COMPRESSED) y con eso PERDIA el cuerpo de los items que
#            Outlook guarda solo como RTF (sin PR_BODY ni PR_HTML: medido 261002 en el lote UY, 47 cuerpos
#            -- 35 mails y 12 mensajes adjuntos --, la mayoria HTML encapsulado \fromhtml1). Sin -b readpst
#            agrega el RTF ya descomprimido como adjunto `rtf-body.rtf`; lo resuelve el paso 2b
#            (rtf_cuerpo.procesar_eml): se descarta donde hay otro cuerpo -- exactamente la salida de -b -- y
#            se convierte en el cuerpo donde no lo hay.
#   -8      body en UTF-8 cuando hay version UTF-8 disponible. Los HEADERS del .eml quedan en su
#            codificacion MIME original (RFC 2047, p.ej. "=?UTF-8?Q?...?="); igual da lo mismo aca
#            porque este script los lee con el modulo `email` (compat32), que decodifica eso al
#            parsear sin importar como este el .eml en disco -- es la mejor perilla que da la
#            herramienta para "headers en UTF-8" y no cambia lo que terminamos guardando.
#   -j N     jobs en paralelo (viene de --jobs de ESTE script; 0 = secuencial, default). No afecta el
#            determinismo del .tar final: el orden lo imponemos nosotros despues, en empaquetar_tar
#            (segunda pasada sobre el arbol ya completo), no el orden en que readpst termina cada
#            carpeta.
#   -o DIR   directorio de salida -- tiene que existir antes (lo crea este script con TemporaryDirectory).
#   -q       modo silencioso (solo errores). Sin esto, readpst imprime "Processing Folder ..." por
#            cada una de hasta ~640 carpetas; con -q ese ruido no aparece pero los errores SI (segun
#            el propio man), que es lo que importa para herramienta.log.
# check_filename() en libpst/src/readpst.c reemplaza '/', '\' y ':' por '_' en nombres de carpeta
# (fuente: github.com/pst-format/libpst, leido 260927) -- no hay forma de distinguir aca un '_'
# original de uno generado (este modulo no recibe el censo real de Outlook para comparar), asi que
# detectar_carpetas_alteradas() marca las carpetas con '_' como POSIBLES nomas, nunca como certeza.
OPCIONES_READPST = ["-e", "-t", "e", "-D", "-8", "-q"]

# Semilla de rand(): readpst hace srand(time(NULL)) al arrancar y saca de rand() el boundary MIME de cada
# mensaje (y el nombre del .ics de una convocatoria): dos corridas sobre el MISMO .pst daban .eml distintos
# (y SHA-256 distintos para todo). Se fija el reloj de readpst con libfaketime (FAKETIME congelado en la
# semilla; TZ=UTC como el contenedor de siempre): misma semilla -> mismos bytes. Default: derivada del
# SHA-256 del .pst (reproducible sin anotar nada); --semilla para reproducir un tar viejo (la semilla de un
# tar ya hecho se recupera de sus boundaries: README del parser).
LIBFAKETIME = "/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1"


def semilla_de(sha256_pst):
    """Semilla por defecto: los primeros 28 bits del SHA-256 del .pst (un epoch de 1970-1978: el valor da igual,
    solo tiene que ser el mismo para el mismo .pst)."""
    return int(sha256_pst[:7], 16)


def _sha256_archivo(ruta):
    """Sha256 de un archivo leido en bloques (nunca carga el archivo entero a memoria)."""
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for b in iter(lambda: f.read(BLOQUE), b""):
            h.update(b)
    return h.hexdigest()


def validar_pst(ruta_pst, sha256_esperado):
    """Existencia + (si vino) hash ANTES de correr nada. Devuelve el sha256 real: se guarda en
    lote.json como sha256_origen se haya pedido verificar o no (el contrato lo exige siempre)."""
    if not os.path.isfile(ruta_pst):
        sys.exit(f"no existe el .pst: {ruta_pst}")
    sha_real = _sha256_archivo(ruta_pst)
    if sha256_esperado and sha256_esperado.strip().lower() != sha_real.lower():
        sys.exit(f"SHA-256 no coincide: esperado {sha256_esperado} / real {sha_real} -- no se toca nada")
    return sha_real


def entorno_semilla(semilla, base=None):
    """Entorno de readpst con el reloj congelado en `semilla` (srand(time) -> rand() reproducible)."""
    if not os.path.isfile(LIBFAKETIME):
        sys.exit(f"no se encontro {LIBFAKETIME} (libfaketime) -- revisar el build de la imagen")
    env = dict(os.environ if base is None else base)
    env.update({"LD_PRELOAD": LIBFAKETIME, "FAKETIME": str(int(semilla)), "FAKETIME_FMT": "%s", "TZ": "UTC"})
    return env


def correr_readpst(ruta_pst, workdir, jobs, semilla):
    """Corre readpst con OPCIONES_READPST + -j/-o sobre ruta_pst, escribiendo bajo workdir (interno
    del contenedor, nunca /out), con el reloj congelado en `semilla`. Devuelve (opciones_usadas,
    stderr_bytes, version_texto). No revienta si readpst termina con items salteados (codigo != 0): el
    arbol que haya generado igual se recorre y el humano decide con el resumen + herramienta.log si el
    lote sirve. Con --jobs > 0 cada proceso hijo hereda el estado de rand(): sigue siendo determinista
    solo si el reparto de carpetas lo es; el default (0, secuencial) es el que se verifico."""
    try:
        v = subprocess.run(["readpst", "-V"], capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("no se encontro el binario `readpst` (pst-utils) -- revisar el build de la imagen")
    version = (v.stdout or v.stderr).strip()
    opciones = OPCIONES_READPST + ["-j", str(jobs), "-o", str(workdir)]
    r = subprocess.run(["readpst"] + opciones + [str(ruta_pst)], capture_output=True, env=entorno_semilla(semilla))
    if r.returncode != 0:
        print(f"!! readpst devolvio {r.returncode} (detalle en herramienta.log dentro del .tar)", file=sys.stderr)
    return opciones, r.stderr, version


def procesar_cuerpos_rtf(workdir):
    """Paso 2b: cada .eml del arbol por `rtf_cuerpo.procesar_eml`, reescrito en su lugar solo si cambio.
    Devuelve el contador sumado (va a lote.json -> cuerpo_rtf): `rtf_descartado` (habia otro cuerpo: quedo
    como con -b), `cuerpo_rtf_html`/`cuerpo_rtf_texto`/`cuerpo_rtf_plano` (cuerpo recuperado), `rtf_sin_convertir`
    (quedo el adjunto rtf-body.rtf), `anomalias` (estructura ajena con un rtf-body.rtf: sin tocar), `emls_con_cuerpo_
    recuperado` (archivos con al menos un cuerpo recuperado o conservado). Nunca imprime contenido."""
    total = {}
    for raiz, _dirs, archivos in os.walk(workdir):
        for nombre in archivos:
            if not nombre.endswith(".eml"):
                continue
            ruta = pathlib.Path(raiz) / nombre
            try:
                datos = ruta.read_bytes()
            except OSError:
                continue                       # lo cuenta escanear_arbol como error de lectura
            nuevo, cont = rtf_cuerpo.procesar_eml(datos)
            for k, v in cont.items():
                total[k] = total.get(k, 0) + v
            if any(k.startswith("cuerpo_rtf_") or k == "rtf_sin_convertir" for k in cont):
                total["emls_con_cuerpo_recuperado"] = total.get("emls_con_cuerpo_recuperado", 0) + 1
            if nuevo is not datos:
                tmp = ruta.with_name(nombre + ".tmp")
                tmp.write_bytes(nuevo)
                os.replace(tmp, ruta)
    return dict(sorted(total.items()))


def normalizar_carpeta(ruta_relativa):
    """<ruta relativa al workdir de readpst, con el separador de ESTE SO> -> carpeta en formato censo
    de Outlook: sin la carpeta raiz del store, separador '/', resto tal cual en UTF-8.

    readpst SIEMPRE mete un directorio para el item raiz del store antes de descender a "Bandeja de
    entrada"/"Elementos enviados"/etc: en libpst/src/readpst.c, process() llama create_enter_dir()
    con el item EXTERIOR antes del for que recorre sus hijos (confirmado en el fuente, 260927). Por
    eso alcanza con descartar el primer segmento, siempre.

    Usa pathlib.PurePath(...).parts (no un string.split a mano) para no depender de si este proceso
    corre en Linux -- produccion, separador '/' -- o Windows -- test_parsear.py, separador '\\'."""
    partes = pathlib.PurePath(ruta_relativa).parts
    return "/".join(partes[1:])


def _orden_archivo(nombre):
    """Los .eml de `readpst -e` se llaman '<n>.eml' (n = 1, 2, 3...). Orden NUMERICO si el nombre
    matchea ese patron (1, 2, ..., 10 -- no 1, 10, 2); si no matchea (no deberia pasar con readpst,
    pero no confiamos ciegamente en la herramienta), alfabetico y despues de los numericos."""
    stem = nombre.rsplit(".", 1)[0]
    return (0, int(stem)) if stem.isdigit() else (1, nombre)


def _campos_publicos(m):
    """mensajes.jsonl es contrato cerrado (6 campos exactos): saca las claves internas (`_disco`)
    que usa empaquetar_tar para volver a abrir el archivo en disco."""
    return {k: v for k, v in m.items() if not k.startswith("_")}


def escanear_arbol(workdir):
    """Recorre el arbol que dejo `readpst -e -o workdir ...` (o uno sintetico, en los tests: esta
    funcion NO depende de readpst). Devuelve (mensajes, errores, carpetas_vistas):
      - mensajes: lista ordenada (carpeta, despues numero de archivo) de dicts con archivo/carpeta/
        bytes/sha256/message_id/fecha (+ "_disco", uso interno) -- uno por .eml encontrado.
      - errores: cuantos .eml no se pudieron ni leer (n_errores de lote.json).
      - carpetas_vistas: TODAS las carpetas que existen en el arbol, incluidas las que quedaron con
        cero mensajes (p.ej. tras el filtro -t e) -- asi censo_fuente.json no pierde carpetas que el
        store SI tenia."""
    workdir = pathlib.Path(workdir)
    carpetas_vistas = set()
    crudos = []                                        # (carpeta, nombre, ruta_absoluta)
    for raiz, _dirs, archivos in os.walk(workdir):
        rel_dir = pathlib.Path(raiz).relative_to(workdir)
        n = len(rel_dir.parts)
        if n >= 2 or (n == 1 and archivos):
            # n==1 sin archivos es la carpeta raiz del store misma (create_enter_dir del item
            # exterior): no es una carpeta real del censo, se descarta salvo que -- de forma
            # anomala -- tenga mensajes puestos directamente ahi.
            carpetas_vistas.add(normalizar_carpeta(rel_dir))
        for nombre in sorted(archivos):
            ruta = pathlib.Path(raiz) / nombre
            carpeta = normalizar_carpeta(ruta.relative_to(workdir).parent)
            crudos.append((carpeta, nombre, ruta))
    crudos.sort(key=lambda t: (t[0], _orden_archivo(t[1])))

    mensajes = []
    errores = 0
    for carpeta, nombre, ruta in crudos:
        archivo = f"eml/{nombre}" if not carpeta else f"eml/{carpeta}/{nombre}"
        entrada = {
            "archivo": archivo,
            "carpeta": carpeta,
            "bytes": None,
            "sha256": None,
            "message_id": None,
            "fecha": None,
            "_disco": str(ruta),
        }
        try:
            entrada["bytes"] = ruta.stat().st_size
            entrada["sha256"] = _sha256_archivo(ruta)
        except OSError as e:
            print(f"!! no se pudo leer {carpeta}/{nombre}: {e}", file=sys.stderr)
            errores += 1
            mensajes.append(entrada)
            continue
        try:
            with open(ruta, "rb") as fh:
                cabeceras = email.parser.BytesHeaderParser(policy=email.policy.compat32).parse(fh)
            mid = cabeceras.get("Message-ID")
            fecha = cabeceras.get("Date")
            entrada["message_id"] = str(mid) if mid is not None else None
            entrada["fecha"] = str(fecha) if fecha is not None else None
        except Exception as e:
            # headers rotos de verdad, mas alla de lo que tolera compat32: el mensaje NO se pierde
            # (bytes/sha256 ya quedaron arriba), solo sus dos campos derivados de headers.
            print(f"!! headers illegibles en {carpeta}/{nombre}: {e}", file=sys.stderr)
        mensajes.append(entrada)
    return mensajes, errores, carpetas_vistas


def construir_censo(mensajes, carpetas_vistas):
    """censo_fuente.json: [{"carpeta", "n_eml"}], una fila por carpeta vista (incluidas las de 0),
    orden alfabetico."""
    conteo = {c: 0 for c in carpetas_vistas}
    for m in mensajes:
        conteo[m["carpeta"]] = conteo.get(m["carpeta"], 0) + 1
    return [{"carpeta": c, "n_eml": conteo[c]} for c in sorted(conteo)]


def detectar_carpetas_alteradas(carpetas):
    """Best-effort (ver comentario largo arriba de OPCIONES_READPST): carpetas cuyo nombre
    normalizado tiene '_' -- pueden venir de check_filename() de libpst reemplazando '/', '\\' o ':',
    o pueden ser asi de origen. Sin el censo real de Outlook acá no se puede saber cual: se listan
    como POSIBLES para que la conciliacion las mire primero contra censo_outlook.json."""
    return sorted(c for c in carpetas if "_" in c)


def construir_lote_json(lote, pst, sha_origen, opciones, version, mensajes, errores, carpetas_posibles,
                        semilla=None, cuerpo_rtf=None):
    """Arma lote.json. Ademas de las claves del contrato (README #Contratos entre modulos), agrega
    n_carpetas, carpetas_normalizadas, semilla_readpst y cuerpo_rtf (el contador de procesar_cuerpos_rtf):
    extienden el contrato, no lo cambian (una lectura que solo mira las claves documentadas no se entera
    ni se rompe)."""
    extra = {} if semilla is None else {"semilla_readpst": semilla, "cuerpo_rtf": cuerpo_rtf or {}}
    return {
        "lote": lote,
        "fuente": "pst",
        "origen": os.path.basename(pst),
        "sha256_origen": sha_origen,
        "herramienta": HERRAMIENTA,
        "version": version,
        "opciones": opciones,
        "generado": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "n_eml": len(mensajes),
        "n_errores": errores,
        "n_carpetas": len({m["carpeta"] for m in mensajes} | set()),
        "carpetas_normalizadas": carpetas_posibles,
        **extra,
    }


def _miembro_fijo(nombre, tamano):
    """TarInfo deterministico: mtime=0, uid/gid=0, sin uname/gname, modo fijo."""
    info = tarfile.TarInfo(name=nombre)
    info.size = tamano
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = MODO_FIJO
    return info


def empaquetar_tar(ruta_tar, lote_json, censo, mensajes, herramienta_log):
    """Escribe <lote>.tar: PRIMERO los 4 metadatos -- lote.json, censo_fuente.json, mensajes.jsonl,
    herramienta.log, en ESE orden (el que documenta el contrato) -- porque ingerir.py lo consume en
    streaming SIN extraer, y necesita el indice completo ANTES de la primera carpeta de .eml para
    saber que esperar. Recien despues, cada eml/<carpeta>/<n>.eml en el mismo orden estable de
    `mensajes`. Cada .eml se borra del disco apenas queda escrito en el tar: nunca coexisten el arbol
    crudo completo Y su copia adentro del tar (por eso nunca se duplica el tamano del .pst en disco).
    Formato GNU + encoding UTF-8 fijados a mano (no el default implicito) porque son deterministicos
    y soportan nombres de carpeta largos/con acentos sin sorpresas de locale."""
    ruta_tar = pathlib.Path(ruta_tar)
    with tarfile.open(ruta_tar, "w", format=tarfile.GNU_FORMAT, encoding="utf-8") as tar:
        lineas = "\n".join(json.dumps(_campos_publicos(m), ensure_ascii=False) for m in mensajes)
        if mensajes:
            lineas += "\n"
        metadatos = (
            ("lote.json", json.dumps(lote_json, ensure_ascii=False, indent=1).encode("utf-8")),
            ("censo_fuente.json", json.dumps(censo, ensure_ascii=False, indent=1).encode("utf-8")),
            ("mensajes.jsonl", lineas.encode("utf-8")),
            ("herramienta.log", herramienta_log),
        )
        for nombre, datos in metadatos:
            tar.addfile(_miembro_fijo(nombre, len(datos)), fileobj=io.BytesIO(datos))

        for m in mensajes:
            if m["bytes"] is None:
                continue                   # no se pudo leer (ver n_errores): no hay bytes que empaquetar
            ruta_disco = pathlib.Path(m["_disco"])
            with open(ruta_disco, "rb") as fh:
                tar.addfile(_miembro_fijo(m["archivo"], m["bytes"]), fileobj=fh)
            os.remove(ruta_disco)
    return ruta_tar


def _procesar(pst, lote, out, sha256, jobs, semilla, informar):
    """La tuberia entera. `informar(texto)` recibe las lineas de progreso (`print` en la linea de comandos, nada
    para el proveedor). Devuelve lo que `main` necesita para su resumen. Las fallas de uso salen con `SystemExit`."""
    pst = os.path.abspath(pst)
    out = pathlib.Path(out)
    if not out.is_dir():
        sys.exit(f"--out no existe o no es un directorio: {out}")
    if any(s in lote for s in ("/", "\\")) or lote.strip() != lote:
        sys.exit("--lote no puede tener separadores de ruta (es el mismo identificador de pst_copiar.py)")
    ruta_tar = out / f"{lote}.tar"
    if ruta_tar.exists():
        sys.exit(f"ya existe: {ruta_tar} -- no se pisa, borralo a mano si corresponde")

    informar(f"pst   : {pst}")
    sha_origen = validar_pst(pst, sha256)
    informar(f"sha256: {sha_origen}" + (" (verificado contra --sha256)" if sha256 else " (sin --sha256: no se verifico)"))

    sem = semilla if semilla is not None else semilla_de(sha_origen)
    informar(f"semilla de readpst: {sem}" + (" (--semilla)" if semilla is not None else " (del SHA-256 del .pst)"))

    with tempfile.TemporaryDirectory(prefix="parsear-") as workdir:
        informar("corriendo readpst ...")
        opciones, stderr, version = correr_readpst(pst, workdir, jobs, sem)
        informar("cuerpos RTF ...")
        cuerpo_rtf = procesar_cuerpos_rtf(workdir)
        mensajes, errores, carpetas_vistas = escanear_arbol(workdir)
        if not mensajes and not carpetas_vistas:
            sys.exit("readpst no genero ningun arbol de carpetas -- ver el stderr de arriba; no se escribio nada en --out")

        censo = construir_censo(mensajes, carpetas_vistas)
        alteradas = detectar_carpetas_alteradas(carpetas_vistas)
        lote_json = construir_lote_json(lote, pst, sha_origen, opciones, version, mensajes, errores, alteradas,
                                        semilla=sem, cuerpo_rtf=cuerpo_rtf)
        empaquetar_tar(ruta_tar, lote_json, censo, mensajes, stderr)

    sha_tar = _sha256_archivo(ruta_tar)
    (out / f"{lote}.tar.sha256").write_text(f"{sha_tar}  {lote}.tar\n", encoding="utf-8")
    return {"tar": str(ruta_tar), "sha256_tar": sha_tar, "lote_json": lote_json,
            "carpetas": len(carpetas_vistas), "emls": len(mensajes), "errores": errores,
            "bytes": sum(m["bytes"] or 0 for m in mensajes), "cuerpo_rtf": cuerpo_rtf, "alteradas": alteradas}


def parsear(pst, lote, out, sha256=None, jobs=0, semilla=None):
    """El miembro `parsear` de `archivo.fuente/1` (CONTRATO §2.3): el lote `.tar` de un `.pst` y su `.tar.sha256` en
    `out`. Determinista: mismo archivo y misma semilla, mismos bytes. Borra cada `.eml` del disco al meterlo al tar.
    Necesita `readpst` y `libfaketime` en este equipo (la imagen de `Dockerfile` los trae)."""
    r = _procesar(pst, lote, out, sha256, jobs, semilla, lambda _texto: None)
    return {"tar": r["tar"], "sha256_tar": r["sha256_tar"], "lote_json": r["lote_json"]}


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Convierte un .pst en un <lote>.tar (contrato en CONTRATO.md §5.2).")
    ap.add_argument("--pst", required=True, help="ruta al .pst dentro del contenedor (p.ej. /in/archivo.pst)")
    ap.add_argument("--lote", required=True, help="mismo identificador de lote usado en pst_copiar.py")
    ap.add_argument("--out", required=True, help="directorio de salida, ya tiene que existir (p.ej. /out)")
    ap.add_argument("--sha256", help="sha256 esperado del .pst (de manifest_lote.json); si no matchea, rehusa")
    ap.add_argument("--jobs", type=int, default=0, help="jobs paralelos para readpst (-j); 0 = secuencial (default)")
    ap.add_argument("--semilla", type=int, help="semilla de rand() de readpst (epoch); default: derivada del "
                                                "SHA-256 del .pst. Para reproducir un tar viejo: README del parser")
    a = ap.parse_args()

    r = _procesar(a.pst, a.lote, a.out, a.sha256, a.jobs, a.semilla, lambda texto: print(texto, flush=True))
    print("OK")
    print(f"  carpetas : {r['carpetas']}")
    print(f"  emls     : {r['emls']}")
    print(f"  errores  : {r['errores']}")
    print(f"  bytes    : {r['bytes']}")
    print(f"  sha256   : {r['sha256_tar']}")
    print(f"  cuerpo RTF: {json.dumps(r['cuerpo_rtf'], ensure_ascii=False)}")
    if r["cuerpo_rtf"].get("rtf_sin_convertir") or r["cuerpo_rtf"].get("anomalias"):
        print("  !! hay RTF sin convertir o estructuras ajenas: quedaron como adjunto rtf-body.rtf (no se perdio nada)")
    if r["alteradas"]:
        print(f"  !! {len(r['alteradas'])} carpeta(s) con '_' -- posible caracter saneado por readpst, cotejar contra censo_outlook.json")
    print(f"  \U0001F4C1 {r['tar']}")
    return 0


def como_script():
    """Lo que hacia el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())


if __name__ == "__main__":
    como_script()
