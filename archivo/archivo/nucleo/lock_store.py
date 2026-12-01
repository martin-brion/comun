r"""lock_store.py - un solo escritor a la vez en el store del archivo de correo: `Correo Archivado\_log\ingesta.lock`.

El backfill de una PC (`ingerir.py --aplicar`, `vistas.py --publicar`) y la ingesta viva del servicio
(`ingesta_viva.py`) escriben el mismo registro y los mismos `current.json`: si corrieran a la vez, uno pisaría el
registro del otro o publicarían la misma versión de un shard. El lock va en `_log` (la cuenta de servicio no tiene
escritura en la raíz ni en `_acl`).

Contenido (JSON): {"dueno", "host", "pid", "proceso", "tomado", "refrescado"} (UTC ISO). Se crea con
O_CREAT|O_EXCL (sobre SMB es un CREATE con FILE_CREATE: atómico en el server). Reglas:
  - Otro dueño con el lock fresco -> `LockOcupado` (el llamador decide: la ingesta viva se saltea y lo informa).
  - Lock con `refrescado` de hace más de `VIEJO_HORAS` -> `LockOcupado(viejo=True)`: es un AVISO, nunca se roba
    en silencio. Lo libera una persona con `ingesta_viva.py lock liberar --forzar` después de mirar quién era.
  - Reentrante SOLO para una sesión tomada a mano (`proceso="sesion"`, `ingesta_viva.py lock tomar`) del MISMO
    dueño: el backfill de la PC toma la sesión una vez y `ingerir.py`/`vistas.py` corren adentro sin soltarla.
  - Quien lo creó lo borra al salir; un proceso largo llama `refrescar()` para que no parezca abandonado.
"""
import datetime
import getpass
import json
import os
import platform
from pathlib import Path

NOMBRE = "ingesta.lock"
VIEJO_HORAS = 6
SESION = "sesion"


class LockOcupado(RuntimeError):
    def __init__(self, info, viejo):
        self.info = info or {}
        self.viejo = viejo
        edad = self.info.get("_edad_horas")
        super().__init__(
            f"store ocupado por {self.info.get('dueno')!r} ({self.info.get('proceso')}, pid {self.info.get('pid')}"
            f" en {self.info.get('host')}) desde {self.info.get('tomado')}"
            + (f"; sin refrescar hace {edad:.1f} h (> {VIEJO_HORAS} h): lock VIEJO, no se roba -- revisar y liberar "
               "a mano con `ingesta_viva.py lock liberar --forzar`" if viejo else ""))


def _ahora():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def dueno_local():
    """`<host>:<usuario>`: identifica la máquina y la cuenta que escribe (una PC, o el servicio)."""
    try:
        usuario = getpass.getuser()
    except Exception:
        usuario = os.environ.get("USERNAME") or os.environ.get("USER") or "?"
    return f"{platform.node()}:{usuario}"


def ruta_lock(raiz):
    return Path(raiz) / "_log" / NOMBRE


def leer(raiz, ahora=None):
    """El contenido del lock (con `_edad_horas` calculada) o None si no hay lock."""
    ruta = ruta_lock(raiz)
    try:
        info = json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        info = {"dueno": "?", "proceso": "?", "tomado": None, "refrescado": None, "_ilegible": True}
    ahora = ahora or _ahora()
    ref = info.get("refrescado") or info.get("tomado")
    try:
        edad = (ahora - datetime.datetime.fromisoformat(ref)).total_seconds() / 3600.0
    except (TypeError, ValueError):
        edad = float("inf")      # sin hora legible: se trata como viejo (fail-closed, nunca se roba)
    info["_edad_horas"] = edad
    return info


class Lock:
    def __init__(self, raiz, dueno, proceso, ahora=None):
        self.raiz = Path(raiz)
        self.dueno = dueno
        self.proceso = proceso
        self._ahora = ahora or _ahora
        self.propio = False      # True = lo creó este objeto (lo borra al salir)

    def _contenido(self, tomado=None):
        ahora = _iso(self._ahora())
        return {"dueno": self.dueno, "host": platform.node(), "pid": os.getpid(), "proceso": self.proceso,
                "tomado": tomado or ahora, "refrescado": ahora}

    def tomar(self):
        ruta = ruta_lock(self.raiz)
        if not ruta.parent.is_dir():
            if not self.raiz.is_dir():
                raise FileNotFoundError(f"no existe la raíz del store: {self.raiz}")
            ruta.parent.mkdir(exist_ok=True)       # solo `_log`, colgando de una raíz que ya existe
        try:
            fd = os.open(str(ruta), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640)
        except FileExistsError:
            info = leer(self.raiz, self._ahora())
            if info is None:                       # se liberó entre el open y la lectura: un reintento
                return self.tomar()
            if info.get("proceso") == SESION and info.get("dueno") == self.dueno:
                self.propio = False
                return self
            raise LockOcupado(info, viejo=info["_edad_horas"] > VIEJO_HORAS)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self._contenido(), fh, ensure_ascii=False)
        self.propio = True
        return self

    def refrescar(self):
        if not self.propio:
            return
        ruta = ruta_lock(self.raiz)
        info = leer(self.raiz) or {}
        if info.get("dueno") != self.dueno or info.get("pid") != os.getpid():
            raise RuntimeError(f"el lock {ruta} ya no es de este proceso ({info.get('dueno')}, pid "
                               f"{info.get('pid')}): alguien lo liberó a mano; se corta para no escribir sin lock")
        tmp = ruta.with_name(ruta.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self._contenido(info.get("tomado")), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ruta)

    def soltar(self):
        if not self.propio:
            return
        ruta = ruta_lock(self.raiz)
        info = leer(self.raiz) or {}
        if info.get("dueno") == self.dueno and info.get("pid") == os.getpid():
            ruta.unlink()
        self.propio = False

    def __enter__(self):
        return self.tomar()

    def __exit__(self, *_exc):
        self.soltar()
        return False


def tomar(raiz, dueno=None, proceso="?", ahora=None):
    """Context manager: `with lock_store.tomar(raiz, proceso="ingerir.py") as lk: ... lk.refrescar()`."""
    return Lock(raiz, dueno or dueno_local(), proceso, ahora=ahora)


def tomar_sesion(raiz, dueno=None):
    """Toma el lock como SESIÓN (queda puesto al salir del proceso): el backfill de la PC encierra entre
    `lock tomar` y `lock liberar` sus `ingerir.py --aplicar` / `vistas.py --publicar`."""
    lk = Lock(raiz, dueno or dueno_local(), SESION)
    lk.tomar()
    lk.propio = False      # no lo suelta el objeto: lo libera `liberar()`
    return lk


def refrescar_sesion(raiz, dueno=None, ahora=None):
    """Renueva `refrescado` de una SESIÓN propia (mismo dueño), conservando `tomado`: un lote que dura más de
    `VIEJO_HORAS` dentro de `lock tomar` no se vuelve «viejo» para la ingesta viva. Lock de otro o ausente ->
    `LockOcupado` / None, sin tocar nada."""
    dueno = dueno or dueno_local()
    info = leer(raiz)
    if info is None:
        return None
    if not (info.get("proceso") == SESION and info.get("dueno") == dueno):
        raise LockOcupado(info, viejo=info["_edad_horas"] > VIEJO_HORAS)
    lk = Lock(raiz, dueno, SESION, ahora=ahora)
    contenido = lk._contenido(info.get("tomado"))
    contenido["pid"] = info.get("pid")
    ruta = ruta_lock(raiz)
    tmp = ruta.with_name(ruta.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(contenido, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)
    return contenido


def liberar(raiz, dueno=None, forzar=False):
    """Borra el lock. Sin `forzar`, solo si es una sesión del mismo dueño. Devuelve lo que había (o None)."""
    info = leer(raiz)
    if info is None:
        return None
    if not forzar and not (info.get("proceso") == SESION and info.get("dueno") == (dueno or dueno_local())):
        raise LockOcupado(info, viejo=info["_edad_horas"] > VIEJO_HORAS)
    ruta_lock(raiz).unlink()
    return info
