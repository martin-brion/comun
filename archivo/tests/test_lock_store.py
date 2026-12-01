"""nucleo.lock_store: un solo escritor a la vez, sesión reentrante, lock viejo que nunca se roba."""
import datetime
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from archivo.nucleo import lock_store  # noqa: E402


class Reloj:
    def __init__(self):
        self.t = datetime.datetime(2026, 1, 15, 12, 0, tzinfo=datetime.timezone.utc)

    def __call__(self):
        return self.t


class Lock(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.raiz = self.d.name
        self.reloj = Reloj()

    def test_tomar_y_soltar(self):
        self.assertIsNone(lock_store.leer(self.raiz))
        with lock_store.tomar(self.raiz, dueno="a:x", proceso="p", ahora=self.reloj) as lk:
            info = lock_store.leer(self.raiz, self.reloj())
            self.assertEqual((info["dueno"], info["proceso"], info["pid"]), ("a:x", "p", os.getpid()))
            lk.refrescar()
        self.assertIsNone(lock_store.leer(self.raiz))

    def test_ocupado_fresco_y_viejo(self):
        with lock_store.tomar(self.raiz, dueno="a:x", proceso="p", ahora=self.reloj):
            with self.assertRaises(lock_store.LockOcupado) as c:
                lock_store.tomar(self.raiz, dueno="b:y", proceso="q", ahora=self.reloj).tomar()
            self.assertFalse(c.exception.viejo)
            self.reloj.t += datetime.timedelta(hours=lock_store.VIEJO_HORAS + 1)
            with self.assertRaises(lock_store.LockOcupado) as c:
                lock_store.tomar(self.raiz, dueno="b:y", proceso="q", ahora=self.reloj).tomar()
            self.assertTrue(c.exception.viejo)
            self.assertIn("ingesta_viva.py lock liberar --forzar", str(c.exception))
            self.assertIsNotNone(lock_store.leer(self.raiz))

    def test_sesion(self):
        lock_store.tomar_sesion(self.raiz, dueno="a:x")
        lock_store.tomar(self.raiz, dueno="a:x", proceso="adentro").tomar()    # reentrante
        with self.assertRaises(lock_store.LockOcupado):
            lock_store.tomar(self.raiz, dueno="b:y", proceso="q").tomar()
        self.reloj.t += datetime.timedelta(hours=1)
        info = lock_store.refrescar_sesion(self.raiz, dueno="a:x", ahora=self.reloj)
        self.assertEqual(info["refrescado"], self.reloj().isoformat(timespec="seconds"))
        with self.assertRaises(lock_store.LockOcupado):
            lock_store.liberar(self.raiz, dueno="b:y")
        self.assertEqual(lock_store.liberar(self.raiz, dueno="a:x")["proceso"], lock_store.SESION)
        self.assertIsNone(lock_store.liberar(self.raiz))

    def test_forzar_y_refrescar_ajeno(self):
        lock_store.tomar(self.raiz, dueno="a:x", proceso="p").tomar()
        self.assertEqual(lock_store.liberar(self.raiz, forzar=True)["dueno"], "a:x")
        with self.assertRaises(lock_store.LockOcupado):
            lock_store.tomar_sesion(self.raiz, dueno="a:x") and lock_store.refrescar_sesion(self.raiz, dueno="b:y")

    def test_lock_ilegible_es_viejo(self):
        os.makedirs(os.path.join(self.raiz, "_log"))
        with open(lock_store.ruta_lock(self.raiz), "w") as fh:
            fh.write("no es json")
        info = lock_store.leer(self.raiz)
        self.assertTrue(info["_ilegible"])
        self.assertEqual(info["_edad_horas"], float("inf"))

    def test_refrescar_sin_ser_dueno(self):
        lk = lock_store.tomar(self.raiz, dueno="a:x", proceso="p").tomar()
        with open(lock_store.ruta_lock(self.raiz), "w", encoding="utf-8") as fh:
            json.dump({"dueno": "otro:z", "pid": 1, "proceso": "p", "tomado": "2026-01-15T12:00:00+00:00"}, fh)
        with self.assertRaisesRegex(RuntimeError, "ya no es de este proceso"):
            lk.refrescar()
        lk.soltar()
        self.assertIsNotNone(lock_store.leer(self.raiz))

    def test_sin_raiz(self):
        with self.assertRaises(FileNotFoundError):
            lock_store.tomar(os.path.join(self.raiz, "no-existe")).tomar()


if __name__ == "__main__":
    unittest.main()
