"""Adaptador `doble`: un buzón en memoria con mails inventados, para pruebas y demostraciones (CONTRATO §1).

Es el adaptador de Outlook corriendo sobre el Outlook simulado (`mail.outlook.doble`): mismo comportamiento, mismas
salidas, sin ningún cliente instalado. El simulado queda instalado mientras viva el proceso.

    python -m mail.cli ...            con MAIL_CONFIG apuntando a un archivo con  cliente = "doble"
    from mail import abrir; c = abrir("doble"); c.listar()
"""
from .outlook import Adaptador as _Outlook


class Adaptador(_Outlook):
    nombre = "doble"

    def __init__(self, buzon=None):
        from .outlook import doble
        self._ctx = doble.instalar(buzon or doble.BUZON_EJEMPLO)
        self.app = self._ctx.__enter__()

    def cerrar(self):
        """Saca el Outlook simulado y deja `win32com`, `pythoncom` y `winreg` como estaban."""
        if self._ctx is not None:
            self._ctx.__exit__(None, None, None)
            self._ctx = None
