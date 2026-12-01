"""reconstruir: el motor de la regeneración (CONTRATO §4, §5.13, §5.15). El árbol de un lote y de una persona sobre un
store y un registro inventados, `esperado`, `comparar --huellas`, `excepciones` y `aprobar`; el orden de los
subverbos según el destino configurado; los nombres que se reexportan del destino y de la comparación; la regla R2.
"""
import contextlib
import hashlib
import importlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from archivo import config, extensiones as ext  # noqa: E402
from archivo.comparar import casos, mundo  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402

MODULOS = ("archivo.plugins.outlook.imap_local", "archivo.plugins.outlook.outlook_regen",
           "archivo.plugins.outlook.destino", "archivo.plugins.outlook.comparacion", "archivo.reconstruir")
CASILLA = "ana@ejemplo.test"
LOTE = "20260115 correo ana@ejemplo.test de ANA"
BANDEJA = "Bandeja de entrada"
BARRA_TAR = "Bandeja de entrada/Ventas _ Norte"         # como lo deja readpst
BARRA = "Bandeja de entrada/Ventas / Norte"             # como lo tiene el cliente
ENVIADOS = "Elementos enviados"


def _recargar():
    for nombre in MODULOS:
        importlib.reload(importlib.import_module(nombre))


def instalar(caso, destino="outlook", comparacion="outlook", **extra):
    """Registra una configuración inventada y recarga los módulos que la leen al importarse; al terminar, todo vuelve
    al estado de recién importado."""
    config.reiniciar()
    dic = {"proveedores": {"destino": destino}, "outlook": {"imap_efimero": {"distro": "distro-de-prueba"}},
           "clasificacion": {"ruta": caso.clasificacion}}
    if comparacion:
        dic["proveedores"]["comparacion"] = comparacion
    for k, v in extra.items():
        dic.setdefault(k, {}).update(v)
    config.registrar(dic)
    _recargar()

    def volver():
        config.reiniciar()
        _recargar()
    caso.addCleanup(volver)
    return importlib.import_module("archivo.reconstruir")


def correr(r, *argv):
    """(código, stdout, stderr) de `reconstruir.main(argv)`."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = r.main(list(argv))
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else (1 if e.code else 0)
            if isinstance(e.code, str):
                err.write(e.code)
    return rc, out.getvalue(), err.getvalue()


class Mundo(unittest.TestCase):
    """Un store y un registro inventados: tres mensajes de un lote de la casilla de ANA (uno en dos carpetas, uno con
    `/` en el nombre de la carpeta, uno enviado sin Message-ID) y uno de la captura viva sin fuente propia."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.m = mundo.Mundo(self._tmp.name)
        self.d = self.m.raiz
        self.clasificacion = casos.clasificacion(self.m)
        casos.padron(self.m, hash_con=None)
        self.padron = self.m.ruta("padron_correo.json")
        self.r = instalar(self)
        m = self.m
        self.eml = {
            "R1": m.mensaje("cliente@cliente.test", CASILLA, "Consulta de obra", fecha="Thu, 15 Jan 2026 09:00:00 -0300"),
            "R2": m.mensaje("cliente@cliente.test", CASILLA, "Pedido", fecha="Thu, 15 Jan 2026 10:00:00 -0300"),
            "E1": m.mensaje(CASILLA, "dan@ejemplo.test", "RE: Plano", fecha="Thu, 15 Jan 2026 11:00:00 -0300",
                            message_id=None, adjuntos=[("plano.pdf", "application/pdf", b"%PDF-1.4 plano " * 20)]),
            "V1": m.mensaje("cliente@cliente.test", "dan@ejemplo.test", "Viva", fecha="Fri, 09 Jan 2026 10:00:00 -0300"),
        }
        self.clave = {k: self.r.huella_eml(v)[1] for k, v in self.eml.items()}
        fuentes = {
            "R1": [{"lote": LOTE, "casilla": CASILLA, "carpeta": BANDEJA},
                   {"lote": LOTE, "casilla": CASILLA, "carpeta": BARRA}],   # la ruta del cliente, con su `/`
            "R2": [{"lote": LOTE, "casilla": CASILLA, "carpeta": BANDEJA}],
            "E1": [{"lote": LOTE, "casilla": CASILLA, "carpeta": ENVIADOS}],
            "V1": [{"lote": None, "casilla": "archivo@ejemplo.test", "carpeta": "INBOX"}],
        }
        identidades = {"R1": ["ANA"], "R2": ["ANA"], "E1": ["ANA", "DAN"], "V1": ["DAN"]}
        filas = []
        for k, datos in self.eml.items():
            clave = self.clave[k]
            archivo = f"store\\colectivo\\ventas\\{clave[:2]}\\{clave}.eml"
            m.bytes("store/" + archivo.replace("\\", "/"), datos)
            filas.append(("INSERT INTO mensajes VALUES (?, ?, ?, ?, ?, ?)",
                          (clave, "colectivo", "ventas", archivo, json.dumps(identidades[k]), json.dumps(fuentes[k]))))
        m.sqlite("store/_log/registro.sqlite", ["CREATE TABLE mensajes (clave TEXT PRIMARY KEY, area TEXT, bucket TEXT, "
                                                "archivo TEXT, identidades TEXT, fuentes TEXT)"] + filas)
        m.json("censo.json", [{"store": "ana", "smtp": CASILLA, "archivo": "ana.pst", "carpetas": [
            {"ruta": BANDEJA, "n": 2, "tipo": "correo"},
            {"ruta": BARRA, "n": 1, "tipo": "correo"},
            {"ruta": "Bandeja de entrada/Vacía", "n": 0, "tipo": "correo"},
            {"ruta": ENVIADOS, "n": 1, "tipo": "correo"},
            {"ruta": "Calendario", "n": 3, "tipo": "calendario"}]}])

        def fila(carpeta, ruta, n):
            return {"carpeta": carpeta, "censo_outlook_ruta": ruta, "tar_n": n, "guardados_nuevos": n, "duplicados": 0,
                    "duplicados_misma_fuente": 0, "sin_explicar": 0}
        m.json("conciliacion.json", {"lote": LOTE, "casilla": CASILLA, "totales": {"sin_explicar": 0}, "carpetas": [
            fila(BANDEJA, BANDEJA, 2), fila(BARRA_TAR, BARRA, 1), fila(ENVIADOS, ENVIADOS, 1)]})

    def ruta(self, rel):
        return self.m.ruta(rel)

    def arbol_lote(self, destino="arbol", conciliacion=True):
        argv = ["arbol", "--registro", self.ruta("store/_log/registro.sqlite"), "--store", self.ruta("store"),
                "--destino", self.ruta(destino), "--lote", LOTE, "--censo", self.ruta("censo.json")]
        if conciliacion:
            argv += ["--conciliacion", self.ruta("conciliacion.json")]
        return correr(self.r, *argv)

    def leer(self, rel):
        with open(self.ruta(rel), encoding="utf-8") as fh:
            return json.load(fh)

    def huellas(self, cambio=None):
        """Las huellas que daría un cliente perfecto: las de `esperado.json`, con `cambio(items)` aplicado."""
        esperado = self.leer("arbol/esperado.json")["items"]
        nodos = self.leer("arbol/carpetas.json")["carpetas"]
        propios = ("clave", "carpeta", "en_enviados", "remitente_es_dueno", "es_enviado")
        items = [dict({k: v for k, v in it.items() if k not in propios}, carpeta=list(it["carpeta"]["niveles"]),
                      leido=True, sent=True, clase="IPM.Note") for it in esperado]
        if cambio:
            cambio(items)
        self.m.json("huellas.json", {"items": items, "carpetas": [{"niveles": list(n["niveles"]), "n": n["n_arbol"]}
                                                                  for n in nodos if n.get("creada")]})
        self.m.bytes("regenerado.pst", b"archivo de datos de juguete")


class ArbolPorLote(Mundo):
    def test_arbol_con_cuadre_en_verde(self):
        rc, out, err = self.arbol_lote()
        self.assertEqual(rc, 0, out + err)
        self.assertIn(f"Árbol regenerado: lote {LOTE!r} · casilla {CASILLA}", out)
        cuadre = self.leer("arbol/cuadre.json")
        self.assertTrue(cuadre["verde"])
        man = self.leer("arbol/manifiesto.json")
        self.assertEqual(man["totales"]["items"], 4)           # R1 dos veces, R2, E1
        self.assertEqual(man["totales"]["mensajes"], 3)
        nodos = {tuple(c["niveles"]): c for c in self.leer("arbol/carpetas.json")["carpetas"]}
        self.assertIn(("Bandeja de entrada", "Ventas / Norte"), nodos)     # un nivel, con su `/`
        self.assertTrue(nodos[("Bandeja de entrada", "Vacía")]["creada"])  # la vacía del censo se recrea
        self.assertFalse(nodos[("Calendario",)]["creada"])
        self.assertEqual(nodos[("Bandeja de entrada", "Ventas / Norte")]["fs"], "arbol/Bandeja de entrada/Ventas %2F Norte")
        for it in man["items"]:
            with open(os.path.join(self.ruta("arbol"), *it["archivo"].split("/")), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), it["sha256"])

    def test_sin_conciliacion_no_hay_cuadre(self):
        rc, out, _ = self.arbol_lote(conciliacion=False)
        self.assertEqual(rc, 0)
        self.assertIn("sin --conciliacion", out)
        self.assertFalse(os.path.exists(self.ruta("arbol/cuadre.json")))

    def test_destino_con_contenido_rehusa(self):
        self.m.texto("arbol/otro.txt", "x")
        rc, _, err = self.arbol_lote()
        self.assertEqual(rc, 1)
        self.assertIn("ya existe y no está vacía", err)

    def test_sin_modo_rehusa(self):
        rc, _, err = correr(self.r, "arbol", "--registro", self.ruta("store/_log/registro.sqlite"), "--store",
                            self.ruta("store"), "--destino", self.ruta("arbol"))
        self.assertEqual(rc, 1)
        self.assertIn("elegí un modo", err)

    def test_clasificacion_por_defecto_sale_de_la_configuracion(self):
        self.assertEqual(self.r.CLASIFICACION_DEFAULT, self.clasificacion)
        with mock.patch.object(self.r.clasificar, "cargar_clasificacion",
                               wraps=self.r.clasificar.cargar_clasificacion) as cargar:
            self.arbol_lote()
        cargar.assert_called_once_with(self.clasificacion)

    def test_esperado_trae_la_huella_del_asunto_como_lo_muestra_el_cliente(self):
        self.arbol_lote()
        esperado = {it["clave"]: it for it in self.leer("arbol/esperado.json")["items"]}
        e1 = esperado[self.clave["E1"]]
        self.assertIsNone(e1["message_id"])
        self.assertTrue(e1["en_enviados"] and e1["remitente_es_dueno"])
        self.assertEqual(e1["asunto_sha1"], self.r.asunto_sha1("RE: Plano"))
        self.assertEqual([a["nombre"] for a in e1["adjuntos"]], ["plano.pdf"])


class ArbolPorPersona(Mundo):
    def correr_sam(self, sam, *extra):
        return correr(self.r, "arbol", "--registro", self.ruta("store/_log/registro.sqlite"), "--store",
                      self.ruta("store"), "--destino", self.ruta("arbol"), "--sam", sam, "--padron", self.padron, *extra)

    def test_lo_que_no_tiene_fuente_propia_va_a_la_carpeta_configurada(self):
        rc, out, err = self.correr_sam("DAN")
        self.assertEqual(rc, 0, out + err)
        niveles = {tuple(it["carpeta_outlook"]["niveles"]) for it in self.leer("arbol/manifiesto.json")["items"]}
        self.assertEqual(niveles, {("Recibidos",)})          # E1 y V1: DAN no es el remitente

    def test_las_carpetas_de_la_restauracion_salen_de_la_configuracion(self):
        r = instalar(self, restore={"carpeta_recibidos": "Entrada restaurada", "carpeta_enviados": "Salida restaurada"})
        self.r = r
        self.correr_sam("DAN")
        niveles = {tuple(it["carpeta_outlook"]["niveles"]) for it in self.leer("arbol/manifiesto.json")["items"]}
        self.assertEqual(niveles, {("Entrada restaurada",)})

    def test_fuera_del_padron(self):
        rc, _, err = self.correr_sam("NADIE")
        self.assertEqual(rc, 1)
        self.assertIn("no es una persona del padrón", err)

    def test_los_roles_de_lectura_salen_de_la_configuracion(self):
        from archivo.nucleo import modelo
        fila = {"archivo": "store\\colectivo\\ventas\\aa\\x.eml", "area": "colectivo", "identidades": ["ZED"]}
        padron = {"_personas": {}}
        self.assertTrue(self.r.puede_leer("ANA", modelo.ROL_DIRECCION, fila, padron, {}))
        self.assertTrue(self.r.puede_leer("BEA", modelo.ROL_MANDO_MEDIO, fila, padron, {"ZED": set()}))
        self.assertFalse(self.r.puede_leer("DAN", modelo.ROL_OPERATIVO, fila, padron, {"ZED": set()}))


class CompararExcepcionesAprobar(Mundo):
    def setUp(self):
        super().setUp()
        self.arbol_lote()

    def comparar(self, *extra):
        return correr(self.r, "comparar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                      "--huellas", self.ruta("huellas.json"), *extra)

    def test_huellas_iguales_dan_verde(self):
        self.huellas()
        rc, out, _ = self.comparar()
        self.assertEqual(rc, 0, out)
        comp = self.leer("arbol/comparacion.json")
        self.assertTrue(comp["verde"])
        self.assertEqual(comp["huellas"]["origen"], "archivo")
        self.assertEqual(comp["metodos"], {"clave_respaldo": 1, "message_id": 3})

    def test_un_desvio_sin_regla_da_rojo(self):
        def cambio(items):
            items[0]["asunto_sha1"] = "0" * 40
        self.huellas(cambio)
        rc, out, _ = self.comparar()
        self.assertEqual(rc, 1)
        self.assertIn("!! desvío asunto: 1", out)

    def test_una_regla_del_cliente_tiene_su_descripcion(self):
        def cambio(items):
            items[0]["de"] = "'" + items[0]["de"] + "'"      # la forma de readpst: regla `direcciones_readpst`
        self.huellas(cambio)
        rc, out, _ = self.comparar()
        self.assertEqual(rc, 0, out)
        self.assertIn("regla direcciones_readpst: 1 -- Outlook tomó literal una forma de readpst", out)
        comp = self.leer("arbol/comparacion.json")
        self.assertEqual(list(comp["reglas_descripcion"]), ["direcciones_readpst"])

    def test_carpeta_de_sistema_del_cliente_no_es_sobrante(self):
        def cambio(items):
            pass
        self.huellas(cambio)
        h = self.leer("huellas.json")
        h["carpetas"].append({"niveles": ["Search Folders"], "n": 0})
        self.m.json("huellas.json", h)
        rc, out, _ = self.comparar()
        self.assertEqual(rc, 0, out)
        filas = {tuple(f["niveles"]): f["estado"] for f in self.leer("arbol/comparacion.json")["carpetas"]}
        self.assertEqual(filas[("Search Folders",)], "por_defecto")

    def test_excepciones_aprobadas_vuelven_verde(self):
        def cambio(items):
            items[0]["asunto_sha1"] = "0" * 40
        self.huellas(cambio)
        self.comparar()
        rc, out, _ = correr(self.r, "excepciones", "--arbol", self.ruta("arbol"), "--motivo", "revisado a mano",
                            "--aprobado-por", "ANA", "--aplicar")
        self.assertEqual(rc, 0, out)
        rc, out, _ = self.comparar("--excepciones", self.ruta("arbol/excepciones.json"))
        self.assertEqual(rc, 0, out)
        self.assertIn("aprobada por ANA", out)

    def test_iniciales_con_formato_de_la_configuracion_y_siempre_enteras(self):
        self.huellas(lambda items: items[0].update(asunto_sha1="0" * 40))
        self.comparar()
        for malas in ("ABCDE", "abc", "AB1", "AB\n"):
            rc, _, err = correr(self.r, "excepciones", "--arbol", self.ruta("arbol"), "--motivo", "x",
                                "--aprobado-por", malas)
            self.assertEqual(rc, 2, malas)
            self.assertIn("--aprobado-por son las iniciales", err)
        r = instalar(self, aprobacion={"formato_iniciales": "[A-Z]{3}"})
        self.r = r
        self.assertIsNone(r._INICIALES.match("AN"))
        self.assertIsNotNone(r._INICIALES.match("ANA"))
        self.assertIsNone(r._INICIALES.match("ANAB"))

    def test_aprobar_exige_las_huellas_del_destino(self):
        self.huellas()
        self.comparar()
        rc, out, _ = correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                            "--aprobado-por", "ANA")
        self.assertEqual(rc, 1)
        self.assertIn("un --huellas de archivo no aprueba", out)

    def test_aprobar_con_las_huellas_del_destino(self):
        self.huellas()
        self.comparar()
        comp = self.leer("arbol/comparacion.json")
        comp["huellas"]["origen"] = "com"                    # lo que anota `comparar` cuando las toma el destino
        self.m.json("arbol/comparacion.json", comp)
        rc, out, _ = correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                            "--aprobado-por", "ANA")
        self.assertEqual(rc, 0, out)
        aprobacion = self.leer("arbol/aprobacion_regeneracion.json")
        self.assertEqual((aprobacion["lote"], aprobacion["aprobado_por"], aprobacion["comparar"]), (LOTE, "ANA", "verde"))
        self.assertEqual(self.r.pst_copiar.validar_aprobacion(aprobacion, LOTE, aprobacion["cuadre_sha256"]), [])

    def test_aprobar_en_ensayo_usa_el_texto_de_la_instalacion(self):
        self.huellas()
        self.comparar()
        rc, out, _ = correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"))
        self.assertIn("ENSAYO: no se escribió nada. Con el OK humano sobre el archivo regenerado", out)
        r = instalar(self, textos={"reconstruir.aprobar_ensayo": "ENSAYO de la casa."})
        rc, out, _ = correr(r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"))
        self.assertIn("ENSAYO de la casa.", out)

    def test_r2_bloqueado_se_busca_en_el_heredero(self):
        self.huellas()
        self.comparar()
        with mock.patch.object(self.r, "_bloqueado", return_value=True):
            rc, out, _ = correr(self.r, "aprobar", "--arbol", self.ruta("arbol"), "--pst", self.ruta("regenerado.pst"),
                                "--aprobado-por", "ANA")
        self.assertEqual(rc, 1)
        self.assertIn("el PST sigue bloqueado por Outlook", out)

    def test_esperado_sin_cambios(self):
        rc, out, _ = correr(self.r, "esperado", "--arbol", self.ruta("arbol"), "--aplicar")
        self.assertEqual(rc, 0, out)
        self.assertIn("campos que cambian: ninguno", out)


class Verbos(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.clasificacion = os.path.join(self._tmp.name, "clasificacion.json")

    def subverbos(self, r):
        rc, out, _ = correr(r, "--help")
        self.assertEqual(rc, 0)
        return re.search(r"\{([a-z,]+)\}", out).group(1).split(",")

    def test_con_outlook_el_orden_de_siempre(self):
        r = instalar(self)
        self.assertEqual(self.subverbos(r), ["arbol", "pst", "comparar", "excepciones", "esperado", "aprobar", "imap"])

    def test_con_eml_sin_los_verbos_del_destino(self):
        r = instalar(self, destino="eml")
        self.assertEqual(self.subverbos(r), ["arbol", "comparar", "excepciones", "esperado", "aprobar"])

    def test_un_verbo_de_destino_sin_lugar_reservado_va_al_final(self):
        r = instalar(self, destino="eml")
        eml = importlib.import_module("archivo.plugins.eml")

        def armar(sub):
            sub.add_parser("propio", help="un verbo de otro destino")
        with mock.patch.object(eml, "verbos", {"propio": (armar, lambda a: 7)}):
            self.assertEqual(self.subverbos(r)[-1], "propio")
            self.assertEqual(correr(r, "propio")[0], 7)

    def test_destino_desconocido_sale_con_2(self):
        r = instalar(self, destino="nadie")
        rc, _, err = correr(r, "--help")
        self.assertEqual(rc, 2)
        self.assertIn("reconstruir.py:", err)

    def test_aprobar_con_eml_sale_con_no_aplica(self):
        r = instalar(self, destino="eml")
        rc, _, err = correr(r, "aprobar", "--arbol", self._tmp.name, "--pst", "x.pst", "--aprobado-por", "ANA")
        self.assertEqual(rc, 3)
        self.assertIn("archivo.destino", err)

    def test_comparar_sin_huellas_con_eml_sale_con_no_aplica(self):
        r = instalar(self, destino="eml")
        m = mundo.Mundo(self._tmp.name)
        for nombre in ("manifiesto", "carpetas", "esperado"):
            m.json(f"arbol/{nombre}.json", {"modo": "lote", "lote": "L", "items": [], "carpetas": []})
        m.bytes("x.pst", b"x")
        rc, _, err = correr(r, "comparar", "--arbol", m.ruta("arbol"), "--pst", m.ruta("x.pst"))
        self.assertEqual(rc, 3)
        self.assertIn("huellas", err)


class Reexportados(unittest.TestCase):
    def setUp(self):
        self.clasificacion = "clasificacion.json"

    def test_los_del_destino_y_de_la_comparacion(self):
        r = instalar(self)
        destino = importlib.import_module("archivo.plugins.outlook.destino")
        comparacion = importlib.import_module("archivo.plugins.outlook.comparacion")
        for nombre in ("cmd_pst", "cmd_imap", "plan_subida", "_nombre_pst", "_ensayo_pst", "_cierre_pst",
                       "_conteo_json", "_vaciar", "_args_imap"):
            self.assertIs(getattr(r, nombre), getattr(destino, nombre), nombre)
        self.assertIs(r.imap_local, destino.imap_local)
        self.assertIs(r.verificar_par, comparacion.verificar_par)
        self.assertEqual(r.CUERPO_RATIO, 0.5)
        self.assertEqual(r.CUERPO_DIF_MIN, 20)
        self.assertEqual(r._CALENDARIO, (".ics", ".vcs"))
        self.assertEqual(len(r.REGLAS), 15)
        self.assertTrue({"sin_fecha", "remitente_sin_direccion", "cuerpo_alternativo_mime", "tnef"} <= set(r.REGLAS))
        self.assertIn("cmd_pst", dir(r))

    def test_con_eml_no_estan_los_del_destino_outlook(self):
        r = instalar(self, destino="eml")
        with self.assertRaises(AttributeError):
            r.cmd_pst
        with self.assertRaises(AttributeError):
            r.no_existe

    def test_importar_sin_configuracion_da_los_neutros(self):
        config.reiniciar()
        _recargar()
        self.addCleanup(_recargar)
        r = importlib.import_module("archivo.reconstruir")
        self.assertEqual((r.RECIBIDOS, r.ENVIADOS), ("Recibidos", "Enviados"))
        self.assertIsNone(r.CLASIFICACION_DEFAULT)
        with self.assertRaises(ConfigError):
            r.REGLAS                                          # sin comparación configurada


class Funciones(unittest.TestCase):
    def setUp(self):
        self.clasificacion = "clasificacion.json"
        self.r = instalar(self)

    def test_nombre_fs_es_reversible(self):
        for nombre in ("Ventas / Norte", "CON", "nul.txt", " borde. ", "100% listo", 'a<b>c:"d"|e?*'):
            fs = self.r.nombre_fs(nombre)
            self.assertFalse(set(fs) & set('<>:"/\\|?*'), fs)
            self.assertEqual(self.r.nombre_outlook(fs), nombre)

    def test_jerarquia_con_barra_en_un_nombre(self):
        j = self.r.JerarquiaCenso({"carpetas": [{"ruta": BANDEJA, "n": 1}, {"ruta": BARRA, "n": 1}]})
        self.assertEqual(j.niveles(BARRA), (BANDEJA, "Ventas / Norte"))
        self.assertEqual(self.r.alinear_con_tar(BARRA, BARRA_TAR), (BANDEJA, "Ventas / Norte"))

    def test_uri_solo_lectura(self):
        self.assertTrue(self.r.uri_solo_lectura(os.path.abspath("r.sqlite")).endswith("?mode=ro"))

    @unittest.skipUnless(os.name == "nt", "solo Windows: en Linux una ruta con barras invertidas no es UNC, y la "
                                          "herramienta en uso hace lo mismo")
    def test_uri_solo_lectura_unc(self):
        self.assertTrue(self.r.uri_solo_lectura("\\\\srv.ejemplo.test\\Datos\\r.sqlite").startswith("file:////srv"))

    def test_huella_del_asunto_sale_de_la_comparacion(self):
        datos = mundo.Mundo(tempfile.mkdtemp()).mensaje("a@ejemplo.test", "b@ejemplo.test", "=?utf-8?q?Caf=C3=A9?=")
        comparacion = importlib.import_module("archivo.plugins.outlook.comparacion")
        with mock.patch.object(comparacion, "decodificar_asunto", return_value="otro asunto") as dec:
            h, _ = self.r.huella_eml(datos)
        dec.assert_called()
        self.assertEqual(h["asunto_sha1"], self.r.asunto_sha1("otro asunto"))

    def test_sin_comparacion_configurada_el_asunto_como_un_cliente(self):
        r = instalar(self, comparacion=None)
        datos = mundo.Mundo(tempfile.mkdtemp()).mensaje("a@ejemplo.test", "b@ejemplo.test", "Hola")
        h, _ = r.huella_eml(datos)
        self.assertEqual(h["asunto_sha1"], r.asunto_sha1(r.headers.decodificar_como_cliente("Hola")))

    def test_resumen_legible_decodifica_solo_palabras_codificadas(self):
        self.assertEqual(self.r.resumen_legible("=?utf-8?B?UmV1bmnDs24=?="), "Reunión")
        self.assertEqual(self.r.resumen_legible("Reunión"), "Reunión")

    def test_emparejar_usa_la_pasada_del_cliente_antes_de_la_de_sin_fecha(self):
        e = [{"clave": "c1", "message_id": None, "fecha_utc": "2026-01-15T12:00:00Z", "asunto_sha1": "s",
              "asunto_convocatoria_sha1": ["r"], "de": "a@ejemplo.test", "para": [], "adjuntos": []}]
        p = [{"message_id": None, "fecha_utc": "2026-01-15T12:00:00Z", "asunto_sha1": "r",
              "clase": "IPM.Schedule.Meeting.Request", "de": "a@ejemplo.test", "para": []}]
        pares, libres_e, libres_p = self.r.emparejar(e, p)
        self.assertEqual(pares, [(0, 0, "convocatoria_fecha")])
        comparacion = importlib.import_module("archivo.plugins.outlook.comparacion")
        with mock.patch.object(comparacion, "emparejar_extra", return_value=[]):
            self.assertEqual(self.r.emparejar(e, p)[0], [])

    def test_cuerpo_distinto_con_los_umbrales_de_la_comparacion(self):
        self.assertEqual(self.r.cuerpo_distinto(100, 10), "largo")
        self.assertIsNone(self.r.cuerpo_distinto(100, 90))
        self.assertEqual(self.r.cuerpo_distinto(0, 5), "vacio")
        comparacion = importlib.import_module("archivo.plugins.outlook.comparacion")
        with mock.patch.object(comparacion, "cuerpo_dif_min", 1000):
            self.assertIsNone(self.r.cuerpo_distinto(100, 10))

    def test_r2_espacio_y_disk_usage_se_buscan_en_el_heredero(self):
        import collections
        lleno = collections.namedtuple("u", "total used free")(10, 10, 0)
        with mock.patch.object(self.r.shutil, "disk_usage", return_value=lleno):
            with self.assertRaises(self.r.ErrorFatal):
                self.r._espacio(".", 1, "algo")

    def test_sha_pst_bloqueado(self):
        with mock.patch.object(self.r, "_sha256_archivo", side_effect=PermissionError):
            with tempfile.NamedTemporaryFile(delete=False) as fh:
                pass
            self.addCleanup(os.remove, fh.name)
            with self.assertRaises(self.r.ErrorFatal):
                self.r._sha_pst(fh.name)

    def test_registro_en_solo_lectura(self):
        d = tempfile.mkdtemp()
        ruta = os.path.join(d, "r.sqlite")
        con = sqlite3.connect(ruta)
        con.execute("CREATE TABLE mensajes (clave, area, bucket, archivo, identidades, fuentes)")
        con.execute("INSERT INTO mensajes VALUES ('k', 'a', 'b', 'x', '[]', '[]')")
        con.commit()
        con.close()
        self.assertEqual([f["clave"] for f in self.r.leer_registro(ruta)], ["k"])


if __name__ == "__main__":
    unittest.main()
