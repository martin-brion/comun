"""Ejecutor por contrato: corre un script del KB con la identidad de la persona. La política está en contrato.py.

Dos tools: `script_ensayar` (ensayo o lectura, sin tarjeta) y `script_aplicar` (el efecto, solo tras la tarjeta de OK).
Nace apagado (`scripts_kb.json` → `ejecutor.habilitado: false`) y no se prende en producción sin el aislamiento de
procesos de los scripts en el motor o un OK expreso de quien opera el bot (CONTRATO.md §2). Lo que el script recibe en el
ejecutor aislado (credenciales, dependencias, destinos, entorno) sale de su `bot.json`: lo no declarado no existe.
"""
from . import contrato, motor

FUNCION = "scripts_kb"
SALIDA_MAX = 8000


def _cfg():
    return (motor.config_funcion(FUNCION).get("ejecutor") or {})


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
    if para_aplicar:
        if modo is None:
            raise contrato.ContratoError("Ese script está declarado sin escritura: no hay nada que aplicar.")
        contrato.resumen(repo, script, argv, "" if modo == contrato.SIEMPRE else modo)   # entera, o no corre
    elif modo == contrato.SIEMPRE:
        raise contrato.ContratoError("Ese script escribe siempre: no tiene ensayo. Va directo con tu confirmación.")
    raices = [raiz, motor.carpeta_del_turno(ctx)]
    contrato.confinar_rutas(argv, archivo.parent, raices)
    commits = {r: contrato.commit_de(raiz / r) for r in [repo] + dependencias}
    huella = contrato.huella(ctx.user.login, repo, script, argv, contrato.sha_archivo(archivo),
                             contrato.sha_archivo(archivo_contrato), commits,
                             contrato.archivos_de_argv(archivo.parent, argv, raices))
    return {"repo": repo, "script": script, "argv": argv, "aplicar": modo, "huella": huella,
            "dependencias": dependencias, "declarado": {"credenciales": credenciales, "destinos": declarado["destinos"],
                                                         "entorno": declarado["entorno"] or None}}


async def ensayar(ctx, args):
    p = await _preparar(ctx, args)
    rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], p["argv"], False, p["dependencias"],
                                           **p["declarado"])
    motor.auditar("script_kb", ctx, repo=p["repo"], script=p["script"], rc=rc, aplicar=False)
    return {"rc": rc, "salida": salida[-SALIDA_MAX:], "escribe_con": p["aplicar"],
            "nota": "Fue un ensayo: no escribió nada." if p["aplicar"] else "Solo lectura."}


async def huella(ctx, args):
    return (await _preparar(ctx, args, para_aplicar=True))["huella"]


async def resumen(ctx, args, tecnico):
    p = await _preparar(ctx, args, para_aplicar=True)
    return contrato.resumen(p["repo"], p["script"], p["argv"], "" if p["aplicar"] == contrato.SIEMPRE else p["aplicar"])


async def aplicar(ctx, args):
    p = await _preparar(ctx, args, para_aplicar=True)
    aprobado = motor.consumir_aprobacion(ctx, "script_aplicar", args)
    if not aprobado or aprobado != p["huella"]:
        raise contrato.ContratoError("Falta tu OK a esta corrida exacta, o algo cambió desde la tarjeta (el script, "
                                     "su contrato, el repo o un archivo de los argumentos). Volvé a ensayar y a confirmar.")
    if p["aplicar"] == "--apply":
        # El motor agrega --apply con aplicar=True (y descarta uno que llegue en argv).
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], p["argv"], True, p["dependencias"],
                                               **p["declarado"])
    elif p["aplicar"] == contrato.SIEMPRE:
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], p["argv"], False, p["dependencias"],
                                               **p["declarado"])
    else:
        # --aplicar: el motor no lo reserva y le llega tal cual al script (probado contra el motor, CONTRATO.md §8).
        rc, salida = await motor.correr_script(ctx, p["repo"], p["script"], p["argv"] + ["--aplicar"], False,
                                               p["dependencias"], **p["declarado"])
    motor.auditar("script_kb", ctx, repo=p["repo"], script=p["script"], rc=rc, aplicar=True)
    if rc != 0:
        # Un error de verdad (no un resultado «ok» con aplicado=false): el cierre de una aprobación diferida no dice
        # «Aplicado». El texto público dice que puede haber escrito algo.
        nombre = p["script"].rsplit("/", 1)[-1]
        error = contrato.ContratoError(f"{nombre} no terminó bien (código {rc}): leé la salida antes de repetir; un código 3 "
                                       f"es que escribió y la relectura difiere.\n{salida[-1000:]}")
        error.publico = (f"{nombre} no terminó bien (código {rc}). Puede haber quedado algo escrito: revisalo antes de "
                         "pedirlo de nuevo.")
        raise error
    return {"rc": rc, "salida": salida[-SALIDA_MAX:], "aplicado": True,
            "publico": f"Listo: {p['script'].rsplit('/', 1)[-1]} aplicado."}
