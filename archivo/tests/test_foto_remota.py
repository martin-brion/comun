"""foto_remota (plugins.ad): la foto de los .pst de otro equipo por el transporte, la subida directa al share, su cierre, el
censo de carpetas y el proveedor `ad` de `archivo.fuente/1`; y `pst-copiar copiar --foto` que sube esa foto.

- `foto_pst_remoto` (la plantilla armada con la configuración) se corre LOCAL con PowerShell contra .pst falsos en un
  temporal, en Windows: con `-Proceso` apuntado a un proceso que no existe (o a `powershell`, que sí existe, para
  probar el rehúso con el cliente abierto). Nunca contra otro equipo.
- El resto, sobre un transporte falso que anota cada llamada y responde lo que se le cargó.
"""
import contextlib
import hashlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

from archivo import config, pst_copiar, transporte  # noqa: E402
from archivo.errores import ConfigError, NoAplica  # noqa: E402
from archivo.plugins.ad import foto_remota, permisos  # noqa: E402
from test_plugin_ad import TransporteFalso, instalar  # noqa: E402

PC = "PC-UNO"
SELLO = "20261028_190000"
NADIE = "NOEXISTE_PROCESO_FOTO"
OUTLOOK = {"proceso": "CLIENTE", "pc": {"carpeta_foto": "E:\\Ejemplo\\foto", "tarea_carpeta": "\\Ejemplo\\",
                                        "tarea_prefijo": "Ejemplo-Foto-"}}
EXTRA = {"outlook": OUTLOOK, "aprobacion": {"dispensa_por": ["JEFE"]}, "proveedores": {"fuente": ["outlook", "ad"]}}
hay_powershell = shutil.which("powershell") is not None and sys.platform == "win32"


class TransporteEquipo(TransporteFalso):
    """El transporte falso con `equipo`: anota cada llamada con el texto del script armado y responde lo cargado."""

    def __init__(self, *respuestas, servidor=(), **opcionales):
        super().__init__(servidor=list(servidor))
        self.por_equipo = list(respuestas)
        self.equipos = []
        for nombre, f in opcionales.items():
            setattr(self, nombre, f)

    def equipo(self, equipo, script, *args):
        ruta = Path(script)
        self.equipos.append({"equipo": equipo, "script": ruta.name, "texto": ruta.read_text("utf-8"), "args": args})
        r = self.por_equipo.pop(0) if self.por_equipo else ("{}", None)
        return (json.dumps(r), None) if isinstance(r, dict) else r


def instalar_foto(caso, transp=None, **extra):
    """La instalación inventada de `test_plugin_ad` más `outlook` y los módulos que leen la configuración al importarse
    recargados; al terminar, todo vuelve al estado de recién importado."""
    t = instalar(caso, transp or TransporteEquipo(), **dict(EXTRA, **extra))
    for m in (pst_copiar, foto_remota):
        importlib.reload(m)

    def volver():
        config.reiniciar()
        for m in (pst_copiar, foto_remota):
            importlib.reload(m)
    caso.addCleanup(volver)
    return t


def _ps(ps1, **params):
    argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(ps1)]
    for k, v in params.items():
        argv += [f"-{k}", str(v)]
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def _json(out):
    return json.loads(out[out.index("{"):])


def _salida(f, *a, **k):
    salida, errores = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(errores):
        try:
            rc = f(*a, **k)
        except SystemExit as exc:
            rc = exc.code
    return rc, salida.getvalue(), errores.getvalue()


class ConScript(unittest.TestCase):
    """Deja el script armado (con el nombre de siempre) en un temporal para correrlo con PowerShell."""

    def armar_script(self):
        instalar_foto(self)
        self._tmp_script = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_script.cleanup)
        self.ps1 = Path(self._tmp_script.name) / "foto_pst_remoto.ps1"
        self.ps1.write_bytes(permisos.armar("foto_pst_remoto").encode("utf-8"))


@unittest.skipUnless(hay_powershell, "el script es de Windows")
class FotoLocal(ConScript):
    def setUp(self):
        self.armar_script()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = self.d = Path(self._tmp.name)
        (d / "perfil").mkdir()
        self.a = d / "perfil" / "uno@ejemplo.test.pst"
        self.b = d / "perfil" / "dos@otro.test.pst"
        self.a.write_bytes(b"!BDN" + os.urandom(3 * 1024 * 1024 + 17))
        self.b.write_bytes(b"!BDN" + os.urandom(1024))
        self.destino = d / "foto"

    def correr(self, modo, sello=SELLO, proceso=NADIE, pst=None):
        pst = pst if pst is not None else f"{self.a}|{self.b}"
        rc, out, err = _ps(self.ps1, Modo=modo, Pst=pst, Destino=self.destino, Sello=sello, Proceso=proceso)
        self.assertEqual(rc, 0, err)
        return _json(out)

    def test_ensayo_no_escribe(self):
        d = self.correr("ensayo")
        self.assertEqual(d["resultado"], "ensayo ok: nada escrito")
        self.assertEqual(d["gates"]["total_bytes"], self.a.stat().st_size + self.b.stat().st_size)
        self.assertFalse(self.destino.exists())

    def test_aplicar_copia_hashea_y_deja_manifiesto(self):
        d = self.correr("aplicar")
        m = d["manifiesto"]
        self.assertTrue(m["completo"], d)
        carpeta = self.destino / SELLO
        for origen in (self.a, self.b):
            e = [x for x in m["pst"] if x["archivo"] == origen.name][0]
            self.assertEqual(e["sha256"], hashlib.sha256(origen.read_bytes()).hexdigest())
            self.assertEqual((carpeta / origen.name).read_bytes(), origen.read_bytes())
        self.assertFalse(list(carpeta.glob("*.parcial")))
        en_disco = json.loads((carpeta / "manifest_foto.json").read_text(encoding="utf-8"))
        self.assertEqual(en_disco["sello"], SELLO)
        self.assertTrue(en_disco["corte_utc"].endswith("Z"))

    def test_con_el_cliente_abierto_rehusa_sin_escribir(self):
        d = self.correr("aplicar", proceso="powershell")  # este mismo proceso: siempre "abierto"
        self.assertEqual(d["resultado"], "rehusa")
        self.assertGreaterEqual(d["gates"]["outlook_abierto"], 1)
        self.assertTrue(any(p.startswith("Outlook abierto") for p in d["gates"]["problemas"]))
        self.assertFalse(self.destino.exists())

    def test_foto_ya_existente_rehusa(self):
        self.correr("aplicar")
        self.assertEqual(self.correr("aplicar")["resultado"], "rehusa")

    def test_dos_pst_con_el_mismo_nombre_rehusa(self):
        (self.d / "otro").mkdir()
        gemelo = self.d / "otro" / self.a.name
        gemelo.write_bytes(b"!BDN")
        self.assertEqual(self.correr("ensayo", pst=f"{self.a}|{gemelo}")["resultado"], "rehusa")

    def test_limpiar_borra_solo_lo_del_manifiesto(self):
        self.correr("aplicar")
        carpeta = self.destino / SELLO
        (carpeta / "ajeno.txt").write_text("x")
        rc, _out, err = _ps(self.ps1, Modo="limpiar", Destino=self.destino, Sello=SELLO, Proceso=NADIE)
        self.assertNotEqual(rc, 0)
        self.assertIn("no lista", err)
        self.assertTrue((carpeta / self.a.name).is_file())
        (carpeta / "ajeno.txt").unlink()
        d = self.correr("limpiar", pst="")
        self.assertFalse(d["existe"])
        self.assertFalse(carpeta.exists())
        self.assertTrue(self.a.is_file() and self.b.is_file())  # los originales no se tocan


@unittest.skipUnless(hay_powershell, "el script es de Windows")
class SubidaLocal(ConScript):
    """El modo `subir` (el que corre la tarea SYSTEM) contra un "share" local; -Pantalla 0 para no tocar la energía del
    equipo que corre la prueba. `programar` no se prueba acá: registrar una tarea SYSTEM pide administrador."""
    SELLO = "20261028_180500"

    def setUp(self):
        self.armar_script()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = self.d = Path(self._tmp.name)
        (d / "perfil").mkdir()
        self.grande = d / "perfil" / "dos@ejemplo.test.pst"
        self.chico = d / "perfil" / "uno@otro.test.pst"
        self.grande.write_bytes(b"!BDN" + os.urandom(2 * 1024 * 1024 + 5))
        self.chico.write_bytes(b"!BDN" + os.urandom(100))
        self.share = d / "Lotes"
        self.lotes = {p: self.share / f"20261028 correo {p.stem} de ABC" for p in (self.grande, self.chico)}
        for c in self.lotes.values():
            c.mkdir(parents=True)
        self.destino = d / "foto"
        (self.destino / self.SELLO).mkdir(parents=True)
        plan = [{"origen": str(p), "destino": str(c)} for p, c in self.lotes.items()]
        (self.destino / self.SELLO / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def correr(self, modo, proceso=NADIE):
        rc, out, err = _ps(self.ps1, Modo=modo, Destino=self.destino, Sello=self.SELLO, Proceso=proceso, Pantalla="0")
        self.assertEqual(rc, 0, err)
        return _json(out)

    def test_sube_de_menor_a_mayor_y_relee(self):
        res = self.correr("subir")["resultado"]
        self.assertTrue(res["completo"], res)
        self.assertEqual([e["archivo"] for e in res["pst"]], [self.chico.name, self.grande.name])
        for p, c in self.lotes.items():
            e = [x for x in res["pst"] if x["archivo"] == p.name][0]
            self.assertEqual(e["sha256"], hashlib.sha256(p.read_bytes()).hexdigest())
            self.assertEqual(e["releido_sha256"], e["sha256"])
            self.assertTrue(e["ok"])
            self.assertEqual((c / p.name).read_bytes(), p.read_bytes())
            self.assertFalse(list(c.glob("*.parcial")))
        est = self.correr("estado")
        self.assertEqual(est["estado"]["fase"], "terminado")
        self.assertTrue(est["resultado"]["completo"])

    def test_con_el_cliente_abierto_no_copia_nada(self):
        res = self.correr("subir", proceso="powershell")["resultado"]
        self.assertFalse(res["completo"])
        self.assertIn("Outlook abierto", res["error"])
        for c in self.lotes.values():
            self.assertFalse(any(c.iterdir()))

    def test_no_se_repite_con_el_mismo_sello(self):
        self.correr("subir")
        rc, _out, err = _ps(self.ps1, Modo="subir", Destino=self.destino, Sello=self.SELLO, Proceso=NADIE, Pantalla="0")
        self.assertNotEqual(rc, 0)
        self.assertIn("no se repite", err)

    def test_retirar_borra_solo_los_metadatos(self):
        self.correr("subir")
        (self.destino / self.SELLO / "ajeno.pst").write_bytes(b"x")
        rc, _out, err = _ps(self.ps1, Modo="retirar", Destino=self.destino, Sello=self.SELLO, Proceso=NADIE, Pantalla="0")
        self.assertNotEqual(rc, 0)
        self.assertIn("no son de la subida", err)
        (self.destino / self.SELLO / "ajeno.pst").unlink()
        self.assertFalse(self.correr("retirar")["carpeta_existe"])
        for p, c in self.lotes.items():
            self.assertTrue((c / p.name).is_file())   # lo subido queda en el share


class Terminar(unittest.TestCase):
    """`terminar` con el servidor y el equipo simulados: manifiesto solo de lo releído OK, ACE quitadas de todas."""

    def setUp(self):
        instalar_foto(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.trabajo = d / "trabajo"
        self.trabajo.mkdir()
        self.items = []
        for nombre, datos in (("a@ejemplo.test.pst", b"aaa"), ("b@ejemplo.test.pst", b"bbbb")):
            lote = f"20261028 correo {nombre[:-4]} de ABC"
            c = d / "share" / lote
            c.mkdir(parents=True)
            (c / nombre).write_bytes(datos)
            self.items.append({"origen": f"C:\\U\\{nombre}", "archivo": nombre, "bytes": len(datos), "lote": lote,
                               "destino": str(c), "sha": hashlib.sha256(datos).hexdigest()})
            (self.trabajo / f"dacl_previa_{lote}.json").write_text(json.dumps(
                {"lote": lote, "carpeta": "D:\\Datos\\Lotes\\" + lote, "sid": "S-1-5-21-1",
                 "sddl": "D:PAI(A;OICI;FA;;;BA)"}), encoding="utf-8")
        self.plan = self.trabajo / "plan_subida.json"
        self.plan.write_text(json.dumps({"pc": PC, "de": "ABC", "fecha": "20261028", "items": [
            {k: v for k, v in i.items() if k != "sha"} for i in self.items]}), encoding="utf-8")
        a, b = self.items
        self.resultado = {"pc": PC, "sello": "20261028_180500", "corte_utc": "2026-10-28T21:05:00Z",
                          "completo": False, "error": None, "pst": [
                              {"origen": a["origen"], "archivo": a["archivo"], "bytes": a["bytes"], "sha256": a["sha"],
                               "releido_sha256": a["sha"], "ok": True, "copia_s": 1, "relectura_s": 1},
                              {"origen": b["origen"], "archivo": b["archivo"], "bytes": b["bytes"], "sha256": b["sha"],
                               "releido_sha256": "0" * 64, "ok": False, "copia_s": 1, "relectura_s": 1}]}
        self.dc = []

    def _remoto(self, pc, modo, pst=(), sello="", plan=""):
        if modo == "estado":
            return {"resultado": self.resultado, "tarea": {"estado": "Ready"}, "estado": {"fase": "terminado"}}
        if modo == "retirar":
            return {"tarea_existe": False, "carpeta_existe": False, "pantalla_ac": 1800}
        raise AssertionError(modo)

    def _dc(self, params):
        self.dc.append(params)
        return {"Igual": True, "DeLaCuenta": [], "Quitadas": ["Modify"]}

    def test_manifiesto_solo_de_lo_releido_y_todas_las_ace_quitadas(self):
        with mock.patch.object(foto_remota, "_remoto", self._remoto), mock.patch.object(foto_remota, "_dc", self._dc), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = foto_remota.terminar(PC, str(self.plan), "20261028_180500")
        self.assertEqual(rc, 1)                                   # b no releyó igual
        a, b = self.items
        m = json.loads((Path(a["destino"]) / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertEqual((m["lote"], m["sha256"], m["corte_utc"], m["pc"]), (a["lote"], a["sha"], "2026-10-28T21:05:00Z", PC))
        self.assertEqual(m["subida"]["releido_sha256"], a["sha"])
        self.assertFalse((Path(b["destino"]) / "manifest_lote.json").exists())
        self.assertEqual(sorted(p["Carpeta"].rsplit("\\", 1)[1] for p in self.dc if p["Modo"] == "Quitar"),
                         sorted(i["lote"] for i in self.items))
        self.assertTrue(all(p["Aplicar"] for p in self.dc))
        self.assertTrue((self.trabajo / "resultado_subida_20261028_180500.json").is_file())
        self.assertFalse(self.plan.exists())                      # el plan queda marcado como terminado

    def test_ensayo_no_escribe_nada(self):
        with mock.patch.object(foto_remota, "_remoto", self._remoto), mock.patch.object(foto_remota, "_dc", self._dc):
            rc, salida, _ = _salida(foto_remota.terminar, PC, str(self.plan), "20261028_180500", False)
        self.assertEqual(rc, 1)
        self.assertIn("ENSAYO: escribiria 1 manifiestos, quitaria 2 ACE", salida)
        self.assertEqual(self.dc, [])
        self.assertFalse((Path(self.items[0]["destino"]) / "manifest_lote.json").exists())

    def test_una_dacl_que_no_vuelve_no_deja_manifiesto(self):
        self._dc = lambda params: {"Igual": False, "DeLaCuenta": ["x"]}
        with mock.patch.object(foto_remota, "_remoto", self._remoto), mock.patch.object(foto_remota, "_dc", self._dc):
            rc, salida, _ = _salida(foto_remota.terminar, PC, str(self.plan), "20261028_180500")
        self.assertEqual(rc, 1)
        self.assertIn("la DACL no volvio a la previa", salida)
        self.assertTrue(self.plan.exists())                       # sin cierre limpio, el plan queda


class CopiarFoto(unittest.TestCase):
    def setUp(self):
        instalar_foto(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.foto = d / "foto" / SELLO
        self.foto.mkdir(parents=True)
        self.datos = b"!BDN" + os.urandom(4096)
        self.pst = self.foto / "uno@ejemplo.test.pst"
        self.pst.write_bytes(self.datos)
        self.base = d / "Lotes"
        self.base.mkdir()
        self.lote = "20261028 correo uno@ejemplo.test de ABC"
        self.escribir_manifiesto()

    def escribir_manifiesto(self, **cambios):
        e = {"origen": r"C:\Users\X\Documents\uno@ejemplo.test.pst", "archivo": self.pst.name,
             "bytes": len(self.datos), "sha256": hashlib.sha256(self.datos).hexdigest()}
        e.update(cambios)
        m = {"pc": PC, "sello": SELLO, "corte_utc": "2026-10-28T22:00:00Z", "completo": True, "pst": [e]}
        (self.foto / "manifest_foto.json").write_text(json.dumps(m), encoding="utf-8-sig")  # el script lo escribe sin BOM

    def copiar(self, *extra, manifiesto=None, aplicar=True):
        argv = ["copiar", "--pst", str(self.pst), "--foto", str(manifiesto or self.foto / "manifest_foto.json"),
                "--lote", self.lote, "--base", str(self.base), "--permitir-no-unc"] + list(extra)
        if aplicar:
            argv.append("--aplicar")
        with contextlib.redirect_stdout(io.StringIO()):
            return pst_copiar.main(argv)

    def test_sube_la_foto_y_el_manifiesto_lleva_origen_y_corte_del_otro_equipo(self):
        self.assertEqual(self.copiar(), 0)
        lote_dir = self.base / self.lote
        self.assertEqual((lote_dir / self.pst.name).read_bytes(), self.datos)
        m = json.loads((lote_dir / "manifest_lote.json").read_text(encoding="utf-8"))
        self.assertEqual(m["sha256"], hashlib.sha256(self.datos).hexdigest())
        self.assertEqual(m["pc"], PC)
        self.assertEqual(m["corte_utc"], "2026-10-28T22:00:00Z")
        self.assertTrue(m["origen"].startswith("C:\\Users\\X\\"))
        self.assertEqual(m["foto"]["sello"], SELLO)
        self.assertTrue(self.pst.is_file())  # la foto queda en el equipo hasta `foto-remota limpiar`

    def test_no_se_pregunta_por_el_cliente_porque_la_foto_ya_esta_congelada(self):
        with mock.patch.object(pst_copiar, "_outlook_abierto", side_effect=AssertionError("no se pregunta")):
            self.assertEqual(self.copiar(), 0)

    def test_huella_distinta_a_la_del_manifiesto_falla_sin_dejar_lote(self):
        self.escribir_manifiesto(sha256="0" * 64)
        with self.assertRaises(RuntimeError):
            self.copiar()
        self.assertFalse((self.base / self.lote).exists())

    def test_tamano_distinto_rehusa(self):
        self.escribir_manifiesto(bytes=1)
        self.assertEqual(self.copiar(aplicar=False), 1)

    def test_manifiesto_de_otra_carpeta_rehusa(self):
        otra = self.foto.parent / "20261028_200000"
        otra.mkdir()
        (otra / "manifest_foto.json").write_text((self.foto / "manifest_foto.json").read_text(encoding="utf-8-sig"),
                                                 encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.copiar(manifiesto=otra / "manifest_foto.json")

    def test_pst_que_el_manifiesto_no_lista_rehusa(self):
        self.escribir_manifiesto(archivo="otro.pst")
        with self.assertRaises(SystemExit):
            self.copiar()

    def test_foto_y_via_local_no_van_juntos(self):
        self.assertEqual(self.copiar("--via-local", str(self.base), aplicar=False), 1)


class Decisiones(unittest.TestCase):
    def setUp(self):
        instalar_foto(self)

    def ensayo(self, outlook=0, problemas=()):
        return {"gates": {"outlook_abierto": outlook, "problemas": list(problemas)}}

    def test_esperar_saca_la_foto_recien_con_dos_chequeos_cerrados(self):
        self.assertEqual(foto_remota.listo_para_foto(self.ensayo(), 0, 2), ("esperar", 1))
        self.assertEqual(foto_remota.listo_para_foto(self.ensayo(), 1, 2), ("foto", 2))

    def test_reabrir_el_cliente_reinicia_la_cuenta(self):
        self.assertEqual(foto_remota.listo_para_foto(
            self.ensayo(1, ["Outlook abierto (X, sesion 2): lo cierra la persona; no se fuerza"]), 1, 2), ("esperar", 0))

    def test_otro_problema_corta_aunque_el_cliente_este_cerrado(self):
        self.assertEqual(foto_remota.listo_para_foto(self.ensayo(0, ["espacio en C:\\: 1 GB libres"]), 1, 2),
                         ("cortar", 0))

    def test_subida_directa_no_corta_por_espacio_local(self):
        d = self.ensayo(0, ["espacio en C:\\: 17.5 GB libres para 34.7 GB + 10 %"])
        self.assertEqual(foto_remota.listo_para_foto(d, 1, 2, subida=True), ("foto", 2))
        self.assertEqual(foto_remota.listo_para_foto(
            self.ensayo(0, ["espacio en C:\\: 1 GB", "falta X.pst"]), 1, 2, subida=True), ("cortar", 0))

    @unittest.skipUnless(os.name == "nt", "usa rutas con letra de unidad: solo Windows")
    @unittest.skipUnless(os.name == "nt", "una ruta con letra de unidad solo se resuelve en Windows")
    def test_unc_del_share_administrativo(self):
        self.assertEqual(foto_remota.unc("PC-DOS", r"C:\ProgramData\foto\20261028_190000"),
                         r"\\PC-DOS\C$\ProgramData\foto\20261028_190000")

    def test_limpiar_exige_cada_pst_subido_con_la_misma_huella_y_sello(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            man = {"sello": SELLO, "pst": [{"archivo": "a.pst", "bytes": 3, "sha256": "a" * 64},
                                           {"archivo": "b.pst", "bytes": 3, "sha256": "b" * 64}]}
            lote = base / "20261028 correo a de ABC"
            lote.mkdir()
            (lote / "a.pst").write_bytes(b"abc")
            (lote / "manifest_lote.json").write_text(json.dumps(
                {"archivo": "a.pst", "sha256": "a" * 64, "foto": {"sello": SELLO}}), encoding="utf-8")
            otro = base / "20261028 correo b de ABC"
            otro.mkdir()
            (otro / "b.pst").write_bytes(b"abc")
            (otro / "manifest_lote.json").write_text(json.dumps(
                {"archivo": "b.pst", "sha256": "b" * 64, "foto": {"sello": "20261028_200000"}}), encoding="utf-8")
            encontrados, faltantes = foto_remota.subidos(man, str(base))
            self.assertEqual(list(encontrados), ["a.pst"])
            self.assertEqual(faltantes, ["b.pst"])  # otra foto (otro sello) no avala esta

    def test_nombre_de_lote_con_la_configuracion(self):
        self.assertEqual(foto_remota.nombre_lote("20261028", "uno@ejemplo.test.pst", "ABC"),
                         "20261028 correo uno@ejemplo.test de ABC")
        for de in ("ABCDE", "abc", "AB1", "AB\n"):
            with self.subTest(de), self.assertRaises(SystemExit):
                foto_remota.nombre_lote("20261028", "x.pst", de)
        for fecha, archivo in (("2026", "x.pst"), ("20261028", "a:b.pst")):
            with self.assertRaises(SystemExit):
                foto_remota.nombre_lote(fecha, archivo, "ABC")
        config.registrar(dict(config._vigente()[0], **{"lotes.nombre": "{iniciales}-{fecha}-{casilla}",
                                                        "aprobacion.formato_iniciales": "[a-z]{3}"}))
        self.assertEqual(foto_remota.nombre_lote("20261028", "uno.pst", "abc"), "abc-20261028-uno")
        with self.assertRaises(SystemExit):
            foto_remota.nombre_lote("20261028", "uno.pst", "ABC")


class Equipos(unittest.TestCase):
    """Los verbos de `foto-remota` sobre un transporte falso."""

    GATES = {"destino": "E:\\Ejemplo\\foto\\" + SELLO, "total_bytes": 10, "libre_bytes": 10 ** 9, "outlook_abierto": 0,
             "problemas": [], "pst": [{"origen": "C:\\U\\uno.pst", "archivo": "uno.pst", "bytes": 10}]}

    def setUp(self):
        self.t = instalar_foto(self)

    def main(self, *argv, transp=None):
        if transp is not None:
            transporte.registrar(transp)
            self.t = transp
        return _salida(foto_remota.main, list(argv))

    def test_el_script_se_arma_con_la_configuracion_y_llega_con_sus_argumentos(self):
        t = TransporteEquipo({"pc": PC, "gates": self.GATES, "resultado": "ensayo hecho"})
        rc, salida, _ = self.main("ensayo", PC, "--pst", "C:\\U\\uno.pst", "--pst", "D:\\dos.pst", transp=t)
        self.assertEqual(rc, 0)
        (llamada,) = t.equipos
        self.assertEqual((llamada["equipo"], llamada["script"]), (PC, "foto_pst_remoto.ps1"))
        self.assertEqual(llamada["args"], ("ensayo", "C:\\U\\uno.pst|D:\\dos.pst", "E:\\Ejemplo\\foto", "", "CLIENTE", ""))
        texto = llamada["texto"]
        self.assertNotIn("{{", texto)
        self.assertIn("[string]$Destino = 'E:\\Ejemplo\\foto'", texto)
        self.assertIn('function NombreTarea { "Ejemplo-Foto-$Sello" }', texto)
        self.assertEqual(texto.count("-TaskPath '\\Ejemplo\\'"), 3)
        self.assertIn("ensayo hecho", salida)

    def test_el_proceso_de_prueba_viaja_al_script(self):
        t = TransporteEquipo({"pc": PC, "gates": self.GATES, "resultado": "x"})
        self.main("--proceso", "FALSO", "ensayo", PC, transp=t)
        self.assertEqual(t.equipos[0]["args"][4], "FALSO")

    def test_relevar_guarda_y_cuenta(self):
        relevamiento = {"pc": PC, "equipo": {"dominio": "ejemplo.test"}, "outlook": {"version": "16", "abierto": []},
                        "pst": [{"gb": 1.5, "ruta": "C:\\U\\uno.pst", "escrito_utc": "2026-01-01T00:00:00Z"}],
                        "pst_total_gb": 1.5, "discos": [], "errores_busqueda": ["D:\\x"]}
        t = TransporteEquipo(relevamiento)
        with tempfile.TemporaryDirectory() as d:
            destino = Path(d) / "rel.json"
            rc, salida, _ = self.main("relevar", PC, "--json", str(destino), transp=t)
            self.assertEqual(json.loads(destino.read_text(encoding="utf-8"))["pst_total_gb"], 1.5)
        self.assertEqual(rc, 0)
        self.assertIn("total .pst: 1.5 GB", salida)
        self.assertIn("carpetas que no se pudieron listar: 1", salida)

    def test_una_falla_del_equipo_sale_con_el_texto_del_transporte(self):
        rc, _, errores = self.main("relevar", PC, transp=TransporteEquipo((None, "WinRM: no contesta")))
        self.assertIsInstance(rc, str)
        self.assertEqual(rc, f"{PC}: fallo remoto:\nWinRM: no contesta")

    def test_aplicar_rehusa_con_problemas_y_dice_cuales(self):
        gates = dict(self.GATES, problemas=["Outlook abierto (X, sesion 1): lo cierra la persona"], outlook_abierto=1)
        rc, salida, _ = self.main("aplicar", PC, transp=TransporteEquipo({"pc": PC, "gates": gates, "resultado": "rehusa"}))
        self.assertEqual(rc, 1)
        self.assertIn("!! Outlook abierto", salida)

    @unittest.skipUnless(os.name == "nt", "usa rutas con letra de unidad: solo Windows")
    @unittest.skipUnless(os.name == "nt", "la carpeta de la foto lleva letra de unidad: solo se resuelve en Windows")
    def test_aplicar_cuenta_lo_copiado_y_guarda_el_manifiesto(self):
        manifiesto = {"pst": [{"archivo": "uno.pst", "sha256": "a" * 64, "duracion_s": 2}], "corte_utc": "2026-10-28T22:00:00Z",
                      "carpeta": "E:\\Ejemplo\\foto\\" + SELLO, "completo": True}
        t = TransporteEquipo({"pc": PC, "gates": self.GATES, "manifiesto": manifiesto, "resultado": "foto completa"})
        with tempfile.TemporaryDirectory() as d:
            destino = Path(d) / "m.json"
            rc, salida, _ = self.main("aplicar", PC, "--json", str(destino), transp=t)
            self.assertEqual(json.loads(destino.read_text(encoding="utf-8")), manifiesto)
        self.assertEqual(rc, 0)
        self.assertIn(f"\\\\{PC}\\E$\\Ejemplo\\foto\\{SELLO}", salida)

    @unittest.skipUnless(os.name == "nt", "usa rutas con letra de unidad: solo Windows")
    @unittest.skipUnless(os.name == "nt", "la carpeta de la foto lleva letra de unidad: solo se resuelve en Windows")
    def test_esperar_saca_la_foto_con_dos_chequeos_seguidos_con_el_cliente_cerrado(self):
        abierto = {"pc": PC, "gates": dict(self.GATES, outlook_abierto=1, problemas=["Outlook abierto (X)"]), "resultado": "r"}
        cerrado = {"pc": PC, "gates": self.GATES, "resultado": "r"}
        manifiesto = {"pst": [], "corte_utc": "2026-10-28T22:00:00Z", "carpeta": "E:\\Ejemplo\\foto\\" + SELLO, "completo": True}
        t = TransporteEquipo(abierto, cerrado, cerrado, {"pc": PC, "gates": self.GATES, "manifiesto": manifiesto,
                                                         "resultado": "foto completa"})
        with mock.patch.object(foto_remota.time, "sleep") as dormir:
            rc, salida, _ = self.main("esperar", PC, "--desde", "00:00", "--hasta", "00:00", "--cada", "7", "--pst",
                                      "C:\\U\\uno.pst", transp=t)
        self.assertEqual(rc, 0, salida)
        self.assertEqual([c["args"][0] for c in t.equipos], ["ensayo", "ensayo", "ensayo", "aplicar"])
        self.assertEqual([c.args[0] for c in dormir.call_args_list], [7, 7])
        self.assertIn("Outlook abierto: espero", salida)
        self.assertIn("saco la foto", salida)

    def test_las_opciones_de_esperar_salen_de_la_configuracion(self):
        config.registrar(dict(config._vigente()[0], **{"outlook.pc.espera": {"desde": "20:00", "cada_s": 30, "max_h": 4}}))
        rc, salida, _ = self.main("esperar", "--help")
        ayuda = " ".join(salida.split())
        self.assertIn("(default 20:00)", ayuda)
        self.assertIn("(default 23:30)", ayuda)                  # lo que no se dijo, el defecto del contrato
        self.assertIn("segundos entre chequeos (default 30)", ayuda)
        self.assertIn("(default 4 h)", ayuda)

    def test_el_nombre_del_equipo_lo_valida_el_transporte_si_sabe_y_si_no_el_componente(self):
        sin = TransporteEquipo({"pc": "PC-UNO", "gates": self.GATES, "resultado": "x"})
        self.main("ensayo", "pc-uno", transp=sin)
        self.assertEqual(sin.equipos[0]["equipo"], "PC-UNO")
        rc, _, _ = self.main("ensayo", "no valido!", transp=sin)
        self.assertIn("nombre de PC invalido: 'no valido!'", rc)
        vistos = []
        con = TransporteEquipo({"pc": "X", "gates": self.GATES, "resultado": "x"},
                               validar_equipo=lambda pc: vistos.append(pc) or pc.lower())
        self.main("ensayo", "PC-TRES", transp=con)
        self.assertEqual((vistos, con.equipos[0]["equipo"]), (["PC-TRES"], "pc-tres"))

    def test_host_lo_decide_el_transporte(self):
        sin = TransporteEquipo({"pc": PC, "gates": self.GATES, "resultado": "x"})
        rc, _, _ = self.main("--host", "10.0.0.9", "ensayo", PC, transp=sin)
        self.assertEqual(rc, "--host: el transporte registrado no sabe conectar por una IP")
        ips = []
        con = TransporteEquipo({"pc": PC, "gates": self.GATES, "resultado": "x"}, forzar_destino=ips.append)
        self.assertEqual(self.main("--host", "10.0.0.9", "ensayo", PC, transp=con)[0], 0)
        self.assertEqual(ips, ["10.0.0.9"])

    def test_censo_lo_toma_el_proveedor_de_fuente_con_censo_remoto(self):
        censo = {"stores": [{"nombre": "uno", "items": 3, "carpetas": [{}, {}], "bytes_archivo": 2000000000,
                             "cuentas_que_entregan": ["uno@ejemplo.test"], "segundos": 4}]}
        t = TransporteEquipo(censo)
        with tempfile.TemporaryDirectory() as d:
            destino = Path(d) / "censo.json"
            rc, salida, _ = self.main("censo", PC, "--json", str(destino), "--segundos", "60", transp=t)
            self.assertEqual(json.loads(destino.read_text(encoding="utf-8")), censo)
        self.assertEqual(rc, 0)
        self.assertEqual((t.equipos[0]["script"], t.equipos[0]["args"][1]), ("censo_carpetas_remoto.ps1", "60"))
        self.assertIn("uno: 3 items en 2 carpetas · archivo 2.00 GB", salida)

    def test_censo_sin_proveedor_con_censo_remoto_no_aplica(self):
        config.registrar(dict(config._vigente()[0], **{"proveedores.fuente": ["ad"]}))
        with tempfile.TemporaryDirectory() as d, self.assertRaises(NoAplica):
            foto_remota.main(["censo", PC, "--json", str(Path(d) / "c.json")])

    def test_censo_con_error_en_la_sesion_de_la_persona(self):
        rc, _, _ = self.main("censo", PC, "--json", os.devnull, transp=TransporteEquipo({"error": "cliente cerrado"}))
        self.assertEqual(rc, f"{PC}: el censo fallo en la sesion de la persona: cliente cerrado")
        rc, _, _ = self.main("censo", PC, "--json", os.devnull, transp=TransporteEquipo((None, "sin red")))
        self.assertEqual(rc, f"{PC}: fallo remoto:\nsin red")


class SubidaDirecta(unittest.TestCase):
    """`preparar` con el servidor de archivos simulado: el permiso temporal pasa por `permisos.temporal_lote`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.base = d / "Lotes"
        self.base.mkdir()
        self.trabajo = d / "trabajo"
        self.trabajo.mkdir()
        gates = dict(Equipos.GATES, pst=[{"origen": "C:\\U\\uno@ejemplo.test.pst", "archivo": "uno@ejemplo.test.pst",
                                          "bytes": 10}])
        self.t = instalar_foto(self, TransporteEquipo({"pc": PC, "gates": gates, "resultado": "ok"}, servidor=[
            (0, json.dumps({"Sid": "S-1-5-21-1-2-3-1001", "Sddl": "D:(A;;FA;;;SY)", "Explicitas": 0}), ""),
            (0, json.dumps({"Explicitas": 1, "Respaldo": "respaldo-1.txt"}), "")]))
        self.lote = "20261028 correo uno@ejemplo.test de ABC"

    def preparar(self, *extra):
        return _salida(foto_remota.main, ["preparar", PC, "--de", "ABC", "--fecha", "20261028", "--trabajo",
                                           str(self.trabajo), "--base", str(self.base)] + list(extra))

    def test_ensayo_dice_la_cuenta_de_equipo_y_no_escribe(self):
        rc, salida, _ = self.preparar()
        self.assertEqual(rc, 0)
        self.assertIn(f"ACE temporal: EJEMPLO\\{PC}$ Modify (heredable) en cada carpeta, con respaldo de la DACL en _acl", salida)
        self.assertIn("ENSAYO: nada escrito. Repetir con --aplicar (con el OK de quien aprueba).", salida)
        self.assertFalse((self.base / self.lote).exists())
        self.assertEqual(self.t.llamadas, [])

    def test_aplicar_crea_la_carpeta_pide_el_permiso_temporal_y_deja_el_plan(self):
        rc, salida, _ = self.preparar("--aplicar")
        self.assertEqual(rc, 0, salida)
        self.assertTrue((self.base / self.lote).is_dir())
        plan = json.loads((self.trabajo / "plan_subida.json").read_text(encoding="utf-8"))
        self.assertEqual((plan["pc"], plan["items"][0]["lote"]), (PC, self.lote))
        estado, agregar = self.t.llamadas
        self.assertEqual((estado["op"], estado["nivel"], estado["script"]), ("servidor", "archivos", "lote-escritura-pc.ps1"))
        carpeta = "D:\\Datos\\Lotes\\" + self.lote
        self.assertEqual(estado["params"], {"Carpeta": carpeta, "Pc": PC, "Modo": "Estado"})
        self.assertEqual(agregar["params"], {"Carpeta": carpeta, "Pc": PC, "Modo": "Agregar",
                                             "Esperado": "D:(A;;FA;;;SY)", "Aplicar": True})
        self.assertIn("'D:\\Datos\\Lotes\\'", agregar["texto"])    # la plantilla armada con `lotes.base_servidor`
        self.assertTrue((self.trabajo / f"dacl_previa_{self.lote}.json").is_file())

    def test_el_script_o_el_transporte_que_fallan_cortan_con_su_mensaje(self):
        self.t.respuestas["servidor"] = [(1, "", "lote-escritura-pc.ps1 falló en el servidor")]
        rc, _, _ = self.preparar("--aplicar")
        self.assertEqual(rc, "lote-escritura-pc.ps1 falló en el servidor")

    def test_sin_permisos_con_temporal_lote_no_aplica(self):
        config.registrar(dict(config._vigente()[0], **{"proveedores.permisos": "ninguno"}))
        with self.assertRaises(NoAplica):
            foto_remota._dc({"Carpeta": "x", "Pc": PC, "Modo": "Estado"})

    def test_sin_la_carpeta_de_lotes_del_servidor_es_error_de_configuracion(self):
        config.reiniciar()
        importlib.reload(foto_remota)
        with self.assertRaises(ConfigError):
            foto_remota._base_dc()


class ProveedorAd(unittest.TestCase):
    """El proveedor `ad` de `archivo.fuente/1`: relevar, foto, subida_directa y limpiar."""

    def setUp(self):
        instalar_foto(self)

    def test_valida_como_proveedor(self):
        from archivo import puntos
        prov = dict(puntos.proveedores("fuente"))["ad"]
        self.assertEqual(prov.capacidades, frozenset({"relevar", "foto", "subida_directa", "limpiar"}))

    def test_relevar_y_foto(self):
        t = TransporteEquipo({"pc": PC, "relevado": True}, {"pc": PC, "gates": {}}, {"pc": PC, "manifiesto": {}})
        transporte.registrar(t)
        self.assertEqual(foto_remota.relevar(PC), {"pc": PC, "relevado": True})
        self.assertEqual(foto_remota.foto(PC, ["C:\\U\\uno.pst"])["gates"], {})
        foto_remota.foto(PC, (), SELLO, aplicar=True)
        self.assertEqual([c["args"][:4] for c in t.equipos], [
            ("relevar", "", "E:\\Ejemplo\\foto", ""), ("ensayo", "C:\\U\\uno.pst", "E:\\Ejemplo\\foto", ""),
            ("aplicar", "", "E:\\Ejemplo\\foto", SELLO)])

    def test_subida_directa_sin_aplicar_solo_revisa(self):
        with tempfile.TemporaryDirectory() as d:
            plan = Path(d) / "plan_subida.json"
            plan.write_text(json.dumps({"pc": PC, "items": [{"lote": "L", "destino": str(Path(d) / "no-existe")}]}),
                            encoding="utf-8")
            r = foto_remota.subida_directa(PC, plan)
        self.assertEqual((r["ok"], r["codigo"]), (False, None))
        self.assertEqual(len(r["problemas"]), 1)
        self.assertIn("no existe", r["problemas"][0])

    def test_limpiar_pide_el_sello_y_dice_por_que_rehusa(self):
        with self.assertRaises(ValueError):
            foto_remota.limpiar(PC)
        with tempfile.TemporaryDirectory() as d:
            carpeta = Path(d) / "foto"
            (carpeta).mkdir()
            with mock.patch.object(foto_remota, "unc", lambda pc, ruta: str(carpeta)):
                (carpeta / "manifest_foto.json").write_text(json.dumps(
                    {"sello": SELLO, "pst": [{"archivo": "a.pst", "bytes": 1, "sha256": "a" * 64}]}), encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()):
                    r = foto_remota.limpiar(PC, sello=SELLO, base=d)                    # ensayo, nada subido
                    self.assertEqual((r["ok"], r["codigo"]), (False, 1))
                    r = foto_remota.limpiar(PC, aplicar=True, sello=SELLO, base=d)
        self.assertEqual(r["ok"], False)
        self.assertIn("no se borra la foto", r["motivo"])


class Plantilla(unittest.TestCase):
    def setUp(self):
        instalar_foto(self)

    def test_se_arma_sin_marcadores_en_ascii_y_con_los_valores_por_defecto(self):
        texto = permisos.armar("foto_pst_remoto")
        self.assertNotIn("{{", texto)
        self.assertTrue(all(ord(c) < 128 for c in texto))
        config.reiniciar()
        texto = permisos.armar("foto_pst_remoto")
        self.assertIn("[string]$Destino = 'C:\\ProgramData\\archivo\\foto'", texto)
        self.assertIn('"archivo-foto-$Sello"', texto)
        self.assertIn("-TaskPath '\\archivo\\'", texto)

    def test_un_valor_que_rompe_las_comillas_es_error(self):
        for clave, valor in (("outlook.pc.carpeta_foto", "C:\\a'b"), ("outlook.pc.tarea_prefijo", "a$b"),
                             ("outlook.pc.tarea_carpeta", "\\a\nb\\")):
            with self.subTest(clave):
                config.registrar(dict(config._vigente()[0], **{clave: valor}))
                with self.assertRaises(ConfigError):
                    permisos.armar("foto_pst_remoto")

    def test_los_modos_son_los_de_siempre(self):
        texto = permisos.armar("foto_pst_remoto")
        self.assertIn("Modo desconocido '$Modo' (relevar | ensayo | aplicar | limpiar | programar | subir | estado | retirar)",
                      texto)
        for modo in ("relevar", "programar", "subir", "estado", "retirar", "limpiar"):
            self.assertIn(f"    '{modo}' {{", texto)


if __name__ == "__main__":
    unittest.main()
