"""La vigilancia continua de 0.6.0 (CONTRATO §9): `chequear` y sus cuatro tipos de chequeo, sus incidentes y sus avisos,
su candado propio y el latido para un monitor fuera de banda. Sin red: un `pedir` de mentira para https y RDAP, una
función de conexión TLS de mentira y comandos de mentira (scripts de Python que corren acá)."""
import contextlib
import http.client
import io
import json
import os
import ssl
import sys
import tempfile
import time
import unittest
import urllib.request
import urllib.response
from unittest import mock

from vigia import __main__ as cli
from vigia import chequeos, config, corrida, estado, fuentes

import datos
from datos import AHORA, Red
from test_ejecutor import Base

MIN = 60
DIA = 86400
WEB = "https://www.ejemplo.test/salud"
RDAP = "https://rdap.ejemplo.test/domain/ejemplo.test"
_MESES = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def vence_tls(ts):
    """`notAfter` como lo da un certificado: «Jan  5 08:00:00 2027 GMT», sin depender del idioma del sistema."""
    t = time.gmtime(ts)
    return f"{_MESES[t.tm_mon - 1]} {t.tm_mday:2d} {t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d} {t.tm_year} GMT"


def rdap(*eventos):
    return json.dumps({"objectClassName": "domain", "ldhName": "ejemplo.test",
                       "events": [{"eventAction": a, "eventDate": f} for a, f in eventos]}).encode()


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def sin_red(url, cabeceras=None, **_):
    raise fuentes.FuenteError("URLError")


class ConTmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def script(self, nombre, codigo):
        """Un comando de mentira: un script de Python que corre acá, en lista."""
        ruta = os.path.join(self.tmp.name, nombre + ".py")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(codigo)
        return [sys.executable, ruta]

    def config(self, chequeos_=(), **cambios):
        return config.validar(datos.config(self.tmp.name, chequeos=list(chequeos_), **cambios))


class Configuracion(ConTmp):
    def test_los_valores_de_fabrica(self):
        cfg = self.config([{"nombre": "web", "tipo": "https", "url": WEB},
                           {"nombre": "cert", "tipo": "certificado", "host": "www.ejemplo.test"},
                           {"nombre": "dominio", "tipo": "dominio", "url": RDAP},
                           {"nombre": "app", "tipo": "comando", "comando": ["sensor", "app"]}])
        web, cert, dom, app = cfg["chequeos"]
        self.assertEqual((web["cada_min"], web["tolerancia_min"], web["tope_s"], web["estados"], web["contiene"]),
                         (5, 10, 20, [200], None))
        self.assertEqual((cert["puerto"], cert["dias_minimos"], cert["cada_min"]), (443, 21, 60))
        self.assertEqual((dom["dias_minimos"], dom["cada_min"]), (30, 1440))
        self.assertEqual((app["cada_min"], app["tope_s"], app["comando"]), (5, 60, ["sensor", "app"]))
        self.assertIsNone(cfg["latido"])
        self.assertEqual(config.validar(datos.config(self.tmp.name))["chequeos"], [])

    def test_lo_fuera_de_forma_no_carga(self):
        malos = [
            {"nombre": "web", "tipo": "https", "url": "http://www.ejemplo.test/"},             # solo https
            {"nombre": "web", "tipo": "https", "url": "https://u:clave@www.ejemplo.test/"},    # sin credenciales
            {"nombre": "web", "tipo": "https", "url": "https://www.ejemplo.test/ x"},
            {"nombre": "web", "tipo": "ping", "url": WEB},
            {"nombre": "web", "tipo": "https", "url": WEB, "host": "www.ejemplo.test"},        # clave de otro tipo
            {"nombre": "Web", "tipo": "https", "url": WEB},
            {"nombre": "sin-medir-web", "tipo": "https", "url": WEB},                         # nombre reservado
            {"nombre": "web", "tipo": "https", "url": WEB, "cada_min": 0},
            {"nombre": "web", "tipo": "https", "url": WEB, "tope_s": 301},
            {"nombre": "web", "tipo": "https", "url": WEB, "estados": []},
            {"nombre": "web", "tipo": "https", "url": WEB, "contiene": ""},
            {"nombre": "cert", "tipo": "certificado", "host": "WWW.ejemplo.test"},
            {"nombre": "cert", "tipo": "certificado", "host": "www.ejemplo.test", "puerto": 70000},
            {"nombre": "cert", "tipo": "certificado", "host": "www.ejemplo.test", "dias_minimos": -1},
            {"nombre": "dom", "tipo": "dominio", "url": "rdap.ejemplo.test/domain/ejemplo.test"},
            {"nombre": "app", "tipo": "comando", "comando": "sensor app"},
        ]
        for malo in malos:
            with self.subTest(malo=malo), self.assertRaises(config.ConfigError):
                self.config([malo])
        with self.assertRaises(config.ConfigError):
            self.config([{"nombre": "web", "tipo": "https", "url": WEB}] * 2)            # nombre repetido
        with self.assertRaises(config.ConfigError):
            self.config(latido="/usr/local/sbin/latido")                                  # en lista
        with self.assertRaises(config.ConfigError):
            config.validar(datos.config(self.tmp.name, chequeos={"web": {"tipo": "https", "url": WEB}}))

    def test_el_ejemplo_carga(self):
        cfg = config.cargar(os.path.join(os.path.dirname(__file__), "..", "ejemplo", "vigia.json"))
        self.assertEqual(sorted(c["tipo"] for c in cfg["chequeos"]), sorted(config.TIPOS_CHEQUEO))
        self.assertTrue(cfg["latido"])


class Https(ConTmp):
    def medir(self, red, **ch):
        c = self.config([{"nombre": "web", "tipo": "https", "url": WEB, **ch}])["chequeos"][0]
        return chequeos.medir(c, AHORA, pedir=red)

    def test_bien_mal_y_el_texto_esperado(self):
        red = Red({WEB: (200, {}, b"estado: ok")})
        self.assertEqual(self.medir(red, contiene="ok"), ("bien", "respondió 200"))
        self.assertEqual(red.pedidos, [(WEB, {"Accept": "*/*"})])                          # solo la url declarada
        self.assertEqual(self.medir(red, contiene="listo"), ("mal", "respondió 200, pero sin el texto esperado"))
        self.assertEqual(self.medir(Red({WEB: (503, {}, b"")})), ("mal", "respondió 503"))
        self.assertEqual(self.medir(Red({WEB: (302, {}, b"")}), estados=[200, 302]), ("bien", "respondió 302"))

    def test_no_llegar_es_mal(self):
        self.assertEqual(self.medir(sin_red), ("mal", "no se pudo llegar (URLError)"))


class Certificado(ConTmp):
    def medir(self, conectar, **ch):
        c = self.config([{"nombre": "cert", "tipo": "certificado", "host": "www.ejemplo.test", **ch}])["chequeos"][0]
        return chequeos.medir(c, AHORA, conectar=conectar)

    def test_los_dias_que_le_quedan(self):
        llamadas = []

        def conectar(host, puerto, tope):
            llamadas.append((host, puerto, tope))
            return {"notAfter": vence_tls(AHORA + 60 * DIA)}
        self.assertEqual(self.medir(conectar),
                         ("bien", "el certificado de www.ejemplo.test:443 vence el 2027-03-16: faltan 60 días"))
        self.assertEqual(llamadas, [("www.ejemplo.test", 443, 20)])
        resultado, detalle = self.medir(lambda *a: {"notAfter": vence_tls(AHORA + 10 * DIA)}, puerto=8443)
        self.assertEqual((resultado, detalle), ("mal", "el certificado de www.ejemplo.test:8443 vence el 2027-01-25: "
                                                       "faltan 10 días (el mínimo es 21)"))
        self.assertEqual(self.medir(lambda *a: {"notAfter": vence_tls(AHORA + 10 * DIA)}, dias_minimos=7)[0], "bien")

    def test_un_certificado_que_no_valida_es_mal(self):
        def conectar(*a):
            e = ssl.SSLCertVerificationError(1, "certificate verify failed")
            e.verify_message = "certificate has expired"
            raise e
        self.assertEqual(self.medir(conectar),
                         ("mal", "el certificado de www.ejemplo.test:443 no valida (certificate has expired)"))

    def test_una_conexion_que_falla_es_desconocido(self):
        def conectar(*a):
            raise ConnectionRefusedError()
        self.assertEqual(self.medir(conectar)[0], "desconocido")
        self.assertEqual(self.medir(lambda *a: {})[0], "desconocido")                     # sin fecha de vencimiento
        self.assertEqual(self.medir(lambda *a: {"notAfter": "pronto"})[0], "desconocido")

    def test_la_conexion_de_verdad_valida_el_nombre_y_no_manda_nada(self):
        """`conectar_tls` con un socket de mentira: pide validación y el nombre (SNI), y no escribe nada."""
        hechos = {}

        class Socket:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def getpeercert(self):
                return {"notAfter": vence_tls(AHORA + 40 * DIA)}

        class Contexto:
            verify_mode = ssl.CERT_REQUIRED
            check_hostname = True

            def wrap_socket(self, s, server_hostname=None):
                hechos["nombre"] = server_hostname
                return Socket()

        with mock.patch.object(chequeos.socket, "create_connection", return_value=Socket()) as conexion, \
                mock.patch.object(chequeos.ssl, "create_default_context", return_value=Contexto()):
            cert = chequeos.conectar_tls("www.ejemplo.test", 443, 5)
        conexion.assert_called_once_with(("www.ejemplo.test", 443), timeout=5)
        self.assertEqual((hechos["nombre"], cert["notAfter"]), ("www.ejemplo.test", vence_tls(AHORA + 40 * DIA)))
        contexto = ssl.create_default_context()
        self.assertEqual((contexto.verify_mode, contexto.check_hostname), (ssl.CERT_REQUIRED, True))


class Dominio(ConTmp):
    def medir(self, red, **ch):
        c = self.config([{"nombre": "dominio", "tipo": "dominio", "url": RDAP, **ch}])["chequeos"][0]
        return chequeos.medir(c, AHORA, pedir=red)

    def test_el_vencimiento_por_rdap(self):
        red = Red({RDAP: (200, {}, rdap(("registration", "2020-01-01T00:00:00Z"), ("expiration", iso(AHORA + 90 * DIA))))})
        self.assertEqual(self.medir(red), ("bien", "el dominio vence el 2027-04-15: faltan 90 días"))
        self.assertIn("application/rdap+json", red.pedidos[0][1]["Accept"])
        red = Red({RDAP: (200, {}, rdap(("expiration", iso(AHORA + 10 * DIA))))})
        self.assertEqual(self.medir(red), ("mal", "el dominio vence el 2027-01-25: faltan 10 días (el mínimo es 30)"))
        red = Red({RDAP: (200, {}, rdap(("expiration", iso(AHORA - DIA))))})
        self.assertEqual(self.medir(red), ("mal", "el dominio venció el 2027-01-14"))

    def test_fechas_con_fraccion_y_con_zona(self):
        self.assertEqual(chequeos.vencimiento_rdap(rdap(("expiration", "2027-03-01T00:00:00.000-03:00"))),
                         chequeos.vencimiento_rdap(rdap(("expiration", "2027-03-01T03:00:00Z"))))
        # Con dos vencimientos, el más cercano.
        self.assertEqual(chequeos.vencimiento_rdap(rdap(("expiration", "2027-05-01T00:00:00Z"),
                                                        ("expiration", "2027-03-01T03:00:00Z"))),
                         chequeos.vencimiento_rdap(rdap(("expiration", "2027-03-01T03:00:00Z"))))

    def test_lo_que_no_se_entiende_es_desconocido(self):
        for cuerpo in (b"<html>", b"[]", rdap(("registration", "2020-01-01T00:00:00Z")),
                       rdap(("expiration", "el año que viene")), rdap(("expiration", "2027-02-30T00:00:00Z")),
                       json.dumps({"events": {"eventAction": "expiration"}}).encode()):
            with self.subTest(cuerpo=cuerpo):
                self.assertEqual(self.medir(Red({RDAP: (200, {}, cuerpo)}))[0], "desconocido")
        self.assertEqual(self.medir(Red()), ("desconocido", "el RDAP respondió 404"))
        self.assertEqual(self.medir(sin_red)[0], "desconocido")


class Comando(ConTmp):
    def medir(self, comando, **ch):
        c = self.config([{"nombre": "app", "tipo": "comando", "comando": comando, **ch}])["chequeos"][0]
        return chequeos.medir(c, AHORA)

    def test_cero_es_bien_y_otro_codigo_mal_con_lo_que_ve(self):
        self.assertEqual(self.medir(self.script("bien", "print('cola: 3 mensajes')")), ("bien", "cola: 3 mensajes"))
        sensor = self.script("mal", "import sys\nprint('cola: 340 mensajes')\nprint('otra linea')\nsys.exit(2)")
        self.assertEqual(self.medir(sensor), ("mal", "salió con 2: cola: 340 mensajes"))
        solo_errores = self.script("err", "import sys\nsys.stderr.write('sin espacio en el disco\\n')\nsys.exit(1)")
        self.assertEqual(self.medir(solo_errores), ("mal", "salió con 1: sin espacio en el disco"))

    def test_la_primera_linea_saneada(self):
        sensor = self.script("sucio", "import sys\nsys.stdout.write('\\x1b[31mrojo\\x07 ' + 'x' * 400 + '\\n')\nsys.exit(1)")
        resultado, detalle = self.medir(sensor)
        linea = detalle.split(": ", 1)[1]
        self.assertEqual((resultado, len(linea)), ("mal", 200))
        self.assertTrue(linea.startswith("[31mrojo xxx"))
        self.assertTrue(all(c.isprintable() for c in detalle))

    def test_si_no_existe_o_no_termina_es_desconocido(self):
        self.assertEqual(self.medir([os.path.join(self.tmp.name, "no-existe")])[0], "desconocido")
        lento = self.script("lento", "import time\ntime.sleep(30)")
        self.assertEqual(self.medir(lento, tope_s=1), ("desconocido", "no terminó en 1 s"))

    def test_una_senal_no_es_un_codigo_del_sensor(self):
        c = self.config([{"nombre": "app", "tipo": "comando", "comando": ["sensor"]}])["chequeos"][0]
        self.assertEqual(chequeos.medir(c, AHORA, correr=lambda a, t: (-9, b""))[0], "desconocido")


class Pasada(ConTmp):
    """`chequear` entero: qué toca, los incidentes y sus avisos en la misma pasada."""

    def setUp(self):
        super().setUp()
        self.red = Red({WEB: (200, {}, b"ok")})
        self.salidas = {}                              # nombre del sensor -> (código, salida)
        self.avisos = []
        self.cfg = self.config([{"nombre": "web", "tipo": "https", "url": WEB},
                                {"nombre": "app", "tipo": "comando", "comando": ["sensor", "app"], "tolerancia_min": 0}],
                               aviso=["avisar"])

    def correr(self, argv, tope):
        return self.salidas.get(argv[1], (0, b"todo en orden"))

    def avisador(self, argv, tope):
        with open(argv[-1], encoding="utf-8") as f:
            self.avisos.append((os.path.basename(argv[-1]), f.read()))
        return 0

    def chequear(self, ahora, cfg=None, **k):
        k.setdefault("pedir", self.red)
        return chequeos.chequear(cfg or self.cfg, ahora, correr=self.correr, avisador=self.avisador, **k)

    def abiertos(self):
        db = estado.abrir(self.cfg["estado_dir"])
        try:
            return {i["id"]: i["texto"] for i in estado.incidentes(db)}
        finally:
            db.close()

    def test_un_tropiezo_no_se_avisa_y_lo_que_dura_si_en_la_misma_pasada(self):
        self.red.respuestas[WEB] = (503, {}, b"")
        self.chequear(AHORA)
        self.chequear(AHORA + 5 * MIN)
        self.assertEqual((self.abiertos(), self.avisos), ({}, []))
        self.chequear(AHORA + 10 * MIN)
        self.assertEqual(list(self.abiertos()), ["chequeo-web"])
        self.assertEqual(self.abiertos()["chequeo-web"],
                         f"El chequeo web ({WEB}) da mal hace 10 min o más: respondió 503.")
        self.assertEqual([a for a, _ in self.avisos], ["chequeo-web.txt"])
        self.red.respuestas[WEB] = (200, {}, b"ok")
        self.chequear(AHORA + 15 * MIN)
        self.assertEqual(self.abiertos(), {})
        self.assertEqual([a for a, _ in self.avisos], ["chequeo-web.txt", "chequeo-web.cerrado.txt"])

    def test_el_sensor_dice_que_ve_y_lo_desconocido_no_cierra(self):
        self.salidas["app"] = (3, b"la app fiscal no sella desde las 07:40\n")
        self.chequear(AHORA)
        self.assertEqual(self.abiertos(), {"chequeo-app": "El chequeo app (sensor de la instancia) da mal: salió con 3: "
                                                          "la app fiscal no sella desde las 07:40."})
        self.assertIn("la app fiscal no sella desde las 07:40", self.avisos[0][1])
        self.salidas["app"] = (None, b"no termin\xc3\xb3 en 60 s")
        self.chequear(AHORA + 5 * MIN)
        self.chequear(AHORA + DIA)
        self.assertEqual(list(self.abiertos()), ["chequeo-app"])                       # todavía no lleva un día
        self.chequear(AHORA + DIA + 5 * MIN)
        self.assertEqual(sorted(self.abiertos()), ["chequeo-app", "chequeo-sin-medir-app"])
        self.assertIn("no terminó en 60 s", self.abiertos()["chequeo-sin-medir-app"])
        self.salidas["app"] = (0, b"sella al dia")
        self.chequear(AHORA + DIA + 10 * MIN)
        self.assertEqual(self.abiertos(), {})

    def test_cada_uno_corre_segun_su_cada_min(self):
        cfg = self.config([{"nombre": "web", "tipo": "https", "url": WEB, "cada_min": 10}])
        for t, toca in ((0, True), (5 * MIN, False), (9 * MIN, True), (14 * MIN, False), (19 * MIN, True)):
            with self.subTest(t=t):
                r = self.chequear(AHORA + t, cfg)
                self.assertEqual(len(r["chequeos"]), 1 if toca else 0)
        self.assertEqual(len(self.red.pedidos), 3)
        r = self.chequear(AHORA - DIA, cfg)                                             # el reloj volvió atrás
        self.assertEqual(len(r["chequeos"]), 1)

    def test_un_sensor_roto_no_frena_a_los_demas(self):
        cfg = self.config([{"nombre": "cert", "tipo": "certificado", "host": "www.ejemplo.test"},
                           {"nombre": "web", "tipo": "https", "url": WEB}])

        def conectar(*a):
            raise RuntimeError("roto")
        r = self.chequear(AHORA, cfg, conectar=conectar)
        self.assertEqual([(h["nombre"], h["resultado"]) for h in r["chequeos"]], [("cert", "desconocido"),
                                                                                   ("web", "bien")])

    def test_un_chequeo_que_se_saca_cierra_sus_incidentes_y_olvida_su_historia(self):
        self.salidas["app"] = (1, b"caida")
        self.red.respuestas[WEB] = (503, {}, b"")
        self.chequear(AHORA)
        self.chequear(AHORA + 10 * MIN)
        self.assertEqual(sorted(self.abiertos()), ["chequeo-app", "chequeo-web"])
        sin_app = self.config([{"nombre": "web", "tipo": "https", "url": WEB}], aviso=["avisar"])
        self.chequear(AHORA + 15 * MIN, sin_app)
        self.assertEqual(sorted(self.abiertos()), ["chequeo-web"])
        self.assertIn("chequeo-app.cerrado.txt", [a for a, _ in self.avisos])
        # Declarado de nuevo, empieza de cero: un mal de ahora no hereda la tolerancia de antes.
        otra_vez = self.config([{"nombre": "app", "tipo": "comando", "comando": ["sensor", "app"]}], aviso=["avisar"])
        self.chequear(AHORA + 20 * MIN, otra_vez)
        self.assertNotIn("chequeo-app", self.abiertos())


class Candados(Pasada):
    def test_chequear_no_espera_a_una_corrida_larga(self):
        candado = corrida.Candado(self.cfg["estado_dir"])
        self.addCleanup(candado.soltar)
        self.assertEqual(len(self.chequear(AHORA)["chequeos"]), 2)

    def test_dos_pasadas_de_chequear_no_se_encuentran(self):
        candado = corrida.Candado(self.cfg["estado_dir"], "chequeo.candado")
        self.addCleanup(candado.soltar)
        with self.assertRaisesRegex(corrida.Ocupado, "otra pasada de chequear"):
            self.chequear(AHORA)

    def test_un_aviso_no_sale_dos_veces_y_el_que_no_salio_se_reintenta(self):
        self.salidas["app"] = (1, b"caida")
        candado = corrida.Candado(self.cfg["estado_dir"], "aviso.candado")             # otro proceso está avisando
        with mock.patch.object(corrida, "ESPERA_AVISO_S", 0.3):
            r = self.chequear(AHORA)
        candado.soltar()
        self.assertEqual((r["avisos"], self.avisos), ([], []))
        self.chequear(AHORA + 5 * MIN)
        self.assertEqual([a for a, _ in self.avisos], ["chequeo-app.txt"])
        self.chequear(AHORA + 10 * MIN)
        self.assertEqual([a for a, _ in self.avisos], ["chequeo-app.txt"])


class Latido(Base):
    """El latido: un comando de la instancia al final de cada corrida, pasada del ejecutor y `chequear` que terminaron
    bien, con qué terminó y cuántos incidentes hay abiertos."""

    def setUp(self):
        super().setUp()
        self.registro = os.path.join(self.tmp.name, "latidos.txt")
        ruta = os.path.join(self.tmp.name, "latido.py")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("import sys\nopen(sys.argv[1], 'a').write(' '.join(sys.argv[2:]) + '\\n')\n")
        self.cfg = self.config(latido=[sys.executable, ruta, self.registro])

    def latidos(self):
        try:
            with open(self.registro, encoding="utf-8") as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def correr(self, **k):
        datos.kev(self.red)
        return corrida.correr(self.cfg, self.ahora, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {}, **k)

    def test_la_corrida_el_ejecutor_y_chequear_laten(self):
        self.correr()
        self.assertEqual(self.latidos(), ["corrida 0"])
        self.aplicar()                                         # frena en el estreno y abre su incidente
        self.assertEqual(self.latidos(), ["corrida 0", "ejecutor 1"])
        chequeos.chequear(self.cfg, self.ahora + 60)
        self.assertEqual(self.latidos(), ["corrida 0", "ejecutor 1", "chequeo 1"])
        # `salud` sigue igual: el latido local de la corrida y del ejecutor.
        self.assertEqual(corrida.salud(self.cfg, self.ahora + 120, 26)[0], 0)

    def test_una_pasada_que_falla_no_late(self):
        with mock.patch.object(corrida, "_correr", side_effect=RuntimeError("roto")):
            with self.assertRaises(RuntimeError):
                self.aplicar(presente=True)
            with self.assertRaises(RuntimeError):
                self.correr()
        self.assertEqual(self.latidos(), [])

    def test_un_chequear_que_falla_no_late(self):
        cfg = self.config(latido=self.cfg["latido"], chequeos=[{"nombre": "app", "tipo": "comando", "comando": ["s"]}])
        with mock.patch.object(chequeos, "_registrar", side_effect=RuntimeError("roto")):
            with self.assertRaises(RuntimeError):
                chequeos.chequear(cfg, self.ahora, correr=lambda a, t: (0, b"ok"))
        self.assertEqual(self.latidos(), [])

    def test_un_latido_que_falla_no_frena_nada(self):
        for latido in ([sys.executable, "-c", "import sys; sys.exit(7)"], [os.path.join(self.tmp.name, "no-existe")]):
            with self.subTest(latido=latido):
                cfg = self.config(latido=latido, ventana=None)
                datos.kev(self.red)
                self.assertIn("resumen", corrida.correr(cfg, self.ahora, tomar=self.s.tomar, pedir=self.red,
                                                        escanear=lambda *a: {}))
                self.assertEqual(chequeos.chequear(cfg, self.ahora)["total"], 0)
        self.assertEqual(chequeos.latir(self.cfg, "chequeo", correr=lambda a, t: 1 / 0), None)

    def test_sin_latido_declarado_no_corre_nada(self):
        cfg = self.config()
        self.assertIsNone(chequeos.latir(cfg, "corrida", correr=lambda a, t: self.fail("no debía correr")))


class _HttpsDeMentira(urllib.request.HTTPSHandler):
    """Reemplaza la conexión https del `pedir` de verdad: responde por URL exacta y anota adónde se fue. Sin red."""

    def __init__(self, respuestas):
        super().__init__()
        self.respuestas, self.vistas = respuestas, []

    def https_open(self, req):
        self.vistas.append(req.full_url)
        codigo, cabeceras, cuerpo = self.respuestas[req.full_url]
        crudo = "".join(f"{k}: {v}\r\n" for k, v in cabeceras.items()) + "\r\n"
        r = urllib.response.addinfourl(io.BytesIO(cuerpo), http.client.parse_headers(io.BytesIO(crudo.encode())),
                                       req.full_url, codigo)
        r.msg = http.client.responses[codigo]
        return r


class Revision060(ConTmp):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.1 que toca la vigilancia continua, con su
    número."""

    # 3
    def redirigida(self, declarada, ajena, cuerpo):
        """La URL declarada responde 302 hacia un servidor ajeno, que responde 200."""
        https = _HttpsDeMentira({declarada: (302, {"Location": ajena}, b""), ajena: (200, {}, cuerpo)})
        abrir = urllib.request.build_opener
        parche = mock.patch.object(urllib.request, "build_opener", lambda *h: abrir(*h, https))
        parche.start()
        self.addCleanup(parche.stop)
        return https

    def test_3_un_chequeo_https_mide_la_url_declarada_sin_seguir_la_redireccion(self):
        ajena = "https://ajeno.ejemplo.test/salud"
        https = self.redirigida(WEB, ajena, b"ok")
        c = self.config([{"nombre": "web", "tipo": "https", "url": WEB}])["chequeos"][0]
        self.assertEqual(chequeos.medir(c, AHORA), ("mal", "respondió 302"))
        self.assertEqual(https.vistas, [WEB])
        # Las fuentes de versiones siguen las redirecciones aprobadas, como antes.
        self.assertEqual(fuentes.pedir(WEB)[0], 200)

    def test_3_un_rdap_que_redirige_es_desconocido(self):
        ajena = "https://ajeno.ejemplo.test/domain/ejemplo.test"
        https = self.redirigida(RDAP, ajena, rdap(("expiration", iso(AHORA + 365 * DIA))))
        c = self.config([{"nombre": "dominio", "tipo": "dominio", "url": RDAP}])["chequeos"][0]
        self.assertEqual(chequeos.medir(c, AHORA), ("desconocido", "el RDAP respondió 302"))
        self.assertEqual(https.vistas, [RDAP])

    # 5
    def test_5_una_fecha_rdap_con_desplazamiento_fuera_de_rango_no_se_lee(self):
        for fecha in ("2027-02-11T08:00:00-99:99", "2027-02-11T08:00:00+24:00", "2027-02-11T08:00:00+05:60"):
            with self.subTest(fecha=fecha):
                self.assertIsNone(chequeos.vencimiento_rdap(rdap(("expiration", fecha))))
        self.assertEqual(chequeos.vencimiento_rdap(rdap(("expiration", "2027-02-11T08:00:00+23:59"))),
                         chequeos.vencimiento_rdap(rdap(("expiration", "2027-02-10T08:01:00Z"))))

    def test_5_y_no_cierra_el_incidente_del_dominio(self):
        cfg = self.config([{"nombre": "dominio", "tipo": "dominio", "url": RDAP, "tolerancia_min": 0}])
        red = Red({RDAP: (200, {}, rdap(("expiration", iso(AHORA + 10 * DIA))))})

        def abiertos():
            db = estado.abrir(cfg["estado_dir"])
            try:
                return [i["id"] for i in estado.incidentes(db)]
            finally:
                db.close()
        chequeos.chequear(cfg, AHORA, pedir=red)
        self.assertEqual(abiertos(), ["chequeo-dominio"])
        # Leída igual, con un desplazamiento de 99 h 99 min quedan más de 30 días: daría «bien» y cerraría el incidente.
        red.respuestas[RDAP] = (200, {}, rdap(("expiration", "2027-02-11T08:00:00-99:99")))
        (h,) = chequeos.chequear(cfg, AHORA + DIA, pedir=red)["chequeos"]
        self.assertEqual((h["resultado"], abiertos()), ("desconocido", ["chequeo-dominio"]))


class Cli(ConTmp):
    def preparar(self):
        crudo = datos.config(self.tmp.name.replace("\\", "/"), chequeos=[
            {"nombre": "app", "tipo": "comando", "comando": self.script("bien", "print('en orden')")}])
        ruta = os.path.join(self.tmp.name, "vigia.json")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(crudo, f)
        return ruta, crudo

    def test_chequear_desde_la_linea_de_comandos(self):
        ruta, crudo = self.preparar()
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            self.assertEqual(cli.main(["chequear", "--config", ruta]), 0)
        self.assertEqual(salida.getvalue(), "Chequeos: tocaban 1 de 1.\n- app (comando): bien · en orden\n")
        candado = corrida.Candado(crudo["estado_dir"], "chequeo.candado")
        self.addCleanup(candado.soltar)
        with contextlib.redirect_stderr(io.StringIO()) as errores:
            self.assertEqual(cli.main(["chequear", "--config", ruta]), 3)
        self.assertIn("otra pasada de chequear", errores.getvalue())


if __name__ == "__main__":
    unittest.main()
