"""Adaptador de Thunderbird (CONTRATO §7.2).

    adaptador (Python) ──tubería──► puente (host de native messaging) ──► complemento (JavaScript) ──► Thunderbird

- `adaptador.py`: la interfaz común (`mail.adaptador.Adaptador`) sobre el puente.
- `puente.py`: el host que arranca Thunderbird y la tubería con la que le habla el adaptador.
- `borrador.py`: el texto propio en la redacción y la reescritura de un borrador guardado.
- `instalar.py` y `python -m mail.thunderbird instalar | desinstalar | estado`.
- `complemento/`: el complemento (manifest v3) que la persona instala en Thunderbird.
"""
from .adaptador import Adaptador

__all__ = ["Adaptador"]
