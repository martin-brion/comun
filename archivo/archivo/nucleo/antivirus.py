r"""antivirus.py - escaneo de cada .eml con clamd (INSTREAM) ANTES de escribirlo al store del fileserver.

Por que: el antivirus del servidor de archivos pone en cuarentena un archivo con malware; si ese archivo es un
.eml del store, el store queda con un hueco que nadie pidio. La defensa es que el malware no llegue: lo que ClamAV
detecta se descarta por la regla con nombre `malware` (queda en la conciliacion del lote con su firma, no en el
store). Lo que el antivirus del servidor igual encuentre despues lo detecta `verificar.py` como archivo faltante.

clamd escucha en el destino de `antivirus.destino` (por defecto 127.0.0.1:3310). Protocolo: https://docs.clamav.net/manual/Usage/Scanning.html
(`zINSTREAM`, trozos con largo de 4 bytes big-endian, cierre con 4 ceros).

    python -c "from archivo.nucleo import antivirus; print(antivirus.Escaner('127.0.0.1:3310').version())"
"""
import socket
import struct
import time

from .. import textos

TROZO = 64 * 1024
MAX_BYTES = 90 * 1024 * 1024   # debajo del StreamMaxLength de clamd (100M en la imagen oficial)
# Un corte transitorio (clamd recargando firmas tras un freshclam, un mail grande por el tunel) no aborta una ingesta
# de horas: se reintenta con espera creciente; si sigue sin responder, NoDisponible (fail-closed, igual que antes).
# Cubre ~30 min.
REINTENTOS = (30, 90, 180, 300, 600, 600)


class NoDisponible(Exception):
    """clamd no responde: con --aplicar la ingesta NO sigue (fail-closed)."""


class Escaner:
    def __init__(self, destino="127.0.0.1:3310", timeout=120):
        host, _, puerto = (destino or "").rpartition(":")
        if not host or not puerto.isdigit():
            raise ValueError(f"--antivirus {destino!r}: se espera host:puerto (p. ej. 127.0.0.1:3310)")
        self.host, self.puerto, self.timeout = host, int(puerto), timeout
        self.destino = destino

    def _conversar(self, comando, cuerpo=None):
        try:
            with socket.create_connection((self.host, self.puerto), timeout=self.timeout) as s:
                s.sendall(b"z" + comando + b"\0")
                if cuerpo is not None:
                    for i in range(0, len(cuerpo), TROZO):
                        trozo = cuerpo[i:i + TROZO]
                        s.sendall(struct.pack("!I", len(trozo)) + trozo)
                    s.sendall(struct.pack("!I", 0))
                resp = b""
                while not resp.endswith(b"\0"):
                    parte = s.recv(4096)
                    if not parte:
                        break
                    resp += parte
        except OSError as e:
            raise NoDisponible(textos.t("antivirus.no_responde", destino=self.destino, error=e)) from e
        return resp.rstrip(b"\0").decode("utf-8", errors="replace").strip()

    def version(self):
        return self._conversar(b"VERSION")

    def disponible(self):
        try:
            return self._conversar(b"PING") == "PONG"
        except NoDisponible:
            return False

    def escanear(self, datos):
        """-> (veredicto, firma): ('limpio', None) · ('malware', '<firma>') · ('sin_escanear', '<motivo>').
        `sin_escanear` = no se pudo decidir (muy grande o error de clamd): el llamador lo cuenta con nombre."""
        if len(datos) > MAX_BYTES:
            return "sin_escanear", f"mayor a {MAX_BYTES // 1048576} MB"
        for espera in REINTENTOS + (None,):
            try:
                r = self._conversar(b"INSTREAM", datos)
                break
            except NoDisponible:
                if espera is None:
                    raise
                time.sleep(espera)
        if r.endswith("OK"):
            return "limpio", None
        if r.endswith("FOUND"):
            return "malware", r.split(":", 1)[-1].strip()[: -len("FOUND")].strip()
        return "sin_escanear", r[:120]
