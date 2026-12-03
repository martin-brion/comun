"""Costura con el motor: TODA llamada al motor que hacen estas herramientas pasa por acá, una función cada una.

Cada función dice de dónde sale lo que usa, con la versión del motor contra la que se probó (CONTRATO.md §8):

- PÚBLICA: figura en `API_PLUGINS.md` o en el docstring de `bot/plugins.py` como función de los motores para plugins.
- VISTA: no figura en esos documentos, pero es un nombre sin guion bajo que el propio motor usa para lo mismo; el
  borrador de pedido para declararla pública está en CONTRATO.md §8.
- ESPERA AL MOTOR: la API no existe; la función rehúsa con un mensaje claro y el pedido está en CONTRATO.md §8.

Las importaciones del motor son diferidas para que el paquete cargue aunque falte una pieza: lo que falta se rehúsa
al usarlo, no al importar. Las pruebas sin motor reemplazan estas funciones; las pruebas contra el motor real las usan.
"""
import contextlib
import hashlib
import inspect
import mimetypes
import os
from pathlib import Path
import tempfile


class NoDisponible(RuntimeError):
    """El motor todavía no ofrece esto, o no lo ofrece en este momento. El texto lo dice."""


def config_funcion(nombre):
    """PÚBLICA: `config.config_funcion` (bot/plugins.py, «como DATOS: un JSON por función»)."""
    from bot import config
    return config.config_funcion(nombre) or {}


async def avisar_rechazo_owner(texto):
    """VISTA: core.canal_de y Channel.notify_owner (bot/channel.py). El adaptador elige el único dueño configurado.
    Sin canal Matrix listo, el rechazo queda pendiente para la próxima vuelta del reloj."""
    from bot import core
    canal = core.canal_de("matrix:")
    if canal is None or not canal.listo.is_set():
        return False
    return bool(await canal.notify_owner(texto))


def ruta_estado(nombre):
    """Archivo de estado propio de estas herramientas, en el volumen de datos del bot.
    PÚBLICA: `config.DATA_DIR` (la misma carpeta donde el motor guarda los suyos)."""
    from bot import config
    return config.DATA_DIR / "scripts_kb" / nombre


def sesion_nominal(ctx):
    """True si quien pide es una persona con sesión abierta, en su chat privado.
    PÚBLICA: `Ctx.nivel1()` y `Ctx.private_channel` (bot/broker.py, lo que todo plugin recibe)."""
    return bool(ctx.nivel1() and ctx.private_channel)


def raiz_clon(ctx):
    """La carpeta con los clones del KB de la persona. VISTA: `workspace.user_root` (la usa el runner del catálogo
    para confinar las rutas de una operación)."""
    from bot import workspace
    return workspace.user_root(ctx.user.login).resolve()


def repos_de(ctx):
    """Repos del KB que la persona tiene clonados y que el bot conoce. No inventa acceso: si el forge no le dio el
    repo, la carpeta no existe. VISTA: `config.repo_conocido` (el predicado con que el motor decide qué repo existe)."""
    from bot import config
    raiz = raiz_clon(ctx)
    if not raiz.is_dir():
        return []
    return sorted(p.name for p in raiz.iterdir()
                  if p.is_dir() and not p.name.startswith(".") and (p / ".git").exists() and config.repo_conocido(p.name))


_DECLARA = ("credenciales", "destinos", "entorno")


async def correr_script(ctx, repo, script, argv, aplicar, deps=(), credenciales=None, destinos=None, entorno=None):
    """Corre un script del KB desde el clon de la persona. Devuelve (rc, salida).

    PÚBLICA: `broker.ejecutar_toolbelt(ctx, repo, rel, argv, aplicar, deps=, al_correr=, credenciales=, destinos=,
    entorno=)` (bot/plugins.py la nombra entre las funciones públicas de los motores; los tres últimos, desde la 0.6.36,
    scripts_gateway/README.md). Con el ejecutor aislado del motor, el script ve su repo y sus `deps` de solo lectura, la
    carpeta del turno y solo lo declarado: `credenciales` (None = el par de Odoo de la persona, como el catálogo del
    núcleo; una lista = solo esas), `destinos` (None = los de la instancia; una lista = esos y el Odoo de la instancia si
    lleva su credencial) y `entorno` ({NOMBRE: subcarpeta del turno}). HOME y TMPDIR son propios de cada corrida. Un motor
    anterior a la 0.6.36 no acepta esas declaraciones: con alguna, NoDisponible (no corre sin lo que pidió).
    Probado contra el motor (CONTRATO.md §8):
    (a) no exige que el script esté en el catálogo: corre cualquier ruta del clon; la política de qué corre es nuestra
        (contrato.py);
    (b) antes de correr sincroniza el repo y sus `deps` (árbol limpio o no corre), exige sesión de nivel 1, el servicio
        Odoo y la credencial de Odoo de la persona, y confina las rutas de los argumentos a su workspace o a la carpeta
        del turno;
    (c) reserva solo `--apply` (lo agrega con `aplicar=True`, y descarta en silencio un `--apply` que venga en argv):
        un `--aplicar` en argv llega tal cual al script. Por eso el ensayo nunca lo lleva (contrato.validar_argv lo
        rechaza) y la aplicación lo agrega acá, después de la tarjeta.
    """
    from bot import broker
    corrida = {}

    def al_correr(rc, salida):
        corrida.update(rc=rc, salida=salida)

    declarado = {k: v for k, v in (("credenciales", credenciales), ("destinos", destinos), ("entorno", entorno))
                 if v is not None}
    if declarado and not all(k in inspect.signature(broker.ejecutar_toolbelt).parameters for k in _DECLARA):
        raise NoDisponible("Este script declara credenciales, destinos o entorno y este motor no los entiende: hace "
                           "falta el motor 0.6.36 (ejecutor aislado).")
    respuesta = await broker.ejecutar_toolbelt(ctx, repo, script, list(argv), bool(aplicar), deps=tuple(deps),
                                               al_correr=al_correr, **declarado)
    if "rc" not in corrida:
        # No llegó a correr: el motor explica por qué (repo sin sincronizar, árbol sucio, sin credencial, ruta fuera).
        raise NoDisponible(broker.texto_de(respuesta)[:600])
    if corrida["rc"] == 1 and corrida["salida"] == "timeout":
        # El runner lo cortó por tiempo: su texto dice que, si escribía, no se sabe si llegó. Se conserva ese texto.
        return 1, broker.texto_de(respuesta)
    return corrida["rc"], corrida["salida"]


def consumir_aprobacion(ctx, tool, args):
    """La huella que la persona aprobó en la tarjeta de esta llamada, o vacío.
    PÚBLICA: `Ctx.consumir_aprobacion(nombre_corto, args)`: la deja la política del turno con la huella de
    `Tool.huella` cuando la tool declara `con_huella` (agent.py y core.aplicar_pendiente)."""
    return ctx.consumir_aprobacion(tool, args)


def tapar(texto):
    """PÚBLICA para el motor de resultados: `redaccion.tapar_vivos` (lo aplican broker._ok/_err)."""
    from bot import redaccion
    return redaccion.tapar_vivos(texto)


def resultado(texto, error=False, publico=None):
    """El resultado de tool del motor. PÚBLICA: `broker._ok` / `broker._err` (la excepción documentada de resultado);
    `publico` es lo que ve la persona fuera del modelo (`broker.texto_publico`: «Un plugin opta por texto público»)."""
    from bot import broker
    if error:
        r = broker._err(texto)
        if publico:
            # `texto_publico` lee `publico` también en un error: el cierre de una aprobación diferida lo muestra entero
            # («❌ Hubo un error al aplicarlo: …») en lugar del genérico. Pasa por el mismo filtro de secretos que _ok.
            r["publico"] = broker._ok(publico)["content"][0]["text"][:1500]
        return r
    return broker._ok(texto, publico=publico) if publico else broker._ok(texto)


def tarjeta_no_entra(motivo):
    """0.1.0-dev.4: el error de una tarjeta que no entra entera, para levantarlo desde `Tool.resumen`. VISTA:
    `broker.TarjetaNoEntra` (core._confirmar lo lleva al agente como «no entra» con este motivo, para que parta lo que
    propone; un ValueError cualquiera le llegaría como «cambió»). Sin el motor, un ValueError con el mismo texto."""
    try:
        from bot import broker
        clase = getattr(broker, "TarjetaNoEntra", None)
    except ImportError:
        clase = None
    return clase(motivo) if clase is not None else ValueError(motivo)


def auditar(evento, ctx, **datos):
    """VISTA: `audit.log(evento, login, canal=, ...)` (la usan el motor y los plugins para su auditoría)."""
    from bot import audit
    audit.log(evento, ctx.user.login, canal=ctx.canal, **datos)


def catalogo():
    """El catálogo de operaciones (`toolbelt.json`) tal como está escrito. PÚBLICA: `config.config_funcion("toolbelt")`.

    El motor valida el catálogo entero y, si no vale, no ofrece sus tools; acá se lee la misma fuente y cada
    herramienta valida la entrada que usa (catalogo.py). Las claves propias de estas herramientas (`recibe_lote`,
    `entrega`, `fijos`, `reservados_extra`, `aplicar`, `corrige`) el motor las ignora."""
    return config_funcion("toolbelt")


def carpeta_del_turno(ctx):
    """Carpeta de trabajo de ESTE turno (0700), la misma que usa el runner del catálogo para los archivos intermedios.

    VISTA: `Ctx.trabajo_tmp` es el atributo público del contexto donde el motor guarda esa carpeta; si está vacío se
    crea como la crea el motor (`broker._tmp_turno`: mkdtemp con prefijo `toolbelt-turno-`, permisos 0700). El runner
    del catálogo acepta rutas de argumentos dentro de ella."""
    if not getattr(ctx, "trabajo_tmp", ""):
        d = Path(tempfile.mkdtemp(prefix="toolbelt-turno-"))
        os.chmod(d, 0o700)
        ctx.trabajo_tmp = str(d)
    return Path(ctx.trabajo_tmp)


def cerrojo_turno(ctx):
    """El candado de la carpeta del turno, para escribir en ella (`async with motor.cerrojo_turno(ctx): ...`).
    PÚBLICA desde la 0.6.36: `aislado.cerrojo_de(carpeta)` (API_PLUGINS.md): una corrida aislada lo tiene desde que manda la
    carpeta hasta que vuelve publicada, y quien escribe ahí lo toma mientras escribe, así nada se pierde ni se pisa. Con un
    motor sin él, un candado que no hace nada (antes no había con quién coordinar)."""
    try:
        from bot import aislado
    except ImportError:
        return contextlib.nullcontext()
    cerrojo = getattr(aislado, "cerrojo_de", None)
    return cerrojo(carpeta_del_turno(ctx)) if cerrojo else contextlib.nullcontext()


def _tipo_por_firma(ruta):
    with open(ruta, "rb") as f:
        cabeza = f.read(16)
    if cabeza.startswith(b"%PDF"):
        return "application/pdf"
    if cabeza.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if cabeza.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if cabeza[:4] == b"RIFF" and cabeza[8:12] == b"WEBP":
        return "image/webp"
    if cabeza[4:8] == b"ftyp" and cabeza[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
        return "image/heic"
    if cabeza.startswith(b"OggS"):
        return "audio/ogg"
    return mimetypes.guess_type(str(ruta))[0] or "application/octet-stream"


async def lote_de(ctx, lote_id):
    """El estado del lote del bot y sus archivos, tal cual: (estado, [(item, tipo, ruta_local)]). Sin lógica de lote:
    qué se arma, se agrega, se quita o se cierra lo decide el script de lotes del KB.

    PÚBLICA: `bot.lotes.lote_ver(lote_id)` (API_PLUGINS.md, «Material y conversación»). Devuelve el dict del lote:
    `login`, `estado`, `extra` e `items` (`{"tipo": "foto" | "audio" | "texto", "ruta", "sha256", ...}`). Pasan los ítems
    con archivo (foto, que incluye un PDF que entra por la terminal, y audio), en su orden; el tipo real se lee de la
    firma. Solo dos guardas, las del motor: el lote es de quien lo pide, y uno descartado no se retoma."""
    from bot import lotes
    try:
        lote = lotes.lote_ver(lote_id)
    except lotes.LoteError as exc:
        raise NoDisponible(str(exc)) from None
    if lote.get("login") != ctx.user.login:
        raise NoDisponible("Ese lote no es tuyo.")
    if (lote.get("extra") or {}).get("descartado"):
        raise NoDisponible("Ese lote se descartó: mandá de nuevo el material.")
    archivos = []
    for item in lote.get("items") or []:
        if item.get("tipo") not in ("foto", "audio") or not item.get("ruta"):
            continue
        ruta = Path(item["ruta"])
        archivos.append((item["tipo"], _tipo_por_firma(ruta), ruta))
    return lote.get("estado", ""), archivos


def _servicio():
    """El módulo de la identidad de servicio del motor (`bot.servicio`, desde la 0.6.36), o None con un motor que no lo
    trae. Un error dentro del módulo no se disfraza de «no está»: se levanta (el reloj lo deja en el log)."""
    try:
        from bot import servicio
    except ModuleNotFoundError as exc:
        if exc.name in ("bot", "bot.servicio"):
            return None
        raise
    except ImportError as exc:
        if "servicio" in str(exc):          # `from bot import servicio` sin el submódulo
            return None
        raise
    return servicio


async def correr_como_servicio(tarea, archivo_resultado):
    """Corre una tarea aprobada sin una persona, con la identidad de servicio. Devuelve (rc, salida, cambios).

    PÚBLICA desde la 0.6.36: `await bot.servicio.correr(tarea, archivo_resultado)` (API_PLUGINS.md). Recibe el dict de
    `tareas.planificar`; el motor agrega `--resultado-bot`, toma de la bóveda de servicios solo las credenciales que nombra
    `tarea["credenciales"]` y el destino de la instancia, rehúsa los flags reservados, corre en una copia del baseline
    propia del servicio y no commitea ni sube nada. `cambios`: lo que la corrida dejó modificado en esa copia.
    Con un motor anterior: NoDisponible, y ninguna tarea corre."""
    servicio = _servicio()
    if servicio is None:
        raise NoDisponible("Correr un script sin una persona espera al motor (identidad de servicio).")
    try:
        return await servicio.correr(tarea, archivo_resultado)
    except servicio.NoDisponible as exc:
        raise NoDisponible(str(exc)[:600]) from None


async def tareas_declaradas(repos):
    """{repo: {nombre: declaración} | None} de `apps/bot/tareas.json` de cada repo del baseline (la vista del bot).

    PÚBLICA desde la 0.6.36: `await bot.servicio.tareas_declaradas(repos)`: `{}` sin archivo, None si es ilegible, y un
    repo que no está en el baseline (o no es un repo conocido) no aparece. Con un motor anterior: NoDisponible."""
    servicio = _servicio()
    if servicio is None:
        raise NoDisponible("Leer las tareas declaradas espera al motor (identidad de servicio).")
    try:
        return await servicio.tareas_declaradas(list(repos))
    except servicio.NoDisponible as exc:
        raise NoDisponible(str(exc)[:600]) from None


def salas_de_flujo():
    """{slug: carpeta} de las salas ACTIVAS de los flujos que habilita el perfil y que aceptan un aviso fijo: a qué sala puede
    avisar una tarea. PÚBLICA: `plugins.flujos_sala_vigentes()` y `plugins.salas_de_flujo(flujo)` (API_PLUGINS.md, salas de
    flujo). Solo los flujos que `send_fixed` acepta: con `atender`, o de solo avisos (`FlujoSala.solo_avisos`, motor 0.6.44);
    una sala de otro flujo no se ofrece (la tarea no corre y el owner lo sabe, en lugar de correr y no poder avisar)."""
    from bot import plugins
    salas = {}
    for flujo in plugins.flujos_sala_vigentes():
        if getattr(flujo, "atender", None) is None and not getattr(flujo, "solo_avisos", False):
            continue
        for sala in plugins.salas_de_flujo(flujo.nombre).values():
            if sala.get("slug"):
                salas[sala["slug"]] = sala.get("carpeta", "")
    return salas


def _transaccion(clave):
    return "scripts-kb-" + hashlib.sha256(clave.encode("utf-8")).hexdigest()[:48]


async def publicar(destino, texto, clave):
    """Publica un aviso fijo, sin pasar por el modelo. `destino` es ('sala', slug) o ('persona', mail).

    Sala: PÚBLICA `flow_events.send_fixed(canal, flujo, room_id, texto, transaction, mentions=())` (API_PLUGINS.md,
    «Un servicio de fondo puede usar...»): exige una sala cifrada y activa de un flujo habilitado que se atienda con
    `atender` o, desde el motor 0.6.44, una sala de solo avisos (`SALAS_AVISOS`), y con la misma transacción Matrix no
    repite la entrega. El canal se toma con VISTA `core.canal_de`
    (`"matrix:"`), como lo toma el motor para el circuito de mail. Sin menciones: el texto ya sale plano (tareas.py).
    Persona: ESPERA AL MOTOR (CONTRATO.md §8): no hay una API pública para dejar un aviso fijo en el chat privado de
    alguien desde un servicio de fondo; un aviso a una persona se descarta, nunca se manda por otro medio."""
    from bot import core, flow_events, plugins
    tipo, nombre = destino
    if tipo != "sala":
        raise NoDisponible("Avisar a una persona desde una tarea espera al motor (aviso fijo al chat privado).")
    for flujo in plugins.flujos_sala_vigentes():
        for room_id, sala in plugins.salas_de_flujo(flujo.nombre).items():
            if sala.get("slug") == nombre:
                canal = core.canal_de("matrix:")
                if canal is None or not getattr(canal, "listo", None) or not canal.listo.is_set():
                    raise ConnectionError("el canal Matrix no está listo")     # se reintenta en la próxima corrida
                return await flow_events.send_fixed(canal, flujo.nombre, room_id, texto, _transaccion(clave))
    raise NoDisponible(f"La sala «{nombre}» no es una sala activa de un flujo habilitado.")


def config_publica():
    """La configuración pública de la instancia que recibe todo script (`ODOO_URL`, `ODOO_DB`, `ODOO_LANG`), sin
    credenciales. PÚBLICA: `config.ODOO_URL/ODOO_DB/ODOO_LANG`."""
    from bot import config
    return {n: getattr(config, n, "") for n in ("ODOO_URL", "ODOO_DB", "ODOO_LANG") if getattr(config, n, "")}


def credencial_odoo(ctx):
    """El entorno de un script con la credencial de Odoo de la persona, el mismo contrato que usa el runner del
    catálogo: login y clave como secretos (viajan por archivo), URL, base e idioma como configuración pública.
    PÚBLICA: `Ctx.secreto`, `user.puede("odoo")` y `config.ODOO_URL/ODOO_DB/ODOO_LANG`. None si falta algo."""
    from bot import config
    if not ctx.user.puede("odoo"):
        return None
    login, key = ctx.secreto("ODOO_LOGIN"), ctx.secreto("ODOO_API_KEY")
    if not (login and key):
        return None
    env = {"ODOO_LOGIN": login, "ODOO_API_KEY": key}
    for nombre in ("ODOO_URL", "ODOO_DB", "ODOO_LANG"):
        valor = getattr(config, nombre, "")
        if valor:
            env[nombre] = valor
    return env


async def sincronizar(ctx, repo):
    """El clon de la persona al día (pull --ff-only con el árbol limpio). Devuelve su carpeta; NoDisponible con el
    motivo. VISTA: `broker.sincronizar_repo` (la usan `documentos.entregar_pdf` y el circuito de mail para lo mismo)."""
    from bot import broker
    d, err = await broker.sincronizar_repo(ctx, repo)
    if err:
        raise NoDisponible(broker.texto_de(err)[:600])
    return d


async def entregar_pdf(ctx, repo, script, argv_de, env, que, deps=(), destinos=None, entorno=None):
    """Corre el script para armar UN PDF y lo adjunta en el chat privado. Devuelve {"archivo", "bytes"}.
    PÚBLICA: `documentos.entregar_pdf(ctx, repo, rel, argv_de, env, que=, deps=, destinos=, entorno=)` (bot/plugins.py y
    el uso de referencia): exige el chat privado, sincroniza el repo y sus `deps`, corre en el ejecutor aislado (desde la
    0.6.36: ve su repo y sus `deps` de solo lectura, la carpeta de salida y la del turno, las credenciales de `env`, sus
    `destinos` y `entorno`), exige exactamente un PDF regular con firma `%PDF` y tope de tamaño, y revalida la sesión
    justo antes de adjuntar. Siempre borra la carpeta."""
    from bot import documentos
    try:
        return await documentos.entregar_pdf(ctx, repo, script, argv_de, env, que=que, deps=tuple(deps),
                                             destinos=destinos, entorno=entorno)
    except documentos.DocumentoError as exc:
        raise NoDisponible(str(exc)) from None


def perfil_habilita(grupo):
    """PÚBLICA: `perfil.habilita(perfil.actual(), grupo)` (bot/plugins.py: quien escribe una tarea de fondo mira el
    perfil en cada vuelta)."""
    from bot import perfil
    return perfil.habilita(perfil.actual(), grupo)



# ------------------------------------------------------------------------------- la sala personal de lotes (sala.py)
def tramite_ocupado(tramite):
    """True si otro ya registró ese trámite de sala personal o ese consumidor de lotes (p. ej. un plugin por circuito que
    sigue instalado): registrarlo encima haría que el cargador rechace el plugin entero.
    PÚBLICA: `lotes.tiene_consumidor`. VISTA: `salas_personales.TRAMITES` (la lista que lee admin.py)."""
    from bot import lotes, salas_personales
    return lotes.tiene_consumidor(tramite) or tramite in salas_personales.TRAMITES


def registrar_sala_de_lotes(tramite, *, grupo, nombre_sala, nota, workflow, pregunta, cierre_min, al_cerrar):
    """Registra el consumidor de lotes y el trámite de sala personal, con el mismo nombre (la sala junta material para
    ese consumidor). Se llama desde `activar`, dentro del cargador transaccional del motor: si falla, no queda nada.
    PÚBLICA: `lotes.registrar_consumidor(nombre, ..., al_cerrar=, pregunta=)` y `salas_personales.registrar_tramite(
    tramite, grupo=, nota=, nombre_sala=, workflow_sin_ruta=)` (API_PLUGINS.md, «Material y conversación»; uso de
    referencia: revision_documentos.registrar). La nota lleva `{workflow}`: sin `funcion`, el motor pone la ruta dada."""
    from bot import lotes, salas_personales
    extra = {"cierre_min": cierre_min} if cierre_min is not None else {}
    lotes.registrar_consumidor(tramite, al_cerrar=al_cerrar, pregunta=pregunta, **extra)
    salas_personales.registrar_tramite(tramite, grupo=grupo, nota=nota, nombre_sala=nombre_sala,
                                       workflow_sin_ruta=workflow)


def lote_ver(lote_id):
    """El dict del lote tal cual lo guarda el motor. PÚBLICA: `lotes.lote_ver`. NoDisponible si no existe."""
    from bot import lotes
    try:
        return lotes.lote_ver(lote_id)
    except lotes.LoteError as exc:
        raise NoDisponible(str(exc)) from None


def sala_de(login, tramite):
    """El room_id de la sala personal activa de `login` para `tramite`, o None. PÚBLICA: `salas_personales.de_persona`."""
    from bot import salas_personales
    return salas_personales.de_persona(login, tramite)[0]


async def entregar_lote_a_turno(lote, texto, nota_sistema, canal):
    """Arranca el turno del agente en la sala del lote, con `texto` como dato. PÚBLICA:
    `turno_lote.entregar_lote_a_turno(lote, texto, nota_sistema=, canal=)`: exige que el vínculo Matrix de la persona sea
    el del lote y su sesión abierta, serializa el turno y deja pasar `EsperaPin` / `TurnoIncompleto` / `TurnoCortado`,
    con las que el motor retoma o retiene el lote."""
    from bot import turno_lote
    return await turno_lote.entregar_lote_a_turno(lote, texto, nota_sistema=nota_sistema, canal=canal)


def aviso_grupo_no_habilitado():
    """VISTA: `perfil.AVISO_GRUPO_NO_HABILITADO` (el texto que usan el motor y los consumidores de lotes)."""
    from bot import perfil
    return perfil.AVISO_GRUPO_NO_HABILITADO


async def avisar_en_sala(canal, lote, texto):
    """Un aviso fijo en la sala del lote, también en el registro de la persona. VISTA: `canal.send_grupo` (lo usan los
    consumidores de lotes del motor). PÚBLICA: `lotes.registrar_privado`. Un fallo del canal no corta el cierre."""
    from bot import lotes
    if canal is not None:
        try:
            await canal.send_grupo(lote["chat_id"], texto)
        except Exception:       # noqa: BLE001 - el aviso es cortesía; el lote queda igual
            pass
    try:
        lotes.registrar_privado(lote, texto)
    except Exception:           # noqa: BLE001
        pass
