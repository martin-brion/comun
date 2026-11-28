"""outlook_read.py - fachada de ejemplo: el código vive en el componente mail; lo propio de la casa, en
politicas_de_la_casa.py (CONTRATO §8)."""
import politicas_de_la_casa  # noqa: E402  (ubica el componente y registra las políticas)
from mail.outlook import compat, lectura  # noqa: E402

compat.fachada("outlook_read", lectura, politicas_de_la_casa, politicas_de_la_casa.EXTRAS_LECTURA)

if __name__ == "__main__":
    lectura._main()
