"""Paridad de la huella de un `.eml`: `mail.huella_eml` (la que `mail huellas` calcula en Thunderbird sobre el mail
crudo) contra `reconstruir.huella_eml` (la de `esperado.json`), campo por campo de `CAMPOS_BASE`, sobre los vectores
inventados de `mail` y los mensajes del mundo de `test_reconstruir`.

Si dan distinto, la comparación con Thunderbird vería un desvío que no es del mensaje sino del cálculo (CONTRATO
§2.3, comparación `thunderbird`). Se prueba con las dos comparaciones: el asunto de `esperado.json` lo decodifica el
cliente configurado.
"""
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(AQUI)), "mail", "tests"))

import test_reconstruir as tr  # noqa: E402  (el módulo: así no se descubren dos veces sus clases)
from mail import huella_eml as H  # noqa: E402
from test_huella_eml import VECTORES  # noqa: E402


class Paridad(tr.Mundo):
    def comparar(self, r, nombre, datos):
        de_mail = H.huella_eml(datos)
        del_archivo = r.huella_eml(datos)[0]
        for campo in H.CAMPOS_BASE:
            self.assertEqual(de_mail[campo], del_archivo.get(campo), f"{nombre}: {campo}")

    def test_vectores_de_mail_y_mensajes_del_mundo(self):
        for comparacion in ("thunderbird", "outlook"):
            with self.subTest(comparacion=comparacion):
                r = tr.instalar(self, destino="eml", comparacion=comparacion)
                for nombre, datos in VECTORES.items():
                    self.comparar(r, nombre, datos)
                for nombre, datos in self.eml.items():
                    self.comparar(r, nombre, datos)


if __name__ == "__main__":
    unittest.main()
