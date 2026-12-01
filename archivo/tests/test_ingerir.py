"""ingerir y clasificar: un lote de PST o de captura -> store destilado, conciliación, buckets, índice y registro.

Todo sobre un mundo inventado en un temporal (dominios `.test`, un lote de ocho mensajes de distintas formas, un cliente
de clamd de juguete). Las funciones del principio (`armar`, `correr`, ...) también las usa `test_vistas`."""
import contextlib
import datetime
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from archivo import clasificar, config, ingerir  # noqa: E402
from archivo.comparar import mundo  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from archivo.nucleo import headers, lock_store, modelo  # noqa: E402

DOM = "ejemplo.test"
CASILLA = "ana@ejemplo.test"
CASILLA_VIVA = "archivo@ejemplo.test"
FIRMA = "FIRMA-DE-PRUEBA"
FECHA = "Thu, 15 Jan 2026 09:00:00 -0300"
BS = chr(92)


# ------------------------------------------------------------------------------------------------ el mundo
def _persona(sam, jefe=None, **campos):
    return dict({"sam": sam, "nombre": sam.title(), "casillas": [f"{sam.lower()}@{DOM}"], "jefe": jefe,
                 "activo": True, "odoo_ids": [1]}, **campos)


def escribir_padron(m, rel="padron_correo.json"):
    """El padrón congelado: una persona de dirección, un mando medio y dos operativos, con dobles de prueba."""
    crudo = {"generado": "2026-01-14T00:00:00+00:00", "dominios_propios": [DOM],
             "personas": [_persona("ANA", direccion=True), _persona("BEA", "ANA", mando_medio=True),
                          _persona("DAN", "BEA"), _persona("EVA", "BEA")],
             "listas": [], "dobles": {"BEA": "tst-bea", "DAN": "tst-dan"}, "externas": [], "sistema": [],
             "overrides": []}
    crudo["hash"] = modelo.hash_padron(crudo)
    return m.json(rel, crudo)


def mensajes(m):
    """`[(carpeta, bytes)]`: uno de cada forma que `ingerir` decide por sí solo."""
    dup = m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "Reunion de equipo", fecha=FECHA)
    return [
        ("Bandeja de entrada", dup),
        ("Bandeja de entrada/Archivo", dup),                       # el mismo Message-ID en otra carpeta: duplicado
        ("Bandeja de entrada", m.mensaje(f"bea@{DOM}", f"ana@{DOM}", "Informe interno", fecha=FECHA)),
        ("Bandeja de entrada", m.mensaje("spam@spam.test", CASILLA, "Gane dinero ya", fecha=FECHA,
                                         cabeceras={"X-Spam-Status": "Yes, score=8.5 required=5.0"})),
        ("Bandeja de entrada", m.mensaje("boletin@cliente.test", CASILLA, "Novedades", fecha=FECHA,
                                         cabeceras={"List-Unsubscribe": "<mailto:baja@cliente.test>"})),
        ("Elementos eliminados", m.mensaje(f"dan@{DOM}", CASILLA, "Se borro", fecha=FECHA)),
        ("Correo no deseado", m.mensaje("viejo@basura.test", CASILLA, "Oferta", fecha=FECHA)),
        ("Bandeja de entrada", m.mensaje(f"eva@{DOM}", f"dan@{DOM}", "Con virus", fecha=FECHA,
                                         cuerpo=f"x {FIRMA} x")),
    ]


def armar(raiz):
    """Arma el mundo de un lote de PST en `raiz` y devuelve el `Mundo`."""
    m = mundo.Mundo(raiz)
    escribir_padron(m)
    m.clasificacion("clasificacion.json")
    m.lote_pst("lotes/L1.tar", mensajes(m), lote="L1")
    m.store("store")
    m.carpeta("trabajo")
    return m


class EscanerDePrueba:
    """El cliente de clamd, sin red: marca como malware lo que lleve `FIRMA`."""

    def __init__(self, destino="127.0.0.1:3310", timeout=120):
        self.destino = destino

    def disponible(self):
        return True

    def version(self):
        return "ClamAV de prueba"

    def escanear(self, datos):
        if FIRMA.encode() in datos:
            return "malware", "Firma.De.Prueba"
        return "limpio", None


class EscanerCaido(EscanerDePrueba):
    def disponible(self):
        return False


def correr(modulo, argv, escaner=EscanerDePrueba):
    """Corre `modulo.main()` con `argv` (sin el nombre del programa). Devuelve `(código, stdout)`. El código de un
    `sys.exit("mensaje")` es el mensaje. `escaner` reemplaza al cliente de clamd si el módulo lo usa."""
    salida = io.StringIO()
    nombre = modulo.__name__.rsplit(".", 1)[-1] + ".py"
    with contextlib.ExitStack() as pila:
        pila.enter_context(mock.patch.object(sys, "argv", [nombre] + list(argv)))
        if escaner is not None and hasattr(modulo, "antivirus"):
            pila.enter_context(mock.patch.object(modulo.antivirus, "Escaner", escaner))
        pila.enter_context(contextlib.redirect_stdout(salida))
        try:
            codigo = modulo.main()
        except SystemExit as exc:
            codigo = exc.code
    return codigo, salida.getvalue()


def leer_json(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


def leer_texto(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return fh.read()


def leer_bytes(ruta):
    with open(ruta, "rb") as fh:
        return fh.read()


def leer_jsonl(ruta):
    return [json.loads(x) for x in leer_texto(ruta).splitlines() if x.strip()]


def contar(ruta, tabla="mensajes"):
    """Cuántas filas tiene `tabla` en el `.sqlite` de `ruta` (la conexión se cierra: en Windows no se podría borrar)."""
    with contextlib.closing(sqlite3.connect(ruta)) as con:
        return con.execute(f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]


def claves(ruta):
    with contextlib.closing(sqlite3.connect(ruta)) as con:
        return sorted(con.execute("SELECT clave, archivo FROM mensajes").fetchall())


def arbol(raiz, salvo=()):
    """`{ruta relativa: sha256}` de todos los archivos bajo `raiz`."""
    res = {}
    for carpeta, _, archivos in os.walk(raiz):
        for nombre in archivos:
            ruta = os.path.join(carpeta, nombre)
            rel = os.path.relpath(ruta, raiz).replace(os.sep, "/")
            if rel in salvo:
                continue
            with open(ruta, "rb") as fh:
                res[rel] = hashlib.sha256(fh.read()).hexdigest()
    return res


def argv_lote(d, lote="L1", trabajo="trabajo", casilla=CASILLA):
    return ["--tar", f"{d}/lotes/{lote}.tar", "--padron", f"{d}/padron_correo.json", "--casilla", casilla,
            "--lote", lote, "--clasificacion", f"{d}/clasificacion.json", "--trabajo", f"{d}/{trabajo}"]


class ConMundo(unittest.TestCase):
    """Cada prueba parte de la configuración por defecto y de un mundo nuevo en `self.d`."""

    def setUp(self):
        config.reiniciar()
        self.addCleanup(config.reiniciar)
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.d = self._t.name
        self.m = armar(self.d)


# ------------------------------------------------------------------------------------------- clave de dedupe
def _msg(texto):
    import email
    import email.policy
    return email.message_from_bytes(texto.encode("utf-8"), policy=email.policy.compat32)


class Claves(unittest.TestCase):
    def test_fecha_utc(self):
        f = ingerir._fecha_utc
        self.assertEqual(f("Thu, 15 Jan 2026 09:00:00 -0300"), "2026-01-15T12:00:00Z")
        self.assertEqual(f("Thu, 15 Jan 2026 09:00:00 +0000"), "2026-01-15T09:00:00Z")
        self.assertEqual(f("Thu, 15 Jan 2026 09:00:00 -0000"), "2026-01-15T09:00:00Z")
        self.assertIsNone(f(None))
        self.assertIsNone(f(""))
        self.assertIsNone(f("no es una fecha"))

    def test_clave_de_respaldo_ordena_los_destinatarios_y_cuenta_cada_campo(self):
        base = ingerir.clave_respaldo("2026-01-15T12:00:00Z", "a@x.test", ["c@x.test", "b@x.test"], "Asunto", 1)
        self.assertEqual(base, ingerir.clave_respaldo("2026-01-15T12:00:00Z", "a@x.test", ["b@x.test", "c@x.test"],
                                                      "Asunto", 1))
        self.assertEqual(base.split("|")[:3], ["2026-01-15T12:00:00Z", "a@x.test", "b@x.test,c@x.test"])
        for otro in (("2026-01-15T12:00:01Z", "a@x.test", ["b@x.test", "c@x.test"], "Asunto", 1),
                     ("2026-01-15T12:00:00Z", "z@x.test", ["b@x.test", "c@x.test"], "Asunto", 1),
                     ("2026-01-15T12:00:00Z", "a@x.test", ["b@x.test"], "Asunto", 1),
                     ("2026-01-15T12:00:00Z", "a@x.test", ["b@x.test", "c@x.test"], "Otro", 1),
                     ("2026-01-15T12:00:00Z", "a@x.test", ["b@x.test", "c@x.test"], "Asunto", 2)):
            self.assertNotEqual(base, ingerir.clave_respaldo(*otro))

    def test_asunto_normalizado_en_la_clave(self):
        a = ingerir.clave_respaldo("f", "a", ["b"], "RE: Hola   Mundo", 0)
        b = ingerir.clave_respaldo("f", "a", ["b"], "Fw: hola mundo", 0)
        self.assertEqual(a, b)

    def test_clave_de_un_mensaje(self):
        con_id = _msg("From: a@x.test\nTo: b@x.test\nSubject: S\nMessage-ID: <Uno@X.test>\nDate: " + FECHA + "\n\nhola\n")
        clave, mid = ingerir.clave_de(con_id)
        self.assertEqual(mid, headers.normalizar_message_id("<Uno@X.test>"))
        self.assertEqual(clave, hashlib.sha256(mid.encode("utf-8")).hexdigest())
        sin_id = _msg("From: a@x.test\nTo: b@x.test\nSubject: S\nDate: " + FECHA + "\n\nhola\n")
        clave2, mid2 = ingerir.clave_de(sin_id)
        self.assertIsNone(mid2)
        self.assertEqual(len(clave2), 64)
        self.assertNotEqual(clave, clave2)
        # el Message-ID de mensajes.jsonl manda sobre el de la cabecera
        self.assertEqual(ingerir.clave_de(sin_id, "<Uno@X.test>"), (clave, mid))

    def test_firma_message_id(self):
        completo = _msg("From: a@x.test\nTo: b@x.test\nSubject: S\nDate: " + FECHA + "\n\nhola\n")
        firma = ingerir.firma_message_id(completo)
        self.assertEqual(firma[0], "2026-01-15T12:00:00Z")
        sin_fecha = _msg("From: a@x.test\nTo: b@x.test\nSubject: S\n\nhola\n")
        with self.assertRaises(ValueError):
            ingerir.firma_message_id(sin_fecha)
        con_bytes = ingerir.firma_message_id(sin_fecha, b"bytes del mensaje")
        self.assertEqual(con_bytes[-1], hashlib.sha256(b"bytes del mensaje").hexdigest())
        self.assertNotEqual(ingerir.clave_variante_message_id("m", firma), ingerir.clave_variante_message_id("n", firma))


class Reintentos(unittest.TestCase):
    def test_reintenta_con_espera_creciente(self):
        intentos = []

        def leer():
            intentos.append(1)
            if len(intentos) < 3:
                raise OSError("red caída")
            return "ok"

        esperas = []
        with mock.patch.object(ingerir, "REINTENTOS_RED", (1, 2, 3)), \
                mock.patch.object(ingerir.time, "sleep", esperas.append), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ingerir._con_reintentos_red(leer), "ok")
        self.assertEqual(esperas, [1, 2])

    def test_sin_reintentos_propaga_en_el_acto(self):
        with mock.patch.object(ingerir, "REINTENTOS_RED", ()), mock.patch.object(ingerir.time, "sleep") as dormir:
            with self.assertRaises(FileNotFoundError):
                ingerir._con_reintentos_red(mock.Mock(side_effect=FileNotFoundError("falta")))
        dormir.assert_not_called()

    def test_se_agotan_y_propaga(self):
        esperas = []
        with mock.patch.object(ingerir, "REINTENTOS_RED", (5, 6)), mock.patch.object(ingerir.time, "sleep",
                                                                                     esperas.append), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(OSError):
                ingerir._con_reintentos_red(mock.Mock(side_effect=OSError("siempre")))
        self.assertEqual(esperas, [5, 6])


class Configuracion(unittest.TestCase):
    """Las constantes de módulo salen de la configuración al importar: la prueba corre un proceso aparte."""

    def correr_con(self, config_json):
        with tempfile.TemporaryDirectory() as d:
            ruta = os.path.join(d, "config.json")
            if config_json is not None:
                with open(ruta, "w", encoding="utf-8") as fh:
                    json.dump(config_json, fh)
            entorno = dict(os.environ, PYTHONPATH=os.pathsep.join([os.path.dirname(AQUI),
                                                                   os.path.join(os.path.dirname(AQUI), "..", "mail")]),
                           PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
            entorno.pop("ARCHIVO_CONFIG", None)
            if config_json is not None:
                entorno["ARCHIVO_CONFIG"] = ruta
            codigo = ("import json\nfrom archivo import ingerir\n"
                      "print(json.dumps([list(ingerir.REINTENTOS_RED), ingerir.PENDIENTE_HORAS]))")
            r = subprocess.run([sys.executable, "-B", "-c", codigo], env=entorno, capture_output=True, text=True,
                               cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_defectos_y_valores_de_la_instalacion(self):
        self.assertEqual(self.correr_con(None), [[30, 90, 180, 300, 600, 600], 48])
        self.assertEqual(self.correr_con({"ingesta": {"reintentos_red": [1, 2]}, "captura": {"pendiente_horas": 12}}),
                         [[1, 2], 12])

    def test_las_constantes_se_pueden_asignar_despues(self):
        with mock.patch.object(ingerir, "REINTENTOS_RED", ()):
            self.assertEqual(ingerir.REINTENTOS_RED, ())


# ----------------------------------------------------------------------------------------------- clasificar
class Clasificar(ConMundo):
    def setUp(self):
        super().setUp()
        self.cfg = clasificar.cargar_clasificacion(os.path.join(self.d, "clasificacion.json"))

    def test_clasificacion_incompleta(self):
        for quitar in ("carpetas", "spam", "boletin", "dominios_sensibles"):
            dic = dict(self.cfg)
            dic.pop(quitar)
            ruta = os.path.join(self.d, f"sin_{quitar}.json")
            with open(ruta, "w", encoding="utf-8") as fh:
                json.dump(dic, fh)
            with self.assertRaisesRegex(ValueError, quitar):
                clasificar.cargar_clasificacion(ruta)
        dic = json.loads(json.dumps(self.cfg))
        del dic["carpetas"]["enviados"]
        ruta = os.path.join(self.d, "sin_enviados.json")
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(dic, fh)
        with self.assertRaisesRegex(ValueError, "carpetas.enviados"):
            clasificar.cargar_clasificacion(ruta)

    def test_reglas_de_carpeta(self):
        f = lambda c, entra=False: clasificar.clasificar_carpeta(c, self.cfg, entra)  # noqa: E731
        self.assertEqual(f("Correo no deseado"), "no_deseado")
        self.assertEqual(f("Correo no deseado/Viejo"), "no_deseado")
        self.assertEqual(f("Elementos eliminados"), "eliminados")
        self.assertIsNone(f("Elementos eliminados", True))
        self.assertEqual(f("Borradores"), "borrador")
        self.assertIsNone(f("Bandeja de entrada"))
        self.assertIsNone(f("Correo no deseadox"))
        self.assertTrue(clasificar.es_enviados("Elementos enviados/2025", self.cfg))
        self.assertFalse(clasificar.es_enviados("Bandeja de entrada", self.cfg))

    def test_spam_boletin_y_negocio(self):
        c = lambda texto, **kw: clasificar.clasificar_mensaje(_msg(texto), "Bandeja de entrada", self.cfg, False, **kw)  # noqa: E731
        self.assertEqual(c("From: a@x.test\n\nhola\n"), {"clase": "negocio", "motivo": None})
        self.assertEqual(c("From: a@x.test\nX-Spam-Status: Yes, score=8.5 required=5.0\n\nhola\n")["clase"],
                         "cuarentena")
        boletin = c("From: a@x.test\nList-Unsubscribe: <mailto:b@x.test>\n\nhola\n")
        self.assertEqual(boletin, {"clase": "boletin", "motivo": "list-unsubscribe"})
        self.assertEqual(c("From: a@x.test\nPrecedence: bulk\n\nhola\n")["motivo"], "precedence=bulk")

    def test_puntaje_de_los_metadatos_se_anota_con_la_etiqueta_del_proveedor(self):
        sin_header = "From: a@x.test\n\nhola\n"
        self.assertEqual(clasificar.clasificar_mensaje(_msg(sin_header), "X", self.cfg, False, score_rspamd=2.0)["clase"],
                         "negocio")
        malo = clasificar.clasificar_mensaje(_msg(sin_header), "X", self.cfg, False, score_rspamd=20.0)
        self.assertEqual(malo["clase"], "cuarentena")
        self.assertTrue(malo["motivo"].startswith("rspamd(metadatos) score=20.0"))
        # con un proveedor de captura que se anota distinto, sale ese nombre
        config.registrar({"proveedores": {"captura": "ninguno"}})
        self.assertEqual(clasificar.etiqueta_score(), "rspamd(metadatos)")
        # el header propio manda sobre el de los metadatos
        con_header = "From: a@x.test\nX-Rspamd-Score: 1.0\n\nhola\n"
        self.assertEqual(clasificar.clasificar_mensaje(_msg(con_header), "X", self.cfg, False, score_rspamd=20.0)["clase"],
                         "negocio")


# ------------------------------------------------------------------------------------------------ el ensayo
class Ensayo(ConMundo):
    def test_ensayo_cuenta_cada_forma(self):
        codigo, salida = correr(ingerir, argv_lote(self.d))
        self.assertEqual(codigo, 0)
        self.assertIn("OK (ensayo)", salida)
        c = leer_json(f"{self.d}/trabajo/conciliacion.json")
        t = c["totales"]
        self.assertEqual((t["tar_eml"], t["guardados_nuevos"], t["duplicados"], t["cuarentena"], t["sin_explicar"]),
                         (8, 3, 1, 1, 0))
        self.assertEqual((t["descartado_no_deseado"], t["descartado_eliminados"], t["descartado_malware"]), (1, 1, 1))
        self.assertEqual(c["clases"], {"negocio": 2, "boletin": 1, "no_deseado": 1, "eliminados": 1, "borrador": 0,
                                       "cuarentena": 1})
        self.assertEqual(c["areas"], {"colectivo": 1, "reservado": 2})
        informe = leer_texto(f"{self.d}/trabajo/informe.txt")
        self.assertIn("SIN EXPLICAR       : 0", informe)
        self.assertIn("malware Firma.De.Prueba", informe)

    def test_ensayo_no_escribe_al_store(self):
        antes = arbol(f"{self.d}/store")
        codigo, _ = correr(ingerir, argv_lote(self.d))
        self.assertEqual(codigo, 0)
        self.assertEqual(arbol(f"{self.d}/store"), antes)
        self.assertEqual(sorted(os.listdir(f"{self.d}/trabajo")),
                         ["buckets.json", "conciliacion.json", "corrida.json", "indice_actualizadas.jsonl",
                          "indice_filas.jsonl", "informe.txt", "registro.sqlite"])

    def test_determinista_menos_la_hora_de_la_corrida(self):
        correr(ingerir, argv_lote(self.d, trabajo="uno"))
        correr(ingerir, argv_lote(self.d, trabajo="dos"))
        a, b = arbol(f"{self.d}/uno", salvo=("corrida.json",)), arbol(f"{self.d}/dos", salvo=("corrida.json",))
        self.assertEqual(set(a), set(b))
        distintos = [k for k in a if a[k] != b[k] and k != "registro.sqlite"]
        self.assertEqual(distintos, [])
        self.assertEqual(claves(f"{self.d}/uno/registro.sqlite"), claves(f"{self.d}/dos/registro.sqlite"))

    def test_buckets_y_filas_de_indice(self):
        correr(ingerir, argv_lote(self.d))
        buckets = leer_json(f"{self.d}/trabajo/buckets.json")
        self.assertEqual(sum(b["n"] for b in buckets), 3)
        self.assertEqual({b["area"] for b in buckets}, {"colectivo", "reservado"})
        for b in buckets:
            self.assertEqual(b["grupos"], modelo.grupos_de_bucket(b["identidades"], modelo.cargar_padron(
                f"{self.d}/padron_correo.json")))
        filas = leer_jsonl(f"{self.d}/trabajo/indice_filas.jsonl")
        self.assertEqual(len(filas), 3)
        self.assertEqual(sorted(f["asunto"] for f in filas), ["Informe interno", "Novedades", "Reunion de equipo"])
        dup = next(f for f in filas if f["asunto"] == "Reunion de equipo")
        self.assertEqual(sorted(x["carpeta"] for x in dup["fuentes"]), ["Bandeja de entrada",
                                                                          "Bandeja de entrada/Archivo"])

    def test_eliminados_entra(self):
        correr(ingerir, argv_lote(self.d) + ["--eliminados", "entra"])
        c = leer_json(f"{self.d}/trabajo/conciliacion.json")
        self.assertEqual(c["totales"]["guardados_nuevos"], 4)
        self.assertEqual(c["totales"]["descartado_eliminados"], 0)

    def test_excluir_carpeta(self):
        correr(ingerir, argv_lote(self.d) + ["--excluir-carpeta", "Bandeja de entrada/Archivo"])
        t = leer_json(f"{self.d}/trabajo/conciliacion.json")["totales"]
        self.assertEqual((t["excluida_por_el_dueno"], t["duplicados"]), (1, 0))

    def test_lote_que_no_es_un_tar_de_lote(self):
        self.m.tar("lotes/malo.tar", [("lote.json", b"{}")])
        codigo, _ = correr(ingerir, argv_lote(self.d, "malo"))
        self.assertIsInstance(codigo, str)
        self.assertIn("tar mal formado", codigo)

    def test_antivirus_caido_en_ensayo_se_avisa(self):
        codigo, salida = correr(ingerir, argv_lote(self.d), escaner=EscanerCaido)
        self.assertEqual(codigo, 0)
        self.assertIn("AVISO: clamd no responde en 127.0.0.1:3310: ensayo SIN antivirus", salida)
        informe = leer_texto(f"{self.d}/trabajo/informe.txt")
        self.assertIn("Antivirus: NO CORRIDO (ensayo sin clamd)  <<< --aplicar lo exige", informe)


# ----------------------------------------------------------------------------------------------- --aplicar
class Aplicar(ConMundo):
    def aplicar(self, *extra, lote="L1", trabajo="trabajo", escaner=EscanerDePrueba):
        return correr(ingerir, argv_lote(self.d, lote, trabajo) + ["--store", f"{self.d}/store", "--aplicar",
                                                                   "--permitir-store-local"] + list(extra),
                      escaner=escaner)

    def emls(self):
        return sorted(os.path.relpath(os.path.join(c, n), self.d) for c, _, ns in os.walk(f"{self.d}/store/store")
                      for n in ns)

    def test_escribe_el_store_el_registro_y_la_cuarentena(self):
        codigo, salida = self.aplicar()
        self.assertEqual(codigo, 0)
        self.assertIn("OK (aplicado)", salida)
        guardados = self.emls()
        self.assertEqual(len(guardados), 3)
        for ruta in guardados:
            self.assertRegex(ruta.replace(os.sep, "/"), r"^store/store/(colectivo|reservado)/[0-9a-f]+/[0-9a-f]{2}/[0-9a-f]{64}\.eml$")
        self.assertEqual(len(os.listdir(f"{self.d}/store/_cuarentena/L1")), 1)
        self.assertEqual(contar(f"{self.d}/store/_log/registro.sqlite"), 3)
        self.assertFalse(os.path.exists(f"{self.d}/store/_log/ingesta.lock"), "el lock se suelta al terminar")
        # lo que el antivirus detectó no llegó al store ni a la cuarentena
        for carpeta, _, nombres in os.walk(f"{self.d}/store"):
            for n in nombres:
                with open(os.path.join(carpeta, n), "rb") as fh:
                    self.assertNotIn(FIRMA.encode(), fh.read())

    def test_la_corrida_se_repite_sin_cambiar_nada(self):
        self.aplicar()
        antes = arbol(f"{self.d}/store")
        codigo, salida = self.aplicar(trabajo="otra")
        self.assertEqual(codigo, 0)
        self.assertIn("guardados: 0  duplicados: 4", salida)
        self.assertEqual(arbol(f"{self.d}/store"), antes)

    def test_un_segundo_lote_suma_la_fuente_al_duplicado(self):
        self.aplicar()
        dup = self.m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "Reunion de equipo", fecha=FECHA)
        nuevo = self.m.mensaje(f"eva@{DOM}", f"dan@{DOM}", "Del segundo lote", fecha=FECHA)
        self.m.lote_pst("lotes/L2.tar", [("Bandeja de entrada", dup), ("Bandeja de entrada", nuevo)], lote="L2")
        codigo, salida = self.aplicar(lote="L2", trabajo="t2")
        self.assertEqual(codigo, 0)
        self.assertIn("guardados: 1  duplicados: 1", salida)
        self.assertEqual(len(self.emls()), 4)
        self.assertEqual(contar(f"{self.d}/store/_log/registro.sqlite"), 4)

    def test_las_tres_formas_de_juntar_los_bytes_dan_el_mismo_store(self):
        self.aplicar()
        referencia = arbol(f"{self.d}/store", salvo=("_log/registro.sqlite",))
        for extra in (["--bytes-dir", f"{self.d}/staging"], ["--bytes-desde-tar"]):
            with tempfile.TemporaryDirectory() as otro:
                m = armar(otro)
                codigo, _ = correr(ingerir, argv_lote(otro) + ["--store", f"{otro}/store", "--aplicar",
                                                               "--permitir-store-local"] + (
                    [x.replace(self.d, otro) for x in extra]), escaner=EscanerDePrueba)
                self.assertEqual(codigo, 0, extra)
                self.assertEqual(arbol(f"{otro}/store", salvo=("_log/registro.sqlite",)), referencia, extra)
        self.assertFalse(os.path.exists(f"{self.d}/staging"), "el staging se borra al terminar")

    def test_bytes_dir_con_contenido_se_rehusa(self):
        os.makedirs(f"{self.d}/staging")
        with open(f"{self.d}/staging/x", "wb") as fh:
            fh.write(b"x")
        codigo, _ = self.aplicar("--bytes-dir", f"{self.d}/staging")
        self.assertIn("no está vacío", codigo)

    def test_tar_que_cambia_durante_la_clasificacion(self):
        original = ingerir.ingerir

        def envuelta(a):
            r = original(a)
            with open(a.tar, "ab") as fh:
                fh.write(b"\0" * 512)
            return r

        with mock.patch.object(ingerir, "ingerir", envuelta):
            with self.assertRaisesRegex(RuntimeError, "el tar cambió"):
                self.aplicar("--bytes-desde-tar")
        self.assertEqual(self.emls(), [])

    def test_sin_store(self):
        codigo, _ = correr(ingerir, argv_lote(self.d) + ["--aplicar"])
        self.assertEqual(codigo, "ingerir.py: --aplicar necesita --store")

    def test_store_que_no_vale_para_el_proveedor(self):
        config.registrar({"proveedores": {"almacen": "smb"}})
        codigo, _ = correr(ingerir, argv_lote(self.d) + ["--store", f"{self.d}/store", "--aplicar"])
        self.assertTrue(codigo.startswith("ingerir.py: --store "), codigo)
        self.assertEqual(self.emls(), [])

    def test_store_de_un_proveedor_local(self):
        config.registrar({"proveedores": {"almacen": "local"}})
        codigo, _ = correr(ingerir, argv_lote(self.d) + ["--store", f"{self.d}/store", "--aplicar"])
        self.assertEqual(codigo, 0)
        self.assertEqual(len(self.emls()), 3)

    def test_store_sin_las_areas(self):
        os.rmdir(f"{self.d}/store/store/reservado")
        codigo, _ = self.aplicar()
        self.assertIn("no existe el área en el store", codigo)

    def test_antivirus_caido_rehusa_con_el_texto(self):
        config.registrar({"proveedores": {"almacen": "local"}})
        codigo, _ = correr(ingerir, argv_lote(self.d) + ["--store", f"{self.d}/store", "--aplicar"],
                           escaner=EscanerCaido)
        self.assertEqual(codigo, "ingerir.py: --aplicar exige el antivirus y clamd no responde en 127.0.0.1:3310 "
                                 "(nada se escribe al store sin escanear).")
        self.assertEqual(self.emls(), [])

    def test_texto_de_la_instalacion_y_destino_configurado(self):
        config.registrar({"proveedores": {"almacen": "local"}, "antivirus": {"destino": "av.test:3310"},
                          "textos": {"ingerir.antivirus_caido": "sin antivirus en {destino}, no se escribe"}})
        codigo, _ = correr(ingerir, argv_lote(self.d) + ["--store", f"{self.d}/store", "--aplicar"],
                           escaner=EscanerCaido)
        self.assertEqual(codigo, "sin antivirus en av.test:3310, no se escribe")

    def test_lock_de_otro(self):
        lock = lock_store.tomar(f"{self.d}/store", dueno="otro:proceso", proceso="otro")
        lock.tomar()
        self.addCleanup(lock.soltar)
        codigo, _ = self.aplicar()
        self.assertTrue(codigo.startswith("ingerir.py: --aplicar rehusado -- store ocupado por 'otro:proceso'"), codigo)
        self.assertEqual(self.emls(), [])

    def test_publicar_registro_no_pisa_el_vigente(self):
        destino = f"{self.d}/store/_log/registro.sqlite"
        r1 = ingerir.publicar_registro(f"{self.d}/store", b"primero")
        self.assertEqual(leer_bytes(destino), b"primero")
        r2 = ingerir.publicar_registro(f"{self.d}/store", b"segundo")
        self.assertEqual(leer_bytes(destino), b"segundo")
        restos = [n for n in os.listdir(f"{self.d}/store/_log") if n.startswith(ingerir.PREFIJO_PUBLICACION)]
        self.assertEqual(restos, [], (r1, r2))


# -------------------------------------------------------------------------------------- captura y metadatos
class Captura(ConMundo):
    def setUp(self):
        super().setUp()
        ahora = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        self.msgs = [
            self.m.mensaje("agente@cliente.test", f"dan@{DOM}", "Pedido", fecha=FECHA, message_id="<c1@cliente.test>"),
            self.m.mensaje("ofertas@spam.test", f"bea@{DOM}", "Gane", fecha=FECHA, message_id="<c3@spam.test>"),
            self.m.mensaje("otro@cliente.test", f"dan@{DOM}", "Consulta", fecha=FECHA, message_id="<c4@cliente.test>"),
            self.m.mensaje(f"eva@{DOM}", "agente@cliente.test", "Sin identificador", fecha=FECHA, message_id=None),
        ]
        self.m.lote_captura("base/lotes/ar/C1.tar", CASILLA_VIVA, self.msgs, lote="C1", generado=ahora)
        t = 1768400000
        self.m.metadatos("base", "20260115", [
            {"t": "rspamd", "unix_time": t, "message_id": "c1@cliente.test", "action": "no action", "score": 1.2},
            {"t": "postfix", "qid": "A1", "message_id": "c1@cliente.test", "bcc": False, "completo": True,
             "entregas": [{"to": f"dan@{DOM}", "orig_to": None, "status": "sent", "ses_id": None},
                          {"to": f"fer@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
            {"t": "rspamd", "unix_time": t, "message_id": "c3@spam.test", "action": "add header", "score": 15.4},
            {"t": "postfix", "qid": "A3", "message_id": "c3@spam.test", "bcc": False, "completo": True,
             "entregas": [{"to": f"bea@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
        ])
        self.args = argv_lote(self.d, "C1", casilla=CASILLA_VIVA)
        self.args[self.args.index("--tar") + 1] = f"{self.d}/base/lotes/ar/C1.tar"

    def conteo(self, extra=()):
        codigo, salida = correr(ingerir, self.args + ["--meta", f"{self.d}/base/meta"] + list(extra))
        self.assertEqual(codigo, 0, salida)
        return leer_json(f"{self.d}/trabajo/conciliacion.json")

    def test_con_el_proveedor_de_mailcow(self):
        config.registrar({"proveedores": {"captura": "mailcow"}, "captura": {"host": "mx.ejemplo.test"}})
        c = self.conteo()
        t = c["totales"]
        self.assertEqual((t["pendiente_meta"], t["sin_message_id"], t["sin_metadatos_vencido"]), (1, 1, 0))
        self.assertEqual(c["metadatos"]["completos"], 2)
        self.assertEqual(t["cuarentena"], 1, "el puntaje de Rspamd sale de los metadatos")
        self.assertEqual(t["guardados_nuevos"], 2)
        filas = leer_jsonl(f"{self.d}/trabajo/indice_filas.jsonl")
        pedido = next(f for f in filas if f["asunto"] == "Pedido")
        self.assertIn(f"fer@{DOM}", pedido["cco"], "el destinatario propio del sobre entra como Cco")
        informe = leer_texto(f"{self.d}/trabajo/informe.txt")
        self.assertIn("pendiente de metadatos (no se ingiere todavía): 1", informe)

    def test_pendiente_vencido_entra_sin_metadatos(self):
        config.registrar({"proveedores": {"captura": "mailcow"}, "captura": {"host": "mx.ejemplo.test"}})
        c = self.conteo(["--pendiente-horas", "-1"])
        self.assertEqual(c["totales"]["pendiente_meta"], 0)
        self.assertEqual(c["totales"]["sin_metadatos_vencido"], 1)

    def test_sin_proveedor_de_metadatos_la_ingesta_no_espera_a_nadie(self):
        config.registrar({"proveedores": {"captura": "ninguno"}})
        c = self.conteo()
        self.assertEqual(c["totales"]["pendiente_meta"], 0)
        self.assertFalse(c["metadatos"]["usados"])
        self.assertEqual(c["totales"]["guardados_nuevos"], 4)

    def test_sin_proveedor_configurado_y_con_meta_es_error_de_configuracion(self):
        with self.assertRaises(ConfigError):
            self.conteo()


# ---------------------------------------------------------------------------------------------- la ayuda
class Ayuda(ConMundo):
    def ayuda(self):
        salida = io.StringIO()
        with mock.patch.object(sys, "argv", ["ingerir.py", "--help"]), contextlib.redirect_stdout(salida):
            with self.assertRaises(SystemExit) as cm:
                ingerir.main()
        self.assertEqual(cm.exception.code, 0)
        return " ".join(salida.getvalue().split())

    def test_textos_genericos(self):
        ayuda = self.ayuda()
        self.assertIn("raíz del archivo (UNC o montaje) -- requerido con --aplicar", ayuda)
        self.assertIn("clamd host:puerto (default 127.0.0.1:3310)", ayuda)
        self.assertIn("(default 48)", ayuda)
        self.assertIn("marcas_outlook.json (mail marcas); opcional", ayuda)

    def test_textos_de_la_instalacion_y_destino_configurado(self):
        config.registrar({"antivirus": {"destino": "av.test:3310"}, "captura": {"pendiente_horas": 12},
                          "textos": {"ingerir.ayuda_store": "raíz del archivo de la casa",
                                     "ingerir.ayuda_antivirus": "clamd (default {destino}, por túnel)"}})
        ayuda = self.ayuda()
        self.assertIn("raíz del archivo de la casa", ayuda)
        self.assertIn("clamd (default av.test:3310, por túnel)", ayuda)

    def test_como_script_sale_con_el_codigo_de_main(self):
        with mock.patch.object(ingerir, "main", return_value=3):
            with self.assertRaises(SystemExit) as cm:
                ingerir.como_script()
        self.assertEqual(cm.exception.code, 3)


if __name__ == "__main__":
    unittest.main()
