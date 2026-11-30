"""ingesta_viva: la corrida desatendida de la captura viva, sobre un mundo inventado en un temporal.

El store es una carpeta local, el antivirus y el cliente SMB son dobles, la casilla IMAP está en memoria. Se prueba: la
ACL antes del primer `.eml`, los pendientes de metadatos, dos corridas = mismo resultado, el lock ajeno y el viejo, la
corrida cortada que se completa sin duplicar, la señal TERM, el cuadre del día, `indice`, `registro` y `lock`, la
cadena `captura bajar` → `correr` → `captura purgar`, y que con `permisos = "ninguno"` y con una captura sin metadatos
la corrida termina bien sin pedir ningún secreto.
"""
import argparse
import contextlib
import datetime
import hashlib
import importlib
import io
import json
import os
import signal
import sqlite3
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)

import test_captura as tc  # noqa: E402  (el módulo: así no se descubren dos veces sus clases)
from archivo import acl_smb, captura, config, ingerir, ingesta_viva, secretos, vistas  # noqa: E402
from archivo.comparar import casos, mundo  # noqa: E402
from archivo.errores import ConfigError, NoAplica  # noqa: E402
from archivo.nucleo import bitacora, lock_store, modelo, store_fs  # noqa: E402
from test_acl_smb import SMBFalso  # noqa: E402
from test_plugin_ad import instalar as instalar_ad  # noqa: E402

AHORA = datetime.datetime(2026, 1, 14, 13, 0, tzinfo=datetime.timezone.utc)   # una hora después de generar el lote
MODULOS = ("archivo.captura", "archivo.ingesta_viva")


class AntivirusLimpio:
    def escanear(self, datos):
        return "limpio", None

    def disponible(self):
        return True


@contextlib.contextmanager
def en_silencio():
    """Lo que imprime una corrida (su salida y la traza de una falla que la prueba provoca a propósito)."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def sids_conocidos():
    """Un SID para el grupo de cada identidad del padrón de juguete (menos HUG y las listas: «sin grupo»), el del piloto
    y los dobles."""
    sids = {f"lectores-{s}": f"S-1-5-21-1-2-3-{1100 + i}" for i, s in enumerate(("ANA", "BEA", "CAR", "DAN", "EVA",
                                                                                   "FER", "GIO"))}
    sids["lectores-piloto"] = "S-1-5-21-1-2-3-1200"
    for i, doble in enumerate(sorted(casos.DOBLES.values())):
        sids[doble] = f"S-1-5-21-1-2-3-{1400 + i}"
    return sids


def recargar():
    for nombre in MODULOS:
        importlib.reload(importlib.import_module(nombre))


def instalar(caso, **extra):
    """Una instalación inventada con directorio y permisos por AD (el transporte es un doble), almacén local y captura
    mailcow; recarga los módulos que leen la configuración al importarse y los deja como estaban al terminar."""
    caso.addCleanup(recargar)          # se corre al final: después de que `instalar_ad` vuelva la configuración
    extra.setdefault("proveedores", {}).setdefault("captura", "mailcow")
    extra.setdefault("captura", {}).setdefault("host", "imap.ejemplo.test")
    transp = instalar_ad(caso, **extra)
    recargar()
    return transp


def _sha(ruta):
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


def _claves(ruta):
    con = sqlite3.connect(str(ruta))
    try:
        return sorted(r[0] for r in con.execute("SELECT clave FROM mensajes"))
    finally:
        con.close()


class ConBase(unittest.TestCase):
    """Un mundo de la ingesta viva: `base/` (un lote de captura con cinco mensajes, sus metadatos, el padrón), un store
    vacío y el SMB de juguete."""

    def setUp(self):
        instalar(self)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.d = Path(self._tmp.name)
        self.m = mundo.Mundo(self.d)
        casos.padron(self.m, "base/padron_correo.json", hash_con=None)
        casos.clasificacion(self.m)
        self.msgs = casos.mensajes_viva(self.m)
        self.m.lote_captura("base/lotes/ar/C1.tar", casos.CASILLA_VIVA, self.msgs, lote="C1",
                            generado="2026-01-14T12:00:00+00:00")
        self.m.metadatos("base", casos.DIA_VIVO, casos.meta_viva())
        self.m.store("store")
        self.base, self.store = self.d / "base", self.d / "store"
        self.smb = SMBFalso(sids_conocidos())

    def c(self, ahora=AHORA, **kw):
        a = argparse.Namespace(
            base=str(self.base), store=str(self.store), lotes=str(self.base / "lotes"), meta=str(self.base / "meta"),
            padron=str(self.base / "padron_correo.json"), clasificacion=str(self.d / "clasificacion.json"),
            antivirus="127.0.0.1:1", sombra=True, pendiente_horas=48, runtime=str(self.base / "run"),
            smb_servidor="x", smb_share="x", smb_raiz="x", aplicar=True, permitir_store_local=True,
            escaner=AntivirusLimpio(), cliente_smb=self.smb, ahora=ahora)
        for k, v in kw.items():
            setattr(a, k, v)
        return a

    def correr(self, **kw):
        with en_silencio():
            estado = ingesta_viva.correr(self.c(**kw))
        guardado = self.base / "estado_ingesta.json"
        if guardado.is_file():
            self.assertEqual(json.loads(guardado.read_text(encoding="utf-8")), estado)
        return estado

    def foto(self):
        reg = ingerir.registro_leer(self.store / "_log" / "registro.sqlite")
        archivos = sorted(str(p.relative_to(self.store)) for p in self.store.rglob("*")
                          if p.is_file() and p.name != "ingesta.lock")
        return reg, archivos

    def meta_c4(self):
        casos_meta = [r for r in casos.meta_viva(sin=()) if r["message_id"] == "c4@cliente.test"]
        self.m.metadatos("base", "20260116", casos_meta)


class Orquestador(ConBase):
    def test_corrida_completa_y_estado(self):
        e = self.correr()
        for k in ("generado", "ok", "lotes_ingeridos", "mensajes", "cuarentena", "malware", "sin_explicar",
                  "identidades_sin_grupo", "error", "indice", "avisos", "omitida", "padron_hash", "duracion_s"):
            self.assertIn(k, e)
        self.assertTrue(e["ok"], e["error"])
        self.assertEqual((e["lotes_ingeridos"], e["cuarentena"], e["pendientes_meta"]), (1, 1, 1))
        self.assertEqual(e["mensajes"], 4, "uno queda esperando sus metadatos")
        reg, archivos = self.foto()
        self.assertEqual(len(reg), 3)
        self.assertEqual(len([a for a in archivos if a.startswith("_cuarentena")]), 1)
        self.assertTrue((self.store / "_vistas" / "DAN" / "current.json").is_file())
        self.assertTrue(e["indice"]["ok"])
        self.assertIsNone(lock_store.leer(self.store), "el lock se suelta")
        self.assertFalse((self.base / "ingesta" / "corrida").exists(), "el diario se cierra")

    def test_la_acl_va_antes_del_primer_eml(self):
        carpetas_con_archivos = []
        agregar = self.smb.agregar

        def vigilante(rel, sid, mascara, herencia):
            carpeta = self.store.joinpath(*rel.split("\\"))
            if carpeta.is_dir() and any(p.is_file() for p in carpeta.rglob("*")):
                carpetas_con_archivos.append(rel)
            return agregar(rel, sid, mascara, herencia)
        self.smb.agregar = vigilante
        e = self.correr()
        self.assertTrue(e["ok"], e["error"])
        self.assertTrue(self.smb.agregados, "se pusieron ACE")
        self.assertEqual(carpetas_con_archivos, [])

    def test_las_identidades_sin_grupo_se_avisan_y_no_reciben_ace(self):
        self.smb.conocidos.pop("lectores-DAN")
        e = self.correr()
        self.assertTrue(e["ok"], e["error"])
        self.assertIn("DAN", e["identidades_sin_grupo"])
        self.assertFalse([a for a in self.smb.agregados if a[1] == "S-1-5-21-1-2-3-1103"], "sin grupo, sin ACE")

    def test_dos_corridas_mismo_resultado(self):
        self.correr()
        foto1 = self.foto()
        e2 = self.correr()
        self.assertTrue(e2["ok"])
        self.assertEqual((e2["lotes_ingeridos"], e2["mensajes"]), (0, 0))
        self.assertEqual(self.foto(), foto1, "la segunda corrida no cambia el store ni los índices")

    def test_el_ensayo_no_escribe(self):
        e = self.correr(aplicar=False)
        self.assertTrue(e["ok"])
        self.assertEqual(e["mensajes"], 4)
        self.assertFalse((self.base / "estado_ingesta.json").exists())
        self.assertEqual(list((self.store / "store").rglob("*.eml")), [])

    def test_lo_pendiente_entra_cuando_llegan_sus_metadatos(self):
        self.correr()
        self.meta_c4()
        e = self.correr(ahora=AHORA + datetime.timedelta(hours=2))
        self.assertEqual((e["mensajes"], e["pendientes_meta"], e["sin_metadatos_vencido"]), (1, 0, 0))
        self.assertEqual(len(ingerir.registro_leer(self.store / "_log" / "registro.sqlite")), 4)

    def test_sin_metadatos_entra_a_las_48_horas(self):
        self.correr()
        e = self.correr(ahora=AHORA + datetime.timedelta(hours=49))
        self.assertEqual((e["mensajes"], e["pendientes_meta"], e["sin_metadatos_vencido"]), (1, 0, 1))

    def test_un_lote_que_sigue_esperando_no_se_reabre(self):
        self.correr()
        with mock.patch.object(ingesta_viva.ingerir, "ingerir", wraps=ingerir.ingerir) as ing:
            e = self.correr(ahora=AHORA + datetime.timedelta(hours=1))
        self.assertEqual(ing.call_count, 0)
        self.assertEqual((e["mensajes"], e["pendientes_meta"]), (0, 1))
        self.meta_c4()
        with mock.patch.object(ingesta_viva.ingerir, "ingerir", wraps=ingerir.ingerir) as ing:
            e = self.correr(ahora=AHORA + datetime.timedelta(hours=2))
        self.assertEqual(ing.call_count, 1, "llegaron sus metadatos: se reabre")
        self.assertEqual((e["mensajes"], e["pendientes_meta"]), (1, 0))

    def test_lote_sigue_esperando_depende_del_plazo_y_del_message_id(self):
        self.correr()
        con = bitacora.abrir(self.base / "ingesta" / "ingesta.sqlite")
        lote = bitacora.lotes_con_pendientes(con)[0]
        meta = ingesta_viva._captura().cargar_metadatos(self.base / "meta")
        self.assertTrue(ingesta_viva.lote_sigue_esperando(con, lote, meta, AHORA, 48))
        self.assertFalse(ingesta_viva.lote_sigue_esperando(con, lote, meta, AHORA + datetime.timedelta(hours=49), 48))
        con.execute("UPDATE mensajes SET message_id = NULL WHERE estado = 'pendiente'")
        self.assertFalse(ingesta_viva.lote_sigue_esperando(con, lote, meta, AHORA, 48), "sin Message-ID: se reabre")
        con.close()

    def test_el_cuadre_no_se_repite_si_el_store_no_cambio(self):
        with mock.patch.object(ingesta_viva.vistas, "cuadre_indice", wraps=vistas.cuadre_indice) as cq:
            e1 = self.correr()
        self.assertEqual(cq.call_count, 3, "store nuevo: al empezar, al copiar el registro ausente y al final")
        with mock.patch.object(ingesta_viva.vistas, "cuadre_indice", wraps=vistas.cuadre_indice) as cq:
            e2 = self.correr(ahora=AHORA + datetime.timedelta(hours=1))
        self.assertEqual(cq.call_count, 0, "nada cambió: vale el cuadre verde de hoy")
        self.assertEqual({k: v for k, v in e2["indice"].items() if k != "verificado"}, e1["indice"])
        self.assertEqual(e2["indice"]["verificado"], ingesta_viva._iso(AHORA))
        with mock.patch.object(ingesta_viva.vistas, "cuadre_indice", wraps=vistas.cuadre_indice) as cq:
            self.correr(ahora=AHORA + datetime.timedelta(hours=24))
        self.assertEqual(cq.call_count, 1, "otro día: un cuadre completo de fondo")

    def test_el_cuadre_se_rehace_si_cambia_el_registro(self):
        self.correr()
        ruta = self.store / "_log" / "registro.sqlite"
        st = ruta.stat()
        os.utime(ruta, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        with mock.patch.object(ingesta_viva.vistas, "cuadre_indice", wraps=vistas.cuadre_indice) as cq:
            self.correr(ahora=AHORA + datetime.timedelta(hours=1))
        self.assertEqual(cq.call_count, 1)

    def test_lock_ajeno_se_saltea_y_viejo_es_error(self):
        lock_store.tomar_sesion(self.store, dueno="pc:alguien")
        e = self.correr()
        self.assertTrue(e["ok"])
        self.assertIn("pc:alguien", e["omitida"])
        self.assertIsNone(e["indice"])
        self.assertFalse((self.store / "_log" / "registro.sqlite").exists(), "no escribió nada")
        info = json.loads((self.store / "_log" / "ingesta.lock").read_text(encoding="utf-8"))
        viejo = "2025-12-01T00:00:00+00:00"
        info.update(tomado=viejo, refrescado=viejo)
        (self.store / "_log" / "ingesta.lock").write_text(json.dumps(info), encoding="utf-8")
        e = self.correr()
        self.assertFalse(e["ok"])
        self.assertIn("VIEJO", e["error"])

    def test_el_dueno_del_lock_sale_de_la_configuracion(self):
        instalar(self, servicio={"dueno_lock": "servicio.test:ingesta"})
        self.assertEqual(ingesta_viva.DUENO, "servicio.test:ingesta")
        visto = []
        real = lock_store.tomar

        def espiar(raiz, dueno=None, proceso="?", ahora=None):
            visto.append(dueno)
            return real(raiz, dueno=dueno, proceso=proceso, ahora=ahora)
        with mock.patch.object(ingesta_viva.lock_store, "tomar", espiar):
            self.assertTrue(self.correr()["ok"])
        self.assertEqual(visto, ["servicio.test:ingesta"])

    def test_corrida_cortada_se_completa_sin_duplicar(self):
        with mock.patch.object(ingesta_viva.vistas, "publicar_incremental", side_effect=OSError("se cayó el SMB")):
            e = self.correr()
        self.assertFalse(e["ok"])
        self.assertIn("se cayó el SMB", e["error"])
        self.assertTrue((self.base / "ingesta" / "corrida" / "corrida.json").is_file())
        self.assertIsNone(lock_store.leer(self.store), "el lock se suelta aunque falle")
        e2 = self.correr()
        self.assertTrue(e2["ok"], e2["error"])
        self.assertTrue(any("corrida cortada" in a for a in e2["avisos"]))
        self.assertEqual(e2["mensajes"], 0, "lo ya escrito no se reingiere")
        reg, archivos = self.foto()
        self.assertEqual(len(reg), 3)
        self.assertEqual(len([a for a in archivos if a.endswith(".eml") and a.startswith("store")]), 3)
        con = bitacora.abrir(self.base / "ingesta" / "ingesta.sqlite")
        self.assertEqual(bitacora.conteos(con), {"ingerido": 4, "pendiente": 1})
        sin_huella = con.execute("SELECT COUNT(*) FROM mensajes WHERE destino IN ('guardado','cuarentena') "
                                 "AND sha256_store IS NULL").fetchone()[0]
        con.close()
        self.assertEqual(sin_huella, 0)
        self.assertTrue(vistas.cuadre_indice(self.store)["ok"])

    def test_corrida_cortada_al_releer_el_diario(self):
        with mock.patch.object(ingesta_viva.Corrida, "filas", side_effect=json.JSONDecodeError("x", "", 0)):
            e = self.correr()
        self.assertFalse(e["ok"])
        self.assertEqual(len(ingerir.registro_leer(self.store / "_log" / "registro.sqlite")), 3)
        self.assertFalse((self.store / "_indice" / "colectivo" / "current.json").exists(), "sin índice publicado")
        e2 = self.correr()
        self.assertTrue(e2["ok"], e2["error"])
        self.assertEqual(e2["mensajes"], 0)
        self.assertEqual((e2["indice"]["registro"], e2["indice"]["indice"], e2["indice"]["faltan"]), (3, 3, 0))

    def test_term_durante_la_publicacion_suelta_el_lock_y_reanuda_sin_duplicar(self):
        def detener(*_args, **_kw):
            ingesta_viva.terminar_por_senal(15, None)
        with mock.patch.object(ingesta_viva.vistas, "publicar_incremental", side_effect=detener):
            with self.assertRaises(SystemExit) as salida, en_silencio():
                ingesta_viva.correr(self.c())
        self.assertEqual(salida.exception.code, 143)
        self.assertIsNone(lock_store.leer(self.store))
        self.assertTrue((self.base / "ingesta" / "corrida").exists())
        self.assertEqual(len(self.foto()[0]), 3)
        e = self.correr()
        self.assertTrue(e["ok"], e["error"])
        self.assertTrue(e["indice"]["ok"])
        self.assertEqual(len(self.foto()[0]), 3)
        self.assertFalse((self.base / "ingesta" / "corrida").exists())

    def test_como_script_instala_el_manejador_de_term_y_sale_con_lo_que_devuelve_main(self):
        with mock.patch.object(ingesta_viva.signal, "signal") as instalado, \
                mock.patch.object(ingesta_viva, "main", return_value=1):
            with self.assertRaises(SystemExit) as cm:
                ingesta_viva.como_script()
        instalado.assert_called_once_with(signal.SIGTERM, ingesta_viva.terminar_por_senal)
        self.assertEqual(cm.exception.code, 1)

    def test_registro_ausente_no_se_confunde_con_un_store_nuevo(self):
        self.assertTrue(self.correr()["ok"])
        previo = self.base / "ingesta" / "trabajo" / "registro_final.sqlite"
        huella = _sha(previo)
        (self.store / "_log" / "registro.sqlite").unlink()
        foto = self.foto()
        with mock.patch.object(ingesta_viva, "_ingerir_lotes") as ingresar:
            e = self.correr()
        self.assertFalse(e["ok"])
        self.assertIn("registro ausente o incompleto", e["error"])
        ingresar.assert_not_called()
        self.assertEqual(_sha(previo), huella)
        self.assertEqual(self.foto(), foto)

    def test_un_registro_reducido_no_se_acepta_como_base(self):
        self.assertTrue(self.correr()["ok"])
        ruta = self.store / "_log" / "registro.sqlite"
        filas = ingerir.registro_leer(ruta)
        clave = sorted(filas)[0]
        ingerir.registro_escribir(ruta, {clave: filas[clave]})
        huella = _sha(ruta)
        with mock.patch.object(ingesta_viva, "_ingerir_lotes") as ingresar:
            e = self.correr()
        self.assertFalse(e["ok"])
        self.assertIn("2 claves sin registro", e["error"])
        ingresar.assert_not_called()
        self.assertEqual(_sha(ruta), huella)

    def test_copia_de_un_store_con_eml_y_sin_registro_rehusa(self):
        archivo = self.store / "store" / "colectivo" / "bucket" / "00" / "mensaje.eml"
        archivo.parent.mkdir(parents=True)
        archivo.write_bytes(b"correo conservado")
        with self.assertRaisesRegex(RuntimeError, "registro ausente en un store con mensajes"):
            ingesta_viva._copiar_registro(self.store, self.base / "copia.sqlite")
        self.assertEqual(archivo.read_bytes(), b"correo conservado")
        archivo.unlink()
        self.assertIsNone(ingesta_viva._copiar_registro(self.store, self.base / "copia.sqlite"))

    def test_el_estado_trae_el_cuadre_y_avisa_el_desfase(self):
        self.assertTrue(self.correr()["indice"]["ok"])
        cur = json.loads((self.store / "_indice" / "colectivo" / "current.json").read_text(encoding="utf-8"))
        shard = self.store / "_indice" / "colectivo" / cur["shards"]["2026"]
        con = sqlite3.connect(str(shard))
        perdida = con.execute("SELECT clave FROM mensajes LIMIT 1").fetchone()[0]
        con.execute("DELETE FROM mensajes WHERE clave = ?", (perdida,))
        con.commit()
        con.close()
        e2 = self.correr()
        self.assertTrue(e2["ok"], "la corrida anduvo: el desfase lo pone en rojo el monitor")
        self.assertEqual((e2["indice"]["ok"], e2["indice"]["faltan"]), (False, 1))
        self.assertEqual(e2["indice"]["muestra"], [perdida[:16]])
        self.assertTrue(any("índice desfasado" in a for a in e2["avisos"]))

    def test_un_cuadre_inicial_ilegible_frena_antes_de_publicar(self):
        foto = self.foto()
        with mock.patch.object(ingesta_viva.vistas, "cuadre_indice", side_effect=sqlite3.DatabaseError("malformed")):
            e = self.correr()
        self.assertFalse(e["ok"])
        self.assertIn("DatabaseError", e["error"])
        self.assertEqual(self.foto(), foto)

    def test_sin_credencial_la_corrida_falla_en_el_estado_y_suelta_el_lock(self):
        e = self.correr(cliente_smb=None)
        self.assertFalse(e["ok"])
        self.assertIn("sin SVC_EJEMPLO_USER/_PASS", e["error"])
        self.assertIsNone(lock_store.leer(self.store))
        self.assertEqual(self.foto()[0], {})

    def test_el_antivirus_caido_frena(self):
        c = self.c(escaner=None, antivirus="127.0.0.1:1")
        with mock.patch.object(ingesta_viva.antivirus.Escaner, "disponible", return_value=False), \
                en_silencio():
            e = ingesta_viva.correr(c)
        self.assertFalse(e["ok"])
        self.assertIn("nada se escribe sin escanear", e["error"])

    def test_el_almacen_que_no_vale_frena(self):
        with mock.patch.object(ingesta_viva.store_fs, "validar_raiz", return_value="no es el montaje"), \
                en_silencio():
            e = ingesta_viva.correr(self.c())
        self.assertFalse(e["ok"])
        self.assertIn("store: no es el montaje", e["error"])


class SinProveedores(ConBase):
    """Con `permisos = "ninguno"` no hay cliente SMB ni credencial; con una captura sin metadatos, nadie espera."""

    def test_permisos_ninguno_sin_secretos_termina_ok(self):
        instalar(self, proveedores={"permisos": "ninguno"})
        secretos.registrar({}.get)            # ningún secreto en ningún lado
        c = self.c(cliente_smb=None)
        with mock.patch.object(ingesta_viva.acl_smb, "asegurar") as asegurar, \
                mock.patch.object(ingesta_viva.acl_smb, "bloques_nuevos") as bloques, \
                en_silencio():
            e = ingesta_viva.correr(c)
        self.assertTrue(e["ok"], e["error"])
        self.assertEqual((e["lotes_ingeridos"], e["identidades_sin_grupo"]), (1, []))
        asegurar.assert_not_called()
        bloques.assert_not_called()
        self.assertEqual(len(self.foto()[0]), 3)
        self.assertTrue(e["indice"]["ok"])

    def test_captura_ninguno_no_espera_metadatos(self):
        instalar(self, proveedores={"captura": "ninguno"})
        e = self.correr()
        self.assertTrue(e["ok"], e["error"])
        self.assertEqual((e["pendientes_meta"], e["avisos"]), (0, []))
        self.assertEqual(e["mensajes"], 5, "los cinco entran en el acto, sin sobre ni veredicto")
        self.assertEqual(self.correr()["mensajes"], 0)

    def test_sin_cliente_smb_y_con_cliente_inyectado_se_distinguen(self):
        instalar(self, proveedores={"permisos": "ninguno"})
        self.assertTrue(self.correr()["ok"])
        self.assertTrue(self.smb.agregados, "un cliente inyectado se usa aunque el proveedor sea ninguno")


class ClienteSMB(ConBase):
    def test_el_cliente_sale_del_punto_permisos(self):
        c = SimpleNamespace(runtime=str(self.d / "run"), smb_servidor=None, smb_share=None, smb_raiz=None)
        secretos.registrar({"SVC_EJEMPLO_USER": "EJEMPLO\\svc", "SVC_EJEMPLO_PASS": "clave"}.get)
        with ingesta_viva._cliente_smb(c) as cliente:
            self.assertEqual((cliente.servidor, cliente.share, cliente.raiz), ("srv.ejemplo.test", "Datos", "Correo"))
            auth = Path(cliente.authfile).read_text(encoding="utf-8")
        self.assertIn("password=clave", auth)
        self.assertFalse(Path(cliente.authfile).exists(), "la credencial se borra al salir")

    def test_ninguno_da_none_sin_leer_secretos(self):
        instalar(self, proveedores={"permisos": "ninguno"})
        secretos.registrar(mock.Mock(side_effect=AssertionError("no se leen secretos")))
        with ingesta_viva._cliente_smb(SimpleNamespace(runtime=str(self.d))) as cliente:
            self.assertIsNone(cliente)

    def test_los_nombres_del_cliente_siguen_en_el_modulo(self):
        from archivo.plugins.ad import smb_cliente
        self.assertIn("archivo_autenticacion", dir(ingesta_viva))
        self.assertIs(ingesta_viva.archivo_autenticacion, smb_cliente.archivo_autenticacion)
        self.assertIs(ingesta_viva.acl_smb, acl_smb)
        with self.assertRaises(AttributeError):
            ingesta_viva.no_existe

    def test_las_constantes_salen_de_la_configuracion(self):
        instalar(self, servicio={"base": "/srv/ejemplo", "dueno_lock": "x:y"}, almacen={"raiz": "/mnt/ejemplo"})
        self.assertEqual((str(ingesta_viva.BASE).replace("\\", "/"), ingesta_viva.STORE, ingesta_viva.DUENO),
                         ("/srv/ejemplo", "/mnt/ejemplo", "x:y"))
        self.assertEqual(ingesta_viva.DOMINIO_NETBIOS, "EJEMPLO")
        config.reiniciar()
        recargar()
        self.assertEqual((ingesta_viva.BASE, ingesta_viva.STORE, ingesta_viva.DUENO, ingesta_viva.DOMINIO_NETBIOS),
                         (None, None, "", None))


class Cadena(ConBase):
    """`captura bajar` → `ingesta_viva correr` → `captura purgar`, con la casilla IMAP en memoria."""

    def test_bajar_correr_purgar(self):
        casilla = "archivo@prueba.ejemplo.test"
        buzon = {"INBOX": {"sep": ".", "uidvalidity": 7, "msgs": [(i, m) for i, m in enumerate(self.msgs, 1)]}}
        out = self.base / "lotes" / "ar2"
        shutil_lote = self.base / "lotes" / "ar" / "C1.tar"
        shutil_lote.unlink()                       # el lote lo arma `bajar`
        args = argparse.Namespace(casilla=casilla, lote="CAP1", out=str(out), estado=None)
        with mock.patch.object(captura, "conectar", return_value=(tc.FakeIMAP(buzon), casilla)), \
                en_silencio():
            self.assertEqual(captura.cmd_bajar(args), 0)
        with tarfile.open(out / "CAP1.tar") as tf:
            generado = json.loads(tf.extractfile("lote.json").read())["generado"]
        ahora = datetime.datetime.fromisoformat(generado) + datetime.timedelta(hours=49)   # todo vence: entra sin sobre
        e = self.correr(ahora=ahora, lotes=str(out.parent))
        self.assertTrue(e["ok"], e["error"])
        self.assertEqual((e["lotes_ingeridos"], e["mensajes"], e["pendientes_meta"]), (1, 5, 0))
        con = bitacora.abrir(self.base / "ingesta" / "ingesta.sqlite")
        self.assertEqual(bitacora.conteos(con), {"ingerido": 5})
        con.close()
        imap = tc.IMAPConBorrado({i: m for i, m in enumerate(self.msgs, 1)})
        a = argparse.Namespace(casilla=casilla, bitacora=str(self.base / "ingesta" / "ingesta.sqlite"),
                               store=str(self.store), dias=0, aplicar=True, permitir_store_local=True,
                               ahora=ahora + datetime.timedelta(days=1))
        with mock.patch.object(captura, "conectar", return_value=(imap, casilla)), \
                en_silencio():
            self.assertEqual(captura.cmd_purgar(a), 0)
        self.assertEqual(sorted(imap.borrados), [1, 2, 3, 4, 5], "todo lo archivado y verificado se purga")


class IndiceYRegistro(ConBase):
    def setUp(self):
        super().setUp()
        self.meta_c4()
        self.assertTrue(self.correr()["ok"])

    def main(self, *argv):
        with mock.patch.object(sys, "argv", ["ingesta_viva.py"] + list(argv)), en_silencio():
            return ingesta_viva.main(list(argv))

    def indice(self, accion, *extra):
        return self.main("indice", accion, "--store", str(self.store), "--permitir-store-local",
                         "--padron", str(self.base / "padron_correo.json"),
                         "--clasificacion", str(self.d / "clasificacion.json"), "--trabajo", str(self.base / "tmp"),
                         *extra)

    def borrar_del_indice(self, n):
        cur = json.loads((self.store / "_indice" / "colectivo" / "current.json").read_text(encoding="utf-8"))
        shard = self.store / "_indice" / "colectivo" / cur["shards"]["2026"]
        con = sqlite3.connect(str(shard))
        con.row_factory = sqlite3.Row
        filas = [dict(r) for r in con.execute(f"SELECT {', '.join(vistas.COLUMNAS)} FROM mensajes ORDER BY clave "
                                              f"LIMIT {n}")]
        con.executemany("DELETE FROM mensajes WHERE clave = ?", [(f["clave"],) for f in filas])
        con.execute("INSERT INTO texto(texto) VALUES('rebuild')")
        con.commit()
        con.close()
        return filas

    def test_verificar_y_reparar(self):
        self.assertEqual(self.indice("verificar"), 0)
        perdidas = self.borrar_del_indice(1)
        self.assertEqual(self.indice("verificar"), 1)
        antes = sorted(p.name for p in (self.store / "_indice" / "colectivo").glob("*.sqlite"))
        self.assertEqual(self.indice("reparar"), 0, "el ensayo arma las filas sin problemas")
        self.assertEqual(sorted(p.name for p in (self.store / "_indice" / "colectivo").glob("*.sqlite")), antes)
        self.assertFalse(vistas.cuadre_indice(self.store)["ok"])
        self.assertEqual(self.indice("reparar", "--aplicar"), 0)
        self.assertTrue(vistas.cuadre_indice(self.store)["ok"])
        self.assertIsNone(lock_store.leer(self.store))
        self.assertFalse((self.base / "tmp").exists() and any((self.base / "tmp").iterdir()), "no deja copias")
        cur = json.loads((self.store / "_indice" / "colectivo" / "current.json").read_text(encoding="utf-8"))
        con = sqlite3.connect(str(self.store / "_indice" / "colectivo" / cur["shards"]["2026"]))
        con.row_factory = sqlite3.Row
        r = dict(con.execute(f"SELECT {', '.join(vistas.COLUMNAS)} FROM mensajes WHERE clave = ?",
                             (perdidas[0]["clave"],)).fetchone())
        con.close()
        self.assertEqual(r, perdidas[0], "la fila rearmada desde el .eml es la que publicó la ingesta")

    def test_reparar_con_un_lock_ajeno_rehusa(self):
        self.borrar_del_indice(1)
        lock_store.tomar_sesion(self.store, dueno="otro.test:ingesta")
        with self.assertRaises(SystemExit):
            self.indice("reparar", "--aplicar")
        self.assertFalse(vistas.cuadre_indice(self.store)["ok"], "no tocó nada")

    def test_reparar_sin_padron_pide_el_padron(self):
        with self.assertRaises(SystemExit) as cm:
            self.main("indice", "reparar", "--store", str(self.store), "--permitir-store-local",
                      "--clasificacion", str(self.d / "clasificacion.json"))
        self.assertIn("falta --padron", cm.exception.code)

    def test_registro_verificar_buckets_y_reparar(self):
        base = ["--store", str(self.store), "--permitir-store-local"]
        self.assertEqual(self.main("registro", "verificar", *base), 0)
        salida = self.d / "buckets_nuevo.json"
        self.assertEqual(self.main("registro", "buckets", *base, "--padron", str(self.base / "padron_correo.json"),
                                   "--salida", str(salida)), 0)
        self.assertTrue(json.loads(salida.read_text(encoding="utf-8")))
        con = sqlite3.connect(str(self.store / "_log" / "registro.sqlite"))
        con.execute("UPDATE mensajes SET bucket = 'bucket-equivocado' WHERE rowid = (SELECT min(rowid) FROM mensajes)")
        con.commit()
        con.close()
        self.assertEqual(self.main("registro", "verificar", *base), 1)
        padron = str(self.base / "padron_correo.json")
        self.assertEqual(self.main("registro", "reparar", *base, "--padron", padron), 0, "el ensayo")
        self.assertEqual(self.main("registro", "verificar", *base), 1, "el ensayo no corrige")
        self.assertEqual(self.main("registro", "reparar", *base, "--padron", padron, "--aplicar"), 0)
        self.assertEqual(self.main("registro", "verificar", *base), 0)

    def test_lock_ciclo(self):
        base = ["--store", str(self.store)]
        self.assertEqual(self.main("lock", "tomar", *base), 0)
        self.assertIsNotNone(lock_store.leer(self.store))
        self.assertEqual(self.main("lock", "refrescar", *base), 0)
        self.assertEqual(self.main("lock", "liberar", *base), 0)
        self.assertIsNone(lock_store.leer(self.store))
        self.assertEqual(self.main("lock", "estado", *base), 0)

    def test_backfill_exige_una_base_aislada(self):
        instalar(self, servicio={"base": str(self.base)})
        argv = ["backfill", "--base", str(self.base), "--tar", "x.tar", "--casilla", "ana@ejemplo.test",
                "--censo", "c.json", "--marcas", "m.json"]
        with mock.patch.object(sys, "argv", ["ingesta_viva.py"] + argv), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as cm:
                ingesta_viva.main(argv)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("carpeta aislada", err.getvalue())

    def test_sin_base_ni_configuracion_es_un_error_de_configuracion(self):
        config.reiniciar()
        config.registrar({"proveedores": {"captura": "ninguno"}})
        recargar()
        argv = ["correr"]
        with mock.patch.object(sys, "argv", ["ingesta_viva.py"] + argv):
            with self.assertRaises(ConfigError):
                ingesta_viva.main(argv)


class Textos(ConBase):
    def test_la_ayuda_trae_los_textos_genericos(self):
        for argv, esperado in ((["--help"], "la ingesta DESATENDIDA"), (["correr", "--help"], "raíz montada del archivo"),
                               (["indice", "--help"], "raíz del archivo (UNC en la PC, montaje en el servidor)")):
            salida = io.StringIO()
            with mock.patch.object(sys, "argv", ["ingesta_viva.py"] + argv), contextlib.redirect_stdout(salida):
                with self.assertRaises(SystemExit) as cm:
                    ingesta_viva.main(argv)
            self.assertEqual(cm.exception.code, 0)
            self.assertIn(esperado, " ".join(salida.getvalue().split()))

    def test_el_aviso_de_huecos_y_de_metadatos_viejos(self):
        self.m.metadatos("base", "20260114", [{"t": "hueco", "desde": "x", "hasta": "y"}, "linea ilegible"])
        e = self.correr()
        avisos = " | ".join(e["avisos"])
        self.assertIn("metadatos: 1 línea(s) ilegible(s) en meta/", avisos)
        self.assertIn("1 hueco(s) declarado(s)", avisos)
        dia_viejo = self.d / "base" / "meta"
        for p in dia_viejo.glob("*.jsonl"):
            p.unlink()
        self.m.metadatos("base", "20251201", [])
        e = self.correr(ahora=AHORA + datetime.timedelta(days=30))
        self.assertTrue(any("el más nuevo de" in a and "20251201" in a for a in e["avisos"]), e["avisos"])


class Diario(unittest.TestCase):
    def test_una_fila_con_separadores_unicode_no_se_parte(self):
        with tempfile.TemporaryDirectory() as d:
            c = ingesta_viva.Corrida(Path(d) / "corrida")
            c.nueva(datetime.datetime(2026, 1, 2, 21, 0, tzinfo=datetime.timezone.utc))
            filas = [{"clave": "a", "cuerpo": "uno" + chr(0x2028) + "dos" + chr(0x85) + "tres" + chr(0x2029)},
                     {"clave": "b", "cuerpo": "normal"}]
            c._escribir_jsonl("000_filas.jsonl", filas)
            self.assertEqual(c._leer_jsonl("000_filas.jsonl"), filas)

    def test_las_huellas_de_la_bitacora_no_dependen_de_los_hilos(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "ok.eml").write_bytes(b"correo conservado")
            (d / "corrupto.eml").write_bytes(b"otro contenido")
            reg = {"a" * 64: {"archivo": "ok.eml"}, "b" * 64: {"archivo": "corrupto.eml"}}
            pm = [dict(lote="lote", archivo=f"eml/{n}.eml", destino="guardado", clave="a" * 64,
                       sha256=hashlib.sha256(b"correo conservado").hexdigest()) for n in range(100)]
            pm.extend([dict(pm[0], clave="b" * 64, archivo="corrupto"), dict(pm[0], clave="c" * 64, archivo="faltante")])
            c = argparse.Namespace(store=str(d), hilos_relectura=1)
            with en_silencio():
                sec = ingesta_viva._huellas_bitacora(c, pm, reg, AHORA)
                lock, activos, maximo = threading.Lock(), 0, 0
                original = store_fs.sha256_archivo

                def releer(p):
                    nonlocal activos, maximo
                    with lock:
                        activos += 1
                        maximo = max(maximo, activos)
                    try:
                        time.sleep(.003)
                        return original(p)
                    finally:
                        with lock:
                            activos -= 1
                c.hilos_relectura = 4
                with mock.patch.object(store_fs, "sha256_archivo", side_effect=releer):
                    par = ingesta_viva._huellas_bitacora(c, pm, reg, AHORA)
            self.assertEqual(sec, par)
            self.assertEqual(len(par[1]), 2, "ni la corrupción ni el faltante quedan en verde")
            self.assertGreater(maximo, 1)
            self.assertLessEqual(maximo, 4)
            c.hilos_relectura = 9
            with self.assertRaises(ValueError):
                ingesta_viva._huellas_bitacora(c, pm, reg, AHORA)


if __name__ == "__main__":
    unittest.main()
