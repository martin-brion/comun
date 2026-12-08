"""Los parámetros de la instancia (`vigia.json`). Todo lo que nombra un servidor, una imagen propia o un horario vive acá,
nunca en el código. Un archivo con una clave desconocida o un valor fuera de forma no arranca: no se adivina."""
import datetime
import json
import re
import string

from . import versiones

# Las clases de plazo (0.6.0): cuánto plazo tiene una candidata, cuánto madura y en qué ventana entra, según lo que
# arregla. `diaria` es `ventana_urgente`; sin ella, cae en la ordinaria.
CLASES = {"kev_expuesto": {"plazo_h": 24, "maduracion_h": 0, "ventana": "diaria"},
          "alta_expuesta": {"plazo_h": 72, "maduracion_h": 24, "ventana": "diaria"},
          "alta_interna": {"plazo_h": 168, "maduracion_h": 72, "ventana": "diaria"},
          "ordinario": {"plazo_h": 720, "maduracion_h": 168, "ventana": "ordinaria"}}
PLAZOS_H = {k: v["plazo_h"] for k, v in CLASES.items()}
_CLASE = {"plazo_h", "maduracion_h", "ventana"}
SISTEMA = "sistema"      # la clase opcional del reinicio de la pieza `sistema` (0.6.0-dev.3); las imágenes no la toman
AVISO_SOPORTE_DIAS = 90
POR_DEFECTO = {"nivel": "nunca", "expuesto": False}
_NOMBRE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_CLAVES = {"servidores", "propias", "componentes", "por_defecto", "maduracion_dias", "plazos_h", "fuentes", "escaner",
           "estado_dir", "registro_dir", "foto_vigencia_s", "ventana", "acciones", "playbooks", "max_por_ventana",
           "espera_salud_s", "aviso", "ventana_urgente", "espera_reinicio_s", "maquinas", "repos", "sistema_plazo_h",
           "pausa_max_dias"}
_CLAVES |= {"clases", "aviso_soporte_dias"}                # 0.6.0, etapa 1
_COMPONENTE = {"nivel", "expuesto", "linea", "base", "nota", "playbook", "rama", "soporte_hasta"}
_COMPONENTE |= {"sello"}                                    # 0.6.0, etapa 3 (CONTRATO §10)
_RAMA_VERSION = re.compile(r"^\d{1,9}(\.\d{1,9}){0,3}$")
_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Los tipos de acción que el ejecutor sabe hacer, y las acciones con nombre que cada uno le pide a la instancia.
PLAYBOOKS = {"imagen": ("respaldo_vigente", "aplicar_imagen", "verificar", "volver_imagen"),
             "datos": ("respaldo_vigente", "respaldar_datos", "aplicar_imagen", "verificar", "restaurar_datos",
                       "volver_imagen"),
             # Una imagen propia que se rehace igual, sobre la versión nueva de su base: la vuelta atrás es la imagen
             # anterior, armada sobre la base anterior, que la instancia conserva.
             "propia": ("respaldo_vigente", "construir_propia", "aplicar_propia", "verificar", "volver_propia"),
             # El reinicio del servidor, para un kernel o una biblioteca que la rutina del sistema ya instaló. No tiene
             # vuelta atrás: va último en la pasada y, si algo no vuelve, escala.
             "reinicio": ("respaldo_vigente", "reiniciar", "verificar_servidor"),
             # Un programa que corre fuera de los contenedores (0.6.0, etapa 3): la instancia lo baja, verifica su firma y lo
             # instala; la vuelta atrás es instalar la versión anterior. Lo que se mide es la versión que imprime.
             "programa": ("respaldo_vigente", "instalar_programa", "verificar_programa", "volver_programa")}
ACCIONES = {"respaldo_vigente": (), "aplicar_imagen": ("servicio", "referencia"), "verificar": ("servicio",),
            "volver_imagen": ("servicio", "referencia"), "respaldar_datos": ("servicio", "marca"),
            "restaurar_datos": ("servicio", "marca"), "construir_propia": ("servicio", "base"),
            "aplicar_propia": ("servicio", "base"), "volver_propia": ("servicio", "base"), "reiniciar": (),
            "verificar_servidor": (), "instalar_programa": ("programa", "version"),
            "verificar_programa": ("programa",), "volver_programa": ("programa", "version")}
# Huecos que una acción de un servicio puede usar además de los suyos: el proyecto de compose, cuando dos proyectos
# tienen un servicio con el mismo nombre.
OPCIONALES = {a: ("proyecto",) for a, h in ACCIONES.items() if "servicio" in h}
_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MAQUINA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_REMOTO = re.compile(r"^https://[a-z0-9][a-z0-9.-]{0,199}(:\d{1,5})?/[A-Za-z0-9._/~-]{1,300}$")
_RAMA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")


class ConfigError(Exception):
    pass


def _componente(nombre, c, base):
    if not isinstance(c, dict) or set(c) - _COMPONENTE:
        raise ConfigError(f"componente {nombre}: claves desconocidas")
    r = {**base, **c}
    if r["nivel"] not in versiones.NIVELES:
        raise ConfigError(f"componente {nombre}: nivel inválido")
    if not isinstance(r["expuesto"], bool):
        raise ConfigError(f"componente {nombre}: expuesto es sí o no")
    if "linea" in r and (type(r["linea"]) is not int or not 1 <= r["linea"] <= 4):
        raise ConfigError(f"componente {nombre}: linea inválida")
    if "base" in r and versiones.referencia(r["base"]) is None:
        raise ConfigError(f"componente {nombre}: base inválida")
    if "playbook" in r and r["playbook"] not in PLAYBOOKS:
        raise ConfigError(f"componente {nombre}: playbook desconocido")
    if "sello" in r and not isinstance(r["sello"], bool):
        raise ConfigError(f"componente {nombre}: sello es sí o no")
    _rama(nombre, r)
    return r


def _rama(nombre, r):
    """La rama de soporte declarada: el comienzo de la versión («1.4») y, si se da, hasta cuándo tiene soporte."""
    if "rama" in r and (not isinstance(r["rama"], str) or not _RAMA_VERSION.fullmatch(r["rama"])):
        raise ConfigError(f"componente {nombre}: rama es el comienzo de una versión, como «1.4»")
    if "soporte_hasta" in r:
        if "rama" not in r:
            raise ConfigError(f"componente {nombre}: soporte_hasta va con su rama")
        try:
            if not isinstance(r["soporte_hasta"], str) or not _FECHA.fullmatch(r["soporte_hasta"]):
                raise ValueError
            datetime.date.fromisoformat(r["soporte_hasta"])
        except ValueError:
            raise ConfigError(f"componente {nombre}: soporte_hasta es una fecha AAAA-MM-DD") from None


def _plantilla(nombre, argv):
    """Una acción es una lista de argumentos, nunca una línea de shell. Solo admite los huecos de esa acción."""
    if not (isinstance(argv, list) and argv and all(isinstance(x, str) and x for x in argv)):
        raise ConfigError(f"acción {nombre}: es un comando en lista")
    huecos = set()
    try:
        for x in argv:
            for _, campo, formato, conversion in string.Formatter().parse(x):
                if campo is not None:
                    if formato or conversion:
                        raise ConfigError(f"acción {nombre}: hueco con formato")
                    huecos.add(campo)
    except ValueError:
        raise ConfigError(f"acción {nombre}: llaves sin cerrar") from None
    if huecos - set(ACCIONES[nombre]) - set(OPCIONALES.get(nombre, ())):
        raise ConfigError(f"acción {nombre}: hueco desconocido")
    return list(argv)


def _comando(valor):
    return isinstance(valor, list) and bool(valor) and all(isinstance(x, str) and x for x in valor)


def _maquinas(m, servidores):
    """El censo de máquinas virtuales: un archivo que deja la instancia (lo escribe el hipervisor) y las que se esperan."""
    if m is None:
        return None
    if (not isinstance(m, dict) or set(m) - {"archivo", "vigencia_s", "esperadas"}
            or not isinstance(m.get("archivo"), str) or not m["archivo"]):
        raise ConfigError("maquinas: archivo, vigencia_s y esperadas")
    vigencia = m.get("vigencia_s", 3600)
    esperadas = m.get("esperadas", {})
    if type(vigencia) is not int or vigencia <= 0 or not isinstance(esperadas, dict):
        raise ConfigError("maquinas inválido")
    limpias = {}
    for nombre, e in esperadas.items():
        if not _MAQUINA.fullmatch(str(nombre)) or not isinstance(e, dict) or set(e) - {"servidor", "apagada", "sin_vigia"}:
            raise ConfigError(f"maquinas: {nombre} inválida")
        servidor = e.get("servidor")
        if servidor is not None and servidor not in servidores:
            raise ConfigError(f"maquinas: {nombre} nombra un servidor desconocido")
        if not isinstance(e.get("apagada", False), bool) or not isinstance(e.get("sin_vigia", False), bool):
            raise ConfigError(f"maquinas: {nombre}: apagada y sin_vigia son sí o no")
        if servidor is not None and e.get("sin_vigia"):
            raise ConfigError(f"maquinas: {nombre}: tiene servidor o es sin_vigia, no las dos")
        limpias[nombre] = {"servidor": servidor, "apagada": e.get("apagada", False), "sin_vigia": e.get("sin_vigia", False)}
    return {"archivo": m["archivo"], "vigencia_s": vigencia, "esperadas": limpias}


def _repos(lista, servidores):
    """Repositorios montados (los addons de un Odoo, por ejemplo): el commit local contra la punta de su rama remota."""
    if not isinstance(lista, list):
        raise ConfigError("repos es una lista")
    vistos, limpios = set(), []
    for r in lista:
        if (not isinstance(r, dict) or set(r) - {"nombre", "servidor", "local", "remoto", "rama", "sellado"}
                or not _NOMBRE.fullmatch(str(r.get("nombre"))) or r["nombre"] in vistos):
            raise ConfigError("repos: cada uno con nombre único, servidor, local, remoto y rama")
        if not isinstance(r.get("sellado", False), bool):
            raise ConfigError(f"repos {r['nombre']}: sellado es sí o no")
        if r.get("servidor") not in servidores or not _comando(r.get("local")):
            raise ConfigError(f"repos {r['nombre']}: servidor conocido y local como comando en lista")
        if (not isinstance(r.get("remoto"), str) or not _REMOTO.fullmatch(r["remoto"])
                or not isinstance(r.get("rama"), str) or not _RAMA.fullmatch(r["rama"])):
            raise ConfigError(f"repos {r['nombre']}: remoto https y rama válidos")
        vistos.add(r["nombre"])
        limpios.append({**{k: r[k] for k in ("nombre", "servidor", "local", "remoto", "rama")},
                        "sellado": r.get("sellado", False)})
    return limpios


def _clases(crudo):
    """Las clases de plazo, sobre las de fábrica. `plazos_h` (el plazo de cada clase) y `maduracion_dias` (la maduración
    de `ordinario`) siguen valiendo; si una de ellas y `clases` dicen distinto sobre lo mismo, no carga: no se adivina
    cuál vale."""
    dadas = crudo.get("clases", {})
    if (not isinstance(dadas, dict) or set(dadas) - set(CLASES) - {SISTEMA}
            or not all(isinstance(c, dict) and not set(c) - _CLASE for c in dadas.values())):
        raise ConfigError("clases: kev_expuesto, alta_expuesta, alta_interna, ordinario o sistema, cada una con "
                          "plazo_h, maduracion_h o ventana")
    plazos = crudo.get("plazos_h", {})
    if not isinstance(plazos, dict) or set(plazos) - set(CLASES):
        raise ConfigError("plazos_h inválido")
    maduracion = crudo.get("maduracion_dias")
    if maduracion is not None and (type(maduracion) is not int or not 0 <= maduracion <= 90):
        raise ConfigError("maduracion_dias inválido")
    clases = {}
    for nombre, fabrica in CLASES.items():
        vieja = {}
        if nombre in plazos:
            vieja["plazo_h"] = plazos[nombre]
        if nombre == "ordinario" and maduracion is not None:
            vieja["maduracion_h"] = maduracion * 24
        c = {**fabrica, **vieja, **dadas.get(nombre, {})}
        if type(c["plazo_h"]) is not int or c["plazo_h"] <= 0:
            raise ConfigError(f"plazos_h o clases: el plazo de {nombre} es un entero de horas mayor que cero")
        if type(c["maduracion_h"]) is not int or not 0 <= c["maduracion_h"] <= 90 * 24:
            raise ConfigError(f"maduracion_dias o clases: la maduración de {nombre} es de 0 a 2160 horas")
        if c["ventana"] not in ("diaria", "ordinaria"):
            raise ConfigError(f"clases: la ventana de {nombre} es «diaria» u «ordinaria»")
        for clave, valor in vieja.items():
            if clave in dadas.get(nombre, {}) and dadas[nombre][clave] != valor:
                raise ConfigError(f"clases.{nombre}.{clave} dice distinto que "
                                  + ("plazos_h" if clave == "plazo_h" else "maduracion_dias"))
        clases[nombre] = c
    if SISTEMA in dadas:
        # La clase del reinicio que pide el sistema (0.6.0-dev.3): opcional, y declarada va entera. No tiene maduración:
        # lo instalado ya está instalado.
        c = dadas[SISTEMA]
        if set(c) - {"plazo_h", "ventana", "maduracion_h"} or not {"plazo_h", "ventana"} <= set(c):
            raise ConfigError("clases.sistema: plazo_h y ventana («diaria» u «ordinaria»); maduracion_h solo vale 0")
        if type(c["plazo_h"]) is not int or c["plazo_h"] <= 0:
            raise ConfigError("clases.sistema: el plazo es un entero de horas mayor que cero")
        if c["ventana"] not in ("diaria", "ordinaria"):
            raise ConfigError("clases.sistema: la ventana es «diaria» u «ordinaria»")
        if "maduracion_h" in c and (type(c["maduracion_h"]) is not int or c["maduracion_h"] != 0):
            raise ConfigError("clases.sistema: el reinicio no madura; maduracion_h solo vale 0")
        clases[SISTEMA] = {"plazo_h": c["plazo_h"], "maduracion_h": 0, "ventana": c["ventana"]}
    return clases


def escaner_de(cfg, servidor):
    """El comando del escáner de un servidor: el suyo propio (una hoja remota lo declara) o, si el vigía corre en él, el
    de la instancia. None si no hay con qué escanearlo."""
    if servidor.get("escaner"):
        return servidor["escaner"]
    return cfg["escaner"]["comando"] if servidor.get("lector", "local") == "local" else None


def ventana_de(cfg, clase):
    """La ventana en que entra una clase: `diaria` es `ventana_urgente`; sin ella, la ordinaria."""
    if cfg["clases"][clase]["ventana"] == "diaria" and cfg["ventana_urgente"]:
        return cfg["ventana_urgente"]
    return cfg["ventana"]


def periodo_h(ventana):
    """La mayor distancia, en horas, entre dos días seguidos de una ventana (un solo día por semana: 168)."""
    dias = sorted(set(ventana["dias"]))
    return max([b - a for a, b in zip(dias, dias[1:])] + [dias[0] + 7 - dias[-1]]) * 24


def incumplibles(cfg):
    """Las clases cuya maduración más el período de su ventana no caben en su plazo: [(clase, horas que pide, plazo)].
    Una clase sin ventana no se mide: el vigía no la aplica solo y su plazo es de una persona."""
    fallan = []
    for nombre, c in cfg["clases"].items():
        ventana = ventana_de(cfg, nombre)
        if ventana is not None and c["maduracion_h"] + periodo_h(ventana) > c["plazo_h"]:
            fallan.append((nombre, c["maduracion_h"] + periodo_h(ventana), c["plazo_h"]))
    return fallan


def _validar_parches(crudo):
    if not isinstance(crudo, dict) or set(crudo) - _CLAVES:
        raise ConfigError("claves desconocidas en la configuración")
    servidores = crudo.get("servidores")
    if not isinstance(servidores, list) or not servidores:
        raise ConfigError("falta la lista de servidores")
    vistos = set()
    for s in servidores:
        if (not isinstance(s, dict) or set(s) - {"nombre", "lector", "escaner"}
                or not _NOMBRE.fullmatch(str(s.get("nombre")))):
            raise ConfigError("servidor inválido")
        if s["nombre"] in vistos:
            raise ConfigError("servidor repetido")
        vistos.add(s["nombre"])
        lector = s.get("lector", "local")
        if lector != "local" and not (isinstance(lector, list) and lector and all(isinstance(x, str) and x for x in lector)):
            raise ConfigError(f"servidor {s['nombre']}: lector es «local» o un comando en lista")
        if "escaner" in s and not _comando(s["escaner"]):
            raise ConfigError(f"servidor {s['nombre']}: escaner es un comando en lista")
    propias = crudo.get("propias", [])
    if not isinstance(propias, list) or not all(isinstance(p, str) and p for p in propias):
        raise ConfigError("propias es una lista de prefijos")
    base = _componente("por_defecto", crudo.get("por_defecto", {}), POR_DEFECTO)
    if {"rama", "soporte_hasta"} & set(base):
        raise ConfigError("por_defecto: rama y soporte_hasta son de un componente")
    componentes = crudo.get("componentes", {})
    if not isinstance(componentes, dict):
        raise ConfigError("componentes inválido")
    clases = _clases(crudo)
    aviso_soporte = crudo.get("aviso_soporte_dias", AVISO_SOPORTE_DIAS)
    if type(aviso_soporte) is not int or not 0 <= aviso_soporte <= 3650:
        raise ConfigError("aviso_soporte_dias inválido")
    fuentes = {"docker_hub": True, "registros": [], "kev": True, "destinos": [], **crudo.get("fuentes", {})}
    if (set(fuentes) != {"docker_hub", "registros", "kev", "destinos"} or not isinstance(fuentes["registros"], list)
            or not isinstance(fuentes["destinos"], list) or not all(isinstance(d, str) for d in fuentes["destinos"])
            or not all(isinstance(r, str) for r in fuentes["registros"])
            or not isinstance(fuentes["docker_hub"], bool) or not isinstance(fuentes["kev"], bool)):
        raise ConfigError("fuentes inválido")
    escaner = {"comando": None, "tope_s": 2700, **crudo.get("escaner", {})}
    if set(escaner) != {"comando", "tope_s"} or type(escaner["tope_s"]) is not int or escaner["tope_s"] <= 0 or not (
            escaner["comando"] is None or (isinstance(escaner["comando"], list) and escaner["comando"]
                                           and all(isinstance(x, str) and x for x in escaner["comando"]))):
        raise ConfigError("escaner inválido")
    for clave in ("estado_dir", "registro_dir"):
        if not isinstance(crudo.get(clave), str) or not crudo[clave]:
            raise ConfigError(f"falta {clave}")
    vigencia = crudo.get("foto_vigencia_s", 900)
    if type(vigencia) is not int or vigencia <= 0:
        raise ConfigError("foto_vigencia_s inválido")
    ventana = crudo.get("ventana")
    if ventana is not None and not (
            isinstance(ventana, dict) and set(ventana) == {"dias", "desde", "hasta"}
            and isinstance(ventana["dias"], list) and ventana["dias"]
            and all(type(d) is int and 0 <= d <= 6 for d in ventana["dias"])
            and all(isinstance(ventana[k], str) and _HORA.fullmatch(ventana[k]) for k in ("desde", "hasta"))
            and ventana["desde"] < ventana["hasta"]):
        raise ConfigError("ventana inválida: días 0 (lunes) a 6 y un tramo desde < hasta en el mismo día")
    playbooks = crudo.get("playbooks", [])
    if not isinstance(playbooks, list) or set(playbooks) - set(PLAYBOOKS):
        raise ConfigError("playbooks inválido")
    acciones = crudo.get("acciones", {})
    if not isinstance(acciones, dict) or set(acciones) - vistos:
        raise ConfigError("acciones: servidor desconocido")
    limpias = {}
    for servidor, mapa in acciones.items():
        if not isinstance(mapa, dict) or set(mapa) - set(ACCIONES):
            raise ConfigError(f"acciones de {servidor}: acción desconocida")
        limpias[servidor] = {nombre: _plantilla(nombre, argv) for nombre, argv in mapa.items()}
    # Opcional desde 0.6.0-dev.4: sin declararlo no hay tope por cantidad; lo que limita es el cierre de la ventana.
    tope = crudo.get("max_por_ventana")
    espera = crudo.get("espera_salud_s", 180)
    if ((tope is not None and (type(tope) is not int or not 1 <= tope <= 20))
            or type(espera) is not int or not 0 <= espera <= 3600):
        raise ConfigError("max_por_ventana o espera_salud_s inválido")
    urgente = crudo.get("ventana_urgente")
    if urgente is not None:
        urgente = {"dias": list(range(7)), **urgente} if isinstance(urgente, dict) else urgente
        if not (isinstance(urgente, dict) and set(urgente) == {"dias", "desde", "hasta"}
                and isinstance(urgente["dias"], list) and urgente["dias"]
                and all(type(d) is int and 0 <= d <= 6 for d in urgente["dias"])
                and all(isinstance(urgente[k], str) and _HORA.fullmatch(urgente[k]) for k in ("desde", "hasta"))
                and urgente["desde"] < urgente["hasta"]):
            raise ConfigError("ventana_urgente inválida: un tramo desde < hasta en el mismo día y, si se dan, días 0 a 6")
    reinicio = crudo.get("espera_reinicio_s", 1200)
    if type(reinicio) is not int or not 60 <= reinicio <= 7200:
        raise ConfigError("espera_reinicio_s inválido")
    sistema_h = crudo.get("sistema_plazo_h", 72)
    pausa = crudo.get("pausa_max_dias", 7)
    if type(sistema_h) is not int or sistema_h <= 0 or type(pausa) is not int or not 1 <= pausa <= 90:
        raise ConfigError("sistema_plazo_h o pausa_max_dias inválido")
    maquinas = _maquinas(crudo.get("maquinas"), vistos)
    repos = _repos(crudo.get("repos", []), vistos)
    aviso = crudo.get("aviso")
    if aviso is not None and not (isinstance(aviso, list) and aviso and all(isinstance(x, str) and x for x in aviso)):
        raise ConfigError("aviso es un comando en lista")
    return {"servidores": [{"nombre": s["nombre"], "lector": s.get("lector", "local"), "escaner": s.get("escaner")}
                           for s in servidores],
            "propias": list(propias), "por_defecto": base,
            "componentes": {k: _componente(k, v, base) for k, v in componentes.items()},
            "clases": clases, "plazos_h": {k: c["plazo_h"] for k, c in clases.items()},
            "aviso_soporte_dias": aviso_soporte, "fuentes": fuentes, "escaner": escaner,
            "estado_dir": crudo["estado_dir"], "registro_dir": crudo["registro_dir"], "foto_vigencia_s": vigencia,
            "ventana": ventana, "acciones": limpias, "playbooks": list(playbooks), "max_por_ventana": tope,
            "espera_salud_s": espera, "aviso": aviso, "ventana_urgente": urgente, "espera_reinicio_s": reinicio,
            "sistema_plazo_h": sistema_h, "pausa_max_dias": pausa, "maquinas": maquinas, "repos": repos}


def cargar(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return validar(json.load(f))
    except (OSError, ValueError) as e:
        raise ConfigError(f"no se pudo leer la configuración: {type(e).__name__}") from None


def componente(cfg, pieza):
    return cfg["componentes"].get(pieza, cfg["por_defecto"])


# --- Vigilancia continua (0.6.0, CONTRATO §9): `chequeos` y `latido`. Se validan aparte y se suman a lo de arriba. ---
_CLAVES |= {"chequeos", "latido"}
TIPOS_CHEQUEO = ("https", "certificado", "dominio", "comando")
# Si el chequeo no lo dice: cada cuánto corre (un certificado o un dominio no cambian en cinco minutos, y un servidor de
# RDAP limita las consultas), cuánto puede tardar y cuántos días tienen que quedar.
CADA_MIN = {"https": 5, "certificado": 60, "dominio": 1440, "comando": 5}
TOPE_S = {"https": 20, "certificado": 20, "dominio": 30, "comando": 60}
DIAS_MINIMOS = {"certificado": 21, "dominio": 30}
TOLERANCIA_MIN = 10
_DEL_TIPO = {"https": {"url", "estados", "contiene"}, "certificado": {"host", "puerto", "dias_minimos"},
             "dominio": {"url", "dias_minimos"}, "comando": {"comando"}}
_DE_TODOS = {"nombre", "tipo", "cada_min", "tolerancia_min", "tope_s"}
_HOST_CHEQUEO = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?)*$")
# Solo https y sin credenciales: la parte del servidor es un nombre y, si hace falta, un puerto; nunca `usuario@`.
_URL_CHEQUEO = re.compile(r"^https://(?P<host>[a-z0-9][a-z0-9.-]{0,252})(:\d{1,5})?"
                          r"(/[A-Za-z0-9._~!$&'()*+,;=:@%/?-]{0,1900})?$")


def _entero(valor, minimo, maximo):
    return type(valor) is int and minimo <= valor <= maximo


def _url_https(valor):
    m = _URL_CHEQUEO.fullmatch(valor) if isinstance(valor, str) else None
    return m is not None and _HOST_CHEQUEO.fullmatch(m.group("host")) is not None


def _chequeos(lista):
    """Los sensores de `chequear`: cada uno mira una sola cosa y dice bien, mal o desconocido (CONTRATO §9)."""
    if not isinstance(lista, list):
        raise ConfigError("chequeos es una lista")
    vistos, limpios = set(), []
    for ch in lista:
        if not isinstance(ch, dict) or ch.get("tipo") not in TIPOS_CHEQUEO:
            raise ConfigError("chequeos: cada uno con su tipo: https, certificado, dominio o comando")
        nombre, tipo = ch.get("nombre"), ch["tipo"]
        # `sin-medir-` queda reservado: `chequeo-sin-medir-<nombre>` es el incidente de otro chequeo.
        if (not isinstance(nombre, str) or not _NOMBRE.fullmatch(nombre) or nombre in vistos
                or nombre.startswith("sin-medir-")):
            raise ConfigError("chequeos: cada uno con un nombre único, en minúsculas, dígitos y guiones")
        if set(ch) - _DE_TODOS - _DEL_TIPO[tipo]:
            raise ConfigError(f"chequeo {nombre}: claves desconocidas para el tipo {tipo}")
        r = {"nombre": nombre, "tipo": tipo, "cada_min": ch.get("cada_min", CADA_MIN[tipo]),
             "tolerancia_min": ch.get("tolerancia_min", TOLERANCIA_MIN), "tope_s": ch.get("tope_s", TOPE_S[tipo])}
        if (not _entero(r["cada_min"], 1, 10080) or not _entero(r["tolerancia_min"], 0, 10080)
                or not _entero(r["tope_s"], 1, 300)):
            raise ConfigError(f"chequeo {nombre}: cada_min va de 1 a 10080, tolerancia_min de 0 a 10080 y tope_s de 1 "
                              "a 300")
        if tipo in DIAS_MINIMOS:
            r["dias_minimos"] = ch.get("dias_minimos", DIAS_MINIMOS[tipo])
            if not _entero(r["dias_minimos"], 0, 365):
                raise ConfigError(f"chequeo {nombre}: dias_minimos va de 0 a 365")
        if tipo in ("https", "dominio"):
            r["url"] = ch.get("url")
            if not _url_https(r["url"]):
                raise ConfigError(f"chequeo {nombre}: url es https, sin credenciales")
        if tipo == "https":
            r["estados"], r["contiene"] = ch.get("estados", [200]), ch.get("contiene")
            if not (isinstance(r["estados"], list) and r["estados"] and all(_entero(e, 100, 599) for e in r["estados"])):
                raise ConfigError(f"chequeo {nombre}: estados es una lista de códigos http")
            if r["contiene"] is not None and not (isinstance(r["contiene"], str) and 0 < len(r["contiene"]) <= 200
                                                  and r["contiene"].isprintable()):
                raise ConfigError(f"chequeo {nombre}: contiene es un texto de hasta 200 caracteres")
            r["estados"] = list(r["estados"])
        elif tipo == "certificado":
            r["host"], r["puerto"] = ch.get("host"), ch.get("puerto", 443)
            if not isinstance(r["host"], str) or not _HOST_CHEQUEO.fullmatch(r["host"]) or not _entero(r["puerto"], 1, 65535):
                raise ConfigError(f"chequeo {nombre}: host (un nombre, en minúsculas) y puerto válidos")
        elif tipo == "comando":
            r["comando"] = ch.get("comando")
            if not _comando(r["comando"]):
                raise ConfigError(f"chequeo {nombre}: comando es un comando en lista")
            r["comando"] = list(r["comando"])
        vistos.add(nombre)
        limpios.append(r)
    return limpios


# --- 0.6.0, etapa 3: el sello (CONTRATO §10), los equipos que se actualizan por su vía (§11) y los programas que corren
# fuera de los contenedores (§3 y §6). Se validan aparte y se suman a lo de arriba. ---
_CLAVES |= {"sello", "equipos", "programas"}
PROGRAMA = "programa/"              # el nombre de la pieza de un programa: no puede ser el de una imagen (sin registro)
TOPE_EQUIPO_S = 120
_PAQUETE = re.compile(r"^[a-z0-9][a-z0-9.+-]{0,99}$")
_GITHUB = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
_PROGRAMA = {"nombre", "servidor", "version", "fuente", "nivel", "linea", "rama", "soporte_hasta", "playbook", "nota"}


def _sello(crudo):
    """`sello.cada_min`: cada cuánto mira el sello `chequear`. Sin él, solo la corrida y el ejecutor."""
    s = crudo.get("sello")
    if s is None:
        return {"cada_min": None}
    if not isinstance(s, dict) or set(s) - {"cada_min"} or not _entero(s.get("cada_min"), 1, 10080):
        raise ConfigError("sello: {cada_min}, de 1 a 10080")
    return {"cada_min": s["cada_min"]}


def _equipos(lista):
    """Lo que se actualiza por su vía (un hipervisor, un controlador de dominio, un almacenamiento, un gateway): un lector
    de la instancia que solo lee e imprime un JSON de forma fija. El vigía no aplica nada ahí."""
    if not isinstance(lista, list):
        raise ConfigError("equipos es una lista")
    vistos, limpios = set(), []
    for e in lista:
        if (not isinstance(e, dict) or set(e) - {"nombre", "lector", "tope_s"} or not isinstance(e.get("nombre"), str)
                or not _NOMBRE.fullmatch(e["nombre"]) or e["nombre"] in vistos):
            raise ConfigError("equipos: cada uno con un nombre único, en minúsculas, dígitos y guiones, y su lector")
        if not _comando(e.get("lector")) or not _entero(e.get("tope_s", TOPE_EQUIPO_S), 1, 600):
            raise ConfigError(f"equipo {e['nombre']}: lector es un comando en lista y tope_s va de 1 a 600")
        vistos.add(e["nombre"])
        limpios.append({"nombre": e["nombre"], "lector": list(e["lector"]), "tope_s": e.get("tope_s", TOPE_EQUIPO_S)})
    return limpios


def _programas(lista, servidores, componentes):
    """Los programas que corren fuera de los contenedores y de los paquetes del sistema: su servidor, el comando que
    imprime la versión que corre, de dónde sale la nueva y, como un componente, su nivel, línea, rama y tipo de acción.
    Devuelve la lista y el componente de cada uno (bajo `programa/<nombre>`). No heredan `por_defecto`: de fábrica,
    nivel `nunca`."""
    if not isinstance(lista, list):
        raise ConfigError("programas es una lista")
    vistos, limpios, comps = set(), [], {}
    for p in lista:
        if (not isinstance(p, dict) or set(p) - _PROGRAMA or not isinstance(p.get("nombre"), str)
                or not _NOMBRE.fullmatch(p["nombre"]) or p["nombre"] in vistos):
            raise ConfigError("programas: cada uno con un nombre único, en minúsculas, dígitos y guiones")
        nombre = p["nombre"]
        if p.get("servidor") not in servidores or not _comando(p.get("version")):
            raise ConfigError(f"programa {nombre}: servidor conocido y version como comando en lista")
        fuente = p.get("fuente")
        if not (isinstance(fuente, dict) and len(fuente) == 1 and (
                (isinstance(fuente.get("github"), str) and _GITHUB.fullmatch(fuente["github"])
                 and ".." not in fuente["github"])
                or (isinstance(fuente.get("paquete"), str) and _PAQUETE.fullmatch(fuente["paquete"])))):
            raise ConfigError(f"programa {nombre}: fuente es «github» (dueño/repo) o «paquete» (su nombre)")
        comp = _componente(f"programa {nombre}", {k: p[k] for k in _PROGRAMA - {"nombre", "servidor", "version", "fuente"}
                                                  if k in p}, POR_DEFECTO)
        if comp.get("playbook", "programa") != "programa":
            raise ConfigError(f"programa {nombre}: su único tipo de acción es «programa»")
        vistos.add(nombre)
        limpios.append({"nombre": nombre, "servidor": p["servidor"], "version": list(p["version"]),
                        "fuente": dict(fuente)})
        comps[PROGRAMA + nombre] = comp
    if any(k.startswith(PROGRAMA) for k in componentes):
        raise ConfigError("componentes: «programa/…» es el nombre de un programa; se declara en programas")
    return limpios, comps


# --- 0.6.0-dev.4: el límite por tiempo (CONTRATO §6). Cuánto se estima que tarda un intento de cada tipo cuando no hay
# intentos anteriores en ese servidor: por servicio de compose en `imagen`, `datos` y `propia`; entero en `reinicio` y
# `programa`. Estima de más: lo desconocido nunca estima de menos. ---
_CLAVES |= {"duracion_s"}
DURACION_S = {"imagen": 1200, "datos": 1800, "propia": 3600, "reinicio": 1800, "programa": 900}


def _duracion(crudo):
    dadas = crudo.get("duracion_s", {})
    if (not isinstance(dadas, dict) or set(dadas) - set(PLAYBOOKS)
            or not all(_entero(v, 60, 86400) for v in dadas.values())):
        raise ConfigError("duracion_s: por tipo de acción (imagen, datos, propia, reinicio, programa), de 60 a 86400 "
                          "segundos")
    return {**DURACION_S, **dadas}


def validar(crudo):
    cfg = _validar_parches(crudo)
    cfg["duracion_s"] = _duracion(crudo)
    latido = crudo.get("latido")
    if latido is not None and not _comando(latido):
        raise ConfigError("latido es un comando en lista")
    cfg["chequeos"] = _chequeos(crudo.get("chequeos", []))
    cfg["latido"] = list(latido) if latido is not None else None
    cfg["sello"] = _sello(crudo)
    cfg["equipos"] = _equipos(crudo.get("equipos", []))
    nombres = {s["nombre"] for s in cfg["servidores"]}
    cfg["programas"], comps = _programas(crudo.get("programas", []), nombres, cfg["componentes"])
    cfg["componentes"].update(comps)
    return cfg
