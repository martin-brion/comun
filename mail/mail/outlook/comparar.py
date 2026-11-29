"""Comparar la herramienta de Outlook anterior con la nueva, sobre el mismo Outlook simulado (CONTRATO §8).

    python -m mail.outlook.comparar --anterior <carpeta> --fachadas <carpeta> [--entorno <carpeta> ...]
                                    [--escenarios <archivo.json>] [--solo <nombre>] [--informe <archivo.json>]

- `--anterior`: la carpeta con la herramienta de antes (`outlook_read.py`, `outlook_mail.py`, `outlook_ui.py` y lo
  que importen).
- `--fachadas`: la carpeta con los mismos archivos convertidos en fachadas del componente, y el módulo de políticas
  de la casa.
- `--entorno`: carpetas que las dos necesitan para importar (módulos de la instalación). Van después de cada lado.
- `--escenarios`: escenarios propios de la casa (por ejemplo, con sus opciones), además de los de acá.

Cada escenario corre dos veces, una por lado, en un proceso nuevo y con el mismo buzón. Se compara la salida estándar,
la de errores, el código de salida, la excepción, lo que devuelve una llamada de librería y cómo queda el buzón entero.
Sale 0 si todo coincide; si no, lista las diferencias y sale 1.

Un escenario es un diccionario:
    {"nombre": "listar todas", "modulo": "outlook_read", "argv": ["listar", "--todas"]}
    {"nombre": "texto a html", "codigo": "import outlook_mail as m\\nresultado = m.texto_a_html('Hola')"}
con `{id:<asunto>}` (el EntryID del mail con ese asunto), `{dir}` (una carpeta de trabajo vacía) y `{archivo:<nombre>}`
(un archivo creado en esa carpeta; su contenido sale de `"archivos"` del escenario o es un texto de ejemplo).
"""
import argparse
import contextlib
import difflib
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
import traceback

AQUI = os.path.dirname(os.path.abspath(__file__))
COMPONENTE = os.path.dirname(os.path.dirname(AQUI))      # la carpeta que contiene el paquete `mail`

ID = "{id:%s}"
COT, VISITA, BOLETIN = ID % "Cotización de tornillos M8", ID % "Pedido de visita a planta", ID % "Boletín semanal"
BORRADOR, LARGO = ID % "Borrador a medio hacer", ID % "Informe largo"
R, M = "outlook_read", "outlook_mail"

ESCENARIOS = [
    # lectura
    {"nombre": "cuentas", "modulo": R, "argv": ["cuentas"]},
    {"nombre": "listar", "modulo": R, "argv": ["listar"]},
    {"nombre": "listar n 2", "modulo": R, "argv": ["listar", "--n", "2"]},
    {"nombre": "listar no leidos", "modulo": R, "argv": ["listar", "--no-leidos"]},
    {"nombre": "listar todas", "modulo": R, "argv": ["listar", "--todas"]},
    {"nombre": "listar enviados", "modulo": R, "argv": ["listar", "--carpeta", "enviados"]},
    {"nombre": "listar subcarpeta", "modulo": R, "argv": ["listar", "--carpeta", "Bandeja de entrada/01 Clientes/Planta Norte"]},
    {"nombre": "listar otra casilla", "modulo": R, "argv": ["listar", "--cuenta", "ventas@ejemplo.test"]},
    {"nombre": "listar bandeja de salida", "modulo": R, "argv": ["listar", "--carpeta", "salida"]},
    {"nombre": "listar carpeta inexistente", "modulo": R, "argv": ["listar", "--carpeta", "No existe"]},
    {"nombre": "listar todas en carpeta de una sola", "modulo": R, "argv": ["listar", "--todas", "--carpeta", "Bandeja de entrada/Licitaciones"]},
    {"nombre": "carpetas", "modulo": R, "argv": ["carpetas"]},
    {"nombre": "carpetas enviados", "modulo": R, "argv": ["carpetas", "--carpeta", "enviados", "--profundidad", "1"]},
    {"nombre": "buscar asunto", "modulo": R, "argv": ["buscar", "--asunto", "pedido", "--sin-actualizar"]},
    {"nombre": "buscar remitente", "modulo": R, "argv": ["buscar", "--de", "pedro", "--sin-actualizar"]},
    {"nombre": "buscar recursivo", "modulo": R, "argv": ["buscar", "--asunto", "pedido", "--recursivo", "--sin-actualizar"]},
    {"nombre": "buscar flagueados", "modulo": R, "argv": ["buscar", "--flagueados", "--sin-actualizar"]},
    {"nombre": "buscar rango", "modulo": R, "argv": ["buscar", "--desde", "2026-11-26", "--hasta", "2026-11-27", "--sin-actualizar"]},
    {"nombre": "buscar vacio refresca", "modulo": R, "argv": ["buscar", "--asunto", "no hay nada así"]},
    {"nombre": "buscar adjuntos todas", "modulo": R, "argv": ["buscar", "--con-adjuntos", "--todas", "--sin-actualizar"]},
    {"nombre": "buscar borradores", "modulo": R, "argv": ["buscar", "--carpeta", "borradores"]},
    {"nombre": "gal", "modulo": R, "argv": ["gal", "pérez"]},
    {"nombre": "gal sin resultados", "modulo": R, "argv": ["gal", "nadie con este nombre"]},
    {"nombre": "leer", "modulo": R, "argv": ["leer", COT]},
    {"nombre": "leer largo", "modulo": R, "argv": ["leer", LARGO]},
    {"nombre": "leer largo full", "modulo": R, "argv": ["leer", LARGO, "--full"]},
    {"nombre": "tablas", "modulo": R, "argv": ["tablas", COT]},
    {"nombre": "adjuntos", "modulo": R, "argv": ["adjuntos", COT, "--dest", "{dir}/adj"]},
    {"nombre": "guardar mail", "modulo": R, "argv": ["guardar-mail", COT, "--dest", "{dir}/msg"]},
    {"nombre": "guardar mail con nombre", "modulo": R, "argv": ["guardar-mail", COT, "--dest", "{dir}/msg", "--nombre", "cotizacion.msg"]},
    # cambios
    {"nombre": "mover relativo", "modulo": R, "argv": ["mover", VISITA, "--carpeta", "01 Clientes/Planta Norte"]},
    {"nombre": "mover con raiz", "modulo": R, "argv": ["mover", VISITA, "--carpeta", "Bandeja de entrada/01 Clientes/Planta Norte"]},
    {"nombre": "mover nombre con barra", "modulo": R, "argv": ["mover", VISITA, "--carpeta", "Soporte / IT"]},
    {"nombre": "mover a eliminados", "modulo": R, "argv": ["mover", BOLETIN, "--carpeta", "eliminados"]},
    {"nombre": "mover a otra casilla", "modulo": R, "argv": ["mover", BOLETIN, "--carpeta", "Licitaciones", "--cuenta", "ventas@ejemplo.test"]},
    {"nombre": "mover a inexistente", "modulo": R, "argv": ["mover", BOLETIN, "--carpeta", "No existe"]},
    {"nombre": "crear carpeta", "modulo": R, "argv": ["crear-carpeta", "01 Clientes/Planta Sur"]},
    {"nombre": "crear carpeta que existe", "modulo": R, "argv": ["crear-carpeta", "01 Clientes/Planta Norte"]},
    {"nombre": "desmarcar", "modulo": R, "argv": ["desmarcar", VISITA]},
    {"nombre": "marcar leido", "modulo": R, "argv": ["marcar-leido", COT]},
    {"nombre": "marcar no leido", "modulo": R, "argv": ["marcar-leido", BOLETIN, "--no-leido"]},
    {"nombre": "actualizar", "modulo": R, "argv": ["actualizar"]},
    # borradores
    {"nombre": "responder borrador", "modulo": R, "argv": ["responder", COT, "--body", "Gracias, recibido.\n\nSaludos cordiales.", "--draft"]},
    {"nombre": "responder a todos", "modulo": R, "argv": ["responder", COT, "--body", "Recibido.", "--todos", "--draft"]},
    {"nombre": "responder en ventana", "modulo": R, "argv": ["responder", COT, "--body", "Recibido."]},
    {"nombre": "responder cc y quitar", "modulo": R, "argv": ["responder", COT, "--body", "Va.", "--todos", "--cc", "compras@ejemplo.test", "--quitar", "beto", "--draft"]},
    {"nombre": "responder con adjunto", "modulo": R, "argv": ["responder", COT, "--body", "Adjunto.", "--adjunto", "{archivo:anexo.pdf}", "--draft"]},
    {"nombre": "responder diferido", "modulo": R, "argv": ["responder", COT, "--body", "Mañana.", "--diferir", "2026-12-01 09:00", "--draft"]},
    {"nombre": "responder desde otra casilla", "modulo": R, "argv": ["responder", COT, "--body", "Va.", "--desde-casilla", "ventas@ejemplo.test", "--draft"]},
    {"nombre": "responder body file", "modulo": R, "argv": ["responder", COT, "--body-file", "{archivo:cuerpo.txt}", "--draft"]},
    {"nombre": "responder html", "modulo": R, "argv": ["responder", COT, "--body", "<p>Hola <b>Pedro</b></p>", "--draft"]},
    {"nombre": "responder enviar a externo", "modulo": R, "argv": ["responder", COT, "--body", "Va.", "--send"]},
    {"nombre": "reenviar borrador", "modulo": R, "argv": ["reenviar", COT, "--to", "beto@ejemplo.test", "--body", "Mirá esto.", "--draft"]},
    {"nombre": "reenviar en ventana", "modulo": R, "argv": ["reenviar", COT, "--to", "beto@ejemplo.test", "--body", "Mirá esto."]},
    {"nombre": "reenviar enviar interno", "modulo": R, "argv": ["reenviar", COT, "--to", "beto@ejemplo.test", "--body", "Mirá esto.", "--send"]},
    {"nombre": "editar borrador", "modulo": R, "argv": ["editar-borrador", BORRADOR, "--body", "Texto nuevo del borrador."]},
    {"nombre": "editar borrador asunto", "modulo": R, "argv": ["editar-borrador", BORRADOR, "--body", "Otro texto.", "--asunto", "Asunto nuevo"]},
    {"nombre": "editar borrador reemplazo", "modulo": R, "argv": ["editar-borrador", BORRADOR, "--reemplazar", "Texto viejo", "--por", "Texto corregido"]},
    {"nombre": "editar enviado", "modulo": R, "argv": ["editar-borrador", ID % "Propuesta enviada", "--body", "x"]},
    {"nombre": "destinatarios borrador", "modulo": R, "argv": ["destinatarios-borrador", BORRADOR, "--to", "a@cliente.test; b@cliente.test", "--cc", "beto@ejemplo.test"]},
    {"nombre": "agregar adjunto", "modulo": R, "argv": ["agregar-adjunto", BORRADOR, "--archivo", "{archivo:extra.pdf}"]},
    {"nombre": "agregar adjunto repetido", "modulo": R, "argv": ["agregar-adjunto", BORRADOR, "--archivo", "{archivo:plano.pdf}"]},
    {"nombre": "quitar adjunto", "modulo": R, "argv": ["quitar-adjunto", BORRADOR, "--nombre", "plano.pdf"]},
    {"nombre": "reemplazar adjunto", "modulo": R, "argv": ["reemplazar-adjunto", BORRADOR, "--archivo", "{archivo:plano.pdf}"]},
    {"nombre": "enviar borrador a externo", "modulo": R, "argv": ["enviar-borrador", BORRADOR]},
    {"nombre": "prueba borrador", "modulo": R, "argv": ["prueba", "--draft"]},
    {"nombre": "prueba enviada", "modulo": R, "argv": ["prueba"]},
    # censo
    {"nombre": "arbol", "modulo": R, "argv": ["arbol", "--json", "{dir}/censo.json", "--clases"]},
    {"nombre": "arbol todas", "modulo": R, "argv": ["arbol", "--todas"]},
    {"nombre": "marcas", "modulo": R, "argv": ["marcas", "--todas", "--json", "{dir}/marcas.json"]},
    {"nombre": "huellas", "modulo": R, "argv": ["huellas", "--store", "ana@ejemplo.test", "--json", "{dir}/huellas.json"]},
    {"nombre": "favorito", "modulo": R, "argv": ["favorito", "01 Clientes"]},
    # mail nuevo
    {"nombre": "nuevo borrador", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Consulta de stock",
                                                         "--body", "Hola Pedro,\n\n¿Tenés stock de M8?\n\nSaludos cordiales.", "--draft"]},
    {"nombre": "nuevo en ventana", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Consulta", "--body", "Hola."]},
    {"nombre": "nuevo body file texto", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Con tildes",
                                                                "--body-file", "{archivo:cuerpo.txt}", "--draft"]},
    {"nombre": "nuevo body file html", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "HTML",
                                                               "--body-file", "{archivo:cuerpo.html}", "--draft"]},
    {"nombre": "nuevo varios destinatarios", "modulo": M, "argv": ["--to", "a@cliente.test", "--to", "b@cliente.test; c@cliente.test",
                                                                     "--cc", "beto@ejemplo.test", "--bcc", "ana@ejemplo.test",
                                                                     "--subject", "Varios", "--body", "Hola.",
                                                                     "--attach", "{archivo:oferta.pdf}", "--draft"]},
    {"nombre": "nuevo nota ia", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Nota", "--body", "Hola.", "--nota-ia", "--draft"]},
    {"nombre": "nuevo otra cuenta", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Desde ventas", "--body", "Hola.",
                                                            "--cuenta", "ventas@ejemplo.test", "--draft"]},
    {"nombre": "nuevo diferido", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Diferido", "--body", "Hola.",
                                                         "--diferir", "2026-12-01 09:00", "--draft"]},
    {"nombre": "nuevo enviar interno", "modulo": M, "argv": ["--to", "beto@ejemplo.test", "--subject", "Interno", "--body", "Hola Beto.", "--send"]},
    {"nombre": "nuevo enviar externo", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Externo", "--body", "Hola.", "--send"]},
    {"nombre": "nuevo firmado a mano", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "Firmado",
                                                               "--body", "Hola.\n\nSaludos cordiales.\nAna", "--draft"]},
    {"nombre": "nuevo adjunto inexistente", "modulo": M, "argv": ["--to", "pedro@proveedor.test", "--subject", "x", "--body", "y",
                                                                    "--attach", "{dir}/no-existe.pdf", "--draft"]},
    # librería
    {"nombre": "lib texto a html", "codigo": "import outlook_mail as m\nresultado = m.texto_a_html('Hola Ana,\\n\\nMirá https://ejemplo.test/a.\\n\\n**Paso 1**\\nlinea', nota_ia=True)"},
    {"nombre": "lib direcciones", "codigo": "import outlook_mail as m\nresultado = m._direcciones('\"Pérez, Juan\" <j@x.test>; b@y.test, c@z.test')"},
    {"nombre": "lib lista", "codigo": "import outlook_mail as m\nresultado = [m._lista('a.pdf,b.pdf'), m._lista(['c']), m._lista(None)]"},
    {"nombre": "lib fecha ole", "codigo": "import outlook_mail as m\nresultado = m._ole_date_local('2026-12-01 09:00')"},
    {"nombre": "lib cuentas", "codigo": "import outlook_read as r\nresultado = r.cuentas()"},
    {"nombre": "lib leer sin cuerpo", "codigo": "import outlook_read as r\nresultado = r.leer(%r, cuerpo=False)" % COT},
    {"nombre": "lib listar", "codigo": "import outlook_read as r\nresultado = r.listar('inbox', n=5, todas=True)"},
    {"nombre": "lib buscar borradores", "codigo": "import outlook_read as r\nresultado = r.buscar(asunto='borrador', carpeta='borradores', n=10, todas=True)"},
    {"nombre": "lib crear", "codigo": "import outlook_mail as m\napp, it = m.crear('pedro@proveedor.test', 'Lib', 'Hola')\nit.Save()\nresultado = it.HTMLBody"},
    {"nombre": "lib enviar borrador", "codigo": "import outlook_mail as m\nresultado = m.enviar(to='pedro@proveedor.test', subject='Lib', cuerpo='Hola', draft=True)"},
    {"nombre": "lib asunto sha1", "codigo": "import outlook_read as r\nresultado = [r.asunto_sha1('RE: Fw:  Hola   Mundo'), r.asunto_sha1('')]"},
    {"nombre": "lib huella cuerpo", "codigo": "import outlook_read as r\nresultado = r.huella_cuerpo('Hola https://x.test/y mundo, 2 veces')"},
    {"nombre": "lib asunto sha1 prefijos y mayusculas", "codigo": "import outlook_read as r\nresultado = [r.asunto_sha1('re: RE: rv:HOLA mundo'), r.asunto_sha1('  Reenv: Res : hola\\tmundo '), r.asunto_sha1(None), r.asunto_sha1('RE: \\ud83dHola')]"},
    {"nombre": "lib outlook pids", "codigo": "import subprocess\nfrom types import SimpleNamespace\nimport outlook_read as r\nsubprocess.run = lambda *a, **k: SimpleNamespace(stdout='\"OUTLOOK.EXE\",\"4321\",\"Console\",\"1\",\"9 K\"\\r\\n\"otro.exe\",\"5\",\"x\",\"1\",\"1 K\"\\r\\n')\nresultado = r.outlook_pids()"},
    {"nombre": "lib store por archivo", "codigo": "import outlook_read as r\nimport win32com.client as w\nns = w.Dispatch('Outlook.Application').GetNamespace('MAPI')\nns.AddStoreEx(r'{dir}/lote.pst', 2)\nst = r.store_por_archivo(ns, r'{dir}/lote.pst')\nresultado = [st.DisplayName, st.FilePath, r.store_por_archivo(ns, r'{dir}/otro.pst')]"},
    {"nombre": "lib desmontar pst", "codigo": "import outlook_read as r\nimport win32com.client as w\nns = w.Dispatch('Outlook.Application').GetNamespace('MAPI')\nns.AddStoreEx(r'{dir}/lote.pst', 2)\nr.desmontar_pst(ns, r.store_por_archivo(ns, r'{dir}/lote.pst'))\nresultado = [[s.DisplayName for s in ns.Stores], r.store_por_archivo(ns, r'{dir}/lote.pst')]"},
    {"nombre": "lib carpetas por defecto", "codigo": "import outlook_read as r\nresultado = list(r._CARPETAS_POR_DEFECTO)"},
    {"nombre": "lib html editado", "codigo": "import outlook_read as r\nresultado = r._html_editado('<p>viejo</p><html><body>firma</body></html>', 'nuevo')"},
    {"nombre": "lib quitar destinatarios", "codigo": "import outlook_read as r\nit = r._por_id(%r)\nresultado = [r.quitar_destinatarios(it, 'beto'), it.CC]" % COT},
    {"nombre": "lib firma html", "codigo": "import outlook_mail as m\nresultado = m.firma_html('ana@ejemplo.test')"},
    {"nombre": "lib confirmar despacho", "codigo": "import outlook_mail as m\nm._confirmar_despacho(['beto@ejemplo.test'], 'Beto')\nresultado = 'ok'"},
    {"nombre": "lib ui mostrar", "codigo": "import outlook_ui, outlook_read as r\nresultado = outlook_ui.mostrar(r._por_id(%r))" % COT},
]


# ------------------------------------------------------------------------------------------------ un lado
def _resolver(valor, ids, carpeta, archivos):
    def rep(m):
        clave, arg = m.group(1), m.group(2)
        if clave == "id":
            if arg not in ids:
                raise KeyError(f"no hay un mail con el asunto {arg!r} en el buzón")
            return ids[arg]
        ruta = os.path.join(carpeta, arg)
        if not os.path.exists(ruta):
            contenido = archivos.get(arg)
            if contenido is None:
                contenido = ("%PDF-1.4 inventado " + arg) if arg.endswith(".pdf") else \
                    ("Hola Pedro,\n\nTe escribo con tildes: acción, ñandú, ¿sí?\n\nSaludos cordiales." if arg.endswith(".txt")
                     else "<p>Hola <b>Pedro</b>, ¿todo bien?</p>")
            with open(ruta, "w", encoding="utf-8") as fh:
                fh.write(contenido)
        return ruta
    valor = valor.replace("{dir}", carpeta)
    return re.sub(r"\{(id|archivo):([^}]+)\}", rep, valor)


def _ids(app):
    ids = {}
    for st in app.ns.Stores:
        pila = [st.GetRootFolder()]
        while pila:
            f = pila.pop()
            for it in f._items:
                ids.setdefault(it.Subject, it.EntryID)
            pila.extend(f.Folders)
    return ids


def correr_uno(trabajo):
    """Corre un escenario en este proceso y devuelve lo observado (lo usa el proceso hijo)."""
    sys.path.append(COMPONENTE)
    from mail.outlook import doble
    lado = os.path.abspath(trabajo["lado"])
    for d in reversed([lado] + [os.path.abspath(e) for e in trabajo.get("entorno", [])]):
        sys.path.insert(0, d)
    os.environ.setdefault("MAIL_COMPONENTE", COMPONENTE)
    import random
    random.seed(0)                                   # la prueba de acceso elige un texto al azar: el mismo en los dos
    carpeta = tempfile.mkdtemp(prefix="comparar_")
    os.chdir(carpeta)
    esc = trabajo["escenario"]
    buzon = trabajo.get("buzon") or doble.BUZON_EJEMPLO
    salida, error, resultado = 0, None, None
    out, err = io.StringIO(), io.StringIO()
    with doble.instalar(buzon) as app:
        raiz = os.environ["APPDATA"]
        ids = _ids(app)
        archivos = esc.get("archivos", {})
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                sys.stdin = io.StringIO(esc.get("entrada", ""))
                if "modulo" in esc:
                    argv = [_resolver(a, ids, carpeta, archivos) for a in esc["argv"]]
                    script = os.path.join(lado, esc["modulo"] + ".py")
                    sys.argv = [script] + argv
                    runpy.run_path(script, run_name="__main__")
                else:
                    espacio = {}
                    exec(_resolver(esc["codigo"], ids, carpeta, archivos), espacio)
                    resultado = espacio.get("resultado")
        except SystemExit as e:
            salida = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            if not isinstance(e.code, (int, type(None))):
                err.write(str(e.code) + "\n")
        except BaseException as e:                     # noqa: BLE001 - se informa tal cual
            salida = 1
            error = f"{type(e).__name__}: {e}"
            ultimo = traceback.extract_tb(e.__traceback__)[-1:]
            error += "" if not ultimo else ""
        estado = app.estado()
    reemplazos = [(carpeta, "<dir>"), (raiz, "<appdata>"), (lado, "<lado>"), (COMPONENTE, "<componente>")]

    def limpiar(x):
        from urllib.parse import quote
        s = json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)
        for viejo, nuevo in reemplazos:
            barras = viejo.replace("\\", "/")
            for v in sorted({viejo, barras, viejo.replace("\\", "\\\\"), barras.replace(" ", "%20"), quote(barras)},
                            key=len, reverse=True):
                s = s.replace(v, nuevo)
        s = re.sub(r"\b\d+\.\d+s\b", "<s>s", s)
        s = re.sub(r"(adj|huellas|comparar)_[a-z0-9_]{6,}", r"\1_<tmp>", s)
        return json.loads(s)
    return limpiar({"stdout": out.getvalue(), "stderr": err.getvalue(), "salida": salida, "error": error,
                    "resultado": resultado, "estado": estado})


# ------------------------------------------------------------------------------------------------ la base
BASE = os.path.join(AQUI, "base_portada.json")
ARCHIVOS_BASE = ("outlook_read.py", "outlook_mail.py", "outlook_ui.py")


def huellas_de_funciones(ruta):
    """{nombre: sha256} de cada definición de nivel superior, sin docstrings: cambia si cambia el código, no la prosa."""
    import ast
    import hashlib
    with open(ruta, encoding="utf-8") as fh:
        arbol = ast.parse(fh.read())
    out, resto = {}, []
    for nodo in arbol.body:
        nombre = None
        if isinstance(nodo, (ast.FunctionDef, ast.ClassDef)):
            nombre = nodo.name
        elif isinstance(nodo, ast.Assign) and len(nodo.targets) == 1 and isinstance(nodo.targets[0], ast.Name):
            nombre = nodo.targets[0].id
        if nombre is None:
            # imports y demás sentencias sueltas (sin el docstring del módulo): una sola huella entre todas
            if not (isinstance(nodo, ast.Expr) and isinstance(getattr(nodo, "value", None), ast.Constant)):
                resto.append(ast.dump(nodo))
            continue
        for n in ast.walk(nodo):
            cuerpo = getattr(n, "body", None)
            if isinstance(cuerpo, list) and cuerpo and isinstance(cuerpo[0], ast.Expr) \
                    and isinstance(getattr(cuerpo[0], "value", None), ast.Constant) and isinstance(cuerpo[0].value.value, str):
                n.body = cuerpo[1:] or [ast.Pass()]
        out[nombre] = hashlib.sha256(ast.dump(nodo).encode("utf-8")).hexdigest()
    out["<imports y sentencias sueltas>"] = hashlib.sha256("\n".join(resto).encode("utf-8")).hexdigest()
    return out


def verificar_base(anterior):
    """Lista lo que cambió en la herramienta anterior desde la versión que se portó: eso hay que portarlo antes de
    migrar. Devuelve la lista de cambios (vacía = es la misma versión)."""
    with open(BASE, encoding="utf-8") as fh:
        base = json.load(fh)
    cambios = []
    for archivo in ARCHIVOS_BASE:
        ruta = os.path.join(anterior, archivo)
        if not os.path.isfile(ruta):
            cambios.append(f"{archivo}: no está en --anterior")
            continue
        ahora, antes = huellas_de_funciones(ruta), base.get(archivo, {})
        cambios += [f"{archivo}: {n} es nueva" for n in sorted(set(ahora) - set(antes))]
        cambios += [f"{archivo}: {n} ya no está" for n in sorted(set(antes) - set(ahora))]
        cambios += [f"{archivo}: {n} cambió" for n in sorted(set(ahora) & set(antes)) if ahora[n] != antes[n]]
    return cambios


# --------------------------------------------------------------------------------------------- comparación
def _lado(lado, entorno, escenario, buzon):
    trabajo = {"lado": lado, "entorno": entorno, "escenario": escenario, "buzon": buzon}
    p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--hijo"], input=json.dumps(trabajo),
                       capture_output=True, text=True, encoding="utf-8",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"), timeout=120)
    if p.returncode != 0:
        return {"fallo_del_hijo": (p.stderr or p.stdout)[-2000:]}
    return json.loads(p.stdout)


def _diferencias(a, b):
    difs = []
    for clave in ("stdout", "stderr", "salida", "error", "resultado", "estado", "fallo_del_hijo"):
        va, vb = a.get(clave), b.get(clave)
        if va == vb:
            continue
        ta = va if isinstance(va, str) else json.dumps(va, ensure_ascii=False, indent=1, sort_keys=True)
        tb = vb if isinstance(vb, str) else json.dumps(vb, ensure_ascii=False, indent=1, sort_keys=True)
        diff = list(difflib.unified_diff((ta or "").splitlines(), (tb or "").splitlines(), "anterior", "nueva",
                                         lineterm="", n=1))
        difs.append({"campo": clave, "diff": diff[:80]})
    return difs


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compara la herramienta de Outlook anterior con la nueva.")
    ap.add_argument("--hijo", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--anterior")
    ap.add_argument("--fachadas")
    ap.add_argument("--entorno", action="append", default=[])
    ap.add_argument("--escenarios", help="JSON con una lista de escenarios propios, que se suman")
    ap.add_argument("--buzon", help="JSON con otro buzón inventado (mismo formato que doble.BUZON_EJEMPLO)")
    ap.add_argument("--solo", action="append", help="corre solo los escenarios con este nombre (repetible)")
    ap.add_argument("--informe", help="guarda el detalle en este .json")
    ap.add_argument("--verificar-base", action="store_true",
                    help="solo dice si la herramienta de --anterior es la versión que se portó (y qué cambió si no)")
    a = ap.parse_args(argv)
    if a.hijo:
        print(json.dumps(correr_uno(json.loads(sys.stdin.read())), ensure_ascii=False))
        return 0
    if a.verificar_base:
        if not a.anterior:
            ap.error("--verificar-base va con --anterior")
        cambios = verificar_base(a.anterior)
        for c in cambios:
            print("CAMBIO  " + c)
        print("es la versión portada" if not cambios else
              f"\n{len(cambios)} cambio(s) desde la versión portada: hay que portarlos al componente antes de migrar")
        return 1 if cambios else 0
    if not (a.anterior and a.fachadas):
        ap.error("hacen falta --anterior y --fachadas")
    cambios = verificar_base(a.anterior)
    if cambios:
        print(f"aviso: la herramienta de --anterior cambió desde la versión portada ({len(cambios)} cambio(s); "
              "detalle con --verificar-base)\n")
    escenarios = list(ESCENARIOS)
    if a.escenarios:
        with open(a.escenarios, encoding="utf-8") as fh:
            escenarios += json.load(fh)
    if a.solo:
        desconocidos = sorted(set(a.solo) - {e["nombre"] for e in escenarios})
        if desconocidos:
            ap.error("--solo con escenarios que no existen: " + ", ".join(desconocidos))
        escenarios = [e for e in escenarios if e["nombre"] in a.solo]
    if not escenarios:
        ap.error("no hay escenarios para correr")
    buzon = None
    if a.buzon:
        with open(a.buzon, encoding="utf-8") as fh:
            buzon = json.load(fh)
    informe, distintos = [], 0
    for e in escenarios:
        va = _lado(a.anterior, a.entorno, e, buzon)
        vn = _lado(a.fachadas, a.entorno, e, buzon)
        difs = _diferencias(va, vn)
        # si el ejecutor falló de cualquiera de los dos lados, no hubo comparación: no cuenta como igual
        for lado, v in (("anterior", va), ("nueva", vn)):
            if "fallo_del_hijo" in v and not any(d["campo"] == "fallo_del_hijo" for d in difs):
                difs.append({"campo": "fallo_del_hijo", "diff": [f"{lado}: " + v["fallo_del_hijo"][-500:]]})
        informe.append({"escenario": e["nombre"], "igual": not difs, "diferencias": difs,
                        "anterior": va, "nueva": vn})
        marca = "igual   " if not difs else ("FALLÓ   " if any(d["campo"] == "fallo_del_hijo" for d in difs)
                                             else "DISTINTO")
        print(f"{marca}  {e['nombre']}" + ("" if not difs else "  (" + ", ".join(d["campo"] for d in difs) + ")"))
        distintos += bool(difs)
    print(f"\n{len(escenarios)} escenarios: {len(escenarios) - distintos} iguales, {distintos} distintos")
    if a.informe:
        with open(a.informe, "w", encoding="utf-8") as fh:
            json.dump(informe, fh, ensure_ascii=False, indent=1)
    return 1 if distintos else 0


if __name__ == "__main__":
    sys.exit(main())
