"""Política de las tareas de fondo: un script del KB que el bot corre solo, por reloj. Puro: sin motor ni efectos.

Una tarea se declara en dos lugares, a propósito:

- **En el KB, en vivo** (`<repo>/apps/bot/tareas.json`, lo escribe el área): qué script, con qué argumentos, cada
  cuánto y a qué sala avisa. Rige en la corrida siguiente.
- **En la instancia, aprobada por el owner** (`scripts_kb.json` → `tareas`): qué script puede correr sin
  una persona, **con qué argumentos exactos**, con qué claves, cada cuánto como mínimo, qué rutas puede modificar, a
  qué salas y a qué dominios de mail puede avisar, y cuántos avisos por día como máximo.

Lo que este módulo garantiza, con su prueba negativa:
- una tarea declarada sin aprobación no corre (y se informa al owner);
- el KB no puede cambiar el script ni los argumentos aprobados ni bajar del intervalo mínimo, y avisa solo en una sala
  de flujo activa que el owner aprobó en `salas`: la de su mismo repo o, si el repo es del baseline (lo lee todo el que
  usa el bot), cualquiera de esas (dev.5). Un aviso nunca llega a quien no lee el repo de la tarea;
- una corrida que toca su propio código o algo fuera de las rutas aprobadas no publica nada (descartar el commit es
  del motor, que no lo sube: acá se decide, no se revierte). Desde el motor 0.6.36 la tarea ve sus repos de solo
  lectura y `cambios` llega siempre vacío: `puede_escribir` se sigue validando, por compatibilidad, pero ya no tiene
  efecto;
- un aviso sale una sola vez por clave, solo a la sala aprobada o a un mail de un dominio aprobado, con tope diario;
- ni la declaración ni la aprobación llevan un flag reservado (`contrato.RESERVADOS_BASE`, ni abreviado, ni con `=` o
  «_», ni una opción corta que pueda ser su alias, ni `--` o `@archivo`; las mismas formas que rehúsa el motor): el destino (prueba o producción) y el archivo de resultado los pone la
  instancia, y una tarea no tiene un modo «aplicar» aparte del alcance aprobado.

El negocio (qué se avisa, con qué texto) está en el script. Acá no hay ningún nombre de negocio.
"""
from fnmatch import fnmatchcase
import re
import unicodedata

from . import contrato

ID = re.compile(r"[a-z0-9][a-z0-9_]{0,63}")
REPO = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
SALA = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}")
CADA_MIN_PISO = 5
CLAVE_MAX, TEXTO_MAX, AVISOS_MAX = 200, 4000, 200
AVISOS_DIA_DEFECTO = 20
DOMINIO = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
_MENCION = re.compile(r"@(room|everyone|here|channel|todos|all)\b", re.I)


class TareaError(ValueError):
    pass


def _sin_reservados(clave, args, donde):
    """TareaError si `args` lleva un flag reservado o una opción corta. El motivo es para el owner: dice qué sacar y de dónde."""
    for arg in args:
        if arg == "--" or arg.startswith("@"):
            raise TareaError(f"{clave}: los argumentos de {donde} llevan «{arg[:40]}»: ni el separador «--» ni un "
                             f"«@archivo» esconden argumentos de la aprobación. Sacalo de {donde}: no corre.")
        nombre = arg.split("=", 1)[0].lower()
        if nombre.startswith("--") and any(contrato._prefijo_de_reservado(n, contrato.RESERVADOS_BASE)
                                           for n in (nombre, nombre.replace("_", "-"))):
            raise TareaError(f"{clave}: los argumentos de {donde} llevan «{arg[:40]}», un flag reservado. El destino "
                             "(prueba o producción) lo da la instancia y el archivo de resultado lo pone el bot; una tarea "
                             f"escribe solo dentro de lo aprobado, sin flag de aplicar. Sacalo de {donde}: no corre.")
        if nombre.startswith("-") and not nombre.startswith("--") and nombre != "-" and not contrato.NUMERO.fullmatch(nombre):
            raise TareaError(f"{clave}: los argumentos de {donde} llevan «{arg[:40]}», una opción corta, que puede ser el "
                             f"alias de un flag reservado. Usá la forma larga en {donde}: no corre.")


def _declaracion(repo, nombre, d):
    if not ID.fullmatch(nombre) or not isinstance(d, dict):
        raise TareaError(f"{repo}/{nombre}: declaración inválida.")
    script, args, cada = d.get("script"), d.get("args", []), d.get("cada_min")
    if (not isinstance(script, str) or not script.startswith("apps/") or not script.endswith(".py")
            or any(x in ("", ".", "..") for x in script.split("/"))):
        raise TareaError(f"{repo}/{nombre}: el script es una ruta bajo apps/ del mismo repo.")
    if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
        raise TareaError(f"{repo}/{nombre}: args es una lista de textos.")
    if type(cada) is not int or cada < 1:
        raise TareaError(f"{repo}/{nombre}: cada_min es un entero de minutos.")
    aviso = d.get("aviso") or {}
    if not isinstance(aviso, dict) or set(aviso) - {"sala"} or (aviso.get("sala") and not SALA.fullmatch(str(aviso["sala"]))):
        raise TareaError(f"{repo}/{nombre}: aviso lleva solo una sala.")
    return {"script": script, "args": list(args), "cada_min": cada, "sala": aviso.get("sala") or "",
            "activa": d.get("activa") is True}


def _aprobacion(clave, a):
    if not isinstance(a, dict) or not isinstance(a.get("script"), list) or len(a["script"]) != 2:
        raise TareaError(f"{clave}: la aprobación fija el script como [repo, ruta].")
    repo, ruta = a["script"]
    if (not REPO.fullmatch(str(repo)) or ".." in str(repo) or not str(ruta).startswith("apps/")
            or any(x in ("", ".", "..") for x in str(ruta).split("/"))):
        raise TareaError(f"{clave}: script aprobado inválido.")
    minimo = a.get("cada_min_minimo", CADA_MIN_PISO)
    if type(minimo) is not int or minimo < CADA_MIN_PISO:
        raise TareaError(f"{clave}: cada_min_minimo es un entero de {CADA_MIN_PISO} o más.")
    listas = {}
    for campo in ("args", "credenciales", "dependencias", "puede_escribir", "salas", "aviso_dominios"):
        valor = a.get(campo, [])
        if not isinstance(valor, list) or any(not isinstance(x, str) or not x for x in valor):
            raise TareaError(f"{clave}: {campo} es una lista de textos.")
        listas[campo] = list(valor)
    _sin_reservados(clave, listas["args"], "la aprobación (scripts_kb.json)")
    # Lo que la tarea ve en el ejecutor aislado, además de sus credenciales y dependencias: sus destinos de red y las
    # variables que apuntan a la carpeta de la corrida. Lo no aprobado no existe.
    try:
        listas["destinos"] = contrato.validar_destinos(a.get("destinos", []), f"{clave}: la aprobación")
        listas["entorno"] = contrato.validar_entorno(a.get("entorno", {}), f"{clave}: la aprobación")
    except contrato.ContratoError as exc:
        raise TareaError(str(exc)) from None
    if any(p.startswith(("apps/", "/", ".")) or ".." in p.split("/") for p in listas["puede_escribir"]):
        raise TareaError(f"{clave}: una tarea no escribe bajo apps/ ni fuera del repo.")
    if any(not DOMINIO.fullmatch(d) or "." not in d for d in listas["aviso_dominios"]):
        raise TareaError(f"{clave}: aviso_dominios lleva dominios de mail en minúscula.")
    tope = a.get("avisos_dia_max", AVISOS_DIA_DEFECTO)
    if type(tope) is not int or not 1 <= tope <= AVISOS_MAX:
        raise TareaError(f"{clave}: avisos_dia_max es un entero de 1 a {AVISOS_MAX}.")
    return {"repo": repo, "script": ruta, "cada_min_minimo": minimo, "avisos_dia_max": tope,
            "identidad": "bot", **listas}


def planificar(declaradas, aprobadas, salas_de_flujo=None, baseline=None):
    """Cruza lo que piden los repos con lo que aprobó el owner.

    declaradas: {repo: {nombre: declaración} | None} leído de cada `apps/bot/tareas.json` (None: ilegible; un repo que
                falta no está en la vista del bot).
    aprobadas:  {"<repo>/<nombre>": aprobación} de la configuración de la instancia.
    salas_de_flujo: {nombre_sala: repo_de_su_carpeta} de las salas de flujo activas.
    baseline:   los repos del baseline, los que lee todo el que usa el bot (dev.5). La sala del aviso tiene que estar en
                `salas` de la aprobación y ser una sala de flujo activa. Si el repo de la tarea es del baseline, vale
                cualquiera de esas: quien está en la sala ya lee el repo. Si no, solo una sala de su misma carpeta, la regla de
                siempre. None: ningún repo cuenta como del baseline.
    Devuelve (corren, rechazadas): `corren` es la lista de tareas listas; `rechazadas`, [(clave, motivo)] para el owner.
    """
    corren, rechazadas = [], []
    salas_de_flujo = salas_de_flujo or {}
    del_baseline = {str(r).casefold() for r in baseline or ()}
    for clave in sorted(aprobadas or {}):
        if clave.split("/", 1)[0] not in (declaradas or {}):
            rechazadas.append((clave, "aprobada, pero su repo no está en la vista del bot (baseline) o no es un repo "
                                      "conocido: no corre"))
    for repo in sorted(declaradas or {}):
        tareas_repo = declaradas[repo]
        if not REPO.fullmatch(str(repo)) or ".." in str(repo) or not isinstance(tareas_repo, dict):
            rechazadas.append((str(repo), "declaración ilegible"))
            continue
        for nombre in sorted(tareas_repo):
            clave = f"{repo}/{nombre}"
            try:
                d = _declaracion(repo, nombre, tareas_repo[nombre])
                if not d["activa"]:
                    continue
                _sin_reservados(clave, d["args"], "apps/bot/tareas.json")
                if clave not in (aprobadas or {}):
                    rechazadas.append((clave, "declarada en el KB sin aprobación del owner: no corre"))
                    continue
                a = _aprobacion(clave, aprobadas[clave])
                if a["repo"] != repo or a["script"] != d["script"]:
                    rechazadas.append((clave, "el KB pide otro script que el aprobado: no corre"))
                    continue
                if a["args"] != d["args"]:
                    rechazadas.append((clave, "el KB pide otros argumentos que los aprobados: no corre"))
                    continue
                sala = d["sala"]
                if sala and sala not in a["salas"]:
                    rechazadas.append((clave, f"la sala «{sala}» no está entre las salas aprobadas para la tarea: no corre"))
                    continue
                if sala and sala not in salas_de_flujo:
                    rechazadas.append((clave, f"la sala «{sala}» no es una sala de flujo activa: no corre"))
                    continue
                if sala and salas_de_flujo[sala] != repo and repo.casefold() not in del_baseline:
                    # el aviso nunca llega a quien no lee el repo de la tarea: fuera del baseline, solo su misma carpeta
                    rechazadas.append((clave, f"la sala «{sala}» no es una sala de {repo}, y {repo} no es del baseline: "
                                              "no corre"))
                    continue
            except TareaError as exc:
                rechazadas.append((clave, str(exc)))
                continue
            corren.append({"clave": clave, "repo": repo, "script": d["script"], "args": d["args"], "sala": sala,
                           "cada_min": max(d["cada_min"], a["cada_min_minimo"]), **{k: a[k] for k in (
                               "credenciales", "dependencias", "destinos", "entorno", "puede_escribir", "aviso_dominios",
                               "avisos_dia_max", "identidad")}})
    return corren, rechazadas


def aviso_de_rechazo(clave, motivo):
    """El aviso operativo lleva el motivo del plan. Las declaraciones inválidas pueden contener texto libre o valores
    de argumentos y solo aportan una categoría fija."""
    repo, _, nombre = clave.partition("/")
    if not REPO.fullmatch(repo) or ".." in repo or (nombre and not ID.fullmatch(nombre)):
        return "Una declaración de tareas tiene un nombre inválido. Revisá el archivo de tareas del repositorio."
    if motivo.startswith(clave + ":"):
        if "un flag reservado" in motivo:
            motivo = "usa un argumento reservado. El destino lo da la instancia: no corre"
        else:
            motivo = "la declaración o la aprobación de la tarea es inválida: no corre"
    return f"Tarea {clave}: {motivo}."


def vencidas(corren, ultima_corrida, ahora):
    """Las tareas a las que les toca: `ultima_corrida` es {clave: epoch}. Una nunca corrida, vence."""
    return [t for t in corren if ahora - ultima_corrida.get(t["clave"], 0) >= t["cada_min"] * 60]


def _calza(ruta, patron):
    """Glob por tramos: `*` no cruza una barra. `kb/datos/*.md` no alcanza a `kb/datos/sub/x.md`."""
    r, p = ruta.split("/"), patron.split("/")
    return len(r) == len(p) and all(fnmatchcase(a, b) for a, b in zip(r, p))


def escrituras_permitidas(cambios, puede_escribir):
    """True solo si TODO lo que la corrida modificó cae en las rutas aprobadas y nada bajo apps/.

    `cambios` son rutas sueltas relativas al repo (no líneas de `git status`: un renombre «a -> b» se rehúsa). Si da
    False no se publica nada de esa corrida; que el commit no suba es responsabilidad de quien corre (el motor).
    `None` es «corrió, pero no se pudo verificar qué cambió» (bot.servicio, 0.6.36): False, como cualquier forma que no
    sea una lista."""
    if not isinstance(cambios, (list, tuple)):
        return False
    for ruta in cambios:
        # Rutas POSIX tal como las ve el motor: una barra invertida es parte de un nombre, no un separador. Se rechaza
        # (nunca se convierte en «/»), y se cotejan los tramos exactos.
        if (not isinstance(ruta, str) or not ruta or " -> " in ruta or "\\" in ruta
                or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in ruta)):
            return False
        r = ruta
        partes = r.split("/")
        if r.startswith("/") or ".." in partes or "" in partes or partes[0].lower() in ("apps", ".git"):
            return False
        if not any(_calza(r, patron) for patron in puede_escribir):
            return False
    return True


def texto_seguro(texto):
    """El aviso sale como texto plano: sin menciones a toda la sala ni caracteres invisibles."""
    limpio = "".join(c for c in texto if unicodedata.category(c) not in ("Cf", "Cs", "Co", "Zl", "Zp")
                     and (unicodedata.category(c) != "Cc" or c == "\n"))
    return _MENCION.sub(lambda m: "@ " + m.group(1), limpio).strip()


def publicables(resultado, tarea, ya_publicadas):
    """Avisos del archivo `--resultado-bot` que corresponde publicar: [(clave_unica, destino, texto)].

    destino es ('sala', nombre) o ('persona', mail). Lo que no cumple se descarta, nunca se «arregla».
    """
    if not isinstance(resultado, dict) or set(resultado) - {"avisos", "commit"}:
        raise TareaError("El resultado de la tarea no tiene la forma esperada.")
    avisos = resultado.get("avisos", [])
    if not isinstance(avisos, list) or len(avisos) > AVISOS_MAX:
        raise TareaError("El resultado de la tarea trae demasiados avisos o no es una lista.")
    salen = []
    for aviso in avisos:
        if not isinstance(aviso, dict) or set(aviso) - {"clave", "texto", "para"}:
            continue
        clave, texto, para = aviso.get("clave"), aviso.get("texto"), aviso.get("para") or {}
        if (not isinstance(clave, str) or not clave or len(clave) > CLAVE_MAX or not isinstance(texto, str)
                or not texto.strip() or len(texto) > TEXTO_MAX or not isinstance(para, dict)):
            continue
        unica = f"{tarea['clave']}|{clave}"
        if unica in ya_publicadas or any(unica == s[0] for s in salen):
            continue
        texto = texto_seguro(texto)
        if not texto:
            continue
        persona = para.get("persona")
        if set(para) == {"persona"}:
            # Solo a un mail de un dominio aprobado; que esa persona tenga sala en el bot lo resuelve quien publica.
            if (isinstance(persona, str) and MAIL.fullmatch(persona)
                    and persona.lower().rsplit("@", 1)[1] in tarea["aviso_dominios"]):
                salen.append((unica, ("persona", persona.lower()), texto))
        elif (not para or set(para) == {"sala"}) and tarea["sala"] and para.get("sala", tarea["sala"]) == tarea["sala"]:
            salen.append((unica, ("sala", tarea["sala"]), texto))
    return salen


def mensaje_commit(resultado):
    mensaje = resultado.get("commit") if isinstance(resultado, dict) else ""
    return mensaje.strip().splitlines()[0][:200] if isinstance(mensaje, str) and mensaje.strip() else ""
