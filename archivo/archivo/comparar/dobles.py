"""Los dobles del comparador: SMB, IMAP, antivirus por socket, transporte, equipo, SMTP y programas externos.

Corre dentro del proceso hijo (`hijo.py`), que lo carga por ruta con el nombre `_archivo_comparar_dobles` (nunca
como `archivo.comparar.dobles`: el lado nuevo importa su propio paquete `archivo`). Solo biblioteca estándar.

Cada doble anota lo que le piden en `REGISTRO.llamadas`, en orden: eso se compara entre los dos lados (diseño §4.5).
Ningún doble sale a la red ni corre un programa de verdad: lo que no tiene doble es `FueraDelMundo`, que termina el
escenario como `FALLÓ`.

La configuración de cada doble viene del escenario y del mundo (`"dobles"`), con estas claves:

- `smb`: `{"sids": {"<nombre>": ["<sid>", "<tipo>"]}, "dacl": {"<ruta>": ["<sid>:<tipo>/<flags>/<máscara>", ...]},
  "no_se_ve": ["<ruta>"], "fallas": {"resolver": [...], "leer": [...], "agregar": [...]}, "dominio": "DOMINIO"}`.
  Atiende `rpcclient -c "lookupnames X"` y `smbcacls` (leer, `--add`). `no_se_ve`: el agregado no queda (la
  relectura no ve la ACE).
- `imap`: `{"uidplus": true, "caido": false, "cuentas": {"<usuario>": {"clave": "...", "carpetas": {"INBOX":
  {"uidvalidity": 7, "mensajes": [{"uid": 1, "crudo_b64" | "crudo": ..., "flags": [], "fecha_interna": ISO}]}}}}}`.
  Reemplaza `imaplib.IMAP4_SSL` e `imaplib.IMAP4`.
- `clamd`: `{"destinos": ["127.0.0.1:3310"], "caido": false, "caidas": 0, "firmas": {"<texto>": "<firma>"}}`. Atiende
  `socket.create_connection` hacia esos destinos con el protocolo de clamd (`zPING`, `zVERSION`, `zINSTREAM`).
- `smtp`: `{"falla": false}`. Reemplaza `smtplib.SMTP` y `smtplib.SMTP_SSL`.
- `transporte`: `{"respuestas": [{"op": "runfile"|"run"|"put"|"ps_local"|"*", "script": "<texto que contiene el nombre
  o el script>", "rc": 0, "salida": "", "error": "", "repetir": false}], "defecto": {"rc": 0, "salida": "", "error":
  ""}}`. Lo usa el módulo `dc01` de juguete (`TEXTO_DC01`), que `lados.py` escribe donde la receta lo pide.
- `equipo`: lo mismo para el transporte a un equipo (`equipo_correr(pc, script, *args)` → `(salida, error)`) y
  `{"pcs": {"<pc>": "<pc resuelto>"}}` para `equipo_pc_ok`. Se engancha por `ganchos`.
- `programas`: `{"<programa>": [{"si": "<texto en la línea de comando>", "rc": 0, "salida": "", "error": ""}]}` para
  `readpst`, `wsl`, `tasklist`, `powershell` o cualquier otro. `permitir`: programas que corren de verdad.
- `denegar`: rutas (relativas al mundo, con comodines) donde `os.open` da `PermissionError`.
- `ganchos`: `[{"modulo": "<módulo>", "nombre": "<atributo>", "doble": "equipo.correr" | ..., "valor": X}]`: al
  importarse ese módulo, su atributo pasa a ser el doble (o el valor).
"""
import base64
import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import sys

NOMBRE_MODULO = "_archivo_comparar_dobles"


class FueraDelMundo(BaseException):
    """El lado pidió algo que no tiene doble (red, un programa, un servicio). Es `BaseException` para que un
    `except Exception` del lado no la tape."""


class Registro:
    """Lo que anotan los dobles, en orden, y el disparo de la señal."""

    def __init__(self, senal=None):
        self.llamadas = []
        self.esperas = []
        self.fuera = []
        self._senal = dict(senal) if senal else None
        self._vistos = {}

    def anotar(self, doble, op, **datos):
        e = {"doble": doble, "op": op}
        e.update(datos)
        self.llamadas.append(e)
        self.evento(f"{doble}.{op}")
        return e

    def espera(self, segundos):
        self.esperas.append(segundos)
        self.evento("sleep")

    def evento(self, nombre):
        if not self._senal or self._senal.get("en") != nombre:
            return
        self._vistos[nombre] = self._vistos.get(nombre, 0) + 1
        if self._vistos[nombre] == int(self._senal.get("vez", 1)):
            import signal
            cual = getattr(signal, "SIG" + str(self._senal.get("cual", "TERM")).upper())
            self._senal = None
            signal.raise_signal(cual)

    def fuera_del_mundo(self, que):
        self.fuera.append(que)
        raise FueraDelMundo(que)


REGISTRO = None
DOBLES = {}
_MUNDO = None


def _texto(x):
    if isinstance(x, bytes):
        return x.decode("utf-8", errors="replace")
    return str(x)


def _sha(datos):
    return hashlib.sha256(datos).hexdigest()


# ------------------------------------------------------------------------------------------------------- SMB
class SMB:
    """El servidor de archivos visto por `rpcclient` y `smbcacls`, con la DACL de cada ruta en memoria."""

    def __init__(self, cfg):
        cfg = cfg or {}
        self.sids = {k.lower(): list(v) for k, v in (cfg.get("sids") or {}).items()}
        self.dacl = {self._norm(k): list(v) for k, v in (cfg.get("dacl") or {}).items()}
        self.no_se_ve = {self._norm(k) for k in cfg.get("no_se_ve") or ()}
        self.fallas = {k: {self._norm(x) if k != "resolver" else x.lower() for x in v}
                       for k, v in (cfg.get("fallas") or {}).items()}
        self.dominio = cfg.get("dominio", "DOMINIO")

    @staticmethod
    def _norm(ruta):
        return re.sub(r"[\\/]+", "\\\\", str(ruta)).strip("\\")

    def estado(self):
        return {"dacl": {k: self.dacl[k] for k in sorted(self.dacl)}}

    def cargar(self, estado):
        self.dacl = {k: list(v) for k, v in (estado or {}).get("dacl", {}).items()}

    def rpcclient(self, argv):
        comando = ""
        if "-c" in argv:
            comando = argv[argv.index("-c") + 1]
        m = re.match(r"\s*lookupnames\s+(\S+)", comando)
        if not m:
            return 1, "", f"comando de rpcclient sin doble: {comando}\n"
        nombre = m.group(1)
        REGISTRO.anotar("smb", "resolver", nombre=nombre)
        if nombre.lower() in self.fallas.get("resolver", ()):
            return 1, "", "Cannot connect to server.  Error was NT_STATUS_IO_TIMEOUT\n"
        hallado = self.sids.get(nombre.lower())
        if not hallado:
            return 1, "result was NT_STATUS_NONE_MAPPED\n", ""
        sid, tipo = hallado[0], (hallado[1] if len(hallado) > 1 else "Domain Group")
        numero = {"user": 1, "domain group": 2, "alias": 4, "well known group": 5}.get(tipo.lower(), 2)
        return 0, f"{self.dominio}\\{nombre} {sid} ({tipo}: {numero})\n", ""

    def smbcacls(self, argv):
        if len(argv) < 3:
            return 1, "", "smbcacls: faltan argumentos\n"
        ruta = self._norm(argv[2])
        if "--add" in argv:
            ace = argv[argv.index("--add") + 1]
            REGISTRO.anotar("smb", "agregar", ruta=ruta, ace=ace)
            if ruta in self.fallas.get("agregar", ()):
                return 1, "", "NT_STATUS_ACCESS_DENIED\n"
            if ruta not in self.no_se_ve:
                cuerpo = ace[4:] if ace.upper().startswith("ACL:") else ace
                lista = self.dacl.setdefault(ruta, [])
                if cuerpo not in lista:
                    lista.append(cuerpo)
            return 0, "", ""
        REGISTRO.anotar("smb", "leer_dacl", ruta=ruta)
        if ruta in self.fallas.get("leer", ()):
            return 1, "", "NT_STATUS_OBJECT_NAME_NOT_FOUND\n"
        lineas = ["REVISION:1", "CONTROL:SR|DI|DP", "OWNER:S-1-5-32-544", "GROUP:S-1-5-32-544"]
        lineas += ["ACL:" + a for a in self.dacl.get(ruta, [])]
        return 0, "\n".join(lineas) + "\n", ""


# ------------------------------------------------------------------------------------------------------ clamd
class _SocketClamd:
    def __init__(self, clamd, destino):
        self.clamd, self.destino = clamd, destino
        self._entrada = b""
        self._respuesta = None
        self._timeout = None

    def settimeout(self, t):
        self._timeout = t

    def gettimeout(self):
        return self._timeout

    def setsockopt(self, *a):
        pass

    def sendall(self, datos):
        self._entrada += bytes(datos)

    send = sendall

    def _responder(self):
        d = self._entrada
        if not d.startswith(b"z") or b"\0" not in d:
            return b"UNKNOWN COMMAND\0"
        comando, resto = d[1:].split(b"\0", 1)
        comando = comando.decode("ascii", errors="replace")
        if comando == "PING":
            REGISTRO.anotar("clamd", "PING")
            return b"PONG\0"
        if comando == "VERSION":
            REGISTRO.anotar("clamd", "VERSION")
            return b"ClamAV 1.0.0/27000/Thu Jan 15 12:00:00 2026\0"
        if comando == "INSTREAM":
            datos, i = b"", 0
            while i + 4 <= len(resto):
                largo = int.from_bytes(resto[i:i + 4], "big")
                i += 4
                if largo == 0:
                    break
                datos += resto[i:i + largo]
                i += largo
            REGISTRO.anotar("clamd", "INSTREAM", bytes=len(datos), sha256=_sha(datos))
            for marca, firma in sorted(self.clamd.firmas.items()):
                if marca.encode("utf-8") in datos:
                    return f"stream: {firma} FOUND\0".encode("utf-8")
            return b"stream: OK\0"
        REGISTRO.anotar("clamd", comando)
        return b"UNKNOWN COMMAND\0"

    def recv(self, n=4096):
        if self._respuesta is None:
            self._respuesta = self._responder()
        parte, self._respuesta = self._respuesta[:n], self._respuesta[n:]
        return parte

    def close(self):
        pass

    def shutdown(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class Clamd:
    def __init__(self, cfg):
        cfg = cfg or {}
        self.destinos = set(cfg.get("destinos") or ("127.0.0.1:3310",))
        self.caido = bool(cfg.get("caido"))
        self.caidas = int(cfg.get("caidas", 0))
        self.firmas = dict(cfg.get("firmas") or {"FIRMA-DE-PRUEBA-DEL-DOBLE": "Doble.Prueba.Firma"})

    def conectar(self, destino):
        if self.caido or self.caidas > 0:
            self.caidas -= 1
            REGISTRO.anotar("clamd", "rechazada", destino=destino)
            raise ConnectionRefusedError(111, "Connection refused")
        return _SocketClamd(self, destino)


# ------------------------------------------------------------------------------------------------------- IMAP
def _conjunto(texto, maximo):
    """Un conjunto IMAP (`1:*`, `3,5:7`) → set de números, con `*` = `maximo`."""
    salida = set()
    for parte in _texto(texto).split(","):
        parte = parte.strip()
        if not parte:
            continue
        if ":" in parte:
            a, b = parte.split(":", 1)
            a = maximo if a == "*" else int(a)
            b = maximo if b == "*" else int(b)
            if a > b:
                a, b = b, a
            salida.update(range(a, b + 1))
        else:
            salida.add(maximo if parte == "*" else int(parte))
    return salida


def _sin_comillas(nombre):
    nombre = _texto(nombre)
    if len(nombre) >= 2 and nombre[0] == nombre[-1] == '"':
        nombre = nombre[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return nombre


_MESES = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                      "Dec"), 1)}


def _fecha_imap(texto):
    d, m, a = _sin_comillas(texto).split("-")
    return (int(a), _MESES[m.capitalize()], int(d))


class Casilla:
    """Las cuentas, carpetas y mensajes del servidor IMAP de juguete."""

    def __init__(self, cfg):
        cfg = cfg or {}
        self.uidplus = cfg.get("uidplus", True)
        self.caido = bool(cfg.get("caido"))
        self.cuentas = {}
        for usuario, c in (cfg.get("cuentas") or {}).items():
            carpetas = {}
            for nombre, f in (c.get("carpetas") or {}).items():
                msgs = []
                for i, m in enumerate(f.get("mensajes") or (), 1):
                    if "crudo_b64" in m:
                        crudo = base64.b64decode(m["crudo_b64"])
                    else:
                        crudo = _texto(m.get("crudo", "")).encode("utf-8")
                    msgs.append({"uid": int(m.get("uid", i)), "crudo": crudo, "flags": list(m.get("flags") or ()),
                                 "fecha_interna": m.get("fecha_interna")})
                siguiente = max([x["uid"] for x in msgs] + [0]) + 1
                carpetas[nombre] = {"uidvalidity": int(f.get("uidvalidity", 1)),
                                    "uidnext": int(f.get("uidnext", siguiente)), "mensajes": msgs}
            self.cuentas[usuario] = {"clave": c.get("clave", ""), "carpetas": carpetas}

    def estado(self):
        salida = {"uidplus": self.uidplus, "caido": self.caido, "cuentas": {}}
        for u, c in sorted(self.cuentas.items()):
            salida["cuentas"][u] = {"clave": c["clave"], "carpetas": {
                n: {"uidvalidity": f["uidvalidity"], "uidnext": f["uidnext"],
                    "mensajes": [{"uid": m["uid"], "crudo_b64": base64.b64encode(m["crudo"]).decode("ascii"),
                                  "flags": m["flags"], "fecha_interna": m["fecha_interna"]} for m in f["mensajes"]]}
                for n, f in sorted(c["carpetas"].items())}}
        return salida

    def resumen(self):
        """Lo que queda en la casilla, sin los mensajes: uid, flags y huella de cada uno."""
        return {u: {n: [[m["uid"], sorted(m["flags"]), _sha(m["crudo"])] for m in f["mensajes"]]
                    for n, f in sorted(c["carpetas"].items())} for u, c in sorted(self.cuentas.items())}


def _clase_imap():
    import imaplib

    class IMAPDoble:
        """`imaplib.IMAP4_SSL` sobre la casilla de juguete. Devuelve lo mismo que `imaplib`: `(tipo, datos)`."""
        error = imaplib.IMAP4.error
        abort = imaplib.IMAP4.abort
        readonly = imaplib.IMAP4.readonly

        def __init__(self, host="", port=None, *args, **kwargs):
            self._c = DOBLES["imap"]
            REGISTRO.anotar("imap", "conectar", host=host, puerto=port)
            if self._c.caido:
                raise ConnectionRefusedError(111, "Connection refused")
            self.host, self.port = host, port
            self.capabilities = ("IMAP4REV1", "UIDPLUS") if self._c.uidplus else ("IMAP4REV1",)
            self.state = "NONAUTH"
            self._usuario, self._sel, self._ro = None, None, True
            self.untagged_responses = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            if self.state != "LOGOUT":
                self.logout()
            return False

        # ---- sesión
        def login(self, user, password):
            REGISTRO.anotar("imap", "LOGIN", usuario=user)
            cuenta = self._c.cuentas.get(user)
            if not cuenta or cuenta["clave"] != password:
                raise self.error("[AUTHENTICATIONFAILED] Authentication failed.")
            self._usuario, self.state = user, "AUTH"
            return "OK", [b"Logged in"]

        def capability(self):
            REGISTRO.anotar("imap", "CAPABILITY")
            return "OK", [" ".join(self.capabilities).encode("ascii")]

        def noop(self):
            REGISTRO.anotar("imap", "NOOP")
            return "OK", [b"NOOP completed"]

        def logout(self):
            REGISTRO.anotar("imap", "LOGOUT")
            self.state = "LOGOUT"
            return "BYE", [b"Logging out"]

        def close(self):
            REGISTRO.anotar("imap", "CLOSE")
            self._sel, self.state = None, "AUTH"
            return "OK", [b"Close completed"]

        def shutdown(self):
            pass

        def socket(self):
            """El socket de la sesión (la herramienta le pone un tiempo de espera): uno de juguete que no hace nada."""
            class _Socket:
                def settimeout(self, _t):
                    pass

                def gettimeout(self):
                    return None
            return _Socket()

        def response(self, code):
            return code, self.untagged_responses.get(code.upper(), [None])

        # ---- carpetas
        def _carpetas(self):
            return self._c.cuentas[self._usuario]["carpetas"]

        def list(self, directory='""', pattern="*"):
            REGISTRO.anotar("imap", "LIST", directorio=_texto(directory), patron=_texto(pattern))
            patron = _sin_comillas(pattern).replace("%", "*")
            datos = [f'(\\HasNoChildren) "/" "{n}"'.encode("utf-8") for n in sorted(self._carpetas())
                     if fnmatch.fnmatchcase(n, patron)]
            return "OK", datos

        def status(self, mailbox, names):
            nombre = _sin_comillas(mailbox)
            REGISTRO.anotar("imap", "STATUS", carpeta=nombre, que=_texto(names))
            f = self._carpetas().get(nombre)
            if f is None:
                return "NO", [b"Mailbox doesn't exist"]
            partes = []
            for n in re.findall(r"[A-Z]+", _texto(names).upper()):
                v = {"UIDVALIDITY": f["uidvalidity"], "UIDNEXT": f["uidnext"], "MESSAGES": len(f["mensajes"]),
                     "UNSEEN": sum(1 for m in f["mensajes"] if "\\Seen" not in m["flags"])}.get(n)
                if v is not None:
                    partes.append(f"{n} {v}")
            return "OK", [f'"{nombre}" ({" ".join(partes)})'.encode("utf-8")]

        def select(self, mailbox="INBOX", readonly=False):
            nombre = _sin_comillas(mailbox)
            REGISTRO.anotar("imap", "SELECT", carpeta=nombre, solo_lectura=bool(readonly))
            f = self._carpetas().get(nombre)
            if f is None:
                self.state = "AUTH"
                return "NO", [b"Mailbox doesn't exist"]
            self._sel, self._ro, self.state = nombre, bool(readonly), "SELECTED"
            self.untagged_responses = {"EXISTS": [str(len(f["mensajes"])).encode()],
                                       "UIDVALIDITY": [str(f["uidvalidity"]).encode()],
                                       "UIDNEXT": [str(f["uidnext"]).encode()]}
            return "OK", [str(len(f["mensajes"])).encode()]

        examine = lambda self, mailbox="INBOX": self.select(mailbox, readonly=True)  # noqa: E731

        # ---- mensajes
        def _msgs(self):
            return self._carpetas()[self._sel]["mensajes"]

        def _buscar(self, criterios):
            tokens = []
            for c in criterios:
                if c is None:
                    continue
                tokens += shlex.split(_texto(c), posix=True) if not isinstance(c, (list, tuple)) else list(c)
            msgs = self._msgs()
            maximo = max([m["uid"] for m in msgs] + [0])
            elegidos = list(msgs)
            i = 0
            while i < len(tokens):
                t = tokens[i].upper()
                if t == "ALL":
                    i += 1
                elif t == "UID":
                    s = _conjunto(tokens[i + 1], maximo)
                    elegidos = [m for m in elegidos if m["uid"] in s]
                    i += 2
                elif t in ("SINCE", "BEFORE"):
                    f = _fecha_imap(tokens[i + 1])
                    elegidos = [m for m in elegidos if (self._fecha(m) >= f if t == "SINCE" else self._fecha(m) < f)]
                    i += 2
                elif t in ("FROM", "TO", "SUBJECT", "CC"):
                    campo = {"FROM": "From", "TO": "To", "SUBJECT": "Subject", "CC": "Cc"}[t]
                    v = tokens[i + 1].lower()
                    elegidos = [m for m in elegidos if v in self._cab(m, campo).lower()]
                    i += 2
                elif t == "HEADER":
                    campo, v = tokens[i + 1], tokens[i + 2].lower()
                    elegidos = [m for m in elegidos if v in self._cab(m, campo).lower()]
                    i += 3
                elif t in ("DELETED", "UNDELETED", "SEEN", "UNSEEN"):
                    flag = "\\Deleted" if "DELETED" in t else "\\Seen"
                    quiere = not t.startswith("UN")
                    elegidos = [m for m in elegidos if (flag in m["flags"]) == quiere]
                    i += 1
                elif re.fullmatch(r"[0-9*:,]+", t):
                    s = _conjunto(t, len(msgs))
                    elegidos = [m for k, m in enumerate(msgs, 1) if k in s and m in elegidos]
                    i += 1
                else:
                    raise self.error(f"SEARCH: criterio sin doble: {tokens[i]}")
            return elegidos

        @staticmethod
        def _cab(m, campo):
            import email.policy
            cab = email.message_from_bytes(m["crudo"], policy=email.policy.compat32)
            return str(cab.get(campo, ""))

        def _fecha(self, m):
            import datetime as _dt
            import email.utils
            if m.get("fecha_interna"):
                d = _dt.datetime.fromisoformat(m["fecha_interna"])
                return (d.year, d.month, d.day)
            try:
                d = email.utils.parsedate_to_datetime(self._cab(m, "Date"))
                return (d.year, d.month, d.day)
            except (TypeError, ValueError):
                return (1970, 1, 1)

        def _cabeceras(self, crudo, campos):
            fin = crudo.find(b"\r\n\r\n")
            sep = b"\r\n"
            if fin < 0:
                fin, sep = crudo.find(b"\n\n"), b"\n"
            bloque = crudo if fin < 0 else crudo[:fin]
            lineas, actual, salida = bloque.split(sep), None, []
            pedidos = {c.lower() for c in campos}
            for linea in lineas:
                if linea[:1] in (b" ", b"\t") and actual is not None:
                    if actual:
                        salida.append(linea)
                    continue
                nombre = linea.split(b":", 1)[0].decode("ascii", errors="replace").strip().lower()
                actual = nombre in pedidos
                if actual:
                    salida.append(linea)
            return b"\r\n".join(salida) + b"\r\n\r\n"

        def _fetch(self, msgs, items, por_uid):
            items_txt = _texto(items).strip()
            if items_txt.startswith("(") and items_txt.endswith(")"):
                items_txt = items_txt[1:-1]
            pedidos = re.findall(r"BODY(?:\.PEEK)?\[[^\]]*\](?:<[^>]*>)?|[A-Z0-9.]+", items_txt.upper())
            originales = re.findall(r"BODY(?:\.PEEK)?\[[^\]]*\](?:<[^>]*>)?|[A-Za-z0-9.]+", items_txt)
            if por_uid and "UID" not in pedidos:
                pedidos.insert(0, "UID")
                originales.insert(0, "UID")
            datos = []
            todos = self._msgs()
            for m in msgs:
                n = todos.index(m) + 1
                simples, literales = [], []
                for p, orig in zip(pedidos, originales):
                    if p == "UID":
                        simples.append(f"UID {m['uid']}")
                    elif p == "RFC822.SIZE":
                        simples.append(f"RFC822.SIZE {len(m['crudo'])}")
                    elif p == "FLAGS":
                        simples.append("FLAGS (" + " ".join(m["flags"]) + ")")
                    elif p == "INTERNALDATE":
                        simples.append(f'INTERNALDATE "{m.get("fecha_interna") or ""}"')
                    elif p in ("RFC822", "BODY[]", "BODY.PEEK[]"):
                        nombre = "RFC822" if p == "RFC822" else "BODY[]"
                        literales.append((nombre, m["crudo"]))
                        if p != "BODY.PEEK[]" and "\\Seen" not in m["flags"] and not self._ro:
                            m["flags"].append("\\Seen")
                    elif p.startswith("BODY") and "HEADER.FIELDS" in p:
                        campos = re.search(r"\(([^)]*)\)", orig).group(1).split()
                        nombre = re.sub(r"^BODY\.PEEK", "BODY", re.sub(r"^body\.peek", "BODY", orig, flags=re.I))
                        literales.append((nombre, self._cabeceras(m["crudo"], campos)))
                    elif p.startswith("BODY") and "[HEADER]" in p:
                        literales.append(("BODY[HEADER]", self._cabeceras_todas(m["crudo"])))
                    else:
                        raise self.error(f"FETCH: ítem sin doble: {orig}")
                cabeza = f"{n} (" + " ".join(simples)
                if not literales:
                    datos.append((cabeza + ")").encode("utf-8"))
                    continue
                for k, (nombre, contenido) in enumerate(literales):
                    pre = (cabeza + " " if k == 0 and simples else (cabeza if k == 0 else " "))
                    datos.append(((pre + f"{nombre} {{{len(contenido)}}}").encode("utf-8"), contenido))
                datos.append(b")")
            return datos

        @staticmethod
        def _cabeceras_todas(crudo):
            fin = crudo.find(b"\r\n\r\n")
            if fin >= 0:
                return crudo[:fin + 4]
            fin = crudo.find(b"\n\n")
            return crudo if fin < 0 else crudo[:fin + 2]

        def _store(self, msgs, que, flags):
            if self._ro:
                return "NO", [b"Mailbox is read-only"]
            lista = re.findall(r"\\?[A-Za-z]+", _texto(flags))
            que = _texto(que).upper()
            for m in msgs:
                if que.startswith("+"):
                    m["flags"] += [f for f in lista if f not in m["flags"]]
                elif que.startswith("-"):
                    m["flags"] = [f for f in m["flags"] if f not in lista]
                else:
                    m["flags"] = list(lista)
            if ".SILENT" in que:
                return "OK", [None]
            todos = self._msgs()
            return "OK", [f"{todos.index(m) + 1} (FLAGS ({' '.join(m['flags'])}))".encode() for m in msgs]

        def _expunge(self, msgs=None):
            if self._ro:
                return "NO", [b"Mailbox is read-only"]
            todos = self._msgs()
            borrar = [m for m in todos if "\\Deleted" in m["flags"] and (msgs is None or m in msgs)]
            numeros = [todos.index(m) + 1 for m in borrar]
            for m in borrar:
                todos.remove(m)
            return "OK", [str(n).encode() for n in numeros] or [None]

        def uid(self, command, *args):
            cmd = _texto(command).upper()
            REGISTRO.anotar("imap", "UID " + cmd, args=[None if a is None else _texto(a) for a in args])
            if self.state != "SELECTED":
                raise self.error(f"command UID illegal in state {self.state}")
            msgs = self._msgs()
            maximo = max([m["uid"] for m in msgs] + [0])
            if cmd == "SEARCH":
                elegidos = self._buscar(args[1:] if args and args[0] is None else args)
                return "OK", [" ".join(str(m["uid"]) for m in elegidos).encode()]
            if cmd == "FETCH":
                s = _conjunto(args[0], maximo)
                return "OK", self._fetch([m for m in msgs if m["uid"] in s], args[1], True) or [None]
            if cmd == "STORE":
                s = _conjunto(args[0], maximo)
                return self._store([m for m in msgs if m["uid"] in s], args[1], args[2])
            if cmd == "EXPUNGE":
                if not self._c.uidplus:
                    return "BAD", [b"Unknown command UID EXPUNGE"]
                s = _conjunto(args[0], maximo)
                return self._expunge([m for m in msgs if m["uid"] in s])
            if cmd == "COPY":
                return "OK", [None]
            raise self.error(f"UID {cmd}: sin doble")

        def search(self, charset, *criteria):
            REGISTRO.anotar("imap", "SEARCH", args=[_texto(c) for c in criteria])
            todos = self._msgs()
            return "OK", [" ".join(str(todos.index(m) + 1) for m in self._buscar(criteria)).encode()]

        def fetch(self, message_set, message_parts):
            REGISTRO.anotar("imap", "FETCH", args=[_texto(message_set), _texto(message_parts)])
            todos = self._msgs()
            s = _conjunto(message_set, len(todos))
            return "OK", self._fetch([m for k, m in enumerate(todos, 1) if k in s], message_parts, False) or [None]

        def store(self, message_set, command, flags):
            REGISTRO.anotar("imap", "STORE", args=[_texto(message_set), _texto(command), _texto(flags)])
            todos = self._msgs()
            s = _conjunto(message_set, len(todos))
            return self._store([m for k, m in enumerate(todos, 1) if k in s], command, flags)

        def expunge(self):
            REGISTRO.anotar("imap", "EXPUNGE")
            return self._expunge()

    return IMAPDoble


# ------------------------------------------------------------------------------------------------------- SMTP
def _clase_smtp():
    import smtplib

    class SMTPDoble:
        """`smtplib.SMTP` y `SMTP_SSL`: anota remitente, destinatarios, asunto y cuerpo; nunca envía."""
        SMTPException = smtplib.SMTPException

        def __init__(self, host="", port=0, *args, **kwargs):
            self._cfg = DOBLES.get("smtp_cfg") or {}
            REGISTRO.anotar("smtp", "conectar", host=host, puerto=port)
            if self._cfg.get("falla"):
                raise ConnectionRefusedError(111, "Connection refused")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self, *a, **k):
            return 250, b"ok"

        helo = ehlo
        ehlo_or_helo_if_needed = ehlo

        def starttls(self, *a, **k):
            REGISTRO.anotar("smtp", "starttls")
            return 220, b"ok"

        def login(self, user, password, *a, **k):
            REGISTRO.anotar("smtp", "login", usuario=user)
            return 235, b"ok"

        def set_debuglevel(self, *a):
            pass

        def _anotar(self, de, para, crudo):
            import email.header
            import email.policy
            msg = email.message_from_bytes(crudo, policy=email.policy.default)
            cuerpo = msg.get_body(("plain", "html"))
            texto = cuerpo.get_content() if cuerpo is not None else ""
            asunto = str(email.header.make_header(email.header.decode_header(msg.get("Subject", ""))))
            REGISTRO.anotar("smtp", "enviar", de=de, para=list(para), asunto=asunto, cuerpo=texto)
            return {}

        def sendmail(self, from_addr, to_addrs, msg, *a, **k):
            if isinstance(to_addrs, str):
                to_addrs = [to_addrs]
            crudo = msg.encode("utf-8") if isinstance(msg, str) else bytes(msg)
            return self._anotar(from_addr, to_addrs, crudo)

        def send_message(self, msg, from_addr=None, to_addrs=None, *a, **k):
            import email.utils
            de = from_addr or msg.get("Sender") or msg.get("From")
            if to_addrs is None:
                to_addrs = [d for _n, d in email.utils.getaddresses(
                    [str(x) for x in (msg.get_all("To", []) + msg.get_all("Cc", []) + msg.get_all("Bcc", []))])]
            elif isinstance(to_addrs, str):
                to_addrs = [to_addrs]
            return self._anotar(de, to_addrs, msg.as_bytes())

        def quit(self):
            REGISTRO.anotar("smtp", "quit")
            return 221, b"bye"

        def close(self):
            pass

    return SMTPDoble


# ---------------------------------------------------------------------------------------- transporte y equipo
def _leer_script(script):
    """El texto de un script: el de un archivo si `script` es una ruta que existe, si no el texto mismo."""
    try:
        if isinstance(script, os.PathLike) or (isinstance(script, str) and len(script) < 1024
                                                and "\n" not in script and os.path.isfile(script)):
            with open(script, encoding="utf-8-sig") as fh:
                return os.path.basename(str(script)), fh.read()
    except OSError:
        pass
    return None, _texto(script)


class Respuestas:
    """Respuestas configuradas de un transporte, en orden: la primera que coincide se usa (y se consume, salvo
    `repetir`)."""

    def __init__(self, cfg):
        cfg = cfg or {}
        self.lista = [dict(r) for r in cfg.get("respuestas") or ()]
        self.defecto = dict({"rc": 0, "salida": "", "error": ""}, **(cfg.get("defecto") or {}))
        self.pcs = dict(cfg.get("pcs") or {})
        self.usadas = []

    def elegir(self, op, nombre, texto):
        for i, r in enumerate(self.lista):
            if i in self.usadas and not r.get("repetir"):
                continue
            if r.get("op", "*") not in ("*", op):
                continue
            marca = r.get("script")
            if marca and marca not in (nombre or "") and marca not in (texto or ""):
                continue
            if not r.get("repetir"):
                self.usadas.append(i)
            return dict(self.defecto, **r)
        return dict(self.defecto)


def _decodificar_variables(variables):
    salida, scripts = {}, []
    for k, v in sorted((variables or {}).items()):
        if isinstance(v, str) and k.upper().endswith("_B64"):
            try:
                t = base64.b64decode(v).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                salida[k] = v
                continue
            if k.upper().endswith("SCRIPT_B64"):
                scripts.append(t)
                salida[k] = {"script": t}
            else:
                salida[k] = t
        else:
            salida[k] = v
    return salida, scripts


def _transporte(op, nivel, script=None, params=None, subido=None, variables=None):
    nombre, texto = (None, None) if script is None else _leer_script(script)
    datos = {"nivel": nivel}
    if texto is not None:
        datos.update(script_nombre=nombre, script=texto)
    if params is not None:
        datos["params"] = [_texto(p) for p in params] if isinstance(params, (list, tuple)) else params
    if variables is not None:
        datos["variables"], _ = _decodificar_variables(variables)
    if subido is not None:
        datos["subido"] = subido
    REGISTRO.anotar("transporte", op, **datos)
    return DOBLES["transporte"].elegir(op, nombre, texto)


def _imprimir(r):
    if r.get("salida"):
        sys.stdout.write(r["salida"])
    if r.get("error"):
        sys.stderr.write(r["error"])


def dc01_runfile(nivel, ruta, argv=None, *resto, **kw):
    r = _transporte("runfile", nivel, script=ruta, params=list(argv or []) + list(resto))
    _imprimir(r)
    return int(r.get("rc", 0))


def dc01_run(nivel, script, *resto, **kw):
    r = _transporte("run", nivel, script=script, params=list(resto) if resto else None)
    _imprimir(r)
    return int(r.get("rc", 0))


def dc01_put(nivel, local, remota, *resto, **kw):
    try:
        with open(local, "rb") as fh:
            datos = fh.read()
        subido = {"nombre": os.path.basename(str(local)), "bytes": len(datos), "sha256": _sha(datos)}
    except OSError as e:
        subido = {"nombre": os.path.basename(str(local)), "error": type(e).__name__}
    r = _transporte("put", nivel, params=[_texto(remota)], subido=subido)
    _imprimir(r)
    return int(r.get("rc", 0))


def dc01_ps_local(nivel, script, capturar=False, variables=None):
    r = _transporte("ps_local", nivel, script=script, variables=variables)
    if r.get("error"):
        sys.stderr.write(r["error"])
    if capturar:
        return int(r.get("rc", 0)), r.get("salida", "")
    if r.get("salida"):
        sys.stdout.write(r["salida"])
    return int(r.get("rc", 0))


def equipo_correr(pc, script, *args, **kw):
    nombre, texto = _leer_script(script)
    REGISTRO.anotar("equipo", "correr", pc=_texto(pc), script_nombre=nombre, script=texto,
                    params=[_texto(a) for a in args])
    r = DOBLES["equipo"].elegir("correr", nombre, texto)
    if int(r.get("rc", 0)) != 0 or r.get("error"):
        return None, r.get("error") or f"rc={r.get('rc')}"          # como el transporte real: (None, error)
    return r.get("salida", ""), None                                    # o (salida, None)


def equipo_pc_ok(pc, *a, **k):
    REGISTRO.anotar("equipo", "pc_ok", pc=_texto(pc))
    return DOBLES["equipo"].pcs.get(pc, pc)


#: El `dc01` de juguete que `lados.py` escribe en el workspace donde la receta lo pide.
TEXTO_DC01 = '''"""dc01 de juguete del comparador: anota cada llamada en el registro de dobles y nunca sale a la red."""
import sys as _sys

_D = _sys.modules["%s"]
ADMIN_PREFIX = "admin"
CRED_PREFIX = "cred"
_prefix = CRED_PREFIX


def cmd_runfile(ruta, argv=None, *resto, **kw):
    return _D.dc01_runfile(_prefix, ruta, argv, *resto, **kw)


def cmd_run(script, *resto, **kw):
    return _D.dc01_run(_prefix, script, *resto, **kw)


def cmd_put(local, remota, *resto, **kw):
    return _D.dc01_put(_prefix, local, remota, *resto, **kw)


def _ps_local(script, capturar=False, **variables):
    return _D.dc01_ps_local(_prefix, script, capturar, variables)
''' % NOMBRE_MODULO

#: Dobles que un gancho puede poner en lugar de un nombre.
PARA_GANCHO = {"equipo.correr": equipo_correr, "equipo.pc_ok": equipo_pc_ok, "transporte.runfile": dc01_runfile,
               "transporte.run": dc01_run, "transporte.put": dc01_put}


# ---------------------------------------------------------------------------------------- programas externos
def _clase_popen(real_popen, permitir, smb):
    import subprocess

    class PopenDoble:
        """`subprocess.Popen` que despacha al doble del programa. Lo que no tiene doble es `FueraDelMundo`."""

        def __init__(self, args, bufsize=-1, executable=None, stdin=None, stdout=None, stderr=None, *a, **kw):
            self.args = args
            argv = shlex.split(args, posix=os.name != "nt") if isinstance(args, str) else [_texto(x) for x in args]
            self._argv = argv
            prog = os.path.basename(argv[0] if argv else "").lower()
            prog = prog[:-4] if prog.endswith(".exe") else prog
            self._prog = prog
            self._texto = bool(kw.get("text") or kw.get("universal_newlines") or kw.get("encoding")
                               or kw.get("errors"))
            self._encoding = kw.get("encoding") or "utf-8"
            self._stdin, self._stdout_modo, self._stderr_modo = stdin, stdout, stderr
            self.pid = 5000 + len(REGISTRO.llamadas)
            self.returncode = None
            self._real = None
            self._resultado = None
            if prog in permitir:
                REGISTRO.anotar("programa", "real", argv=argv)
                self._real = real_popen(args, bufsize, executable, stdin, stdout, stderr, *a, **kw)
                self.stdin, self.stdout, self.stderr = self._real.stdin, self._real.stdout, self._real.stderr
                self.pid = self._real.pid
                return
            self.stdin = io.BytesIO() if stdin == subprocess.PIPE else None
            if stdin != subprocess.PIPE:
                self._correr(None)
            self.stdout = self.stderr = None

        def _correr(self, entrada):
            if self._resultado is not None:
                return self._resultado
            if self._prog == "rpcclient":
                rc, out, err = smb.rpcclient(self._argv)
            elif self._prog == "smbcacls":
                rc, out, err = smb.smbcacls(self._argv)
            else:
                respuestas = (DOBLES.get("programas") or {}).get(self._prog)
                if respuestas is None:
                    REGISTRO.fuera_del_mundo(f"programa sin doble: {self._prog}")
                linea = " ".join(self._argv)
                REGISTRO.anotar("programa", self._prog, argv=self._argv,
                                entrada=None if entrada is None else _texto(entrada))
                elegida = None
                for r in respuestas:
                    if not r.get("si") or r["si"] in linea:
                        elegida = r
                        break
                elegida = elegida or {}
                rc, out, err = int(elegida.get("rc", 0)), elegida.get("salida", ""), elegida.get("error", "")
            self.returncode = rc
            self._resultado = (out, err)
            return self._resultado

        def _salida(self, valor, modo):
            if modo == subprocess.PIPE:
                return valor if self._texto else valor.encode(self._encoding)
            if modo is None and valor:
                destino = sys.stdout
                destino.write(valor)
            return None

        def communicate(self, input=None, timeout=None):
            if self._real is not None:
                r = self._real.communicate(input, timeout)
                self.returncode = self._real.returncode
                return r
            out, err = self._correr(input if input is not None else
                                    (self.stdin.getvalue() if isinstance(self.stdin, io.BytesIO) else None))
            if self._stderr_modo == subprocess.STDOUT:
                out, err = out + err, ""
            return self._salida(out, self._stdout_modo), self._salida(err, self._stderr_modo)

        def wait(self, timeout=None):
            if self._real is not None:
                self.returncode = self._real.wait(timeout)
                return self.returncode
            self._correr(None)
            return self.returncode

        def poll(self):
            if self._real is not None:
                self.returncode = self._real.poll()
            return self.returncode

        def kill(self):
            if self._real is not None:
                self._real.kill()

        terminate = kill

        def send_signal(self, s):
            if self._real is not None:
                self._real.send_signal(s)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            if self._real is not None:
                return self._real.__exit__(*a)
            return False

    return PopenDoble


# -------------------------------------------------------------------------------------------------- ganchos
class _CargadorEnvuelto:
    def __init__(self, original, aplicar):
        self._original, self._aplicar = original, aplicar

    def create_module(self, spec):
        return self._original.create_module(spec)

    def exec_module(self, modulo):
        self._original.exec_module(modulo)
        self._aplicar(modulo)


class Ganchos:
    """Al importarse un módulo de la lista, cambia sus atributos por los dobles."""

    def __init__(self, lista):
        self.por_modulo = {}
        for g in lista or ():
            self.por_modulo.setdefault(g["modulo"], []).append(g)
        self._buscando = set()

    def aplicar(self, modulo):
        for g in self.por_modulo.get(modulo.__name__, ()):
            if "aplicar" in g:
                g["aplicar"](modulo)
                continue
            if "doble" in g:
                valor = PARA_GANCHO[g["doble"]]
            else:
                valor = g.get("valor")
            setattr(modulo, g["nombre"], valor)
            REGISTRO.anotar("gancho", "puesto", modulo=modulo.__name__, nombre=g["nombre"])

    def find_spec(self, nombre, path=None, target=None):
        if nombre not in self.por_modulo or nombre in self._buscando:
            return None
        self._buscando.add(nombre)
        try:
            spec = importlib.util.find_spec(nombre)
        finally:
            self._buscando.discard(nombre)
        if spec is None or spec.loader is None:
            return None
        spec.loader = _CargadorEnvuelto(spec.loader, self.aplicar)
        return spec



# --------------------------------------------------------------------------------------- lo que se niega
_DENEGAR = []
_ORIGINALES = {}


def _revisar(ruta, que):
    """`PermissionError` si `ruta` (dentro del mundo) está en la lista de lo denegado."""
    if isinstance(ruta, int):
        return
    absoluta = os.path.abspath(os.fspath(ruta))
    rel = os.path.relpath(absoluta, _MUNDO).replace("\\", "/") if absoluta.startswith(_MUNDO) else absoluta
    if any(fnmatch.fnmatchcase(rel, p) for p in _DENEGAR):
        REGISTRO.anotar("os", que + "_denegado", ruta=rel)
        raise PermissionError(13, "Permission denied", os.fspath(ruta))


def denegar(patrones):
    """Desde ahora, abrir (`os.open`, `open`) o listar (`os.scandir`) una ruta del mundo que coincide con alguno de
    los `patrones` (relativos al mundo, con comodines) da `PermissionError`. Se pide en la configuración
    (`"denegar"`: vale para todo el escenario) o desde el código de un paso (`dobles.denegar([...])`: vale desde ahí,
    para negar solo lo que sigue de una cadena)."""
    import builtins
    _DENEGAR.extend(patrones or ())
    if not _DENEGAR or _ORIGINALES:
        return
    import io
    _ORIGINALES.update(open=os.open, builtin=builtins.open, scandir=os.scandir)

    def os_open(ruta, flags, mode=0o777, *a, **k):
        _revisar(ruta, "open")
        return _ORIGINALES["open"](ruta, flags, mode, *a, **k)

    def builtin_open(ruta, *a, **k):
        _revisar(ruta, "open")
        return _ORIGINALES["builtin"](ruta, *a, **k)

    def os_scandir(ruta="."):
        _revisar(ruta, "scandir")
        return _ORIGINALES["scandir"](ruta)
    os.open, builtins.open, io.open, os.scandir = os_open, builtin_open, builtin_open, os_scandir

# ------------------------------------------------------------------------------------------------- instalar
def instalar(cfg, mundo, senal=None, estado=None, ganchos=()):
    """Pone todos los dobles. `estado` es lo que dejó el paso anterior de una cadena (`estado()`)."""
    global REGISTRO, _MUNDO
    import socket
    import subprocess

    cfg = dict(cfg or {})
    _MUNDO = os.path.abspath(mundo)
    REGISTRO = Registro(senal)
    smb = SMB(cfg.get("smb"))
    casilla = Casilla(cfg.get("imap"))
    if estado:
        if "smb" in estado:
            smb.cargar(estado["smb"])
        if "imap" in estado:
            casilla = Casilla(estado["imap"])
    DOBLES.clear()
    DOBLES.update(smb=smb, imap=casilla, clamd=Clamd(cfg.get("clamd")), smtp_cfg=cfg.get("smtp") or {},
                  transporte=Respuestas(cfg.get("transporte")), equipo=Respuestas(cfg.get("equipo")),
                  programas=cfg.get("programas") or {})
    if estado:
        DOBLES["transporte"].usadas = list(estado.get("transporte_usadas", []))
        DOBLES["equipo"].usadas = list(estado.get("equipo_usadas", []))

    real_create = socket.create_connection
    real_connect = socket.socket.connect

    def create_connection(address, *a, **k):
        host, puerto = address[0], address[1]
        destino = f"{host}:{puerto}"
        if destino in DOBLES["clamd"].destinos:
            return DOBLES["clamd"].conectar(destino)
        REGISTRO.fuera_del_mundo(f"red: {destino}")

    def connect(self, address):
        if self.family in (socket.AF_INET, getattr(socket, "AF_INET6", None)):
            REGISTRO.fuera_del_mundo(f"red: {address}")
        return real_connect(self, address)

    socket.create_connection = create_connection
    socket.socket.connect = connect
    socket.socket.connect_ex = connect
    DOBLES["_reales"] = {"create_connection": real_create, "connect": real_connect, "popen": subprocess.Popen}

    def poner_imap(imaplib):
        clase = _clase_imap()
        imaplib.IMAP4_SSL = imaplib.IMAP4 = clase

    def poner_smtp(smtplib):
        clase = _clase_smtp()
        smtplib.SMTP_SSL = smtplib.SMTP = clase

    permitir = {p.lower() for p in cfg.get("permitir") or ()}
    subprocess.Popen = _clase_popen(DOBLES["_reales"]["popen"], permitir, smb)

    _DENEGAR.clear()
    denegar(cfg.get("denegar"))

    # imaplib y smtplib se cambian al importarse (importarlos acá le cuesta a cada hijo un tercio de segundo)
    lista = [{"modulo": "imaplib", "aplicar": poner_imap}, {"modulo": "smtplib", "aplicar": poner_smtp}]
    lista += list(ganchos or ()) + list(cfg.get("ganchos") or ())
    g = Ganchos(lista)
    for nombre in list(g.por_modulo):
        if nombre in sys.modules:
            g.aplicar(sys.modules[nombre])
    sys.meta_path.insert(0, g)
    return REGISTRO


def estado():
    """Lo que un paso de una cadena le deja al siguiente."""
    return {"smb": DOBLES["smb"].estado(), "imap": DOBLES["imap"].estado(),
            "transporte_usadas": DOBLES["transporte"].usadas, "equipo_usadas": DOBLES["equipo"].usadas}


def resumen():
    """El estado final de los dobles que guardan algo, para comparar."""
    return {"smb": DOBLES["smb"].estado(), "imap": DOBLES["imap"].resumen()}


def json_dumps(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)
