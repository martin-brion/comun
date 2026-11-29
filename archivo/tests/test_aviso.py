"""aviso (motor) y plugins.correo: decidir, sanear, cola y main con el envío doble; SMTP sobre un doble."""
import contextlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo import aviso, config, extensiones as ext, puntos, secretos, textos  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from archivo.plugins import correo  # noqa: E402

AHORA = 1768478400.0

# Los textos genéricos que `archivo/textos.py` tiene que traer (pedido al dueño de textos): mientras no estén, la
# prueba los suma sin tocar el módulo.
GENERICOS = {
    "aviso.avisa_el_monitor": "la corrida falló; avisa el monitor en su próxima vuelta ({motivo})",
    "aviso.ya_aviso": "la corrida falló; el monitor no está mirando ({motivo}) y el aviso de hoy ya salió",
    "aviso.mandada": "aviso mandado a {para} (de respaldo: {motivo})",
    "aviso.sin_credenciales": "sin {credencial}_* en el gestor de secretos: no puedo avisar (ver el log de la corrida)",
    "aviso.asunto": "Falló la corrida del archivo de correo",
    "aviso.cuerpo": "La corrida del archivo de correo terminó con error ({hora}). Aviso de respaldo: {motivo}",
    "aviso.cola": "Últimas {n} líneas del log de la corrida (saneadas):",
}


class SMTPDoble:
    anotado = []
    falla = False

    def __init__(self, host, puerto, context=None, timeout=None):
        if SMTPDoble.falla:
            raise ConnectionRefusedError("sin red")
        SMTPDoble.anotado.append(("conectar", host, puerto))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, u, p):
        SMTPDoble.anotado.append(("login", u, p))

    def send_message(self, m):
        SMTPDoble.anotado.append(("enviar", m["From"], m["To"], m["Subject"], m.get_content()))


def _correr(f, *a, **k):
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        r = f(*a, **k)
    return r, salida.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        faltan = {k: v for k, v in GENERICOS.items() if k not in textos.TEXTOS}
        for p in (mock.patch.dict(textos.TEXTOS, faltan),
                  mock.patch.dict(textos.CAMPOS, {k: frozenset(textos.campos(v)) for k, v in faltan.items()})):
            p.start()
            self.addCleanup(p.stop)
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        self.addCleanup(secretos.registrar, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        SMTPDoble.anotado, SMTPDoble.falla = [], False
        p = mock.patch("smtplib.SMTP_SSL", SMTPDoble)
        p.start()
        self.addCleanup(p.stop)


class Puras(Base):
    def test_sanear(self):
        self.assertEqual(aviso.sanear("de ana@ejemplo.test a otra@x.test"), "de (direccion) a (direccion)")
        self.assertEqual(aviso.sanear("caracteres <b>{raros}</b>\n\ty"), "caracteres b raros /b y")
        self.assertEqual(len(aviso.sanear("x" * 500)), 200)
        self.assertEqual(aviso.sanear("abcdefghij" * 5, largo=12), "abcdefghijab")

    def test_cola(self):
        log = self.dir / "correr.log"
        log.write_text("".join(f"linea {i} de x@y.test\n" for i in range(100)), encoding="utf-8")
        c = aviso.cola(log, 30)
        self.assertEqual((len(c), c[-1]), (30, "linea 99 de (direccion)"))
        self.assertEqual(aviso.cola(self.dir / "no-existe"), [])
        with mock.patch.object(aviso, "LOG", None):
            self.assertEqual(aviso.cola(), [])
        with mock.patch.object(aviso, "LOG", log):
            self.assertEqual(len(aviso.cola()), 30)

    def test_decidir(self):
        d = aviso.decidir
        self.assertEqual(d(AHORA, True, None), "vigia")
        self.assertEqual(d(AHORA, False, None), "mandar")
        self.assertEqual(d(AHORA, False, {"ultimo_aviso": AHORA - 3600}), "ya")
        self.assertEqual(d(AHORA, False, {"ultimo_aviso": AHORA - 25 * 3600}), "mandar")
        self.assertEqual(d(AHORA, False, {"ultimo_aviso": "ayer"}), "mandar")

    def test_constantes_salen_de_la_configuracion(self):
        config.registrar({"aviso.host": "smtp.ejemplo.test", "aviso.para": ["a@ejemplo.test", "b@ejemplo.test"],
                          "aviso.log": "/var/l/c.log", "aviso.estado": "/var/l/e.json", "servicio.base": "/var/l"})
        try:
            importlib.reload(aviso)
            self.assertEqual((aviso.HOST, aviso.PARA), ("smtp.ejemplo.test", "a@ejemplo.test, b@ejemplo.test"))
            self.assertEqual((aviso.LOG, aviso.ESTADO_ALERTA, aviso.BASE),
                             (Path("/var/l/c.log"), Path("/var/l/e.json"), Path("/var/l")))
        finally:
            config.reiniciar()
            importlib.reload(aviso)
        self.assertIsNone(aviso.HOST)


class Main(Base):
    def _main(self, sano, estado, **k):
        enviados = []
        r, out = _correr(aviso.main, AHORA, enviar=lambda *a: enviados.append(a), sano_fn=lambda t: sano,
                         estado=estado, **k)
        return r, out, enviados

    def test_con_el_monitor_sano_no_manda(self):
        estado = self.dir / "e.json"
        r, out, env = self._main((True, "miró hace 10 min"), estado)
        self.assertEqual((r, env, estado.exists()), (0, [], False))
        self.assertIn("avisa el monitor", out)
        self.assertIn("(miró hace 10 min)", out)

    def test_ya_aviso_hoy(self):
        estado = self.dir / "e.json"
        estado.write_text(json.dumps({"ultimo_aviso": AHORA - 3600}), encoding="utf-8")
        r, out, env = self._main((False, "no está"), estado)
        self.assertEqual((r, env), (0, []))
        self.assertIn("ya salió", out)

    def test_manda_y_guarda_el_estado(self):
        config.registrar({"aviso.credencial": "AVISO_PRUEBA", "aviso.para": ["ana@ejemplo.test"]})
        secretos.registrar({"AVISO_PRUEBA_USER": "avisos@ejemplo.test", "AVISO_PRUEBA_PASS": "clave-x"}.get)
        log = self.dir / "c.log"
        log.write_text("falló algo de ana@ejemplo.test\n", encoding="utf-8")
        estado = self.dir / "e.json"
        with mock.patch.object(aviso, "PARA", "ana@ejemplo.test"):
            r, out, env = self._main((False, "sin monitor"), estado, log=log)
        self.assertEqual(r, 0)
        asunto, cuerpo, u, p = env[0]
        self.assertEqual((u, p), ("avisos@ejemplo.test", "clave-x"))
        self.assertEqual(asunto, GENERICOS["aviso.asunto"])
        self.assertIn("sin monitor", cuerpo)
        self.assertIn("  falló algo de (direccion)", cuerpo)
        self.assertNotIn("ana@", cuerpo)
        self.assertEqual(json.loads(estado.read_text(encoding="utf-8")), {"ultimo_aviso": AHORA})
        self.assertIn("mandado a ana@ejemplo.test", out)

    def test_sin_credenciales_sale_con_texto(self):
        config.registrar({"aviso.credencial": "AVISO_PRUEBA"})
        secretos.registrar(lambda n: None)
        with self.assertRaises(SystemExit) as c:
            self._main((False, ""), self.dir / "e.json")
        self.assertIn("sin AVISO_PRUEBA_*", str(c.exception.code))

    def test_los_extras_de_la_instalacion_mandan(self):
        env = []
        with mock.patch.object(aviso, "armar", lambda m, l, a: ("asunto casa", "cuerpo " + m), create=True), \
                mock.patch.object(aviso, "vigia_sano", lambda a: (True, "m"), create=True):
            r, out = _correr(aviso.main, AHORA, estado=self.dir / "e.json")
            self.assertIn("avisa el monitor", out)
            r, out = _correr(aviso.main, AHORA, enviar=lambda *a: env.append(a), sano_fn=lambda a: (False, "x"),
                             estado=self.dir / "e.json")
        self.assertEqual(env, [("asunto casa", "cuerpo x", None, None)])

    def test_proveedor_ninguno_no_manda_ni_pide_secretos(self):
        secretos.registrar(lambda n: self.fail("no se leen secretos: " + n))
        r, out = _correr(aviso.main, AHORA, estado=self.dir / "e.json")
        self.assertEqual(r, 0)
        self.assertIn("mandado a", out)
        self.assertEqual(SMTPDoble.anotado, [])

    def test_estado_no_escribible_se_ignora(self):
        r, _ = _correr(aviso.main, AHORA, estado=self.dir)    # una carpeta: write_text falla con OSError
        self.assertEqual(r, 0)

    def test_como_script(self):
        estado = self.dir / "e.json"
        with self.assertRaises(SystemExit) as c, contextlib.redirect_stdout(io.StringIO()):
            aviso.como_script(["--estado", str(estado), "--ahora", "1000", "--desconocida"])
        self.assertEqual(c.exception.code, 0)
        self.assertEqual(json.loads(estado.read_text(encoding="utf-8")), {"ultimo_aviso": 1000.0})


class Correo(Base):
    def setUp(self):
        super().setUp()
        config.registrar({"proveedores.aviso": "correo", "aviso.host": "smtp.ejemplo.test", "aviso.puerto": 465,
                          "aviso.para": ["ana@ejemplo.test", "bea@ejemplo.test"], "aviso.credencial": "AVISO_PRUEBA"})

    def test_cumple_el_punto(self):
        ext.cargar_incluidos()
        self.assertIs(puntos.proveedor("aviso"), correo)
        self.assertEqual([d for d in ext.diagnosticos() if "/correo" in d], [])

    def test_avisar_lee_los_secretos(self):
        secretos.registrar({"AVISO_PRUEBA_USER": "avisos@ejemplo.test", "AVISO_PRUEBA_PASS": "clave-x"}.get)
        correo.avisar("asunto", "cuerpo\n")
        self.assertEqual(SMTPDoble.anotado, [
            ("conectar", "smtp.ejemplo.test", 465), ("login", "avisos@ejemplo.test", "clave-x"),
            ("enviar", "avisos@ejemplo.test", "ana@ejemplo.test, bea@ejemplo.test", "asunto", "cuerpo\n")])

    def test_avisar_sin_secretos(self):
        secretos.registrar(lambda n: None)
        with self.assertRaises(ConfigError):
            correo.avisar("a", "b")
        self.assertEqual(SMTPDoble.anotado, [])

    def test_mandar_usa_las_credenciales_dadas(self):
        secretos.registrar(lambda n: self.fail("ya estaban leídas"))
        aviso.mandar("a", "b\n", "otro@ejemplo.test", "otra")
        self.assertIn(("login", "otro@ejemplo.test", "otra"), SMTPDoble.anotado)

    def test_el_canal_que_falla_propaga(self):
        SMTPDoble.falla = True
        with self.assertRaises(ConnectionRefusedError):
            aviso.mandar("a", "b\n", "otro@ejemplo.test", "otra")

    def test_message_id_con_el_dominio_del_remitente(self):
        creado = []
        real = correo.make_msgid
        with mock.patch.object(correo, "make_msgid", lambda domain=None: creado.append(domain) or real(domain=domain)):
            correo.enviar("a", "b\n", "x@dom.test", "p")
        self.assertEqual(creado, ["dom.test"])


if __name__ == "__main__":
    unittest.main()
