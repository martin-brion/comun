"""outlook_ui.py - fachada de ejemplo (CONTRATO §8)."""
import politicas_de_la_casa  # noqa: E402,F401
from mail.outlook import compat, ventana  # noqa: E402

compat.fachada("outlook_ui", ventana)
