"""El ejemplo (`ejemplo/`, README «Cómo se comprueba»): la instalación inventada de punta a punta, en un temporal.

Corre **los comandos del README, tal cual están escritos**, cada uno en un proceso aparte: `preparar.py` ->
`ingerir --aplicar` -> `vistas --publicar` -> `consultar buscar` -> `reconstruir arbol`. Cada uno tiene que salir con 0
y con los conteos que fija esta prueba. Si alguien cambia el README, esta prueba corre lo nuevo.

Lo único que la prueba pone por su cuenta es el antivirus: `ingerir --aplicar` no escribe sin un clamd que responda.
Levanta uno de juguete en `127.0.0.1` (un puerto libre, que escribe en la copia de `config.toml`) que contesta
«limpio» a todo. Sin red: solo la interfaz local.
"""
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
COMPONENTE = os.path.dirname(AQUI)
README = os.path.join(COMPONENTE, "README.md")

try:
    import tomllib  # noqa: F401  (el ejemplo trae la configuración en TOML: Python 3.11 o más nuevo)
    HAY_TOML = True
except ImportError:
    HAY_TOML = False


class ClamdDeJuguete:
    """Un clamd que contesta PING, VERSION e INSTREAM («stream: OK») en 127.0.0.1, en un hilo."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.puerto = self.sock.getsockname()[1]
        self.escaneados = 0
        threading.Thread(target=self._aceptar, daemon=True).start()

    def cerrar(self):
        self.sock.close()

    def _aceptar(self):
        while True:
            try:
                con, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._atender, args=(con,), daemon=True).start()

    @staticmethod
    def _leer(con, buf, n):
        while len(buf) < n:
            parte = con.recv(65536)
            if not parte:
                raise ConnectionError("cortó")
            buf += parte
        return buf

    def _atender(self, con):
        with con:
            try:
                buf = b""
                while b"\0" not in buf:
                    buf = self._leer(con, buf, len(buf) + 1)
                comando, _, resto = buf.partition(b"\0")
                if comando == b"zPING":
                    con.sendall(b"PONG\0")
                elif comando == b"zVERSION":
                    con.sendall(b"ClamAV de juguete\0")
                elif comando == b"zINSTREAM":
                    while True:
                        resto = self._leer(con, resto, 4)
                        n = struct.unpack("!I", resto[:4])[0]
                        resto = self._leer(con, resto[4:], n)[n:]
                        if n == 0:
                            break
                    self.escaneados += 1
                    con.sendall(b"stream: OK\0")
            except (OSError, ConnectionError):
                pass


def comandos_del_readme():
    """Las líneas del bloque de código de «Cómo se comprueba», en orden."""
    with open(README, encoding="utf-8") as fh:
        texto = fh.read()
    seccion = texto.split("## Cómo se comprueba", 1)[1]
    bloque = re.search(r"```(?:sh|bash)?\n(.*?)```", seccion, re.S).group(1)
    lineas, actual = [], ""
    for linea in bloque.splitlines():
        actual += linea.rstrip("\\").rstrip() + " " if linea.endswith("\\") else linea
        if not linea.endswith("\\"):
            if actual.strip() and not actual.lstrip().startswith("#"):
                lineas.append(actual.strip())
            actual = ""
    return lineas


@unittest.skipUnless(HAY_TOML, "el ejemplo trae la configuración en TOML: Python 3.11 o más nuevo")
class Ejemplo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.clamd = ClamdDeJuguete()
        self.addCleanup(self.clamd.cerrar)
        self.entorno = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        self.entorno.pop("ARCHIVO_CONFIG", None)
        self.entorno.setdefault("USERNAME", "ANA")
        mail = os.path.join(os.path.dirname(COMPONENTE), "mail")
        self.entorno["PYTHONPATH"] = os.pathsep.join([COMPONENTE, mail, self.entorno.get("PYTHONPATH", "")])

    def correr(self, linea, ej):
        argv = shlex.split(linea)
        self.assertEqual(argv[0], "python", linea)
        argv = [sys.executable, "-B"] + [a.replace("$EJ", ej) for a in argv[1:]]
        r = subprocess.run(argv, cwd=COMPONENTE, env=self.entorno, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual(r.returncode, 0, f"{linea}\n{r.stdout}\n{r.stderr}")
        return r.stdout

    def test_los_comandos_del_readme(self):
        lineas = comandos_del_readme()
        # Las dos primeras arman el entorno del shell: la prueba hace lo mismo.
        self.assertRegex(lineas[0], r'^EJ=')
        self.assertEqual(lineas[2], 'export ARCHIVO_CONFIG="$EJ/config.toml"')
        ej = os.path.join(self._tmp.name, "ejemplo")
        pasos = [lineas[1]] + lineas[3:]
        self.assertEqual([shlex.split(p)[1:4] for p in pasos],
                         [["ejemplo/preparar.py", "$EJ"], ["-m", "archivo", "ingerir"], ["-m", "archivo", "vistas"],
                          ["-m", "archivo", "consultar"], ["-m", "archivo", "reconstruir"]])
        salidas = {}
        for i, linea in enumerate(pasos):
            salidas[i] = self.correr(linea, ej)
            if i == 0:          # el antivirus de juguete, en la copia de la configuración
                ruta = os.path.join(ej, "config.toml")
                with open(ruta, encoding="utf-8") as fh:
                    cfg = fh.read()
                self.assertIn('destino = "127.0.0.1:3310"', cfg)
                with open(ruta, "w", encoding="utf-8") as fh:
                    fh.write(cfg.replace("127.0.0.1:3310", f"127.0.0.1:{self.clamd.puerto}"))
                self.entorno["ARCHIVO_CONFIG"] = ruta

        # ingerir: 6 en el lote, 5 al store (el de «Correo no deseado» queda afuera), nada sin explicar.
        self.assertIn("OK (aplicado)", salidas[1])
        self.assertRegex(salidas[1], r"tar: 6\s+guardados: 5\s+duplicados: 0\s+cuarentena: 0\s+malware: 0\s+"
                                     r"sin_explicar: 0")
        self.assertEqual(self.clamd.escaneados, 5)
        # vistas: publicado, las dos áreas del índice.
        self.assertIn("2 area(s) de indice", salidas[2])
        self.assertIn("OK -- publicado en", salidas[2])
        # consultar: el pedido y su respuesta.
        respuesta = json.loads(salidas[3])
        self.assertEqual((respuesta["estado"], len(respuesta["resultados"])), ("ok", 2))
        self.assertEqual(respuesta["cobertura"]["lotes"], ["L1"])
        # reconstruir arbol: los 5 del store, en sus 4 carpetas, con el cuadre en verde.
        self.assertIn("ítems: 5 (5 mensajes) en 4 carpetas", salidas[4])
        self.assertIn("Cuadre: VERDE", salidas[4])
        with open(os.path.join(ej, "arbol", "cuadre.json"), encoding="utf-8") as fh:
            self.assertTrue(json.load(fh)["verde"])


if __name__ == "__main__":
    unittest.main()
