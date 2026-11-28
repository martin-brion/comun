"""outlook_mail.py - fachada de ejemplo (CONTRATO §8)."""
import politicas_de_la_casa  # noqa: E402
from mail.outlook import compat, redaccion  # noqa: E402

compat.fachada("outlook_mail", redaccion, politicas_de_la_casa, politicas_de_la_casa.EXTRAS_REDACCION)

if __name__ == "__main__":
    redaccion._main()
