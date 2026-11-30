"""El puente de Thunderbird sin Thunderbird: el formato de native messaging, los trozos de más de 1 MB, el desafío de
la clave y la cadena entera (host real en otro proceso, tubería de Windows, adaptador) contra el complemento
simulado."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from mail.thunderbird import Adaptador, puente

from thunderbird_simulado import ComplementoPorNativeMessaging, ThunderbirdSimulado, eml

PUENTE = os.path.abspath(puente.__file__)
MB = 1024 * 1024


class TestNativeMessaging(unittest.TestCase):
    def test_ida_y_vuelta(self):
        f = io.BytesIO()
        puente.escribir_mensaje(f, {"a": "ñandú", "n": [1, 2]})
        datos = f.getvalue()
        self.assertEqual(int.from_bytes(datos[:4], "little"), len(datos) - 4)
        f.seek(0)
        self.assertEqual(puente.leer_mensaje(f), {"a": "ñandú", "n": [1, 2]})
        self.assertIsNone(puente.leer_mensaje(f))                     # fin de la entrada
        self.assertIsNone(puente.leer_mensaje(io.BytesIO(datos[:-3])))  # cortado a la mitad

    def test_un_pedido_chico_va_entero(self):
        self.assertEqual(puente.partir(7, "ping", {}), [{"id": 7, "orden": "ping", "args": {}}])

    def test_un_pedido_grande_va_en_trozos_de_menos_de_un_mega(self):
        args = {"b64": "A" * (3 * MB), "texto": '"comillas" \\ y ñ ' * 20000, "control": "\x01" * 200000}
        partes = puente.partir(9, "importar", args)
        self.assertGreater(len(partes), 3)
        for p in partes:
            f = io.BytesIO()
            puente.escribir_mensaje(f, p)
            self.assertLess(len(f.getvalue()), MB, "el complemento no lee más de 1 MB por mensaje")
        self.assertEqual([p["fin"] for p in partes], [False] * (len(partes) - 1) + [True])
        junto = json.loads("".join(p["trozo"] for p in partes))
        self.assertEqual(junto, {"orden": "importar", "args": args})


class TestDesafio(unittest.TestCase):
    def saludo(self, clave_servidor, clave_cliente):
        from multiprocessing import Pipe
        a, b = Pipe()
        res = {}
        t = threading.Thread(target=lambda: res.setdefault("servidor", puente.saludar_como_servidor(a,
                                                                                                    clave_servidor)))
        t.start()
        try:
            puente.saludar_como_cliente(b, clave_cliente)
            res["cliente"] = True
        except puente.PuenteAusente as e:
            res["cliente"] = str(e)
        t.join(5)
        a.close()
        b.close()
        return res

    def test_las_dos_puntas_con_la_misma_clave(self):
        self.assertEqual(self.saludo(b"k" * 32, b"k" * 32), {"servidor": True, "cliente": True})

    def test_un_cliente_sin_la_clave_no_pasa(self):
        r = self.saludo(b"k" * 32, b"x" * 32)
        self.assertFalse(r["servidor"])
        self.assertIn("no se identificó", r["cliente"])

    def test_otro_protocolo_no_es_el_puente(self):
        from multiprocessing import Pipe
        a, b = Pipe()
        a.send_bytes(b"hola")
        with self.assertRaisesRegex(puente.PuenteAusente, "otro protocolo"):
            puente.saludar_como_cliente(b, b"k" * 32)
        a.close()
        b.close()

    def test_sin_sesion_dice_que_falta_thunderbird(self):
        tmp = tempfile.mkdtemp(prefix="mail-tb-")
        try:
            with self.assertRaisesRegex(puente.PuenteAusente, "abrí Thunderbird"):
                puente.Cliente(tmp).llamar("ping")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(os.name == "nt", "la tubería es de Windows")
class TestTuberia(unittest.TestCase):
    def test_el_descriptor_da_acceso_solo_a_la_cuenta_de_la_sesion(self):
        import ctypes
        from ctypes import wintypes
        sa, _ = puente._atributos_solo_usuario()
        advapi32 = ctypes.WinDLL("advapi32")
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
        texto = wintypes.LPWSTR()
        self.assertTrue(advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sa.lpSecurityDescriptor, 1, 4, ctypes.byref(texto), None))     # DACL_SECURITY_INFORMATION
        self.assertEqual(texto.value, f"D:P(A;;GA;;;{puente._sid_usuario()})")
        ctypes.windll.kernel32.LocalFree(ctypes.cast(texto, ctypes.c_void_p))


class TestSesionReintenta(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mail-tb-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.object(puente.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.abrir = open

    def _con_choques(self, k):
        cuenta = {"n": 0}

        def abrir(*a, **kw):
            if cuenta["n"] < k:
                cuenta["n"] += 1
                raise PermissionError("tomado")
            return self.abrir(*a, **kw)
        return abrir, cuenta

    def test_leer_reintenta_si_el_archivo_esta_tomado(self):
        puente._escribir_sesion(self.tmp, {"pid": 1})
        abrir, cuenta = self._con_choques(puente.REINTENTOS - 1)
        with mock.patch("builtins.open", abrir):
            self.assertEqual(puente.leer_sesion(self.tmp), {"pid": 1})
        self.assertEqual(cuenta["n"], puente.REINTENTOS - 1)

    def test_leer_lanza_si_el_choque_no_cede(self):
        puente._escribir_sesion(self.tmp, {"pid": 1})
        abrir, _ = self._con_choques(puente.REINTENTOS)
        with mock.patch("builtins.open", abrir):
            with self.assertRaises(PermissionError):
                puente.leer_sesion(self.tmp)

    def test_leer_sin_archivo_devuelve_none_sin_reintentar(self):
        self.assertIsNone(puente.leer_sesion(self.tmp))
        puente.time.sleep.assert_not_called()

    def test_escribir_reintenta_el_reemplazo(self):
        real = os.replace
        cuenta = {"n": 0}

        def replace(a, b):
            if cuenta["n"] < puente.REINTENTOS - 1:
                cuenta["n"] += 1
                raise PermissionError("tomado")
            return real(a, b)
        with mock.patch("os.replace", replace):
            puente._escribir_sesion(self.tmp, {"pid": 2})
        self.assertEqual(puente.leer_sesion(self.tmp), {"pid": 2})
        self.assertEqual(os.listdir(self.tmp), [puente.ARCHIVO_SESION])

    def test_si_el_reemplazo_choca_siempre_lanza_y_no_deja_tmp(self):
        with mock.patch("os.replace", side_effect=PermissionError("tomado")):
            with self.assertRaises(PermissionError):
                puente._escribir_sesion(self.tmp, {"pid": 3})
        self.assertEqual(os.listdir(self.tmp), [])

    def test_borrar_sesion_tolera_que_la_lectura_falle(self):
        host = puente.Host(io.BytesIO(), io.BytesIO(), self.tmp)
        with mock.patch.object(puente, "leer_sesion", side_effect=PermissionError("tomado")):
            host.borrar_sesion()


@unittest.skipUnless(os.name == "nt", "la tubería es de Windows")
class TestCadenaEntera(unittest.TestCase):
    """El host real en otro proceso, con el complemento simulado del otro lado de su stdin/stdout."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mail-tb-")
        self.tb = ThunderbirdSimulado()
        self.tb.agregar("account1://Inbox", eml("Pedido de cotización 001", dias=1))
        self.complemento = ComplementoPorNativeMessaging(self.tb)
        self.colgar = set()
        self.host = subprocess.Popen([sys.executable, "-I", "-B", PUENTE, "--carpeta", self.tmp],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lector = threading.Thread(target=self._atender, daemon=True)
        self.lector.start()
        puente.escribir_mensaje(self.host.stdin, {"tipo": "hola", "complemento": "0.1.0"})
        for _ in range(200):
            if puente.leer_sesion(self.tmp):
                break
            time.sleep(0.05)
        self.assertTrue(puente.leer_sesion(self.tmp), "el host no dejó la sesión")

    def _atender(self):
        while True:
            try:
                m = puente.leer_mensaje(self.host.stdout)
            except ValueError:
                return
            if m is None:
                return
            if m.get("orden") in self.colgar:
                continue
            r = self.complemento.recibir(m)
            if r is not None:
                try:
                    puente.escribir_mensaje(self.host.stdin, r)
                except OSError:
                    return

    def tearDown(self):
        if self.host.poll() is None:
            self.host.stdin.close()
            try:
                self.host.wait(10)
            except subprocess.TimeoutExpired:
                self.host.kill()
                self.host.wait()
        else:
            self.host.stdin.close()
        self.lector.join(5)
        self.host.stdout.close()
        self.host.stderr.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_el_adaptador_habla_con_el_complemento(self):
        ad = Adaptador(self.tmp)
        filas = ad.listar()
        self.assertEqual([f["asunto"] for f in filas], ["Pedido de cotización 001"])
        self.assertEqual(ad.leer(filas[0]["entry_id"])["remitente_email"], "ana@ejemplo.test")
        ad._t.cerrar()

    def test_un_borrador_con_un_adjunto_grande_viaja_en_trozos(self):
        ad = Adaptador(self.tmp)
        ad.responder(ad.listar()[0]["entry_id"], "Va el anexo.", draft=True)
        grande = os.path.join(self.tmp, "anexo.bin")
        with open(grande, "wb") as fh:
            fh.write(os.urandom(int(1.5 * MB)))
        bid = ad.listar("borradores")[0]["entry_id"]
        r = ad.agregar_adjunto(bid, grande)
        self.assertEqual(r["adjuntos"], ["anexo.bin"])
        self.assertEqual(self.complemento.partidos, ["importar"])
        (msg,) = self.tb.en_carpeta("account1://Drafts").values()
        with open(grande, "rb") as fh:
            self.assertEqual(next(p for p in msg.walk() if p.get_filename()).get_payload(decode=True), fh.read())
        ad._t.cerrar()

    def test_estado_y_dos_clientes_a_la_vez(self):
        c = puente.Cliente(self.tmp)
        e = c.llamar("estado")
        self.assertEqual(e["complemento"]["complemento"], "0.1.0")
        self.assertEqual(e["pid"], self.host.pid)
        res = []

        def pedir():
            k = puente.Cliente(self.tmp)
            res.append(k.llamar("ping")["cliente"])
            k.cerrar()
        hilos = [threading.Thread(target=pedir) for _ in range(4)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(20)
        self.assertEqual(res, ["161.0"] * 4)
        c.cerrar()

    def test_un_cliente_sin_la_clave_de_la_sesion_no_entra(self):
        ruta = os.path.join(self.tmp, puente.ARCHIVO_SESION)
        with open(ruta, encoding="utf-8") as fh:
            s = json.load(fh)
        s["clave"] = "00" * 32
        otra = os.path.join(self.tmp, "otra")
        os.makedirs(otra)
        with open(os.path.join(otra, puente.ARCHIVO_SESION), "w", encoding="utf-8") as fh:
            json.dump(s, fh)
        with self.assertRaises(puente.PuenteAusente):
            puente.Cliente(otra).llamar("ping")

    def test_si_el_complemento_no_contesta_el_host_avisa(self):
        self.colgar.add("ping")
        c = puente.Cliente(self.tmp)
        with self.assertRaisesRegex(puente.ErrorComplemento, "no contestó"):
            c.llamar("ping", espera=1)
        self.assertEqual(c.llamar("cuentas")["predeterminada"], "account1")     # la conexión sigue
        c.cerrar()

    def test_un_error_de_la_api_llega_como_error_del_complemento(self):
        c = puente.Cliente(self.tmp)
        with self.assertRaisesRegex(puente.ErrorComplemento, "Message not found"):
            c.llamar("mensaje", {"id": 999})
        c.cerrar()

    def test_la_cadena_entera_repetida_no_falla(self):
        for _ in range(50):
            c = puente.Cliente(self.tmp)
            self.assertEqual(c.llamar("cuentas")["predeterminada"], "account1")
            c.cerrar()

    def test_al_cerrarse_thunderbird_el_host_se_va_y_borra_la_sesion(self):
        self.host.stdin.close()
        self.assertEqual(self.host.wait(10), 0)
        self.assertIsNone(puente.leer_sesion(self.tmp))
        with self.assertRaises(puente.PuenteAusente):
            puente.Cliente(self.tmp).llamar("ping")


if __name__ == "__main__":
    unittest.main()
