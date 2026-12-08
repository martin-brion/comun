"""El sello (CONTRATO §10): lo que cambia sin que lo cambie el vigía.

Con `sello` prendido en un componente (o en `por_defecto`, para todos), el vigía guarda la huella con que corre cada
servicio de esa pieza (el ID de su imagen); con `sellado` en un repositorio de `repos`, su commit local. Si cambia sin una
aplicación del vigía, abre `deriva-<servidor>-<servicio>` (o `deriva-repo-<nombre>`). Se cierra si vuelve a lo sellado o
cuando una persona lo acepta (`python -m vigia sellar`): así entra un despliegue legítimo. Una aplicación o una vuelta atrás
del vigía, ya verificadas, lo actualizan solas. Lo que aparece por primera vez se sella y deja una noticia.

Solo lee: la foto de cada servidor y el comando de lectura de cada repositorio. Lo que no se pudo medir no abre ni cierra
nada, y mientras el ejecutor tiene algo abierto en un servidor, el sello de ese servidor no se mira.
"""
import hashlib

from . import analisis, config as _config, estado, repos

REPO = "repo:"


def clave(contenedor):
    """Cómo se nombra un servicio: `proyecto/servicio` en compose; si no, el nombre del contenedor."""
    if contenedor["proyecto"] and contenedor["servicio"]:
        return f"{contenedor['proyecto']}/{contenedor['servicio']}"
    return contenedor["nombre"]


def incidente(servidor, clave_):
    if clave_.startswith(REPO):
        return "deriva-repo-" + clave_[len(REPO):]
    return f"deriva-{servidor}-{clave_}"


def _activo(cfg, pieza):
    return bool(_config.componente(cfg, pieza).get("sello"))


def _de_servicios(cfg):
    """¿Algún componente sella sus servicios? Sin ninguno no hace falta medir nada."""
    return bool(cfg["por_defecto"].get("sello")) or any(c.get("sello") for c in cfg["componentes"].values())


def servicios(cfg, foto):
    """{clave: (huella, [piezas])} de lo que corre. La huella son los IDs de imagen de sus contenedores en marcha: uno
    detenido (o que se detuvo entre la lista y la inspección) no cuenta. Lo que no corre no se sella ni cierra una
    deriva, y un servicio sin ninguno en marcha no se compara: queda como estaba."""
    por = {}
    for c in foto["contenedores"] or []:
        k = clave(c)
        if not k or c["estado"] != "running":
            continue
        huellas, piezas = por.setdefault(k, (set(), set()))
        huellas.add(c["imagen_id"])
        piezas.add(analisis.pieza_de(cfg, foto, c))
    return {k: (" ".join(sorted(h)), sorted(p)) for k, (h, p) in por.items()}


def _corta(huella):
    return ", ".join(h[7:19] if h.startswith("sha256:") else h[:12] for h in huella.split()) or "nada"


def _noticia(db, servidor, que, claves, texto, ahora):
    marca = hashlib.sha256("|".join(claves).encode()).hexdigest()[:8]
    estado.noticia(db, f"{que}-{servidor or 'repos'}-{ahora}-{marca}", "sello", texto, ahora)


def _olvidar(cfg, db, ahora):
    """Lo que la configuración ya no sella (lo decidió una persona): se olvida y su deriva se cierra. También lo de un
    servidor o un repositorio que ya no se declara."""
    servidores = {s["nombre"] for s in cfg["servidores"]}
    sellados = {REPO + r["nombre"] for r in cfg["repos"] if r["sellado"]}
    de_servicios = _de_servicios(cfg)
    for f in estado.todos_los_sellos(db):
        if f["clave"].startswith(REPO):
            fuera = f["servidor"] != "" or f["clave"] not in sellados
        else:
            fuera = f["servidor"] not in servidores or not de_servicios
        if fuera:
            estado.olvidar_sello(db, f["servidor"], f["clave"])
            estado.cerrar_incidente(db, incidente(f["servidor"], f["clave"]), ahora)


def revisar_servidor(cfg, db, servidor, foto, ahora, antes):
    """Compara lo que corre en un servidor con lo sellado. Lo que no corre no se compara: no se sabe qué correría.

    `antes` es el movimiento del ejecutor en ese servidor (`estado.movimiento`) medido antes de sacar la foto. La
    validación de que no cambió (y de que no tiene nada abierto) y la decisión sobre el sello son una sola transacción:
    el ejecutor deja su intención antes de cambiar algo, así que o se movió antes (y no se decide nada: queda para la
    mirada siguiente) o se mueve después, sobre lo ya decidido. Devuelve si se miró."""
    if foto["contenedores"] is None:
        return False
    actuales = servicios(cfg, foto)
    with estado.atomica(db):
        if any(antes[2:]) or estado.movimiento(db, servidor) != antes:
            return False
        _decidir(cfg, db, servidor, actuales, ahora)
    return True


def _decidir(cfg, db, servidor, actuales, ahora):
    guardados = estado.sellos(db, servidor)
    nuevos, retomados = [], []
    for k in sorted(set(actuales) | set(guardados)):
        act, g = actuales.get(k), guardados.get(k)
        piezas = (act[1] if act else []) + ([g["pieza"]] if g and g["pieza"] else [])
        if not any(_activo(cfg, p) for p in piezas):
            if g is not None:
                # Ni lo que corre ni lo sellado tienen sello en la configuración: una persona lo apagó.
                estado.olvidar_sello(db, servidor, k)
                estado.cerrar_incidente(db, incidente(servidor, k), ahora)
            continue
        if act is None:
            continue
        huella, piezas_act = act
        pieza = next((p for p in piezas_act if _activo(cfg, p)), piezas_act[0])
        if g is None:
            if estado.sellar(db, servidor, k, huella, pieza, ahora, solo_si_nuevo=True):
                nuevos.append(k)
        elif g["suspendido"]:
            # El vigía lo dejó escalado: una persona lo resuelve y lo que deja corriendo queda sellado.
            if estado.abierto(db, g["suspendido"]):
                continue
            estado.sellar(db, servidor, k, huella, pieza, ahora)
            estado.cerrar_incidente(db, incidente(servidor, k), ahora)
            retomados.append((k, g["suspendido"]))
        elif g["huella"] == huella:
            estado.cerrar_incidente(db, incidente(servidor, k), ahora)
        else:
            id_ = incidente(servidor, k)
            estado.incidente(db, id_, "deriva",
                             f"En {servidor}, {k} corre otra cosa que lo sellado, y no la cambió el vigía: sellado "
                             f"{_corta(g['huella'])}, corre {_corta(huella)} ({pieza}). Si es un despliegue legítimo: "
                             f"`python -m vigia sellar --config <configuración> {servidor} {k}`. Si no, revisarlo: "
                             "hasta entonces el vigía no aplica nada sobre ese servicio.", ahora)
    if nuevos:
        _noticia(db, servidor, "sellado", nuevos,
                 f"En {servidor} se sellaron {len(nuevos)} servicios que el vigía ve por primera vez: "
                 f"{', '.join(nuevos[:20])}{' y más' if len(nuevos) > 20 else ''}. Si cambian sin una aplicación del "
                 "vigía, se abre una deriva.", ahora)
    if retomados:
        _noticia(db, servidor, "resellado", [k for k, _ in retomados],
                 f"En {servidor}, tras resolverse {', '.join(sorted({i for _, i in retomados}))}, quedó sellado lo que "
                 f"corre en {', '.join(k for k, _ in retomados)}.", ahora)


def revisar_repos(cfg, db, locales, ahora):
    """Compara el commit local de cada repositorio con `sellado` con el sellado. `locales`: {nombre: commit o None}."""
    guardados = estado.sellos(db, "")
    nuevos = []
    for r in cfg["repos"]:
        if not r["sellado"]:
            continue
        k, commit = REPO + r["nombre"], locales.get(r["nombre"])
        if commit is None:
            continue
        g = guardados.get(k)
        if g is None:
            if estado.sellar(db, "", k, commit, "", ahora, solo_si_nuevo=True):
                nuevos.append(r["nombre"])
        elif g["huella"] == commit:
            estado.cerrar_incidente(db, incidente("", k), ahora)
        else:
            estado.incidente(db, incidente("", k), "deriva",
                             f"El repositorio {r['nombre']} (en {r['servidor']}) está en otro commit que el sellado, y "
                             f"no lo cambió el vigía: sellado {g['huella'][:12]}, está en {commit[:12]}. Si es un "
                             f"despliegue legítimo: `python -m vigia sellar --config <configuración> {r['servidor']} "
                             f"{r['nombre']}`. Si no, revisarlo.", ahora)
    if nuevos:
        _noticia(db, "", "sellado", nuevos, f"Se sellaron {len(nuevos)} repositorios que el vigía ve por primera vez: "
                 f"{', '.join(nuevos)}. Si cambian de commit sin que nadie lo acepte, se abre una deriva.", ahora)


def revisar_todo(cfg, db, tomar, leer_local, ahora):
    """Una mirada al sello de todos los servidores y repositorios: la del ejecutor y la de `chequear`. Un servidor donde
    el ejecutor tiene algo abierto, o donde se movió mientras se lo medía, queda para la próxima."""
    _olvidar(cfg, db, ahora)
    if _de_servicios(cfg):
        for s in cfg["servidores"]:
            antes = estado.movimiento(db, s["nombre"])
            if any(antes[2:]):
                continue
            t = tomar(s, ahora, cfg["foto_vigencia_s"])
            if t["estado"] != "ok":
                continue
            revisar_servidor(cfg, db, s["nombre"], t["foto"], ahora, antes)
    if any(r["sellado"] for r in cfg["repos"]):
        revisar_repos(cfg, db, {r["nombre"]: repos.local(r["local"], leer_local) for r in cfg["repos"] if r["sellado"]},
                      ahora)


def hay_que_mirar(cfg, db):
    return _de_servicios(cfg) or any(r["sellado"] for r in cfg["repos"]) or bool(estado.todos_los_sellos(db))


def resellar(cfg, db, servidor, pieza, vistos, ahora):
    """Tras una aplicación o una vuelta atrás del vigía, ya verificadas: lo que corre en esos servicios (`vistos`:
    {(proyecto, servicio): IDs de imagen medidos al comprobarlo}) queda sellado y su deriva se cierra."""
    if not _activo(cfg, pieza):
        return
    for (proyecto, servicio), ids in sorted(vistos.items()):
        k = f"{proyecto}/{servicio}"
        estado.sellar(db, servidor, k, " ".join(sorted(ids)), pieza, ahora)
        estado.cerrar_incidente(db, incidente(servidor, k), ahora)


def sellar(cfg, servidor, cual, ahora, tomar, leer_local=repos._correr):
    """Una persona acepta lo que corre (o el commit de un repositorio) como lo sellado: es el pase de un despliegue
    legítimo. (True, texto) si quedó sellado; (False, motivo) si no se pudo medir o no hay nada que sellar con ese
    nombre."""
    db = estado.abrir(cfg["estado_dir"])
    try:
        repo = next((r for r in cfg["repos"] if r["nombre"] == cual and r["servidor"] == servidor), None)
        if repo is not None:
            if not repo["sellado"]:
                return False, f"el repositorio {cual} no tiene sellado"
            commit = repos.local(repo["local"], leer_local)
            if commit is None:
                return False, f"no se pudo leer el commit de {cual}: no se selló nada"
            estado.sellar(db, "", REPO + cual, commit, "", ahora)
            estado.cerrar_incidente(db, incidente("", REPO + cual), ahora)
            return True, f"{cual} sellado en {commit[:12]}"
        s = next((x for x in cfg["servidores"] if x["nombre"] == servidor), None)
        if s is None:
            return False, f"no hay un servidor {servidor} en la configuración"
        antes = estado.movimiento(db, servidor)
        if any(antes[2:]):
            return False, f"el vigía tiene algo abierto en {servidor}: probar cuando termine"
        t = tomar(s, ahora, cfg["foto_vigencia_s"])
        if t["estado"] != "ok" or t["foto"]["contenedores"] is None:
            return False, f"no se pudo medir {servidor}: no se selló nada"
        actuales = servicios(cfg, t["foto"])
        if cual not in actuales:
            # Un servicio de compose se puede nombrar solo, si no se repite en el servidor.
            iguales = [k for k in actuales if "/" in k and k.split("/", 1)[1] == cual]
            if len(iguales) != 1:
                return False, f"no corre un servicio {cual} en {servidor}" + (" (está en más de un proyecto: nombrarlo "
                                                                              "proyecto/servicio)" if iguales else "")
            cual = iguales[0]
        huella, piezas = actuales[cual]
        pieza = next((p for p in piezas if _activo(cfg, p)), None)
        # Como en la mirada: la validación de que el ejecutor no se movió mientras se medía y el pase, en una sola
        # transacción. Un intento que empieza mientras tanto frena el pase.
        with estado.atomica(db):
            if estado.movimiento(db, servidor) != antes:
                return False, f"el vigía se movió en {servidor} mientras se medía: probar de nuevo"
            if pieza is None and not estado.sellos(db, servidor).get(cual):
                return False, f"{cual} no tiene sello en la configuración"
            estado.sellar(db, servidor, cual, huella, pieza or piezas[0], ahora)
            estado.cerrar_incidente(db, incidente(servidor, cual), ahora)
        return True, f"{cual} sellado en {servidor}: {_corta(huella)}"
    finally:
        db.close()
