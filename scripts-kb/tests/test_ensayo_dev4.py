"""0.1.0-dev.4: el ensayo de una corrida llega a la tarjeta de su aplicación y a la aplicación misma. Sin motor.

Lo que se vio en una instancia de prueba (datos inventados acá): un script con el contrato común de ensayo y aplicación imprime
en el ensayo la propuesta y `huella: <hex>`, y para escribir pide `--aplicar --huella <hex>`. `--huella` es un flag reservado
(el modelo no lo escribe) y ninguna herramienta lo ponía: `script_aplicar` y `script_operacion` no podían escribir con ese
script. La tarjeta mostraba solo los argumentos crudos, con rutas del temporal del servidor. Fija:

  - el ensayo de una corrida queda guardado; la tarjeta de la MISMA corrida (mismo script, args y archivos) muestra primero lo
    que mostró el ensayo, sin la línea de la huella ni la de «para aplicar … --huella», y la corrida al final, con la carpeta del
    turno nombrada así;
  - la aplicación lleva la huella del ensayo; la huella de la tarjeta la ata (si el ensayo cambia, la tarjeta es otra);
  - si un archivo de los argumentos cambia después del ensayo, no hay ensayo para esa corrida (la tarjeta sale sin él y sin
    huella: el script no escribe) y la huella de la tarjeta es otra (la aprobada antes no aplica);
  - un archivo que deja el propio ensayo cuenta como quedó; el ensayo se gasta al aplicar; un ensayo que falla no queda;
  - los errores dicen el único camino: `--huella` y `--aplicar` los pone la herramienta; una operación que no escribe nombra
    la que sí; un «invalid choice» dice que el verbo va primero.

    python -m unittest -v tests.test_ensayo_dev4
"""
import asyncio
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
paquete = ModuleType("scripts_kb_prueba")
paquete.__path__ = [str(BASE / "plugin" / "scripts_kb")]
sys.modules.setdefault("scripts_kb_prueba", paquete)
contrato = importlib.import_module("scripts_kb_prueba.contrato")
motor = importlib.import_module("scripts_kb_prueba.motor")
ejecutor = importlib.import_module("scripts_kb_prueba.ejecutor")
ensayos = importlib.import_module("scripts_kb_prueba.ensayos")
operaciones = importlib.import_module("scripts_kb_prueba.operaciones")

SCRIPT = "apps/local/gastos/lote_gastos.py"
H = "ab" * 32


def correr(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    def setUp(self):
        ensayos._GUARDADOS.clear()
        self.addCleanup(ensayos._GUARDADOS.clear)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raiz = Path(self.tmp.name) / "ws"
        archivo = self.raiz / "repo-a" / SCRIPT
        archivo.parent.mkdir(parents=True)
        archivo.write_text("print('hola')\n")
        (archivo.parent / "bot.json").write_text(json.dumps({"schema": 1, "scripts": {
            "lote_gastos.py": {"aplicar": "--aplicar", "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"]}}}))
        (self.raiz / "repo-a" / ".git").mkdir()
        (self.raiz / "repo-a" / ".git" / "HEAD").write_text("a" * 40)
        self.turno = Path(self.tmp.name) / "toolbelt-turno-x1"
        (self.turno / "lote-L1-trabajo").mkdir(parents=True)
        self.propuesta = self.turno / "lote-L1-trabajo" / "propuesta.json"
        self.propuesta.write_text('{"comprobantes": [{"monto": 100}]}')
        self.cfg = {"ejecutor": {"habilitado": True}, "operacion": {"habilitado": True}, "lote": {"habilitado": True}}
        self.catalogo = {"operaciones": {
            "gastos_ensayo": {"script": ["repo-a", SCRIPT], "recibe_lote": True},
            "gastos_escribir": {"script": ["repo-a", SCRIPT], "escribe": True, "aplicar": "--aplicar",
                                "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"], "destinos": []}}}
        self.corridas, self.aprobado, self.huella_ensayo, self.deja = [], "", H, None
        self.rc, self.durante, self.salida_larga, self.otra_propuesta = 0, None, False, False
        self.ctx = NS(user=NS(login="ana"), canal="matrix", trabajo_tmp=str(self.turno))

        async def correr_script(ctx, repo, script, argv, aplicar, deps=(), credenciales=None, destinos=None,
                                entorno=None):
            self.corridas.append(list(argv))
            if "--aplicar" in argv:
                return 0, "Cargado."
            if self.deja:
                self.deja.write_text("plan")
            if self.durante:
                self.durante()
            if self.salida_larga:
                return self.rc, "Comprobante: " + "z" * 4000 + "\n"
            salida = ("Comprobante 1: Ferretería Ejemplo, $ " + ("200,00" if self.otra_propuesta else "100,00") + "\n"
                      + (f"ENSAYO: no escribi nada. Para aplicar, el mismo comando con --apply --huella {self.huella_ensayo}\n"
                         f"huella: {self.huella_ensayo}\n" if self.huella_ensayo else ""))
            return self.rc, salida

        async def sincronizar(ctx, repo):
            return self.raiz / repo

        for nombre, valor in {
            "config_funcion": lambda n: self.cfg, "catalogo": lambda: self.catalogo,
            "sesion_nominal": lambda ctx: True, "raiz_clon": lambda ctx: self.raiz, "repos_de": lambda ctx: ["repo-a"],
            "carpeta_del_turno": lambda ctx: self.turno, "correr_script": correr_script, "auditar": lambda *a, **k: None,
            "sincronizar": sincronizar, "consumir_aprobacion": lambda ctx, tool, args: self.aprobado,
        }.items():
            p = patch.object(motor, nombre, valor)
            p.start()
            self.addCleanup(p.stop)
        self.args = {"repo": "repo-a", "script": SCRIPT, "args": ["preparar", "--propuesta", str(self.propuesta)]}
        self.pasos = {"pasos": [{"operacion": "gastos_escribir", "args": self.args["args"]}]}


class ScriptAplicar(Base):
    def test_la_tarjeta_muestra_el_ensayo_primero_y_la_aplicacion_lleva_su_huella(self):
        r = correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertIn("script_aplicar con estos MISMOS repo, script y args", r["nota"])
        titulo, cuerpo = correr(ejecutor.resumen(self.ctx, self.args, False))
        self.assertTrue(cuerpo.startswith("Lo que mostró el ensayo:\n```\nComprobante 1: Ferretería Ejemplo"), cuerpo)
        self.assertNotIn("huella: ", cuerpo.split("Corrida:")[0], "la línea de la huella no se muestra")
        self.assertNotIn("ENSAYO:", cuerpo, "ni la de «el mismo comando con --huella»: eso lo pone la herramienta")
        corrida = cuerpo.split("\n\nCorrida: ", 1)[1]
        self.assertEqual(corrida, f"repo-a/{SCRIPT} preparar --propuesta (carpeta del turno)/lote-L1-trabajo/propuesta.json "
                                  f"--huella {H} --aplicar")
        self.assertNotIn(str(self.turno), cuerpo, "la ruta del servidor no se muestra")
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertEqual(self.corridas[-1], ["preparar", "--propuesta", str(self.propuesta), "--huella", H, "--aplicar"])
        self.assertEqual(ensayos._GUARDADOS["ana"], {}, "se gasta al aplicar")

    def test_la_huella_de_la_tarjeta_ata_la_del_ensayo(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        h1 = correr(ejecutor.huella(self.ctx, self.args))
        self.huella_ensayo = "cd" * 32
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertNotEqual(correr(ejecutor.huella(self.ctx, self.args)), h1)
        self.aprobado = h1
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertFalse(any("--aplicar" in c for c in self.corridas))

    def test_si_el_archivo_cambia_despues_del_ensayo_no_hay_ensayo_ni_vale_lo_aprobado(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        self.propuesta.write_text('{"comprobantes": [{"monto": 999}]}')
        titulo, cuerpo = correr(ejecutor.resumen(self.ctx, self.args, False))
        self.assertNotIn("Lo que mostró el ensayo", cuerpo)
        self.assertNotIn("--huella", cuerpo)
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertFalse(any("--aplicar" in c for c in self.corridas))

    def test_un_archivo_que_deja_el_ensayo_cuenta_como_quedo(self):
        plan = self.turno / "plan.json"
        self.deja = plan
        args = dict(self.args, args=self.args["args"] + ["--json", str(plan)])
        correr(ejecutor.ensayar(self.ctx, args))
        self.assertIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, args, False))[1])

    def test_un_ensayo_que_falla_no_queda(self):
        self.rc = 1
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertNotIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, self.args, False))[1])

    def test_dos_huellas_distintas_no_dan_ninguna(self):
        self.assertEqual(ensayos.huella_de_salida(f"huella: {H}\nhuella: {'cd' * 32}\n"), "")
        self.assertEqual(ensayos.huella_de_salida(f"nombre huella: {H}\n"), "")
        self.assertEqual(ensayos.huella_de_salida(f"huella: {H}\nhuella: {H.upper()}\n"), H)

    def test_un_ensayo_largo_no_se_recorta_ni_hay_tarjeta(self):
        with self.assertRaises(contrato.TarjetaLarga) as e:
            contrato.resumen("repo-a", SCRIPT, ["--id", "7"], "--aplicar", ensayo={"salida": "x" * 5000})
        self.assertIn("partí la corrida", str(e.exception))
        # por la herramienta, como «no entra» (sin el motor, un ValueError con el mismo texto), nunca como un cambio
        self.salida_larga = True
        correr(ejecutor.ensayar(self.ctx, self.args))
        with self.assertRaises(ValueError) as e:
            correr(ejecutor.resumen(self.ctx, self.args, False))
        self.assertIn("partí la corrida", str(e.exception))

    def test_lo_invisible_del_ensayo_se_ve_escrito(self):
        cuerpo = contrato.resumen("repo-a", SCRIPT, [], "--aplicar", ensayo={"salida": "monto‮001\n````\nfin\r"})[1]
        self.assertIn("monto\\u202e001", cuerpo)
        self.assertTrue(cuerpo.startswith("Lo que mostró el ensayo:\n`````\n"), cuerpo)


class LoQueSeñalóAstra(Base):
    """Primera pasada de Astra sobre dev.4."""

    def test_la_entrada_que_cambia_durante_el_ensayo_no_deja_ensayo(self):
        # el ensayo leyó $100; antes de medir al final la propuesta ya dice $900: no se guarda ese texto bajo la clave de $900
        self.durante = lambda: self.propuesta.write_text('{"comprobantes": [{"monto": 900}]}')
        r = correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertIn("no quedó como ensayo de esta corrida", r["nota"])
        self.assertNotIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, self.args, False))[1])

    def test_una_dependencia_que_cambia_deja_la_corrida_sin_ensayo(self):
        (self.raiz / "repo-comun" / ".git").mkdir(parents=True)
        (self.raiz / "repo-comun" / ".git" / "HEAD").write_text("c" * 40)
        self.cfg["ejecutor"]["dependencias"] = ["repo-comun"]
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, self.args, False))[1])
        (self.raiz / "repo-comun" / ".git" / "HEAD").write_text("d" * 40)
        self.assertNotIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, self.args, False))[1])

    def test_lo_que_recibe_el_script_entra_en_la_clave(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.catalogo["operaciones"]["gastos_escribir"]["destinos"] = ["tablero.ejemplo.test:443"]
        cuerpo = correr(operaciones.resumen_operacion(self.ctx, self.pasos, False))[1]
        self.assertNotIn("Lo que mostró el ensayo", cuerpo, "otro destino: no es la corrida que se ensayó")

    def test_la_tarjeta_que_espera_conserva_su_ensayo(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        h = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.resumen(self.ctx, self.args, False))         # la tarjeta se mostró
        for n in range(ensayos.TOPE_POR_PERSONA + 3):                # muchos ensayos después
            correr(ejecutor.ensayar(self.ctx, dict(self.args, args=["preparar", "--id", str(n)])))
        with patch.object(ensayos.time, "time", lambda: 10 ** 12):    # y mucho tiempo después
            self.assertEqual(correr(ejecutor.huella(self.ctx, self.args)), h)
            self.aprobado = h
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertEqual(self.corridas[-1][-3:], ["--huella", H, "--aplicar"])

    def test_solo_se_saca_la_linea_de_una_huella_de_verdad(self):
        texto = ensayos.texto_para_tarjeta(f"Huella: pendiente de revisión manual\nhuella: {H}\nENSAYO: otra cosa --huella x\n")
        self.assertIn("Huella: pendiente de revisión manual", texto)
        self.assertIn("ENSAYO: otra cosa --huella x", texto)
        self.assertNotIn(H, texto)

    def test_un_ensayo_recortado_no_se_muestra_como_entero(self):
        ensayos.guardar("ana", "k", "y" * (ensayos.SALIDA_MAX + 10), 0)
        with self.assertRaises(contrato.TarjetaLarga):
            contrato.resumen("repo-a", SCRIPT, [], "--aplicar", ensayo=ensayos.buscar("ana", "k"))

    def test_la_tarjeta_terminada_entra_en_el_tope(self):
        for n in (100, 1500, 2600, 2900, 3100):
            for emoji in ("", "🧾"):
                with self.subTest(n=n, emoji=emoji):
                    salida = (emoji + "z") * (n // 2) if emoji else "z" * n
                    try:
                        cuerpo = contrato.resumen("repo-a", SCRIPT, ["--id", "7"], "--aplicar",
                                                  ensayo={"salida": salida, "recortada": False})[1]
                    except contrato.TarjetaLarga:
                        self.assertGreater(n, 1500, "uno chico entra")
                        continue
                    self.assertLessEqual(ensayos.largo(cuerpo), contrato.CUERPO_TARJETA_MAX)
                    self.assertTrue(cuerpo.endswith("Corrida: repo-a/" + SCRIPT + " --id 7 --aplicar"))

    def test_si_el_ensayo_mostrado_se_pierde_lo_aprobado_no_aplica(self):
        # un script sin huella propia: sin la identidad del ensayo en la huella, tras un reinicio la tarjeta seguía valiendo
        self.huella_ensayo = ""
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertIn("Lo que mostró el ensayo", correr(ejecutor.resumen(self.ctx, self.args, False))[1])
        self.aprobado = correr(ejecutor.huella(self.ctx, self.args))
        ensayos._GUARDADOS.clear()                                    # un reinicio
        with self.assertRaises(contrato.ContratoError):
            correr(ejecutor.aplicar(self.ctx, self.args))
        self.assertFalse(any("--aplicar" in c for c in self.corridas))

    def test_reensayar_lo_mismo_no_desfija_y_un_reensayo_que_falla_no_borra(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        h = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.resumen(self.ctx, self.args, False))          # la tarjeta espera
        correr(ejecutor.ensayar(self.ctx, self.args))                 # el mismo ensayo otra vez
        self.rc = 1
        correr(ejecutor.ensayar(self.ctx, self.args))                 # y uno que falla
        self.rc = 0
        with patch.object(ensayos.time, "time", lambda: 10 ** 12):
            self.assertEqual(correr(ejecutor.huella(self.ctx, self.args)), h)

    def test_un_reensayo_que_solo_cambia_despues_del_tope_no_conserva_el_fijado(self):
        ensayos.guardar("ana", "k", "a" * ensayos.SALIDA_MAX, 0)
        ensayos.fijar("ana", "k")
        antes = ensayos.identidad(ensayos.buscar("ana", "k"))
        ensayos.guardar("ana", "k", "a" * ensayos.SALIDA_MAX + "\nuna línea más", 0)
        self.assertNotEqual(ensayos.identidad(ensayos.buscar("ana", "k")), antes)
        self.assertTrue(ensayos.buscar("ana", "k")["recortada"])

    def test_un_reensayo_que_muestra_otra_cosa_deja_la_tarjeta_vieja_sin_valor(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        h = correr(ejecutor.huella(self.ctx, self.args))
        correr(ejecutor.resumen(self.ctx, self.args, False))
        self.otra_propuesta = True
        correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertNotEqual(correr(ejecutor.huella(self.ctx, self.args)), h)


class ScriptOperacion(Base):
    def test_cada_paso_se_vuelve_a_medir_antes_de_correr(self):
        # el paso 1 cambia la entrada del paso 2: el paso 2 no corre con algo distinto de lo aprobado
        otra = self.turno / "lote-L1-trabajo" / "otra.json"
        otra.write_text("{}")
        pasos = {"pasos": [{"operacion": "gastos_escribir", "args": ["preparar", "--propuesta", str(self.propuesta)]},
                           {"operacion": "gastos_escribir", "args": ["preparar", "--propuesta", str(otra)]}]}
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, pasos))
        real = motor.correr_script

        async def pisa(ctx, repo, script, argv, aplicar, deps=(), **kw):
            otra.write_text('{"cambiado": true}')
            return await real(ctx, repo, script, argv, aplicar, deps, **kw)
        with patch.object(motor, "correr_script", pisa), self.assertRaises(operaciones.OperacionError) as e:
            correr(operaciones.aplicar_operacion(self.ctx, pasos))
        self.assertIn("cambió después de la tarjeta", str(e.exception))
        self.assertIn("quedaron hechos: «gastos_escribir»", str(e.exception))
        self.assertEqual(len([c for c in self.corridas if "--aplicar" in c]), 1)

    def test_el_primer_paso_tambien_se_vuelve_a_medir(self):
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, self.pasos))
        real = operaciones._paso
        veces = []

        async def cambia_al_medir(ctx, cfg, raiz, paso, n):
            veces.append(n)
            if len(veces) == 2:                       # entre la preparación y la corrida del paso 1
                self.propuesta.write_text('{"comprobantes": [{"monto": 999}]}')
            return await real(ctx, cfg, raiz, paso, n)
        with patch.object(operaciones, "_paso", cambia_al_medir), self.assertRaises(operaciones.OperacionError) as e:
            correr(operaciones.aplicar_operacion(self.ctx, self.pasos))
        self.assertIn("no llegó a correr", e.exception.publico)
        self.assertFalse(any("--aplicar" in c for c in self.corridas))

    def test_un_error_al_volver_a_medir_dice_lo_que_quedo_hecho(self):
        otra = self.turno / "lote-L1-trabajo" / "otra.json"
        otra.write_text("{}")
        pasos = {"pasos": [{"operacion": "gastos_escribir", "args": ["preparar", "--propuesta", str(self.propuesta)]},
                           {"operacion": "gastos_escribir", "args": ["preparar", "--propuesta", str(otra)]}]}
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, pasos))
        real = operaciones._paso

        async def falla_en_el_segundo(ctx, cfg, raiz, paso, n):
            if n == 2 and any("--aplicar" in c for c in self.corridas):
                raise OSError("disco")
            return await real(ctx, cfg, raiz, paso, n)
        with patch.object(operaciones, "_paso", falla_en_el_segundo), self.assertRaises(operaciones.OperacionError) as e:
            correr(operaciones.aplicar_operacion(self.ctx, pasos))
        self.assertIn("Quedaron hechos: «gastos_escribir»", e.exception.publico)
        self.assertIn("no llegó a correr", e.exception.publico)

    def test_dos_pasos_con_el_mismo_ensayo_no_tienen_tarjeta(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        dos = {"pasos": self.pasos["pasos"] * 2}
        with self.assertRaises(operaciones.OperacionError):
            correr(operaciones.huella_operacion(self.ctx, dos))

    def test_si_los_ensayos_no_entran_no_hay_tarjeta(self):
        self.salida_larga = True
        correr(ejecutor.ensayar(self.ctx, self.args))
        with self.assertRaises(ValueError) as e:
            correr(operaciones.resumen_operacion(self.ctx, self.pasos, False))
        self.assertIn("partí la corrida", str(e.exception))

    def test_el_ensayo_de_script_ensayar_vale_para_la_operacion_de_escritura(self):
        correr(ejecutor.ensayar(self.ctx, self.args))
        titulo, cuerpo = correr(operaciones.resumen_operacion(self.ctx, self.pasos, False))
        self.assertTrue(cuerpo.startswith("Lo que mostró el ensayo:\n```\nComprobante 1"), cuerpo)
        self.assertIn(f"(carpeta del turno)/lote-L1-trabajo/propuesta.json --huella {H} --aplicar", cuerpo)
        self.aprobado = correr(operaciones.huella_operacion(self.ctx, self.pasos))
        correr(operaciones.aplicar_operacion(self.ctx, self.pasos))
        self.assertEqual(self.corridas[-1], ["preparar", "--propuesta", str(self.propuesta), "--huella", H, "--aplicar"])

    def test_sin_ensayo_sale_como_antes(self):
        titulo, cuerpo = correr(operaciones.resumen_operacion(self.ctx, self.pasos, False))
        self.assertTrue(cuerpo.startswith("1. repo-a/"), cuerpo)
        self.assertNotIn("--huella", cuerpo)


class ElCaminoDeEscritura(Base):
    def test_huella_y_aplicar_los_pone_la_herramienta(self):
        for flag in ("--huella", "--aplicar", "--apply"):
            with self.subTest(flag=flag), self.assertRaises(contrato.ContratoError) as e:
                correr(ejecutor.ensayar(self.ctx, dict(self.args, args=self.args["args"] + [flag, H])))
            self.assertIn("los MISMOS repo, script y args del ensayo", str(e.exception))
            self.assertIn("la huella del ensayo los pone la herramienta", str(e.exception))

    def test_una_operacion_que_no_escribe_nombra_la_que_si(self):
        pasos = {"pasos": [{"operacion": "gastos_ensayo", "args": self.args["args"]}]}
        with self.assertRaises(operaciones.OperacionError) as e:
            correr(operaciones.huella_operacion(self.ctx, pasos))
        self.assertIn("script_operacion con «gastos_escribir», con args tales que la corrida sea la MISMA del ensayo",
                      str(e.exception))

    def test_sin_el_verbo_lo_dice(self):
        async def invalid(ctx, repo, script, argv, aplicar, deps=(), **kw):
            return 2, "lote_gastos.py: error: argument verbo: invalid choice: '/tmp/x/propuesta.json'"
        with patch.object(motor, "correr_script", invalid):
            r = correr(ejecutor.ensayar(self.ctx, self.args))
        self.assertTrue(r["salida"].startswith(ejecutor.SIN_VERBO), r["salida"])


if __name__ == "__main__":
    unittest.main()
