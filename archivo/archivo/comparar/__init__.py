"""El comparador: la herramienta en uso contra el motor, sobre las mismas entradas inventadas (CONTRATO §8, diseño §4).

    python -m archivo.comparar correr --anterior <lado> --fachadas <lado> [--escenarios <json>] [--solo <id|módulo>]
    python -m archivo.comparar listar | nombres | base | ps1          (ver `python -m archivo.comparar <verbo> -h`)

**Lados.** `--anterior` y `--fachadas` son carpetas; con `lado.json` son una receta (`lados.py`): capas de
`git archive` y de carpetas armadas en un workspace temporal, el mismo camino absoluto para los dos lados.

**Cómo corre un escenario.** El mundo se arma una vez (`mundo.py`) y se copia a `<ws>/mundo`. Corre el lado viejo en
un proceso nuevo (`hijo.py`), se toma la instantánea del mundo, se aparta; se vuelve a montar el workspace en el
mismo camino, corre el nuevo y se compara, en este orden: `stdout`, `stderr`, `salida`, `error` (tipo y mensaje, sin
traza), `resultado`, `llamadas` (a los dobles; los scripts por tokens sin comentarios), `esperas` (de `time.sleep`),
`dobles` (lo que quedó en el SMB y la casilla IMAP de juguete) y `mundo` (byte a byte, con las carpetas vacías). En
una cadena, los campos de cada paso llevan `paso<n>.` adelante. Línea por escenario: `igual`, `DISTINTO (<campos>)`,
`FALLÓ (<motivo>)` o `FALLÓ (expectativa)`; sale 0 solo si todo es `igual` (lo salteado por «solo Windows» se lista).

Se normalizan solo tres cosas: las rutas del componente y de `mail` (`<componente>`, `<mail>`, diseño §4.6); la huella
de `cuadre_verificado.json` de los escenarios que la declaran (`"cuadre"`), que se recalcula con el store de ese lado y
se acepta solo si coincide (diseño §4.6); y las líneas de marco de una traza de Python en stderr (`trazas.py`, diseño
§7.6 D5): el encabezado, la cantidad de marcos y la línea final de la excepción se comparan.

**Un escenario** es un diccionario:

    {"id": "ingerir.ensayo",               # único
     "modulo": "ingerir",                  # el módulo viejo al que pertenece (listar, --solo, cobertura)
     "clase": "modulo" | "codigo" | "cadena" | "ayuda",
     "script": "ingerir",                  # modulo/ayuda: <módulos>/<script>.py (por defecto, `modulo`)
     "argv": ["--tar", "{mundo}/lotes/L1.tar", ...],    # {mundo} y {ws}: las rutas absolutas
     "codigo": "import ingerir\\nresultado = ingerir.f(...)",   # codigo: `mundo`, `ws`, `Namespace`, `dobles`
     "pasos": [{"clase": "modulo", "argv": [...]}, {"clase": "codigo", "codigo": "..."}],    # cadena
     "mundo": "<armador de casos.py>" | [..] | {"archivos": ..., "codigo": "..."},
     "dobles": {...}, "ganchos": [...], "preparar": ["<código>"],      # ver dobles.py y mundo.py
     "entorno": {"VAR": "valor"}, "entrada": "<stdin>", "servidor": false, "solo_windows": false,
     "tiempo_max": 300, "senal": {"en": "sleep" | "<doble>.<op>", "vez": 2, "cual": "TERM"},
     "cuadre": [{"archivo": "base/ingesta/cuadre_verificado.json", "store": "store",
                 "areas": ["colectivo", "reservado"]}],
     "espera": {"salida": 0, "efecto": [{"llamada": "smb.agregar"}, {"archivo": "<rel>"}, {"linea": "<texto>"},
                                         {"resultado": true}, {"error": "ValueError"}, {"esperas": true}]}}

`espera` es obligatoria (salvo en `ayuda`, que por defecto espera código 0 y `usage:`): el código de salida y al
menos un efecto que el lado viejo tiene que cumplir. Si no lo cumple, el escenario es `FALLÓ (expectativa)` aunque
los dos lados den lo mismo.

Los escenarios incluidos viven en `archivo/comparar/escenarios/` (un módulo por heredero, cada uno con su lista
`ESCENARIOS`; o el paquete con `ESCENARIOS` en su `__init__`) y los armadores de mundo en `casos.py` (`MUNDOS`:
nombre → función que recibe un `Mundo`). `--escenarios <json>` corre en cambio los de ese archivo.
"""
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

from . import instantanea, lados, mundo as _mundo, ps1 as _ps1, trazas

AQUI = os.path.dirname(os.path.abspath(__file__))
HIJO = os.path.join(AQUI, "hijo.py")
CLASES = ("modulo", "codigo", "cadena", "ayuda")
CAMPOS = ("stdout", "stderr", "salida", "error", "resultado", "llamadas", "esperas", "dobles")
EFECTOS = ("llamada", "archivo", "linea", "resultado", "error", "esperas")
TIEMPO_MAX = 300
LIMITE_DIFF = 80
MARCA_CUADRE = b"<huella del cuadre>"


class EscenarioError(ValueError):
    """Un escenario mal escrito (lo informa `validar`)."""


# ----------------------------------------------------------------------------------------------- escenarios
def incluidos():
    """Los escenarios de `archivo/comparar/escenarios/` (vacío si todavía no hay)."""
    import importlib
    import pkgutil
    try:
        paquete = importlib.import_module(__name__ + ".escenarios")
    except ModuleNotFoundError as e:
        if e.name != __name__ + ".escenarios":
            raise
        return []
    if hasattr(paquete, "ESCENARIOS"):
        return list(paquete.ESCENARIOS)
    salida = []
    for info in sorted(pkgutil.iter_modules(paquete.__path__), key=lambda i: i.name):
        salida += list(getattr(importlib.import_module(f"{paquete.__name__}.{info.name}"), "ESCENARIOS", ()))
    return salida


def armadores():
    """Los armadores de mundo de `casos.py` (vacío si todavía no hay)."""
    import importlib
    try:
        casos = importlib.import_module(__name__ + ".casos")
    except ModuleNotFoundError as e:
        if e.name != __name__ + ".casos":
            raise
        return {}
    return dict(getattr(casos, "MUNDOS", {}))


def cargar(ruta=None):
    if ruta is None:
        return incluidos()
    with open(ruta, encoding="utf-8") as fh:
        datos = json.load(fh)
    if isinstance(datos, dict):
        datos = datos.get("escenarios", [])
    return datos


def _clase(e):
    if e.get("clase"):
        return e["clase"]
    if "pasos" in e:
        return "cadena"
    return "codigo" if "codigo" in e else "modulo"


def validar(escenarios):
    """Los escenarios con sus valores por defecto; `EscenarioError` con todos los problemas juntos."""
    problemas, vistos, salida = [], set(), []
    for i, e in enumerate(escenarios):
        quien = e.get("id") or f"#{i}"
        if not e.get("id"):
            problemas.append(f"{quien}: falta `id`")
        elif e["id"] in vistos:
            problemas.append(f"{quien}: `id` repetido")
        vistos.add(e.get("id"))
        e = dict(e)
        e["clase"] = _clase(e)
        if e["clase"] not in CLASES:
            problemas.append(f"{quien}: clase desconocida {e['clase']!r}")
        if not e.get("modulo"):
            problemas.append(f"{quien}: falta `modulo`")
        if e["clase"] == "codigo" and not e.get("codigo"):
            problemas.append(f"{quien}: un escenario `codigo` lleva `codigo`")
        if e["clase"] == "cadena":
            if not e.get("pasos"):
                problemas.append(f"{quien}: una cadena lleva `pasos`")
            for p in e.get("pasos") or ():
                if _clase(p) not in ("modulo", "codigo", "ayuda"):
                    problemas.append(f"{quien}: un paso es `modulo`, `codigo` o `ayuda`")
        if e["clase"] == "ayuda":
            e.setdefault("espera", {"salida": 0, "efecto": [{"linea": "usage:"}]})
        espera = e.get("espera")
        if not isinstance(espera, dict) or "salida" not in espera:
            problemas.append(f"{quien}: falta `espera` con `salida` (qué hace el lado viejo)")
        elif not espera.get("efecto"):
            problemas.append(f"{quien}: `espera` lleva al menos un `efecto`")
        else:
            for ef in espera["efecto"]:
                if not isinstance(ef, dict) or len(ef) != 1 or next(iter(ef)) not in EFECTOS:
                    problemas.append(f"{quien}: efecto inválido {ef!r} (uno de {', '.join(EFECTOS)})")
        salida.append(e)
    if problemas:
        raise EscenarioError("escenarios inválidos:\n  " + "\n  ".join(problemas))
    return salida


def filtrar(escenarios, solo):
    if not solo:
        return list(escenarios)
    quedan = [e for e in escenarios if e["id"] in solo or e.get("modulo") in solo]
    desconocidos = sorted(set(solo) - {e["id"] for e in escenarios} - {e.get("modulo") for e in escenarios})
    if desconocidos:
        raise EscenarioError("--solo con escenarios o módulos que no existen: " + ", ".join(desconocidos))
    return quedan


def pasos(e):
    if e["clase"] == "cadena":
        salida = []
        for p in e["pasos"]:
            p = dict(p)
            p["clase"] = _clase(p)
            p.setdefault("modulo", e["modulo"])
            salida.append(p)
        return salida
    return [{k: e[k] for k in ("clase", "modulo", "script", "argv", "codigo", "entrada") if k in e}]


# ----------------------------------------------------------------------------------------- normalización 2
def huella_store(store, areas):
    """La huella de caché del cuadre, con la misma regla que la herramienta en uso: tamaño y `st_mtime_ns` del
    registro y de cada shard vigente, el SHA-256 de cada `current.json` y los nombres de shard. None si falta algo."""
    try:
        st = os.stat(os.path.join(store, "_log", "registro.sqlite"))
        partes = [["registro", st.st_size, st.st_mtime_ns]]
        for area in areas:
            carpeta = os.path.join(store, "_indice", area)
            ruta = os.path.join(carpeta, "current.json")
            if not os.path.isfile(ruta):
                partes.append([area, None])
                continue
            with open(ruta, "rb") as fh:
                crudo = fh.read()
            partes.append([area, hashlib.sha256(crudo).hexdigest()])
            for _anio, nombre in sorted((json.loads(crudo).get("shards") or {}).items()):
                s = os.stat(os.path.join(carpeta, nombre))
                partes.append([area, nombre, s.st_size, s.st_mtime_ns])
    except (OSError, ValueError, AttributeError):
        return None
    return hashlib.sha256(json.dumps(partes, sort_keys=True).encode("utf-8")).hexdigest()


def cuadres(e, raiz, foto):
    """Normalización 2 sobre la instantánea `foto` de un lado; devuelve los problemas (huella que no coincide)."""
    problemas = []
    for c in e.get("cuadre") or ():
        rel = c["archivo"]
        if rel not in foto:
            continue
        ruta = os.path.join(raiz, *rel.split("/"))
        with open(ruta, "rb") as fh:
            datos = fh.read()
        try:
            escrita = json.loads(datos).get("huella")
        except (ValueError, AttributeError):
            escrita = None
        calculada = huella_store(os.path.join(raiz, *c.get("store", "store").split("/")),
                                 c.get("areas") or ("colectivo", "reservado"))
        if escrita and calculada and escrita == calculada:
            datos = datos.replace(escrita.encode("ascii"), MARCA_CUADRE)
            foto[rel] = dict(foto[rel], sha256=hashlib.sha256(datos).hexdigest(), bytes=len(datos))
        else:
            problemas.append(f"{rel}: la huella escrita ({escrita}) no es la que da el store ({calculada})")
    return problemas


# --------------------------------------------------------------------------------------------- comparador
def _fusionar(a, b):
    a = json.loads(json.dumps(a or {}))
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            a[k] = _fusionar(a[k], v)
        else:
            a[k] = v
    return a


def _texto(v):
    if isinstance(v, str):
        return v.splitlines()
    return json.dumps(v, ensure_ascii=False, indent=1, sort_keys=True).splitlines()


def _diff(a, b, limite=LIMITE_DIFF):
    return list(difflib.unified_diff(_texto(a), _texto(b), "anterior", "nueva", lineterm="", n=1))[:limite]


def _es_texto_de_script(v):
    """Un argumento que es el texto de un script PowerShell: varias líneas que empiezan con `#` o con `param(`."""
    if not isinstance(v, str) or chr(10) not in v.strip():
        return False
    primera = v.lstrip().split(chr(10), 1)[0].strip().lower()
    return primera.startswith("#") or primera.startswith("param(")


def _scripts(llamadas):
    """Los lugares donde hay un script en las llamadas: `(dict, clave, nombre)`."""
    for ll in llamadas or ():
        if isinstance(ll.get("script"), str):
            yield ll, "script", ll.get("script_nombre") or "script.ps1"
        for v in (ll.get("variables") or {}).values():
            if isinstance(v, dict) and isinstance(v.get("script"), str):
                yield v, "script", "script.ps1"
        params = ll.get("params")
        if isinstance(params, list):
            for i, v in enumerate(params):
                if _es_texto_de_script(v):
                    yield params, i, "script.ps1"


class Comparador:
    """Corre escenarios sobre dos lados. `with Comparador(...) as c: c.escenario(e)`."""

    def __init__(self, anterior, fachadas, entorno=(), tiempo_max=TIEMPO_MAX, cobertura=False, armadores_=None):
        self.lados = {"anterior": lados.Lado(anterior, "anterior")}
        if fachadas is not None:
            self.lados["nueva"] = lados.Lado(fachadas, "nueva")
        self.entorno = [os.path.abspath(x) for x in entorno or ()]
        self.tiempo_max = tiempo_max
        self.cobertura = cobertura
        self.armadores = armadores() if armadores_ is None else armadores_
        self.tmp = tempfile.mkdtemp(prefix="archivo_comparar_")
        self.ws = os.path.join(self.tmp, "ws")
        self.lineas_cobertura = []
        self.tokens_salteados = False
        self._n = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.cerrar()
        return False

    def cerrar(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cache(self, nombre):
        return self.lados[nombre].construir(os.path.join(self.tmp, "cache", nombre))

    # --------------------------------------------------------------------------------------- un lado
    def _env(self, e, mundo):
        env = {k: v for k, v in os.environ.items()
               if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL", "LC_CTYPE")}
        casa = os.path.join(mundo, "home")
        env.update(PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", TZ="UTC0",
                   USERNAME="usuario", USER="usuario", LOGNAME="usuario", COMPUTERNAME="EQUIPO", HOSTNAME="equipo.test",
                   HOME=casa, USERPROFILE=casa, APPDATA=os.path.join(casa, "AppData", "Roaming"),
                   LOCALAPPDATA=os.path.join(casa, "AppData", "Local"), TEMP=os.path.join(mundo, "tmp"),
                   TMP=os.path.join(mundo, "tmp"), TMPDIR=os.path.join(mundo, "tmp"))
        for k, v in (e.get("entorno") or {}).items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = str(v)
        return env

    def _marcas(self, x, mundo):
        if isinstance(x, str):
            return x.replace("{mundo}", mundo).replace("{ws}", self.ws)
        if isinstance(x, list):
            return [self._marcas(v, mundo) for v in x]
        return x

    def _lanzar(self, trabajo, env, tiempo_max):
        self._n += 1
        ruta = os.path.join(self.tmp, f"trabajo_{self._n}.json")
        trabajo["resultado"] = os.path.join(self.tmp, f"resultado_{self._n}.json")
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(trabajo, fh, ensure_ascii=False)
        try:
            p = subprocess.run([sys.executable, "-B", HIJO, ruta], env=env, cwd=trabajo["mundo"],
                               capture_output=True, timeout=tiempo_max)
        except subprocess.TimeoutExpired:
            return None, f"tiempo máximo ({tiempo_max} s)"
        if not os.path.isfile(trabajo["resultado"]):
            err = (p.stderr or p.stdout or b"").decode("utf-8", "replace").strip()
            return None, f"el hijo terminó sin resultado (código {p.returncode})" + (f": {err[-600:]}" if err else "")
        with open(trabajo["resultado"], encoding="utf-8") as fh:
            obs = json.load(fh)
        return obs, None

    def lado(self, nombre, e, mundo_cache=None, config=None):
        """Corre los pasos de `e` en el lado `nombre`. Devuelve la observación y deja el mundo en `<ws>/mundo`."""
        lado = self.lados[nombre]
        self.cache(nombre)
        lado.montar(self.ws)
        mundo = os.path.join(self.ws, "mundo")
        if mundo_cache:
            shutil.copytree(mundo_cache, mundo)
        os.makedirs(os.path.join(mundo, "home"), exist_ok=True)
        os.makedirs(os.path.join(mundo, "tmp"), exist_ok=True)
        rutas = lado.rutas(self.ws)
        config = config or {}
        env = self._env(e, mundo)
        tiempo_max = e.get("tiempo_max") or self.tiempo_max
        obs = {"pasos": [], "fallo": None}
        estado = None
        for i, p in enumerate(pasos(e)):
            p = dict(p, argv=self._marcas(p.get("argv"), mundo), entrada=self._marcas(p.get("entrada"), mundo))
            servidor = p.get("servidor", e.get("servidor"))
            if servidor and not rutas["servidor"]:
                obs["fallo"] = "el escenario es del servidor y la receta no tiene `servidor`"
                break
            trabajo = {"ws": self.ws, "mundo": mundo, "modulos": rutas["modulos"], "ruta": rutas["ruta"],
                       "servidor": [rutas["servidor"]] if servidor else [], "entorno": self.entorno, "paso": p,
                       "dobles": config.get("dobles"), "ganchos": config.get("ganchos"),
                       "preparar": config.get("preparar") if i == 0 else [],
                       "senal": p.get("senal", e.get("senal")), "estado": estado, "reloj": _mundo.INSTANTE,
                       "semilla": i, "cobertura": bool(self.cobertura and nombre == "anterior")}
            r, fallo = self._lanzar(trabajo, env, tiempo_max)
            if fallo:
                obs["fallo"] = (f"paso {i + 1}: " if len(e.get("pasos") or ()) > 1 else "") + fallo
                break
            estado = r.pop("estado_salida", None)
            if r.get("cobertura"):
                self.lineas_cobertura.append(r["cobertura"])
            r.pop("cobertura", None)
            obs["pasos"].append(r)
            if r.get("fuera_del_mundo"):
                obs["fallo"] = f"fuera del mundo: {r['fuera_del_mundo']}"
                break
        reemplazos = []
        for r in obs["pasos"]:
            reemplazos += [tuple(x) for x in r.get("reemplazos") or () if tuple(x) not in reemplazos]
        obs["reemplazos"] = reemplazos
        obs["mundo"] = instantanea.tomar(mundo, reemplazos)
        obs["cuadre"] = cuadres(e, mundo, obs["mundo"])
        return obs

    def codigo(self, nombre, codigo, e=None):
        """Corre un fragmento de código en el lado `nombre`, sin mundo (lo usan `nombres` y `ps1`)."""
        e = dict(e or {}, clase="codigo", codigo=codigo, modulo="-")
        try:
            obs = self.lado(nombre, e)
        finally:
            shutil.rmtree(self.ws, ignore_errors=True)
        return obs

    # -------------------------------------------------------------------------------------- un escenario
    def _tokenizar(self, obs_a, obs_n):
        lugares = []
        for obs, lado in ((obs_a, "anterior"), (obs_n, "nueva")):
            for r in obs["pasos"]:
                lugares += [(lado,) + x for x in _scripts(r.get("llamadas"))]
        if not lugares:
            return {}
        huellas = {"anterior": [], "nueva": []}
        textos = [d[k] for _l, d, k, _n in lugares]
        ps = [i for i, (_l, _d, _k, n) in enumerate(lugares) if _ps1.es_ps1(n)]
        tokens = _ps1.tokens([textos[i] for i in ps]) if ps else []
        if tokens is None:
            self.tokens_salteados = True
        por_indice = dict(zip(ps, tokens or []))
        for i, (lado, d, k, n) in enumerate(lugares):
            huellas[lado].append(hashlib.sha256(textos[i].encode("utf-8")).hexdigest())
            if i in por_indice:
                d[k] = [f"{a}\t{b}" for a, b in por_indice[i]]
            elif _ps1.es_ps1(n):
                d[k] = "<sin PowerShell: el script no se compara>"
            else:
                d[k] = _ps1.lineas_conf(textos[i])
        return huellas

    @staticmethod
    def expectativa(e, obs, foto_inicial):
        espera = e["espera"]
        problemas = []
        salidas = [r["salida"] for r in obs["pasos"]]
        quiere = espera.get("salida")
        if isinstance(quiere, list):
            if salidas != quiere:
                problemas.append(f"salidas {salidas} (se esperaba {quiere})")
        elif quiere is not None and (not salidas or salidas[-1] != quiere):
            problemas.append(f"salida {salidas[-1] if salidas else None} (se esperaba {quiere})")
        llamadas = {f"{ll.get('doble')}.{ll.get('op')}" for r in obs["pasos"] for ll in r.get("llamadas") or ()}
        textos = "".join((r.get("stdout") or "") + (r.get("stderr") or "") for r in obs["pasos"])
        for ef in espera.get("efecto") or ():
            (tipo, valor), = ef.items()
            if tipo == "llamada" and valor not in llamadas:
                problemas.append(f"no hubo la llamada {valor}")
            elif tipo == "archivo":
                fin, ini = obs["mundo"].get(valor), foto_inicial.get(valor)
                if fin is None or (ini is not None and (ini.get("sha256"), ini.get("tipo")) ==
                                   (fin.get("sha256"), fin.get("tipo"))):
                    problemas.append(f"no se escribió {valor}")
            elif tipo == "linea" and valor not in textos:
                problemas.append(f"no salió la línea {valor!r}")
            elif tipo == "resultado":
                r = obs["pasos"][-1].get("resultado") if obs["pasos"] else None
                if (valor is True and r is None) or (valor is not True and r != valor):
                    problemas.append("no devolvió el resultado esperado")
            elif tipo == "error":
                errores = [r.get("error") or "" for r in obs["pasos"]]
                if not any(x.split(":", 1)[0] == valor for x in errores):
                    problemas.append(f"no lanzó {valor}")
            elif tipo == "esperas" and not any(r.get("esperas") for r in obs["pasos"]):
                problemas.append("no hubo esperas")
        return problemas

    def escenario(self, e):
        """Corre `e` en los dos lados y devuelve `{"estado", "campos", "diferencias", ...}`."""
        if e.get("solo_windows") and os.name != "nt":
            return {"escenario": e["id"], "modulo": e.get("modulo"), "estado": "salteado", "campos": [],
                    "diferencias": [], "motivo": "solo Windows"}
        self._n += 1
        cache_mundo = os.path.join(self.tmp, "mundos", str(self._n))
        anterior_mundo = os.path.join(self.tmp, "mundo_anterior")
        try:
            m = _mundo.Mundo(cache_mundo, raiz_final=os.path.join(self.ws, "mundo"))
            especie = e.get("mundo")
            for spec in (especie if isinstance(especie, list) else ([especie] if especie else [])):
                if callable(spec):
                    spec(m)
                elif isinstance(spec, str):
                    if spec not in self.armadores:
                        raise EscenarioError(f"{e['id']}: armador de mundo desconocido: {spec}")
                    self.armadores[spec](m)
                else:
                    m.desde_dict(spec, self.armadores, e)
            config = m.config()
            config["dobles"] = _fusionar(config["dobles"], e.get("dobles"))
            config["ganchos"] = list(config["ganchos"]) + list(e.get("ganchos") or ())
            config["preparar"] = list(config["preparar"]) + list(e.get("preparar") or ())
            foto_inicial = instantanea.tomar(cache_mundo)
            va = self.lado("anterior", e, cache_mundo, config)
            if os.path.exists(anterior_mundo):
                shutil.rmtree(anterior_mundo)
            shutil.move(os.path.join(self.ws, "mundo"), anterior_mundo)
            vn = self.lado("nueva", e, cache_mundo, config)
            return self._juzgar(e, va, vn, foto_inicial, anterior_mundo)
        finally:
            shutil.rmtree(self.ws, ignore_errors=True)
            shutil.rmtree(anterior_mundo, ignore_errors=True)
            shutil.rmtree(cache_mundo, ignore_errors=True)

    def _juzgar(self, e, va, vn, foto_inicial, anterior_mundo):
        informe = {"escenario": e["id"], "modulo": e.get("modulo"), "campos": [], "diferencias": []}
        fallos = [f"{n}: {o['fallo']}" for n, o in (("anterior", va), ("nueva", vn)) if o["fallo"]]
        informe["anterior"] = self._resumen(va)
        informe["nueva"] = self._resumen(vn)
        if fallos:
            informe.update(estado="FALLÓ", motivo="; ".join(fallos))
            return informe
        informe["scripts_sha256"] = self._tokenizar(va, vn)
        varios = len(va["pasos"]) > 1 or len(vn["pasos"]) > 1
        for i in range(max(len(va["pasos"]), len(vn["pasos"]))):
            ra = va["pasos"][i] if i < len(va["pasos"]) else {}
            rn = vn["pasos"][i] if i < len(vn["pasos"]) else {}
            for campo in CAMPOS:
                va_, vn_ = ra.get(campo), rn.get(campo)
                if campo == "stderr":
                    va_, vn_ = trazas.sin_marcos(va_), trazas.sin_marcos(vn_)
                if va_ != vn_:
                    nombre = f"paso{i + 1}.{campo}" if varios else campo
                    informe["campos"].append(nombre)
                    informe["diferencias"].append({"campo": nombre, "diff": _diff(va_, vn_)})
        if instantanea.diferencias(va["mundo"], vn["mundo"]):
            informe["campos"].append("mundo")
            informe["diferencias"].append({"campo": "mundo", "diff": instantanea.diff_mundo(
                va["mundo"], vn["mundo"], anterior_mundo, os.path.join(self.ws, "mundo"),
                va["reemplazos"], vn["reemplazos"], LIMITE_DIFF)})
        if va["cuadre"] or vn["cuadre"]:
            informe["campos"].append("cuadre")
            informe["diferencias"].append({"campo": "cuadre", "diff": [f"anterior: {x}" for x in va["cuadre"]]
                                           + [f"nueva: {x}" for x in vn["cuadre"]]})
        problemas = self.expectativa(e, va, foto_inicial)
        if problemas:
            informe.update(estado="FALLÓ (expectativa)", motivo="; ".join(problemas))
        elif informe["campos"]:
            informe["estado"] = "DISTINTO"
        else:
            informe["estado"] = "igual"
        return informe

    @staticmethod
    def _resumen(obs):
        corto = []
        for r in obs["pasos"]:
            corto.append({k: (r.get(k)[:4000] if isinstance(r.get(k), str) else r.get(k))
                          for k in ("stdout", "stderr", "salida", "error", "traza", "fuera_del_mundo")})
        return {"fallo": obs["fallo"], "pasos": corto}


# --------------------------------------------------------------------------------------------- los verbos
def linea(r):
    if r["estado"] == "igual":
        return f"igual                {r['escenario']}"
    if r["estado"] == "salteado":
        return f"salteado             {r['escenario']}  ({r.get('motivo')})"
    if r["estado"] == "DISTINTO":
        return f"DISTINTO             {r['escenario']}  ({', '.join(r['campos'])})"
    return f"{r['estado']:<20} {r['escenario']}  ({r.get('motivo', '')})"


def correr(anterior, fachadas, escenarios, entorno=(), tiempo_max=TIEMPO_MAX, informe=None, cobertura=None,
           base_portada=None, salida=None, armadores_=None):
    """Corre los escenarios y devuelve el código de salida (0 solo si todo es igual)."""
    from . import base as _base, cobertura as _cob
    salida = salida or sys.stdout
    escenarios = validar(escenarios)
    if not escenarios:
        raise EscenarioError("no hay escenarios para correr")
    resultados = []
    with Comparador(anterior, fachadas, entorno, tiempo_max, bool(cobertura), armadores_) as c:
        ruta_base = base_portada or _base.BASE
        cache_ant = c.cache("anterior")
        if os.path.isfile(ruta_base):
            cambios = _base.verificar(_base.cargar(ruta_base), lambda k: c.lados["anterior"].archivo(cache_ant, k))
            if cambios:
                print(f"aviso: la herramienta de --anterior cambió desde la versión portada ({len(cambios)} "
                      "cambio(s); detalle con `base --verificar`)\n", file=salida)
        else:
            print("aviso: no hay base portada contra la que verificar --anterior\n", file=salida)
        for lado in c.lados.values():
            for x in lado.commits:
                print(f"{lado.nombre}: {x['en'] or '.'} ← git {x['commit']}", file=salida)
        for e in escenarios:
            r = c.escenario(e)
            resultados.append(r)
            print(linea(r), file=salida, flush=True)
        if c.tokens_salteados:
            print("\naviso: sin PowerShell, los scripts de las llamadas al transporte no se compararon "
                  "(cuenta la corrida de Windows)", file=salida)
        if cobertura:
            cob = _cob.Cobertura()
            for x in c.lineas_cobertura:
                cob.sumar(x)
            archivos = {}
            if os.path.isfile(ruta_base):
                claves = [k for k in _base.cargar(ruta_base) if not k.startswith("_")]
            else:
                modulos = c.lados["anterior"].en(cache_ant, c.lados["anterior"].modulos)
                claves = sorted(os.path.relpath(os.path.join(d, f), modulos).replace("\\", "/")
                                for d, _s, fs in os.walk(modulos) for f in fs if f.endswith(".py"))
            for k in claves:
                ruta = c.lados["anterior"].archivo(cache_ant, k)
                archivos[k] = (ruta, os.path.relpath(ruta, cache_ant).replace("\\", "/"))
            inf = cob.informe(archivos)
            _cob.escribir(inf, cobertura)
            print("\ncobertura del lado viejo:", file=salida)
            for x in _cob.resumen(inf):
                print("  " + x, file=salida)
    cuenta = {}
    for r in resultados:
        cuenta[r["estado"]] = cuenta.get(r["estado"], 0) + 1
    print(f"\n{len(resultados)} escenarios: " + ", ".join(f"{n} {k}" for k, n in sorted(cuenta.items())), file=salida)
    salteados = [r["escenario"] for r in resultados if r["estado"] == "salteado"]
    if salteados:
        print("salteados: " + ", ".join(salteados), file=salida)
    if informe:
        with open(informe, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(resultados, fh, ensure_ascii=False, indent=1)
    return 0 if all(r["estado"] in ("igual", "salteado") for r in resultados) else 1


CODIGO_NOMBRES = r'''
import hashlib, importlib, os, sys
resultado = {}
for clave, modulo, raiz, archivo, esperados in PEDIDOS:
    if not os.path.isfile(archivo):
        resultado[clave] = {"sin_fachada": True}
        continue
    if raiz not in sys.path:
        sys.path.insert(0, raiz)
    try:
        m = importlib.import_module(modulo)
    except BaseException as e:
        resultado[clave] = {"error": type(e).__name__ + ": " + str(e)}
        continue
    hay = set(dir(m))
    ocultos = {"#" + hashlib.sha256(n.encode("utf-8")).hexdigest()[:16] for n in hay}
    resultado[clave] = {"faltan": [n for n in esperados if (n not in ocultos if n.startswith("#") else n not in hay)]}
'''


def nombres(fachadas, base_portada=None, solo=None, entorno=(), salida=None):
    """R1: cada nombre de la base existe en el módulo que da la fachada. Devuelve el código de salida."""
    from . import base as _base
    salida = salida or sys.stdout
    base = _base.cargar(base_portada or _base.BASE)
    claves = [k for k in sorted(base) if not k.startswith("_") and k.endswith(".py")]
    if solo:
        claves = [k for k in claves if k in solo or k.rsplit("/", 1)[-1][:-3] in solo
                  or k.split(":")[-1][:-3].replace("/", ".") in solo]
    with Comparador(fachadas, None, entorno) as c:
        c.lados["nueva"] = c.lados.pop("anterior")
        c.lados["nueva"].nombre = "nueva"
        lado = c.lados["nueva"]
        pedidos = []
        for k in claves:
            archivo = lado.archivo(c.ws, k)
            rel = k.partition(":")[2] if ":" in k else k
            raiz = archivo[: -len(os.path.join(*rel.split("/")))].rstrip("\\/")
            pedidos.append([k, lado.modulo(k), raiz, archivo, _base.nombres(base, k)])
        obs = c.codigo("nueva", "PEDIDOS = %r\n" % (pedidos,) + CODIGO_NOMBRES)
    if obs["fallo"] or not obs["pasos"] or obs["pasos"][0].get("error"):
        detalle = obs["fallo"] or (obs["pasos"][0].get("error") if obs["pasos"] else "")
        print(f"FALLÓ  no se pudieron cargar las fachadas: {detalle}", file=salida)
        return 1
    res = obs["pasos"][0]["resultado"] or {}
    malos = 0
    for k in claves:
        r = res.get(k, {})
        if r.get("sin_fachada"):
            print(f"sin fachada  {k}", file=salida)
        elif r.get("error"):
            malos += 1
            print(f"ERROR        {k}  ({r['error']})", file=salida)
        elif r.get("faltan"):
            malos += 1
            print(f"FALTAN       {k}: " + ", ".join(r["faltan"]), file=salida)
        else:
            print(f"completo     {k}", file=salida)
    print(f"\n{len(claves)} archivos: {malos} con faltantes o errores", file=salida)
    return 1 if malos else 0


def scripts(anterior, fachadas=None, solo=None, entorno=(), pares=None, salida=None):
    """Cada plantilla armada con la configuración de la casa contra el script viejo (diseño §4.7)."""
    salida = salida or sys.stdout
    pares = list(pares or _ps1.PLANTILLAS)
    if solo:
        pares = [p for p in pares if p[1] in solo or p[0] in solo]
    componente = os.path.dirname(os.path.dirname(AQUI))
    with Comparador(anterior, fachadas or componente, entorno) as c:
        cache_ant = c.cache("anterior")
        e = {"entorno": {"ARCHIVO_CONFIG": os.environ["ARCHIVO_CONFIG"]}} if os.environ.get("ARCHIVO_CONFIG") else {}
        obs = c.codigo("nueva", _ps1.codigo_armar([p for p, _v in pares]), e)

        def viejo_de(rel):
            ruta = c.lados["anterior"].archivo(cache_ant, rel)
            return _ps1.leer(ruta) if os.path.isfile(ruta) else None
        if obs["fallo"] or not obs["pasos"] or obs["pasos"][0].get("error"):
            detalle = obs["fallo"] or (obs["pasos"][0].get("error") if obs["pasos"] else "")
            print(f"FALLÓ  no se pudieron armar las plantillas: {detalle}", file=salida)
            return 1
        filas = _ps1.informe(pares, obs["pasos"][0]["resultado"] or {}, viejo_de)
    _ps1.main_texto(filas, salida)
    if any(f[0] == "salteado" for f in filas):
        print("\naviso: sin PowerShell, los .ps1 no se compararon (cuenta la corrida de Windows)", file=salida)
    malos = [f for f in filas if f[0] not in ("igual", "salteado")]
    print(f"\n{len(filas)} scripts: {len(malos)} distintos o faltantes", file=salida)
    return 1 if malos else 0
