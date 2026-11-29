"""Corre un paso de un escenario en este proceso, con el mundo, los relojes y la identidad fijos (diseño §4.2).

Lo lanza el comparador, uno por lado y por paso:

    python -B <esta carpeta>/hijo.py <trabajo.json>

Se corre por ruta y no como `archivo.comparar.hijo`: el lado nuevo importa su propio paquete `archivo`, y un
`dobles.py` o `mundo.py` del lado no tiene que chocar con los de acá. Por eso este archivo saca su carpeta de
`sys.path` y carga sus vecinos por ruta, con nombres que empiezan con `_archivo_comparar_`. Solo biblioteca estándar.

Antes de importar el lado fija:
- el reloj: arranca en `trabajo["reloj"]` (2026-01-15T12:00:00Z) y avanza **solo** con `time.sleep`, que no espera
  y anota cada espera. `time.time`, `monotonic`, `perf_counter`, `localtime`, `gmtime`, `strftime`, `ctime` y
  `datetime.datetime.now/utcnow/today`, `datetime.date.today` leen ese reloj; la hora local es UTC;
- los azares: `random.seed(0)`, `secrets`, `uuid.uuid4`, `os.urandom` y los nombres de `tempfile`, deterministas;
  `PYTHONHASHSEED=0` lo pone el comparador al lanzar;
- la identidad: `os.getpid()` = 4242, equipo `equipo.test`, usuario `usuario`;
- `tempfile.tempdir` = `<mundo>/tmp`;
- los dobles (`dobles.py`): red, programas externos, IMAP, SMTP, SMB, antivirus, transporte.

El resultado (salida, errores, código, excepción, retorno, llamadas a los dobles, esperas) va al archivo que dice
`trabajo["resultado"]`, nunca a la salida estándar.
"""
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != AQUI]

import importlib.util  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import traceback  # noqa: E402

PREFIJO = "_archivo_comparar_"


def cargar(nombre):
    """Un vecino de este archivo (`dobles`, `mundo`), cargado por ruta con un nombre que no choca."""
    clave = PREFIJO + nombre
    if clave in sys.modules:
        return sys.modules[clave]
    spec = importlib.util.spec_from_file_location(clave, os.path.join(AQUI, nombre + ".py"))
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[clave] = modulo
    spec.loader.exec_module(modulo)
    return modulo


# -------------------------------------------------------------------------------------------------- relojes
class Reloj:
    def __init__(self, inicio, registro):
        self.t = float(inicio)
        self.registro = registro

    def time(self):
        return self.t

    def time_ns(self):
        return int(round(self.t * 1e9))

    def sleep(self, segundos):
        segundos = float(segundos)
        if segundos < 0:
            raise ValueError("sleep length must be non-negative")
        self.t += segundos
        self.registro.espera(segundos)


def fijar(trabajo, registro):
    """Relojes, azares e identidad (la tabla de §4.2). Devuelve el reloj."""
    import calendar
    import datetime
    import getpass
    import platform
    import random
    import secrets
    import socket
    import tempfile
    import time
    import uuid

    reloj = Reloj(trabajo["reloj"], registro)
    real_gmtime, real_strftime, real_asctime = time.gmtime, time.strftime, time.asctime

    def gmtime(secs=None):
        return real_gmtime(reloj.t if secs is None else secs)

    def strftime(formato, t=None):
        return real_strftime(formato, gmtime() if t is None else t)

    def asctime(t=None):
        return real_asctime(gmtime() if t is None else t)

    def ctime(secs=None):
        return real_asctime(gmtime(secs))

    def mktime(t):
        return float(calendar.timegm(t))

    for nombre in ("time", "monotonic", "perf_counter", "process_time", "thread_time"):
        setattr(time, nombre, reloj.time)
    for nombre in ("time_ns", "monotonic_ns", "perf_counter_ns", "process_time_ns", "thread_time_ns"):
        setattr(time, nombre, reloj.time_ns)
    time.sleep = reloj.sleep
    time.gmtime, time.localtime, time.strftime = gmtime, gmtime, strftime
    time.asctime, time.ctime, time.mktime = asctime, ctime, mktime
    if hasattr(time, "tzset"):
        time.tzset()

    real_dt, real_date = datetime.datetime, datetime.date

    class _MetaDT(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_dt)

        def __subclasscheck__(cls, sub):
            return issubclass(sub, real_dt)

    class _MetaDate(type):
        def __instancecheck__(cls, obj):
            return isinstance(obj, real_date)

        def __subclasscheck__(cls, sub):
            return issubclass(sub, real_date)

    class datetime_fijo(real_dt, metaclass=_MetaDT):
        @classmethod
        def now(cls, tz=None):
            utc = real_dt.fromtimestamp(reloj.t, datetime.timezone.utc)
            d = utc.replace(tzinfo=None) if tz is None else utc.astimezone(tz)
            return cls(d.year, d.month, d.day, d.hour, d.minute, d.second, d.microsecond, d.tzinfo, fold=d.fold)

        @classmethod
        def utcnow(cls):
            return cls.now()

        @classmethod
        def today(cls):
            return cls.now()

    class date_fija(real_date, metaclass=_MetaDate):
        @classmethod
        def today(cls):
            d = real_dt.fromtimestamp(reloj.t, datetime.timezone.utc)
            return cls(d.year, d.month, d.day)

    datetime_fijo.__name__ = datetime_fijo.__qualname__ = "datetime"
    date_fija.__name__ = date_fija.__qualname__ = "date"
    datetime_fijo.__module__ = date_fija.__module__ = "datetime"
    datetime.datetime, datetime.date = datetime_fijo, date_fija

    random.seed(0)
    azar = random.Random(trabajo.get("semilla", 0))

    def token_bytes(n=None):
        return azar.randbytes(32 if n is None else n)

    secrets.token_bytes = token_bytes
    secrets.choice = azar.choice
    secrets.randbelow = azar.randrange
    secrets.randbits = azar.getrandbits
    uuid.uuid4 = lambda: uuid.UUID(bytes=azar.randbytes(16), version=4)
    os.urandom = lambda n: azar.randbytes(n)

    os.getpid = lambda: 4242
    platform.node = lambda: "equipo.test"
    socket.gethostname = lambda: "equipo.test"
    getpass.getuser = lambda: "usuario"

    mundo = trabajo["mundo"]
    tmp = os.path.join(mundo, "tmp")
    os.makedirs(tmp, exist_ok=True)
    tempfile.tempdir = tmp

    class Nombres(tempfile._RandomNameSequence):
        _azar = random.Random(trabajo.get("semilla", 0) + 1)

        @property
        def rng(self):
            return self._azar

    tempfile._name_sequence = Nombres()

    # El espacio libre que una herramienta imprime («libre en el share: 55.8 GB») es del disco de esta PC y cambia de una
    # corrida a la otra: se fija, como la hora (400 GB libres de 500).
    import collections
    import shutil
    uso = collections.namedtuple("usage", "total used free")
    shutil.disk_usage = lambda _ruta: uso(500 * 10 ** 9, 100 * 10 ** 9, 400 * 10 ** 9)
    return reloj


# ------------------------------------------------------------------------------------------- normalización
def reemplazos_de_rutas():
    """Normalización 1 (diseño §4.6): las carpetas del componente y de `mail` que cargó este lado."""
    salida = []
    for paquete, marca in (("archivo", "<componente>"), ("mail", "<mail>")):
        m = sys.modules.get(paquete)
        archivo = getattr(m, "__file__", None) if m is not None else None
        if archivo:
            salida.append((os.path.dirname(os.path.dirname(os.path.abspath(archivo))), marca))
    return salida


def variantes(ruta):
    barras = ruta.replace("\\", "/")
    return sorted({ruta, barras, ruta.replace("\\", "\\\\"), barras.replace("/", "\\")}, key=len, reverse=True)


def normalizar(x, reemplazos):
    if not reemplazos:
        return x
    s = json.dumps(x, ensure_ascii=False)
    for ruta, marca in reemplazos:
        for v in variantes(ruta):
            s = s.replace(json.dumps(v, ensure_ascii=False)[1:-1], marca)
    return json.loads(s)


def a_json(x):
    """Lo que devuelve una llamada de librería, en una forma que se puede guardar y comparar."""
    import datetime
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    if isinstance(x, dict):
        return {str(k): a_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [a_json(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted((a_json(v) for v in x), key=lambda v: json.dumps(v, sort_keys=True, default=str))
    if isinstance(x, bytes):
        return {"bytes": x.decode("latin-1")}
    if isinstance(x, os.PathLike):
        return os.fspath(x)
    if isinstance(x, (datetime.datetime, datetime.date)):
        return x.isoformat()
    if hasattr(x, "__dict__") and type(x).__name__ == "Namespace":
        return {"Namespace": a_json(vars(x))}
    return repr(x)


# ----------------------------------------------------------------------------------------------- un paso
def _salida_de(e, err):
    if e.code is None:
        return 0
    if isinstance(e.code, int):
        return e.code
    err.write(str(e.code) + "\n")
    return 1


def correr(trabajo):
    dobles = cargar("dobles")
    registro = dobles.Registro(None)
    reloj = fijar(trabajo, registro)
    estado = trabajo.get("estado") or {}
    if estado.get("reloj"):
        reloj.t = float(estado["reloj"])
    registro = dobles.instalar(trabajo.get("dobles"), trabajo["mundo"], senal=trabajo.get("senal"),
                               estado=estado.get("dobles"), ganchos=trabajo.get("ganchos"))
    reloj.registro = registro

    paso = trabajo["paso"]
    modulos = trabajo["modulos"]
    antes = list(trabajo.get("servidor") or []) + [modulos] + list(trabajo.get("ruta") or [])
    sys.path[:0] = antes
    sys.path[len(antes):len(antes)] = list(trabajo.get("entorno") or [])
    os.chdir(trabajo["mundo"])

    out_b, err_b = io.BytesIO(), io.BytesIO()
    out = io.TextIOWrapper(out_b, encoding="utf-8", errors="backslashreplace", newline="\n", write_through=True)
    err = io.TextIOWrapper(err_b, encoding="utf-8", errors="backslashreplace", newline="\n", write_through=True)
    entrada = io.TextIOWrapper(io.BytesIO((paso.get("entrada") or "").encode("utf-8")), encoding="utf-8")
    viejos = sys.stdout, sys.stderr, sys.stdin, list(sys.argv)
    salida, error, resultado, fallo = 0, None, None, None
    espacio = {"__name__": "__comparar__", "mundo": trabajo["mundo"], "ws": trabajo["ws"], "dobles": dobles,
               "registro": registro, "modulos": modulos}

    def ejecutar():
        nonlocal resultado
        for codigo in trabajo.get("preparar") or ():
            exec(compile(codigo, "<preparar>", "exec"), dict(espacio))
        clase = paso.get("clase", "modulo")
        if clase in ("modulo", "ayuda"):
            script = os.path.join(modulos, *(paso.get("script") or paso["modulo"]).split("/")) + ".py"
            argv = list(paso.get("argv") or (["--help"] if clase == "ayuda" else []))
            carpeta = os.path.dirname(script)
            if sys.path[0] != carpeta:
                sys.path.insert(0, carpeta)
            sys.argv = [script] + argv
            import runpy
            runpy.run_path(script, run_name="__main__")
        elif clase == "codigo":
            import argparse
            local = dict(espacio, Namespace=argparse.Namespace)
            exec(compile(paso["codigo"], "<escenario>", "exec"), local)
            resultado = local.get("resultado")
        else:
            raise ValueError(f"clase de paso desconocida: {clase}")

    cobertura = None
    afuera = None

    def lineas_de(tracer):
        salida = {}
        raiz = os.path.abspath(trabajo["ws"])
        for (archivo, linea), _n in tracer.results().counts.items():
            a = os.path.abspath(archivo)
            if a.startswith(raiz + os.sep):
                salida.setdefault(os.path.relpath(a, raiz).replace("\\", "/"), set()).add(linea)
        return {k: sorted(v) for k, v in sorted(salida.items())}

    try:
        sys.stdout, sys.stderr, sys.stdin = out, err, entrada
        outlook = (trabajo.get("dobles") or {}).get("outlook")
        if outlook is not None:
            from mail.outlook import doble as _doble_outlook
            contexto = _doble_outlook.instalar(outlook.get("buzon") or _doble_outlook.BUZON_EJEMPLO)
            contexto.__enter__()
        try:
            if trabajo.get("cobertura"):
                import trace
                tracer = trace.Trace(count=1, trace=0)
                try:
                    tracer.runfunc(ejecutar)
                finally:
                    cobertura = lineas_de(tracer)
            else:
                ejecutar()
        except SystemExit as e:
            salida = _salida_de(e, err)
        except dobles.FueraDelMundo as e:
            afuera = str(e)
        except BaseException as e:            # noqa: BLE001 - se informa tipo y mensaje, sin la traza
            salida = 1
            error = f"{type(e).__name__}: {e}"
            detalle = traceback.format_exception(type(e), e, e.__traceback__)
            fallo = "".join(detalle)[-4000:]
    finally:
        sys.stdout, sys.stderr, sys.stdin = viejos[0], viejos[1], viejos[2]
        sys.argv = viejos[3]
    out.flush()
    err.flush()
    reemplazos = reemplazos_de_rutas()
    if registro.fuera and afuera is None:
        afuera = registro.fuera[0]
    obs = {"stdout": out_b.getvalue().decode("utf-8", errors="replace"),
           "stderr": err_b.getvalue().decode("utf-8", errors="replace"),
           "salida": salida, "error": error, "resultado": a_json(resultado),
           "llamadas": registro.llamadas, "esperas": registro.esperas, "dobles": dobles.resumen()}
    obs = normalizar(obs, reemplazos)
    obs["traza"] = fallo
    obs["fuera_del_mundo"] = afuera
    obs["reemplazos"] = reemplazos
    obs["cobertura"] = cobertura
    obs["estado_salida"] = {"reloj": reloj.t, "dobles": dobles.estado()}
    return obs


def main(ruta):
    with open(ruta, encoding="utf-8") as fh:
        trabajo = json.load(fh)
    obs = correr(trabajo)
    with open(trabajo["resultado"], "w", encoding="utf-8") as fh:
        json.dump(obs, fh, ensure_ascii=False)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1])
