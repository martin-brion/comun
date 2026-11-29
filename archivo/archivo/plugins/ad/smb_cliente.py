"""smb_cliente: lo que habla con el servidor de archivos por SMB, sin PowerShell (plugin `ad`, CONTRATO §2.3).

Es el cliente de `archivo.permisos/1` para quien corre en Linux: `rpcclient` resuelve nombre a SID y `smbcacls` lee y
agrega ACE, con un archivo de autenticación de Samba (modo 600, borrado al terminar) y nunca con la clave en la línea
de comandos. Cada ACE que se agrega se relee: si la relectura no la ve, es un error.

    cliente = ClienteSMB(ruta_archivo_autenticacion, servidor=..., share=..., raiz=...)
    cliente.resolver("grupo")            # (sid, tipo) o None
    cliente.leer_dacl("store\\\\x")       # [{"sid", "permitido", "flags", "mascara"}]
    cliente.agregar("store\\\\x", sid, mascara, herencia)

Los valores por defecto del servidor, el recurso compartido y la raíz salen de la configuración
(`permisos.smb.*`) al construir el cliente. Importar este módulo no tiene efectos ni lee la configuración.

`archivo.acl_smb` reexporta los nombres de este módulo que la herramienta en uso tenía en `acl_smb` (CONTRATO §8).
"""
import contextlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from ... import acl, config, secretos, textos
from ...acl_smb import CI, HEREDADA, IO, NP, OI, SINCRONIZAR
from ...errores import ConfigError

# Máscaras con nombre de smbcacls y banderas de una ACE (MS-DTYP 2.4.4.1 y 2.4.4.2).
_FLAGS = {"OI": OI, "CI": CI, "NP": NP, "IO": IO, "I": HEREDADA}
_MASCARAS_NOMBRADAS = {"FULL": 0x001F01FF, "READ": 0x001200A9, "CHANGE": 0x001301BF, "R": 0x001200A9}

_RE_LOOKUP = re.compile(r"^(?P<nombre>.+?)\s+(?P<sid>S-1-[0-9-]+)\s+\((?P<tipo>[^:]+):\s*(?P<n>\d+)\)\s*$")

_SIN_CREDENCIAL = "sin {prefijo}_USER/_PASS en el gestor de secretos"


def _texto(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


def mascara_smb(mascara):
    """La máscara que escribe icacls para la de FileSystemRights del plan (lectura 131241 -> 0x001200a9)."""
    return int(mascara) | SINCRONIZAR


def flags_smb(herencia):
    return "OI|CI" if herencia == acl.HEREDABLE else "0"


def parsear_dacl(texto):
    """Líneas `ACL:<sid>:<tipo>/<flags>/<máscara>` de smbcacls (con o sin --numeric: `ALLOWED/OI|CI/0x001200a9`,
    `0/0x3/0x001200a9` o `ALLOWED/OI|CI|I/FULL`) -> [{"sid", "permitido", "flags", "mascara"}]."""
    aces = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea.upper().startswith("ACL:"):
            continue
        cuerpo = linea[4:]
        sid, _, resto = cuerpo.rpartition(":")
        partes = resto.split("/")
        if len(partes) != 3:
            continue
        tipo, flags_txt, mascara_txt = partes
        permitido = tipo.strip().upper() in ("ALLOWED", "0")
        flags = 0
        ft = flags_txt.strip()
        if ft.lower().startswith("0x") or ft.isdigit():
            flags = int(ft, 0)
        else:
            for f in ft.split("|"):
                flags |= _FLAGS.get(f.strip().upper(), 0)
        mt = mascara_txt.strip()
        if mt.lower().startswith("0x") or mt.isdigit():
            mascara = int(mt, 0)
        else:
            mascara = _MASCARAS_NOMBRADAS.get(mt.upper())
            if mascara is None:      # letras sueltas (RWXDPO): no alcanza para afirmar lectura, se toma 0
                mascara = 0
        aces.append({"sid": sid.strip(), "permitido": permitido, "flags": flags, "mascara": mascara})
    return aces


class ClienteSMB:
    """smbcacls y rpcclient con un archivo de autenticación (nunca la clave en argv). `ejecutar` es inyectable."""

    def __init__(self, authfile, servidor=None, share=None, raiz=None, ejecutar=None, timeout=120):
        self.authfile = str(authfile)
        self.servidor = servidor if servidor is not None else config.valor("permisos.smb.servidor")
        self.share = share if share is not None else config.valor("permisos.smb.share")
        self.raiz = raiz if raiz is not None else config.valor("permisos.smb.raiz")
        self.timeout = timeout
        self._ejecutar = ejecutar or self._subprocess
        self._sids = {}

    def _subprocess(self, argv):
        p = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)
        return p.returncode, p.stdout, p.stderr

    def _ruta(self, rel):
        partes = [self.raiz] + [p for p in re.split(r"[\\/]+", rel or "") if p]
        if any(p == ".." for p in partes):
            raise ValueError(f"ruta fuera de la raíz: {rel!r}")
        return "\\".join(partes)

    def resolver(self, nombre):
        """(sid, tipo) de un grupo o usuario del directorio, o None si no existe. Cachea por corrida."""
        if nombre in self._sids:
            return self._sids[nombre]
        if not re.match(r"^[A-Za-z0-9._-]+$", nombre or ""):
            raise ValueError(f"nombre de cuenta inesperado para lookupnames: {nombre!r}")
        rc, out, err = self._ejecutar(["rpcclient", "-A", self.authfile, self.servidor,
                                       "-c", f"lookupnames {nombre}"])
        resultado = None
        for linea in (out or "").splitlines():
            m = _RE_LOOKUP.match(linea.strip())
            if m and m.group("nombre").split("\\")[-1].lower() == nombre.lower():
                resultado = (m.group("sid"), m.group("tipo").strip())
                break
        if resultado is None and "NONE_MAPPED" not in (out + err) and rc != 0:
            raise RuntimeError(f"rpcclient lookupnames {nombre} falló (rc={rc}): {(err or out).strip()[:300]}")
        self._sids[nombre] = resultado
        return resultado

    def leer_dacl(self, rel):
        rc, out, err = self._ejecutar(["smbcacls", f"//{self.servidor}/{self.share}", self._ruta(rel),
                                       "-A", self.authfile, "--numeric"])
        if rc != 0:
            raise RuntimeError(f"smbcacls (leer) {rel}: rc={rc} {(err or out).strip()[:300]}")
        return parsear_dacl(out)

    def agregar(self, rel, sid, mascara, herencia):
        ace = f"ACL:{sid}:ALLOWED/{flags_smb(herencia)}/0x{mascara_smb(mascara):08x}"
        # --set-security-info=4 (solo DACL): sin él smbcacls reescribe también dueño y grupo, pide WRITE_OWNER al abrir
        # y una cuenta de servicio con Modificar + cambiar permisos (sin tomar posesión) recibe ACCESS_DENIED
        rc, out, err = self._ejecutar(["smbcacls", f"//{self.servidor}/{self.share}", self._ruta(rel),
                                       "-A", self.authfile, "--set-security-info=4", "--propagate-inheritance",
                                       "--add", ace])
        if rc != 0:
            raise RuntimeError(f"smbcacls --add {rel} {ace}: rc={rc} {(err or out).strip()[:300]}")


@contextlib.contextmanager
def archivo_autenticacion(directorio):
    """Un archivo de autenticación de Samba (`username=`, `password=`, `domain=`) de modo 600 en `directorio`, con la
    credencial de la cuenta de servicio (`permisos.credencial` + `_USER` y `_PASS`, del gestor de secretos). Se borra
    al salir."""
    prefijo = config.valor("permisos.credencial")
    usuario = (secretos.obtener(prefijo + "_USER") or "").strip()
    clave = secretos.obtener(prefijo + "_PASS") or ""
    if not usuario or not clave:
        raise RuntimeError(_texto("permisos.sin_credencial", _SIN_CREDENCIAL, prefijo=prefijo))
    dominio, _, sam = usuario.rpartition("\\")
    if any(c in usuario + clave for c in "\r\n"):
        raise RuntimeError("la credencial de la cuenta de servicio tiene un salto de línea")
    Path(directorio).mkdir(parents=True, exist_ok=True)
    fd, ruta = tempfile.mkstemp(dir=str(directorio), prefix="smb-", suffix=".auth")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"username={sam}\npassword={clave}\ndomain={dominio or config.valor('permisos.dominio_netbios')}\n")
        yield ruta
    finally:
        with contextlib.suppress(OSError):
            os.remove(ruta)
