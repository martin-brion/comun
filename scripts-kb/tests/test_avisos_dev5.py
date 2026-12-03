"""0.1.0-dev.5: el aviso de una tarea de un repo del baseline llega a una sala de flujo de otra carpeta, si el owner la aprobó. Sin motor.

Lo que se vio en una instancia de prueba (datos inventados acá): tres reglas, razonables de a una, se cerraban entre sí. Una tarea se
declara solo en un repo del baseline; su aviso salía solo a una sala de flujo de su misma carpeta; y una sala de flujo nunca tiene como
carpeta un repo del baseline. Resultado: la tarea corría y su aviso no tenía dónde salir; con una sala de otra carpeta, dejaba de correr.
La regla de la misma carpeta cuida que el aviso no llegue a quien no lee el repo de la tarea, y el baseline lo lee todo el que usa el
bot. Fija:

  - una tarea de un repo del baseline con `aviso.sala` de una sala de flujo activa de otra carpeta, aprobada en `salas`: corre, y su
    aviso sale una vez en esa sala;
  - la misma sala sin estar en `salas` de la aprobación: no corre y el owner recibe el motivo una vez;
  - una sala que no es una sala de flujo activa: no corre, con su motivo;
  - una tarea de un repo que no es del baseline, con una sala de otra carpeta: sigue rechazada; con una de su carpeta, corre;
  - sin `baseline` (como antes de la dev.5), la regla de siempre;
  - el reloj pasa como baseline los repos que devolvió el motor (`tareas_declaradas` solo devuelve repos del baseline).

    python -m unittest -v tests.test_avisos_dev5
"""
import asyncio
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType
import unittest

BASE = Path(__file__).resolve().parents[1]
paquete = ModuleType("scripts_kb_prueba")
paquete.__path__ = [str(BASE / "plugin" / "scripts_kb")]
sys.modules.setdefault("scripts_kb_prueba", paquete)
tareas = importlib.import_module("scripts_kb_prueba.tareas")
fondo = importlib.import_module("scripts_kb_prueba.fondo")

DECL = {"kb-comun": {"facturas": {"script": "apps/local/rendiciones/facturas.py", "args": ["--pendientes"], "cada_min": 60,
                                  "aviso": {"sala": "administracion"}, "activa": True}}}
APROB = {"kb-comun/facturas": {"script": ["kb-comun", "apps/local/rendiciones/facturas.py"], "args": ["--pendientes"],
                               "credenciales": ["ODOO_LOGIN"], "salas": ["administracion"], "cada_min_minimo": 30}}
SALAS = {"administracion": "area-admin", "general": "kb-comun-registros"}


def copia(d):
    return json.loads(json.dumps(d))


class Planificar(unittest.TestCase):
    def test_el_aviso_operativo_no_copia_argumentos_ni_nombres_invalidos(self):
        declaradas = copia(DECL)
        declaradas["kb-comun"]["facturas"]["args"] = ["--target=VALOR_SINTETICO"]
        corren, rechazadas = tareas.planificar(declaradas, APROB, SALAS)
        self.assertEqual(corren, [])
        aviso = tareas.aviso_de_rechazo(*rechazadas[0])
        self.assertIn("argumento reservado", aviso)
        self.assertNotIn("VALOR_SINTETICO", aviso)
        self.assertNotIn("texto libre", tareas.aviso_de_rechazo("kb-comun/texto libre", "declaración inválida"))

    def test_del_baseline_avisa_en_una_sala_aprobada_de_otra_carpeta(self):
        corren, rechazadas = tareas.planificar(DECL, APROB, SALAS, baseline={"kb-comun"})
        self.assertEqual(rechazadas, [])
        self.assertEqual([(t["clave"], t["sala"]) for t in corren], [("kb-comun/facturas", "administracion")])

    def test_el_baseline_se_compara_sin_mayusculas(self):
        self.assertEqual(len(tareas.planificar(DECL, APROB, SALAS, baseline=["KB-Comun"])[0]), 1)

    def test_sin_estar_en_salas_de_la_aprobacion_no_corre(self):
        a = copia(APROB)
        a["kb-comun/facturas"]["salas"] = ["general"]
        corren, rechazadas = tareas.planificar(DECL, a, SALAS, baseline={"kb-comun"})
        self.assertEqual(corren, [])
        self.assertEqual(rechazadas, [("kb-comun/facturas",
                                       "la sala «administracion» no está entre las salas aprobadas para la tarea: no corre")])

    def test_una_sala_que_no_es_de_flujo_activa_no_corre(self):
        corren, rechazadas = tareas.planificar(DECL, APROB, {"general": "kb-comun-registros"}, baseline={"kb-comun"})
        self.assertEqual(corren, [])
        self.assertEqual(rechazadas[0][1], "la sala «administracion» no es una sala de flujo activa: no corre")

    def test_fuera_del_baseline_sigue_la_regla_de_la_misma_carpeta(self):
        corren, rechazadas = tareas.planificar(DECL, APROB, SALAS, baseline={"otro-repo"})
        self.assertEqual(corren, [])
        self.assertEqual(rechazadas[0][1], "la sala «administracion» no es una sala de kb-comun, y kb-comun no es del baseline: "
                                           "no corre")
        corren, _ = tareas.planificar(DECL, APROB, {"administracion": "kb-comun"}, baseline=set())
        self.assertEqual(len(corren), 1, "con una sala de su misma carpeta, corre")

    def test_sin_baseline_la_regla_de_siempre(self):
        self.assertEqual(tareas.planificar(DECL, APROB, SALAS)[0], [])
        self.assertEqual(len(tareas.planificar(DECL, APROB, {"administracion": "kb-comun"})[0]), 1)

    def test_sin_sala_declarada_corre_sin_avisar_como_siempre(self):
        d = copia(DECL)
        d["kb-comun"]["facturas"]["aviso"] = {}
        corren, rechazadas = tareas.planificar(d, APROB, {}, baseline={"kb-comun"})
        self.assertEqual((len(corren), corren[0]["sala"], rechazadas), (1, "", []))


class Reloj(unittest.TestCase):
    def armar(self, aprob=APROB):
        self.publicado, self.owner, self.corridas = [], [], []

        async def declaradas(repos):
            return DECL                         # el motor devuelve solo repos del baseline

        async def correr_tarea(tarea, archivo):
            self.corridas.append(tarea["clave"])
            archivo.write_text(json.dumps({"avisos": [{"clave": "f-1", "texto": "Hay 2 facturas sin rendir."}]}), encoding="utf-8")
            return 0, "", []

        async def publicar(destino, texto, clave):
            self.publicado.append((destino, texto))

        return fondo.Sondeo(leer_cfg=lambda: {"habilitado": True, "aprobadas": aprob}, leer_declaradas=declaradas,
                            salas=lambda: dict(SALAS), correr=correr_tarea, publicar=publicar, reloj=lambda: 1_000_000,
                            avisar_owner=self.owner.append, estado=fondo.Estado())

    def test_corre_y_su_aviso_sale_una_vez_en_la_sala_de_otra_carpeta(self):
        s = self.armar()
        asyncio.run(s.consultar())
        asyncio.run(s.consultar())
        self.assertEqual(self.corridas, ["kb-comun/facturas"])
        self.assertEqual(self.publicado, [(("sala", "administracion"), "Hay 2 facturas sin rendir.")])
        self.assertEqual(self.owner, [])

    def test_sin_aprobar_la_sala_no_corre_y_el_owner_lo_sabe_una_vez(self):
        a = copia(APROB)
        a["kb-comun/facturas"]["salas"] = []
        s = self.armar(a)
        asyncio.run(s.consultar())
        asyncio.run(s.consultar())
        self.assertEqual((self.corridas, self.publicado), ([], []))
        self.assertEqual(self.owner, ["Tarea kb-comun/facturas: la sala «administracion» no está entre las salas aprobadas para "
                                      "la tarea: no corre."])


if __name__ == "__main__":
    unittest.main()
