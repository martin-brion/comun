"""Herramientas sobre una operación del catálogo: lote de archivos, PDF al chat privado, mail y pasos con una tarjeta.

Ninguna sabe de un negocio: la operación la aprueba quien opera el bot en el catálogo (`toolbelt.json`) y lo particular
está en su script y en su workflow (catalogo.py, CONTRATO.md §4 a §7).
"""
import hashlib
import json
from pathlib import Path
import re

from . import catalogo, contrato, lote, motor

FUNCION = "scripts_kb"
SALIDA_MAX = 12000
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
    if any(f.split("=", 1)[0] in contrato.FLAGS_APLICAR for f in op["fijos"]):
        raise OperacionError(f"La operación «{op['nombre']}» lleva un flag de aplicar entre sus fijos: por acá no corre.")


def _argv(op, args, propios):
    return contrato.validar_argv(args, list(op["reservados"]) + list(propios))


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
    carpeta, filas = await lote.preparar_carpeta(ctx, args["lote_id"])
    rc, salida = await motor.correr_script(ctx, repo, script, catalogo.argv_base(op, argv)
                                           + ["--lote", args["lote_id"], "--carpeta", str(carpeta)], False,
                                           op["dependencias"])
    motor.auditar("script_lote", ctx, operacion=op["nombre"], lote=args["lote_id"], archivos=len(filas), rc=rc)
    return {"rc": rc, "salida": salida[-SALIDA_MAX:], "archivos": filas, "carpeta": str(carpeta),
            "nota": "Fue un ensayo del script de lotes. El efecto se aplica con la operación de escritura del catálogo y "
                    "su única tarjeta, en este mismo turno (la carpeta es la de trabajo del turno)."}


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
    env = motor.credencial_odoo(ctx)
    if env is None:
        raise OperacionError("Falta tu acceso a Odoo en el bot: una operación del catálogo corre con tu credencial.")
    argv = _argv(op, args.get("args"), RESERVADOS_PDF)
    for dep in op["dependencias"]:
        await motor.sincronizar(ctx, dep)
    raiz = motor.raiz_clon(ctx)
    base = catalogo.argv_base(op, argv)
    contrato.confinar_rutas(base, raiz / op["repo"] / Path(op["script"]).parent,
                            [raiz, motor.carpeta_del_turno(ctx)])
    r = await motor.entregar_pdf(ctx, op["repo"], op["script"], lambda salida: base + ["--out", str(salida)], env,
                                 que="el PDF")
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
        env_odoo = motor.credencial_odoo(ctx)
        if env_odoo is None:
            raise OperacionError("Falta tu acceso a Odoo en el bot: una operación del catálogo corre con tu credencial.")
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


def _paso(ctx, cfg, raiz, paso, n):
    if not isinstance(paso, dict) or set(paso) - {"operacion", "args"}:
        raise OperacionError(f"Paso {n}: indicá operacion y args (lista).")
    op = _operacion(paso.get("operacion"))
    if not op["aplicar"]:
        raise OperacionError(f"Paso {n}: la operación «{op['nombre']}» no declara con qué flag se aplica: va por la "
                             "operación de escritura del catálogo.")
    argv = _argv(op, paso.get("args"), [])
    base = catalogo.argv_base(op, argv)
    archivo = raiz / op["repo"] / op["script"]
    if not archivo.is_file() or archivo.is_symlink():
        raise OperacionError(f"Paso {n}: no encuentro el script de «{op['nombre']}» en tu copia de {op['repo']}.")
    contrato.confinar_rutas(base, archivo.parent, [raiz, motor.carpeta_del_turno(ctx)])
    commits = {r: contrato.commit_de(raiz / r) for r in [op["repo"]] + op["dependencias"]}
    declarada = hashlib.sha256(json.dumps(cfg["operaciones"][op["nombre"]], sort_keys=True).encode()).hexdigest()
    huella = contrato.huella(ctx.user.login, op["repo"], op["script"], base + [op["aplicar"]],
                             contrato.sha_archivo(archivo), declarada, commits,
                             contrato.archivos_de_argv(raiz, op["repo"], argv))
    return {"op": op, "base": base, "huella": huella}


def preparar_pasos(ctx, args):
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
    preparados = [_paso(ctx, cfg, raiz, paso, n) for n, paso in enumerate(pasos, 1)]
    total = hashlib.sha256(json.dumps(["script_operacion/1", [p["huella"] for p in preparados]]).encode()).hexdigest()
    return preparados, total


def _linea_correccion(op):
    c = op["corrige"]
    return f"se corrige con «{c['deshacer']}» dentro de {c['ventana_min']} min" if c else "sin corrección automática"


async def huella_operacion(ctx, args):
    return preparar_pasos(ctx, args)[1]


async def resumen_operacion(ctx, args, tecnico):
    """La tarjeta: cada paso entero, con su huella corta y cómo se corrige. Si no entra entera, no corre."""
    pasos, _ = preparar_pasos(ctx, args)
    filas = []
    for n, p in enumerate(pasos, 1):
        op = p["op"]
        _, linea = contrato.resumen(op["repo"], op["script"], p["base"], op["aplicar"])
        filas.append(f"{n}. {linea}\n   huella {p['huella'][:12]} · {_linea_correccion(op)}")
    cuerpo = "\n".join(filas)
    if len(cuerpo) > CUERPO_MAX:
        raise OperacionError("Los pasos no entran enteros en una tarjeta: partí el pedido en dos.")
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


async def aplicar_operacion(ctx, args):
    """Corre los pasos en orden, cada uno con su flag de aplicar, solo con el OK de la tarjeta a esta huella. Para en el
    primero que falla y dice cuáles quedaron hechos. El aviso de «listo» dice en una línea cómo se corrige cada uno."""
    pasos, total = preparar_pasos(ctx, args)
    aprobado = motor.consumir_aprobacion(ctx, "script_operacion", args)
    if not aprobado or aprobado != total:
        raise OperacionError("Falta tu OK a estos pasos exactos, o algo cambió desde la tarjeta (un script, la operación "
                             "o el repo). Pedilo de nuevo.")
    hechos, lineas = [], []
    for n, p in enumerate(pasos, 1):
        op = p["op"]
        if op["aplicar"] == "--apply":
            rc, salida = await motor.correr_script(ctx, op["repo"], op["script"], p["base"], True, op["dependencias"])
        else:
            rc, salida = await motor.correr_script(ctx, op["repo"], op["script"], p["base"] + [op["aplicar"]], False,
                                                   op["dependencias"])
        motor.auditar("script_operacion", ctx, operacion=op["nombre"], paso=n, de=len(pasos), rc=rc,
                      huella=p["huella"][:16])
        if rc != 0:
            hecho = ", ".join(f"«{h['operacion']}»" for h in hechos) or "ninguno"
            raise OperacionError(f"El paso {n} («{op['nombre']}») no terminó bien (código {rc}); quedaron hechos: "
                                 f"{hecho}. Salida: {salida[-800:]}")
        ultima = next((l.strip() for l in reversed(salida.splitlines()) if l.strip() and not l.strip().startswith("{")), "")
        correccion = ({"operacion": op["corrige"]["deshacer"], "args": _correccion_args(salida),
                       "ventana_min": op["corrige"]["ventana_min"]} if op["corrige"] else None)
        hechos.append({"operacion": op["nombre"], "rc": rc, "salida": salida[-4000:], "correccion": correccion})
        lineas.append(f"Listo «{op['nombre']}»" + (f": {ultima[:200].rstrip('.')}" if ultima else "") + ". "
                      + (f"Si hay que corregirlo: «{correccion['operacion']}» dentro de {correccion['ventana_min']} min."
                         if correccion else "No tiene corrección automática."))
    return {"pasos": hechos, "aplicado": True, "publico": "\n".join(lineas),
            "nota": "La persona ya vio la tarjeta y dio su OK: no le pidas otro. Si pide corregir, llamá script_operacion "
                    "con la corrección indicada (lleva su propia tarjeta)."}
