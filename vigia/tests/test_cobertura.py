"""Lo que suma 0.6.0: plazos que el vigía pueda cumplir, más arreglos al alcance, hojas con escáner, vigilancia
continua y lo que corre fuera de los contenedores. Un caso por regla, que falla sin el cambio."""
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

from vigia import analisis, config, corrida, escaner, estado, fuentes
from vigia.ejecutor import _diaria as ejecutor_diaria

import datos
from datos import AHORA, H, H2, H3, H4, Red, tag
from test_ejecutor import ACCIONES, BOT, CON_PROPIAS, Corte, ServidorPropio
from test_unico import DIA, KEV, PG, REINICIO, RECIENTE, VIEJA, Maquina, Unico

ALTA = "CVE-2099-0002"
REF16 = f"{PG}:16.16@{H2}"                   # la propuesta 16.16, fijada por huella
APP = "docker.io/ejemplo/app"


def informe(*fallas):
    """La salida de un escáner de mentira con esas fallas: (identificador, severidad)."""
    return {"Results": [{"Vulnerabilities": [{"VulnerabilityID": i, "Severity": s, "FixedVersion": "9"}
                                             for i, s in fallas]}]}


class Escaner:
    """Un escáner de mentira. Lo que corre (un ID de imagen) tiene `corre`; cada propuesta (por su referencia con
    huella), lo suyo; una propuesta que no está en el mapa no da resultado."""

    def __init__(self, corre, propuestas=None):
        self.corre, self.propuestas, self.llamadas = corre, dict(propuestas or {}), []

    def __call__(self, comando, ids, cves, tope):
        self.llamadas.append((list(comando or []), list(ids), tope))
        salida = {}
        for i in ids:
            r = self.corre if i.startswith("sha256:") else self.propuestas.get(i)
            salida[i] = escaner.resumir(r, cves) if r is not None else {"estado": "desconocido", "motivo": "sin resultado"}
        return salida

    def escaneada(self, referencia):
        return sum(ids.count(referencia) for _, ids, _ in self.llamadas)


class Herencia(Unico):
    def test_una_pieza_actualizada_no_hereda_el_atraso_de_antes(self):
        """A.1: la candidata nueva solo hereda la fecha de una abierta que parte de la misma versión."""
        datos.kev(self.red)
        corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.16")["detectada"], AHORA)
        # Alguien la actualizó a la 16.16 y salió la 16.17: el atraso anterior terminó.
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        corrida.correr(self.cfg, AHORA + 5 * DIA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA + 5 * DIA)

    def test_la_misma_version_atrasada_sigue_heredando(self):
        datos.kev(self.red)
        corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red)
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        corrida.correr(self.cfg, AHORA + 5 * DIA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA)


class Cobertura(Unico):
    """Corre 16.15 con escáner; la 16.16 se publicó el 14/01 (todavía no maduró como ordinaria: 21/01)."""

    def setUp(self):
        super().setUp()
        self.red.hub("library/postgres", [tag("16.16", RECIENTE, H2), tag("16.15", VIEJA, H)])
        self.cfg = self.config(escaner={"comando": ["e"]})

    def correr(self, escanear, ahora=AHORA, cfg=None):
        datos.kev(self.red)
        return corrida.correr(cfg or self.cfg, ahora, tomar=self.s.tomar, pedir=self.red, escanear=escanear)

    def pieza(self, r, nombre=PG):
        return next(p for s in r["servidores"] for p in s["piezas"] if p["pieza"] == nombre)


class ClasePorArreglo(Cobertura):
    """A.2: la clase sale de lo que arregla la candidata, no de lo que tiene lo que corre."""

    def test_la_propuesta_sin_esa_falla_alta_toma_la_clase_alta_y_madura_por_ella(self):
        c = self.pieza(self.correr(Escaner(informe((ALTA, "HIGH")), {REF16: informe()})))["candidata"]
        self.assertEqual((c["plazo"]["clase"], c["arreglo"]), ("alta_interna", [ALTA]))
        self.assertEqual((c["madura"], c["compuerta_version"]), ("2027-01-17T00:00:00Z", "espera: madura el 2027-01-17"))

    def test_la_propuesta_con_las_mismas_fallas_es_ordinaria(self):
        c = self.pieza(self.correr(Escaner(informe((ALTA, "HIGH")), {REF16: informe((ALTA, "HIGH"))})))["candidata"]
        self.assertEqual((c["plazo"]["clase"], c["plazo"]["vence"], c["arreglo"]),
                         ("ordinario", "2027-02-14T08:00:00Z", []))

    def test_la_propuesta_desconocida_toma_la_clase_de_lo_que_corre_sin_apurar_nada(self):
        c = self.pieza(self.correr(Escaner(informe((ALTA, "HIGH")))))["candidata"]
        self.assertEqual((c["plazo"]["clase"], c["arreglo"]), ("alta_interna", None))
        self.assertEqual((c["madura"], c.get("anticipada")), ("2027-01-21T00:00:00Z", None))

    def test_sin_fallas_altas_en_lo_que_corre_no_se_escanea_la_propuesta(self):
        e = Escaner(informe(("CVE-2099-0300", "LOW")), {REF16: informe()})
        c = self.pieza(self.correr(e))["candidata"]
        self.assertEqual((c["plazo"]["clase"], e.escaneada(REF16)), ("ordinario", 0))


class KevPorArreglo(Cobertura):
    """A.2: `kev_expuesto` solo si la propuesta deja de tener un KEV con arreglo de lo que corre."""

    def setUp(self):
        super().setUp()
        self.red.respuestas[fuentes.KEV] = (200, {}, json.dumps({"vulnerabilities": [{"cveID": KEV}]}).encode())
        self.cfg = self.config(componentes={PG: {"nivel": "patch", "playbook": "imagen", "expuesto": True}},
                               escaner={"comando": ["e"]})
        self.corre = informe((KEV, "CRITICAL"), (ALTA, "HIGH"))

    def test_si_deja_de_tener_el_kev_es_urgente_y_no_espera(self):
        c = self.pieza(self.correr(Escaner(self.corre, {REF16: informe((ALTA, "HIGH"))})))["candidata"]
        self.assertEqual((c["plazo"]["clase"], c["urgencia"], c["compuerta_version"], c["anticipada"]),
                         ("kev_expuesto", [KEV], "pasaría", True))

    def test_si_sigue_con_el_kev_no_es_urgente_y_se_avisa_que_no_hay_imagen_que_lo_arregle(self):
        e = Escaner(self.corre, {REF16: informe((KEV, "CRITICAL"))})
        c = self.pieza(self.correr(e))["candidata"]
        self.assertEqual((c["plazo"]["clase"], c.get("urgencia")), ("alta_expuesta", None))
        self.correr(e, AHORA + 25 * 3600)
        self.assertIn("falla explotada sin imagen nueva", self.incidentes().values())


class EscaneoDeLaPropuesta(Cobertura):
    """A.2: el escaneo de una huella vale un día, se guarda en el estado y entra en el tope del escáner."""

    def test_un_escaneo_de_una_huella_vale_un_dia(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        for horas in (0, 23, 25):
            self.correr(e, AHORA + horas * 3600)
        self.assertEqual(e.escaneada(REF16), 2)

    def test_un_estado_viejo_suma_la_tabla_sin_perder_nada(self):
        os.makedirs(self.cfg["estado_dir"], exist_ok=True)
        viejo = sqlite3.connect(os.path.join(self.cfg["estado_dir"], "vigia.sqlite3"))
        viejo.executescript(estado._ESQUEMA.split("CREATE TABLE IF NOT EXISTS escaneos")[0])
        viejo.execute("INSERT INTO marcas (clave, desde) VALUES ('vieja', 1)")
        viejo.commit()
        viejo.close()
        db = self.db()
        self.assertEqual(estado.marcas_con(db, "vieja"), {"": 1})
        estado.guardar_escaneo(db, H2, {"estado": "ok", "ids": []}, AHORA)
        self.assertEqual(estado.escaneo(db, H2, AHORA + 60), {"estado": "ok", "ids": []})
        self.assertIsNone(estado.escaneo(db, H2, AHORA + DIA))

    def reloj(self, *tiempos):
        tiempos = list(tiempos)
        return lambda: tiempos.pop(0) if len(tiempos) > 1 else tiempos[0]

    def test_la_propuesta_entra_en_lo_que_queda_del_tope(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        with mock.patch.object(corrida, "_reloj", self.reloj(0, 2600)):     # lo que corre se llevó 2600 de 2700 s
            self.correr(e)
        self.assertEqual([t for _, _, t in e.llamadas], [2700, 100])

    def test_sin_tiempo_la_propuesta_queda_desconocida(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        with mock.patch.object(corrida, "_reloj", self.reloj(0, 2700)):
            c = self.pieza(self.correr(e))["candidata"]
        self.assertEqual((len(e.llamadas), c["arreglo"], c["plazo"]["clase"]), (1, None, "alta_interna"))


class Clases(unittest.TestCase):
    """A.3: cada clase con su plazo, su maduración y su ventana; las claves viejas siguen valiendo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def validar(self, **cambios):
        return config.validar(datos.config(self.tmp.name, **cambios))

    def test_de_fabrica(self):
        self.assertEqual({k: (c["plazo_h"], c["maduracion_h"], c["ventana"]) for k, c in self.validar()["clases"].items()},
                         {"kev_expuesto": (24, 0, "diaria"), "alta_expuesta": (72, 24, "diaria"),
                          "alta_interna": (168, 72, "diaria"), "ordinario": (720, 168, "ordinaria")})

    def test_las_claves_viejas_siguen_valiendo(self):
        cfg = self.validar(plazos_h={"alta_interna": 96}, maduracion_dias=3)
        self.assertEqual((cfg["clases"]["alta_interna"]["plazo_h"], cfg["clases"]["ordinario"]["maduracion_h"]), (96, 72))
        cfg = self.validar(plazos_h={"alta_interna": 96}, clases={"alta_interna": {"plazo_h": 96, "maduracion_h": 48}})
        self.assertEqual(cfg["clases"]["alta_interna"]["maduracion_h"], 48)

    def test_si_una_clave_vieja_y_clases_dicen_distinto_no_carga(self):
        for cambios in ({"plazos_h": {"alta_interna": 96}, "clases": {"alta_interna": {"plazo_h": 100}}},
                        {"maduracion_dias": 3, "clases": {"ordinario": {"maduracion_h": 100}}},
                        {"clases": {"otra": {"plazo_h": 1}}}, {"clases": {"ordinario": {"ventana": "semanal"}}},
                        {"clases": {"ordinario": {"plazo_h": 0}}}, {"clases": {"ordinario": {"sorpresa": 1}}},
                        {"clases": {"alta_interna": {"maduracion_h": -1}}}):
            with self.assertRaises(config.ConfigError, msg=cambios):
                self.validar(**cambios)

    def test_una_clase_diaria_sin_ventana_diaria_cae_en_la_ordinaria(self):
        ventana = {"dias": [1], "desde": "02:00", "hasta": "05:00"}
        self.assertEqual(config.ventana_de(self.validar(ventana=ventana), "alta_interna"), ventana)
        cfg = self.validar(ventana=ventana, ventana_urgente={"desde": "03:00", "hasta": "04:00"})
        self.assertEqual((config.ventana_de(cfg, "alta_interna")["desde"], config.ventana_de(cfg, "ordinario")),
                         ("03:00", ventana))

    def test_las_fechas_de_cada_clase(self):
        """Publicada el 14/01 a las 00:00 y detectada el 15/01 a las 08:00: cuándo madura, si pasaría, cuándo vence y
        en qué ventana entra."""
        cfg = self.validar()
        esperado = {
            "kev_expuesto": ("2027-01-14T00:00:00Z", "pasaría", "2027-01-16T08:00:00Z", "diaria"),
            "alta_expuesta": ("2027-01-15T00:00:00Z", "pasaría", "2027-01-18T08:00:00Z", "diaria"),
            "alta_interna": ("2027-01-17T00:00:00Z", "espera: madura el 2027-01-17", "2027-01-22T08:00:00Z", "diaria"),
            "ordinario": ("2027-01-21T00:00:00Z", "espera: madura el 2027-01-21", "2027-02-14T08:00:00Z", "ordinaria")}
        for clase, fechas in esperado.items():
            c = {"publicada": RECIENTE, "compuerta_version": "espera: madura el 2027-01-21", "expuesto": True}
            analisis.madurar(cfg, c, clase, AHORA)
            self.assertEqual((c["madura"], c["compuerta_version"], analisis.plazo(cfg, c, None, AHORA, clase)["vence"],
                              cfg["clases"][clase]["ventana"]), fechas, clase)

    def test_sin_fecha_de_publicacion_solo_pasa_la_de_maduracion_cero(self):
        cfg = self.validar()
        for clase, compuerta in (("kev_expuesto", "pasaría"), ("alta_expuesta", "espera: sin fecha de publicación")):
            c = {"publicada": None, "compuerta_version": "espera: sin fecha de publicación"}
            analisis.madurar(cfg, c, clase, AHORA)
            self.assertEqual(c["compuerta_version"], compuerta)


class VentanaDiaria(Cobertura):
    """A.3: en la ventana diaria entra solo lo de una clase diaria que ya pasaría, con el arreglo comprobado de nuevo."""

    def setUp(self):
        super().setUp()
        self.cfg = self.config(escaner={"comando": ["e"]}, ventana_urgente={"desde": "07:00", "hasta": "09:00"})
        estado.estrenar(self.db(), "imagen", "antes", AHORA)
        self.ahora = AHORA + 2 * DIA        # domingo 08:00: la 16.16 maduró como alta interna (72 h), no como ordinaria

    def test_una_alta_arreglada_entra_en_la_diaria_comprobada_y_deja_noticia(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        acta = self.aplicar(escanear=e)
        (paso,) = acta["pasos"]
        self.assertEqual((acta["ventana"], paso["resultado"]), ("urgencia", "aplicada"))
        self.assertIn(("arreglo comprobado", True), [(n, ok) for n, ok, _ in paso["compuertas"]])
        self.assertEqual(e.escaneada(REF16), 2)                     # en la corrida y otra vez antes de aplicar
        (aviso,) = [a for a in acta["avisos"] if "urgencia" in a]
        with open(aviso, encoding="utf-8") as f:
            self.assertIn(ALTA, f.read())

    def test_si_al_volver_a_mirarla_tiene_la_falla_no_aplica(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        self.correr(e, self.ahora - 3600)                           # la corrida de la noche la vio arreglada
        e.propuestas[REF16] = informe((ALTA, "HIGH"))
        (paso,) = self.aplicar(escanear=e)["pasos"]
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["arreglo comprobado"])
        self.assertEqual(self.s.servicios["db"], f"postgres:16.15@{H}")

    def test_una_ordinaria_no_entra_en_la_diaria(self):
        acta = self.aplicar(escanear=Escaner(informe((ALTA, "HIGH")), {REF16: informe((ALTA, "HIGH"))}))
        self.assertEqual((acta["motivo"], acta["pasos"]), ("ventana de urgencia: no hay nada urgente", []))

    def test_antes_de_madurar_por_su_clase_no_entra(self):
        self.ahora = AHORA + DIA                                     # sábado 08:00: madura el domingo a las 00:00
        acta = self.aplicar(escanear=Escaner(informe((ALTA, "HIGH")), {REF16: informe()}))
        self.assertEqual(acta["motivo"], "ventana de urgencia: no hay nada urgente")

    def test_el_reinicio_pedido_entra_en_la_diaria_sin_maduracion(self):
        cfg = self.config(componentes={"sistema": {"nivel": "patch", "playbook": "reinicio"}},
                          playbooks=["imagen", "reinicio"], acciones={"principal": REINICIO},
                          ventana_urgente={"desde": "07:00", "hasta": "09:00"})
        estado.estrenar(self.db(), "reinicio", "antes", AHORA)
        self.s.pide_reinicio = True
        acta = self.aplicar(cfg=cfg)
        (paso,) = acta["pasos"]
        self.assertEqual((acta["ventana"], paso["pieza"], paso["resultado"]), ("urgencia", "sistema", "aplicada"))


class ClaseSistema(Cobertura):
    """0.6.0-dev.3: la clase opcional `sistema` lleva el reinicio pedido a la ventana que la instancia elija, sin mover
    las imágenes."""

    URGENTE = {"desde": "07:00", "hasta": "09:00"}

    def setUp(self):
        super().setUp()
        estado.estrenar(self.db(), "reinicio", "antes", AHORA)
        self.s.pide_reinicio = True
        self.ahora = AHORA + 2 * DIA                                 # domingo 08:00

    def cfg_sistema(self, **clase):
        extra = {"clases": {"sistema": clase}} if clase else {}
        return self.config(componentes={PG: {"nivel": "patch", "playbook": "imagen"},
                                        "sistema": {"nivel": "patch", "playbook": "reinicio"}},
                           playbooks=["imagen", "reinicio"], acciones={"principal": REINICIO},
                           ventana_urgente=self.URGENTE, escaner={"comando": ["e"]}, **extra)

    def cargar(self, **clase):
        """La configuración cruda de esa clase, pasada por la validación."""
        return config.validar(datos.config(
            self.tmp.name, componentes={"sistema": {"nivel": "patch", "playbook": "reinicio"}},
            playbooks=["reinicio"], acciones={"principal": REINICIO}, ventana_urgente=self.URGENTE,
            **({"clases": {"sistema": clase}} if clase else {})))

    def plazo(self, cfg):
        c = self.pieza(self.correr(lambda *a: {}, cfg=cfg), "sistema")["candidata"]
        return c["plazo"]

    def test_con_la_clase_ordinaria_el_reinicio_no_entra_en_la_diaria(self):
        cfg = self.cfg_sistema(plazo_h=240, ventana="ordinaria")
        acta = self.aplicar(cfg=cfg)
        self.assertEqual((acta["motivo"], acta["pasos"]), ("ventana de urgencia: no hay nada urgente", []))
        self.assertTrue(self.s.pide_reinicio)

    def test_con_la_clase_ordinaria_el_reinicio_entra_en_la_ordinaria(self):
        self.ahora = AHORA                                           # viernes 08:00: la ventana ordinaria
        acta = self.aplicar(cfg=self.cfg_sistema(plazo_h=240, ventana="ordinaria"))
        self.assertNotEqual(acta["ventana"], "urgencia")
        self.assertEqual([(p["resultado"]) for p in acta["pasos"] if p["pieza"] == "sistema"], ["aplicada"])

    def test_con_la_clase_diaria_el_reinicio_entra_en_la_diaria(self):
        acta = self.aplicar(cfg=self.cfg_sistema(plazo_h=96, ventana="diaria"))
        (paso,) = acta["pasos"]
        self.assertEqual((acta["ventana"], paso["pieza"], paso["resultado"]), ("urgencia", "sistema", "aplicada"))

    def test_la_candidata_toma_el_plazo_y_la_clase_declarados(self):
        self.assertEqual(self.plazo(self.cfg_sistema(plazo_h=240, ventana="ordinaria")),
                         {"clase": "sistema", "vence": "2027-01-25T08:00:00Z"})

    def test_sin_la_clase_todo_queda_como_en_dev_2(self):
        cfg = self.cfg_sistema()
        self.assertNotIn("sistema", cfg["clases"])
        self.assertEqual(self.plazo(cfg)["clase"], "alta_interna")
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual((paso["pieza"], paso["resultado"]), ("sistema", "aplicada"))

    def test_una_imagen_alta_interna_sigue_entrando_en_la_diaria(self):
        cfg = self.cfg_sistema(plazo_h=240, ventana="ordinaria")
        estado.estrenar(self.db(), "imagen", "antes", AHORA)
        self.s.pide_reinicio = False
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        acta = self.aplicar(cfg=cfg, escanear=e)
        (paso,) = acta["pasos"]
        self.assertEqual((acta["ventana"], paso["pieza"], paso["resultado"]), ("urgencia", PG, "aplicada"))

    def test_ninguna_otra_pieza_toma_la_clase_sistema(self):
        cfg = self.cargar(plazo_h=240, ventana="diaria")              # diaria: sin la guarda, la imagen entraría
        imagen = {"pieza": PG, "expuesto": False}
        self.assertEqual(analisis.plazo(cfg, imagen, {"altas": 1}, AHORA, "sistema")["clase"], "alta_interna")
        imagen["plazo"] = {"clase": "sistema"}
        imagen["compuerta_version"] = "pasaría"
        self.assertFalse(ejecutor_diaria(cfg, imagen))

    def test_al_declarar_la_clase_se_cierra_el_vencido_que_ya_no_corresponde(self):
        sin = self.cfg_sistema()                                     # alta_interna: 168 h
        self.correr(lambda *a: {}, ahora=AHORA, cfg=sin)
        cid = self.pieza(self.correr(lambda *a: {}, ahora=AHORA + 8 * DIA, cfg=sin), "sistema")["candidata"]["id"]
        self.assertIn(f"plazo-{cid}", self.incidentes())
        self.correr(lambda *a: {}, ahora=AHORA + 9 * DIA, cfg=self.cfg_sistema(plazo_h=240, ventana="ordinaria"))
        self.assertNotIn(f"plazo-{cid}", self.incidentes())          # vence a los 10 días: todavía no

    def test_una_clase_mal_formada_no_carga(self):
        for clase in ({"ventana": "ordinaria"}, {"plazo_h": 240}, {"plazo_h": 0, "ventana": "ordinaria"},
                      {"plazo_h": 240, "ventana": "semanal"}, {"plazo_h": 240, "ventana": "diaria", "maduracion_h": 24},
                      {"plazo_h": 240, "ventana": "diaria", "sorpresa": 1}):
            with self.assertRaises(config.ConfigError, msg=clase):
                self.cargar(**clase)
        cfg = self.cargar(plazo_h=240, ventana="ordinaria", maduracion_h=0)
        self.assertEqual(cfg["clases"]["sistema"], {"plazo_h": 240, "maduracion_h": 0, "ventana": "ordinaria"})

    def test_una_clase_incumplible_se_mide_como_las_demas(self):
        cfg = self.cargar(plazo_h=100, ventana="ordinaria")
        cfg["ventana"] = {"dias": [1], "desde": "02:00", "hasta": "05:00"}
        self.assertEqual([f for f in config.incumplibles(cfg) if f[0] == "sistema"], [("sistema", 168, 100)])
        cfg = self.cargar(plazo_h=100, ventana="diaria")
        self.assertEqual([f for f in config.incumplibles(cfg) if f[0] == "sistema"], [])


class Incumplibles(Cobertura):
    """A.4: una configuración que no puede cumplir sus plazos lo avisa, y carga igual."""

    def test_sin_ventana_diaria_los_plazos_cortos_no_se_pueden_cumplir(self):
        self.cfg = self.config(ventana_urgente=None)                 # solo la ordinaria, una vez por semana
        self.correr(lambda *a: {})
        (i,) = [x for x in estado.incidentes(self.db()) if x["id"] == "plazos-incumplibles"]
        for falla in ("kev_expuesto pide 168 h", "alta_expuesta pide 192 h", "alta_interna pide 240 h"):
            self.assertIn(falla, i["texto"])
        self.assertNotIn("ordinario pide", i["texto"])
        self.cfg = self.config()                                     # con la ventana diaria
        self.correr(lambda *a: {}, AHORA + 60)
        self.assertNotIn("plazos-incumplibles", self.incidentes())

    def test_el_periodo_es_la_mayor_distancia_entre_dos_dias_de_la_ventana(self):
        for dias, horas in (([1], 168), ([0, 3], 96), ([1, 4], 96), (list(range(7)), 24), ([0, 5], 120)):
            self.assertEqual(config.periodo_h({"dias": dias}), horas, dias)


class Rearmada(Cobertura):
    """B.1: la misma versión, rearmada sobre su sistema base al día."""
    REARMADA = f"{PG}:16.15@{H4}"

    def setUp(self):
        super().setUp()
        # La 16.15 publicada apunta hoy a otra huella que la que corre: el proyecto la rearmó. No hay otra versión.
        self.red.hub("library/postgres", [tag("16.15", RECIENTE, H4)])
        self.corre = informe((ALTA, "HIGH"))

    def test_si_arregla_una_falla_alta_es_la_candidata(self):
        p = self.pieza(self.correr(Escaner(self.corre, {self.REARMADA: informe()})))
        c = p["candidata"]
        self.assertEqual((p["estado"], c["actual"], c["propuesta"], c["salto"], c["referencia"], c["anterior"]),
                         ("atrasada", "16.15", "16.15", "patch", self.REARMADA, f"postgres:16.15@{H}"))
        self.assertEqual((c["nota"], c["plazo"]["clase"], c["madura"]),
                         ("misma versión, rearmada el 2027-01-14", "alta_interna", "2027-01-17T00:00:00Z"))

    def test_sin_prueba_de_arreglo_solo_se_informa(self):
        p = self.pieza(self.correr(Escaner(self.corre, {self.REARMADA: informe((ALTA, "HIGH"))})))
        self.assertEqual((p["estado"], p["candidata"]), ("al día", None))
        self.assertIn("misma versión, rearmada el 2027-01-14: no se propone, no arregla fallas altas de la que corre",
                      p["notas"])

    def test_si_la_otra_candidata_queda_fuera_de_la_politica_la_reemplaza(self):
        self.red.hub("library/postgres", [tag("17.0", VIEJA, H3), tag("16.15", RECIENTE, H4)])
        p = self.pieza(self.correr(Escaner(self.corre, {self.REARMADA: informe()})))
        self.assertEqual((p["candidata"]["propuesta"], p["otras"][0]),
                         ("16.15", {"version": "17.0", "salto": "mayor", "nota": "fuera: salto mayor"}))

    def test_si_hay_otra_candidata_dentro_de_la_politica_no_se_mira(self):
        self.red.hub("library/postgres", [tag("16.16", VIEJA, H2), tag("16.15", RECIENTE, H4)])
        e = Escaner(self.corre, {self.REARMADA: informe(), REF16: informe()})
        p = self.pieza(self.correr(e))
        self.assertEqual((p["candidata"]["propuesta"], e.escaneada(self.REARMADA)), ("16.16", 0))

    def test_el_ejecutor_la_aplica_y_se_cierra_por_su_huella(self):
        self.red.hub("library/postgres", [tag("16.15", VIEJA, H4)])
        acta = self.aplicar(presente=True, escanear=Escaner(self.corre, {self.REARMADA: informe()}))
        self.assertEqual((acta["pasos"][0]["resultado"], self.s.servicios["db"]), ("aplicada", self.REARMADA))
        p = self.pieza(self.correr(Escaner(informe()), self.ahora + 60))
        self.assertEqual((p["estado"], p["candidata"]), ("al día", None))

    def test_el_observador_la_cierra_cuando_corre_la_huella_nueva(self):
        self.correr(Escaner(self.corre, {self.REARMADA: informe()}))
        self.s.servicios["db"] = self.REARMADA                       # otro la aplicó
        self.correr(Escaner(informe()), AHORA + 60)
        fila = self.candidata("16.15")
        self.assertEqual((fila["estado"], fila["motivo"]), ("cerrada", "la pieza corre la versión rearmada"))

    def test_sin_poder_comprobarla_hoy_lo_abierto_queda_como_esta(self):
        self.correr(Escaner(self.corre, {self.REARMADA: informe()}))
        self.correr(Escaner(self.corre), AHORA + 25 * 3600)          # el escaneo guardado venció y hoy no da resultado
        self.assertEqual(self.candidata("16.15")["estado"], "detectada")


class Rama(Cobertura):
    """B.2: una rama de soporte declarada, con su fin de soporte."""

    def setUp(self):
        super().setUp()
        self.s = Maquina({"app": f"ejemplo/app:1.4.2@{H}"})
        self.red.hub("ejemplo/app", [tag("1.5.0", VIEJA, H3), tag("1.4.2", VIEJA, H)])
        self.cfg = self.rama()

    def rama(self, **componente):
        return self.config(componentes={APP: {"nivel": "minor", "playbook": "imagen", "rama": "1.4", **componente}})

    def test_una_version_fuera_de_la_rama_no_es_candidata_ni_abre_plazo(self):
        p = self.pieza(self.correr(lambda *a: {}), APP)
        self.assertEqual((p["estado"], p["candidata"], p["otras"]),
                         ("al día", None, [{"version": "1.5.0", "salto": "minor", "nota": "fuera de la rama"}]))
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM candidatas").fetchone()[0], 0)

    def test_dentro_de_la_rama_propone_lo_suyo(self):
        self.red.hub("ejemplo/app", [tag("1.5.0", VIEJA, H3), tag("1.4.3", VIEJA, H2), tag("1.4.2", VIEJA, H)])
        p = self.pieza(self.correr(lambda *a: {}), APP)
        self.assertEqual((p["candidata"]["propuesta"], p["otras"]),
                         ("1.4.3", [{"version": "1.5.0", "salto": "minor", "nota": "fuera de la rama"}]))

    def test_una_pieza_que_corre_fuera_de_su_rama_no_propone_nada(self):
        self.cfg = self.config(componentes={APP: {"nivel": "minor", "playbook": "imagen"}})
        self.correr(lambda *a: {})
        self.assertEqual(self.candidata("1.5.0")["estado"], "detectada")
        self.cfg = self.rama(rama="1.3")
        p = self.pieza(self.correr(lambda *a: {}, AHORA + 60), APP)
        self.assertEqual((p["estado"], p["candidata"]), ("fuera de rama", None))
        self.assertEqual(self.candidata("1.5.0")["estado"], "descartada")

    def test_cerca_del_fin_de_soporte_pide_decidir_y_se_cierra_al_cambiar_la_fecha(self):
        incidente = f"soporte-principal-{APP}"
        self.cfg = self.rama(soporte_hasta="2027-03-01")             # faltan 45 días: menos que los 90 de fábrica
        self.correr(lambda *a: {})
        self.assertEqual(self.incidentes().get(incidente), "fin de soporte")
        self.cfg = self.rama(soporte_hasta="2028-03-01")
        self.correr(lambda *a: {}, AHORA + 60)
        self.assertNotIn(incidente, self.incidentes())

    def test_el_aviso_empieza_aviso_soporte_dias_antes(self):
        self.cfg = self.config(componentes={APP: {"nivel": "minor", "rama": "1.4", "soporte_hasta": "2027-03-01"}},
                               aviso_soporte_dias=30)
        self.correr(lambda *a: {})
        self.assertEqual(self.incidentes(), {})

    def test_se_cierra_cuando_la_pieza_deja_de_correr(self):
        self.cfg = self.rama(soporte_hasta="2027-03-01")
        self.correr(lambda *a: {})
        self.s = Maquina({"db": f"postgres:16.15@{H}"})
        self.correr(lambda *a: {}, AHORA + 60)
        self.assertEqual(self.incidentes(), {})

    def test_rama_y_soporte_fuera_de_forma_no_cargan(self):
        for componente in ({"rama": "uno"}, {"rama": 1.4}, {"soporte_hasta": "2027-03-01"},
                           {"rama": "1.4", "soporte_hasta": "01/03/2027"}, {"rama": "1.4", "soporte_hasta": "2027-02-30"}):
            with self.assertRaises(config.ConfigError, msg=componente):
                self.config(componentes={APP: componente})
        with self.assertRaises(config.ConfigError):
            self.config(por_defecto={"rama": "1"})


class Hoja(Cobertura):
    """C: una hoja remota con su propio escáner tiene vulnerabilidades, clases, urgencia y el arreglo comprobado."""
    PROPIO = ["leer", "hoja", "escanear"]

    def hoja(self, **servidor):
        return self.config(servidores=[dict(nombre="hoja", lector=["leer", "hoja"], **servidor)],
                           acciones={"hoja": ACCIONES}, escaner={"comando": ["e"]},
                           ventana_urgente={"desde": "07:00", "hasta": "09:00"})

    def test_con_su_escaner_tiene_vulnerabilidades_y_clase(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        p = self.pieza(self.correr(e, cfg=self.hoja(escaner=self.PROPIO)))
        self.assertEqual((p["vulnerabilidades"]["estado"], p["candidata"]["plazo"]["clase"]), ("ok", "alta_interna"))
        self.assertEqual({tuple(c) for c, _, _ in e.llamadas}, {tuple(self.PROPIO)})

    def test_sin_su_escaner_queda_como_hoy(self):
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        p = self.pieza(self.correr(e, cfg=self.hoja()))
        self.assertEqual((p["vulnerabilidades"]["motivo"], e.llamadas), ("el escáner corre en el propio servidor", []))

    def test_el_arreglo_comprobado_usa_el_escaner_de_la_hoja(self):
        estado.estrenar(self.db(), "imagen", "antes", AHORA)
        self.ahora = AHORA + 2 * DIA
        e = Escaner(informe((ALTA, "HIGH")), {REF16: informe()})
        acta = self.aplicar(cfg=self.hoja(escaner=self.PROPIO), escanear=e)
        self.assertEqual((acta["servidor"], acta["pasos"][0]["resultado"]), ("hoja", "aplicada"))
        self.assertEqual(e.llamadas[-1][:2], (self.PROPIO, [REF16]))

    def test_su_escaner_es_un_comando_en_lista(self):
        with self.assertRaises(config.ConfigError):
            self.hoja(escaner="leer hoja escanear")


class Revision060(Unico):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.1, con su número."""

    def propia(self, rama):
        """Corre `propio/bot:0.6.30`, armada sobre una base que hoy tiene otra huella: se la puede rehacer."""
        self.red = Red().hub("library/python", [tag("3.13-slim", VIEJA, H2)])
        return self.config(componentes={BOT: {"base": "python:3.13-slim", "nivel": "patch", "playbook": "propia",
                                              "rama": rama}},
                           acciones={"principal": CON_PROPIAS}, playbooks=["propia"])

    def pieza_propia(self, cfg, tomar):
        r = corrida.correr(cfg, self.ahora, tomar=tomar, pedir=datos.kev(self.red), escanear=lambda *a: {})
        return next(p for p in r["servidores"][0]["piezas"] if p["pieza"] == BOT)

    # 1
    def test_1_una_propia_fuera_de_su_rama_no_se_rehace(self):
        s = ServidorPropio({"bot": H})
        acta = self.aplicar(presente=True, cfg=self.propia("0.5"), s=s)
        self.assertEqual((acta["pasos"], s.llamadas, s.servicios["bot"]), ([], [], H))
        p = self.pieza_propia(self.propia("0.5"), s.tomar)
        self.assertEqual((p["estado"], p["candidata"]), ("fuera de rama", None))
        self.assertIn("corre 0.6.30, fuera de su rama declarada (0.5): no se propone nada", p["notas"])
        # Su rótulo de versión cuenta igual que la etiqueta: uno fuera de la rama alcanza para no rehacerla.
        s.versiones["bot"] = "0.7.0"
        self.assertEqual(self.pieza_propia(self.propia("0.6"), s.tomar)["estado"], "fuera de rama")

    def test_1_una_propia_sin_version_conocida_con_rama_no_se_rehace(self):
        s = ServidorPropio({"bot": H})

        def tomar(servidor, ahora, vigencia):
            t = s.tomar(servidor, ahora, vigencia)
            for c in t["foto"]["contenedores"]:
                c["imagen_ref"] = "propio/bot:latest"
            for imagen in t["foto"]["imagenes"].values():
                imagen["etiquetas"].pop("org.opencontainers.image.version")
            return t
        p = self.pieza_propia(self.propia("0.6"), tomar)
        self.assertEqual((p["estado"], p["candidata"]), ("desconocido", None))

    def test_1_dentro_de_su_rama_la_propia_se_rehace_como_siempre(self):
        s = ServidorPropio({"bot": H})
        acta = self.aplicar(presente=True, cfg=self.propia("0.6"), s=s)
        self.assertEqual((acta["pasos"][0]["resultado"], s.servicios["bot"]), ("aplicada", H2))

    # 2
    SOPORTE = f"soporte-principal-{APP}"

    def reabrir_mientras_sale(self, cfg, textos, ahora):
        """Un comando de aviso de mentira: anota lo que salió y, durante el primer envío, otro proceso (la corrida, con su
        propia conexión) cierra el incidente y lo vuelve a abrir con otro texto."""
        enviados = []

        def avisar(argv, tope):
            with open(argv[-1], encoding="utf-8") as f:
                enviados.append((os.path.basename(argv[-1]), f.read()))
            if len(enviados) == 1:
                otra = estado.abrir(cfg["estado_dir"])
                try:
                    estado.cerrar_incidente(otra, self.SOPORTE, ahora)
                    estado.incidente(otra, self.SOPORTE, "fin de soporte", textos.pop(0), ahora)
                finally:
                    otra.close()
            return 0
        return avisar, enviados

    def test_2_una_reapertura_durante_otro_aviso_conserva_su_aviso(self):
        cfg = self.config(aviso=["accion", "avisar"])
        db = self.db()
        estado.incidente(db, self.SOPORTE, "fin de soporte", "soporte hasta el 2027-03-01", AHORA)
        avisar, enviados = self.reabrir_mientras_sale(cfg, ["soporte hasta el 2027-02-01"], AHORA + 1)
        corrida.avisar(cfg, db, AHORA, avisar)
        corrida.avisar(cfg, db, AHORA + 60, avisar)
        # La apertura que salía, su cierre (la cola lo guardó al cerrarse: ya había empezado a salir) y la nueva.
        suyo = corrida._archivo({"id": self.SOPORTE})
        self.assertEqual([(a, t.rsplit("\n\n", 1)[1]) for a, t in enviados],
                         [(suyo + ".txt", "soporte hasta el 2027-03-01\n"),
                          (suyo + ".cerrado.txt", "soporte hasta el 2027-03-01\n"),
                          (suyo + ".txt", "soporte hasta el 2027-02-01\n")])

    def test_2_una_reapertura_durante_el_aviso_de_un_cierre_avisa_su_propio_cierre(self):
        cfg = self.config(aviso=["accion", "avisar"])
        db = self.db()
        estado.incidente(db, self.SOPORTE, "fin de soporte", "soporte hasta el 2027-03-01", AHORA)
        corrida.avisar(cfg, db, AHORA, lambda a, t: 0)
        estado.cerrar_incidente(db, self.SOPORTE, AHORA + 60)
        avisar, enviados = self.reabrir_mientras_sale(cfg, ["soporte hasta el 2027-02-01"], AHORA + 61)
        corrida.avisar(cfg, db, AHORA + 120, avisar)                 # sale el cierre; mientras, se reabre
        corrida.avisar(cfg, db, AHORA + 180, avisar)                 # la apertura nueva
        estado.cerrar_incidente(db, self.SOPORTE, AHORA + 240)
        corrida.avisar(cfg, db, AHORA + 300, avisar)
        cierres = [t for a, t in enviados if a.endswith(".cerrado.txt")]
        self.assertEqual(len(cierres), 2)
        self.assertIn("soporte hasta el 2027-02-01", cierres[-1])

    # 4
    PARECIDO = "soporte-principal-docker.io/ejemplo-app"          # saneado, da lo mismo que SOPORTE

    def test_4_dos_incidentes_distintos_no_comparten_archivo_de_aviso(self):
        db = self.db()
        for clave in (self.SOPORTE, self.PARECIDO):
            estado.incidente(db, clave, "fin de soporte", f"de {clave}", AHORA)
        rutas = corrida.avisar(self.cfg, db, AHORA)                   # sin comando de aviso: el archivo es el aviso
        archivos = {}
        for ruta in rutas:
            with open(ruta, encoding="utf-8") as f:
                archivos[f.read().rsplit("\n\n", 1)[1].strip()] = ruta
        self.assertEqual(set(archivos), {f"de {self.SOPORTE}", f"de {self.PARECIDO}"})
        estado.cerrar_incidente(db, self.SOPORTE, AHORA + 60)
        (cierre,) = corrida.avisar(self.cfg, db, AHORA + 120)
        self.assertTrue(cierre.endswith(".cerrado.txt"))
        self.assertFalse(os.path.exists(archivos[f"de {self.SOPORTE}"]))
        self.assertTrue(os.path.exists(archivos[f"de {self.PARECIDO}"]))      # cerrar uno no retira el aviso del otro
        # Un identificador sin caracteres que sanear conserva su nombre de siempre.
        self.assertEqual(corrida._archivo({"id": "chequeo-web"}), "chequeo-web")

    def test_4_el_aviso_abierto_con_el_nombre_viejo_se_retira_al_cerrarse_si_es_suyo(self):
        db = self.db()
        for clave in (self.SOPORTE, self.PARECIDO):
            estado.incidente(db, clave, "fin de soporte", f"de {clave}", AHORA)
        with db:
            db.execute("UPDATE avisos SET intentado = ?, enviado = ?", (AHORA, AHORA))
        # Lo que dejó una versión anterior: los dos avisados y un solo archivo, con el nombre sin huella y el texto del
        # último que avisó.
        carpeta = os.path.join(self.cfg["estado_dir"], "avisos")
        os.makedirs(carpeta)
        viejo = os.path.join(carpeta, "soporte-principal-docker-io-ejemplo-app.txt")
        with open(viejo, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"Vigía de parches · fin de soporte\n\nde {self.PARECIDO}\n")
        estado.cerrar_incidente(db, self.SOPORTE, AHORA + 60)
        corrida.avisar(self.cfg, db, AHORA + 120)
        self.assertTrue(os.path.exists(viejo))                         # dice el texto del otro: no es suyo
        estado.cerrar_incidente(db, self.PARECIDO, AHORA + 180)
        corrida.avisar(self.cfg, db, AHORA + 240)
        self.assertFalse(os.path.exists(viejo))

    # 6
    def test_6_la_mas_nueva_sin_escaneo_no_desplaza_a_la_madura_que_ya_arregla_el_kev(self):
        ref17 = f"{PG}:16.17@{H3}"
        self.red.hub("library/postgres", [tag("16.17", RECIENTE, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        self.red.respuestas[fuentes.KEV] = (200, {}, json.dumps({"vulnerabilities": [{"cveID": KEV}]}).encode())
        self.cfg = self.config(componentes={PG: {"nivel": "patch", "playbook": "imagen", "expuesto": True}},
                               escaner={"comando": ["e"]})
        e = Escaner(informe((KEV, "CRITICAL")), {REF16: informe()})      # la 16.17 no da resultado

        def candidata(ahora):
            r = corrida.correr(self.cfg, ahora, tomar=self.s.tomar, pedir=self.red, escanear=e)
            return next(p for p in r["servidores"][0]["piezas"] if p["pieza"] == PG)["candidata"]
        c = candidata(AHORA)
        self.assertEqual((c["propuesta"], c.get("urgencia"), c["compuerta_version"]), ("16.16", [KEV], "pasaría"))
        # Con el arreglo probado, la más nueva sí se promueve.
        e.propuestas[ref17] = informe()
        c = candidata(AHORA + 60)
        self.assertEqual((c["propuesta"], c.get("urgencia")), ("16.17", [KEV]))

    # 7
    def test_7_si_cambia_el_origen_y_no_la_propuesta_el_plazo_empieza_de_nuevo(self):
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        datos.kev(self.red)
        corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {})
        self.assertEqual((self.candidata("16.17")["actual"], self.candidata("16.17")["detectada"]), ("16.15", AHORA))
        # Alguien la pasó a la 16.16 y sigue disponible la 16.17: la misma propuesta, desde otro origen.
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        r = corrida.correr(self.cfg, AHORA + 5 * DIA, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {})
        fila = self.candidata("16.17")
        self.assertEqual((fila["actual"], fila["detectada"]), ("16.16", AHORA + 5 * DIA))
        c = next(p for p in r["servidores"][0]["piezas"] if p["pieza"] == PG)["candidata"]
        self.assertEqual((c["detectada"], c["plazo"]["vence"]), (AHORA + 5 * DIA, "2027-02-19T08:00:00Z"))
        # Con el mismo origen, la fecha sigue: el atraso es el mismo.
        corrida.correr(self.cfg, AHORA + 6 * DIA, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {})
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA + 5 * DIA)


class RevisionDev2(Unico):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.2 que toca los avisos y los plazos, con su
    número."""

    # 3
    SANEADO = "deriva-principal-pila/db"

    def test_3_el_nombre_de_un_identificador_saneado_nunca_es_el_de_uno_limpio(self):
        # Un contenedor sin compose puede llamarse como el saneado con su huella: ese identificador es limpio.
        limpio = f"deriva-principal-pila-db-{hashlib.sha256(self.SANEADO.encode()).hexdigest()[:12]}"
        nombres = {corrida._archivo({"id": i}) for i in (self.SANEADO, limpio)}
        self.assertEqual(len(nombres), 2)
        self.assertNotIn(corrida._archivo({"id": self.SANEADO}) + ".txt",
                         {corrida._archivo({"id": limpio}) + s for s in (".txt", ".cerrado.txt")})
        db = self.db()
        for clave in (self.SANEADO, limpio):
            estado.incidente(db, clave, "deriva", f"de {clave}", AHORA)
        rutas = corrida.avisar(self.cfg, db, AHORA)                   # sin comando de aviso: el archivo es el aviso
        self.assertEqual(len(set(rutas)), 2)
        estado.cerrar_incidente(db, self.SANEADO, AHORA + 60)
        corrida.avisar(self.cfg, db, AHORA + 120)
        carpeta = os.path.join(self.cfg["estado_dir"], "avisos")
        with open(os.path.join(carpeta, corrida._archivo({"id": limpio}) + ".txt"), encoding="utf-8") as f:
            self.assertIn(f"de {limpio}", f.read())                   # cerrar uno no retira ni pisa el del otro
        self.assertFalse(os.path.exists(os.path.join(carpeta, corrida._archivo({"id": self.SANEADO}) + ".txt")))
        # Para cualquier par: un nombre saneado lleva un punto, y uno limpio nunca.
        for i in ("a/b", "a.b", "a:b", "kev:principal:x", "soporte-principal-docker.io/ejemplo-app"):
            self.assertIn(".", corrida._archivo({"id": i}))
        self.assertEqual(corrida._archivo({"id": limpio}), limpio)

    # 5
    SOPORTE = f"soporte-principal-{APP}"

    def reabrir_en(self, cfg, envio, enviados):
        """Un comando de aviso de mentira que anota el texto de lo que sale y, durante el envío número `envio`, deja que otro
        proceso (con su propia conexión) cierre el incidente y lo vuelva a abrir con otro texto."""
        def avisar(argv, tope):
            with open(argv[-1], encoding="utf-8") as f:
                enviados.append(("cierre: " if argv[-1].endswith(".cerrado.txt") else "")
                                + f.read().rsplit("\n\n", 1)[1].strip())
            if len(enviados) == envio:
                otra = estado.abrir(cfg["estado_dir"])
                try:
                    estado.cerrar_incidente(otra, self.SOPORTE, self.momento)
                    estado.incidente(otra, self.SOPORTE, "fin de soporte", "soporte hasta el 2027-02-01", self.momento)
                finally:
                    otra.close()
            return 0
        return avisar

    def test_5_el_cierre_de_una_apertura_cuyo_primer_aviso_salia_se_conserva(self):
        cfg = self.config(aviso=["accion", "avisar"])
        db = self.db()
        estado.incidente(db, self.SOPORTE, "fin de soporte", "soporte hasta el 2027-03-01", AHORA)
        enviados = []
        avisar = self.reabrir_en(cfg, 1, enviados)
        self.momento = AHORA + 1
        corrida.avisar(cfg, db, AHORA, avisar)                      # sale A; mientras, se cierra y se reabre como B
        corrida.avisar(cfg, db, AHORA + 60, avisar)
        # El cierre de A sale como el cierre de cualquier apertura, entre las dos (la cola, RevisionDev2b).
        self.assertEqual(enviados, ["soporte hasta el 2027-03-01", "cierre: soporte hasta el 2027-03-01",
                                    "soporte hasta el 2027-02-01"])
        self.assertEqual(corrida.avisar(cfg, db, AHORA + 120, avisar), [])
        estado.cerrar_incidente(db, self.SOPORTE, AHORA + 180)
        corrida.avisar(cfg, db, AHORA + 240, avisar)
        self.assertEqual(enviados[-1], "cierre: soporte hasta el 2027-02-01")  # y después el cierre de B

    def test_5_un_recordatorio_que_salia_no_duplica_el_cierre(self):
        # El cierre de A se encola una sola vez, aunque lo que salía al cerrarse fuera un recordatorio.
        cfg = self.config(aviso=["accion", "avisar"])
        db = self.db()
        estado.incidente(db, self.SOPORTE, "fin de soporte", "soporte hasta el 2027-03-01", AHORA)
        enviados = []
        avisar = self.reabrir_en(cfg, 2, enviados)
        self.momento = AHORA + DIA + 1
        corrida.avisar(cfg, db, AHORA, avisar)                      # el primer aviso de A
        corrida.avisar(cfg, db, AHORA + DIA, avisar)                # su recordatorio; mientras, se reabre como B
        corrida.avisar(cfg, db, AHORA + DIA + 60, avisar)
        self.assertEqual(enviados, ["soporte hasta el 2027-03-01", "soporte hasta el 2027-03-01",
                                    "cierre: soporte hasta el 2027-03-01", "soporte hasta el 2027-02-01"])

    # 9
    def test_9_si_el_plazo_empieza_de_nuevo_por_un_cambio_de_origen_el_vencido_se_cierra(self):
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        datos.kev(self.red)

        def correr(ahora):
            corrida.correr(self.cfg, ahora, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {})
        correr(AHORA)
        plazo = f"plazo-{self.candidata('16.17')['id']}"
        correr(AHORA + 31 * DIA)                                     # 16.15 → 16.17, ordinario: venció a los 30 días
        self.assertIn(plazo, self.incidentes())
        correr(AHORA + 32 * DIA)                                     # el mismo origen: sigue vencido
        self.assertIn(plazo, self.incidentes())
        # Alguien la pasó a la 16.16 y sigue disponible la 16.17: el plazo empieza de nuevo y no venció.
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        correr(AHORA + 33 * DIA)
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA + 33 * DIA)
        self.assertNotIn(plazo, self.incidentes())
        self.assertEqual(estado.marcas_con(self.db(), estado.ORIGEN), {})
        # Con el plazo nuevo vencido se abre de nuevo.
        correr(AHORA + 64 * DIA)
        self.assertIn(plazo, self.incidentes())


class Conexion:
    """Una conexión que delega todo en la de verdad: sirve para intercalar o cortar lo que hace."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, nombre):
        return getattr(self._db, nombre)

    def __enter__(self):
        return self._db.__enter__()

    def __exit__(self, *a):
        return self._db.__exit__(*a)

    def execute(self, sql, *a):
        return self._db.execute(sql, *a)


class LeeYEspera(Conexion):
    """En su primera lectura de `incidentes` avisa `leyo` y espera `sigue` (como mucho `espera` segundos). La lectura
    termina entera antes de esperar: lo único que puede frenar a otro proceso mientras tanto es el permiso de escritura,
    si lo tomó antes de leer."""

    def __init__(self, db, leyo, sigue, espera):
        super().__init__(db)
        self._leyo, self._sigue, self._espera, self._hecho = leyo, sigue, espera, False

    def execute(self, sql, *a):
        r = self._db.execute(sql, *a)
        if not self._hecho and sql.lstrip().upper().startswith("SELECT") and "FROM incidentes" in sql:
            filas = r.fetchall()
            r = mock.Mock(fetchone=lambda: filas[0] if filas else None, fetchall=lambda: filas)
            self._hecho = True
            self._leyo.set()
            self._sigue.wait(self._espera)
        return r


class AvisaAlConfirmar(Conexion):
    """La conexión de quien avisa: la transacción que termina después de `armar` (la confirmación de lo que salió) avisa
    `confirmo` y espera `sigue` (como mucho `espera` segundos) antes de seguir."""

    def __init__(self, db, confirmo, sigue, espera):
        super().__init__(db)
        self._confirmo, self._sigue, self._espera, self.armada = confirmo, sigue, espera, False

    def __exit__(self, *a):
        r = self._db.__exit__(*a)
        if self.armada:
            self.armada = False
            self._confirmo.set()
            self._sigue.wait(self._espera)
        return r


class CortaAlEncolar(Conexion):
    """Una conexión que muere a mitad de una reapertura: después de cambiar el incidente, al encolar su aviso."""

    def execute(self, sql, *a):
        if sql.lstrip().upper().startswith("INSERT") and "avisos" in sql:
            raise Corte()
        return self._db.execute(sql, *a)


class RevisionDev2b(Unico):
    """Un caso por cada hallazgo de la revisión de las correcciones de 0.6.0-dev.2 que toca los avisos (1, 2 y 3), con su
    número, y la cola durable que los corrige: cortes en cada punto, dos conexiones a la misma base y la migración de un
    estado de una versión anterior."""

    COLA = "chequeo-cola"
    OTRO = "chequeo-cola-resuelto-a0"                     # el identificador que tomaba la noticia compensatoria

    def setUp(self):
        super().setUp()
        self.cfg = self.config(aviso=["accion", "avisar"])
        self.enviados = []

    def entregar(self, argv, tope=None):
        """El canal de mentira: anota (archivo, texto) de lo que recibió y sale bien."""
        with open(argv[-1], encoding="utf-8") as f:
            self.enviados.append((os.path.basename(argv[-1]), f.read().rsplit("\n\n", 1)[1].strip()))
        return 0

    def otro_proceso(self, *pasos):
        """Lo que hace otro proceso, con su propia conexión: (función de estado, argumentos)."""
        otra = estado.abrir(self.cfg["estado_dir"])
        try:
            for funcion, *args in pasos:
                funcion(otra, *args)
        finally:
            otra.close()

    def reabrir(self, identificador, texto, ahora):
        self.otro_proceso((estado.cerrar_incidente, identificador, ahora),
                          (estado.incidente, identificador, "chequeo", texto, ahora))

    def nombre(self, identificador, cierre=False):
        return corrida._archivo({"id": identificador}) + (".cerrado.txt" if cierre else ".txt")

    # 1
    def test_1_una_reapertura_no_se_intercala_con_la_confirmacion_de_otro_proceso(self):
        """El intercalado de la revisión: A sale; otro proceso la cierra; un tercero empieza a reabrirla y lee; el que
        mandó A confirma; el tercero reemplaza la fila. Sin tomar el permiso de escritura antes de leer, el cierre de A
        se pierde. Con la reapertura indivisible, la confirmación espera a que termine, y el cierre de A sale de la
        cola."""
        leyo, confirmo, reabrio = threading.Event(), threading.Event(), threading.Event()
        db = AvisaAlConfirmar(self.db(), confirmo, reabrio, 10)
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)
        hilos = []

        def reabrir():
            otra = estado.abrir(self.cfg["estado_dir"])
            try:
                estado.incidente(LeeYEspera(otra, leyo, confirmo, 1), self.COLA, "chequeo", "B", AHORA + 2)
            finally:
                otra.close()
                reabrio.set()

        def avisar(argv, tope):
            self.entregar(argv)
            if len(self.enviados) == 1:
                self.otro_proceso((estado.cerrar_incidente, self.COLA, AHORA + 1))
                hilos.append(threading.Thread(target=reabrir, daemon=True))
                hilos[0].start()
                self.assertTrue(leyo.wait(10))                      # quien reabre ya leyó el incidente
                db.armada = True                                    # lo que sigue es la confirmación de A
            return 0
        corrida.avisar(self.cfg, db, AHORA, avisar)
        hilos[0].join(30)
        corrida.avisar(self.cfg, db, AHORA + 60, avisar)
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A"), (self.nombre(self.COLA, True), "A"),
                                         (self.nombre(self.COLA), "B")])

    # 2
    def test_2_el_cierre_de_una_apertura_no_ocupa_el_identificador_de_otro_incidente(self):
        db = self.db()
        estado.incidente(db, self.OTRO, "chequeo", "la otra cola", AHORA - 10)
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)

        def avisar(argv, tope):
            self.entregar(argv)
            if self.enviados[-1] == (self.nombre(self.COLA), "A"):
                self.reabrir(self.COLA, "B", AHORA + 1)              # se cierra y se reabre mientras sale A
            return 0
        corrida.avisar(self.cfg, db, AHORA, avisar)
        corrida.avisar(self.cfg, db, AHORA + 60, avisar)
        self.assertEqual(self.enviados, [(self.nombre(self.OTRO), "la otra cola"), (self.nombre(self.COLA), "A"),
                                         (self.nombre(self.COLA, True), "A"), (self.nombre(self.COLA), "B")])
        self.assertEqual(set(self.incidentes()), {self.COLA, self.OTRO})

    def test_2_un_incidente_con_el_identificador_de_un_aviso_sigue_siendo_un_incidente(self):
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)

        def avisar(argv, tope):
            self.entregar(argv)
            if self.enviados[-1] == (self.nombre(self.COLA), "A"):
                self.reabrir(self.COLA, "B", AHORA + 1)
            return 0
        corrida.avisar(self.cfg, db, AHORA, avisar)
        # Después aparece el otro chequeo, con el identificador que tomaba la noticia compensatoria.
        estado.incidente(db, self.OTRO, "chequeo", "la otra cola", AHORA + 30)
        corrida.avisar(self.cfg, db, AHORA + 60, avisar)
        self.assertEqual(set(self.incidentes()), {self.COLA, self.OTRO})
        self.assertIn((self.nombre(self.OTRO), "la otra cola"), self.enviados)
        estado.cerrar_incidente(db, self.OTRO, AHORA + 90)
        corrida.avisar(self.cfg, db, AHORA + 120, avisar)
        self.assertEqual(self.enviados[-1], (self.nombre(self.OTRO, True), "la otra cola"))

    # 3
    def test_3_un_corte_despues_de_mandar_mientras_otro_proceso_reabre_no_pierde_el_cierre(self):
        """El caso de la revisión: el canal entrega A; mientras, otro proceso la cierra y la reabre como B; el proceso que
        avisaba muere antes de marcarla. Que A empezó a salir quedó escrito antes de llamar al canal: su cierre se
        encola al cerrarse, y A se repite porque no se sabe si llegó."""
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)

        def entregar_y_morir(argv, tope):
            self.entregar(argv)
            self.reabrir(self.COLA, "B", AHORA + 1)
            raise Corte()
        with self.assertRaises(Corte):
            corrida.avisar(self.cfg, db, AHORA, entregar_y_morir)
        corrida.avisar(self.cfg, self.db(), AHORA + 60, self.entregar)          # el proceso siguiente
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A"), (self.nombre(self.COLA), "A"),
                                         (self.nombre(self.COLA, True), "A"), (self.nombre(self.COLA), "B")])
        self.assertEqual(corrida.avisar(self.cfg, self.db(), AHORA + 120, self.entregar), [])

    def test_3_un_corte_antes_de_mandar_no_pierde_el_aviso_ni_su_cierre(self):
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)

        def morir(argv, tope):
            raise Corte()                                       # muere antes de que el canal lo reciba
        with self.assertRaises(Corte):
            corrida.avisar(self.cfg, db, AHORA, morir)
        # Mientras, se resolvió. No se sabe si el aviso llegó: salen el aviso y su cierre, en orden.
        estado.cerrar_incidente(db, self.COLA, AHORA + 30)
        corrida.avisar(self.cfg, self.db(), AHORA + 60, self.entregar)
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A"), (self.nombre(self.COLA, True), "A")])
        self.assertEqual(corrida.avisar(self.cfg, self.db(), AHORA + 120, self.entregar), [])

    def test_3_un_corte_despues_de_mandar_y_antes_de_marcar_lo_repite_una_sola_vez(self):
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)

        def entregar_y_morir(argv, tope):
            self.entregar(argv)
            raise Corte()
        with self.assertRaises(Corte):
            corrida.avisar(self.cfg, db, AHORA, entregar_y_morir)
        corrida.avisar(self.cfg, self.db(), AHORA + 60, self.entregar)
        corrida.avisar(self.cfg, self.db(), AHORA + 120, self.entregar)
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A")] * 2)

    def test_3_un_corte_durante_una_reapertura_no_deja_nada_a_medias(self):
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        estado.cerrar_incidente(db, self.COLA, AHORA + 30)                   # su cierre queda en la cola
        otra = estado.abrir(self.cfg["estado_dir"])
        self.addCleanup(otra.close)
        with self.assertRaises(Corte):
            estado.incidente(CortaAlEncolar(otra), self.COLA, "chequeo", "B", AHORA + 40)
        self.assertNotIn(self.COLA, self.incidentes())                          # la reapertura no quedó a medias
        estado.incidente(db, self.COLA, "chequeo", "B", AHORA + 50)
        corrida.avisar(self.cfg, db, AHORA + 60, self.entregar)
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A"), (self.nombre(self.COLA, True), "A"),
                                         (self.nombre(self.COLA), "B")])

    # La cola, sin cortes.
    def test_dos_procesos_que_avisan_a_la_vez_no_mandan_dos_veces_lo_mismo(self):
        db = self.db()
        for i in range(3):
            estado.incidente(db, f"chequeo-{i}", "chequeo", f"texto {i}", AHORA)
        mandando, seguir = threading.Event(), threading.Event()

        def lento(argv, tope):
            self.entregar(argv)
            if len(self.enviados) == 1:
                mandando.set()
                seguir.wait(10)                         # el primer proceso sigue mandando mientras el otro arranca
            return 0

        errores = []

        def proceso(canal):
            otra = estado.abrir(self.cfg["estado_dir"])
            try:
                corrida.avisar(self.cfg, otra, AHORA, canal)
            except BaseException as e:                  # noqa: BLE001 — una excepción de un hilo no llega a unittest
                errores.append(e)
            finally:
                otra.close()
        primero = threading.Thread(target=proceso, args=(lento,), daemon=True)
        primero.start()
        self.assertTrue(mandando.wait(10))
        segundo = threading.Thread(target=proceso, args=(self.entregar,), daemon=True)
        segundo.start()
        time.sleep(0.5)
        seguir.set()
        primero.join(30)
        segundo.join(30)
        self.assertEqual((primero.is_alive(), segundo.is_alive()), (False, False))
        self.assertEqual(errores, [])
        self.assertEqual(sorted(self.enviados), [(f"chequeo-{i}.txt", f"texto {i}") for i in range(3)])

    def test_sin_comando_el_archivo_es_el_aviso_y_el_recordatorio_sale_cada_dia(self):
        cfg = self.config()
        db = self.db()
        estado.incidente(db, "pausa", "vigía en pausa", "texto", AHORA)
        (ruta,) = corrida.avisar(cfg, db, AHORA)
        self.assertEqual(os.path.basename(ruta), "pausa.txt")
        self.assertEqual(corrida.avisar(cfg, db, AHORA + DIA - 1), [])
        os.unlink(ruta)
        self.assertEqual(corrida.avisar(cfg, db, AHORA + DIA), [ruta])            # el recordatorio
        self.assertTrue(os.path.exists(ruta))
        self.assertEqual(corrida.avisar(cfg, db, AHORA + DIA + 60), [])
        estado.cerrar_incidente(db, "pausa", AHORA + DIA + 120)
        (cierre,) = corrida.avisar(cfg, db, AHORA + DIA + 180)
        self.assertEqual((os.path.basename(cierre), os.path.exists(ruta)), ("pausa.cerrado.txt", False))

    def test_un_recordatorio_que_no_empezo_a_salir_se_retira_al_cerrarse(self):
        db = self.db()
        estado.incidente(db, self.COLA, "chequeo", "A", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        with mock.patch.object(estado, "tomar_aviso", side_effect=Corte()), self.assertRaises(Corte):
            corrida.avisar(self.cfg, db, AHORA + DIA, self.entregar)          # el recordatorio quedó en la cola
        estado.cerrar_incidente(db, self.COLA, AHORA + DIA + 30)
        corrida.avisar(self.cfg, db, AHORA + DIA + 60, self.entregar)
        self.assertEqual(self.enviados, [(self.nombre(self.COLA), "A"), (self.nombre(self.COLA, True), "A")])

    def test_lo_que_ya_salio_se_borra_de_la_cola_pasado_su_tiempo(self):
        db = self.db()
        estado.noticia(db, "urgencia-x-1", "aplicada por urgencia", "texto", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        corrida.avisar(self.cfg, db, AHORA + estado.GUARDA_S + 1, self.entregar)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM avisos").fetchone()[0], 0)

    # Un estado de una versión anterior.
    VIEJOS = {
        "0.5.0": "CREATE TABLE incidentes (id TEXT PRIMARY KEY, clase TEXT NOT NULL, texto TEXT NOT NULL, abierto INTEGER "
                 "NOT NULL, cerrado INTEGER, avisado INTEGER, tipo TEXT NOT NULL DEFAULT 'incidente', cierre_avisado "
                 "INTEGER)",
        "0.6.0-dev.2": "CREATE TABLE incidentes (id TEXT PRIMARY KEY, clase TEXT NOT NULL, texto TEXT NOT NULL, abierto "
                       "INTEGER NOT NULL, cerrado INTEGER, avisado INTEGER, tipo TEXT NOT NULL DEFAULT 'incidente', "
                       "cierre_avisado INTEGER, apertura INTEGER NOT NULL DEFAULT 0)"}

    def estado_viejo(self, directorio, version):
        """Lo que deja una versión anterior: el aviso en la fila del incidente y las noticias como filas de incidentes."""
        os.makedirs(directorio)
        viejo = sqlite3.connect(os.path.join(directorio, "vigia.sqlite3"))
        viejo.execute(self.VIEJOS[version])
        filas = [  # id, abierto, cerrado, avisado, tipo, cierre_avisado
            ("a-pendiente", AHORA - 600, None, None, "incidente", None),
            ("b-avisado", AHORA - 7200, None, AHORA - 3600, "incidente", None),
            ("c-cierre-pendiente", AHORA - 9000, AHORA - 60, AHORA - 8000, "incidente", None),
            ("d-cierre-avisado", AHORA - 9000, AHORA - 600, AHORA - 8000, "incidente", AHORA - 300),
            ("e-cerrado-sin-avisar", AHORA - 9000, AHORA - 600, None, "incidente", None),
            ("urgencia-x-1", AHORA - 60, AHORA - 60, None, "noticia", None),
            ("urgencia-x-0", AHORA - 9000, AHORA - 9000, AHORA - 8000, "noticia", None)]
        for i, abierto, cerrado, avisado, tipo, cierre in filas:
            viejo.execute("INSERT INTO incidentes (id, clase, texto, abierto, cerrado, avisado, tipo, cierre_avisado) "
                          "VALUES (?,?,?,?,?,?,?,?)", (i, "clase", f"de {i}", abierto, cerrado, avisado, tipo, cierre))
        if version != "0.5.0":
            viejo.execute("UPDATE incidentes SET apertura = 2 WHERE id = 'b-avisado'")
        viejo.commit()
        viejo.close()

    def test_un_estado_de_una_version_anterior_pasa_a_la_cola_sin_perder_ni_repetir(self):
        for version in self.VIEJOS:
            with self.subTest(version=version):
                directorio = os.path.join(self.tmp.name, version)
                self.estado_viejo(directorio, version)
                cfg = dict(self.cfg, estado_dir=directorio)
                db = estado.abrir(directorio)
                self.addCleanup(db.close)
                self.enviados = []
                corrida.avisar(cfg, db, AHORA, self.entregar)
                # Lo pendiente sale una vez; lo que ya había salido, no.
                self.assertEqual(sorted(self.enviados), [("a-pendiente.txt", "de a-pendiente"),
                                                         ("c-cierre-pendiente.cerrado.txt", "de c-cierre-pendiente"),
                                                         ("urgencia-x-1.txt", "de urgencia-x-1")])
                self.assertEqual(corrida.avisar(cfg, db, AHORA + 60, self.entregar), [])
                estado.noticia(db, "urgencia-x-0", "aplicada por urgencia", "de nuevo", AHORA + 90)
                self.assertEqual(corrida.avisar(cfg, db, AHORA + 120, self.entregar), [])
                # El recordatorio de lo ya avisado cuenta desde su último aviso.
                self.assertEqual([os.path.basename(r) for r in corrida.avisar(cfg, db, AHORA - 3600 + DIA,
                                                                              self.entregar)], ["b-avisado.txt"])
                # La fila del incidente ya no lleva el estado del aviso, y las noticias ya no son incidentes.
                self.assertEqual(estado._columnas(db, "incidentes"),
                                 {"id", "clase", "texto", "abierto", "cerrado", "apertura"})
                self.assertEqual(sorted(i["id"] for i in estado.incidentes(db)), ["a-pendiente", "b-avisado"])
                # Y sigue con la cola: su cierre sale, con la apertura que traía.
                estado.cerrar_incidente(db, "b-avisado", AHORA - 3600 + DIA + 60)
                corrida.avisar(cfg, db, AHORA - 3600 + DIA + 120, self.entregar)
                self.assertEqual(self.enviados[-1], ("b-avisado.cerrado.txt", "de b-avisado"))
                self.assertEqual(db.execute("SELECT apertura FROM avisos WHERE incidente = 'b-avisado' AND evento = "
                                            "'cerrado'").fetchone()[0], 0 if version == "0.5.0" else 2)

    def test_dos_procesos_que_abren_un_estado_viejo_lo_pasan_a_la_cola_una_vez(self):
        directorio = os.path.join(self.tmp.name, "viejo")
        self.estado_viejo(directorio, "0.6.0-dev.2")
        original, barrera, local = estado._viejo, threading.Barrier(2, timeout=10), threading.local()

        def viejo(db):
            # Los dos ven el estado viejo antes de que cualquiera lo ponga al día.
            r = original(db)
            if not getattr(local, "visto", False):
                local.visto = True
                barrera.wait()
            return r
        errores = []

        def abrir():
            try:
                estado.abrir(directorio).close()
            except Exception as e:                     # noqa: BLE001 — la prueba lo informa
                errores.append(e)
        with mock.patch.object(estado, "_viejo", viejo):
            hilos = [threading.Thread(target=abrir, daemon=True) for _ in range(2)]
            for h in hilos:
                h.start()
            for h in hilos:
                h.join(60)
        self.assertEqual(errores, [])
        db = estado.abrir(directorio)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM avisos").fetchone()[0], 7)


class RevisionCola(Unico):
    """Un caso por cada hallazgo de la revisión de la cola de avisos (261208), con su número."""

    def setUp(self):
        super().setUp()
        self.cfg = self.config(aviso=["accion", "avisar"])
        self.enviados = []

    def entregar(self, argv, tope=None):
        self.enviados.append(os.path.basename(argv[-1]))
        return 0

    # 1
    def test_1_un_nombre_de_archivo_imposible_no_frena_los_avisos_de_otros_incidentes(self):
        largo = "d" * 245                                  # el cierre y su temporal pasarían los 255 de un nombre
        db = self.db()
        estado.incidente(db, largo, "chequeo", "A", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        estado.cerrar_incidente(db, largo, AHORA + 1)
        estado.noticia(db, "chequeo-cola", "aviso", "N", AHORA + 2)
        corrida.avisar(self.cfg, db, AHORA + 3, self.entregar)
        self.assertIn("chequeo-cola.txt", self.enviados)
        cerrado = [n for n in self.enviados if n.endswith(".cerrado.txt")]
        self.assertEqual(len(cerrado), 1)
        self.assertLessEqual(len(cerrado[0]) + len(".tmp"), 255)
        self.assertTrue(cerrado[0].startswith("d" * 100))

    def test_1_un_error_de_archivo_deja_el_evento_pendiente_y_sigue(self):
        db = self.db()
        estado.incidente(db, "chequeo-a", "chequeo", "A", AHORA)
        estado.incidente(db, "chequeo-b", "chequeo", "B", AHORA)
        real = corrida.informe._escribir

        def escribir(ruta, texto):
            if "chequeo-a" in ruta:
                raise OSError("sin permiso")
            real(ruta, texto)
        with mock.patch.object(corrida.informe, "_escribir", escribir):
            corrida.avisar(self.cfg, db, AHORA, self.entregar)
        self.assertEqual(self.enviados, ["chequeo-b.txt"])
        corrida.avisar(self.cfg, db, AHORA + 1, self.entregar)              # el pendiente sale cuando se puede escribir
        self.assertEqual(self.enviados, ["chequeo-b.txt", "chequeo-a.txt"])

    def test_1_dos_identificadores_largos_con_el_mismo_comienzo_no_comparten_archivo(self):
        a, b = "d" * 245, "d" * 244 + "e"
        self.assertNotEqual(corrida._archivo({"id": a}), corrida._archivo({"id": b}))

    # 2
    def test_2_los_recordatorios_se_calculan_con_el_indice(self):
        db = self.db()
        plan = " ".join(f["detail"] for f in db.execute("EXPLAIN QUERY PLAN " + estado._RECORDATORIOS))
        self.assertIn("avisos_por_incidente", plan)
        self.assertNotIn("SCAN a", plan)
        self.assertNotIn("SCAN avisos", plan)

    def test_2_un_estado_viejo_recibe_el_indice_solo(self):
        db = self.db()
        db.execute("DROP INDEX avisos_por_incidente")
        db.commit()
        db.close()
        db = estado.abrir(self.cfg["estado_dir"])
        self.addCleanup(db.close)
        self.assertIn("avisos_por_incidente", {f["name"] for f in db.execute("PRAGMA index_list(avisos)")})

    def test_2_el_recordatorio_agrupado_sale_solo_a_quien_le_toca(self):
        db = self.db()
        for i in range(3):
            estado.incidente(db, f"chequeo-{i}", "chequeo", "t", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        self.assertEqual(len(self.enviados), 3)
        estado.cerrar_incidente(db, "chequeo-1", AHORA + 10)
        self.enviados.clear()
        corrida.avisar(self.cfg, db, AHORA + DIA, self.entregar)
        self.assertEqual(sorted(self.enviados), ["chequeo-0.txt",
                                                  "chequeo-1.cerrado.txt", "chequeo-2.txt"])

    # 3
    def test_3_una_noticia_ya_emitida_no_sale_de_nuevo_tras_la_limpieza(self):
        db = self.db()
        estado.noticia(db, "urgencia-x-1", "aplicada por urgencia", "texto", AHORA)
        corrida.avisar(self.cfg, db, AHORA, self.entregar)
        corrida.avisar(self.cfg, db, AHORA + estado.GUARDA_S + 1, self.entregar)       # la limpieza borra la fila
        self.assertEqual(db.execute("SELECT COUNT(*) FROM avisos").fetchone()[0], 0)
        estado.noticia(db, "urgencia-x-1", "aplicada por urgencia", "texto", AHORA + estado.GUARDA_S + 2)
        corrida.avisar(self.cfg, db, AHORA + estado.GUARDA_S + 3, self.entregar)
        self.assertEqual(self.enviados, ["urgencia-x-1.txt"])


if __name__ == "__main__":
    unittest.main()
