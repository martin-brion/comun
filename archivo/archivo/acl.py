r"""acl.py - los permisos de lectura del archivo de correo: la raíz, las áreas y UNA ACE de lectura heredable por grupo
en cada bucket.

Cada bucket es una carpeta INDEPENDIENTE con una sola ACE propia (los archivos de adentro heredan, nunca tienen ACE
propia), así que ni ensayar ni aplicar necesitan bajar a los archivos: alcanza con la DACL de cada carpeta del plan,
leída en UNA corrida del lado del servidor de archivos.

Cinco subcomandos:
    plan       PURO (padrón + buckets.json -> `plan_acl.json` con hash). Sin tocar el directorio ni el servidor de
               archivos: los grupos van por NOMBRE, no por SID; eso lo resuelve el script del proveedor de permisos.
    ensayar    sube el plan y lo corre en modo Ensayar (SOLO LECTURA: cero escritura) -- UNA corrida lee la DACL de
               TODAS las carpetas del plan y arma el diff. Escribe la huella (`*_ensayo.json`).
    aplicar    exige la huella de un ensayo EXITOSO del MISMO plan; corre en modo Aplicar: respaldo de la DACL ANTES
               de tocar nada, concede por SID solo lo que falta (idempotente), relee y verifica. Rehúsa si ya hay
               evidencia de un intento previo.
    verificar  como ensayar pero sin escribir huella nueva: solo informa qué falta HOY.
    bootstrap  una sola vez: crea la raíz con la DACL protegida y sus subcarpetas (sin --aplicar: ensayo). Los cuatro
               de arriba solo AGREGAN ACE, no crean carpetas ni cortan herencia.

Uso:
    python -m archivo acl bootstrap [--aplicar] [--evidencia <json>]
    python -m archivo acl plan --padron <padron_correo.json> --buckets <buckets.json> [--sombra] --salida <plan_acl.json>
    python -m archivo acl ensayar --plan <plan_acl.json>
    python -m archivo acl aplicar --plan <plan_acl.json>
    python -m archivo acl verificar --plan <plan_acl.json>
"""
import argparse
import base64  # noqa: F401  (R1: el módulo en uso tenía estos nombres; algo de la instalación puede leerlos)
import contextlib  # noqa: F401
import hashlib
import io  # noqa: F401
import json
import sys
from pathlib import Path

from . import config, puntos, textos
from .errores import ArchivoError, ConfigError, ExtensionError, NoAplica
from .nucleo import modelo

HERE = Path(__file__).resolve().parent

# Máscaras de FileSystemRights (NTFS): lectura y ejecución, modificar, control total. Un proveedor que no es NTFS las
# traduce.
READ, MODIFY, FULL = 131241, 197055, 2032127

HEREDABLE = "ContainerInherit,ObjectInherit"     # (OI)(CI): la carpeta y todo lo de abajo
SOLO_ESTA_CARPETA = "None"                       # "solo esta carpeta": no propaga

# Lo que cambia de una instalación a otra (CONTRATO §3.2); se lee al importar el módulo y sin configuración da None.
PREFIJO_BUCKET = config.valor("directorio.prefijo_grupo")
GRUPO_PILOTO_MM = config.valor("directorio.piloto.grupo_area_colectivo")
RUTA_RAIZ_REMOTA = config.valor("permisos.servidor.raiz_subida", None)

_SUBIDA_FALLIDA = "acl.py: falló subiendo el plan (rc={rc})."


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


def _permisos(capacidad):
    """El proveedor de `permisos` configurado, con la capacidad pedida (`NoAplica` si no la tiene)."""
    prov = puntos.proveedor("permisos")
    return puntos.exigir("permisos", prov, capacidad)


# --------------------------------------------------------------------------------------
# plan(): PURO -- ni directorio ni servidor de archivos. Lo único que ejercitan las pruebas del plan.
# --------------------------------------------------------------------------------------

def _ace(grupo, mascara, herencia):
    return {"grupo": grupo, "mascara": mascara, "herencia": herencia}


def construir_plan(padron, buckets, sombra, vistas=None):
    r"""Plan de ACL completo, SIMBOLICO por nombre de grupo (la resolución nombre->SID es de `ensayar`/`aplicar`, que
    sí tocan el directorio): {"sombra", "raiz", "estructurales", "areas", "buckets"}, cada bloque {"ruta" (relativa a
    la raíz del archivo, "" = la raíz misma), "aces": [{"grupo", "mascara", "herencia"}]}.

    - `raiz`: la base heredada (`permisos.base_raiz`, en ese orden): administradores y sistema con control total,
      y lo que la instalación quiera, más lectura "solo esta carpeta" para quien puede LISTAR (`principal_listar`),
      únicamente para poder listar: el contenido lo siguen dando los buckets.
    - `estructurales`: el mismo "solo esta carpeta" de `principal_listar`, repetido en `store`, `_indice`, `_vistas`
      (así se puede atravesarlas sin heredar lectura recursiva).
    - `areas`: la ACE COLECTIVA (`directorio.grupo_area.colectivo` en producción, el grupo del piloto en sombra)
      sobre `store\colectivo` y `_indice\colectivo`.
    - `buckets`: una ACE de lectura heredable por cada grupo de lectura del bucket (`grupos_de_bucket`, la MISMA
      función que usa `grupos.py`: nunca se recalculan las reglas dos veces).
    """
    if sombra:
        grupo_colectivo = GRUPO_PILOTO_MM
        if not grupo_colectivo:
            raise ConfigError("Falta la clave de configuración directorio.piloto.grupo_area_colectivo (hace falta "
                              "con --sombra)")
    else:
        grupo_colectivo = config.valor("directorio.grupo_area.colectivo")
    listar = config.valor("permisos.principal_listar")
    raiz = {"ruta": "", "aces": [_ace(a["grupo"], a["mascara"], a["herencia"])
                                 for a in config.valor("permisos.base_raiz")]}
    estructurales = [
        {"ruta": carpeta, "aces": [_ace(listar, READ, SOLO_ESTA_CARPETA)]}
        for carpeta in ("store", "_indice", "_vistas")
    ]
    areas = [
        {"ruta": "store\\colectivo", "aces": [_ace(grupo_colectivo, READ, HEREDABLE)]},
        {"ruta": "_indice\\colectivo", "aces": [_ace(grupo_colectivo, READ, HEREDABLE)]},
    ]
    planes_bucket = []
    for b in sorted(buckets, key=lambda x: (x["area"], x["bucket"])):
        grupos = modelo.grupos_de_bucket(b["identidades"], padron)
        planes_bucket.append({
            "bucket": b["bucket"], "area": b["area"],
            "ruta": f"store\\{b['area']}\\{b['bucket']}",
            "aces": [_ace(g, READ, HEREDABLE) for g in grupos],
        })
    plan = {"sombra": sombra, "raiz": raiz, "estructurales": estructurales, "areas": areas,
            "buckets": planes_bucket}
    if vistas:
        # `vistas.json` de vistas.py: la vista de cada SAM la lee su cuenta (el doble en sombra, la de producción si no).
        # Sin este bloque `_vistas\<SAM>` hereda solo la base.
        plan["vistas"] = [{"ruta": "_vistas\\" + v["sam"], "aces": [_ace(v["cuenta_acl"], READ, HEREDABLE)]}
                          for v in sorted(vistas.get("vistas", []), key=lambda x: x["sam"]) if v.get("cuenta_acl")]
    return plan


def _hash(obj):
    canonico = json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def cmd_plan(a):
    padron = modelo.cargar_padron(a.padron)
    with open(a.buckets, encoding="utf-8") as fh:
        buckets = json.load(fh)
    vistas = json.loads(Path(a.vistas).read_text(encoding="utf-8")) if a.vistas else None
    plan = construir_plan(padron, buckets, a.sombra, vistas)
    plan["hash"] = _hash(plan)
    ruta = Path(a.salida)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
    total_aces = (len(plan["raiz"]["aces"])
                 + sum(len(e["aces"]) for e in plan["estructurales"])
                 + sum(len(e["aces"]) for e in plan["areas"])
                 + sum(len(e["aces"]) for e in plan["buckets"])
                 + sum(len(e["aces"]) for e in plan.get("vistas", [])))
    print(f"OK -- {ruta}: {len(plan['buckets'])} bucket(s), {total_aces} ACE en total "
          f"(sombra={a.sombra}, hash {plan['hash'][:12]}...)")
    return 0


# --------------------------------------------------------------------------------------
# ensayar / aplicar / verificar -- tocan el directorio y el servidor de archivos (por el proveedor de permisos)
# --------------------------------------------------------------------------------------

def _correr_ps1(ruta_plan, plan_sha256, modo):
    """Sube el plan y corre el script del proveedor de permisos. Devuelve el resultado con la forma de `acl`
    (CONTRATO §5.11): {"Modo", "ExitCode", "Error", "Resultado" | "Salida"}."""
    codigo, salida, error = _permisos("plan").correr_plan(Path(ruta_plan), plan_sha256, modo)
    resultado = {"Modo": modo, "ExitCode": codigo, "Error": error}
    if codigo == 0:
        resultado["Resultado"] = json.loads(salida)
    else:
        resultado["Salida"] = salida
    return resultado


def _subir_y_correr(a, modo):
    r"""Sube el plan a `_acl\` y lo corre. Devuelve (plan, resultado). El script recibe el SHA-256 de los BYTES
    subidos (no el `hash` interno del plan, que es un hash de contenido canónico en Python -- replicarlo del otro
    lado letra por letra sería frágil; verificar los bytes tal cual se subieron es simple y no depende de que las
    dos serializaciones JSON coincidan)."""
    ruta_plan = Path(a.plan)
    plan_bytes = ruta_plan.read_bytes()
    plan = json.loads(plan_bytes)
    sha256 = hashlib.sha256(plan_bytes).hexdigest()
    try:
        resultado = _correr_ps1(ruta_plan, sha256, modo)
    except ArchivoError as exc:
        if getattr(exc, "etapa", None) == "subida":
            sys.exit(_texto("acl.subida_fallo", _SUBIDA_FALLIDA, rc=exc.codigo))
        raise
    return plan, resultado


def _imprimir_diagnostico(resultado):
    r = resultado.get("Resultado")
    if not r:
        print(f"error (ExitCode {resultado['ExitCode']}): {resultado.get('Error', '').strip()}")
        return
    if r.get("Mode") == "Aplicar":   # otra forma: Applied/Backup/Cambios (rama Aplicar del script)
        print(f"Aplicar: {r.get('Cambios', 0)} ACE agregada(s) · respaldo previo {r.get('Backup') or '-'} · "
              f"releído: {sum(1 for d in r.get('Diagnostico', []) if d.get('Faltan'))} carpeta(s) con algo pendiente")
    else:
        print(f"{r['Mode']}: {r['Bloques']} carpeta(s) del plan, {r['ConFaltantes']} con algo pendiente.")
    for d in r.get("Diagnostico", []):
        if not d.get("Existe", True):
            print(f"  ! NO EXISTE la carpeta: {d['Ruta'] or '(raíz)'} -- faltan: {', '.join(d['Faltan'])}")
        elif d.get("Faltan"):
            print(f"  - {d['Ruta'] or '(raíz)'}: falta(n) {', '.join(d['Faltan'])}")


def cmd_ensayar(a):
    plan, resultado = _subir_y_correr(a, "Ensayar")
    _imprimir_diagnostico(resultado)
    ruta_plan = Path(a.plan)
    ruta_huella = ruta_plan.with_name(ruta_plan.stem + "_ensayo.json")
    with open(ruta_huella, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"PlanHash": plan.get("hash"), **resultado}, fh, ensure_ascii=False, indent=1)
    if resultado["ExitCode"] != 0:
        return resultado["ExitCode"]
    print(f"\nENSAYO ok (sin escribir nada). Huella: {ruta_huella}")
    print("Repetir con `aplicar --plan <este mismo archivo>` para escribir.")
    return 0


def cmd_verificar(a):
    _, resultado = _subir_y_correr(a, "Verificar")
    _imprimir_diagnostico(resultado)
    return resultado["ExitCode"]


def cmd_aplicar(a):
    ruta_plan = Path(a.plan)
    plan_actual = json.loads(ruta_plan.read_bytes())
    ruta_huella = ruta_plan.with_name(ruta_plan.stem + "_ensayo.json")
    if not ruta_huella.is_file():
        sys.exit(f"acl.py: falta la huella del ensayo ({ruta_huella}); corré `ensayar` primero.")
    huella = json.loads(ruta_huella.read_text(encoding="utf-8"))
    if huella.get("PlanHash") != plan_actual.get("hash") or huella.get("ExitCode") != 0:
        sys.exit("acl.py: la huella no corresponde a un ensayo EXITOSO de este MISMO plan "
                 "(¿se regeneró el plan después de ensayar? repetí `ensayar`).")
    ruta_evidencia = ruta_plan.with_name(ruta_plan.stem + "_aplicar.json")
    if ruta_evidencia.exists():
        sys.exit(f"acl.py: ya hay evidencia de un intento de aplicación ({ruta_evidencia}); "
                 "reconciliar a mano (`verificar`) antes de repetir.")
    _, resultado = _subir_y_correr(a, "Aplicar")
    with open(ruta_evidencia, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(resultado, fh, ensure_ascii=False, indent=1)
    _imprimir_diagnostico(resultado)
    return resultado["ExitCode"]


def cmd_bootstrap(a):
    r"""Crea la raíz del archivo con la DACL PROTEGIDA (sistema, administradores y el grupo de administradores del
    archivo) y sus subcarpetas, con el script del proveedor de permisos. Sin --aplicar: solo lectura (qué falta, qué
    herencia se corta, si la cuenta que corre conserva el acceso). `aplicar` de este mismo módulo pone después el
    resto de la base."""
    prov = _permisos("bootstrap")
    try:
        r = prov.bootstrap(a.aplicar, a.evidencia)
    except ArchivoError as exc:
        if isinstance(exc, (NoAplica, ConfigError, ExtensionError)) or getattr(exc, "codigo", None) is None:
            raise
        print(f"error (ExitCode {exc.codigo}): {exc.error}")
        return exc.codigo
    if r.get("Mode") == "Ensayar":
        print(f"raíz {r['Raiz']}: {'existe' if r['Existe'] else 'NO existe'}"
              + (f" (protegida: {r['Protegida']})" if r["Existe"] else ""))
        print(f"  carpetas a crear: {', '.join(r['Faltan']) or '-'}")
        print(f"  base que queda (control total): {', '.join(r['BaseQueQueda'])}")
        print(f"  herencia de {config.valor('permisos.servidor.padre_local')} que NO pasa a la raíz: "
              f"{'; '.join(r['HerenciaQueSeCorta']) or '-'}")
        print(f"  corre como {r['CuentaQueCorre']} · conserva el acceso: {r['ConservaAcceso']}")
        print("ENSAYO (sin escribir). Para aplicar: bootstrap --aplicar")
    else:
        print(f"OK (releído): raíz {'creada' if r['Creada'] else 'ya existía, protegida'} · "
              f"{len(r['Subcarpetas'])} subcarpetas · ACE: "
              + ", ".join(f"{x['Quien']} {x['Derechos']}" for x in r["Reglas"]))
    return 0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="padrón + buckets.json -> plan_acl.json (puro, sin tocar AD)")
    p.add_argument("--padron", required=True)
    p.add_argument("--buckets", required=True)
    p.add_argument("--sombra", action="store_true")
    p.add_argument("--salida", required=True)
    p.add_argument("--vistas", help="vistas.json de vistas.py: ACE de cada _vistas/<SAM> (después de publicar)")

    p = sub.add_parser("ensayar", help="sube el plan y lo corre en modo Ensayar (solo lectura)")
    p.add_argument("--plan", required=True)

    p = sub.add_parser("aplicar", help="exige huella de un ensayo exitoso; escribe de verdad")
    p.add_argument("--plan", required=True)

    p = sub.add_parser("verificar", help="como ensayar, sin escribir huella nueva")
    p.add_argument("--plan", required=True)

    p = sub.add_parser("bootstrap", help="crea la raíz con DACL protegida y sus subcarpetas (sin --aplicar: ensayo)")
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--evidencia", help="JSON donde guardar el resultado (la carpeta de trabajo del lote)")

    a = ap.parse_args()
    return {"plan": cmd_plan, "ensayar": cmd_ensayar, "aplicar": cmd_aplicar,
            "verificar": cmd_verificar, "bootstrap": cmd_bootstrap}[a.cmd](a)


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())
