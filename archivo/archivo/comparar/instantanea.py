"""La instantánea del mundo: el árbol entero, archivo por archivo, por bytes (diseño §4.5, punto 6).

`tomar(raiz)` → `{ruta: {"tipo": "carpeta"} | {"tipo": "archivo", "sha256", "bytes", "mtime_ns"}}`, con las rutas
relativas y con `/`, incluidas las carpetas vacías. Se compara `sha256` y `bytes`; `mtime_ns` queda para recalcular la
huella del cuadre (§4.6, normalización 2) y no se compara.

Normalización 1 (§4.6): si un archivo trae la ruta del componente o de `mail` (en cualquiera de sus formas), la huella
se calcula sobre el contenido con esa ruta cambiada por su marca. Nada más.

`vista(ruta)` es lo que se muestra en el diff: un `.json`/`.jsonl` con su texto, un `.sqlite` con su `iterdump()`, un
`.tar` con sus miembros, sus cabeceras y el SHA-256 de cada uno; un texto, como texto; lo demás, su tamaño y huella.
"""
import difflib
import hashlib
import json
import os
import sqlite3
import tarfile


def _variantes(ruta):
    barras = ruta.replace("\\", "/")
    formas = {ruta, barras, ruta.replace("\\", "\\\\"), barras.replace("/", "\\")}
    return sorted({f.encode("utf-8") for f in formas}, key=len, reverse=True)


def normalizar_bytes(datos, reemplazos):
    for ruta, marca in reemplazos or ():
        for v in _variantes(ruta):
            if v in datos:
                datos = datos.replace(v, marca.encode("utf-8"))
    return datos


def tomar(raiz, reemplazos=()):
    raiz = os.path.abspath(raiz)
    salida = {}
    for carpeta, dirs, archivos in os.walk(raiz):
        dirs.sort()
        rel_c = os.path.relpath(carpeta, raiz).replace("\\", "/")
        if rel_c != ".":
            salida[rel_c] = {"tipo": "carpeta"}
        for nombre in sorted(archivos):
            ruta = os.path.join(carpeta, nombre)
            rel = os.path.relpath(ruta, raiz).replace("\\", "/")
            st = os.stat(ruta)
            with open(ruta, "rb") as fh:
                datos = fh.read()
            datos = normalizar_bytes(datos, reemplazos)
            salida[rel] = {"tipo": "archivo", "sha256": hashlib.sha256(datos).hexdigest(), "bytes": len(datos),
                           "mtime_ns": st.st_mtime_ns}
    return dict(sorted(salida.items()))


def _clave(e):
    return (e.get("tipo"), e.get("sha256"), e.get("bytes"))


def diferencias(a, b):
    """Las rutas que difieren entre dos instantáneas: `[(ruta, "solo_anterior" | "solo_nueva" | "cambia")]`."""
    salida = []
    for ruta in sorted(set(a) | set(b)):
        if ruta not in b:
            salida.append((ruta, "solo_anterior"))
        elif ruta not in a:
            salida.append((ruta, "solo_nueva"))
        elif _clave(a[ruta]) != _clave(b[ruta]):
            salida.append((ruta, "cambia"))
    return salida


LIMITE_VISTA = 2_000_000


def vista(ruta, reemplazos=()):
    """Las líneas con que se muestra un archivo en el diff."""
    try:
        nombre = ruta.lower()
        if nombre.endswith((".sqlite", ".db", ".sqlite3")):
            from urllib.parse import quote
            p = os.path.abspath(ruta).replace("\\", "/")
            p = p if p.startswith("/") else "/" + p
            con = sqlite3.connect("file:" + quote(p, safe="/:") + "?mode=ro&immutable=1", uri=True)
            try:
                return list(con.iterdump())
            finally:
                con.close()
        if nombre.endswith(".tar"):
            lineas = []
            with tarfile.open(ruta, "r:") as tf:
                for m in tf.getmembers():
                    cab = (f"{m.name} tipo={m.type!r} bytes={m.size} mtime={m.mtime} modo={oct(m.mode)} "
                           f"uid={m.uid} gid={m.gid} uname={m.uname!r} gname={m.gname!r}")
                    if m.isfile():
                        datos = tf.extractfile(m).read()
                        cab += " sha256=" + hashlib.sha256(datos).hexdigest()
                    lineas.append(cab)
            return lineas
        with open(ruta, "rb") as fh:
            datos = fh.read(LIMITE_VISTA + 1)
        datos = normalizar_bytes(datos, reemplazos)
        try:
            texto = datos.decode("utf-8")
        except UnicodeDecodeError:
            return [f"<{len(datos)} bytes, sha256 {hashlib.sha256(datos).hexdigest()}>"]
        if nombre.endswith(".json"):
            try:
                return json.dumps(json.loads(texto), ensure_ascii=False, indent=1, sort_keys=True).splitlines()
            except ValueError:
                pass
        return texto.splitlines()
    except (OSError, sqlite3.Error, tarfile.TarError) as e:
        return [f"<no se pudo leer: {type(e).__name__}: {e}>"]


def diff_mundo(a, b, raiz_a, raiz_b, reemplazos_a=(), reemplazos_b=(), limite=80):
    """Las líneas del diff del mundo: qué rutas difieren y, para cada archivo que cambia, el diff de su vista."""
    lineas = []
    for ruta, como in diferencias(a, b):
        if como == "solo_anterior":
            lineas.append(f"- {ruta} (solo en el anterior)")
        elif como == "solo_nueva":
            lineas.append(f"+ {ruta} (solo en el nuevo)")
        else:
            ea, eb = a[ruta], b[ruta]
            lineas.append(f"~ {ruta}: {ea.get('bytes')} → {eb.get('bytes')} bytes")
            if ea.get("tipo") == eb.get("tipo") == "archivo":
                va = vista(os.path.join(raiz_a, *ruta.split("/")), reemplazos_a)
                vb = vista(os.path.join(raiz_b, *ruta.split("/")), reemplazos_b)
                d = list(difflib.unified_diff(va, vb, "anterior", "nueva", lineterm="", n=1))
                lineas += ["    " + x for x in (d or ["(misma vista, distintos bytes)"])]
        if len(lineas) >= limite:
            break
    return lineas[:limite]
