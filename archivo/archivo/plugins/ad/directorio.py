"""ad.directorio: el proveedor de `archivo.directorio/1` para Active Directory (CONTRATO §2.3).

Los grupos de lectura y quién está adentro: `estado_grupos` lee el estado VIVO (solo `Get-*`), `ejecutar_plan_grupos`
corre el script que crea los grupos y concilia la membresía exacta, y `cuenta_servicio` da de alta la cuenta de la
ingesta. Todo por el transporte (`archivo.transporte`, nivel `"directorio"`); sin transporte registrado, `NoAplica`.

El motor arma el plan y la huella (`archivo.grupos`); este módulo solo lee y ejecuta.

Importarlo no tiene efectos: no lee configuración ni secretos, no abre archivos ni red.
"""
import base64
import json
import re

from ... import config, plantillas, transporte
from ...errores import ConfigError
from . import permisos

nombre = "ad"
administra_grupos = True
capacidades = frozenset({"grupos", "cuenta_servicio"})

NIVEL = "directorio"
_RE_SAM = re.compile(r"^[A-Za-z0-9._-]+$")
_RE_PREFIJO = re.compile(r"^[A-Za-z0-9._-]+$")

#: El script que lee el estado vivo (solo lectura). `__SAMS_JSON__` lo reemplaza `estado_grupos` con los SAM.
PLANTILLA_ESTADO = r"""
Import-Module ActiveDirectory
$groupsOU = '{{s:directorio.ad.ou_grupos}}'
$grupos = @(Get-ADGroup -Filter "Name -like '{{d:directorio.prefijo_grupo}}*'" -SearchBase $groupsOU -Properties member |
    Select-Object SamAccountName,@{n='SID';e={$_.SID.Value}},@{n='Members';e={@($_.member)}})
$sams = ConvertFrom-Json '__SAMS_JSON__'
$usuarios = @($sams | ForEach-Object {
    # -Filter, no -Identity: con una identidad inexistente -Identity corta aunque diga SilentlyContinue
    $u = Get-ADUser -Filter "SamAccountName -eq '$_'"
    [pscustomobject]@{Sam=$_; DN=$(if ($u) { $u.DistinguishedName } else { $null })}
})
$out = [pscustomobject]@{Groups=$grupos; Usuarios=$usuarios}
$json = $out | ConvertTo-Json -Depth 6 -Compress
[regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
""".strip()


def __getattr__(clave):
    # El script de estado armado con la configuración vigente (con `__SAMS_JSON__` sin reemplazar): se arma al pedirlo,
    # no al importar.
    if clave == "LEER_ESTADO_TPL":
        return _armar_estado()
    raise AttributeError(clave)


def _armar_estado():
    prefijo = config.valor("directorio.prefijo_grupo")
    if not _RE_PREFIJO.match(prefijo):
        raise ConfigError("directorio.prefijo_grupo: solo letras, números, punto, guion y guion bajo (va dentro de un "
                          "filtro del directorio)")
    return plantillas.armar(PLANTILLA_ESTADO, nombre="directorio.estado_grupos")


def _lista(x):
    """`ConvertTo-Json` de PowerShell 5.1 desarma los arreglos de UN elemento: un solo grupo o un solo usuario llega
    como un dict suelto. Cero, uno o muchos dan siempre una lista."""
    if x is None:
        return []
    if isinstance(x, (str, dict)):
        return [x]
    return list(x)


def _miembros(x):
    """`Members` de un grupo tal como lo deja `ConvertTo-Json` de PowerShell 5.1: 0 miembros -> `{}`, 1 -> el DN
    como texto, 2 o más -> `{"value": [DN, ...], "Count": n}`. Devuelve siempre la lista de DN."""
    if isinstance(x, dict):
        x = x.get("value")
    if x is None:
        return []
    if isinstance(x, str):
        return [x]
    return [dn for dn in x if isinstance(dn, str)]


def estado_grupos(identidades):
    """El estado vivo del directorio en una sola corrida: los grupos de lectura existentes (SID y miembros por DN) y el
    DN de cada identidad que participa del plan. Solo lectura. Devuelve `{"Groups": [{"SamAccountName", "SID",
    "Members": [str]}], "Usuarios": [{"Sam", "DN"}]}`, con las listas ya normalizadas. Una identidad con caracteres
    fuera de `[A-Za-z0-9._-]`: `ValueError` (no se interpola). El directorio no responde: `FalloDeScript`."""
    identidades = list(identidades)
    for s in identidades:
        if not _RE_SAM.match(s):
            raise ValueError(f"SAM con caracteres fuera de lo esperado, no se interpola: {s!r}")
    sams_json = json.dumps(sorted(set(identidades))).replace("'", "''")
    script = _armar_estado().replace("__SAMS_JSON__", sams_json)
    codigo, salida, error = transporte.vigente().servidor_comando(NIVEL, script)
    if codigo != 0:
        raise permisos.FalloDeScript(f"no se pudo leer el estado del directorio (código {codigo})", codigo=codigo,
                                     error=error.strip())
    crudo = json.loads(salida)
    return {"Groups": [dict(g, Members=_miembros(g.get("Members"))) for g in _lista(crudo.get("Groups"))],
            "Usuarios": _lista(crudo.get("Usuarios"))}


def ejecutar_plan_grupos(plan, aplicar):
    """Corre el script de grupos con `plan`: sin `aplicar` solo lee y confirma que el plan no está corrido; con
    `aplicar` crea lo que falta, concilia la membresía exacta y relee. Devuelve `(codigo, salida, error)`."""
    prefijo = config.valor("directorio.prefijo_grupo")
    piloto = config.valor("directorio.piloto.prefijo_doble")
    if not _RE_PREFIJO.match(prefijo) or not _RE_PREFIJO.match(piloto):
        raise ConfigError("directorio.prefijo_grupo y directorio.piloto.prefijo_doble: solo letras, números, punto, "
                          "guion y guion bajo")
    carga = base64.b64encode(json.dumps(plan, ensure_ascii=True).encode()).decode()
    params = {"PlanB64": carga}
    if aplicar:
        params["Aplicar"] = True
    return permisos.correr(NIVEL, "grupos-correo", params)


def cuenta_servicio(aplicar, clave=None):
    """El estado, o el alta, de la cuenta de servicio de la ingesta. La clave (un secreto) llega solo con `aplicar` y
    viaja por el transporte como secreto, nunca en la línea de comandos. Ensayo: `{"Mode", "Writes", "Existe",
    "Cuenta", "Ou"}`; aplicar: `{"Mode", "Applied", "Cuenta"}`."""
    codigo, salida, error = permisos.correr(NIVEL, "svc-correo-ad", {"Aplicar": True} if aplicar else {},
                                            clave=clave if aplicar else None)
    if codigo != 0:
        raise permisos.FalloDeScript(f"la cuenta de servicio falló (código {codigo})", codigo=codigo,
                                     error=(error or salida or "").strip())
    return permisos.ultimo_json(salida)
