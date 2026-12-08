"""0.6.0-dev.4: lo que limita una ventana es su cierre, no una cantidad. Antes de empezar cada candidata, el ejecutor
estima cuánto va a tardar y, si no termina antes de que cierre la ventana en que está, no la empieza; la pasada sigue
con las demás. Un caso por regla, que falla sin el cambio."""
import json
import os
import sqlite3
import time
import unittest

from vigia import config, ejecutor, estado, fuentes

import datos
from datos import AHORA, H, H2, H3, H4, tag
from test_ejecutor import Corte
from test_unico import DIA, KEV, PG, RECIENTE, REINICIO, VIEJA, Maquina, Unico

WEB = "docker.io/ejemplo/web"
UNO = "docker.io/ejemplo/uno"
DOS = "docker.io/ejemplo/dos"
MIN = 60
IMAGEN = {"nivel": "patch", "playbook": "imagen"}
SISTEMA = {"nivel": "patch", "playbook": "reinicio"}


def huella(c):
    return "sha256:" + c * 64


def pieza(tipo="imagen", servicios=1):
    return {"playbook": tipo, "servicios": [f"pila/s{i}" for i in range(servicios)]}


class Tiempo(Unico):
    """Viernes 08:00, en la ventana ordinaria de 07:00 a 09:00: queda una hora. El tipo `imagen` ya se estrenó."""

    def setUp(self):
        super().setUp()
        estado.estrenar(self.db(), "imagen", "antes", AHORA)

    def frena(self, paso):
        """La última compuerta de un paso: (nombre, pasa, detalle)."""
        return paso["compuertas"][-1]

    def con_reinicio(self, componentes=None, **cambios):
        """El servidor pide reinicio y el tipo `reinicio` ya se estrenó. Las imágenes, al día."""
        self.red.hub("library/postgres", [tag("16.15", VIEJA, H)])
        self.s.pide_reinicio = True
        estado.estrenar(self.db(), "reinicio", "antes", AHORA)
        return self.config(componentes={"sistema": SISTEMA, **(componentes or {})}, playbooks=["imagen", "reinicio"],
                           acciones={"principal": REINICIO}, **cambios)

    def lento(self, segundos, salto=0):
        """Cada «aplicar» del servidor tarda `segundos`; en el medio, la hora salta `salto` segundos (el reloj monótono
        no lo ve). Reemplaza al de una llamada anterior."""
        vars(self.s).pop("correr", None)
        correr = self.s.correr

        def corre(argv, tope):
            if argv[1] == "aplicar":
                self.ahora += segundos + salto
                self.saltos += salto
            return correr(argv, tope)
        self.s.correr = corre


class Cierre(Tiempo):
    def test_una_que_no_entra_por_tiempo_no_empieza_y_la_pasada_sigue_con_una_mas_corta(self):
        # web corre en dos servicios: estima 50 minutos; postgres, en uno, 25. A las 08:30 quedan 30.
        self.s = Maquina({"db": f"postgres:16.15@{H}", "web-a": f"ejemplo/web:1.2.3@{H3}",
                          "web-b": f"ejemplo/web:1.2.3@{H3}"})
        self.red.hub("ejemplo/web", [tag("1.2.4", VIEJA, H4), tag("1.2.3", VIEJA, H3)])
        self.ahora = AHORA + 30 * MIN
        acta = self.aplicar(cfg=self.config(duracion_s={"imagen": 25 * MIN}))
        self.assertEqual([(p["pieza"], p["resultado"]) for p in acta["pasos"]], [(WEB, "bloqueada"), (PG, "aplicada")])
        nombre, ok, detalle = self.frena(acta["pasos"][0])
        self.assertEqual((nombre, ok), ("cierre de la ventana", False))
        self.assertTrue(detalle.startswith("no termina antes del cierre de la ventana: estima 50 min"), detalle)
        self.assertIn("por 2 servicios", detalle)
        self.assertEqual(self.ordenes(), ["respaldo", "aplicar", "verificar"])  # a la que no entra, ni el respaldo
        self.assertEqual((self.s.servicios["web-a"], self.s.servicios["db"]), (f"ejemplo/web:1.2.3@{H3}", f"{PG}:16.16@{H2}"))
        with open(acta["ficha"], encoding="utf-8") as f:
            self.assertIn("**frena** · cierre de la ventana: no termina antes del cierre de la ventana", f.read())

    def test_el_reinicio_tambien_tiene_que_terminar_antes_del_cierre(self):
        cfg = self.con_reinicio()
        self.ahora = AHORA + 45 * MIN                    # 08:45: quedan 15 minutos; el reinicio estima 30 de fábrica
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual((paso["pieza"], paso["resultado"]), ("sistema", "bloqueada"))
        self.assertEqual(self.frena(paso)[:2], ("cierre de la ventana", False))
        self.assertNotIn("reiniciar", self.ordenes())
        self.ahora = AHORA + 10 * MIN                    # con tiempo, en la misma ventana, entra
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual(paso["resultado"], "aplicada")

    def test_con_presente_no_hay_ventana_ni_cierre(self):
        self.ahora = AHORA + 59 * MIN                    # 08:59: queda un minuto
        (paso,) = self.aplicar()["pasos"]
        self.assertEqual((paso["resultado"], self.frena(paso)[:2]), ("bloqueada", ("cierre de la ventana", False)))
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "aplicada")
        self.assertNotIn("cierre de la ventana", [n for n, _, _ in paso["compuertas"]])

    def test_lo_que_no_entra_por_la_hora_no_es_trabado(self):
        for semana in range(2):
            self.ahora = AHORA + semana * 7 * DIA + 59 * MIN
            (paso,) = self.aplicar()["pasos"]
            self.assertEqual(self.frena(paso)[:2], ("cierre de la ventana", False))
        self.assertEqual(self.incidentes(), {})

    def test_lo_que_no_entra_en_ninguna_ventana_se_avisa_a_la_segunda(self):
        cfg = self.config(duracion_s={"imagen": 3 * 3600})        # la ventana dura dos horas
        for semana in range(2):
            self.ahora = AHORA + semana * 7 * DIA
            (paso,) = self.aplicar(cfg=cfg)["pasos"]
            self.assertEqual(self.frena(paso)[:2], ("largo de la ventana", False))
        (i,) = estado.incidentes(self.db())
        self.assertEqual(i["clase"], "trabada")
        self.assertIn("no termina antes del cierre de ninguna ventana: estima 3 h", i["texto"])
        self.assertIn("duracion_s", i["texto"])
        self.assertEqual(self.s.llamadas, [])
        self.assertEqual(self.aplicar(presente=True, cfg=cfg)["pasos"][0]["resultado"], "aplicada")
        self.assertEqual(self.incidentes(), {})

    def test_lo_que_entra_en_otra_ventana_en_que_puede_entrar_no_es_trabado(self):
        # Revisión de dev.4, hallazgo 4: un reinicio de una hora no entra en la diaria de media hora, pero sí en la
        # ordinaria de dos. En la diaria espera; no se declara trabado.
        cfg = self.con_reinicio(ventana_urgente={"desde": "07:00", "hasta": "07:30"}, duracion_s={"reinicio": 3600})
        for dia in (1, 2):                               # sábado y domingo a las 07:00
            self.ahora = AHORA - 60 * MIN + dia * DIA
            acta = self.aplicar(cfg=cfg)
            (paso,) = acta["pasos"]
            self.assertEqual((acta["ventana"], paso["pieza"]), ("urgencia", "sistema"))
            self.assertEqual(self.frena(paso)[:2], ("cierre de la ventana", False))
        self.assertNotIn("trabada", self.incidentes().values())
        self.ahora = AHORA - 30 * MIN + 7 * DIA          # el viernes siguiente a las 07:30: en la ordinaria quedan 90
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual((paso["pieza"], paso["resultado"]), ("sistema", "aplicada"))

    def con_superpuestas(self, dias):
        """Un reinicio de 110 minutos; la ordinaria de 07:00 a 07:30 esos días y la diaria de 07:00 a 09:00 todos."""
        return self.con_reinicio(ventana={"dias": dias, "desde": "07:00", "hasta": "07:30"},
                                 ventana_urgente={"desde": "07:00", "hasta": "09:00"}, duracion_s={"reinicio": 110 * MIN})

    def test_lo_que_la_ordinaria_le_tapa_a_la_diaria_no_cuenta_para_el_largo(self):
        # Revisión de las correcciones de dev.4, hallazgo 2: la ordinaria, todos los días, tiene prioridad hasta las
        # 07:30; a la diaria le quedan 90 minutos de verdad, no 120. El reinicio no entra en ninguna: se avisa a la segunda.
        cfg = self.con_superpuestas(list(range(7)))
        for dia in (1, 2):                               # sábado y domingo a las 07:30, ya en la diaria
            self.ahora = AHORA - 30 * MIN + dia * DIA
            acta = self.aplicar(cfg=cfg)
            (paso,) = acta["pasos"]
            self.assertEqual((acta["ventana"], paso["pieza"]), ("urgencia", "sistema"))
            nombre, ok, detalle = self.frena(paso)
            self.assertEqual((nombre, ok), ("largo de la ventana", False))
            self.assertIn("la ventana más larga en que puede entrar dura 1 h 30 min", detalle)
        self.assertIn("trabada", self.incidentes().values())
        self.assertNotIn("reiniciar", self.ordenes())

    def test_si_la_ordinaria_parte_la_diaria_vale_el_pedazo_libre_mas_largo(self):
        # La ordinaria de 07:30 a 08:00 deja libres 30 y 60 minutos de la diaria: vale 60, no la suma. Ante la duda, el
        # menor: un reinicio de 70 no entra en ninguna.
        cfg = self.con_reinicio(ventana={"dias": list(range(7)), "desde": "07:30", "hasta": "08:00"},
                                ventana_urgente={"desde": "07:00", "hasta": "09:00"}, duracion_s={"reinicio": 70 * MIN})
        self.ahora = AHORA + DIA                         # sábado 08:00, en la diaria
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        nombre, ok, detalle = self.frena(paso)
        self.assertEqual((nombre, ok), ("largo de la ventana", False))
        self.assertIn("dura 1 h", detalle)

    def test_un_dia_sin_ordinaria_la_diaria_cuenta_entera(self):
        # Con la ordinaria solo los viernes, el sábado la diaria está libre de 07:00 a 09:00: el mismo reinicio entra.
        cfg = self.con_superpuestas([4])
        self.ahora = AHORA - 30 * MIN                    # viernes 07:30: quedan 90, espera (no es trabada)
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual(self.frena(paso)[:2], ("cierre de la ventana", False))
        self.ahora = AHORA - 60 * MIN + DIA              # sábado 07:00: quedan 120
        (paso,) = self.aplicar(cfg=cfg)["pasos"]
        self.assertEqual((paso["pieza"], paso["resultado"]), ("sistema", "aplicada"))

    def test_un_escaneo_largo_no_deja_correr_el_respaldo_de_algo_que_ya_no_entra(self):
        # Revisión de dev.4, hallazgo 3: un KEV con arreglo, en la diaria del sábado (de 07:00 a 09:00). A las 08:00
        # entra (estima 20 minutos); volver a escanear la propuesta lleva 45 y ya no: el respaldo no corre.
        self.red.hub("library/postgres", [tag("16.16", RECIENTE, H2), tag("16.15", VIEJA, H)])
        self.red.respuestas[fuentes.KEV] = (200, {}, json.dumps({"vulnerabilities": [{"cveID": KEV}]}).encode())
        cfg = self.config(componentes={PG: {"nivel": "patch", "playbook": "imagen", "expuesto": True}},
                          escaner={"comando": ["escaner"]}, ventana_urgente={"desde": "07:00", "hasta": "09:00"})
        self.ahora = AHORA + DIA
        propuesta, escanear, vistas = f"{PG}:16.16@{H2}", self.escanear(), []

        def lento(comando, ids, cves, tope):
            if propuesta in ids and propuesta in vistas:
                self.ahora += 45 * MIN                   # el ejecutor la vuelve a mirar antes de aplicar
            vistas.extend(ids)
            return escanear(comando, ids, cves, tope)
        acta = self.aplicar(cfg=cfg, escanear=lento)
        (paso,) = acta["pasos"]
        self.assertEqual(acta["ventana"], "urgencia")
        self.assertEqual([n for n, _, _ in paso["compuertas"]][-2:], ["arreglo comprobado", "cierre de la ventana"])
        self.assertEqual([n for n, ok, _ in paso["compuertas"] if not ok], ["cierre de la ventana"])
        self.assertNotIn("respaldo", self.ordenes())

    def test_si_la_hora_del_servidor_salta_en_la_ventana_vale_el_cierre_mas_temprano(self):
        # Ventana de 07:00 a 10:00. A las 08:30 el reloj del servidor salta a las 09:30: a las 08:00 quedan 60 minutos,
        # no 120. Estima 70.
        cfg = self.config(ventana={"dias": [4], "desde": "07:00", "hasta": "10:00"}, duracion_s={"imagen": 70 * MIN})
        salto = AHORA + 30 * MIN
        datos.kev(self.red)
        acta = ejecutor.aplicar(cfg, tomar=self.s.tomar, pedir=self.red, correr=self.s.correr, reloj=self.reloj,
                                dormir=lambda n: None, local=lambda t: time.gmtime(t + (3600 if t >= salto else 0)),
                                escanear=lambda *a: {})
        (paso,) = acta["pasos"]
        nombre, ok, detalle = self.frena(paso)
        self.assertEqual((nombre, ok), ("cierre de la ventana", False))
        self.assertTrue(detalle.endswith("y quedan 1 h"), detalle)


class Estimacion(Tiempo):
    def estima(self, p, cfg=None):
        return ejecutor.estimar(cfg or self.cfg, self.db(), "principal", p)[0]

    def test_sin_antecedentes_el_valor_de_fabrica_de_cada_tipo(self):
        self.assertEqual(config.DURACION_S, {"imagen": 1200, "datos": 1800, "propia": 3600, "reinicio": 1800,
                                             "programa": 900})
        # Por servicio en los tipos que se aplican servicio por servicio; entero en el reinicio y en un programa.
        self.assertEqual({t: self.estima(pieza(t, 2)) for t in config.DURACION_S},
                         {"imagen": 2400, "datos": 3600, "propia": 7200, "reinicio": 1800, "programa": 900})
        cfg = self.config(duracion_s={"propia": 900})
        self.assertEqual((self.estima(pieza("propia", 2), cfg), self.estima(pieza("imagen"), cfg)), (1800, 1200))

    def test_sin_antecedentes_no_empieza_lo_que_no_entra(self):
        self.ahora = AHORA + 52 * MIN                    # 08:52: quedan 8 minutos; de fábrica, 20
        (paso,) = self.aplicar()["pasos"]
        nombre, ok, detalle = self.frena(paso)
        self.assertEqual((nombre, ok), ("cierre de la ventana", False))
        self.assertIn("el valor de fábrica", detalle)
        self.assertEqual(self.s.llamadas, [])

    def test_con_antecedentes_estima_por_lo_que_tardo(self):
        self.aplicar(presente=True)                      # 08:00: aplica la 16.16 y anota lo que tardó
        (d,) = estado.duraciones(self.db(), "principal", "imagen", 5)
        self.assertEqual((d["servicios"], d["resultado"]), (1, "hecho"))
        self.assertLess(d["segundos"], 5 * MIN)
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2)])
        self.ahora = AHORA + 52 * MIN                    # 08:52: quedan 8 minutos; con lo que tardó, más 5, entra
        (paso,) = self.aplicar()["pasos"]
        nombre, ok, detalle = self.frena(paso)
        self.assertEqual((paso["resultado"], nombre, ok), ("aplicada", "cierre de la ventana", True))
        self.assertIn("el más lento de los últimos 1 intentos", detalle)

    def test_un_antecedente_lento_frena_lo_que_la_fabrica_dejaria_pasar(self):
        estado.anotar_duracion(self.db(), "principal", "imagen", 1, 30 * MIN, "hecho", AHORA - DIA)
        self.ahora = AHORA + 16 * MIN                    # 08:16: quedan 44; estima 30 más la mitad: 45
        (paso,) = self.aplicar()["pasos"]
        self.assertEqual(self.frena(paso)[:2], ("cierre de la ventana", False))
        self.assertIn("estima 45 min", self.frena(paso)[2])

    def test_cuenta_el_mas_lento_de_los_ultimos_tres_por_servicio(self):
        db = self.db()
        for segundos in (5000, 60, 120, 90):             # el de 5000 ya no está entre los tres últimos
            estado.anotar_duracion(db, "principal", "imagen", 1, segundos, "hecho", AHORA)
        self.assertEqual(self.estima(pieza()), 120 + ejecutor.MARGEN_MIN_S)
        estado.anotar_duracion(db, "principal", "imagen", 2, 4000, "hecho", AHORA)      # 2000 por servicio
        self.assertEqual(self.estima(pieza(servicios=3)), 6000 + 3000)
        # Los de otro servidor o de otro tipo no cuentan.
        estado.anotar_duracion(db, "otro", "imagen", 1, 50000, "hecho", AHORA)
        estado.anotar_duracion(db, "principal", "datos", 1, 50000, "hecho", AHORA)
        self.assertEqual(self.estima(pieza()), 2000 + 1000)

    def test_si_ninguno_llego_a_aplicarse_cuenta_tambien_el_de_fabrica(self):
        db = self.db()
        estado.anotar_duracion(db, "principal", "imagen", 1, 5, "vuelto", AHORA)      # falló enseguida
        self.assertEqual(self.estima(pieza()), 1200)
        estado.anotar_duracion(db, "principal", "imagen", 1, 3000, "vuelto", AHORA)   # falló y volvió, lento
        self.assertEqual(self.estima(pieza()), 4500)
        estado.anotar_duracion(db, "principal", "imagen", 1, 60, "hecho", AHORA)
        self.assertEqual(self.estima(pieza()), 4500)                                  # la falla lenta sigue contando

    def test_lo_que_tarda_se_mide_con_un_reloj_que_no_salta(self):
        # Revisión de dev.4, hallazgo 1: un intento de 10 minutos y, en el medio, la hora vuelve atrás 500 segundos. Con
        # la hora mediría menos de 2 minutos: esa muestra no se guarda.
        self.lento(10 * MIN, salto=-500)
        self.assertEqual(self.aplicar(presente=True)["pasos"][0]["resultado"], "aplicada")
        self.assertEqual(estado.duraciones(self.db(), "principal", "imagen", 5), [])
        self.assertEqual(self.estima(pieza()), 1200)                                    # sigue el de fábrica
        # Sin salto, se guarda lo que midió el reloj monótono.
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2)])
        self.lento(10 * MIN)
        self.aplicar(presente=True)
        (d,) = estado.duraciones(self.db(), "principal", "imagen", 5)
        self.assertEqual(d["resultado"], "hecho")
        self.assertTrue(10 * MIN <= d["segundos"] < 11 * MIN, d["segundos"])

    def test_una_falla_se_divide_solo_por_los_servicios_que_recorrio(self):
        # Revisión de dev.4, hallazgo 2: falla el primero de tres servicios y vuelve atrás; tardó media hora. Esa media
        # hora es de uno solo: para los tres se estima el triple (más la mitad), no lo mismo.
        self.s = Maquina({f"web-{x}": f"ejemplo/web:1.2.3@{H3}" for x in "abc"})
        self.s.falla_verificar = {"web-a", "web-b", "web-c"}           # el primero que se aplique falla
        self.red.hub("ejemplo/web", [tag("1.2.4", VIEJA, H4), tag("1.2.3", VIEJA, H3)])
        self.lento(29 * MIN)
        (paso,) = self.aplicar(presente=True)["pasos"]
        self.assertEqual(paso["resultado"], "falló; quedó como estaba")
        (d,) = estado.duraciones(self.db(), "principal", "imagen", 5)
        self.assertEqual((d["resultado"], d["servicios"]), ("vuelto", 1))
        self.assertGreaterEqual(d["segundos"], 29 * MIN)
        base = d["segundos"] * 3
        self.assertEqual(self.estima(pieza(servicios=3)), base + base // 2)

    def test_una_falla_nunca_baja_lo_que_dijeron_las_aplicadas(self):
        # Revisión de dev.4, hallazgo 2: una aplicada de 40 minutos y después tres fallas de un minuto. Las fallas no
        # dicen cuánto tarda una aplicación entera: la estimación sigue en 40 más la mitad.
        db = self.db()
        estado.anotar_duracion(db, "principal", "imagen", 1, 40 * MIN, "hecho", AHORA)
        for _ in range(3):
            estado.anotar_duracion(db, "principal", "imagen", 1, MIN, "vuelto", AHORA)
        self.assertEqual(self.estima(pieza()), 60 * MIN)
        self.assertEqual(self.estima(pieza(servicios=2)), 120 * MIN)

    def test_lo_que_interrumpio_un_corte_no_se_anota(self):
        self.s.corte = ("despues", "db")
        with self.assertRaises(Corte):
            self.aplicar(presente=True)
        self.s.corte = None
        self.aplicar(presente=True)                      # se resuelve midiendo
        self.assertEqual(self.candidata()["estado"], "cerrada")
        self.assertEqual(estado.duraciones(self.db(), "principal", "imagen", 5), [])


class Tope(Tiempo):
    def imagenes(self):
        """Cuatro imágenes, cada una con su versión nueva."""
        self.s = Maquina({"db": f"postgres:16.15@{H}", "web": f"ejemplo/web:1.2.3@{H3}",
                          "uno": f"ejemplo/uno:1.0.0@{huella('1')}", "dos": f"ejemplo/dos:1.0.0@{huella('3')}"})
        self.red.hub("ejemplo/web", [tag("1.2.4", VIEJA, H4), tag("1.2.3", VIEJA, H3)])
        self.red.hub("ejemplo/uno", [tag("1.0.1", VIEJA, huella("2")), tag("1.0.0", VIEJA, huella("1"))])
        self.red.hub("ejemplo/dos", [tag("1.0.1", VIEJA, huella("4")), tag("1.0.0", VIEJA, huella("3"))])
        return {PG: IMAGEN, WEB: IMAGEN, UNO: IMAGEN, DOS: IMAGEN}

    def test_sin_declararlo_no_hay_tope_por_cantidad(self):
        cfg = self.config(componentes=self.imagenes())
        self.assertIsNone(cfg["max_por_ventana"])
        acta = self.aplicar(presente=True, cfg=cfg)
        self.assertEqual([p["resultado"] for p in acta["pasos"]], ["aplicada"] * 4)

    def test_declarado_vale_para_todo_menos_el_reinicio(self):
        self.s = Maquina({"db": f"postgres:16.15@{H}", "web": f"ejemplo/web:1.2.3@{H3}"})
        cfg = self.con_reinicio(componentes={PG: IMAGEN, WEB: IMAGEN}, max_por_ventana=1)
        self.red.hub("library/postgres", [tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        self.red.hub("ejemplo/web", [tag("1.2.4", VIEJA, H4), tag("1.2.3", VIEJA, H3)])
        acta = self.aplicar(presente=True, cfg=cfg)
        self.assertEqual([(p["pieza"], p["resultado"]) for p in acta["pasos"]],
                         [(WEB, "aplicada"), (PG, "bloqueada"), ("sistema", "aplicada")])
        self.assertEqual(acta["pasos"][1]["compuertas"], [("tope de la ventana", False, "ya se aplicaron 1")])
        self.assertEqual(estado.ventana(self.db(), "2027-01-15")["aplicadas"], 1)         # el reinicio no cuenta


class Configuracion(Unico):
    def test_duracion_s_por_tipo_y_el_tope_opcional(self):
        self.assertEqual((self.cfg["max_por_ventana"], self.cfg["duracion_s"]), (None, config.DURACION_S))
        cfg = self.config(max_por_ventana=2, duracion_s={"datos": 600})
        self.assertEqual((cfg["max_por_ventana"], cfg["duracion_s"]["datos"], cfg["duracion_s"]["imagen"]), (2, 600, 1200))
        for mal in ({"duracion_s": {"formatear": 600}}, {"duracion_s": {"imagen": 59}}, {"duracion_s": {"imagen": 86401}},
                    {"duracion_s": {"imagen": "1200"}}, {"duracion_s": {"imagen": True}}, {"duracion_s": [1200]},
                    {"max_por_ventana": 0}, {"max_por_ventana": 21}):
            with self.assertRaises(config.ConfigError, msg=mal):
                self.config(**mal)

    def test_el_ejemplo_no_declara_el_tope(self):
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ejemplo", "vigia.json")
        with open(ruta, encoding="utf-8") as f:
            crudo = json.load(f)
        self.assertNotIn("max_por_ventana", crudo)
        self.assertEqual(config.cargar(ruta)["duracion_s"], config.DURACION_S)

    def test_un_estado_viejo_suma_la_tabla_sin_perder_nada(self):
        os.makedirs(self.cfg["estado_dir"], exist_ok=True)
        viejo = sqlite3.connect(os.path.join(self.cfg["estado_dir"], "vigia.sqlite3"))
        viejo.executescript(estado._ESQUEMA.split("CREATE TABLE IF NOT EXISTS duraciones")[0])
        viejo.execute("INSERT INTO marcas (clave, desde) VALUES ('vieja', 1)")
        viejo.commit()
        viejo.close()
        db = self.db()
        self.assertEqual(estado.marcas_con(db, "vieja"), {"": 1})
        self.assertEqual(estado.duraciones(db, "principal", "imagen", 3), [])
        self.assertIn("duraciones_por_tipo", {f["name"] for f in db.execute("PRAGMA index_list(duraciones)")})
        # Sin antecedentes, estima el valor de fábrica.
        self.assertEqual(ejecutor.estimar(self.cfg, db, "principal", pieza())[0], 1200)


if __name__ == "__main__":
    unittest.main()
