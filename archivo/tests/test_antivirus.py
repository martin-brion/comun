"""nucleo.antivirus: el protocolo INSTREAM de clamd contra un doble, reintentos y texto de «no responde»."""
import os
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import config  # noqa: E402
from archivo.nucleo import antivirus  # noqa: E402


class Conexion:
    def __init__(self, respuesta, enviados):
        self.respuesta, self.enviados, self.leido = respuesta, enviados, False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def sendall(self, datos):
        self.enviados.append(bytes(datos))

    def recv(self, n):
        if self.leido:
            return b""
        self.leido = True
        return self.respuesta


class Clamd:
    """Un clamd de juguete: contesta según lo que se le manda."""

    def __init__(self, caido=0):
        self.caido, self.enviados, self.llamadas = caido, [], 0

    def __call__(self, direccion, timeout=None):
        self.llamadas += 1
        if self.caido:
            self.caido -= 1
            raise ConnectionRefusedError("rechazada")
        pedido = []
        self.enviados.append(pedido)
        return _Dinamica(pedido)


class _Dinamica(Conexion):
    def __init__(self, pedido):
        super().__init__(b"", pedido)

    def recv(self, n):
        if self.leido:
            return b""
        self.leido = True
        crudo = b"".join(self.enviados)
        if crudo.startswith(b"zPING"):
            return b"PONG\0"
        if crudo.startswith(b"zVERSION"):
            return b"ClamAV 1.0\0"
        return b"stream: Eicar-Prueba FOUND\0" if b"MALWARE" in crudo else b"stream: OK\0"


class Antivirus(unittest.TestCase):
    def setUp(self):
        config.reiniciar()
        self.clamd = Clamd()
        p = mock.patch.object(antivirus.socket, "create_connection", self.clamd)
        p.start()
        self.addCleanup(p.stop)
        self.espera = []
        q = mock.patch.object(antivirus.time, "sleep", self.espera.append)
        q.start()
        self.addCleanup(q.stop)
        self.addCleanup(config.reiniciar)

    def test_protocolo(self):
        esc = antivirus.Escaner("127.0.0.1:3310")
        self.assertTrue(esc.disponible())
        self.assertEqual(esc.version(), "ClamAV 1.0")
        self.assertEqual(esc.escanear(b"texto limpio"), ("limpio", None))
        self.assertEqual(esc.escanear(b"un MALWARE"), ("malware", "Eicar-Prueba"))
        pedido = b"".join(self.clamd.enviados[-1])
        self.assertTrue(pedido.startswith(b"zINSTREAM\0"))
        self.assertTrue(pedido.endswith(struct.pack("!I", 0)))

    def test_trozos(self):
        antivirus.Escaner("h:1").escanear(b"x" * (antivirus.TROZO + 5))
        enviados = self.clamd.enviados[-1]
        self.assertEqual(len(enviados), 1 + 2 + 1)

    def test_muy_grande(self):
        self.assertEqual(antivirus.Escaner("h:1").escanear(b"0" * (antivirus.MAX_BYTES + 1))[0], "sin_escanear")

    def test_destino_invalido(self):
        for malo in ("sin-puerto", "h:x", ":3310", ""):
            with self.assertRaises(ValueError):
                antivirus.Escaner(malo)

    def test_reintenta_y_sigue(self):
        self.clamd.caido = 2
        self.assertEqual(antivirus.Escaner("h:1").escanear(b"ok"), ("limpio", None))
        self.assertEqual(self.espera, list(antivirus.REINTENTOS[:2]))

    def test_caido_para_siempre(self):
        self.clamd.caido = 100
        esc = antivirus.Escaner("h:1")
        self.assertFalse(esc.disponible())
        with self.assertRaises(antivirus.NoDisponible):
            esc.escanear(b"x")
        self.assertEqual(self.espera, list(antivirus.REINTENTOS))

    def test_texto_generico_y_de_la_instalacion(self):
        self.clamd.caido = 1
        with self.assertRaisesRegex(antivirus.NoDisponible, r"^clamd en h:1 no responde \(rechazada\)$"):
            antivirus.Escaner("h:1").version()
        config.registrar({"textos": {"antivirus.no_responde": "clamd en {destino}: {error}; abrí el túnel"}})
        self.clamd.caido = 1
        with self.assertRaisesRegex(antivirus.NoDisponible, "^clamd en h:1: rechazada; abrí el túnel$"):
            antivirus.Escaner("h:1").version()


if __name__ == "__main__":
    unittest.main()
