"""pst_copiar: la copia transitoria de un .pst con SHA-256 releído, y `borrar` con sus dos gates, el staging y el cierre
automático con dispensa. Todo en un temporal LOCAL con el escape de pruebas (`--permitir-no-unc`); el cliente de correo
se pregunta al punto `archivo.fuente/1` (CONTRATO §2.3) sobre un `tasklist` falso."""
import contextlib
import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, pst_copiar  # noqa: E402
from archivo.errores import ConfigError  # noqa: E402
from archivo.plugins.outlook import fuente  # noqa: E402
from test_plugin_ad import TransporteFalso, instalar  # noqa: E402

LOTE = "20260927 correo prueba@ejemplo.test de ABC"
PST = b"!BDN" + b"\x00" * 4096
EXTRA = {"aprobacion": {"dispensa_por": ["JEFE"]}, "outlook": {"proceso": "CLIENTE"},
         "proveedores": {"fuente": ["outlook"]}}


def instalar_p7(caso, **extra):
    """La instalación inventada de `test_plugin_ad` más lo que usa `pst_copiar`; recarga el módulo (lee `lotes.base`
    al importarse) y al terminar lo deja con la configuración de recién importado."""
    instalar(caso, TransporteFalso(), **dict(EXTRA, **extra))
    importlib.reload(pst_copiar)
    caso.addCleanup(lambda: (config.reiniciar(), importlib.reload(pst_copiar)))


def reconfigurar(**plano):
    """Suma claves (con su nombre completo, `**{"aprobacion.dispensa_por": [...]}`) a la configuración registrada."""
    config.registrar(dict(config._vigente()[0], **plano))


def _cuadre(verde=True, lote=LOTE):
    return {"modo": "lote", "lote": lote, "casilla": "prueba@ejemplo.test", "verde": verde,
            "totales": {"sin_explicar": 0 if verde else 1, "conciliacion_sin_explicar": 0},
            "motivos": [] if verde else ["1 carpeta(s) con ítems sin explicar o con observaciones"],
            "carpetas": [], "sobrantes": []}


def _salida(f, *a, **k):
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        return f(*a, **k), salida.getvalue()


class Base(unittest.TestCase):
    """El lote, la carpeta de trabajo y el staging inventados de `borrar` (sin pruebas propias)."""

    def setUp(self):
        instalar_p7(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = self.d = Path(self._tmp.name)
        self.lote_dir = d / "Lotes" / LOTE
        self.lote_dir.mkdir(parents=True)
        (self.lote_dir / "prueba.pst").write_bytes(PST)
        self.manifiesto = {"lote": LOTE, "origen": "C:\\prueba.pst", "archivo": "prueba.pst", "bytes": len(PST),
                           "sha256": hashlib.sha256(PST).hexdigest(), "transitoria": True,
                           "gates_borrado": {"conciliacion": None, "regeneracion": None}}
        (self.lote_dir / "manifest_lote.json").write_text(json.dumps(self.manifiesto), encoding="utf-8")
        (self.lote_dir / "censo_outlook.json").write_text("[]", encoding="utf-8")
        self.trabajo = d / "trabajo" / LOTE
        self.trabajo.mkdir(parents=True)
        self.escribir_cuadre(_cuadre())
        self.escribir_aprobacion()
        self.tar = d / "staging" / f"{LOTE}.tar"
        self.tar.parent.mkdir()
        self.tar.write_bytes(b"tar")
        self.arbol = d / "staging" / LOTE
        (self.arbol / "arbol" / "Bandeja").mkdir(parents=True)
        (self.arbol / "arbol" / "Bandeja" / "x.eml").write_bytes(b"eml")

    def escribir_cuadre(self, cuadre):
        (self.trabajo / "cuadre.json").write_text(json.dumps(cuadre, ensure_ascii=False), encoding="utf-8")

    def escribir_aprobacion(self, **cambios):
        sha_cuadre = hashlib.sha256((self.trabajo / "cuadre.json").read_bytes()).hexdigest()
        aprob = {"lote": LOTE, "pst_regenerado_sha256": "a" * 64, "aprobado_por": "ABC",
                 "fecha": "2026-10-02T14:00:00Z", "comparar": "verde", "cuadre_sha256": sha_cuadre}
        aprob.update(cambios)
        (self.trabajo / "aprobacion_regeneracion.json").write_text(json.dumps(aprob), encoding="utf-8")

    def borrar(self, *extra, aplicar=False, staging=None, unc=False):
        argv = ["borrar", "--lote-dir", str(self.lote_dir), "--trabajo", str(self.trabajo)]
        for s in (staging if staging is not None else (self.tar, self.arbol)):
            argv += ["--staging", str(s)]
        if not unc:
            argv.append("--permitir-no-unc")
        if aplicar:
            argv.append("--aplicar")
        return _salida(pst_copiar.main, argv + list(extra))

    def assertNadaBorrado(self):
        self.assertTrue((self.lote_dir / "prueba.pst").is_file())
        self.assertTrue(self.tar.is_file())
        self.assertTrue(self.arbol.is_dir())

    def assertRehusa(self):
        self.assertEqual(self.borrar()[0], 1)
        with self.assertRaises(SystemExit):
            self.borrar(aplicar=True)
        self.assertNadaBorrado()



class Borrar(Base):
    def test_ensayo_con_gates_en_verde_no_borra(self):
        rc, salida = self.borrar()
        self.assertEqual(rc, 0)
        self.assertIn("ENSAYO: no se borró nada. Repetir con --aplicar (con el OK de quien aprueba).", salida)
        self.assertNadaBorrado()

    def test_aplicar_borra_relee_y_anota_el_manifiesto(self):
        self.assertEqual(self.borrar(aplicar=True)[0], 0)
        self.assertFalse((self.lote_dir / "prueba.pst").exists())
        self.assertFalse(self.tar.exists())
        self.assertFalse(self.arbol.exists())
        self.assertTrue((self.lote_dir / "censo_outlook.json").is_file())
        m = json.loads((self.lote_dir / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertEqual(m["borrado"]["sha256"], self.manifiesto["sha256"])
        self.assertEqual(m["borrado"]["bytes"], len(PST))
        self.assertEqual(len(m["borrado"]["staging"]), 2)
        self.assertTrue(m["gates_borrado"]["conciliacion"]["verde"])
        self.assertEqual(m["gates_borrado"]["regeneracion"]["comparar"], "verde")

    def test_sin_cuadre_rehusa(self):
        (self.trabajo / "cuadre.json").unlink()
        self.assertRehusa()

    def test_cuadre_que_no_esta_en_verde_rehusa(self):
        self.escribir_cuadre(_cuadre(verde=False))
        self.escribir_aprobacion()
        self.assertRehusa()

    def test_cuadre_de_otro_lote_rehusa(self):
        self.escribir_cuadre(_cuadre(lote="20260927 correo otra@ejemplo.test de XYZ"))
        self.escribir_aprobacion()
        self.assertRehusa()

    def test_sin_aprobacion_rehusa_y_el_mensaje_sale_de_los_textos(self):
        (self.trabajo / "aprobacion_regeneracion.json").unlink()
        self.assertRehusa()
        _, salida = self.borrar()
        self.assertIn("gate 2 (regeneración): aprobacion_regeneracion.json en ", salida)
        self.assertIn("lo escribe el flujo tras el OK humano sobre la regeneración", salida)

    def test_los_textos_de_la_instalacion_se_usan(self):
        reconfigurar(textos={"pst_copiar.gate_regeneracion": "falta {aprobacion} ({error}) en {trabajo}",
                             "pst_copiar.borrar_ensayo": "ENSAYO propio"})
        (self.trabajo / "aprobacion_regeneracion.json").unlink()
        _, salida = self.borrar()
        self.assertIn("falta aprobacion_regeneracion.json (no existe) en ", salida)
        self.escribir_aprobacion()
        self.assertIn("ENSAYO propio", self.borrar()[1])

    def test_comparar_que_no_dio_verde_rehusa(self):
        self.escribir_aprobacion(comparar="rojo")
        self.assertRehusa()

    def test_aprobacion_de_otro_cuadre_rehusa(self):
        self.escribir_aprobacion(cuadre_sha256="b" * 64)
        self.assertRehusa()

    def test_aprobacion_incompleta_rehusa(self):
        self.escribir_aprobacion(aprobado_por="", pst_regenerado_sha256="xyz")
        self.assertRehusa()

    def test_staging_con_otro_nombre_rehusa(self):
        ajeno = self.d / "staging" / "otra cosa.tar"
        ajeno.write_bytes(b"x")
        self.assertEqual(self.borrar(staging=(ajeno,))[0], 1)
        with self.assertRaises(SystemExit):
            self.borrar(aplicar=True, staging=(ajeno,))
        self.assertTrue(ajeno.is_file())
        self.assertNadaBorrado()

    def test_staging_de_red_rehusa(self):
        self.assertEqual(self.borrar(staging=(Path("\\\\servidor\\share") / f"{LOTE}.tar",))[0], 1)

    def test_lote_dir_local_sin_escape_rehusa(self):
        with self.assertRaises(SystemExit):
            self.borrar(unc=True)
        self.assertNadaBorrado()

    def test_la_base_de_lotes_hace_falta_para_borrar_sin_escape(self):
        with mock.patch.object(pst_copiar, "BASE_DEFAULT", None), self.assertRaises(ConfigError):
            pst_copiar._base_lotes()
        self.assertEqual(pst_copiar._base_lotes(), "\\\\srv.ejemplo.test\\Datos\\Lotes")
        self.assertEqual(pst_copiar.BASE_DEFAULT, "\\\\srv.ejemplo.test\\Datos\\Lotes")

    def test_el_texto_de_borrar_fuera_de_la_base_es_generico_o_el_de_la_instalacion(self):
        self.assertIn("directamente bajo", pst_copiar._texto("pst_copiar.borrar_fuera_de_base"))
        self.assertIn("{estado}", pst_copiar._GENERICOS["pst_copiar.gates_cierre"])
        self.assertIn("dispensa OK", pst_copiar._texto("pst_copiar.gates_cierre", estado="OK"))


class CierreAutomatico(Base):
    def preparar(self, quien="JEFE", **cambios):
        i = dict(ok=True, registro=10, indice=10, faltan=0, sobran=0, area_distinta=0,
                 repetidas=0, bucket_distinto=0, registro_incoherente=0)
        pruebas = {
            "estado": dict(ok=True, error=None, sin_explicar=0, pendientes_meta=0, identidades_sin_grupo=[], indice=i),
            "limpieza": dict(ok=True, indice=i),
            "fuentes": dict(ok=True, lote=LOTE, sin_explicar=0, fuentes_esperadas=9, fuentes_reales=9,
                            carpetas=[dict(sin_explicar=0)]),
        }
        pruebas.update(cambios)
        refs = {}
        for rol, d in pruebas.items():
            p = self.trabajo / f"{rol}.json"
            p.write_text(json.dumps(d), encoding="utf-8")
            refs[rol] = dict(ruta=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        resumen = self.trabajo / "resumen.json"
        resumen.write_text(json.dumps(dict(ok=True, limpieza_indices_verificada=True,
                                           archivos_sha256={Path(r["ruta"]).name: r["sha256"] for r in refs.values()})),
                           encoding="utf-8")
        refs["resumen"] = dict(ruta=str(resumen), sha256=hashlib.sha256(resumen.read_bytes()).hexdigest())
        args = ["cerrar-automatico", "--lote-dir", str(self.lote_dir), "--dispensado-por", quien,
                "--motivo", "Dispensa expresa tras la prueba", "--fecha-dispensa", "2026-11-01"]
        for rol, ref in refs.items():
            args += ["--evidencia", f"{rol}={ref['ruta']}"]
        rc, self.salida = _salida(pst_copiar.main, args + ["--aplicar"])
        self.cierre = self.lote_dir / pst_copiar.CIERRE_AUTOMATICO
        return rc

    def borrar_automatico(self, aplicar=False):
        args = ["borrar", "--lote-dir", str(self.lote_dir), "--cierre-automatico", str(self.cierre),
                "--permitir-no-unc"]
        return _salida(pst_copiar.main, args + (["--aplicar"] if aplicar else []))

    def test_dispensa_ensayo_conserva_pst_y_no_fabrica_la_regeneracion(self):
        self.assertEqual(self.preparar(), 0)
        rc, salida = self.borrar_automatico()
        self.assertEqual(rc, 0)
        self.assertIn("gates  : cierre automático con dispensa OK · regeneración y muestreo no repetidos", salida)
        self.assertNadaBorrado()
        c = json.loads(self.cierre.read_text(encoding="utf-8"))
        self.assertFalse(c["regeneracion_realizada"])
        self.assertFalse(c["muestreo_realizado"])

    def test_dispensa_aplicar_borra_solo_copia_y_registra_modalidad(self):
        self.preparar()
        self.assertEqual(self.borrar_automatico(aplicar=True)[0], 0)
        self.assertFalse((self.lote_dir / "prueba.pst").exists())
        self.assertTrue(self.tar.exists())
        self.assertTrue(self.arbol.exists())
        m = json.loads((self.lote_dir / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertEqual(m["gates_borrado"]["modalidad"], "cierre_automatico_con_dispensa")
        self.assertNotIn("regeneracion", m["gates_borrado"])

    def test_quien_da_la_dispensa_sale_de_la_configuracion(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.preparar(quien="OTRO")                           # `choices` de argparse: no figura en dispensa_por
        reconfigurar(**{"aprobacion.dispensa_por": ["JEFE", "SOCIO"]})
        self.assertEqual(self.preparar(quien="SOCIO"), 0)
        c = {"modo": "cierre_automatico_con_dispensa", "version": 1, "lote": LOTE, "bytes": len(PST),
             "sha256": self.manifiesto["sha256"], "regeneracion_realizada": False, "muestreo_realizado": False,
             "dispensa": {"por": "NADIE", "motivo": "x", "fecha": "2026-11-01"}, "evidencias": {}}
        falta = "falta la dispensa explícita de JEFE o SOCIO y su motivo"
        self.assertIn(falta, pst_copiar.validar_cierre_automatico(c, self.manifiesto))
        c["dispensa"]["por"] = "SOCIO"
        self.assertNotIn(falta, pst_copiar.validar_cierre_automatico(c, self.manifiesto))

    def test_fuentes_de_otro_lote_no_generan_cierre(self):
        self.assertEqual(self.preparar(fuentes=dict(ok=True, lote="otro lote", sin_explicar=0,
                                                    fuentes_esperadas=9, fuentes_reales=9)), 1)
        self.assertFalse(self.cierre.exists())
        self.assertNadaBorrado()

    def test_evidencia_alterada_impide_borrar(self):
        self.preparar()
        (self.trabajo / "fuentes.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.borrar_automatico()[0], 1)
        with self.assertRaises(SystemExit):
            self.borrar_automatico(aplicar=True)
        self.assertNadaBorrado()

    def test_manifiesto_de_otro_pst_impide_borrar(self):
        self.preparar()
        p = self.lote_dir / "manifest_lote.json"
        m = json.loads(p.read_text(encoding="utf-8"))
        m["sha256"] = "f" * 64
        p.write_text(json.dumps(m), encoding="utf-8")
        self.assertEqual(self.borrar_automatico()[0], 1)
        self.assertNadaBorrado()

    def test_indice_rojo_impide_cierre_aunque_ok_sea_true(self):
        self.assertEqual(self.preparar(limpieza=dict(ok=True, indice=dict(ok=True, registro=10, indice=9))), 1)
        self.assertNadaBorrado()

    def test_fuentes_sin_explicar_impiden_cierre(self):
        self.assertEqual(self.preparar(fuentes=dict(ok=True, lote=LOTE, sin_explicar=1,
                                                    fuentes_esperadas=9, fuentes_reales=8)), 1)
        self.assertNadaBorrado()

    def test_ruta_pst_que_sale_del_lote_rehusa(self):
        p = self.lote_dir / "manifest_lote.json"
        m = json.loads(p.read_text(encoding="utf-8"))
        m["archivo"] = "../vivo.pst"
        p.write_text(json.dumps(m), encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.borrar(aplicar=True)
        self.assertNadaBorrado()

    def test_las_ayudas_de_los_subcomandos_salen_de_los_textos(self):
        reconfigurar(textos={"pst_copiar.ayuda_cierre_automatico": "ayuda propia del cierre"})
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), self.assertRaises(SystemExit):
            pst_copiar.main(["borrar", "--help"])
        self.assertIn("ayuda propia del cierre", salida.getvalue())


class Copiar(unittest.TestCase):
    """`copiar` con el cliente de correo preguntado al punto `fuente` (`tasklist` falso)."""

    def setUp(self):
        instalar_p7(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.pst = d / "perfil" / "uno@ejemplo.test.pst"
        self.pst.parent.mkdir()
        self.datos = b"!BDN" + os.urandom(8192)
        self.pst.write_bytes(self.datos)
        self.base = d / "Lotes"
        self.base.mkdir()
        self.lote = "20261028 correo uno@ejemplo.test de ABC"
        self.tasklist = mock.patch.object(fuente.subprocess, "run", self._tasklist)
        self.tasklist.start()
        self.addCleanup(self.tasklist.stop)
        self.abierto = False
        self.preguntas = []

    def _tasklist(self, argv, **kw):
        self.preguntas.append(argv)
        salida = "CLIENTE.EXE    4242 Console    1   120.000 KB\n" if self.abierto else "INFO: no hay tareas.\n"
        return mock.Mock(stdout=salida, returncode=0)

    def copiar(self, *extra, aplicar=True, lote=None):
        argv = ["copiar", "--pst", str(self.pst), "--lote", lote or self.lote, "--base", str(self.base),
                "--permitir-no-unc"] + list(extra)
        if aplicar:
            argv.append("--aplicar")
        return _salida(pst_copiar.main, argv)

    def test_ensayo_no_escribe(self):
        rc, salida = self.copiar(aplicar=False)
        self.assertEqual(rc, 0)
        self.assertIn("ENSAYO: no se copio nada", salida)
        self.assertFalse((self.base / self.lote).exists())

    def test_aplicar_copia_releo_y_deja_manifiesto(self):
        rc, salida = self.copiar()
        self.assertEqual(rc, 0, salida)
        lote_dir = self.base / self.lote
        self.assertEqual((lote_dir / self.pst.name).read_bytes(), self.datos)
        m = json.loads((lote_dir / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertEqual((m["sha256"], m["bytes"], m["transitoria"], m["via_local"]),
                         (hashlib.sha256(self.datos).hexdigest(), len(self.datos), True, False))
        self.assertEqual(m["gates_borrado"], {"conciliacion": None, "regeneracion": None})
        self.assertFalse(list(lote_dir.glob("*.parcial")))
        self.assertTrue(self.pst.is_file())                       # el origen no se toca
        self.assertEqual(_salida(pst_copiar.main, ["verificar", "--lote-dir", str(lote_dir)])[0], 0)

    def test_el_cliente_se_pregunta_con_el_proceso_de_la_configuracion(self):
        self.copiar(aplicar=False)
        self.assertEqual(self.preguntas, [["tasklist", "/FI", "IMAGENAME eq CLIENTE.EXE", "/NH"]])

    def test_con_el_cliente_abierto_rehusa_con_el_texto_generico(self):
        self.abierto = True
        rc, salida = self.copiar(aplicar=False)
        self.assertEqual(rc, 1)
        self.assertIn("!! el cliente de correo está abierto: cerralo", salida)
        with self.assertRaises(SystemExit):
            self.copiar()
        self.assertFalse((self.base / self.lote).exists())

    def test_el_texto_del_cliente_abierto_puede_ser_el_de_la_instalacion(self):
        reconfigurar(textos={"pst_copiar.cliente_abierto": "cerrá el correo"})
        self.abierto = True
        self.assertIn("!! cerrá el correo", self.copiar(aplicar=False)[1])

    def test_sin_proveedor_que_sepa_si_esta_abierto_rehusa_ante_la_duda(self):
        reconfigurar(**{"proveedores.fuente": []})
        self.assertTrue(pst_copiar._outlook_abierto())
        self.assertEqual(self.copiar(aplicar=False)[0], 1)
        self.assertEqual(self.preguntas, [])

    def test_sin_tasklist_ante_la_duda_esta_abierto(self):
        with mock.patch.object(fuente.subprocess, "run", side_effect=FileNotFoundError("tasklist")):
            self.assertTrue(pst_copiar._outlook_abierto())

    def test_via_local_saca_la_foto_y_sube(self):
        local = Path(self._tmp.name) / "local"
        local.mkdir()
        rc, salida = self.copiar("--via-local", str(local))
        self.assertEqual(rc, 0, salida)
        self.assertIn("foto local lista", salida)
        m = json.loads((self.base / self.lote / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertTrue(m["via_local"])
        self.assertFalse(list(local.iterdir()))                   # la copia transitoria no queda en la PC

    def test_censo_guarda_solo_el_store_copiado(self):
        censo = Path(self._tmp.name) / "censo.json"
        censo.write_text(json.dumps([{"archivo": str(self.pst), "carpetas": []}, {"archivo": "otro.pst"}]),
                         encoding="utf-8")
        self.assertEqual(self.copiar("--censo", str(censo))[0], 0)
        guardado = json.loads((self.base / self.lote / "censo_outlook.json").read_text(encoding="utf-8"))
        self.assertEqual([s["archivo"] for s in guardado], [str(self.pst)])

    def test_problemas_de_la_carpeta_del_lote_y_del_nombre(self):
        (self.base / self.lote).mkdir()
        rc, salida = self.copiar(aplicar=False)
        self.assertEqual(rc, 1)
        self.assertIn("la carpeta del lote ya existe", salida)
        for malo in ("sin fecha", "20261028/otro", " 20261028 con espacio"):
            with self.assertRaises(SystemExit):
                self.copiar(lote=malo, aplicar=False)

    def test_base_que_no_es_unc_sin_escape_y_base_inexistente(self):
        with self.assertRaises(SystemExit) as cm:
            _salida(pst_copiar.main, ["copiar", "--pst", str(self.pst), "--lote", self.lote, "--base", str(self.base)])
        self.assertIn("la base tiene que ser una ruta UNC del share", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            _salida(pst_copiar.main, ["copiar", "--pst", str(self.pst), "--lote", self.lote,
                                      "--base", str(self.base / "no-existe"), "--permitir-no-unc"])
        self.assertIn("la base no existe en el share", str(cm.exception))

    def test_sin_base_configurada_ni_opcion_es_error_de_configuracion(self):
        config.reiniciar()
        importlib.reload(pst_copiar)
        self.assertIsNone(pst_copiar.BASE_DEFAULT)
        with self.assertRaises(ConfigError) as cm:
            _salida(pst_copiar.main, ["copiar", "--pst", str(self.pst), "--lote", self.lote, "--permitir-no-unc"])
        self.assertIn("lotes.base", str(cm.exception))

    def test_la_base_por_defecto_sale_de_la_configuracion_y_se_ve_en_la_ayuda(self):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), self.assertRaises(SystemExit):
            pst_copiar.main(["copiar", "--help"])
        self.assertIn("(default \\\\srv.ejemplo.test\\Datos\\Lotes)", " ".join(salida.getvalue().split()))

    def test_importar_el_modulo_no_pregunta_nada(self):
        self.preguntas.clear()
        importlib.reload(pst_copiar)
        self.assertEqual(self.preguntas, [])


if __name__ == "__main__":
    unittest.main()
