r"""acl_smb.py - ACL de los buckets y vistas NUEVOS por SMB, sin PowerShell remoto (la ingesta viva en un servidor Linux).

`acl.py` aplica el plan completo en el servidor de archivos por el script de su proveedor de permisos. La ingesta viva
corre con una cuenta de servicio que tiene Modificar + cambiar permisos SOLO bajo `store`, `_indice`, `_vistas`,
`_cuarentena` y `_log`: para las pocas carpetas nuevas de cada día pone las MISMAS ACE que pondría `acl.py`, por SMB:

  - El plan sale de `acl.construir_plan` (casa única, que a su vez usa `nucleo.modelo.grupos_de_bucket`): de él se
    toman solo los bloques `buckets` y `vistas`. La raíz, las estructurales y las áreas ya están puestas (y la
    cuenta de servicio no puede tocar la raíz).
  - Nombre -> SID con `rpcclient lookupnames` (paquete smbclient), con la misma cuenta. Un grupo que no existe en el
    directorio (identidad sin su grupo de lectura: falta correr `grupos`) NO se agrega: el bucket queda leído por
    quien lee la raíz (y el área colectiva si es colectivo) por herencia -- fail-closed -- y la identidad vuelve en
    `sin_grupo` para el aviso.
  - Lee la DACL con `smbcacls --numeric`, agrega solo lo que falta (`--add`, `--propagate-inheritance` por si la
    carpeta ya tenía archivos de una corrida cortada) y RELEE: si la relectura no ve la ACE, error.
  - Los archivos heredan: nunca se pone una ACE por archivo. Por eso `ingesta_viva` llama acá ANTES de escribir el
    primer `.eml` de un bucket nuevo.

El cliente (`ClienteSMB`, `parsear_dacl`, `mascara_smb`, `flags_smb`) es del plugin `ad` y este módulo lo reexporta
con los nombres de siempre. Lo abre el punto `permisos` (`abrir_cliente`): con `ninguno` no hay cliente y este verbo
sale con `NoAplica`.

Credencial: un archivo de autenticación de Samba (`username=`/`password=`/`domain=`, 600) que arma quien llama y borra
al terminar: la clave nunca va en argv.

Uso suelto (en el servidor, con el montaje y la credencial; ensayo por defecto):
    python -m archivo acl-smb --padron padron_correo.json --buckets buckets.json [--vistas vistas.json] [--sombra] \
        --authfile <archivo 600> [--aplicar]
"""
import argparse
import json
import re  # noqa: F401  (R1: nombres que tenía el módulo en uso)
import subprocess  # noqa: F401
import sys
import types
from pathlib import Path

from . import acl, config, puntos
from .errores import NoAplica
from .nucleo import modelo

HERE = Path(__file__).resolve().parent

# Lo que cambia de una instalación a otra (CONTRATO §3.2, [permisos]); se lee al importar y sin configuración da None.
SERVIDOR = config.valor("permisos.smb.servidor", None)
SHARE = config.valor("permisos.smb.share", None)
RAIZ_EN_SHARE = config.valor("permisos.smb.raiz", None)

# Bits de una ACE (MS-DTYP 2.4.4.1/2.4.4.2).
OI, CI, NP, IO, HEREDADA = 0x01, 0x02, 0x04, 0x08, 0x10
SINCRONIZAR = 0x00100000      # icacls (lectura) escribe lectura + SYNCHRONIZE: 0x1200a9; se escribe igual

#: Los nombres del cliente, que viven en el plugin `ad` (`plugins/ad/smb_cliente.py`) y se reexportan al pedirlos.
_DEL_CLIENTE = ("ClienteSMB", "parsear_dacl", "mascara_smb", "flags_smb", "_FLAGS", "_MASCARAS_NOMBRADAS", "_RE_LOOKUP")


def __getattr__(nombre):
    if nombre in _DEL_CLIENTE:
        from .plugins.ad import smb_cliente
        return getattr(smb_cliente, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")


def __dir__():
    return sorted(set(globals()) | set(_DEL_CLIENTE))


# --------------------------------------------------------------------------------------
# Plan: SOLO los bloques nuevos de la corrida, del plan de acl.py
# --------------------------------------------------------------------------------------

def bloques_nuevos(padron, buckets, sombra, vistas=None):
    """[{"ruta", "aces"}] de los buckets (y vistas) dados, tomados TAL CUAL de `acl.construir_plan`."""
    plan = acl.construir_plan(padron, buckets, sombra, vistas)
    return [{"ruta": b["ruta"], "aces": b["aces"]} for b in plan["buckets"] + plan.get("vistas", [])]


def tiene_ace(aces, sid, mascara, herencia):
    """Mismo criterio que `TieneACE` del script de `acl`: SID, Allow, la máscara incluida y la herencia OI|CI."""
    for a in aces:
        if a["sid"] != sid or not a["permitido"] or (a["mascara"] & int(mascara)) != int(mascara):
            continue
        if herencia == acl.HEREDABLE and (a["flags"] & (OI | CI)) != (OI | CI):
            continue
        if herencia != acl.HEREDABLE and (a["flags"] & (OI | CI)):
            continue
        return True
    return False


# --------------------------------------------------------------------------------------
# Asegurar: leer -> agregar lo que falta -> releer
# --------------------------------------------------------------------------------------

def asegurar(bloques, cliente, aplicar=True):
    """Para cada bloque {"ruta", "aces"}: resuelve cada grupo, lee la DACL, agrega lo que falta (con `aplicar`) y
    relee. Devuelve {"carpetas", "agregadas", "faltan" (ensayo), "sin_grupo": [cuenta...]}; RuntimeError si
    después de agregar la relectura no ve una ACE."""
    out = {"carpetas": 0, "agregadas": 0, "faltan": [], "sin_grupo": []}
    for b in bloques:
        out["carpetas"] += 1
        pedidas = []
        for ace in b["aces"]:
            r = cliente.resolver(ace["grupo"])
            if r is None:
                if ace["grupo"] not in out["sin_grupo"]:
                    out["sin_grupo"].append(ace["grupo"])
                continue
            pedidas.append((ace, r[0]))
        if not pedidas:
            continue
        dacl = cliente.leer_dacl(b["ruta"])
        faltan = [(ace, sid) for ace, sid in pedidas if not tiene_ace(dacl, sid, ace["mascara"], ace["herencia"])]
        if not faltan:
            continue
        if not aplicar:
            out["faltan"].extend({"ruta": b["ruta"], "grupo": ace["grupo"]} for ace, _ in faltan)
            continue
        for ace, sid in faltan:
            cliente.agregar(b["ruta"], sid, ace["mascara"], ace["herencia"])
            out["agregadas"] += 1
        dacl = cliente.leer_dacl(b["ruta"])
        siguen = [ace["grupo"] for ace, sid in faltan if not tiene_ace(dacl, sid, ace["mascara"], ace["herencia"])]
        if siguen:
            raise RuntimeError(f"apliqué la ACL de {b['ruta']} pero la relectura no ve: {', '.join(siguen)}")
    return out


def identidad_de_grupo(nombre):
    """`<prefijo>ACS` -> `ACS` (para el aviso de identidades sin grupo); una cuenta de vista queda tal cual."""
    return nombre[len(acl.PREFIJO_BUCKET):] if nombre.startswith(acl.PREFIJO_BUCKET) else nombre


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--padron", required=True)
    ap.add_argument("--buckets", required=True, help="buckets.json (solo los que hay que asegurar)")
    ap.add_argument("--vistas", help="vistas.json (solo las vistas nuevas)")
    ap.add_argument("--sombra", action="store_true")
    ap.add_argument("--authfile", required=True, help="archivo de autenticación de Samba (600)")
    ap.add_argument("--servidor", default=SERVIDOR)
    ap.add_argument("--share", default=SHARE)
    ap.add_argument("--aplicar", action="store_true", help="agrega lo que falta (default: ensayo, solo lee)")
    a = ap.parse_args()
    permisos = puntos.proveedor("permisos")
    padron = modelo.cargar_padron(a.padron)
    buckets = json.loads(Path(a.buckets).read_text(encoding="utf-8"))
    vistas = json.loads(Path(a.vistas).read_text(encoding="utf-8")) if a.vistas else None
    opciones = types.SimpleNamespace(authfile=a.authfile, smb_servidor=a.servidor, smb_share=a.share, smb_raiz=None)
    with permisos.abrir_cliente(opciones) as cliente:
        if cliente is None:        # el proveedor no tiene permisos que poner por SMB (`ninguno`)
            raise NoAplica("archivo.permisos", "cliente", puntos.nombre_configurado("permisos"))
        r = asegurar(bloques_nuevos(padron, buckets, a.sombra, vistas), cliente, aplicar=a.aplicar)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 1 if (r["faltan"] or r["sin_grupo"]) else 0


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())
