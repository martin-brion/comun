"""De dónde se sabe que hay una versión nueva: el índice público de Docker Hub, un registro OCI cualquiera y la lista de
vulnerabilidades explotadas (KEV). Solo lectura, solo https, sin credenciales: lo único que sale es el nombre público
de una imagen. Una fuente que falla devuelve «desconocido», nunca una lista vacía.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

HUB = "https://hub.docker.com/v2/repositories/{repo}/tags?page_size=100&ordering=last_updated"
KEV = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
MAX_PAGINAS = 5
_MANIFIESTOS = ", ".join((
    "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"))
_REPO = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,199}$")
_HOST = re.compile(r"^[a-z0-9][a-z0-9.-]{0,199}(:\d{1,5})?$")
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


class FuenteError(Exception):
    pass


class _SinCredencialAjena(urllib.request.HTTPRedirectHandler):
    """Al redirigir a otro servidor (un almacén de blobs), la autorización del registro no viaja."""

    destinos = None
    redirigir = True

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.redirigir:
            return None                     # la respuesta es la redirección misma, con su estado
        nuevo = super().redirect_request(req, fp, code, msg, headers, newurl)
        if nuevo is not None:
            if not newurl.startswith("https://"):
                raise FuenteError("redirección fuera de https")
            if self.destinos is not None and urllib.parse.urlsplit(newurl).netloc not in self.destinos:
                raise FuenteError("redirección a un servidor no aprobado")
            if urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
                nuevo.headers.pop("Authorization", None)
                nuevo.unredirected_hdrs.pop("Authorization", None)
        return nuevo


def pedir(url, cabeceras=None, tope=20, maximo=8 << 20, destinos=None, redirigir=True):
    """(estado, cabeceras en minúscula, cuerpo). Lanza FuenteError si no hubo respuesta. Con `redirigir` falso no sigue
    ninguna redirección: devuelve la de la URL pedida, con su estado (un chequeo mide la URL declarada)."""
    if not url.startswith("https://"):
        raise FuenteError("solo https")
    req = urllib.request.Request(url, headers={"User-Agent": "vigia", "Accept": "application/json", **(cabeceras or {})})
    try:
        manejador = _SinCredencialAjena()
        manejador.destinos = set(destinos) if destinos is not None else None
        manejador.redirigir = redirigir
        with urllib.request.build_opener(manejador).open(req, timeout=tope) as r:
            cuerpo = r.read(maximo + 1)
            if len(cuerpo) > maximo:
                raise FuenteError("respuesta demasiado grande")
            return r.status, {k.lower(): v for k, v in r.headers.items()}, cuerpo
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(65536)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise FuenteError(type(e).__name__) from None


def _desconocido(motivo):
    return {"estado": "desconocido", "motivo": motivo, "etiquetas": [], "hay_mas": False}


def _json(cuerpo):
    try:
        return json.loads(cuerpo.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise FuenteError("respuesta ilegible") from None


def docker_hub(repo, pedir=pedir):
    """Hasta 100 etiquetas, las más recientes: nombre, fecha de publicación y huellas (la del índice y las de cada
    plataforma). `hay_mas` dice que el repositorio tiene más etiquetas que las consultadas."""
    if not _REPO.fullmatch(repo):
        return _desconocido("repositorio inválido")
    try:
        estado, _, cuerpo = pedir(HUB.format(repo=repo))
        if estado != 200:
            return _desconocido(f"el índice respondió {estado}")
        datos = _json(cuerpo)
        etiquetas = []
        for t in datos["results"]:
            if not isinstance(t.get("name"), str) or not _TAG.fullmatch(t["name"]):
                continue
            huellas = {t.get("digest")} | {i.get("digest") for i in t.get("images") or [] if isinstance(i, dict)}
            etiquetas.append({"nombre": t["name"], "publicada": str(t.get("last_updated") or "")[:20] or None,
                              "indice": t["digest"] if _DIGEST.fullmatch(str(t.get("digest"))) else None,
                              "digests": sorted(h for h in huellas if isinstance(h, str) and _DIGEST.fullmatch(h))})
        return {"estado": "ok", "motivo": "", "etiquetas": etiquetas, "hay_mas": bool(datos.get("next"))}
    except FuenteError as e:
        return _desconocido(str(e))
    except (KeyError, TypeError, AttributeError):
        return _desconocido("respuesta con otra forma")


def etiqueta_hub(repo, tag, pedir=pedir):
    """Fecha y huellas de una etiqueta puntual del índice público: {"publicada", "digests"} o None si no se pudo."""
    if not _REPO.fullmatch(repo) or not _TAG.fullmatch(tag):
        return None
    try:
        estado, _, cuerpo = pedir(f"https://hub.docker.com/v2/repositories/{repo}/tags/{tag}")
        if estado != 200:
            return None
        t = _json(cuerpo)
        huellas = {t.get("digest")} | {i.get("digest") for i in t.get("images") or [] if isinstance(i, dict)}
        return {"publicada": str(t.get("last_updated") or "")[:20] or None,
                "indice": t["digest"] if _DIGEST.fullmatch(str(t.get("digest"))) else None,
                "digests": sorted(h for h in huellas if isinstance(h, str) and _DIGEST.fullmatch(h))}
    except (FuenteError, TypeError, AttributeError):
        return None


def _destinos(registro, destinos):
    """Adónde puede ir una consulta a un registro: el registro y los servidores que la instancia aprobó para él (el de
    las fichas de acceso, el almacén de las capas)."""
    return {registro} | set(destinos or ())


def _con_token(url, repo, pedir, cabeceras=None, destinos=None):
    """GET a un registro OCI; si pide credencial, saca un token anónimo de lectura para ese repositorio y repite."""
    estado, cab, cuerpo = pedir(url, cabeceras, destinos=destinos)
    if estado != 401:
        return estado, cab, cuerpo, None
    reto = dict(re.findall(r'(\w+)="([^"]*)"', cab.get("www-authenticate", "")))
    if not reto.get("realm", "").startswith("https://"):
        raise FuenteError("el registro pide una credencial que no se puede obtener")
    if destinos is not None and urllib.parse.urlsplit(reto["realm"]).netloc not in destinos:
        raise FuenteError("el registro manda a pedir la ficha a un servidor no aprobado")
    consulta = {"scope": f"repository:{repo}:pull"}
    if reto.get("service"):
        consulta["service"] = reto["service"]
    e2, _, c2 = pedir(reto["realm"] + "?" + urllib.parse.urlencode(consulta), destinos=destinos)
    if e2 != 200:
        raise FuenteError("el registro no dio acceso anónimo")
    datos = _json(c2)
    token = datos.get("token") or datos.get("access_token")
    if not isinstance(token, str) or not token:
        raise FuenteError("el registro no dio acceso anónimo")
    auth = {"Authorization": "Bearer " + token}
    estado, cab, cuerpo = pedir(url, {**(cabeceras or {}), **auth}, destinos=destinos)
    return estado, cab, cuerpo, auth


def registro_oci(registro, repo, pedir=pedir, destinos=None):
    """Las etiquetas de un repositorio en un registro OCI. No trae fechas ni huellas: se piden aparte, de la candidata."""
    if not _HOST.fullmatch(registro) or not _REPO.fullmatch(repo):
        return _desconocido("referencia inválida")
    try:
        url, nombres, paginas = f"https://{registro}/v2/{repo}/tags/list?n=1000", [], 0
        while url and paginas < MAX_PAGINAS:
            estado, cab, cuerpo, _ = _con_token(url, repo, pedir, destinos=_destinos(registro, destinos))
            if estado != 200:
                return _desconocido(f"el registro respondió {estado}")
            nombres += [t for t in (_json(cuerpo).get("tags") or []) if isinstance(t, str) and _TAG.fullmatch(t)]
            paginas += 1
            m = re.search(r'<([^>]+)>;\s*rel="next"', cab.get("link", ""))
            url = urllib.parse.urljoin(f"https://{registro}/", m.group(1)) if m else None
            if url and urllib.parse.urlsplit(url).netloc != registro:
                return _desconocido("la paginación lleva a otro servidor")
        return {"estado": "ok", "motivo": "", "hay_mas": bool(url),
                "etiquetas": [{"nombre": n, "publicada": None, "indice": None, "digests": []} for n in nombres]}
    except FuenteError as e:
        return _desconocido(str(e))
    except (TypeError, AttributeError):
        return _desconocido("respuesta con otra forma")


def detalle_oci(registro, repo, tag, pedir=pedir, destinos=None):
    """Fecha de creación y huella de una etiqueta de un registro OCI: {"publicada", "digests"} o None si no se pudo."""
    if not _HOST.fullmatch(registro) or not _REPO.fullmatch(repo) or not _TAG.fullmatch(tag):
        return None
    try:
        base = f"https://{registro}/v2/{repo}"
        permitidos = _destinos(registro, destinos)
        estado, cab, cuerpo, auth = _con_token(f"{base}/manifests/{tag}", repo, pedir, {"Accept": _MANIFIESTOS},
                                               destinos=permitidos)
        if estado != 200:
            return None
        indice = cab.get("docker-content-digest")
        huellas = {indice}
        manifiesto = _json(cuerpo)
        if manifiesto.get("manifests"):
            elegido = next((m for m in manifiesto["manifests"]
                            if (m.get("platform") or {}).get("os") == "linux"
                            and (m.get("platform") or {}).get("architecture") == "amd64"), None)
            if elegido is None or not _DIGEST.fullmatch(str(elegido.get("digest"))):
                return None
            huellas.add(elegido["digest"])
            estado, _, cuerpo = pedir(f"{base}/manifests/{elegido['digest']}", {"Accept": _MANIFIESTOS, **(auth or {})},
                                      destinos=permitidos)
            if estado != 200:
                return None
            manifiesto = _json(cuerpo)
        config = str((manifiesto.get("config") or {}).get("digest"))
        if not _DIGEST.fullmatch(config):
            return None
        estado, _, cuerpo = pedir(f"{base}/blobs/{config}", auth, destinos=permitidos)
        if estado != 200:
            return None
        creada = _json(cuerpo).get("created")
        return {"publicada": creada[:20] if isinstance(creada, str) else None,
                "indice": indice if isinstance(indice, str) and _DIGEST.fullmatch(indice) else None,
                "digests": sorted(h for h in huellas if isinstance(h, str) and _DIGEST.fullmatch(h))}
    except (FuenteError, TypeError, AttributeError):
        return None


def kev(pedir=pedir):
    """Los CVE con explotación conocida. Que un paquete figure no prueba que el caso sea explotable acá."""
    try:
        estado, _, cuerpo = pedir(KEV)
        if estado != 200:
            return {"estado": "desconocido", "motivo": f"la lista respondió {estado}", "cves": set()}
        cves = {v["cveID"] for v in _json(cuerpo)["vulnerabilities"] if isinstance(v.get("cveID"), str)}
        if not cves:
            return {"estado": "desconocido", "motivo": "lista vacía", "cves": set()}
        return {"estado": "ok", "motivo": "", "cves": cves}
    except FuenteError as e:
        return {"estado": "desconocido", "motivo": str(e), "cves": set()}
    except (KeyError, TypeError, AttributeError):
        return {"estado": "desconocido", "motivo": "respuesta con otra forma", "cves": set()}


# --- 0.6.0, etapa 3: las publicaciones de un programa (CONTRATO §3). Un programa no tiene registro: su publicación es la
# fuente. Verificar la firma de lo que se baja es de la instancia. ---
GITHUB = "https://api.github.com/repos/{repo}/releases?per_page=100"
_GITHUB_HOST = "api.github.com"
_GITHUB_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")


def github(repo, pedir=pedir):
    """Las publicaciones de un repositorio público, sin borradores ni preliminares: nombre (sin la «v» de adelante) y
    fecha. Por https, sin credenciales, y solo a ese servidor (tampoco una redirección lleva a otro). Lo único que sale
    es el nombre público del repositorio."""
    if not _GITHUB_REPO.fullmatch(repo) or ".." in repo:
        return _desconocido("repositorio inválido")
    try:
        estado, cab, cuerpo = pedir(GITHUB.format(repo=repo), {"Accept": "application/vnd.github+json"},
                                    destinos={_GITHUB_HOST})
        if estado != 200:
            return _desconocido(f"las publicaciones respondieron {estado}")
        datos = _json(cuerpo)
        if not isinstance(datos, list):
            return _desconocido("respuesta con otra forma")
        etiquetas = []
        for r in datos:
            if not isinstance(r, dict):
                return _desconocido("respuesta con otra forma")
            tag = r.get("tag_name")
            if r.get("draft") is not False or r.get("prerelease") is not False:
                continue                       # un borrador o una preliminar nunca es candidata (y lo dudoso tampoco)
            if not isinstance(tag, str) or not _TAG.fullmatch(tag):
                continue
            nombre = tag[1:] if len(tag) > 1 and tag[0] in "vV" and tag[1].isdigit() else tag
            publicada = r.get("published_at")
            etiquetas.append({"nombre": nombre, "publicada": publicada[:20] if isinstance(publicada, str) else None,
                              "indice": None, "digests": []})
        return {"estado": "ok", "motivo": "", "etiquetas": etiquetas, "hay_mas": 'rel="next"' in cab.get("link", "")}
    except FuenteError as e:
        return _desconocido(str(e))
