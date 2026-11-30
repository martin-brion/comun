"""plugins.outlook.fuente: el proveedor `outlook` de `archivo.fuente/1` (CONTRATO §2.3): censo y marcas por `mail`, el
censo de otro equipo por el transporte, el cliente abierto con `tasklist`, y sus dos plantillas de PowerShell."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, extensiones as ext, plantillas, puntos, transporte  # noqa: E402
from archivo.errores import ConfigError, NoAplica  # noqa: E402
from archivo.plugins.outlook import fuente  # noqa: E402
from test_plugin_ad import CONFIG, TransporteFalso, instalar  # noqa: E402

PLANTILLAS = ("censo_carpetas_remoto", "censo_carpetas_usuario")
OUTLOOK = {"proceso": "CLIENTE", "pc": {"tarea_carpeta": "\\Ejemplo\\", "tarea_censo": "Ejemplo-Censo",
                                        "carpeta_censo": "Ejemplo\\foto"}}


class TransporteEquipo(TransporteFalso):
    """El transporte falso con `equipo`: anota el equipo, el nombre y el texto del script armado y sus argumentos."""

    def __init__(self, *respuestas):
        super().__init__()
        self.por_equipo = list(respuestas)
        self.equipos = []

    def equipo(self, equipo, script, *args):
        ruta = Path(script)
        self.equipos.append({"equipo": equipo, "script": ruta.name, "texto": ruta.read_text("utf-8"), "args": args})
        return self.por_equipo.pop(0) if self.por_equipo else ("{}", None)


def instalar_fuente(caso, transp=None, **extra):
    return instalar(caso, transp or TransporteEquipo(), **dict({"outlook": OUTLOOK, "proveedores": {"fuente": ["outlook"]}},
                                                                **extra))


class Validacion(unittest.TestCase):
    def setUp(self):
        instalar_fuente(self)

    def test_valida_como_proveedor_de_fuente(self):
        (nombre, prov), = puntos.proveedores("fuente")
        self.assertEqual(nombre, "outlook")
        self.assertEqual(prov.capacidades, frozenset({"censo", "marcas", "censo_remoto", "cliente_abierto"}))
        ext.cargar_incluidos()
        self.assertEqual([d for d in ext.diagnosticos() if "fuente/1/outlook" in d], [])

    def test_primero_con_cliente_abierto(self):
        self.assertIs(puntos.primero_con("fuente", "cliente_abierto"), fuente)
        self.assertIsNone(puntos.primero_con("fuente", "parsear"))

    def test_importar_el_modulo_no_importa_mail_ni_usa_el_transporte(self):
        raiz = os.path.dirname(AQUI)
        codigo = (f"import sys; sys.path.insert(0, {raiz!r}); import archivo.plugins.outlook.fuente; "
                  "assert not any(m == 'mail' or m.startswith('mail.') for m in sys.modules), sorted(sys.modules)")
        p = subprocess.run([sys.executable, "-I", "-B", "-c", codigo], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)


class CensoYMarcas(unittest.TestCase):
    def setUp(self):
        instalar_fuente(self)

    def test_censo_va_a_lectura_arbol(self):
        with mock.patch("mail.outlook.lectura.arbol", return_value=[{"store": "uno"}]) as arbol:
            self.assertEqual(fuente.censo("copia.pst", clases=True, casilla="uno@ejemplo.test"), [{"store": "uno"}])
        arbol.assert_called_once_with(pst="copia.pst", clases=True, casilla="uno@ejemplo.test")

    def test_censo_sin_origen_es_el_perfil_abierto(self):
        with mock.patch("mail.outlook.lectura.arbol", return_value=[]) as arbol:
            fuente.censo(todas=True)
        arbol.assert_called_once_with(pst=None, todas=True)

    def test_marcas_va_a_lectura_marcas(self):
        with mock.patch("mail.outlook.lectura.marcas", return_value=[{"sensitivity": 2}]) as marcas:
            self.assertEqual(fuente.marcas("copia.pst", hasta="2026-01-15T00:00:00Z", remitentes=["a@ejemplo.test"]),
                             [{"sensitivity": 2}])
        marcas.assert_called_once_with(pst="copia.pst", hasta="2026-01-15T00:00:00Z", remitentes=["a@ejemplo.test"])


class ClienteAbierto(unittest.TestCase):
    def setUp(self):
        instalar_fuente(self)

    def correr(self, stdout="", **kw):
        with mock.patch.object(fuente.subprocess, "run", return_value=mock.Mock(stdout=stdout), **kw) as run:
            return fuente.cliente_abierto(), run

    def test_abierto_y_cerrado(self):
        abierto, run = self.correr("CLIENTE.EXE     4242 Console     1    120.000 KB\n")
        self.assertTrue(abierto)
        run.assert_called_once_with(["tasklist", "/FI", "IMAGENAME eq CLIENTE.EXE", "/NH"],
                                    capture_output=True, text=True, errors="replace")
        self.assertFalse(self.correr("INFO: no hay tareas en ejecucion que coincidan.\n")[0])

    def test_otro_proceso_no_cuenta(self):
        self.assertFalse(self.correr("OTRO.EXE   1 Console 1 10 KB\n")[0])

    def test_el_proceso_sale_de_la_configuracion(self):
        config.reiniciar()
        _, run = self.correr("")
        self.assertEqual(run.call_args[0][0][2], "IMAGENAME eq OUTLOOK.EXE")

    def test_sin_tasklist_ante_la_duda_esta_abierto(self):
        with mock.patch.object(fuente.subprocess, "run", side_effect=FileNotFoundError("tasklist")):
            self.assertTrue(fuente.cliente_abierto())


class CensoRemoto(unittest.TestCase):
    SALIDA = "ruido de PowerShell\n" + json.dumps({"stores": [{"nombre": "uno", "items": 3}]})

    def test_corre_el_remoto_con_el_usuario_como_argumento(self):
        t = instalar_fuente(self, TransporteEquipo((self.SALIDA, None)))
        self.assertEqual(fuente.censo_remoto("PC-UNO"), {"stores": [{"nombre": "uno", "items": 3}]})
        (llamada,) = t.equipos
        self.assertEqual((llamada["equipo"], llamada["script"]), ("PC-UNO", "censo_carpetas_remoto.ps1"))
        self.assertEqual(llamada["args"][1], "900")
        self.assertEqual(llamada["args"][0], plantillas.leer(fuente.CARPETA_PLANTILLAS / "censo_carpetas_usuario.ps1.plantilla"))
        self.assertIn("$tarea = 'Ejemplo-Censo'", llamada["texto"])
        self.assertIn("-TaskPath '\\Ejemplo\\'", llamada["texto"])
        self.assertIn("'CLIENTE.EXE'", llamada["texto"])
        self.assertIn("'AppData\\Local\\Ejemplo\\foto'", llamada["texto"])
        self.assertIn("Join-Path $env:LOCALAPPDATA 'Ejemplo\\foto'", llamada["args"][0])

    def test_segundos_y_opciones(self):
        t = instalar_fuente(self, TransporteEquipo(("{}", None)))
        fuente.censo_remoto("PC-UNO", segundos=60)
        self.assertEqual(t.equipos[0]["args"][1], "60")
        with self.assertRaises(TypeError):
            fuente.censo_remoto("PC-UNO", minutos=3)

    def test_una_falla_del_equipo_es_runtime_error_con_el_texto_del_transporte(self):
        instalar_fuente(self, TransporteEquipo((None, "WinRM: no contesta")))
        with self.assertRaises(RuntimeError) as cm:
            fuente.censo_remoto("PC-UNO")
        self.assertEqual(str(cm.exception), "WinRM: no contesta")

    def test_el_script_que_informa_un_error_lo_devuelve_para_que_decida_quien_llama(self):
        instalar_fuente(self, TransporteEquipo((json.dumps({"error": "cliente cerrado"}), None)))
        self.assertEqual(fuente.censo_remoto("PC-UNO"), {"error": "cliente cerrado"})

    def test_sin_transporte_no_aplica(self):
        instalar_fuente(self)
        transporte.registrar(None)
        with self.assertRaises(NoAplica):
            fuente.censo_remoto("PC-UNO")

    def test_el_script_armado_se_borra(self):
        instalar_fuente(self, TransporteEquipo(("{}", None)))
        with fuente.script_armado("censo_carpetas_remoto") as ruta:
            self.assertEqual(ruta.name, "censo_carpetas_remoto.ps1")
            carpeta = ruta.parent
            self.assertTrue(ruta.is_file())
        self.assertFalse(carpeta.exists())


class Plantillas(unittest.TestCase):
    def setUp(self):
        instalar_fuente(self)

    def armar(self, nombre):
        return plantillas.leer(fuente.CARPETA_PLANTILLAS / (nombre + ".ps1.plantilla"))

    def test_se_arman_sin_marcadores_ni_nombres_de_nadie_y_en_ascii(self):
        for nombre in PLANTILLAS:
            with self.subTest(nombre):
                texto = self.armar(nombre)
                self.assertNotIn("{{", texto)
                self.assertTrue(all(ord(c) < 128 for c in texto))

    def test_los_valores_por_defecto_son_genericos(self):
        config.reiniciar()
        remoto = self.armar("censo_carpetas_remoto")
        self.assertIn("$tarea = 'archivo-censo'", remoto)
        self.assertIn("-TaskPath '\\archivo\\'", remoto)
        self.assertIn("'AppData\\Local\\archivo\\censo'", remoto)
        self.assertIn("$_.Name -eq 'OUTLOOK.EXE'", remoto)
        self.assertIn("Join-Path $env:LOCALAPPDATA 'archivo\\censo'", self.armar("censo_carpetas_usuario"))

    def test_un_valor_que_rompe_las_comillas_es_error(self):
        config.registrar(dict(json.loads(json.dumps(CONFIG)), outlook={"pc": {"tarea_censo": "a'b"}}))
        with self.assertRaises(ConfigError):
            self.armar("censo_carpetas_remoto")

    def test_el_remoto_conserva_los_parametros_y_la_tarea_interactiva(self):
        remoto = self.armar("censo_carpetas_remoto")
        self.assertIn("param([string]$Codigo, [int]$Segundos = 900)", remoto)
        self.assertIn("-LogonType Interactive -RunLevel Limited", remoto)
        self.assertIn("Unregister-ScheduledTask", remoto)


if __name__ == "__main__":
    unittest.main()
