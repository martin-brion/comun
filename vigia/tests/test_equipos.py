"""Los equipos de 0.6.0 (CONTRATO §11): lo que se actualiza por su vía (un hipervisor, un controlador de dominio, un
almacenamiento, un gateway). El vigía no aplica nada ahí: lee lo que imprime un lector de la instancia y llama a una persona
si no se actualiza. La lectura se reconstruye campo por campo, como la foto. Un caso por regla, con lectores de mentira."""
import json
import os
import re
import unittest

from vigia import censo, config, corrida, estado

import datos
from datos import AHORA
from test_unico import DIA, Unico

H = 3600
PLAZO_H = 72                                  # sistema_plazo_h de fábrica
ORDINARIO_H = 720
KB = "Actualización de seguridad (KB5000001)"


def lectura(**cambios):
    base = {"esquema": 1, "tomada": AHORA, "version": "10.0.20348.2340", "disponible": None,
            "pendientes": [], "reinicio_pedido": False, "automaticas": True, "ultima_instalacion": AHORA - 3 * DIA}
    base.update(cambios)
    return base


class Equipos(Unico):
    def setUp(self):
        super().setUp()
        self.cfg = self.config(equipos=[{"nombre": "hipervisor", "lector": ["leer-equipo"]}])
        self.leida = lectura()

    def leer(self, argv, tope):
        if self.leida is None:
            return 1, b""
        return 0, json.dumps(dict(self.leida, tomada=self.momento)).encode()

    def correr(self, ahora=AHORA):
        self.momento = ahora
        datos.kev(self.red)
        return corrida.correr(self.cfg, ahora, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {},
                              leer_equipo=self.leer)

    def equipo(self):
        return {k: v for k, v in self.incidentes().items() if k.startswith("equipo-")}


class Lectura(Equipos):
    def test_una_lectura_bien_no_abre_nada_y_queda_en_la_ficha(self):
        r = self.correr()
        self.assertEqual(self.equipo(), {})
        (e,) = r["equipos"]
        self.assertEqual((e["estado"], e["lectura"]["version"]), ("ok", "10.0.20348.2340"))
        with open(r["ficha"], encoding="utf-8") as f:
            self.assertIn("| hipervisor | 10.0.20348.2340 | sin dato | 0 (0) | no | sí |", f.read())
        self.assertIn("Equipos: 1 leídos.", r["resumen"])

    def test_fuera_de_forma_invalida_la_lectura_entera(self):
        for cambio in ({"otro": 1}, {"esquema": 2}, {"esquema": True}, {"tomada": "ayer"}, {"tomada": AHORA - 3600},
                       {"version": "10.0\nrm"}, {"version": 10}, {"disponible": ["x"]}, {"automaticas": "sí"},
                       {"reinicio_pedido": 0}, {"ultima_instalacion": True}, {"ultima_instalacion": -1},
                       {"pendientes": [{"nombre": KB}]}, {"pendientes": [{"nombre": KB, "seguridad": "sí"}]},
                       {"pendientes": [{"nombre": KB, "seguridad": True, "otro": 1}]}, {"pendientes": [None]},
                       {"pendientes": [{"nombre": "a\u0007b", "seguridad": True}]}, {"pendientes": {}}):
            with self.subTest(cambio=cambio), self.assertRaises(censo.FotoError):
                censo.limpiar_equipo(lectura(**cambio), AHORA, 900)
        falta = lectura()
        del falta["automaticas"]
        with self.assertRaises(censo.FotoError):
            censo.limpiar_equipo(falta, AHORA, 900)
        nulos = lectura(version=None, disponible=None, pendientes=None, reinicio_pedido=None, automaticas=None,
                        ultima_instalacion=None)
        self.assertIsNone(censo.limpiar_equipo(nulos, AHORA, 900)["pendientes"])

    def test_un_lector_que_falla_o_no_se_entiende_es_desconocido(self):
        e = {"nombre": "x", "lector": ["l"], "tope_s": 5}
        for leer in (lambda a, t: (1, b"{}"), lambda a, t: (None, b""), lambda a, t: (0, b"no es json"),
                     lambda a, t: (0, b"[]"), lambda a, t: 1 / 0,
                     lambda a, t: (0, b" " * (censo.MAX_EQUIPO + 1))):
            self.assertEqual(censo.tomar_equipo(e, AHORA, 900, leer)["estado"], "desconocido")
        bom = b"\xef\xbb\xbf" + json.dumps(lectura()).encode()           # un lector de PowerShell puede poner BOM
        self.assertEqual(censo.tomar_equipo(e, AHORA, 900, lambda a, t: (0, bom))["estado"], "ok")

    def test_mas_de_un_dia_sin_lectura_valida_abre_sin_medir_y_se_cierra_al_leer(self):
        self.leida = dict(lectura(), otro=1)
        self.correr()
        self.correr(AHORA + DIA - 60)
        self.assertEqual(self.equipo(), {})
        self.correr(AHORA + DIA)
        self.assertEqual(self.equipo(), {"equipo-sin-medir-hipervisor": "equipo sin medir"})
        self.leida = lectura()
        self.correr(AHORA + DIA + 60)
        self.assertEqual(self.equipo(), {})

    def test_el_lector_solo_se_corre_como_comando_en_lista(self):
        for mal in ({"nombre": "x", "lector": "leer"}, {"nombre": "X", "lector": ["l"]}, {"nombre": "x", "lector": []},
                    {"nombre": "x", "lector": ["l"], "tope_s": 0}, {"nombre": "x", "lector": ["l"], "otro": 1}):
            with self.assertRaises(config.ConfigError, msg=mal):
                self.config(equipos=[mal])
        with self.assertRaises(config.ConfigError):
            self.config(equipos=[{"nombre": "x", "lector": ["l"]}, {"nombre": "x", "lector": ["m"]}])


class Incidentes(Equipos):
    def test_las_automaticas_apagadas_se_avisan_y_lo_desconocido_no_cierra(self):
        self.leida = lectura(automaticas=False)
        self.correr()
        self.assertEqual(self.equipo(), {"equipo-automaticas-hipervisor": "equipo sin actualizaciones automáticas"})
        self.leida = lectura(automaticas=None)
        self.correr(AHORA + 60)
        self.assertEqual(len(self.equipo()), 1)
        self.leida = lectura()
        self.correr(AHORA + 120)
        self.assertEqual(self.equipo(), {})

    def test_un_pendiente_de_seguridad_por_mas_del_plazo(self):
        self.leida = lectura(pendientes=[{"nombre": KB, "seguridad": True}, {"nombre": "Controlador", "seguridad": False}])
        self.correr()
        self.correr(AHORA + PLAZO_H * H - 60)
        self.assertEqual(self.equipo(), {})
        self.correr(AHORA + PLAZO_H * H)
        self.assertEqual(list(self.equipo()), ["equipo-seguridad-hipervisor"])
        self.assertIn(KB, estado.incidentes(self.db())[0]["texto"])
        self.leida = lectura(pendientes=None)                           # no se pudo medir: no cambia nada
        self.correr(AHORA + PLAZO_H * H + 60)
        self.assertEqual(len(self.equipo()), 1)
        self.leida = lectura(pendientes=[{"nombre": "Otra (KB5000002)", "seguridad": True}])   # el de antes entró
        self.correr(AHORA + PLAZO_H * H + 120)
        self.assertEqual(self.equipo(), {})

    def test_un_pendiente_que_no_es_de_seguridad_no_cuenta(self):
        self.leida = lectura(pendientes=[{"nombre": "Controlador", "seguridad": False}])
        self.correr()
        self.correr(AHORA + 30 * DIA)
        self.assertEqual(self.equipo(), {})

    def test_un_reinicio_pedido_por_mas_del_plazo(self):
        self.leida = lectura(reinicio_pedido=True)
        self.correr()
        self.correr(AHORA + PLAZO_H * H - 60)
        self.assertEqual(self.equipo(), {})
        self.correr(AHORA + PLAZO_H * H)
        self.assertEqual(list(self.equipo()), ["equipo-reinicio-hipervisor"])
        self.leida = lectura()
        self.correr(AHORA + PLAZO_H * H + 60)
        self.assertEqual(self.equipo(), {})

    def test_una_version_disponible_por_mas_del_plazo_ordinario_y_el_atraso_que_empieza_de_nuevo(self):
        self.leida = lectura(version="7.2.1", disponible="7.2.2")
        self.correr()
        self.correr(AHORA + ORDINARIO_H * H - 60)
        self.assertEqual(self.equipo(), {})
        self.leida = lectura(version="7.2.1", disponible="7.2.3")       # salió otra; sigue el mismo atraso
        self.correr(AHORA + ORDINARIO_H * H)
        self.assertEqual(list(self.equipo()), ["equipo-version-hipervisor"])
        self.leida = lectura(version="7.2.3", disponible="7.2.4")       # se actualizó y salió otra: empieza de nuevo
        self.correr(AHORA + ORDINARIO_H * H + 60)
        self.assertEqual(self.equipo(), {})
        self.correr(AHORA + 2 * ORDINARIO_H * H)
        self.assertEqual(self.equipo(), {})
        self.correr(AHORA + 2 * ORDINARIO_H * H + 60)
        self.assertEqual(list(self.equipo()), ["equipo-version-hipervisor"])

    def test_un_equipo_que_ya_no_se_declara_cierra_lo_suyo(self):
        self.leida = lectura(automaticas=False)
        self.correr()
        self.cfg = self.config()
        self.correr(AHORA + 60)
        self.assertEqual(self.equipo(), {})


class LectorDeEjemplo(unittest.TestCase):
    """El lector de ejemplo para Windows: solo lee. No se probó contra un equipo real."""

    def test_existe_y_no_escribe(self):
        raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(raiz, "ejemplo", "equipo-windows.ps1"), encoding="utf-8") as f:
            texto = f.read()
        codigo = "\n".join(l.split("#", 1)[0] for l in texto.splitlines())
        for verbo in ("CreateUpdateInstaller", "CreateUpdateDownloader", ".Install(", ".Download(", "Install-", "Set-",
                      "Remove-", "New-Item", "Restart", "Stop-", "Start-", "Invoke-", "Out-File", "Add-Content",
                      "Clear-", "Enable-", "Disable-", "Rename-", "Move-", "Copy-", "Register-", "Unregister-",
                      "reg ", "sc.exe", "wusa", "shutdown", "Net.WebClient", "Uninstall"):
            self.assertNotIn(verbo.lower(), codigo.lower(), verbo)
        for campo in ("esquema", "tomada", "version", "disponible", "pendientes", "reinicio_pedido", "automaticas",
                      "ultima_instalacion"):
            self.assertRegex(codigo, rf"\b{re.escape(campo)}\b")


def lector_de_ejemplo():
    """El código del lector de ejemplo para Windows, sin sus comentarios."""
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(raiz, "ejemplo", "equipo-windows.ps1"), encoding="utf-8") as f:
        return "\n".join(l.split("#", 1)[0] for l in f.read().splitlines())


class RevisionDev2(Equipos):
    """Un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.2 que toca los equipos, con su número."""

    # 4
    def test_4_el_lector_de_ejemplo_toma_solo_una_busqueda_completa(self):
        # No se puede probar acá contra Windows Update: se verifica el texto. Entre la búsqueda y la lista que se publica,
        # el lector mira el código de resultado (2: salió bien) y las advertencias, y si no es un éxito completo lanza:
        # el `catch` deja los pendientes en null, nunca una lista vacía que cerraría `equipo-seguridad`.
        codigo = lector_de_ejemplo()
        inicio, fin = codigo.index(".Search("), codigo.index("$pendientes = $lista")
        bloque = codigo[inicio:fin]
        self.assertRegex(bloque, r"\$hallados\.ResultCode\s+-ne\s+2\b")
        self.assertRegex(bloque, r"\$null\s+-eq\s+\$hallados\.Warnings\b")
        self.assertRegex(bloque, r"\$hallados\.Warnings\.Count\s+-ne\s+0\b")
        self.assertLess(bloque.index("throw"), bloque.index("foreach"))           # antes de armar la lista
        self.assertRegex(codigo[fin:], r"^\$pendientes = \$lista\s*\}\s*catch\s*\{\s*\$pendientes\s*=\s*\$null\s*\}")

    # 7
    FUERA_DE_RANGO = 10 ** 20                  # un entero positivo que ninguna fecha representa

    def test_7_una_fecha_que_no_se_puede_representar_deja_esa_lectura_desconocida(self):
        with self.assertRaises(censo.FotoError):
            censo.limpiar_equipo(lectura(ultima_instalacion=self.FUERA_DE_RANGO), AHORA, 900)
        self.cfg = self.config(equipos=[{"nombre": "hipervisor", "lector": ["leer-equipo"]},
                                        {"nombre": "controlador", "lector": ["leer-otro"]}])

        def leer(argv, tope):
            mala = lectura(ultima_instalacion=self.FUERA_DE_RANGO)
            return 0, json.dumps(lectura() if argv[0] == "leer-otro" else mala).encode()
        datos.kev(self.red)
        r = corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red, escanear=lambda *a: {},
                           leer_equipo=leer)
        # La corrida sigue con los demás equipos y deja su ficha.
        self.assertEqual([(e["nombre"], e["estado"]) for e in r["equipos"]],
                         [("hipervisor", "desconocido"), ("controlador", "ok")])
        self.assertTrue(os.path.exists(r["ficha"]))

    def test_7_tampoco_corta_la_corrida_una_hora_de_la_foto_fuera_de_rango(self):
        # La foto llega de otra máquina, como la lectura: la hora de sus listas de paquetes también va a la ficha.
        cruda = datos.foto([("db", f"postgres:16.15@{datos.H}", 1)], listas_al=self.FUERA_DE_RANGO)
        self.assertIsNone(censo.limpiar(cruda, AHORA, 900)["sistema"]["listas_al"])

        def tomar(servidor, ahora, vigencia):
            return {"nombre": servidor["nombre"], "estado": "ok", "motivo": "",
                    "foto": censo.limpiar(dict(cruda, tomada=ahora), ahora, vigencia)}
        datos.kev(self.red)
        r = corrida.correr(self.config(), AHORA, tomar=tomar, pedir=self.red, escanear=lambda *a: {})
        self.assertTrue(os.path.exists(r["ficha"]))


if __name__ == "__main__":
    unittest.main()
