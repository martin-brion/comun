"""El sello de 0.6.0 (CONTRATO §10): lo que cambia sin que lo cambie el vigía. La deriva y su pase, el resellado tras aplicar
y volver, cuándo se mira (corrida, ejecutor y `chequear`) y lo que el ejecutor deja escalado. Un caso por regla, que falla
sin el cambio. Sin red y con servidores de mentira."""
import contextlib
import io
import json
import os
import sqlite3
import sys
import threading
import unittest
from unittest import mock

from vigia import __main__ as cli
from vigia import chequeos, config, corrida, ejecutor, estado, sello

import datos
from datos import AHORA, H, H2, H3, imagen_id, tag
from test_unico import DIA, PG, VIEJA, Maquina, Unico

DB = "pila/db"
DERIVA = f"deriva-principal-{DB}"
COMMIT = "a" * 40
OTRO = "b" * 40


def id_de(huella):
    """El ID de imagen con que la foto de mentira muestra una imagen fijada por esa huella."""
    return imagen_id(int(huella[-8:], 16))


class Sello(Unico):
    def setUp(self):
        super().setUp()
        self.cfg = self.config(componentes={PG: {"nivel": "patch", "playbook": "imagen", "sello": True}})

    def correr(self, ahora=None, cfg=None, **k):
        datos.kev(self.red)
        k.setdefault("escanear", lambda *a: {})
        return corrida.correr(cfg or self.cfg, ahora or self.ahora, tomar=self.s.tomar, pedir=self.red, **k)

    def sellado(self, clave=DB, servidor="principal"):
        return (estado.sellos(self.db(), servidor).get(clave) or {}).get("huella")

    def noticias(self):
        return [dict(f) for f in self.db().execute("SELECT * FROM avisos WHERE evento = 'noticia' AND clase = 'sello' "
                                                   "ORDER BY n")]


class PrimeraVez(Sello):
    def test_un_servicio_que_aparece_por_primera_vez_se_sella_y_deja_una_noticia(self):
        self.correr()
        self.assertEqual(self.sellado(), id_de(H))
        self.assertEqual(self.incidentes(), {})
        (n,) = self.noticias()
        self.assertIn(DB, n["texto"])
        self.correr(AHORA + 60)
        self.assertEqual(len(self.noticias()), 1)                      # una sola vez

    def test_sin_sello_no_se_guarda_nada(self):
        self.correr(cfg=self.config())
        self.assertEqual(estado.todos_los_sellos(self.db()), [])

    def test_por_defecto_sella_todo(self):
        self.s.servicios["web"] = f"ejemplo/web:1.0.0@{H3}"
        self.red.hub("ejemplo/web", [tag("1.0.0", VIEJA, H3)])
        self.correr(cfg=self.config(por_defecto={"nivel": "nunca", "sello": True}))
        self.assertEqual({k for k in estado.sellos(self.db(), "principal")}, {DB, "pila/web"})


class Deriva(Sello):
    def test_lo_que_cambia_sin_el_vigia_abre_una_deriva_que_se_cierra_al_volver(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"                # alguien lo cambió a mano
        self.correr(AHORA + 60)
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})
        with open(os.path.join(self.cfg["estado_dir"], "avisos", corrida._archivo({"id": DERIVA}) + ".txt"), encoding="utf-8") as f:
            texto = f.read()
        self.assertIn("corre otra cosa que lo sellado, y no la cambió el vigía", texto)
        self.assertIn(f"sellar --config <configuración> principal {DB}", texto)
        self.s.servicios["db"] = f"postgres:16.15@{H}"
        self.correr(AHORA + 120)
        self.assertEqual(self.incidentes(), {})
        self.assertTrue(os.path.exists(os.path.join(self.cfg["estado_dir"], "avisos", corrida._archivo({"id": DERIVA}) + ".cerrado.txt")))

    def test_sellar_es_el_pase_de_un_despliegue_legitimo(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        hecho, texto = sello.sellar(self.cfg, "principal", "db", AHORA + 90, self.s.tomar)
        self.assertTrue(hecho, texto)
        self.assertEqual((self.incidentes(), self.sellado()), ({}, id_de(H2)))
        self.correr(AHORA + 120)
        self.assertEqual(self.incidentes(), {})

    def test_sellar_sin_poder_medir_no_sella_nada(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        self.s.medible = False
        self.assertFalse(sello.sellar(self.cfg, "principal", "db", AHORA + 90, self.s.tomar)[0])
        self.assertFalse(sello.sellar(self.cfg, "principal", "no-existe", AHORA + 90, self.s.tomar)[0])
        self.assertEqual((self.incidentes(), self.sellado()), ({DERIVA: "deriva"}, id_de(H)))

    def test_lo_que_no_se_pudo_medir_no_abre_ni_cierra(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        self.s.medible = False
        self.correr(AHORA + 120)
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})

    def test_con_una_deriva_abierta_el_vigia_no_aplica_sobre_ese_servicio(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.15@{H3}"                # otra imagen con la misma versión
        self.s.originales["db"] = self.s.servicios["db"]
        self.correr(AHORA + 60)
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["sin deriva"])
        self.assertEqual(self.s.llamadas, [])
        self.assertNotIn(f"trabada-{self.candidata()['id']}", self.incidentes())

    def test_apagar_el_sello_lo_olvida_y_cierra_la_deriva(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        self.correr(AHORA + 120, cfg=self.config())
        self.assertEqual((self.incidentes(), estado.todos_los_sellos(self.db())), ({}, []))

    def test_un_servidor_que_ya_no_se_declara_olvida_su_sello(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        cfg = self.config(servidores=[{"nombre": "otro"}], acciones={},
                          componentes={PG: {"nivel": "patch", "sello": True}})
        self.s.servicios.clear()
        self.correr(AHORA + 120, cfg=cfg)
        self.assertEqual((self.incidentes(), self.sellado()), ({}, None))


class Resellado(Sello):
    def test_una_aplicacion_del_vigia_verificada_actualiza_el_sello(self):
        self.correr()
        self.assertEqual(self.aplicar(presente=True)["pasos"][0]["resultado"], "aplicada")
        self.assertEqual(self.sellado(), id_de(H2))
        self.correr(self.ahora + 60)
        self.assertEqual(self.incidentes(), {})

    def test_una_vuelta_atras_verificada_deja_sellado_lo_que_volvio(self):
        # Dos servicios con la misma imagen: el primero cambia, el segundo falla y los dos vuelven.
        self.s = Maquina({"db": f"postgres:16.15@{H}", "db2": f"postgres:16.15@{H}"})
        self.s.falla_verificar = {"db2"}
        self.correr()
        self.assertEqual(self.aplicar(presente=True)["pasos"][0]["resultado"], "falló; quedó como estaba")
        self.assertEqual((self.sellado(), self.sellado("pila/db2")), (id_de(H), id_de(H)))
        self.correr(self.ahora + 60)
        self.assertEqual(self.incidentes(), {})

    def test_tras_un_corte_lo_que_se_acredita_queda_sellado(self):
        self.correr()
        self.s.corte = ("despues", "db")
        with self.assertRaises(Exception):
            self.aplicar(presente=True)
        self.s.corte = None
        self.aplicar(presente=True)                                      # se resuelve midiendo y verificando
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.correr(self.ahora + 60)
        self.assertEqual((self.incidentes(), self.sellado()), ({}, id_de(H2)))

    def test_lo_que_el_vigia_deja_escalado_no_es_una_deriva_y_se_sella_al_resolverlo(self):
        self.correr()
        self.s.falla_verificar = {"db"}
        self.s.falla_volver = {"db"}
        self.aplicar(presente=True)                                      # quedó con la imagen nueva, sin verificar
        roto = next(i for i in self.incidentes() if i.startswith("roto-"))
        self.correr(self.ahora + 60)
        self.assertEqual(set(self.incidentes()), {roto})
        self.assertTrue(ejecutor.resuelto(self.cfg, roto, self.ahora + 120))
        self.correr(self.ahora + 180)
        self.assertEqual((self.incidentes(), self.sellado()), ({}, id_de(H2)))
        self.assertIn(roto, self.noticias()[-1]["texto"])


class CuandoSeMira(Sello):
    def test_cada_pasada_del_ejecutor_mira_el_sello_aunque_este_fuera_de_la_ventana(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.ahora = AHORA + 3 * 3600                                    # 11:00: fuera de la ventana
        self.assertEqual(self.aplicar()["motivo"], "fuera de la ventana")
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})

    def test_chequear_lo_mira_solo_con_sello_cada_min(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.assertFalse(chequeos.chequear(self.cfg, AHORA + 60, tomar=self.s.tomar)["sello"])
        self.assertEqual(self.incidentes(), {})
        cfg = self.config(componentes={PG: {"nivel": "patch", "sello": True}}, sello={"cada_min": 15})
        self.assertTrue(chequeos.chequear(cfg, AHORA + 120, tomar=self.s.tomar)["sello"])
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})
        self.assertFalse(chequeos.chequear(cfg, AHORA + 300, tomar=self.s.tomar)["sello"])     # todavía no toca

    def test_mientras_el_ejecutor_tiene_algo_abierto_no_se_mira(self):
        cfg = self.config(componentes={PG: {"nivel": "patch", "sello": True}}, sello={"cada_min": 5})
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        n = estado.abrir_intento(self.db(), "x", "principal", {"pares": []}, AHORA)
        chequeos.chequear(cfg, AHORA + 60, tomar=self.s.tomar)
        self.correr(AHORA + 90)
        self.assertEqual(self.incidentes(), {})
        estado.cerrar_intento(self.db(), n, "hecho", AHORA + 100)
        chequeos.chequear(cfg, AHORA + 400, tomar=self.s.tomar)
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})

    def test_si_el_ejecutor_se_mueve_mientras_se_mide_no_se_mira(self):
        cfg = self.config(componentes={PG: {"nivel": "patch", "sello": True}}, sello={"cada_min": 5})
        self.correr()
        original = self.s.tomar

        def tomar(servidor, ahora, vigencia):
            # El ejecutor abre un intento y cambia la imagen mientras chequear saca la foto.
            estado.abrir_intento(self.db(), "x", "principal", {"pares": []}, ahora)
            self.s.servicios["db"] = f"postgres:16.16@{H2}"
            return original(servidor, ahora, vigencia)
        chequeos.chequear(cfg, AHORA + 60, tomar=tomar)
        self.assertEqual(self.incidentes(), {})


class Repos(Sello):
    def setUp(self):
        super().setUp()
        self.commit = COMMIT
        self.cfg = self.config(repos=[{"nombre": "addons", "servidor": "principal", "local": ["leer-commit"],
                                       "remoto": "https://forja.ejemplo.test/addons.git", "rama": "main",
                                       "sellado": True}])

    def leer(self, argv, tope):
        return 0, (self.commit + "\n").encode()

    def test_un_commit_que_cambia_abre_su_deriva_y_sellar_lo_acepta(self):
        self.correr(leer_local=self.leer)
        self.assertEqual(self.sellado("repo:addons", ""), COMMIT)
        self.commit = OTRO
        self.correr(AHORA + 60, leer_local=self.leer)
        self.assertEqual(self.incidentes(), {"deriva-repo-addons": "deriva"})
        self.assertEqual(sello.sellar(self.cfg, "principal", "addons", AHORA + 90, self.s.tomar, self.leer)[0], True)
        self.correr(AHORA + 120, leer_local=self.leer)
        self.assertEqual((self.incidentes(), self.sellado("repo:addons", "")), ({}, OTRO))

    def test_sellar_desde_la_linea_de_comandos(self):
        crudo = datos.config(self.tmp.name.replace("\\", "/"), repos=[{
            "nombre": "addons", "servidor": "principal", "local": [sys.executable, "-c", f"print('{OTRO}')"],
            "remoto": "https://forja.ejemplo.test/addons.git", "rama": "main", "sellado": True}])
        ruta = os.path.join(self.tmp.name, "vigia.json")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(crudo, f)
        cfg = config.cargar(ruta)
        db = estado.abrir(cfg["estado_dir"])
        estado.sellar(db, "", "repo:addons", COMMIT, "", AHORA)
        estado.incidente(db, "deriva-repo-addons", "deriva", "texto", AHORA)
        db.close()
        with contextlib.redirect_stdout(io.StringIO()) as salida:
            self.assertEqual(cli.main(["sellar", "--config", ruta, "principal", "addons"]), 0)
        self.assertIn("addons sellado", salida.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["sellar", "--config", ruta, "principal", "otro-repo"]), 1)
        db = estado.abrir(cfg["estado_dir"])
        self.addCleanup(db.close)
        self.assertEqual((estado.sellos(db, "")["repo:addons"]["huella"], estado.incidentes(db)), (OTRO, []))

    def test_un_commit_que_no_se_puede_leer_no_abre_ni_cierra(self):
        self.correr(leer_local=self.leer)
        self.commit = OTRO
        self.correr(AHORA + 60, leer_local=self.leer)
        self.correr(AHORA + 120, leer_local=lambda a, t: (1, b""))
        self.assertEqual(self.incidentes(), {"deriva-repo-addons": "deriva"})


class RevisionDev2(Sello):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.2 que toca el sello, con su número."""

    # 2
    def test_2_se_suspende_solo_el_sello_de_lo_que_el_intento_toco(self):
        # Dos servicios con la misma imagen: falla db y también su vuelta atrás; el intento nunca llega a db2.
        self.s = Maquina({"db": f"postgres:16.15@{H}", "db2": f"postgres:16.15@{H}"})
        self.correr()
        self.s.falla_verificar = {"db"}
        self.s.falla_volver = {"db"}
        self.assertEqual(self.aplicar(presente=True)["pasos"][0]["resultado"], "falló y la vuelta atrás también")
        roto = next(i for i in self.incidentes() if i.startswith("roto-"))
        self.assertEqual(self.s.servicios["db2"], f"postgres:16.15@{H}")
        sellos = estado.sellos(self.db(), "principal")
        self.assertEqual((sellos[DB]["suspendido"], sellos["pila/db2"]["suspendido"]), (roto, None))
        # Un cambio ajeno en db2 es una deriva, y resolver lo de db no lo acepta.
        self.s.servicios["db2"] = f"postgres:16.16@{H3}"
        self.correr(self.ahora + 60)
        self.assertEqual(set(self.incidentes()), {roto, "deriva-principal-pila/db2"})
        self.assertTrue(ejecutor.resuelto(self.cfg, roto, self.ahora + 120))
        self.correr(self.ahora + 180)
        self.assertEqual((set(self.incidentes()), self.sellado("pila/db2")), ({"deriva-principal-pila/db2"}, id_de(H)))

    # 6
    def detenido(self, nombre="db"):
        """Una foto donde Docker lista el contenedor, pero al inspeccionarlo ya se detuvo."""
        original = self.s.tomar

        def tomar(servidor, ahora, vigencia):
            t = original(servidor, ahora, vigencia)
            for c in t["foto"]["contenedores"] if t["estado"] == "ok" else []:
                if c["nombre"] == nombre:
                    c["estado"] = "exited"
            return t
        return tomar

    def test_6_sellar_no_acepta_un_servicio_detenido(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        hecho, texto = sello.sellar(self.cfg, "principal", "db", AHORA + 90, self.detenido())
        self.assertFalse(hecho, texto)
        self.assertEqual((self.incidentes(), self.sellado()), ({DERIVA: "deriva"}, id_de(H)))

    def test_6_lo_que_no_corre_no_abre_ni_cierra_una_deriva_ni_se_sella(self):
        datos.kev(self.red)

        def correr(ahora, tomar):
            corrida.correr(self.cfg, ahora, tomar=tomar, pedir=self.red, escanear=lambda *a: {})
        correr(AHORA, self.detenido())                                     # detenido la primera vez: no se sella
        self.assertIsNone(self.sellado())
        correr(AHORA + 60, self.s.tomar)
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        correr(AHORA + 120, self.detenido())                               # otra imagen, pero detenido: no abre
        self.assertEqual(self.incidentes(), {})
        correr(AHORA + 180, self.s.tomar)
        self.assertEqual(self.incidentes(), {DERIVA: "deriva"})
        self.s.servicios["db"] = f"postgres:16.15@{H}"
        correr(AHORA + 240, self.detenido())                               # lo sellado, pero detenido: no cierra
        self.assertEqual((self.incidentes(), self.sellado()), ({DERIVA: "deriva"}, id_de(H)))

    # 8
    def test_8_chequear_valida_el_movimiento_y_decide_el_sello_en_una_sola_operacion(self):
        """El intercalado de la revisión: `chequear` toma la foto A y valida el movimiento; justo después el ejecutor
        aplica, verifica y resella B (otro proceso, con su propia conexión). Sin la operación atómica, `chequear` compara
        su foto A contra el sello B y abre una deriva por un cambio del propio vigía. Con ella, el ejecutor no puede dejar
        su intención entre la validación y la decisión: espera, y aplica sobre lo ya decidido."""
        cfg = self.config(componentes={PG: {"nivel": "patch", "sello": True}}, sello={"cada_min": 5})
        self.correr()
        termino = threading.Event()

        def ejecutor_aplica():
            otra = estado.abrir(cfg["estado_dir"])
            try:
                n = estado.abrir_intento(otra, "x", "principal", {"pares": [["pila", "db"]]}, AHORA + 61)
                m = estado.intencion(otra, "x", "principal", "aplicar", {"servicio": "db", "proyecto": "pila"}, AHORA + 61)
                self.s.servicios["db"] = f"postgres:16.16@{H2}"
                estado.resultado(otra, m, "hecho", "", AHORA + 62)
                sello.resellar(cfg, otra, "principal", PG, {("pila", "db"): frozenset({id_de(H2)})}, AHORA + 62)
                estado.cerrar_intento(otra, n, "hecho", AHORA + 62)
            finally:
                otra.close()
                termino.set()
        original, vistas = estado.movimiento, []

        def movimiento(db, servidor):
            valor = original(db, servidor)
            vistas.append(valor)
            if len(vistas) == 2:                       # la validación, con la foto ya tomada
                threading.Thread(target=ejecutor_aplica, daemon=True).start()
                termino.wait(1)                        # sin la operación atómica, el ejecutor termina acá
            return valor
        with mock.patch.object(estado, "movimiento", movimiento):
            chequeos.chequear(cfg, AHORA + 60, tomar=self.s.tomar)
        self.assertTrue(termino.wait(30))
        self.assertEqual((self.incidentes(), self.sellado()), ({}, id_de(H2)))
        chequeos.chequear(cfg, AHORA + 400, tomar=self.s.tomar)           # la mirada siguiente, tampoco
        self.assertEqual(self.incidentes(), {})

    def test_8_sellar_no_acepta_el_pase_si_empieza_un_intento_mientras_mide(self):
        self.correr()
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.correr(AHORA + 60)
        original = self.s.tomar

        def tomar(servidor, ahora, vigencia):
            t = original(servidor, ahora, vigencia)
            estado.abrir_intento(self.db(), "x", "principal", {"pares": [["pila", "db"]]}, ahora)
            return t
        hecho, texto = sello.sellar(self.cfg, "principal", "db", AHORA + 90, tomar)
        self.assertFalse(hecho, texto)
        self.assertEqual((self.incidentes(), self.sellado()), ({DERIVA: "deriva"}, id_de(H)))


class RevisionDev2b(Sello):
    """Un caso por cada hallazgo de la revisión de las correcciones de 0.6.0-dev.2 que toca el sello, con su número."""

    def setUp(self):
        super().setUp()
        # Dos servicios con la misma imagen: el intento de la candidata abarca los dos.
        self.s = Maquina({"db": f"postgres:16.15@{H}", "db2": f"postgres:16.15@{H}"})
        self.correr()

    def con_un_intento_anterior(self, desfase):
        """Justo antes de abrir el intento de esta pasada, deja uno anterior de la misma candidata, ya cerrado, que tocó
        solo db2 (y falló ahí, con su copia), a la hora del nuevo más `desfase`: 0 es el mismo segundo; uno positivo,
        un reloj que después retrocedió."""
        original = estado.abrir_intento

        def abrir_intento(db, cid, servidor, datos_, ahora):
            if not self.anterior:
                t = ahora + desfase
                n = original(db, cid, servidor, dict(datos_), t)
                m = estado.intencion(db, cid, servidor, "aplicar", {"servicio": "db2", "proyecto": "pila", "de": "x",
                                                                     "a": "y", "marca": "del-anterior"}, t)
                estado.resultado(db, m, "fallo", "no verificó", t)
                estado.cerrar_intento(db, n, "no aplicado", t)
                self.anterior.append(n)
            return original(db, cid, servidor, datos_, ahora)
        self.anterior = []
        return mock.patch.object(estado, "abrir_intento", abrir_intento)

    # 5
    def test_5_al_escalar_se_suspende_solo_lo_que_toco_este_intento_aunque_la_hora_coincida(self):
        for desfase in (0, 3600):
            with self.subTest(desfase=desfase):
                self.setUp()
                # Falla db y también su vuelta atrás: este intento nunca llega a db2. El anterior sí la tocó.
                self.s.falla_verificar = {"db"}
                self.s.falla_volver = {"db"}
                with self.con_un_intento_anterior(desfase):
                    self.assertEqual(self.aplicar(presente=True)["pasos"][0]["resultado"],
                                     "falló y la vuelta atrás también")
                self.assertTrue(self.anterior)
                roto = next(i for i in self.incidentes() if i.startswith("roto-"))
                sellos = estado.sellos(self.db(), "principal")
                self.assertEqual((sellos[DB]["suspendido"], sellos["pila/db2"]["suspendido"]), (roto, None))
                # Un cambio ajeno en db2 sigue siendo una deriva.
                self.s.servicios["db2"] = f"postgres:16.16@{H3}"
                self.correr(self.ahora + 60)
                self.assertEqual(set(self.incidentes()), {roto, "deriva-principal-pila/db2"})

    def test_5_tras_un_corte_el_intento_se_decide_solo_por_sus_pasos_aunque_la_hora_coincida(self):
        for desfase in (0, 3600):
            with self.subTest(desfase=desfase):
                self.setUp()
                # Un corte antes de aplicar en db: lo de antes sigue corriendo y verifica. La falla y la copia del
                # anterior no son de este intento: la candidata vuelve a quedar a la vista, sin «falló y se volvió atrás».
                self.s.corte = ("antes", "db")
                with self.con_un_intento_anterior(desfase), self.assertRaises(Exception):
                    self.aplicar(presente=True)
                self.s.corte = None
                db = self.db()
                self.assertEqual(ejecutor.recuperar(self.cfg, db, self.s.tomar, self.reloj, self.s.correr), set())
                c = self.candidata()
                self.assertEqual((c["estado"], c["motivo"]), ("detectada", ""))
                self.assertEqual([i["resultado"] for i in db.execute("SELECT resultado FROM intentos ORDER BY n")],
                                 ["no aplicado", "no aplicado"])

    def test_5_cada_entrada_del_diario_lleva_su_intento_y_un_estado_viejo_se_completa(self):
        self.s.falla_verificar = {"db"}
        with self.con_un_intento_anterior(0):
            self.aplicar(presente=True)
        db = self.db()
        actual = db.execute("SELECT MAX(n) FROM intentos").fetchone()[0]
        self.assertEqual([(e["paso"], e["datos"]["servicio"], e["intento"]) for e in estado.diario(db)],
                         [("aplicar", "db2", self.anterior[0]), ("aplicar", "db", actual), ("volver", "db", actual)])
        # Un estado de una versión anterior, sin el número: se completa una vez por la hora, como lo leía esa versión.
        db.execute("UPDATE intentos SET abierto = abierto - 10 WHERE n = ?", (self.anterior[0],))
        db.execute("UPDATE diario SET abierta = abierta - 10 WHERE intento = ?", (self.anterior[0],))
        db.execute("ALTER TABLE diario DROP COLUMN intento")
        db.commit()
        db.close()
        db = self.db()
        self.assertEqual([e["intento"] for e in estado.diario(db)], [self.anterior[0], actual, actual])


class Configuracion(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_las_claves_del_sello(self):
        cfg = config.validar(datos.config(self.tmp.name))
        self.assertEqual(cfg["sello"], {"cada_min": None})
        self.assertFalse(cfg["repos"])
        for mal in ({"sello": {"cada_min": 0}}, {"sello": {"cada_min": 5, "otro": 1}}, {"sello": 5},
                    {"componentes": {PG: {"sello": "sí"}}}, {"por_defecto": {"sello": 1}},
                    {"repos": [{"nombre": "a", "servidor": "principal", "local": ["x"], "remoto": "https://a.test/a",
                                "rama": "main", "sellado": "sí"}]}):
            with self.assertRaises(config.ConfigError, msg=mal):
                config.validar(datos.config(self.tmp.name, **mal))

    def test_un_estado_viejo_suma_la_tabla_del_sello_sin_perder_nada(self):
        os.makedirs(os.path.join(self.tmp.name, "estado"), exist_ok=True)
        viejo = sqlite3.connect(os.path.join(self.tmp.name, "estado", "vigia.sqlite3"))
        viejo.executescript(estado._ESQUEMA.split("CREATE TABLE IF NOT EXISTS sellos")[0])
        viejo.execute("INSERT INTO marcas (clave, desde) VALUES ('vieja', 1)")
        viejo.commit()
        viejo.close()
        db = estado.abrir(os.path.join(self.tmp.name, "estado"))
        self.addCleanup(db.close)
        self.assertEqual(estado.marcas_con(db, "vieja"), {"": 1})
        estado.sellar(db, "principal", DB, "x", PG, AHORA)
        self.assertEqual(estado.sellos(db, "principal")[DB]["huella"], "x")


if __name__ == "__main__":
    unittest.main()
