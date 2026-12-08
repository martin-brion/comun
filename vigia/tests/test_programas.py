"""Los programas de 0.6.0 (CONTRATO §3 y §6): lo que corre fuera de los contenedores y de los paquetes del sistema. Una pieza
más, con candidata, maduración, plazo y ventana, y el tipo de acción `programa` en la lista cerrada: estreno con el dueño
presente, vuelta atrás a la versión exacta de hoy y recuperación tras un corte midiendo, sin repetir. Un caso por regla, con
un servidor y unas publicaciones de mentira."""
import json
import unittest
from unittest import mock

from vigia import config, corrida, ejecutor, estado, fuentes

import datos
from datos import AHORA, H2, Red, tag
from test_ejecutor import ACCIONES, Corte
from test_unico import DIA, PG, VIEJA, Maquina, Unico

PROGRAMA = dict(ACCIONES, instalar_programa=["accion", "instalar", "{programa}", "{version}"],
                verificar_programa=["accion", "verificar-programa", "{programa}"],
                volver_programa=["accion", "volver-programa", "{programa}", "{version}"])
ESCANER = {"nombre": "escaner", "servidor": "principal", "version": ["version", "escaner"],
           "fuente": {"github": "ejemplo/escaner"}, "nivel": "patch", "playbook": "programa"}
RESPALDO = {"nombre": "respaldo", "servidor": "principal", "version": ["version", "respaldo"],
            "fuente": {"paquete": "herramienta-respaldo"}, "nivel": "patch", "playbook": "programa"}
URL = fuentes.GITHUB.format(repo="ejemplo/escaner")


def publicacion(nombre, publicada=VIEJA, **k):
    return dict({"tag_name": nombre, "published_at": publicada, "draft": False, "prerelease": False}, **k)


class Programas(Maquina):
    """El servidor de mentira con programas: la versión que imprime cada uno y las acciones que la cambian."""

    def __init__(self, servicios):
        super().__init__(servicios)
        self.version = {"escaner": "0.58.1", "respaldo": "0.17.1-1"}
        self.legible = True
        self.instala = True                         # instalar sale con cero
        self.cambia = True                          # y la versión que imprime cambia
        self.no_verifica = set()                    # versiones que no pasan `verificar_programa`
        self.falla_volver_programa = False
        self.corte_programa = None                  # ("antes" | "despues", orden)
        self.paquetes = []

    def leer(self, argv, tope):
        if not self.legible or argv[0] != "version" or argv[1] not in self.version:
            return 1, b""
        return 0, f"v{self.version[argv[1]]}\nnotas de la versión\n".encode()

    def tomar(self, servidor, ahora, vigencia):
        t = super().tomar(servidor, ahora, vigencia)
        if t["estado"] == "ok":
            t["foto"]["sistema"]["paquetes"] = [dict(p) for p in self.paquetes]
        return t

    def correr(self, argv, tope):
        orden = argv[1]
        if orden not in ("instalar", "verificar-programa", "volver-programa"):
            return super().correr(argv, tope)
        self.llamadas.append(argv[1:])
        if self.corte_programa == ("antes", orden):
            raise Corte()
        programa = argv[2]
        if orden == "verificar-programa":
            return 1 if self.version[programa] in self.no_verifica else 0
        if (orden == "instalar" and not self.instala) or (orden == "volver-programa" and self.falla_volver_programa):
            return 1
        if orden == "volver-programa" or self.cambia:
            self.version[programa] = argv[3]
        if self.corte_programa == ("despues", orden):
            raise Corte()
        return 0


class Base(Unico):
    def setUp(self):
        super().setUp()
        # Postgres al día: la única candidata es la del programa.
        self.s = Programas({"db": f"postgres:16.16@{H2}"})
        self.red.respuestas[URL] = (200, {}, json.dumps([publicacion("v0.58.2"), publicacion("v0.58.1")]).encode())
        self.cfg = self.config(programas=[ESCANER], playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})

    def aplicar(self, presente=False, cfg=None, s=None, escanear=None):
        datos.kev(self.red)
        return ejecutor.aplicar(cfg or self.cfg, presente=presente, tomar=self.s.tomar, pedir=self.red,
                                correr=self.s.correr, reloj=self.reloj,
                                dormir=lambda n: setattr(self, "ahora", self.ahora + n), local=__import__("time").gmtime,
                                escanear=lambda *a: {}, leer_local=self.s.leer)

    def correr(self, ahora=None, cfg=None):
        datos.kev(self.red)
        return corrida.correr(cfg or self.cfg, ahora or self.ahora, tomar=self.s.tomar, pedir=self.red,
                              escanear=lambda *a: {}, leer_local=self.s.leer)

    def pieza(self, r, nombre="programa/escaner"):
        return next(p for p in r["servidores"][0]["piezas"] if p["pieza"] == nombre)

    def candidata(self, propuesta="0.58.2"):
        return super().candidata(propuesta)

    def programa(self):
        return [l for l in self.s.llamadas if l[0] in ("instalar", "verificar-programa", "volver-programa")]


class Configuracion(Base):
    def test_un_programa_se_declara_con_su_fuente_y_es_una_pieza_mas(self):
        self.assertEqual(self.cfg["componentes"]["programa/escaner"]["nivel"], "patch")
        (p,) = self.cfg["programas"]
        self.assertEqual((p["version"], p["fuente"]), (["version", "escaner"], {"github": "ejemplo/escaner"}))

    def test_lo_que_no_tiene_forma_no_entra(self):
        for mal in (dict(ESCANER, fuente={"github": "ejemplo/escaner", "paquete": "x"}), dict(ESCANER, fuente={}),
                    dict(ESCANER, fuente={"github": "sin-barra"}), dict(ESCANER, fuente={"github": "a/../b"}),
                    dict(ESCANER, fuente={"url": "https://ejemplo.test"}), dict(ESCANER, version="escaner --version"),
                    dict(ESCANER, servidor="otro"), dict(ESCANER, playbook="imagen"), dict(ESCANER, nombre="Escaner"),
                    dict(ESCANER, otro=1)):
            with self.assertRaises(config.ConfigError, msg=mal):
                self.config(programas=[mal])
        with self.assertRaises(config.ConfigError):
            self.config(programas=[ESCANER, ESCANER])
        with self.assertRaises(config.ConfigError):
            self.config(componentes={"programa/escaner": {"nivel": "patch"}})

    def test_no_hereda_por_defecto(self):
        cfg = self.config(programas=[{k: v for k, v in ESCANER.items() if k != "nivel"}],
                          por_defecto={"nivel": "minor"})
        self.assertEqual(cfg["componentes"]["programa/escaner"]["nivel"], "nunca")

    def test_las_acciones_de_programa_estan_en_la_lista_cerrada(self):
        self.assertEqual(config.PLAYBOOKS["programa"],
                         ("respaldo_vigente", "instalar_programa", "verificar_programa", "volver_programa"))
        with self.assertRaises(config.ConfigError):
            self.config(acciones={"principal": dict(PROGRAMA, instalar_programa="accion instalar {programa}")})


class Fuente(unittest.TestCase):
    def test_las_publicaciones_sin_borradores_ni_preliminares(self):
        pedidos = []

        def pedir(url, cabeceras=None, **k):
            pedidos.append((url, k))
            return 200, {"link": '<https://api.github.com/x?page=2>; rel="next"'}, json.dumps([
                publicacion("v0.59.0-rc1", prerelease=True), publicacion("v0.59.0", draft=True),
                {"tag_name": "v0.58.9", "published_at": VIEJA}, publicacion("v0.58.2"), publicacion("0.58.1"),
                publicacion("v1.0; rm"), publicacion(None)]).encode()
        f = fuentes.github("ejemplo/escaner", pedir)
        self.assertEqual([e["nombre"] for e in f["etiquetas"]], ["0.58.2", "0.58.1"])
        self.assertTrue(f["hay_mas"])
        ((url, k),) = pedidos
        self.assertEqual((url, k), (URL, {"destinos": {"api.github.com"}}))

    def test_lo_que_no_se_entiende_es_desconocido(self):
        for respuesta in ((404, {}, b"{}"), (200, {}, b"{}"), (200, {}, b"[1]"), (200, {}, b"no es json")):
            self.assertEqual(fuentes.github("ejemplo/escaner", lambda *a, **k: respuesta)["estado"], "desconocido")
        self.assertEqual(fuentes.github("../x", lambda *a, **k: 1 / 0)["estado"], "desconocido")


class Pieza(Base):
    def test_la_version_que_corre_y_la_publicada_dan_una_candidata(self):
        p = self.pieza(self.correr())
        self.assertEqual((p["estado"], p["actual"], p["playbook"]), ("atrasada", "0.58.1", "programa"))
        c = p["candidata"]
        self.assertEqual((c["propuesta"], c["salto"], c["compuerta_version"]), ("0.58.2", "patch", "pasaría"))
        self.assertEqual(self.candidata()["pieza"], "programa/escaner")

    def test_sin_poder_leer_la_version_es_desconocido_nunca_al_dia(self):
        self.s.legible = False
        p = self.pieza(self.correr())
        self.assertEqual((p["estado"], p["candidata"]), ("desconocido", None))
        self.red.respuestas[URL] = (500, {}, b"")
        self.s.legible = True
        self.assertEqual(self.pieza(self.correr())["estado"], "desconocido")

    def test_una_publicacion_reciente_espera_su_maduracion(self):
        self.red.respuestas[URL] = (200, {}, json.dumps([publicacion("v0.58.2", "2027-01-14T00:00:00Z")]).encode())
        c = self.pieza(self.correr())["candidata"]
        self.assertTrue(c["compuerta_version"].startswith("espera"), c["compuerta_version"])

    def test_un_paquete_cuenta_desde_que_se_lo_vio_pendiente(self):
        cfg = self.config(programas=[RESPALDO], playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})
        self.s.paquetes = [{"nombre": "herramienta-respaldo", "origen": "ejemplo", "de": "0.17.1-1", "a": "0.17.3-1",
                          "seguridad": False}]
        c = self.pieza(self.correr(cfg=cfg), "programa/respaldo")["candidata"]
        self.assertEqual((c["propuesta"], c["salto"]), ("0.17.3-1", "patch"))
        self.assertTrue(c["compuerta_version"].startswith("espera"))
        c = self.pieza(self.correr(AHORA + 30 * DIA, cfg=cfg), "programa/respaldo")["candidata"]
        self.assertEqual(c["compuerta_version"], "pasaría")

    def test_otra_epoca_del_paquete_es_un_salto_mayor(self):
        cfg = self.config(programas=[RESPALDO], playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})
        self.s.paquetes = [{"nombre": "herramienta-respaldo", "origen": "ejemplo", "de": "0.17.1-1", "a": "1:0.17.3-1",
                          "seguridad": False}]
        c = self.pieza(self.correr(cfg=cfg), "programa/respaldo")["candidata"]
        self.assertEqual((c["salto"], c["compuerta_version"]), ("mayor", "fuera: salto mayor"))


class Aplicar(Base):
    def test_el_estreno_pide_al_dueno_presente(self):
        (paso,) = self.aplicar()["pasos"]
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["estreno"])
        self.assertEqual(self.programa(), [])

    def test_instala_mide_la_version_y_verifica(self):
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "aplicada")
        self.assertEqual(self.s.llamadas, [["respaldo"], ["instalar", "escaner", "0.58.2"],
                                           ["verificar-programa", "escaner"]])
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.assertTrue(estado.estrenado(self.db(), "programa"))
        (e,) = estado.diario(self.db())
        self.assertEqual((e["paso"], e["resultado"], e["datos"]["a"]), ("instalar", "hecho", "0.58.2"))

    def test_la_intencion_queda_escrita_antes_del_efecto(self):
        vistos, original = [], self.s.correr

        def espiar(argv, tope):
            if argv[1] == "instalar":
                vistos.append([(e["paso"], e["resultado"]) for e in estado.diario(self.db())])
            return original(argv, tope)
        self.s.correr = espiar
        self.aplicar(presente=True)
        self.assertEqual(vistos, [[("instalar", None)]])

    def test_sin_respaldo_vigente_no_instala(self):
        self.s.respaldo = False
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["respaldo"])
        self.assertEqual(self.programa(), [])

    def test_si_no_imprime_la_version_nueva_vuelve_a_la_de_hoy(self):
        self.s.cambia = False                       # la instalación sale con cero pero no cambió nada
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "falló; quedó como estaba")
        self.assertIn(["volver-programa", "escaner", "0.58.1"], self.programa())
        self.assertEqual(self.candidata()["estado"], "esperando")

    def test_si_no_verifica_vuelve_atras_y_verifica_la_de_hoy(self):
        self.s.no_verifica = {"0.58.2"}
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "falló; quedó como estaba")
        self.assertEqual(self.s.version["escaner"], "0.58.1")
        self.assertEqual(self.programa()[-2:], [["volver-programa", "escaner", "0.58.1"], ["verificar-programa", "escaner"]])

    def test_la_segunda_falla_deja_de_intentar(self):
        self.s.instala = False
        self.aplicar(presente=True)
        self.ahora = AHORA + 7 * DIA
        self.aplicar(presente=True)
        self.assertEqual(self.candidata()["estado"], "escalada")
        self.assertIn(f"fallo-{self.candidata()['id']}", self.incidentes())

    def test_si_la_vuelta_atras_falla_queda_roto_y_bloquea_el_servidor(self):
        self.s.no_verifica = {"0.58.2"}
        self.s.falla_volver_programa = True
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "falló y la vuelta atrás también")
        cid = self.candidata()["id"]
        self.assertEqual(self.incidentes()[f"roto-{cid}"], "vuelta atrás fallida")
        self.assertIn("El programa puede haber quedado", estado.incidentes(self.db())[0]["texto"])
        self.assertIn("principal", estado.bloqueados(self.db()))

    def test_una_imagen_no_se_aplica_con_el_tipo_programa_ni_un_programa_con_otro(self):
        self.s = Programas({"db": f"postgres:16.15@{datos.H}"})
        cfg = self.config(componentes={PG: {"nivel": "patch", "playbook": "programa"}}, playbooks=["imagen", "programa"],
                          acciones={"principal": PROGRAMA})
        (paso,) = self.aplicar(presente=True, cfg=cfg)["pasos"]
        self.assertEqual(paso["compuertas"][1][:2], ("tipo de acción", False))
        self.assertEqual(self.s.llamadas, [])

    def test_sin_tipo_de_accion_declarado_el_programa_no_se_toca(self):
        cfg = self.config(programas=[{k: v for k, v in ESCANER.items() if k != "playbook"}],
                          playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})
        (paso,) = self.aplicar(presente=True, cfg=cfg)["pasos"]
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["tipo de acción"])

    def test_los_huecos_se_validan_antes_de_armar_el_comando(self):
        llamadas = []
        for mala in ("-rf", "1.0 rm", "1.0;rm", "", "a" * 200, "1.0\n"):
            self.assertFalse(ejecutor.accion(self.cfg, "principal", "instalar_programa",
                                             {"programa": "escaner", "version": mala}, lambda a, t: llamadas.append(a)))
        self.assertFalse(ejecutor.accion(self.cfg, "principal", "verificar_programa", {"programa": "../x"},
                                         lambda a, t: llamadas.append(a)))
        self.assertEqual(llamadas, [])

    def test_sin_version_exacta_de_hoy_no_hay_vuelta_atras(self):
        pieza = self.pieza(self.correr())
        pieza["candidata"]["actual"] = "0.58.1 rm"
        g = ejecutor.compuertas(self.cfg, self.db(), "principal", pieza, True, self.s.correr)
        self.assertIn(("vuelta atrás", False), [x[:2] for x in g])
        self.assertEqual(self.s.llamadas, [])


class Cortes(Base):
    def cortar(self, momento, orden="instalar"):
        self.s.corte_programa = (momento, orden)
        with self.assertRaises(Corte):
            self.aplicar(presente=True)
        self.s.corte_programa = None
        self.s.llamadas.clear()

    def test_un_corte_despues_de_instalar_se_resuelve_midiendo_sin_repetir(self):
        self.cortar("despues")
        self.aplicar(presente=True)
        self.assertNotIn("instalar", [l[0] for l in self.s.llamadas])
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.assertEqual(estado.intentos_abiertos(self.db()), [])
        self.assertTrue(estado.estrenado(self.db(), "programa"))

    def test_un_corte_antes_de_instalar_queda_como_estaba(self):
        self.cortar("antes")
        self.aplicar(presente=True)
        (no_aplicado, hecho) = estado.diario(self.db())
        self.assertEqual((no_aplicado["resultado"], hecho["resultado"]), ("no aplicado", "hecho"))
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.assertEqual(self.incidentes(), {})

    def test_un_corte_entre_dos_pasos_se_resuelve_sin_repetir(self):
        # La instalación quedó hecha y anotada; el corte llegó antes de cerrar el intento.
        self.correr()
        c = self.candidata()
        intento = estado.abrir_intento(self.db(), c["id"], "principal", {
            "tipo": "programa", "programa": "escaner", "pares": [], "de": "0.58.1", "a": "0.58.2", "version": None,
            "ventana": None, "sin_madurar": [], "pieza": "programa/escaner", "propuesta": "0.58.2"}, AHORA)
        n = estado.intencion(self.db(), c["id"], "principal", "instalar",
                             {"tipo": "programa", "programa": "escaner", "de": "0.58.1", "a": "0.58.2"}, AHORA)
        self.s.version["escaner"] = "0.58.2"
        estado.resultado(self.db(), n, "hecho", "", AHORA)
        self.aplicar(presente=True)
        self.assertNotIn("instalar", [l[0] for l in self.s.llamadas])
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.assertNotIn(intento, [i["n"] for i in estado.intentos_abiertos(self.db())])

    def test_un_corte_antes_de_volver_atras_escala_sin_repetir(self):
        self.s.no_verifica = {"0.58.2"}
        original = estado.intencion

        def intencion(db, cid, servidor, paso, *a):
            if paso == "volver":
                raise Corte()
            return original(db, cid, servidor, paso, *a)
        with mock.patch.object(estado, "intencion", intencion), self.assertRaises(Corte):
            self.aplicar(presente=True)
        self.s.llamadas.clear()
        self.aplicar(presente=True)
        self.assertEqual([l[0] for l in self.s.llamadas], ["verificar-programa"])
        cid = self.candidata()["id"]
        self.assertEqual(self.incidentes(), {f"ambiguo-{cid}": "a medias"})
        self.assertIn("principal", estado.bloqueados(self.db()))

    def test_sin_poder_medir_la_version_tras_un_corte_escala(self):
        self.cortar("despues")
        self.s.legible = False
        self.aplicar(presente=True)
        self.assertEqual(self.s.llamadas, [])
        cid = self.candidata()["id"]
        self.assertEqual(self.incidentes(), {f"ambiguo-{cid}": "a medias"})
        self.assertEqual(self.candidata()["estado"], "escalada")

    def test_un_paso_suelto_que_no_se_puede_medir_escala(self):
        # Un paso sin su intento (el corte llegó entre la intención y el intento): lo decide el paso solo.
        self.correr()
        c = self.candidata()
        estado.intencion(self.db(), c["id"], "principal", "instalar",
                         {"tipo": "programa", "programa": "escaner", "de": "0.58.1", "a": "0.58.2"}, AHORA)
        self.s.legible = False
        db = self.db()
        self.assertEqual(ejecutor.recuperar(self.cfg, db, self.s.tomar, self.reloj, self.s.correr, self.s.leer),
                         {"principal"})
        self.assertEqual((self.incidentes(), self.s.llamadas), ({f"ambiguo-{c['id']}": "a medias"}, []))

    def test_un_corte_volviendo_atras_que_ya_volvio_queda_como_estaba(self):
        self.s.no_verifica = {"0.58.2"}
        self.cortar("despues", "volver-programa")
        db = self.db()
        esperan = ejecutor.recuperar(self.cfg, db, self.s.tomar, self.reloj, self.s.correr, self.s.leer)
        self.assertEqual((esperan, self.s.llamadas), (set(), [["verificar-programa", "escaner"]]))
        volver = estado.diario(db)[-1]
        self.assertEqual((volver["paso"], volver["resultado"]), ("volver", "hecho"))
        self.assertEqual((self.candidata()["estado"], self.incidentes(), estado.intentos_abiertos(db)),
                         ("esperando", {}, []))


class RevisionDev2(Base):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.2 que toca los programas, con su número."""

    # 1
    def paquete(self, actual, pendiente):
        cfg = self.config(programas=[RESPALDO], playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})
        self.s.version["respaldo"] = actual
        self.s.paquetes = [{"nombre": "herramienta-respaldo", "origen": "ejemplo", "de": actual, "a": pendiente,
                            "seguridad": False}]
        self.correr(cfg=cfg)
        return self.pieza(self.correr(AHORA + 30 * DIA, cfg=cfg), "programa/respaldo")

    def test_1_la_comparacion_de_versiones_de_paquete_es_la_de_debian(self):
        from vigia import programas
        menores = [  # cada par: (anterior, posterior)
            ("1.4.2-1", "1.4.3-1"), ("1.4.3~rc1-1", "1.4.3-1"), ("1.4.3~rc1", "1.4.3"), ("1.0~~", "1.0~~a"),
            ("1.0~~a", "1.0~"), ("1.0~", "1.0"), ("1.0", "1.0a"), ("1.0a", "1.0+"), ("1.0", "1.0+dfsg"),
            ("1.9", "1.10"), ("1.0-1", "1.0-2"), ("1.0-9", "1.0-10"), ("2.40.1-1~deb12u1", "2.40.1-1"),
            ("2.40.1-1", "2.40.1-1+deb12u1"), ("9.9-9", "1:0.1-1"), ("1:9.9", "2:0.1"), ("1.2-3-4", "1.2-3-5"),
            ("1.2-3-9", "1.2-4-1"), ("0.17.1-1", "0.17.10-1"), ("1.0.a", "1.0.+"), ("1.0-1~bpo12+1", "1.0-1"),
            ("5:24.0.7-1~debian.12~bookworm", "5:24.0.7-1"), ("1.0-0ubuntu0~22.04.1", "1.0-0ubuntu0.22.04.1")]
        for a, b in menores:
            with self.subTest(a=a, b=b):
                self.assertEqual((programas.comparar_paquete(a, b), programas.comparar_paquete(b, a)), (-1, 1))
        for a, b in (("1.0", "1.0"), ("1.01", "1.1"), ("1.0", "1.0-0"), ("0:1.0-1", "1.0-1"), ("1.00-01", "1.0-1")):
            with self.subTest(a=a, b=b):
                self.assertEqual(programas.comparar_paquete(a, b), 0)
        # Lo que no tiene forma de versión de Debian no se sabe comparar: desconocido, nunca «anterior» ni «igual».
        for mala in ("v1.0", "", "1.0_1", "1:", "a1.0", "1.0-", "1.0-1-", "1.0 1", None, "1.0-a:b"):
            with self.subTest(mala=mala):
                self.assertIsNone(programas.comparar_paquete(mala, "1.0"))
                self.assertIsNone(programas.comparar_paquete("1.0", mala))

    def test_1_una_preliminar_se_reconoce_por_su_version_de_origen(self):
        from vigia import programas
        for texto, previa in (("1.4.3~rc1-1", True), ("1.4.3rc1-1", True), ("2.0~beta2", True), ("2.0.beta2-1", True),
                              ("1.0~git20260101-1", True), ("1.4.3-1", False), ("1.4.3-1~deb12u1", False),
                              ("2:1.0+dfsg-1+b1", False), ("1.0-1~bpo12+1", False), ("1.1.1w-1", False)):
            with self.subTest(texto=texto):
                self.assertEqual(programas.preliminar_paquete(texto), previa)

    def test_1_un_retroceso_del_paquete_no_se_propone(self):
        p = self.paquete("1.4.3-1", "1.4.2-1")
        self.assertEqual((p["estado"], p["candidata"]), ("al día", None))
        self.assertEqual([o["version"] for o in p["otras"]], ["1.4.2-1"])
        self.assertEqual(self.paquete("1:1.0-1", "2.0-1")["candidata"], None)        # otra época, anterior

    def test_1_una_preliminar_del_paquete_no_se_propone(self):
        p = self.paquete("1.4.2-1", "1.4.3~rc1-1")
        self.assertEqual((p["estado"], p["candidata"]), ("al día", None))
        self.assertIn("preliminar", p["otras"][0]["nota"])
        # Una revisión de la distribución con `~` es estable, y posterior: se propone.
        c = self.paquete("1.4.2-1~deb12u1", "1.4.2-1~deb12u2")["candidata"]
        self.assertEqual((c["propuesta"], c["compuerta_version"]), ("1.4.2-1~deb12u2", "pasaría"))

    def test_1_lo_que_no_se_sabe_comparar_es_desconocido(self):
        p = self.paquete("1.4.2-1", "1.4.3_1")
        self.assertEqual((p["estado"], p["candidata"]), ("desconocido", None))


class RevisionDev2b(Base):
    """Un caso por cada hallazgo de la revisión de las correcciones de 0.6.0-dev.2 que toca los programas, con su
    número."""

    def respaldo(self, actual, *pendientes):
        """El programa con un paquete como fuente: la versión que imprime y lo que el gestor tiene pendiente."""
        self.s.version["respaldo"] = actual
        self.s.paquetes = [{"nombre": "herramienta-respaldo", "origen": "ejemplo", "de": actual, "a": a,
                            "seguridad": False} for a in pendientes]
        return self.config(programas=[RESPALDO], playbooks=["imagen", "programa"], acciones={"principal": PROGRAMA})

    # 4
    def test_4_lo_que_corre_sin_forma_de_debian_es_desconocido_y_no_cierra_nada(self):
        cfg = self.respaldo("1.4.2-1", "1.4.3-1")
        self.correr(AHORA, cfg)
        self.correr(AHORA + 31 * DIA, cfg)                                  # venció el plazo ordinario
        cid = self.candidata("1.4.3-1")["id"]
        self.assertIn(f"plazo-{cid}", self.incidentes())
        # Lo que corre deja de tener la forma de Debian: sin nada pendiente, o con un pendiente que es esa misma versión
        # letra por letra, no se sabe comparar. Nunca «al día»: la candidata y su plazo vencido siguen abiertos.
        for ahora, pendientes in ((AHORA + 32 * DIA, ()), (AHORA + 33 * DIA, ("1.4.2_1",))):
            with self.subTest(pendientes=pendientes):
                cfg = self.respaldo("1.4.2_1", *pendientes)
                p = self.pieza(self.correr(ahora, cfg), "programa/respaldo")
                self.assertEqual((p["estado"], p["candidata"], p["actual"]), ("desconocido", None, "1.4.2_1"))
                self.assertIn("forma de una versión de Debian", p["motivo"])
                self.assertEqual(self.candidata("1.4.3-1")["estado"], "detectada")
                self.assertIn(f"plazo-{cid}", self.incidentes())

    # 6
    def test_6_con_epoca_la_version_de_origen_puede_tener_dos_puntos(self):
        from vigia import programas
        for a, b in (("1:2:3", "1:2:4"), ("1:2:3-1", "1:2:3-2"), ("1:2.3", "1:2:3"), ("1:2:9", "1:10:0"),
                     ("1:9:9", "2:0.1"), ("1:2:3~rc1-1", "1:2:3-1")):
            with self.subTest(a=a, b=b):
                self.assertEqual((programas.comparar_paquete(a, b), programas.comparar_paquete(b, a)), (-1, 1))
        self.assertEqual(programas.comparar_paquete("1:2:3", "01:2:3"), 0)
        self.assertEqual((programas.preliminar_paquete("1:2:3-1"), programas.preliminar_paquete("1:2:3~rc1-1")),
                         (False, True))
        # Sin época no puede haber dos puntos: lo de antes del primero sería la época, y no es un número.
        for mala in ("1a:2", "a:1.0", ":1.0", "1.0-1:2", "1.0:2"):
            with self.subTest(mala=mala):
                self.assertIsNone(programas.comparar_paquete(mala, "1.0"))
        # Y se propone como cualquier otra.
        c = self.pieza(self.correr(AHORA + 30 * DIA, self.respaldo("1:2:3-1", "1:2:4-1")), "programa/respaldo")
        self.assertEqual((c["estado"], c["candidata"]["propuesta"]), ("atrasada", "1:2:4-1"))


if __name__ == "__main__":
    unittest.main()
