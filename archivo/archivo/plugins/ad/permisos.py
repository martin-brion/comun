"""ad.permisos: el proveedor de `archivo.permisos/1` para un servidor de archivos NTFS con Active Directory
(CONTRATO §2.3).

Dos caminos, según desde dónde corre el motor:

- **Desde Windows, por PowerShell en el servidor de archivos** (`correr_plan`, `bootstrap`, `temporal_lote`,
  `ace_servicio`): cada operación es una plantilla `.ps1` (`ps1/`) armada con la configuración de la instalación y
  corrida por el transporte (`archivo.transporte`, CONTRATO §2.4), siempre en el nivel `"archivos"`. Sin transporte
  registrado, `NoAplica`.
- **Desde Linux, por SMB** (`abrir_cliente`): `rpcclient` y `smbcacls` con un archivo de autenticación temporal
  (`smb_cliente.py`).

Un script que falla, o una subida que falla, levanta `FalloDeScript`, con el código y el texto de error del transporte:
el verbo que lo llamó decide qué imprime y con qué código sale.

Importarlo no tiene efectos: no lee configuración ni secretos, no abre archivos ni red.
"""
import contextlib
import json
import os
import re
import tempfile
from pathlib import Path

from ... import config, plantillas, puntos, transporte
from ...errores import ArchivoError, ConfigError

# `cliente` es una capacidad sin miembro propio (`abrir_cliente` lo tiene todo proveedor, `ninguno` incluido): quien la
# declara pone permisos por SMB. El validador del punto la admite desde el pedido P5-a-T2 (`puntos.CAPACIDADES`);
# mientras no, este proveedor no la declara y el motor decide por lo que devuelve `abrir_cliente`.
capacidades = frozenset({"plan", "bootstrap", "temporal_lote", "ace_servicio"}
                        | ({"cliente"} if "cliente" in puntos.CAPACIDADES["archivo.permisos"] else set()))

NIVEL = "archivos"
CARPETA_PLANTILLAS = Path(__file__).resolve().parent / "ps1"
MODOS_PLAN = ("Ensayar", "Verificar", "Aplicar")
PERFILES_LOTE = {"lectura_servicio": "lote-lectura-svc", "escritura_equipo": "lote-escritura-pc"}
MODOS_LOTE = ("Estado", "Agregar", "Quitar")


class FalloDeScript(ArchivoError):
    """El transporte o el script fallaron. `codigo` es el código de salida (o el de la subida), `error` el texto de
    error y `etapa` `"subida"` (el plan no llegó al servidor) o `"script"`."""

    def __init__(self, mensaje, codigo=1, error="", etapa="script"):
        super().__init__(mensaje)
        self.codigo, self.error, self.etapa = codigo, error, etapa


# ---------------------------------------------------------------------------------------------- las plantillas

_RE_PRINCIPALES = re.compile(r"^([ \t]*)\{\{p:permisos\.principales_conocidos\}\}[ \t]*(\r?\n|\Z)", re.M)


def _ramas_principales(indentacion, fin):
    """Las ramas del `switch` que resuelve nombre de principal conocido -> SID: una por cada entrada de
    `permisos.principales_conocidos`. Un valor que empieza con `-` es un RID relativo al dominio."""
    lineas = []
    for nombre, valor in config.valor("permisos.principales_conocidos").items():
        for texto in (nombre, valor):
            if set(texto) & {"\r", "\n", "\x00"} or not texto:
                raise ConfigError("permisos.principales_conocidos: un nombre o un SID con salto de línea o vacío")
        sid = f"$dominioSid+'{valor.replace(chr(39), chr(39) * 2)}'" if valor.startswith("-") \
            else f"'{valor.replace(chr(39), chr(39) * 2)}'"
        lineas.append(f"{indentacion}'{nombre.replace(chr(39), chr(39) * 2)}' {{ {sid} }}")
    return "".join(linea + (fin or "\n") for linea in lineas)


def armar(nombre):
    """El script `<nombre>.ps1` armado desde su plantilla (`ps1/<nombre>.ps1.plantilla`) con la configuración vigente.

    Además de los marcadores de §2.5, una línea que solo dice `{{p:permisos.principales_conocidos}}` se reemplaza
    por una rama de `switch` por cada principal conocido."""
    ruta = CARPETA_PLANTILLAS / (nombre + ".ps1.plantilla")
    with open(ruta, encoding="utf-8", newline="") as fh:
        texto = fh.read()
    texto = _RE_PRINCIPALES.sub(lambda m: _ramas_principales(m.group(1), m.group(2)), texto)
    return plantillas.armar(texto, nombre=str(ruta))


@contextlib.contextmanager
def script_armado(nombre):
    """`with script_armado("acl-correo") as ruta:` da la ruta de un `acl-correo.ps1` armado en una carpeta temporal,
    que se borra al salir. El archivo lleva el nombre de siempre del script: es lo que muestra el transporte."""
    armado = armar(nombre)
    with tempfile.TemporaryDirectory(prefix="archivo_ps1_") as carpeta:
        ruta = Path(carpeta) / (nombre + ".ps1")
        ruta.write_bytes(armado.encode("utf-8"))
        yield ruta


def ultimo_json(salida):
    """El último objeto JSON de una línea de la salida de un script (su `Emit`)."""
    for linea in reversed((salida or "").splitlines()):
        linea = linea.strip()
        if linea.startswith("{"):
            return json.loads(linea)
    raise FalloDeScript("el script no devolvió una respuesta JSON: " + (salida or "")[-300:], codigo=1,
                        error=(salida or "")[-300:])


def correr(nivel, nombre, params, clave=None):
    """Corre la plantilla `nombre` por el transporte y devuelve `(codigo, salida, error)`."""
    t = transporte.vigente()
    with script_armado(nombre) as ruta:
        return t.servidor(nivel, ruta, params, clave) if clave is not None else t.servidor(nivel, ruta, params)


def _exito(resultado, que):
    codigo, salida, error = resultado
    if codigo != 0:
        raise FalloDeScript(f"{que} falló (código {codigo}): {(error or salida or '').strip()}", codigo=codigo,
                            error=(error or salida or "").strip())
    return salida


# ----------------------------------------------------------------------------------------------- el punto

@contextlib.contextmanager
def abrir_cliente(opciones):
    """`with abrir_cliente(opciones) as cliente:` da un `ClienteSMB`. Sale de, en este orden:

    1. `opciones.cliente_smb`, si existe (las pruebas lo inyectan): se devuelve tal cual.
    2. `opciones.authfile`: un archivo de autenticación que armó quien llama; no se borra.
    3. La credencial de la cuenta de servicio (`permisos.credencial`, del gestor de secretos) en un archivo temporal
       de modo 600 dentro de `opciones.runtime`, que se borra al salir. Sin credencial: `RuntimeError`.

    El servidor, el recurso compartido y la raíz salen de `opciones.smb_servidor`, `smb_share` y `smb_raiz` o, si no
    están, de `permisos.smb.*`."""
    from . import smb_cliente
    inyectado = getattr(opciones, "cliente_smb", None)
    if inyectado is not None:
        yield inyectado
        return
    destino = dict(servidor=getattr(opciones, "smb_servidor", None), share=getattr(opciones, "smb_share", None),
                   raiz=getattr(opciones, "smb_raiz", None))
    authfile = getattr(opciones, "authfile", None)
    if authfile:
        yield smb_cliente.ClienteSMB(authfile, **destino)
        return
    runtime = (getattr(opciones, "runtime", None) or config.valor("servicio.runtime")
               or os.environ.get("RUNTIME_DIRECTORY") or tempfile.gettempdir())
    with smb_cliente.archivo_autenticacion(runtime) as auth:
        yield smb_cliente.ClienteSMB(auth, **destino)


def correr_plan(plan, plan_sha256, modo):
    """Sube `plan` (un archivo local) a la carpeta de respaldos de la raíz y corre `acl-correo` en `modo` del lado del
    servidor de archivos. Devuelve `(codigo, salida, error)`. Una subida que falla: `FalloDeScript(etapa="subida")`."""
    if modo not in MODOS_PLAN:
        raise ValueError(f"modo inválido: {modo!r}")
    t = transporte.vigente()
    plan = Path(plan)
    respaldos = config.valor("permisos.carpeta_respaldos")
    codigo = t.subir(NIVEL, plan, config.valor("permisos.servidor.raiz_subida") + "\\" + respaldos)
    if codigo != 0:
        raise FalloDeScript(f"falló la subida del plan (código {codigo})", codigo=codigo, etapa="subida")
    ruta_remota = f"{config.valor('permisos.servidor.raiz_local')}\\{respaldos}\\{plan.name}"
    return correr(NIVEL, "acl-correo", {"PlanArchivo": ruta_remota, "PlanSha256": plan_sha256, "Modo": modo})


def bootstrap(aplicar, evidencia=None):
    """Crea la raíz con la DACL protegida y sus subcarpetas (sin `aplicar`: solo lee). Con `evidencia`, escribe el
    resultado en ese archivo. Devuelve el diccionario del script."""
    codigo, salida, error = correr(NIVEL, "acl-bootstrap", {"Aplicar": True} if aplicar else {})
    if codigo != 0:
        raise FalloDeScript("bootstrap falló", codigo=codigo, error=(error.strip() or salida.strip()))
    resultado = json.loads(salida)
    if evidencia:
        Path(evidencia).write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
    return resultado


def temporal_lote(perfil, carpeta, modo, esperado=None, aplicar=False, equipo=None):
    """El permiso temporal sobre UNA carpeta de lote (CONTRATO §5.12). `perfil` es `"lectura_servicio"` (la cuenta de
    servicio lee un lote ya copiado) o `"escritura_equipo"` (la cuenta del equipo `equipo` escribe en una carpeta
    vacía); `modo`, `"Estado"`, `"Agregar"` o `"Quitar"`. Devuelve el diccionario del script."""
    if perfil not in PERFILES_LOTE:
        raise ValueError(f"perfil inválido: {perfil!r}")
    if modo not in MODOS_LOTE:
        raise ValueError(f"modo inválido: {modo!r}")
    params = {"Carpeta": carpeta}
    if perfil == "escritura_equipo":
        if not equipo:
            raise ValueError("el perfil escritura_equipo necesita el equipo")
        params["Pc"] = equipo
    params["Modo"] = modo
    if esperado:
        params["Esperado"] = esperado
    if aplicar:
        params["Aplicar"] = True
    return ultimo_json(_exito(correr(NIVEL, PERFILES_LOTE[perfil], params), f"el permiso temporal ({perfil})"))


def ace_servicio(aplicar):
    """La ACE de la cuenta de servicio (modificar y cambiar permisos, heredable) solo en las carpetas de trabajo de la
    ingesta. Hace falta que la cuenta ya exista en el directorio: su SID sale de `directorio.cuenta_servicio`."""
    directorio = puntos.exigir("directorio", puntos.proveedor("directorio"), "cuenta_servicio")
    cuenta = directorio.cuenta_servicio(False).get("Cuenta")
    if not cuenta:
        raise ArchivoError("la cuenta de servicio no existe en el directorio: no hay a quién ponerle la ACE")
    params = {"Sid": cuenta["SID"]}
    if aplicar:
        params["Aplicar"] = True
    return ultimo_json(_exito(correr(NIVEL, "svc-correo-acl", params), "la ACE de la cuenta de servicio"))
