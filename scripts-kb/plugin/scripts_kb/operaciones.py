"""Herramientas sobre una operación del catálogo: lote de archivos, PDF al chat privado, mail y pasos con una tarjeta.

Ninguna sabe de un negocio: la operación la aprueba quien opera el bot en el catálogo (`toolbelt.json`) y lo particular
está en su script y en su workflow (catalogo.py, CONTRATO.md §4 a §7).
"""
import hashlib
import json
from pathlib import Path
import re

from . import catalogo, contrato, ensayos, lote, motor

FUNCION = "scripts_kb"
SALIDA_MAX = 8000
MAIL = re.compile(r"[^@\s,;<>\"']{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\.[A-Za-z]{2,63}")
DESTINATARIOS_MAX, ASUNTO_MAX, CUERPO_MAIL_MAX = 20, 300, 20000
PAIS = re.compile(r"[A-Z]{2,8}")
# Flags que pone cada herramienta: el pedido no los escribe.
RESERVADOS_LOTE = ("--carpeta", "--lote")
RESERVADOS_PDF = ("--out",)
RESERVADOS_MAIL = ("--json", "--cuenta", "--to", "--cc", "--bcc", "--subject", "--body-file", "--aprobado", "--transporte")


class OperacionError(ValueError):
    """Rechazo para la persona."""


def _cfg(seccion):
    return motor.config_funcion(FUNCION).get(seccion) or {}


def _habilitada(seccion, que):
    cfg = _cfg(seccion)
    if cfg.get("habilitado") is not True:
        raise OperacionError(f"{que} no está habilitado en este bot.")
    return cfg


def _operacion(nombre):
    try:
        return catalogo.operacion(motor.catalogo(), nombre)
    except catalogo.CatalogoError as exc:
        raise OperacionError(str(exc)) from None


def _sin_aplicar_en_fijos(op):
    """Una herramienta sin tarjeta (lote, PDF) no corre una operación cuyos fijos apliquen: ni el flag entero, ni una
    abreviatura que argparse completaría (`--aplic`), ni una opción corta que pueda ser su alias."""
    for fijo in op["fijos"]:
        nombre = fijo.split("=", 1)[0].lower()
        if (nombre.startswith("--") and contrato._prefijo_de_reservado(nombre, contrato.FLAGS_APLICAR)) or (
                nombre.startswith("-") and not nombre.startswith("--") and not contrato.NUMERO.fullmatch(nombre)):
            raise OperacionError(f"La operación «{op['nombre']}» lleva un flag de aplicar (o uno que podría serlo) entre "
                                 "sus fijos: por acá no corre.")


def _argv(op, args, propios):
    return contrato.validar_argv(args, list(op["reservados"]) + list(propios))


def _entorno_odoo(ctx, op):
    """El `env` de un script que el motor corre con credenciales por archivo (PDF, mail): las que declara la operación, o
    el par de Odoo de la persona si no declara (como hoy). Sin credenciales declaradas, solo la configuración pública."""
    pide = contrato.CREDENCIALES_DE_PERSONA if op["credenciales"] is None else op["credenciales"]
    if not pide:
        return motor.config_publica()
    env = motor.credencial_odoo(ctx)
    if env is None:
        raise OperacionError("Falta tu acceso a Odoo en el bot: una operación del catálogo corre con tu credencial.")
    return {k: v for k, v in env.items() if k in pide or k in contrato.CONFIG_PUBLICA}


def _declarado(op):
    """Lo que la operación del catálogo declara que recibe el script en el ejecutor aislado; None = como el catálogo del
    motor (el par de Odoo de la persona, los destinos de la instancia, ninguna variable)."""
    return {"credenciales": op["credenciales"], "destinos": op["destinos"], "entorno": op["entorno"]}


# ------------------------------------------------------------------------------------------------------- resultado
def _recortar(valor):
    """Achica a la mitad el texto `salida` más largo del resultado (arriba o en un paso). False si no queda qué achicar."""
    candidatos = [valor] + [p for p in valor.get("pasos", []) if isinstance(p, dict)]
    largo = max(candidatos, key=lambda d: len(d.get("salida", "")) if isinstance(d.get("salida"), str) else -1)
    salida = largo.get("salida")
    if not isinstance(salida, str) or len(salida) < 200:
        return False
    largo["salida"] = "…" + salida[-(len(salida) // 2):]
    return True


def serializar(valor, techo):
    """El JSON entero dentro del techo del motor: se recortan las salidas antes de serializar, nunca el JSON ya armado."""
    texto = json.dumps(valor, ensure_ascii=False)
    while len(texto) > techo and isinstance(valor, dict) and _recortar(valor):
        texto = json.dumps(valor, ensure_ascii=False)
    if len(texto) > techo:
        texto = json.dumps({"aviso": "El resultado no entra entero; pedí un detalle más acotado.",
                            "claves": sorted(valor) if isinstance(valor, dict) else []}, ensure_ascii=False)
    return texto


# ------------------------------------------------------------------------------------------------------- lote
async def lote_a_script(ctx, args):
    """Pasa los archivos del lote del bot al script de lotes de la operación, en ensayo: `--lote <id> --carpeta <ruta>`.
    El script arma, agrega, quita y cierra; el efecto lo aplica después la operación de escritura, con su tarjeta."""
    _habilitada("lote", "Llevar un lote de archivos a un script")
    if not motor.sesion_nominal(ctx):
        raise OperacionError("Esto se pide en tu chat privado, con la sesión abierta.")
    nombre = args.get("operacion") if isinstance(args, dict) else None
    op = _operacion(nombre)
    repo, script = lote.validar_pedido(args, op)
    _sin_aplicar_en_fijos(op)
    argv = _argv(op, args.get("args"), RESERVADOS_LOTE)
    raiz = motor.raiz_clon(ctx)
    contrato.confinar_rutas(catalogo.argv_base(op, argv), raiz / op["repo"] / Path(op["script"]).parent,
                            [raiz, motor.carpeta_del_turno(ctx)])
    carpeta, filas = await lote.preparar_carpeta(ctx, args["lote_id"])
    rc, salida = await motor.correr_script(ctx, repo, script, catalogo.argv_base(op, argv)
                                           + ["--lote", args["lote_id"], "--carpeta", str(carpeta)], False,
                                           op["dependencias"], **_declarado(op))
    motor.auditar("script_lote", ctx, operacion=op["nombre"], lote=args["lote_id"], archivos=len(filas), rc=rc)
    escrituras = catalogo.escrituras_de(motor.catalogo(), op)
    camino = (" (" + ", ".join(f"«{e}»" for e in escrituras) + ", por script_operacion)" if escrituras else "")
    return {"rc": rc, "salida": salida[-SALIDA_MAX:], "archivos": filas, "carpeta": str(carpeta),
            "nota": "Fue un ensayo del script de lotes. El efecto se aplica con la operación de escritura del catálogo"
                    f"{camino} y su única tarjeta, en este mismo turno (la carpeta es la de trabajo del turno), con args "
                    "tales que la corrida sea la MISMA que ensayaste con script_ensayar (lo que la operación ya pone, su "
                    "verbo y sus fijos, no se repite); el flag de aplicar y la huella del ensayo los pone la herramienta."}


# ------------------------------------------------------------------------------------------------------- PDF
async def pdf(ctx, args):
    _habilitada("pdf", "Entregar el PDF de un script")
    if not isinstance(args, dict) or set(args) - {"operacion", "args"}:
        raise OperacionError("Indicá operacion y args (lista).")
    if not motor.sesion_nominal(ctx):
        raise OperacionError("El PDF se entrega solo en tu chat privado, con la sesión abierta.")
    op = _operacion(args.get("operacion"))
    if op["entrega"] != "pdf":
        raise OperacionError(f"La operación «{op['nombre']}» no declara que entrega un PDF.")
    _sin_aplicar_en_fijos(op)
    env = _entorno_odoo(ctx, op)
    argv = _argv(op, args.get("args"), RESERVADOS_PDF)
    for dep in op["dependencias"]:
        await motor.sincronizar(ctx, dep)
    raiz = motor.raiz_clon(ctx)
    base = catalogo.argv_base(op, argv)
    contrato.confinar_rutas(base, raiz / op["repo"] / Path(op["script"]).parent,
                            [raiz, motor.carpeta_del_turno(ctx)])
    r = await motor.entregar_pdf(ctx, op["repo"], op["script"], lambda salida: base + ["--out", str(salida)], env,
                                 que="el PDF", deps=op["dependencias"], destinos=op["destinos"], entorno=op["entorno"])
    motor.auditar("script_pdf", ctx, operacion=op["nombre"], bytes=r.get("bytes"))
    return {**r, "enviado": True, "nota": "El PDF ya está adjunto en este chat; no lo describas de nuevo."}


# ------------------------------------------------------------------------------------------------------- mail
def _direcciones(valor, que):
    if valor in (None, "", []):
        return []
    lista = valor if isinstance(valor, list) else [x for x in str(valor).replace(";", ",").split(",")]
    salida = []
    for x in lista:
        x = str(x).strip()
        if not x:
            continue
        if not MAIL.fullmatch(x):
            raise OperacionError(f"{que}: «{x[:80]}» no es una dirección de mail.")
        salida.append(x)
    if len(salida) > DESTINATARIOS_MAX:
        raise OperacionError(f"{que}: hasta {DESTINATARIOS_MAX} direcciones.")
    return list(dict.fromkeys(salida))


def _texto(valor, tope, que, *, lineas=False):
    if not isinstance(valor, str):
        raise OperacionError(f"Falta {que}.")
    valor = valor.strip()
    if not valor or len(valor) > tope:
        raise OperacionError(f"{que[:1].upper()}{que[1:]}: de 1 a {tope} caracteres.")
    permitido = ("\n", "\t") if lineas else ()
    if any((ord(c) < 32 and c not in permitido) or ord(c) == 127 for c in valor):
        raise OperacionError(f"{que[:1].upper()}{que[1:]} lleva caracteres de control.")
    return valor


def armar_mail(ctx, args, marco, documento, casillas):
    """Lo que el circuito de mail del motor necesita para correr el script de la operación (documento.Armado).

    El script valida y arma: recibe los argumentos del pedido, los fijos de la operación y
    `--json --cuenta <casilla> --to a,b [--cc c] [--bcc d] --subject <asunto> --body-file <archivo>`, deja el .eml en
    el temporal del sistema e imprime como última línea el JSON del borrador (CONTRATO.md §6). El motor publica el texto
    completo y su huella, espera el OK de la persona y despacha ESE .eml con su toolbelt de envío."""
    if not isinstance(args, dict) or set(args) - {"operacion", "args", "para", "cc", "asunto", "cuerpo", "pais"}:
        raise documento.DocumentoMailError("Indicá operacion, args (lista), para, cc, asunto, cuerpo y pais.")
    try:
        _habilitada("mail", "Preparar el mail de un script")
        op = _operacion(args.get("operacion"))
        if op["entrega"] != "mail":
            raise OperacionError(f"La operación «{op['nombre']}» no declara que arma un mail.")
        para, cc = _direcciones(args.get("para"), "Para"), _direcciones(args.get("cc"), "CC")
        if not para:
            raise OperacionError("Falta a quién va el mail.")
        asunto = _texto(args.get("asunto"), ASUNTO_MAX, "el asunto")
        cuerpo = _texto(args.get("cuerpo"), CUERPO_MAIL_MAX, "el cuerpo", lineas=True)
        argv = _argv(op, args.get("args"), RESERVADOS_MAIL)
        if op["destinos"] is not None or op["entorno"] is not None:
            # El circuito de mail del motor arma el .eml en el ejecutor aislado, pero no recibe destinos ni entorno: correr
            # con los de la instancia sería darle más de lo declarado.
            raise OperacionError(f"La operación «{op['nombre']}» declara destinos o entorno, y el circuito de mail del motor "
                                 "todavía no los recibe: no corre.")
        env_odoo = _entorno_odoo(ctx, op)
        raiz = motor.raiz_clon(ctx)
        base = catalogo.argv_base(op, argv)
        contrato.confinar_rutas(base, raiz / op["repo"] / Path(op["script"]).parent,
                                [raiz, motor.carpeta_del_turno(ctx)])
    except (OperacionError, contrato.ContratoError) as exc:
        raise documento.DocumentoMailError(str(exc)) from None
    pais = str(args.get("pais") or "").strip().upper()
    if not pais and len(marco.cs) == 1:
        pais = next(iter(marco.cs))
    if not PAIS.fullmatch(pais):
        raise documento.DocumentoMailError("Indicá de qué casilla sale el mail (pais).")
    try:
        casilla = casillas.por_pais(marco.cs, pais, que="el mail")
    except casillas.CasillaError as exc:
        raise documento.DocumentoMailError(str(exc)) from None

    def armar_argv(trabajo, cuerpo_f, adjuntos, bcc):
        salida = base + ["--json", "--cuenta", casilla, "--to", ",".join(para), "--subject", asunto,
                         "--body-file", str(cuerpo_f)]
        if cc:
            salida += ["--cc", ",".join(cc)]
        if bcc:
            salida += ["--bcc", ",".join(bcc)]
        return salida

    return documento.Armado(para=para, cc=cc, asunto=asunto, cuerpo=cuerpo, pais=pais, casilla=casilla,
                            argv=armar_argv, toolbelt=(op["repo"], op["script"]),
                            repos_extra=tuple([op["repo"], *op["dependencias"]]), env_extra=env_odoo,
                            extra={"operacion": op["nombre"]})


# ------------------------------------------------------------------------------------------------------- operación
PASOS_MAX = 5
CUERPO_MAX = 2400


async def _paso(ctx, cfg, raiz, paso, n):
    if not isinstance(paso, dict) or set(paso) - {"operacion", "args"}:
        raise OperacionError(f"Paso {n}: indicá operacion y args (lista).")
    op = _operacion(paso.get("operacion"))
    if not op["aplicar"]:
        escrituras = catalogo.escrituras_de(cfg, op)
        camino = (f"script_operacion con «{escrituras[0]}»" if len(escrituras) == 1 else
                  "script_operacion con una de " + ", ".join(f"«{e}»" for e in escrituras) if escrituras else
                  "script_aplicar (si el script tiene su bot.json)")
        raise OperacionError(f"Paso {n}: la operación «{op['nombre']}» no escribe (no declara con qué flag se aplica). Para "
                             f"escribir con ese script: {camino}, con args tales que la corrida sea la MISMA del ensayo "
                             "(lo que la operación ya pone, su verbo y sus fijos, no se repite). El flag de aplicar y la "
                             "huella del ensayo los pone la herramienta.")
    argv = _argv(op, paso.get("args"), [])
    base = catalogo.argv_base(op, argv)
    # Al día antes de medir: el motor sincroniza antes de correr y la huella tiene que ser la del código que va a correr.
    for repo in [op["repo"]] + op["dependencias"]:
        await motor.sincronizar(ctx, repo)
    archivo = raiz / op["repo"] / op["script"]
    if not archivo.is_file() or archivo.is_symlink():
        raise OperacionError(f"Paso {n}: no encuentro el script de «{op['nombre']}» en tu copia de {op['repo']}.")
    turno = motor.carpeta_del_turno(ctx)
    raices = [raiz, turno]
    contrato.confinar_rutas(base, archivo.parent, raices)
    # 0.1.0-dev.4: el ensayo de esta misma corrida (script_ensayar con la misma corrida y lo mismo que recibe el script), si
    # lo hay: la tarjeta lo muestra y la aplicación lleva su huella
    medida = {"sha": contrato.sha_archivo(archivo),
              "commits": {r: contrato.commit_de(raiz / r) for r in [op["repo"]] + op["dependencias"]},
              "archivos": contrato.archivos_de_argv(archivo.parent, base, raices)}
    d = _declarado(op)
    recibe = ensayos.efectivo(d["credenciales"], d["destinos"], d["entorno"], contrato.CREDENCIALES_DE_PERSONA)
    clave = ensayos.clave(ctx.user.login, op["repo"], op["script"], base, medida["sha"], medida["commits"], recibe,
                          medida["archivos"])
    ensayo = ensayos.buscar(ctx.user.login, clave)
    extra = ["--huella", ensayo["huella"]] if ensayo and ensayo["huella"] else []
    declarada = hashlib.sha256(json.dumps(cfg["operaciones"][op["nombre"]], sort_keys=True).encode()).hexdigest()
    # la huella ata también QUÉ ensayo mostró la tarjeta (o que no mostró ninguno): si se pierde, la aprobada no aplica
    huella = contrato.huella(ctx.user.login, op["repo"], op["script"],
                             base + extra + [op["aplicar"], "#ensayo=" + ensayos.identidad(ensayo)],
                             medida["sha"], declarada, medida["commits"], medida["archivos"])
    return {"op": op, "base": base + extra, "huella": huella, "clave": clave, "ensayo": ensayo, "turno": turno}


async def preparar_pasos(ctx, args):
    """Los pasos de `script_operacion`, ya validados, y la huella del conjunto. Un pedido con varios actos seguidos va en
    UNA llamada: una tarjeta los muestra todos, cada uno con su huella, y un solo OK los cubre."""
    _habilitada("operacion", "Aplicar operaciones del catálogo con una sola tarjeta")
    if not motor.sesion_nominal(ctx):
        raise OperacionError("Esto se pide en tu chat privado, con la sesión abierta.")
    if not isinstance(args, dict) or set(args) != {"pasos"}:
        raise OperacionError("Indicá pasos: una lista de {operacion, args}.")
    pasos = args["pasos"]
    if not isinstance(pasos, list) or not 1 <= len(pasos) <= PASOS_MAX:
        raise OperacionError(f"Un pedido lleva de 1 a {PASOS_MAX} pasos.")
    cfg, raiz = motor.catalogo(), motor.raiz_clon(ctx)
    preparados = [await _paso(ctx, cfg, raiz, paso, n) for n, paso in enumerate(pasos, 1)]
    claves = [p["clave"] for p in preparados if p["ensayo"] is not None]
    if len(claves) != len(set(claves)):
        # el primero gastaría el ensayo del segundo y el segundo pararía a mitad: no se ofrece esa tarjeta
        raise OperacionError("Dos pasos son la misma corrida con el mismo ensayo: pedí cada una una sola vez.")
    total = hashlib.sha256(json.dumps(["script_operacion/1", [p["huella"] for p in preparados]]).encode()).hexdigest()
    return preparados, total


def _linea_correccion(op):
    c = op["corrige"]
    return f"se corrige con «{c['deshacer']}» dentro de {c['ventana_min']} min" if c else "sin corrección automática"


async def huella_operacion(ctx, args):
    return (await preparar_pasos(ctx, args))[1]


async def resumen_operacion(ctx, args, tecnico):
    """La tarjeta: cada paso entero, con su huella corta y cómo se corrige. Si no entra entera, no corre."""
    pasos, _ = await preparar_pasos(ctx, args)
    filas, ensayados = [], []
    for n, p in enumerate(pasos, 1):
        op = p["op"]
        _, linea = contrato.resumen(op["repo"], op["script"], p["base"], op["aplicar"], turno=p["turno"])
        filas.append(f"{n}. {linea}\n   huella {p['huella'][:12]} · {_linea_correccion(op)}")
        if p["ensayo"] is not None:
            ensayados.append((n, p))
    cuerpo = "\n".join(filas)
    if len(cuerpo) > CUERPO_MAX:
        raise motor.tarjeta_no_entra("los pasos no entran enteros en una tarjeta: partí el pedido en dos")
    if ensayados:
        # 0.1.0-dev.4: lo que mostró el ensayo va PRIMERO (es lo que la persona entiende); la corrida, al final. Cada ensayo
        # entra entero o la tarjeta dice que no entra; la medida es sobre la tarjeta terminada.
        abajo = "\n\n" + ("Corrida:\n" if len(pasos) == 1 else "Corridas:\n") + cuerpo
        presupuesto = (contrato.CUERPO_TARJETA_MAX - ensayos.largo(abajo)) // len(ensayados) - 2
        arriba = []
        for n, p in ensayados:
            rotulo = "Lo que mostró el ensayo" + (f" del paso {n}" if len(pasos) > 1 else "")
            arriba.append(ensayos.seccion(rotulo, p["ensayo"], presupuesto))
        if any(a is None for a in arriba):
            raise motor.tarjeta_no_entra(ensayos.NO_ENTRA)
        cuerpo = "\n\n".join(arriba) + abajo
    if ensayos.largo(cuerpo) > contrato.CUERPO_TARJETA_MAX:
        raise motor.tarjeta_no_entra("los pasos no entran enteros en una tarjeta: partí el pedido en dos")
    for _, p in ensayados:
        ensayos.fijar(ctx.user.login, p["clave"])           # llegó a una tarjeta: no vence mientras ella espera
    nombres = ", ".join(f"«{p['op']['nombre']}»" for p in pasos)
    return (f"Aplicar {nombres}" if len(pasos) == 1 else f"Aplicar {len(pasos)} pasos: {nombres}"), cuerpo


def _correccion_args(salida):
    """Los argumentos de la corrección que el script imprimió como última línea JSON `{"corregir": [...]}` (o la clave
    `deshacer`), sin flags reservados. [] si no los imprime."""
    for linea in reversed((salida or "").splitlines()):
        linea = linea.strip()
        if linea.startswith("{"):
            try:
                datos = json.loads(linea)
                valor = datos.get("corregir", datos.get("deshacer"))
            except (ValueError, AttributeError):
                return []
            if isinstance(valor, list) and all(isinstance(x, str) for x in valor):
                try:
                    return contrato.validar_argv(valor)
                except contrato.ContratoError:
                    return []
            return []
    return []


PUBLICO_MAX = 1400          # el motor muestra el texto público solo si entra en 1500 (broker.texto_publico)


def _publico(lineas):
    """Las líneas de «listo», una por paso, recortando primero lo que dijo cada script para que entre entera la parte de
    cómo se corrige. Nunca pasa de PUBLICO_MAX."""
    for tope in (200, 80, 0):
        texto = "\n".join(cabeza + (f": {dicho[:tope].rstrip('.')}" if dicho and tope else "") + ". " + cola
                          for cabeza, dicho, cola in lineas)
        if len(texto) <= PUBLICO_MAX:
            return texto
    return texto[:PUBLICO_MAX]


def _falla(n, op, hechos, motivo, incierto, corrio=True):
    hecho = ", ".join(f"«{h['operacion']}»" for h in hechos) or "ninguno"
    estado = ("no sé si llegó a escribir" if incierto else "no terminó bien" if corrio else "no llegó a correr")
    error = OperacionError(f"El paso {n} («{op['nombre']}») {estado}; quedaron hechos: {hecho}. {motivo}"[:1400])
    error.publico = (f"El paso {n} («{op['nombre']}») {estado}. Quedaron hechos: {hecho}. Revisalo antes de pedirlo de "
                     "nuevo: repetirlo entero puede duplicar lo que ya quedó hecho.")[:PUBLICO_MAX]
    error.hechos = hechos
    return error


async def aplicar_operacion(ctx, args):
    """Corre los pasos en orden, cada uno con su flag de aplicar, solo con el OK de la tarjeta a esta huella. Para en el
    primero que falla (también si no llega a correr) y dice cuáles quedaron hechos. El aviso de «listo» dice en una línea
    cómo se corrige cada uno."""
    pasos, total = await preparar_pasos(ctx, args)
    aprobado = motor.consumir_aprobacion(ctx, "script_operacion", args)
    if not aprobado or aprobado != total:
        raise OperacionError("Falta tu OK a estos pasos exactos, o algo cambió desde la tarjeta (un script, la operación "
                             "o el repo). Pedilo de nuevo.")
    hechos, lineas = [], []
    cfg, raiz = motor.catalogo(), motor.raiz_clon(ctx)
    for n, p in enumerate(pasos, 1):
        op = p["op"]
        # Medido otra vez justo antes de correr (también el primero): un paso anterior, o algo entre la tarjeta y ahora, pudo
        # cambiar lo que usa. Si ya no es lo aprobado, para acá, no lo corre y dice qué quedó hecho.
        try:
            ahora = await _paso(ctx, cfg, raiz, args["pasos"][n - 1], n)
        except Exception as exc:                   # noqa: BLE001 - lo que sea: este paso no corrió, lo hecho se dice
            raise _falla(n, op, hechos, f"No lo pude volver a medir y no lo corrí: {str(exc)[:300] or type(exc).__name__}",
                         incierto=False, corrio=False) from None
        if ahora["huella"] != p["huella"]:
            motor.auditar("script_operacion", ctx, operacion=op["nombre"], paso=n, de=len(pasos), rc=None,
                          huella=p["huella"][:16], cambio=True)
            raise _falla(n, op, hechos, "Lo que usa este paso cambió después de la tarjeta: no lo corrí.", incierto=False,
                         corrio=False)
        ensayos.gastar(ctx.user.login, p["clave"])      # se gasta salga como salga: repetir pide ensayar de nuevo
        try:
            if op["aplicar"] == "--apply":
                rc, salida = await motor.correr_script(ctx, op["repo"], op["script"], p["base"], True, op["dependencias"],
                                                       **_declarado(op))
            else:
                rc, salida = await motor.correr_script(ctx, op["repo"], op["script"], p["base"] + [op["aplicar"]], False,
                                                       op["dependencias"], **_declarado(op))
        except motor.NoDisponible as exc:          # no llegó a correr: el motor dice por qué
            motor.auditar("script_operacion", ctx, operacion=op["nombre"], paso=n, de=len(pasos), rc=None,
                          huella=p["huella"][:16])
            raise _falla(n, op, hechos, str(exc), incierto=False) from None
        except Exception as exc:                   # noqa: BLE001 - un corte a mitad: puede haber escrito
            motor.auditar("script_operacion", ctx, operacion=op["nombre"], paso=n, de=len(pasos), rc=None,
                          huella=p["huella"][:16])
            raise _falla(n, op, hechos, type(exc).__name__, incierto=True) from None
        motor.auditar("script_operacion", ctx, operacion=op["nombre"], paso=n, de=len(pasos), rc=rc,
                      huella=p["huella"][:16])
        if rc != 0:
            raise _falla(n, op, hechos, f"Código {rc}. Salida: {salida[-600:]}", incierto=rc == 1 and "NO sé" in salida)
        ultima = next((l.strip() for l in reversed(salida.splitlines()) if l.strip() and not l.strip().startswith("{")), "")
        correccion = ({"operacion": op["corrige"]["deshacer"], "args": _correccion_args(salida),
                       "ventana_min": op["corrige"]["ventana_min"]} if op["corrige"] else None)
        hechos.append({"operacion": op["nombre"], "rc": rc, "salida": salida[-(SALIDA_MAX // len(pasos)):],
                       "correccion": correccion})
        lineas.append((f"Listo «{op['nombre']}»", ultima,
                       f"Si hay que corregirlo: «{correccion['operacion']}» dentro de {correccion['ventana_min']} min."
                       if correccion else "No tiene corrección automática."))
    return {"pasos": hechos, "aplicado": True, "publico": _publico(lineas),
            "nota": "La persona ya vio la tarjeta y dio su OK: no le pidas otro. Si pide corregir, llamá script_operacion "
                    "con la corrección indicada: se le muestra de nuevo en su tarjeta y lleva su propio OK (un «ok» "
                    "escrito en el pedido de corrección no la aprueba)."}
