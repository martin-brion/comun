"""Ejecutor por contrato: corre un script del KB con la identidad de la persona. La política está en contrato.py.

Dos tools: `script_ensayar` (ensayo o lectura, sin tarjeta) y `script_aplicar` (el efecto, solo tras la tarjeta de OK).
Nace apagado (`scripts_kb.json` → `ejecutor.habilitado: false`) y no se prende en producción sin el aislamiento de
procesos de los scripts en el motor o un OK expreso de quien opera el bot (CONTRATO.md §2). Lo que el script recibe en el
ejecutor aislado (credenciales, dependencias, destinos, entorno) sale de su `bot.json`: lo no declarado no existe.

0.1.0-dev.4: el ensayo de una corrida queda guardado (ensayos.py); la tarjeta de `script_aplicar` con los mismos argumentos
muestra primero lo que mostró el ensayo, y la aplicación lleva la huella que imprimió (`--huella`, que el modelo no escribe).
"""
from . import contrato, ensayos, motor

FUNCION = "scripts_kb"
SALIDA_MAX = 8000
PARA_APLICAR = ("Para escribir: script_aplicar con estos MISMOS repo, script y args (el verbo primero, si el script lo "
                "tiene). El flag de aplicar y la huella del ensayo los pone la herramienta: no los escribas.")
SIN_VERBO = ("El script no reconoció un argumento como subcomando («invalid choice»): el verbo va primero en args (p. ej. "
             "[\"preparar\", \"--propuesta\", …]).")


def _cfg():
    return (motor.config_funcion(FUNCION).get("ejecutor") or {})


def medir(raiz, repos, archivo, argv, raices):
    """Lo que ata un ensayo, medido ahora: el contenido del script, el commit de su repo y de sus dependencias (`repos`) y el
    contenido de cada archivo que nombra un argumento."""
    return {"sha": contrato.sha_archivo(archivo), "commits": {r: contrato.commit_de(raiz / r) for r in repos},
            "archivos": contrato.archivos_de_argv(archivo.parent, argv, raices)}


def _clave(ctx, p, archivos):
    m = p["medida"]
    return ensayos.clave(ctx.user.login, p["repo"], p["script"], p["argv"], m["sha"], m["commits"], p["recibe"], archivos)


async def _preparar(ctx, args, *, para_aplicar=False):
    """Valida todo lo que no depende de correr, sobre el clon ya sincronizado (el mismo código que el motor va a correr).
    Devuelve lo necesario para correr y para la huella."""
    cfg = _cfg()
    if cfg.get("habilitado") is not True:
        raise contrato.ContratoError("Correr scripts del KB por contrato no está habilitado en este bot. "
                                     "Usá la operación del catálogo si existe, o corrélo desde la PC.")
    if not motor.sesion_nominal(ctx):
        raise contrato.ContratoError("Esto se pide en tu chat privado, con la sesión abierta.")
    if not isinstance(args, dict) or set(args) - {"repo", "script", "args"}:
        raise contrato.ContratoError("Indicá repo, script y args (lista).")
    permitidos = set(motor.repos_de(ctx))
    if cfg.get("repos"):
        permitidos &= set(cfg["repos"])
    repo, script = contrato.validar_ref(args.get("repo"), args.get("script"), permitidos)
    dependencias = [r for r in (cfg.get("dependencias") or []) if r != repo and contrato.repo_valido(r)]
    # Primero al día, después se valida: el motor sincroniza antes de correr, y validar un clon viejo dejaría correr una
    # versión nueva (otro contrato, otro código) con lo aprobado para la vieja. Queda la ventana entre esta sincronización
    # y la del motor (pedido al motor: commit fijado).
    await motor.sincronizar(ctx, repo)
    raiz = motor.raiz_clon(ctx)
    archivo = contrato.resolver(raiz, repo, script)
    archivo_contrato = contrato.contrato_de(archivo)
    texto = archivo_contrato.read_text(encoding="utf-8", errors="replace") if archivo_contrato else ""
    declarado = contrato.leer_contrato(texto, archivo.name)
    credenciales = contrato.validar_credenciales(declarado["credenciales"], f"El bot.json de {archivo.name}")
    dependencias = list(dict.fromkeys(dependencias + [r for r in declarado["dependencias"] if r != repo]))
    for r in dependencias:
        await motor.sincronizar(ctx, r)
    argv = contrato.validar_argv(args.get("args"), list(cfg.get("reservados") or ()) + declarado["reservados"])
    modo = declarado["aplicar"]
    turno = motor.carpeta_del_turno(ctx)
    raices = [raiz, turno]
    contrato.confinar_rutas(argv, archivo.parent, raices)
    recibe = {"credenciales": credenciales, "destinos": declarado["destinos"], "entorno": declarado["entorno"] or None}
    medida = medir(raiz, [repo] + dependencias, archivo, argv, raices)
    p = {"repo": repo, "script": script, "argv": argv, "aplicar": modo, "turno": turno, "raiz": raiz, "archivo": archivo,
         "raices": raices, "dependencias": dependencias, "declarado": recibe, "medida": medida,
         "recibe": ensayos.efectivo(recibe["credenciales"], recibe["destinos"], recibe["entorno"],
                                    contrato.CREDENCIALES_DE_PERSONA)}
    p["clave"] = _clave(ctx, p, medida["archivos"])
    ensayo = None
    extra = []
    if para_aplicar:
        if modo is None:
            raise contrato.ContratoError("Ese script está declarado sin escritura: no hay nada que aplicar.")
        ensayo = ensayos.buscar(ctx.user.login, p["clave"]) if modo != contrato.SIEMPRE else None
        if ensayo and ensayo["huella"]:
            extra = ["--huella", ensayo["huella"]]       # la del ensayo de ESTA corrida: el modelo no la escribe
        contrato.resumen(repo, script, argv + extra, "" if modo == contrato.SIEMPRE else modo)   # entera, o no corre
    elif modo == contrato.SIEMPRE:
        raise contrato.ContratoError("Ese script escribe siempre: no tiene ensayo. Va directo con tu confirmación.")
    # La huella ata también QUÉ ensayo mostró la tarjeta (o que no mostró ninguno): si se pierde, la aprobada no aplica.
    marca = ["#ensayo=" + ensayos.identidad(ensayo)] if para_aplicar else []
    p["huella"] = contrato.huella(ctx.user.login, repo, script, argv + extra + marca, medida["sha"],
                                  contrato.sha_archivo(archivo_contrato), medida["commits"], medida["archivos"])
    p["extra"], p["ensayo"] = extra, ensayo
    return p


def _con_pista(rc, salida):
    return (SIN_VERBO + "\n\n" + salida) if rc == 2 and "invalid choice" in (salida or "") else salida


async def ensayar(ctx, args):
    p = await _preparar(ctx, args)
    rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], p["argv"], False, p["dependencias"],
                                           **p["declarado"])
    motor.auditar("script_kb", ctx, repo=p["repo"], script=p["script"], rc=rc, aplicar=False)
    nota = "Solo lectura."
    if p["aplicar"]:
        nota = "Fue un ensayo: no escribió nada. " + PARA_APLICAR
        # Los archivos que ya estaban, medidos ANTES (con eso corrió) y tienen que seguir iguales; los que creó, como quedaron.
        ok, archivos = ensayos.estable(p["medida"], medir(p["raiz"], [p["repo"]] + p["dependencias"], p["archivo"],
                                                           p["argv"], p["raices"]))
        if ok:
            ensayos.guardar(ctx.user.login, _clave(ctx, p, archivos), salida, rc)
        else:
            nota = f"Fue un ensayo: no escribió nada, pero no quedó como ensayo de esta corrida: {archivos}. Ensayá de nuevo."
    return {"rc": rc, "salida": _con_pista(rc, salida)[-SALIDA_MAX:], "escribe_con": p["aplicar"], "nota": nota}


async def huella(ctx, args):
    return (await _preparar(ctx, args, para_aplicar=True))["huella"]


async def resumen(ctx, args, tecnico):
    p = await _preparar(ctx, args, para_aplicar=True)
    try:
        tarjeta = contrato.resumen(p["repo"], p["script"], p["argv"] + p["extra"],
                                   "" if p["aplicar"] == contrato.SIEMPRE else p["aplicar"], ensayo=p["ensayo"],
                                   turno=p["turno"])
    except contrato.TarjetaLarga as exc:
        raise motor.tarjeta_no_entra(str(exc)) from None
    if p["ensayo"] is not None:
        ensayos.fijar(ctx.user.login, p["clave"])       # llegó a una tarjeta: no vence mientras ella espera
    return tarjeta


async def aplicar(ctx, args):
    p = await _preparar(ctx, args, para_aplicar=True)
    aprobado = motor.consumir_aprobacion(ctx, "script_aplicar", args)
    if not aprobado or aprobado != p["huella"]:
        raise contrato.ContratoError("Falta tu OK a esta corrida exacta, o algo cambió desde la tarjeta (el script, "
                                     "su contrato, el repo o un archivo de los argumentos). Volvé a ensayar y a confirmar.")
    ensayos.gastar(ctx.user.login, p["clave"])      # se gasta salga como salga: repetir pide ensayar de nuevo
    argv = p["argv"] + p["extra"]
    if p["aplicar"] == "--apply":
        # El motor agrega --apply con aplicar=True (y descarta uno que llegue en argv).
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], argv, True, p["dependencias"],
                                               **p["declarado"])
    elif p["aplicar"] == contrato.SIEMPRE:
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], argv, False, p["dependencias"],
                                               **p["declarado"])
    else:
        # --aplicar: el motor no lo reserva y le llega tal cual al script (probado contra el motor, CONTRATO.md §8).
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], argv + ["--aplicar"], False,
                                               p["dependencias"], **p["declarado"])
    motor.auditar("script_kb", ctx, repo=p["repo"], script=p["script"], rc=rc, aplicar=True)
    if rc != 0:
        # Un error de verdad (no un resultado «ok» con aplicado=false): el cierre de una aprobación diferida no dice
        # «Aplicado». El texto público dice que puede haber escrito algo.
        nombre = p["script"].rsplit("/", 1)[-1]
        error = contrato.ContratoError(f"{nombre} no terminó bien (código {rc}): leé la salida antes de repetir; un código 3 "
                                       f"es que escribió y la relectura difiere.\n{_con_pista(rc, salida)[-1000:]}")
        error.publico = (f"{nombre} no terminó bien (código {rc}). Puede haber quedado algo escrito: revisalo antes de "
                         "pedirlo de nuevo.")
        raise error
    return {"rc": rc, "salida": salida[-SALIDA_MAX:], "aplicado": True,
            "publico": f"Listo: {p['script'].rsplit('/', 1)[-1]} aplicado."}
