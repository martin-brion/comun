r"""grupos.py - arma y aplica los grupos de lectura del archivo de correo (uno por identidad) en el directorio, desde el
padrón + `buckets.json`.

Dos subcomandos, sin escribir el directorio nunca desde Python -- el UNICO que escribe es el script del proveedor de
`directorio` (`ejecutar_plan_grupos`), y solo cuando lo invoca `aplicar`:

    ensayo    lee el estado VIVO del directorio, arma el plan (altas/reconciliaciones), lo corre SIN aplicar (el script
              hace su propia lectura fresca y confirma que el plan no está corrido: cero escritura) e imprime el
              diff. Escribe dos archivos junto al plan: el plan mismo y su HUELLA (`*_ensayo.json`, el resultado de
              esa corrida en seco -- la evidencia de que este plan puntual, en este momento, no tenía drift).
    aplicar   exige la huella de un ensayo EXITOSO del MISMO plan (mismo contenido, mismo ExitCode 0) y recién ahí corre
              el script CON aplicar: crea lo que falta, reconcilia membresía exacta, verifica, y deja
              `*_aplicar.json` como evidencia. Rehúsa si ya hay evidencia de un intento previo (reconciliar a mano
              antes).

En sombra (--sombra, el piloto) se agrega además el grupo del piloto, con los DOBLES de TODOS los mandos medios (no solo
los que aparecen en algún bucket): sustituye al grupo del área colectiva en la ACE colectiva mientras dura el piloto.

Con un directorio que no administra grupos (`archivo_fijo`), los dos salen con `NoAplica` (código 3).

Uso:
    python -m archivo grupos ensayo --padron <padron_correo.json> --buckets <buckets.json> --sombra --plan <plan_grupos.json>
    python -m archivo grupos aplicar --plan <plan_grupos.json>
"""
import argparse
import base64  # noqa: F401  (R1: nombres que tenía el módulo en uso)
import contextlib  # noqa: F401
import io  # noqa: F401
import json
import re
import sys
from pathlib import Path

from . import config, puntos, textos
from .errores import ArchivoError, ConfigError, ExtensionError, NoAplica
from .nucleo import modelo

HERE = Path(__file__).resolve().parent

# Lo que cambia de una instalación a otra (CONTRATO §3.2, [directorio]); se lee al importar el módulo.
PREFIJO = config.valor("directorio.prefijo_grupo")
GRUPO_PILOTO_MM = config.valor("directorio.piloto.grupo_area_colectivo")
DOBLE_SAM = re.compile(r"^" + re.escape(config.valor("directorio.piloto.prefijo_doble")) + r"[a-z0-9-]+$")


_AYUDA_SOMBRA = "piloto: dobles + el grupo del piloto"


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


def __getattr__(nombre):
    # El script que lee el estado vivo lo trae el proveedor de directorio (con la configuración de la instalación).
    if nombre == "_LEER_ESTADO_TPL":
        texto = getattr(puntos.proveedor("directorio"), "LEER_ESTADO_TPL", None)
        if texto is not None:
            return texto
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")


def __dir__():
    return sorted(set(globals()) | {"_LEER_ESTADO_TPL"})


def _directorio():
    """El proveedor de `directorio` configurado, con la capacidad `grupos` (`NoAplica` si no la tiene)."""
    prov = puntos.proveedor("directorio")
    if not getattr(prov, "administra_grupos", False):
        raise NoAplica("archivo.directorio", "grupos", puntos.nombre_configurado("directorio"))
    return puntos.exigir("directorio", prov, "grupos")


def _fallo_del_proveedor(exc):
    """`True` si `exc` es el fallo de un script o del transporte de un proveedor (lleva `codigo` y `error`)."""
    return (isinstance(exc, ArchivoError) and not isinstance(exc, (NoAplica, ConfigError, ExtensionError))
            and getattr(exc, "codigo", None) is not None)


def _leer_estado_actual(sams_a_resolver):
    """Estado VIVO del directorio en una sola corrida (SOLO lectura): los grupos de lectura existentes (SID + miembros
    por DN) y el DN de cada SAM que participa del plan (para comparar `member`, que son DN, contra `DesiredUsers`,
    que son SAM)."""
    try:
        return _directorio().estado_grupos(list(sams_a_resolver))
    except ArchivoError as exc:
        if _fallo_del_proveedor(exc):
            sys.exit(f"grupos.py: no pude leer el estado de AD (rc={exc.codigo}): {exc.error}")
        raise


# --------------------------------------------------------------------------------------
# Calculo del estado DESEADO (puro: padron + buckets.json + modelo -> {grupo: [miembros]})
# --------------------------------------------------------------------------------------

def construir_objetivo(padron, buckets, sombra):
    """{"<prefijo><id>": [miembro, ...]} completo -- reales o dobles según `sombra`. En sombra suma además el grupo
    del piloto con los dobles de TODOS los mandos medios (no solo los de algún bucket puntual: en producción esa ACE
    la lleva el grupo del área colectivo, que ya existe, no uno por-bucket).

    Toda persona ACTIVA que no es de dirección del padrón tiene su grupo aunque todavía no tenga mail archivado: así
    el grupo nace con el alta (padrón -> grupos) y la ingesta le pone la ACE a su primer bucket sola. Sin esto el grupo
    nacía recién cuando ya había mail suyo, que mientras tanto quedaba solo para quien lee la raíz y la ingesta avisaba
    en cada corrida que traía uno."""
    objetivo = {}
    activos = [[sam] for sam, p in padron["_personas"].items() if p.get("activo")]
    for identidades in [b["identidades"] for b in buckets] + activos:
        for grupo in modelo.grupos_de_bucket(identidades, padron):
            if grupo in objetivo:
                continue
            identidad = grupo[len(PREFIJO):]
            objetivo[grupo] = modelo.miembros_grupo(identidad, sombra, padron)
    if sombra:
        dobles = padron.get("dobles", {})
        mandos = modelo.identidades_con_rol(modelo.ROL_MANDO_MEDIO, padron)
        objetivo[GRUPO_PILOTO_MM] = sorted({dobles[s] for s in mandos if s in dobles})
    return objetivo


def _descripcion(grupo):
    if grupo == GRUPO_PILOTO_MM:
        return textos.t("grupos.descripcion_piloto")
    return textos.t("grupos.descripcion_identidad", identidad=grupo[len(PREFIJO):])


def _lista(x):
    """ConvertTo-Json de PowerShell 5.1 desarma los arreglos de UN elemento: un solo grupo o un solo usuario llega
    como un dict suelto."""
    if x is None:
        return []
    if isinstance(x, (str, dict)):
        return [x]
    return list(x)


def _miembros(x):
    """`Members` de un grupo tal como lo deja ConvertTo-Json de PowerShell 5.1 (el `@($_.member)` de una propiedad
    calculada no sobrevive como arreglo): 0 miembros -> `{}`, 1 -> el DN como string (`set()` de ese string daba sus
    caracteres: "bajas: 23 miembros" en el grupo del piloto), 2 o más -> `{"value": [DN, ...], "Count": n}`.
    Devuelve siempre la lista de DN."""
    if isinstance(x, dict):
        x = x.get("value")
    if x is None:
        return []
    if isinstance(x, str):
        return [x]
    return [dn for dn in x if isinstance(dn, str)]


def armar_plan(objetivo, estado_ad, sombra, dobles=None):
    """Combina el estado DESEADO (`objetivo`) con el estado VIVO leído (`estado_ad`) en el `Groups[]` que espera el
    script de grupos, y un diff legible para humanos.
    `dobles` = {sam real: doble} del padrón: un doble que falta en el directorio va a `CreateTestUsers` (el script lo
    crea DESHABILITADO y sin clave, solo para ser miembro en sombra). Nunca se crea una cuenta que no sea un doble
    declarado con el prefijo de pruebas."""
    dn_de = {u["Sam"]: u["DN"] for u in _lista(estado_ad.get("Usuarios")) if u.get("DN")}
    grupos_actuales = {g["SamAccountName"]: g for g in _lista(estado_ad.get("Groups"))}
    hace_de = {d: real for real, d in (dobles or {}).items() if DOBLE_SAM.match(d or "")}
    deseados_todos = {s for miembros in objetivo.values() for s in miembros}
    crear = sorted(s for s in deseados_todos if s not in dn_de and s in hace_de) if sombra else []
    plan_groups, diffs = [], []
    for grupo, deseados in sorted(objetivo.items()):
        sin_cuenta = sorted(s for s in deseados if s not in dn_de and s not in crear)
        actual = grupos_actuales.get(grupo)
        if actual is None:
            plan_groups.append({"Sam": grupo, "SID": None, "Create": True, "BeforeMembers": None,
                               "DesiredUsers": sorted(deseados), "Description": _descripcion(grupo)})
            diffs.append({"grupo": grupo, "accion": "CREAR", "altas": sorted(deseados),
                         "bajas": [], "sin_cuenta_en_ad": sin_cuenta})
            continue
        actuales_dn = set(_miembros(actual.get("Members")))
        dn_deseados = {dn_de[s] for s in deseados if s in dn_de}
        altas = sorted(s for s in deseados if s in dn_de and dn_de[s] not in actuales_dn)
        bajas = sorted(dn for dn in actuales_dn if dn not in dn_deseados)
        plan_groups.append({"Sam": grupo, "SID": actual["SID"], "Create": False,
                           "BeforeMembers": sorted(actuales_dn), "DesiredUsers": sorted(deseados),
                           "Description": _descripcion(grupo)})
        if altas or bajas or sin_cuenta:
            diffs.append({"grupo": grupo, "accion": "RECONCILIAR", "altas": altas,
                         "bajas": bajas, "sin_cuenta_en_ad": sin_cuenta})
    plan = {"Schema": 1, "Sombra": sombra, "Groups": plan_groups,
            "CreateTestUsers": [{"Sam": s, "Description": textos.t("grupos.descripcion_doble", hace_de=hace_de[s])}
                                for s in crear]}
    if crear:
        diffs.insert(0, {"grupo": "(usuarios)", "accion": "CREAR DOBLES DESHABILITADOS", "altas": crear,
                         "bajas": [], "sin_cuenta_en_ad": []})
    return plan, diffs


def _imprimir_diff(diffs):
    if not diffs:
        print("sin cambios: AD ya refleja el padrón + buckets.json")
        return
    for d in diffs:
        print(f"- {d['grupo']}: {d['accion']}")
        if d["altas"]:
            print(f"    altas: {', '.join(d['altas'])}")
        if d["bajas"]:
            print(f"    bajas: {len(d['bajas'])} miembro(s) (DN en el plan)")
        if d["sin_cuenta_en_ad"]:
            print(f"    SIN CUENTA EN AD, no se puede sumar: {', '.join(d['sin_cuenta_en_ad'])}")


# --------------------------------------------------------------------------------------
# Despacho (el UNICO lugar que puede escribir: el script del proveedor de directorio)
# --------------------------------------------------------------------------------------

def _correr_ps1(plan, aplicar):
    codigo, salida, error = _directorio().ejecutar_plan_grupos(plan, aplicar)
    resultado = {"Plan": plan, "ExitCode": codigo, "Error": error}
    if codigo == 0:
        resultado["Resultado"] = json.loads(salida)
    else:
        resultado["Salida"] = salida
    return resultado


def cmd_ensayo(a):
    _directorio()
    padron = modelo.cargar_padron(a.padron)
    with open(a.buckets, encoding="utf-8") as fh:
        buckets = json.load(fh)
    objetivo = construir_objetivo(padron, buckets, a.sombra)
    sams = {s for miembros in objetivo.values() for s in miembros}
    estado_ad = _leer_estado_actual(sams)
    plan, diffs = armar_plan(objetivo, estado_ad, a.sombra, padron.get("dobles", {}))
    _imprimir_diff(diffs)

    resultado = _correr_ps1(plan, aplicar=False)
    ruta_plan = Path(a.plan)
    ruta_huella = ruta_plan.with_name(ruta_plan.stem + "_ensayo.json")
    ruta_plan.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta_plan, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
    with open(ruta_huella, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(resultado, fh, ensure_ascii=False, indent=1)
    if resultado["ExitCode"] != 0:
        print(f"\nEl .ps1 en modo Ensayar (sin -Aplicar, cero escritura) devolvió error: "
              f"{resultado['Error'].strip()}")
        return resultado["ExitCode"]
    print(f"\nENSAYO ok (sin escribir nada): plan en {ruta_plan}, huella en {ruta_huella}.")
    print("Repetir con `aplicar --plan <ese mismo archivo>` para escribir.")
    return 0


def cmd_aplicar(a):
    ruta_plan = Path(a.plan)
    with open(ruta_plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    ruta_huella = ruta_plan.with_name(ruta_plan.stem + "_ensayo.json")
    if not ruta_huella.is_file():
        sys.exit(f"grupos.py: falta la huella del ensayo ({ruta_huella}); corré `ensayo` primero.")
    huella = json.loads(ruta_huella.read_text(encoding="utf-8"))
    if huella.get("Plan") != plan or huella.get("ExitCode") != 0:
        sys.exit("grupos.py: la huella no corresponde a un ensayo EXITOSO de este MISMO plan "
                 "(¿cambió el padrón/buckets.json después de ensayar? repetí `ensayo`).")
    ruta_evidencia = ruta_plan.with_name(ruta_plan.stem + "_aplicar.json")
    if ruta_evidencia.exists():
        sys.exit(f"grupos.py: ya hay evidencia de un intento de aplicación ({ruta_evidencia}); "
                 "reconciliar a mano antes de repetir.")
    resultado = _correr_ps1(plan, aplicar=True)
    with open(ruta_evidencia, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(resultado, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in resultado.items() if k != "Plan"}, ensure_ascii=False, indent=1))
    return resultado["ExitCode"]


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ensayo", help="lee AD, arma el plan, corre el .ps1 SIN -Aplicar (huella)")
    p.add_argument("--padron", required=True)
    p.add_argument("--buckets", required=True)
    p.add_argument("--sombra", action="store_true", help=_texto("grupos.ayuda_sombra", _AYUDA_SOMBRA))
    p.add_argument("--plan", required=True, help="ruta donde escribir el plan y su huella")

    p = sub.add_parser("aplicar", help="exige la huella de un ensayo exitoso y corre el .ps1 CON -Aplicar")
    p.add_argument("--plan", required=True, help="el mismo archivo que escribió `ensayo`")

    a = ap.parse_args()
    return {"ensayo": cmd_ensayo, "aplicar": cmd_aplicar}[a.cmd](a)


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())
