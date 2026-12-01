"""El workspace temporal de cada lado (diseño §4.1).

Un lado es una carpeta. Si trae `lado.json`, es una **receta**; si no, la carpeta entera es la herramienta y va a
`<ws>/lado`.

    {"capas": [
        {"git": "<repo>", "commit": "<sha>", "rutas": ["<ruta en el repo>", ...], "en": "<carpeta en el ws>"},
        {"carpeta": "<ruta, absoluta o relativa a lado.json>", "en": "<carpeta en el ws>"}],
     "dobles": {"dc01": ["<ruta en el ws del dc01 de juguete>"]},
     "modulos": "<carpeta en el ws con los módulos de la herramienta>",
     "ruta": ["<carpeta en el ws que va a sys.path después de modulos>"],
     "servidor": "<carpeta en el ws que va primera en sys.path en los escenarios del servidor>",
     "raices": {"<alias>": "<carpeta en el ws>"}}

- Una capa `git` sale de `git archive <commit>` del repo: nunca de la copia de trabajo, nunca con fetch. Las capas
  se aplican en orden: una `carpeta` después de una `git` pone sus archivos encima.
- `raices` da nombre a otras carpetas de la herramienta para la base portada (`"<alias>:<archivo>"`); sin alias,
  la clave es relativa a `modulos`.
- La receta vive fuera del componente cuando nombra repos o rutas de una instalación.

El workspace se arma una vez por lado en una carpeta de caché y se copia a `<tmp>/ws` para cada corrida: los dos
lados corren en el mismo camino absoluto, uno detrás del otro.
"""
import io
import json
import os
import shutil
import subprocess
import tarfile


class RecetaError(ValueError):
    """Una receta de lado inválida, o una capa que no se pudo armar."""


def _rel(ruta):
    partes = [p for p in str(ruta).replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in partes):
        raise RecetaError(f"ruta fuera del workspace: {ruta!r}")
    return partes


def _extraer(datos, destino):
    with tarfile.open(fileobj=io.BytesIO(datos), mode="r:") as tf:
        for m in tf.getmembers():
            partes = _rel(m.name)
            if os.path.isabs(m.name) or not partes or m.issym() or m.islnk():
                if m.issym() or m.islnk():
                    continue
                raise RecetaError(f"miembro inseguro en git archive: {m.name!r}")
            ruta = os.path.join(destino, *partes)
            if m.isdir():
                os.makedirs(ruta, exist_ok=True)
            elif m.isfile():
                os.makedirs(os.path.dirname(ruta), exist_ok=True)
                with open(ruta, "wb") as fh:
                    fh.write(tf.extractfile(m).read())


class Lado:
    def __init__(self, carpeta, nombre="lado"):
        self.carpeta = os.path.abspath(carpeta)
        self.nombre = nombre
        if not os.path.isdir(self.carpeta):
            raise RecetaError(f"{nombre}: no existe la carpeta {carpeta}")
        receta = os.path.join(self.carpeta, "lado.json")
        if os.path.isfile(receta):
            with open(receta, encoding="utf-8") as fh:
                r = json.load(fh)
            self.receta = receta
        else:
            r = {"capas": [{"carpeta": self.carpeta, "en": "lado"}], "modulos": "lado"}
            self.receta = None
        self.capas = list(r.get("capas") or ())
        if not self.capas:
            raise RecetaError(f"{nombre}: la receta no tiene capas")
        self.dobles = {k: ([v] if isinstance(v, str) else list(v)) for k, v in (r.get("dobles") or {}).items()}
        self.modulos = "/".join(_rel(r.get("modulos") or ""))
        self.ruta = ["/".join(_rel(x)) for x in r.get("ruta") or ()]
        self.servidor = "/".join(_rel(r["servidor"])) if r.get("servidor") else None
        self.raices = {k: "/".join(_rel(v)) for k, v in (r.get("raices") or {}).items()}
        self.commits = []
        self._cache = None

    # ------------------------------------------------------------------------------------------- armado
    def _capa_git(self, c, destino):
        repo, commit = c["git"], c["commit"]
        try:
            completo = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", commit + "^{commit}"],
                                      capture_output=True, text=True, check=True).stdout.strip()
            p = subprocess.run(["git", "-C", repo, "archive", "--format=tar", completo, "--"] + list(c.get("rutas") or ()),
                               capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError) as e:
            detalle = getattr(e, "stderr", b"") or b""
            detalle = detalle.decode("utf-8", "replace") if isinstance(detalle, bytes) else detalle
            raise RecetaError(f"{self.nombre}: git archive {commit} en {repo}: {detalle.strip() or e}") from None
        self.commits.append({"repo": repo, "commit": completo, "en": c.get("en", "")})
        _extraer(p.stdout, destino)

    def _capa_carpeta(self, c, destino):
        origen = c["carpeta"]
        if not os.path.isabs(origen):
            origen = os.path.join(self.carpeta, origen)
        if not os.path.isdir(origen):
            raise RecetaError(f"{self.nombre}: no existe la carpeta de la capa {origen}")
        excluir = {"lado.json"} if os.path.abspath(origen) == self.carpeta and self.receta else set()
        shutil.copytree(origen, destino, dirs_exist_ok=True,
                        ignore=lambda d, nombres: [n for n in nombres if n in ("__pycache__", ".git") or n in excluir])

    def construir(self, cache):
        """Arma el workspace de este lado en `cache` (una sola vez)."""
        if self._cache:
            return self._cache
        if os.path.exists(cache):
            shutil.rmtree(cache)
        os.makedirs(cache)
        for c in self.capas:
            destino = os.path.join(cache, *_rel(c.get("en", "")))
            os.makedirs(destino, exist_ok=True)
            if "git" in c:
                self._capa_git(c, destino)
            elif "carpeta" in c:
                self._capa_carpeta(c, destino)
            else:
                raise RecetaError(f"{self.nombre}: capa sin `git` ni `carpeta`: {c}")
        from . import dobles
        textos = {"dc01": dobles.TEXTO_DC01}
        for doble, rutas in self.dobles.items():
            if doble not in textos:
                raise RecetaError(f"{self.nombre}: doble desconocido en la receta: {doble}")
            for r in rutas:
                ruta = os.path.join(cache, *_rel(r))
                os.makedirs(os.path.dirname(ruta), exist_ok=True)
                with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(textos[doble])
        self._cache = cache
        return cache

    def montar(self, ws):
        """Copia el workspace armado a `ws` (borrando lo que hubiera)."""
        if not self._cache:
            raise RecetaError(f"{self.nombre}: falta construir el workspace")
        if os.path.exists(ws):
            shutil.rmtree(ws)
        shutil.copytree(self._cache, ws)
        return ws

    # ---------------------------------------------------------------------------------------- rutas
    def en(self, ws, rel):
        return os.path.join(ws, *_rel(rel)) if rel else ws

    def rutas(self, ws):
        return {"modulos": self.en(ws, self.modulos), "ruta": [self.en(ws, r) for r in self.ruta],
                "servidor": self.en(ws, self.servidor) if self.servidor else None}

    def archivo(self, ws, clave):
        """La ruta de un archivo de la base portada: `"<alias>:<rel>"` o `<rel>` (relativo a `modulos`)."""
        alias, sep, rel = clave.partition(":")
        if sep and alias in self.raices:
            return os.path.join(self.en(ws, self.raices[alias]), *_rel(rel))
        if sep and len(alias) > 1:
            raise RecetaError(f"{self.nombre}: alias desconocido en la clave {clave!r}")
        return os.path.join(self.en(ws, self.modulos), *_rel(clave))

    def modulo(self, clave):
        """El nombre de módulo de una clave de la base (`comun/modelo.py` → `comun.modelo`)."""
        rel = clave.partition(":")[2] if ":" in clave and clave.partition(":")[0] in self.raices else clave
        return rel[:-3].replace("/", ".") if rel.endswith(".py") else None
