"""Lo común de las pruebas: correr la línea de comandos sobre el Outlook simulado y buscar mails por asunto."""
import contextlib
import io
import os
import sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from mail import cli, politicas  # noqa: E402
from mail.outlook import doble  # noqa: E402


def correr(argv, programa="mail", cliente="outlook"):
    """(stdout, stderr, código) de una corrida de la línea de comandos."""
    out, err, codigo = io.StringIO(), io.StringIO(), 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            cli.main(argv, cliente=cliente, programa=programa)
        except SystemExit as e:
            codigo = e.code if isinstance(e.code, int) else 1
    return out.getvalue(), err.getvalue(), codigo


def id_de(app, asunto):
    for st in app.ns.Stores:
        pila = [st.GetRootFolder()]
        while pila:
            f = pila.pop()
            for it in f._items:
                if it.Subject == asunto:
                    return it.EntryID
            pila.extend(f.Folders)
    raise KeyError(asunto)


def item(app, asunto):
    return app.ns.GetItemFromID(id_de(app, asunto))


class ConOutlook:
    """Mezcla para unittest.TestCase: cada prueba arranca con el buzón de ejemplo y sin políticas."""

    buzon = None

    def setUp(self):
        self._stdin = sys.stdin
        sys.stdin = io.StringIO("")          # sin consola: lo mismo que ve un agente
        self._ctx = doble.instalar(self.buzon or doble.BUZON_EJEMPLO)
        self.app = self._ctx.__enter__()
        self._politica_previa = politicas.registrar(None)
        from mail.outlook import lectura
        lectura._REFRESCO["ultimo"] = 0.0

    def tearDown(self):
        politicas.registrar(self._politica_previa)
        self._ctx.__exit__(None, None, None)
        sys.stdin = self._stdin
