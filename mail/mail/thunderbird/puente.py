"""El puente entre el adaptador y el complemento de Thunderbird (CONTRATO §7.2).

Thunderbird solo ejecuta JavaScript: el complemento llama a su API y este archivo hace de puente con Python.

    adaptador (Python) ──tubería de Windows──► host (este archivo) ──native messaging──► complemento ──► Thunderbird

- **Host.** Thunderbird lo arranca al cargar el complemento (`runtime.connectNative`), por el lanzador `.bat` que
  registra el instalador. Habla con el complemento por stdin/stdout: 4 bytes de largo (little-endian) y un JSON en
  UTF-8. Lo que va hacia el complemento no puede pasar de 1 MB por mensaje (`MAX_READ` de `NativeMessaging.sys.mjs`):
  un pedido grande viaja partido en trozos que el complemento vuelve a unir.
- **Tubería.** El núcleo no puede ser el host (al host lo arranca Thunderbird, no el agente). El host abre una tubería
  de Windows con nombre al azar y deja en `sesion.json`, al lado suyo, el nombre y una clave nueva. La tubería se crea
  con un descriptor de seguridad que solo deja entrar a la cuenta de la sesión (`D:P(A;;GA;;;<SID>)`), rechaza
  clientes remotos y es la primera instancia de ese nombre. Encima, las dos puntas se prueban la clave con un
  desafío HMAC-SHA256 en los dos sentidos: un proceso que se adelante con el mismo nombre no pasa.
- **Cliente.** `Cliente(carpeta).llamar(orden, args)` lo usa el adaptador.

Solo biblioteca estándar (ctypes para el descriptor de seguridad): el instalador copia este archivo solo, sin el resto
del paquete, y el lanzador lo corre con `python -I`. Por eso no importa nada de `mail`.
"""
import hashlib
import hmac
import itertools
import json
import os
import queue
import secrets
import struct
import sys
import threading
import time

NOMBRE_HOST = "mail.thunderbird.puente"           # la clave del registro y el `name` del manifiesto del host
ID_COMPLEMENTO = "mail-puente@componente.invalid"  # el id del complemento: el único que puede arrancar el host
PROTOCOLO = 1
ARCHIVO_SESION = "sesion.json"
SALUDO = b"mail-thunderbird/1"
TROZO = 128 * 1024        # caracteres por trozo: aun escapados a 6 bytes quedan bajo el MB que acepta el complemento
ESPERA = 120              # segundos que el host espera al complemento por pedido (una redacción tarda)


try:                      # importado como mail.thunderbird.puente; corrido como host (`python -I puente.py`) no hay paquete
    from ..adaptador import ClienteAusente as _Ausente
except ImportError:
    _Ausente = RuntimeError


class PuenteAusente(_Ausente):
    """No hay puente: Thunderbird está cerrado, el complemento no está instalado o el host no está registrado."""


class ErrorComplemento(RuntimeError):
    """El complemento contestó con un error de la API de Thunderbird."""

    def __init__(self, mensaje, tipo=None):
        super().__init__(mensaje)
        self.tipo = tipo


def carpeta_predeterminada():
    """La carpeta de la instalación: `MAIL_THUNDERBIRD_DIR` o `%LOCALAPPDATA%\\mail-thunderbird`."""
    if os.environ.get("MAIL_THUNDERBIRD_DIR"):
        return os.path.abspath(os.environ["MAIL_THUNDERBIRD_DIR"])
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "mail-thunderbird")


# ------------------------------------------------------------------------------------------- native messaging
def _leer_exacto(flujo, n):
    datos = b""
    while len(datos) < n:
        trozo = flujo.read(n - len(datos))
        if not trozo:
            return None
        datos += trozo
    return datos


def leer_mensaje(flujo):
    """Un mensaje de native messaging, o None si se cerró la entrada (Thunderbird se fue)."""
    cabeza = _leer_exacto(flujo, 4)
    if cabeza is None:
        return None
    (largo,) = struct.unpack("<I", cabeza)
    datos = _leer_exacto(flujo, largo)
    if datos is None:
        return None
    return json.loads(datos.decode("utf-8"))


def escribir_mensaje(flujo, obj):
    datos = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    flujo.write(struct.pack("<I", len(datos)) + datos)
    flujo.flush()


def partir(id_, orden, args):
    """Los mensajes de un pedido hacia el complemento: uno solo si entra, o trozos `{id, trozo, fin}`."""
    texto = json.dumps({"orden": orden, "args": args}, ensure_ascii=False, separators=(",", ":"))
    if len(texto) <= TROZO:
        return [{"id": id_, "orden": orden, "args": args}]
    partes = [texto[i:i + TROZO] for i in range(0, len(texto), TROZO)]
    return [{"id": id_, "trozo": p, "fin": i == len(partes) - 1} for i, p in enumerate(partes)]


# ------------------------------------------------------------------------------------------------- desafío
def _firma(clave, *partes):
    return hmac.new(clave, b"".join(partes), hashlib.sha256).digest()


def saludar_como_servidor(con, clave):
    """El host desafía al cliente y, si pasa, le prueba que él también tiene la clave."""
    reto = secrets.token_bytes(32)
    con.send_bytes(SALUDO + b" " + reto)
    resp = con.recv_bytes(256)
    reto_cliente, firma = resp[:32], resp[32:]
    if len(reto_cliente) != 32 or not hmac.compare_digest(firma, _firma(clave, b"cliente", reto, reto_cliente)):
        con.send_bytes(b"no")
        return False
    con.send_bytes(_firma(clave, b"servidor", reto_cliente, reto))
    return True


def saludar_como_cliente(con, clave):
    m = con.recv_bytes(256)
    if not m.startswith(SALUDO + b" "):
        raise PuenteAusente("lo que atiende la tubería no es el puente de mail (otro protocolo)")
    reto = m[len(SALUDO) + 1:]
    reto_cliente = secrets.token_bytes(32)
    con.send_bytes(reto_cliente + _firma(clave, b"cliente", reto, reto_cliente))
    r = con.recv_bytes(256)
    if not hmac.compare_digest(r, _firma(clave, b"servidor", reto_cliente, reto)):
        raise PuenteAusente("el puente no se identificó con la clave de esta sesión: no se le habla")


# ------------------------------------------------------------------------------------------------ tubería
def _sid_usuario():
    """El SID de la cuenta que corre este proceso, en texto (S-1-5-21-…)."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        n = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(n))                            # TokenUser
        buf = ctypes.create_string_buffer(n.value)
        if not advapi32.GetTokenInformation(token, 1, buf, n, ctypes.byref(n)):
            raise ctypes.WinError(ctypes.get_last_error())
        psid = ctypes.c_void_p.from_buffer(buf).value                                   # TOKEN_USER.User.Sid
        texto = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(texto)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return texto.value
        finally:
            kernel32.LocalFree(ctypes.cast(texto, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def _atributos_solo_usuario():
    """SECURITY_ATTRIBUTES con un DACL protegido que da acceso solo a la cuenta de la sesión. Se devuelve el objeto
    (hay que mantenerlo vivo mientras exista la tubería) y su dirección."""
    import ctypes
    from ctypes import wintypes

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    sddl = f"D:P(A;;GA;;;{_sid_usuario()})"
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
    return sa, ctypes.addressof(sa)


def _escucha(nombre):
    """Una `PipeListener` de multiprocessing cuyas instancias llevan el DACL de la sesión y no aceptan remotos."""
    import _winapi
    from multiprocessing.connection import BUFSIZE, PipeListener

    sa, direccion = _atributos_solo_usuario()
    PIPE_REJECT_REMOTE_CLIENTS = 0x00000008

    class Escucha(PipeListener):
        _atributos = sa                 # vivo mientras viva la escucha

        def _new_handle(self, first=False):
            flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
            if first:
                flags |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
            return _winapi.CreateNamedPipe(
                self._address, flags,
                _winapi.PIPE_TYPE_MESSAGE | _winapi.PIPE_READMODE_MESSAGE | _winapi.PIPE_WAIT
                | PIPE_REJECT_REMOTE_CLIENTS,
                _winapi.PIPE_UNLIMITED_INSTANCES, BUFSIZE, BUFSIZE, _winapi.NMPWAIT_WAIT_FOREVER, direccion)

    return Escucha(nombre)


REINTENTOS = 20           # veces que se prueba abrir o reemplazar sesion.json si otro proceso lo tiene tomado
PAUSA = 0.05              # segundos entre intentos (en total, un segundo)


def _reintentar(accion):
    """Corre `accion()`; en Windows un antivirus o el otro extremo pueden tener el archivo tomado un instante y la
    llamada sale con PermissionError: se repite hasta REINTENTOS veces y recién entonces se deja salir."""
    for intento in range(REINTENTOS):
        try:
            return accion()
        except PermissionError:
            if intento == REINTENTOS - 1:
                raise
            time.sleep(PAUSA)


def _escribir_sesion(carpeta, datos):
    ruta = os.path.join(carpeta, ARCHIVO_SESION)
    tmp = ruta + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(datos, fh)
        _reintentar(lambda: os.replace(tmp, ruta))
    finally:
        try:
            os.remove(tmp)          # si el reemplazo salió bien ya no existe; si falló, no queda el .tmp
        except OSError:
            pass
    return ruta


def leer_sesion(carpeta):
    ruta = os.path.join(carpeta, ARCHIVO_SESION)

    def leer():
        with open(ruta, encoding="utf-8") as fh:
            return json.load(fh)
    try:
        return _reintentar(leer)
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------------------------------------------- host
class Host:
    """Lee al complemento por `entrada`, le escribe por `salida` y atiende a los clientes de la tubería."""

    def __init__(self, entrada, salida, carpeta, espera=ESPERA):
        self.entrada, self.salida, self.carpeta, self.espera = entrada, salida, carpeta, espera
        self.pendientes = {}
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self.hola = None
        self.cerrado = threading.Event()
        self.clave = secrets.token_bytes(32)
        self.tuberia = "\\\\.\\pipe\\mail-thunderbird-" + secrets.token_hex(12)
        self.escucha = None

    # --- lado del complemento
    def leer_complemento(self):
        try:
            while True:
                m = leer_mensaje(self.entrada)
                if m is None:
                    break
                if m.get("tipo") == "hola":
                    self.hola = m
                    with self.lock:
                        escribir_mensaje(self.salida, {"tipo": "hola", "host": PROTOCOLO})
                    continue
                q = self.pendientes.get(m.get("id"))
                if q is not None:
                    q.put(m)
        finally:
            self.cerrado.set()
            for q in list(self.pendientes.values()):
                q.put({"ok": False, "error": "Thunderbird cerró el complemento", "tipo": "PuenteAusente"})

    def pedir(self, orden, args, espera=None):
        if self.cerrado.is_set():
            return {"ok": False, "error": "Thunderbird cerró el complemento", "tipo": "PuenteAusente"}
        id_ = next(self.ids)
        q = queue.Queue(1)
        self.pendientes[id_] = q
        try:
            with self.lock:
                for m in partir(id_, orden, args):
                    escribir_mensaje(self.salida, m)
            try:
                return q.get(timeout=espera or self.espera)
            except queue.Empty:
                return {"ok": False, "tipo": "Tiempo",
                        "error": f"el complemento no contestó «{orden}» en {espera or self.espera} s"}
        finally:
            self.pendientes.pop(id_, None)

    # --- lado de la tubería
    def atender(self, con):
        try:
            if not saludar_como_servidor(con, self.clave):
                return
            while True:
                pedido = json.loads(con.recv_bytes().decode("utf-8"))
                orden = pedido.get("orden")
                if orden == "estado":
                    r = {"ok": True, "resultado": {"host": PROTOCOLO, "pid": os.getpid(), "complemento": self.hola}}
                else:
                    r = self.pedir(orden, pedido.get("args") or {}, pedido.get("espera"))
                    r.pop("id", None)
                con.send_bytes(json.dumps(r, ensure_ascii=False).encode("utf-8"))
        except (EOFError, OSError, ValueError):
            pass
        finally:
            try:
                con.close()
            except OSError:
                pass

    def servir(self, escucha=None):
        self.escucha = escucha or _escucha(self.tuberia)
        _escribir_sesion(self.carpeta, {"tuberia": self.tuberia, "clave": self.clave.hex(), "pid": os.getpid(),
                                        "protocolo": PROTOCOLO, "inicio": time.strftime("%Y-%m-%d %H:%M:%S")})
        while not self.cerrado.is_set():
            try:
                con = self.escucha.accept()
            except OSError:
                if self.cerrado.is_set():
                    break
                time.sleep(0.2)
                continue
            threading.Thread(target=self.atender, args=(con,), daemon=True).start()

    def borrar_sesion(self):
        try:
            s = leer_sesion(self.carpeta)
        except (OSError, ValueError):
            return
        if s and s.get("pid") == os.getpid():
            try:
                os.remove(os.path.join(self.carpeta, ARCHIVO_SESION))
            except OSError:
                pass


def _binario(flujo):
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(flujo.fileno(), os.O_BINARY)
    return flujo.buffer if hasattr(flujo, "buffer") else flujo


def main(argv=None):
    """Lo corre Thunderbird por el lanzador, con la ruta del manifiesto y el id del complemento como argumentos
    (no se usan). `--carpeta D` lo corre fuera de la instalación (pruebas)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    carpeta = os.path.dirname(os.path.abspath(__file__))
    if "--carpeta" in argv:
        carpeta = os.path.abspath(argv[argv.index("--carpeta") + 1])
    os.makedirs(carpeta, exist_ok=True)
    host = Host(_binario(sys.stdin), _binario(sys.stdout), carpeta)
    lector = threading.Thread(target=host.leer_complemento, daemon=True)
    lector.start()
    threading.Thread(target=host.servir, daemon=True).start()
    try:
        host.cerrado.wait()
    except KeyboardInterrupt:
        pass
    host.borrar_sesion()
    sys.stderr.flush()
    os._exit(0)          # la escucha queda bloqueada en accept: se sale sin esperarla


# -------------------------------------------------------------------------------------------------- cliente
class Cliente:
    """Lo que usa el adaptador: una conexión por la tubería, autenticada, con pedidos de a uno."""

    def __init__(self, carpeta=None, espera=ESPERA):
        self.carpeta = carpeta or carpeta_predeterminada()
        self.espera = espera
        self._con = None

    def _conectar(self):
        sesion = leer_sesion(self.carpeta)
        falta = ("abrí Thunderbird (con el complemento «Puente de mail» instalado) y repetí; "
                 "si ya está abierto, revisá `python -m mail.thunderbird estado`")
        if not sesion:
            raise PuenteAusente(f"no hay puente de Thunderbird andando ({self.carpeta}): {falta}")
        from multiprocessing.connection import Client
        try:
            con = Client(sesion["tuberia"], family="AF_PIPE")
        except (FileNotFoundError, OSError) as e:
            raise PuenteAusente(f"el puente de Thunderbird no contesta ({e.__class__.__name__}): {falta}") from e
        try:
            saludar_como_cliente(con, bytes.fromhex(sesion["clave"]))
        except (EOFError, OSError) as e:
            con.close()
            raise PuenteAusente(f"el puente cortó el saludo ({e.__class__.__name__}): {falta}") from e
        except Exception:
            con.close()
            raise
        self._con = con

    def llamar(self, orden, args=None, espera=None):
        if self._con is None:
            self._conectar()
        pedido = {"orden": orden, "args": args or {}, "espera": espera or self.espera}
        try:
            self._con.send_bytes(json.dumps(pedido, ensure_ascii=False).encode("utf-8"))
            r = json.loads(self._con.recv_bytes().decode("utf-8"))
        except (EOFError, OSError) as e:
            self.cerrar()
            raise PuenteAusente(f"se cortó la tubería con Thunderbird ({e.__class__.__name__})") from e
        if r.get("ok"):
            return r.get("resultado")
        if r.get("tipo") == "PuenteAusente":
            raise PuenteAusente(r.get("error") or "Thunderbird cerró el complemento")
        raise ErrorComplemento(f"thunderbird: {orden}: {r.get('error')}", r.get("tipo"))

    def cerrar(self):
        if self._con is not None:
            try:
                self._con.close()
            except OSError:
                pass
            self._con = None


if __name__ == "__main__":
    main()
