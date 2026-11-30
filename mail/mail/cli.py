"""La línea de comandos: una sola para todos los clientes (CONTRATO §2).

Los subcomandos, las opciones y el texto que imprimen son los de la herramienta de Outlook en uso, letra por letra:
hay personas, agentes y programas que leen esa salida. Lo nuevo (`borrar`, `marcar`, `abrir`, `capacidades`, `nuevo`,
`--ensayo`, `--json`) se suma sin cambiar lo anterior.

Un error del cliente sale como siempre, con su traza y código 1. Lo que el cliente no puede hacer sale con código 3.
"""
import argparse
import json
import sys

from . import politicas
from .adaptador import SIN_IMPORTAR, ClienteAusente, NoSoportado


# ------------------------------------------------------------------------------------------------- impresión
def _print_filas(filas):
    avisos = next((m["_avisos"] for m in filas if m.get("_avisos")), [])
    filas = [m for m in filas if m.get("entry_id")]
    print(f"({len(filas)} mails)")
    for m in filas:
        estado = "NO LEIDO" if m["no_leido"] else "leido"
        bandera = " [!]" if m.get("flagueado") else ""
        adj = f" [{m['adjuntos']} adj]" if m["adjuntos"] else ""
        casilla = f" | {m['casilla']}" if m.get("casilla") else ""
        print(f"{m['fecha']} | {estado:8}{bandera} | {m['de'][:28]:28} | {m['asunto'][:60]}{adj}{casilla}")
        if m.get("carpeta"):   # modo recursivo: sin esto no sabés dónde apareció
            print(f"    en: {m['carpeta']}")
        print(f"    id: {m['entry_id']}")
    for a in avisos:   # la carpeta no existe en esa casilla: se saltea, pero se dice
        print(f"  ({a})" if a.startswith("actualice") else f"  (saltee {a})", file=sys.stderr)


def _print_importar(r):
    t = r["totales"]
    print(f"== {r['cuenta']} | destino «{r['raiz']}» | {len(r['carpetas'])} carpetas · {t['en_arbol']} mails en el "
          f"árbol" + ("" if r["aplicar"] else " | ENSAYO: no se toca nada (--aplicar importa)"))
    for f in r["carpetas"]:
        linea = (f"  {f['ruta'][:50]:50} | en el árbol {f['en_arbol']:5} | ya están {f['ya_estan']:5} | "
                 f"repetidos {f['repetidos']:3}")
        if r["aplicar"]:
            linea += (f" | importados {f['importados']:5} | conteo {f['antes']} -> "
                      f"{'?' if f['despues'] is None else f['despues']}"
                      + (" (carpeta creada)" if f["creada"] else "") + ("" if f["ok"] else " | FALLA"))
        else:
            linea += f" | entrarían {f['entrarian']:5}" + ("" if f["existe"] else " | carpeta nueva")
        if f.get("especial") and f.get("destino"):
            linea += f" | va a «{f['destino']}» ({f['especial']})"
        print(linea)
    for e in r["errores"]:
        print(f"  !! {e}", file=sys.stderr)
    if r["ignorados"]:
        print(f"  ({r['ignorados']} archivos que no son .eml, ignorados)")
    if r["aplicar"]:
        print(f">> importados {t['importados']} de {t['en_arbol']} "
              f"(ya estaban {t['ya_estan']}, repetidos en el árbol {t['repetidos']}); "
              + ("el conteo de cada carpeta da" if r["ok"] else "EL CONTEO NO DA"))
    else:
        print(f">> entrarían {t['entrarian']} de {t['en_arbol']} (ya están {t['ya_estan']}, repetidos en el árbol "
              f"{t['repetidos']})" + ("" if r["ok"] else "; HAY ERRORES (arriba)"))


def _validar_copia(a):
    """`arbol`/`marcas --pst`: la copia va sola y con su dueño. Sin `--casilla` el censo saldría con `smtp` vacío y no
    se podría atar a su casilla; con `--cuenta`/`--todas` no se sabría qué archivo describe."""
    if a.pst and (a.cuenta or a.todas):
        sys.exit(f"{a.cmd}: --pst va solo (sin --cuenta ni --todas)")
    if a.pst and not a.casilla:
        sys.exit(f"{a.cmd}: con --pst hace falta --casilla (la casilla dueña de la copia)")
    if not a.pst and (a.casilla or getattr(a, "remitente", None)):
        sys.exit(f"{a.cmd}: --casilla y --remitente van solo con --pst")


def _cuerpo_cli(body=None, body_file=None):
    """El cuerpo de la línea de comandos sin pasar por el codepage de la consola.

    PowerShell 5.1 puede leer un archivo UTF-8 sin BOM como ANSI antes de pasarlo a `--body`: cuando Python recibe el
    argumento, el texto ya llega roto (`dÃ­as`) y el cliente lo guarda así. `--body-file` abre el original dentro de
    Python como UTF-8 (acepta BOM) y saltea ese paso."""
    import os
    if body_file:
        ruta = os.path.abspath(body_file)
        if not os.path.isfile(ruta):
            raise FileNotFoundError(f"archivo de cuerpo no encontrado: {ruta}")
        with open(ruta, "r", encoding="utf-8-sig") as fh:
            return fh.read()
    return body or ""


_SALIDA = []   # con --json, la salida estándar real: lo demás que se imprime durante el comando va a stderr


def _json(datos):
    print(json.dumps(datos, ensure_ascii=False, indent=1, default=str), file=_SALIDA[-1] if _SALIDA else sys.stdout)


# --------------------------------------------------------------------------------------------------- parser
_DESCRIPCION = {
    "outlook_read": "Leer/browsear Outlook por COM (read-only + responder).",
    "mail": "Leer, ordenar y preparar borradores en el cliente de correo (Outlook o Thunderbird).",
}


def _opciones_casa(p, comando):
    """Suma al subparser las opciones que declara la casa y devuelve sus `dest`."""
    destinos = []
    for nombres, kw in politicas.opciones(comando):
        destinos.append(p.add_argument(*nombres, **kw).dest)
    return destinos


def _de_la_casa(a, destinos):
    return {d: getattr(a, d) for d in destinos}


def _args_nuevo(ap, programa):
    """Las opciones de un mail nuevo: las de `outlook_mail.py`, en el mismo orden."""
    ap.add_argument("--to", required=True, action="append",
                    help="destinatarios separados por ';' o ',' (repetible: se suman, no se pisan)")
    ap.add_argument("--subject", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--body", help="cuerpo en texto plano")
    g.add_argument("--body-file", help=".html/.htm se usa tal cual; otro se convierte de texto")
    ap.add_argument("--cc", action="append", help="repetible: se suman")
    ap.add_argument("--bcc", action="append", help="repetible: se suman")
    ap.add_argument("--attach", action="append", default=[], help="ruta de adjunto (repetible)")
    casa = _opciones_casa(ap, "nuevo")
    ap.add_argument("--nota-ia", action="store_true", help="agrega el footer de disclosure IA")
    ap.add_argument("--cuenta", default=None,
                    help="SmtpAddress para forzar la cuenta de salida; default = cuenta default del perfil")
    ap.add_argument("--diferir", metavar="'AAAA-MM-DD HH:MM'",
                    help="entrega diferida en HORA LOCAL de pared (no entregar antes de). Actua al enviar.")
    m = ap.add_mutually_exclusive_group()
    m.add_argument("--send", action="store_true", help="enviar directo (sin revisar)")
    m.add_argument("--draft", action="store_true", help="guardar en Borradores")
    return casa


def _hacer_nuevo(ad, a, casa):
    opciones = _de_la_casa(a, casa)
    if a.body is not None:
        cuerpo = politicas.cuerpo_html(a.body, dict(opciones, nota_ia=a.nota_ia))
    else:
        raw = open(a.body_file, encoding="utf-8").read()
        if a.body_file.lower().endswith((".html", ".htm")):
            cuerpo = raw
        else:
            cuerpo = politicas.cuerpo_html(raw, dict(opciones, nota_ia=a.nota_ia))
    to, cc, bcc = ("; ".join(v) if v else None for v in (a.to, a.cc, a.bcc))
    return ad.nuevo(to, a.subject, cuerpo, cc=cc, bcc=bcc, attachments=a.attach, cuenta=a.cuenta, send=a.send,
                    draft=a.draft, diferir=a.diferir, **opciones)


def _parser(programa):
    ap = argparse.ArgumentParser(description=_DESCRIPCION.get(programa, _DESCRIPCION["mail"]))
    ap.add_argument("--json", dest="salida_json", action="store_true",
                    help="la salida en JSON (va antes del comando)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    casa = {}

    sub.add_parser("cuentas", help="lista las casillas del perfil (ordenadas por prioridad de lectura)")
    sub.add_parser("actualizar", help="Enviar y recibir todas las carpetas (F9) y espera a que termine")

    p = sub.add_parser("gal", help="resuelve el EMAIL de una persona en la libreta (GAL + Contactos); NO deduzcas el mail")
    p.add_argument("nombre", help="nombre y/o apellido (matchea la entrada que contiene TODOS los terminos)")
    p.add_argument("--n", type=int, default=10)

    p = sub.add_parser("listar", help="ultimos mails de una carpeta")
    p.add_argument("--carpeta", default="inbox")
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--no-leidos", action="store_true")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver subcomando 'cuentas'); default = store principal")
    p.add_argument("--todas", action="store_true", help="barre TODAS las casillas del perfil (columna extra con el origen)")
    p.add_argument("--actualizar", action="store_true", help="Enviar y recibir antes de listar (esperas un mail recien llegado)")
    p.add_argument("--orden", choices=["fecha", "remitente", "asunto"], default="fecha",
                   help="orden de la lista (default: fecha, mas nuevos primero)")

    p = sub.add_parser("carpetas", help="arbol de subcarpetas + conteo (los destinos validos de 'mover')")
    p.add_argument("--carpeta", default="inbox", help="raiz del arbol (alias o ruta); default = inbox")
    p.add_argument("--profundidad", type=int, default=3)
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver subcomando 'cuentas'); default = store principal")

    p = sub.add_parser("arbol", help="censo completo: archivo PST (ruta, bytes) + cada carpeta con conteo y tipo; JSON y diff")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver 'cuentas'); default = store principal")
    p.add_argument("--todas", action="store_true", help="todos los archivos de datos del perfil (incluye PST agregados a mano)")
    p.add_argument("--json", dest="salida", help="guarda el censo en este .json")
    p.add_argument("--diff", help="compara contra un censo .json anterior (sin diferencias = mismo arbol y conteos)")
    p.add_argument("--clases", action="store_true", help="en carpetas de correo, conteo por familia de MessageClass (nota, reporte, reunion, otro)")
    p.add_argument("--hasta", help="corte UTC 'AAAA-MM-DDTHH:MM:SSZ': descuenta lo que entró después (censo del PST tal como se copió)")
    p.add_argument("--pst", help="COPIA de un PST de otra PC: la monta por ruta y la desmonta al final (va con --casilla)")
    p.add_argument("--casilla", help="con --pst: la casilla dueña de esa copia (queda como 'smtp' del censo)")

    p = sub.add_parser("marcas", help="items con marca Privado/Confidencial o con Cco (lo que readpst no conserva); JSON, sin asunto ni cuerpo")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver 'cuentas'); default = store principal")
    p.add_argument("--todas", action="store_true", help="todos los archivos de datos del perfil")
    p.add_argument("--json", dest="salida", required=True, help="guarda las marcas en este .json")
    p.add_argument("--hasta", help="corte UTC 'AAAA-MM-DDTHH:MM:SSZ': ignora lo que entró después")
    p.add_argument("--pst", help="COPIA de un PST de otra PC: la monta por ruta y la desmonta al final (va con --casilla)")
    p.add_argument("--casilla", help="con --pst: la casilla dueña de esa copia (su Cco se busca en lo que mandó)")
    p.add_argument("--remitente", action="append", help="con --pst: otra dirección del dueño cuyo Cco buscar (repetible)")

    p = sub.add_parser("huellas", help="huella de cada item de un store/PST (message_id, fechas, de/para, hash de "
                                       "asunto y adjuntos, clase, enviado/leido); JSON, solo lectura, sin asunto ni cuerpo")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--pst", help="ruta del .pst (si no está montado lo monta y lo desmonta al final)")
    g.add_argument("--store", help="store ya montado: SmtpAddress de la casilla o nombre visible")
    p.add_argument("--raiz", action="append", help="baja solo desde esta carpeta: un --raiz por nivel (nombres con '/' "
                                                   "van enteros)")
    p.add_argument("--json", dest="salida", required=True, help="guarda las huellas en este .json")

    p = sub.add_parser("buscar", help="filtra por remitente/asunto/fecha/flags (server-side)")
    p.add_argument("--de", help="remitente contiene (nombre o email)")
    p.add_argument("--asunto", help="asunto contiene")
    p.add_argument("--desde", help="fecha AAAA-MM-DD (>=)")
    p.add_argument("--hasta", help="fecha AAAA-MM-DD (<=)")
    p.add_argument("--no-leidos", action="store_true")
    p.add_argument("--con-adjuntos", action="store_true")
    p.add_argument("--flagueados", action="store_true", help="solo los de bandera roja = la cola del agente")
    p.add_argument("--carpeta", default="inbox")
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver subcomando 'cuentas'); default = store principal")
    p.add_argument("--todas", action="store_true", help="barre TODAS las casillas del perfil: usalo cuando la pregunta es si el mail EXISTE")
    p.add_argument("--recursivo", action="store_true", help="baja a las subcarpetas de la carpeta base (los mails YA ARCHIVADOS no estan en el inbox)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--actualizar", dest="actualizar", action="store_const", const=True, default=None,
                   help="Enviar y recibir ANTES de buscar (default: solo si vuelve vacia y el rango llega a hoy)")
    g.add_argument("--sin-actualizar", dest="actualizar", action="store_const", const=False,
                   help="nunca refresca (barrido historico)")

    p = sub.add_parser("leer", help="cuerpo + headers de un mail por EntryID")
    p.add_argument("entry_id")
    p.add_argument("--full", action="store_true", help="cuerpo entero (default: 4000 chars)")

    p = sub.add_parser("adjuntos", help="baja los adjuntos de un mail a una carpeta")
    p.add_argument("entry_id")
    p.add_argument("--dest", required=True)

    p = sub.add_parser("guardar-mail", help="guarda el mail ENTERO como .msg (para archivar en el fileserver el mail que ES el documento)")
    p.add_argument("entry_id")
    p.add_argument("--dest", required=True)
    p.add_argument("--nombre", help="nombre del archivo sin extension (default: AAAAMMDD_HHMM + asunto)")

    p = sub.add_parser("reemplazar-adjunto", help="reemplaza un adjunto exacto de un borrador sin tocar el resto")
    p.add_argument("entry_id")
    p.add_argument("--archivo", required=True, help="ruta del archivo nuevo")
    p.add_argument("--nombre", help="nombre exacto del adjunto actual; default = basename de --archivo")

    p = sub.add_parser("agregar-adjunto", help="agrega un archivo a un borrador existente sin tocar el resto")
    p.add_argument("entry_id")
    p.add_argument("--archivo", required=True, help="ruta del archivo a agregar")

    p = sub.add_parser("quitar-adjunto", help="quita un adjunto exacto de un borrador sin tocar el resto")
    p.add_argument("entry_id")
    p.add_argument("--nombre", required=True, help="nombre exacto del adjunto a quitar")

    p = sub.add_parser("enviar-borrador", help="envia el borrador existente tras OK humano; aplica guarda de despacho")
    p.add_argument("entry_id")
    p.add_argument("--cuenta", help="SMTP de la casilla del borrador")

    p = sub.add_parser("editar-borrador", help="reemplaza el texto propio y conserva firma, cita, sobre y adjuntos")
    p.add_argument("entry_id")
    p.add_argument("--asunto", help="asunto nuevo opcional; por defecto conserva el actual")
    p.add_argument("--cuenta", help="SMTP de la casilla; acelera/resuelve items en stores secundarios")
    cuerpo = p.add_mutually_exclusive_group(required=True)
    cuerpo.add_argument("--body", help="cuerpo en texto plano; para tildes, preferir --body-file")
    cuerpo.add_argument("--body-file", help="archivo UTF-8 con el cuerpo")
    cuerpo.add_argument("--reemplazar", help="texto literal unico a corregir sin rehacer cuerpo/firma")
    p.add_argument("--por", help="texto nuevo para --reemplazar")

    p = sub.add_parser("destinatarios-borrador", help="reemplaza Para y/o CC de un borrador sin tocar el resto")
    p.add_argument("entry_id")
    p.add_argument("--to", help="nuevo Para (';' o ',' entre direcciones)")
    p.add_argument("--cc", help="nuevo CC; \"\" lo vacia")
    p.add_argument("--cuenta", help="SMTP de la casilla; acelera/resuelve items en stores secundarios")

    p = sub.add_parser("tablas", help="extrae las tablas del cuerpo HTML (el texto plano las aplasta)")
    p.add_argument("entry_id")
    p.add_argument("--min-filas", type=int, default=2, help="descarta tablas con menos filas (layout de firmas)")

    p = sub.add_parser("mover", help="archiva un mail (por EntryID) en otra carpeta (ej. la del proveedor)")
    p.add_argument("entry_id")
    p.add_argument("--carpeta", required=True, help="alias o ruta destino, ej. 'Bandeja de entrada/Proveedores' o solo 'Proveedores'")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla destino (ver subcomando 'cuentas'); default = store principal")
    p.add_argument("--ensayo", action="store_true", help="dice qué mail movería, sin moverlo")

    p = sub.add_parser("crear-carpeta", help="crea una subcarpeta de mail (el padre tiene que existir)")
    p.add_argument("ruta", help="ruta COMPLETA del destino, ej. '01 Clientes/Empresa/Planta'")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver subcomando 'cuentas'); default = store principal")

    p = sub.add_parser("favorito", help="consulta/agrega una carpeta existente a Favoritos, sin duplicar")
    p.add_argument("carpeta", help="ruta de la carpeta existente")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla destino")
    p.add_argument("--aplicar", action="store_true", help="agregar; sin esta bandera solo consulta")

    p = sub.add_parser("desmarcar", help="saca la bandera roja (cierre del flagueado: desmarcar + mover)")
    p.add_argument("entry_id", nargs="+")
    p.add_argument("--ensayo", action="store_true", help="dice qué mails tocaría, sin tocarlos")

    p = sub.add_parser("marcar-leido", help="marca un mail como leido (o --no-leido); ej. copias CCO a uno mismo antes de moverlas a enviados")
    p.add_argument("entry_id", nargs="+")
    p.add_argument("--no-leido", action="store_true", help="marcarlo como NO leido")
    p.add_argument("--ensayo", action="store_true", help="dice qué mails tocaría, sin tocarlos")

    p = sub.add_parser("responder", help="deja un borrador de respuesta (no envia)")
    p.add_argument("entry_id")
    casa["responder"] = _opciones_casa(p, "responder")
    cuerpo = p.add_mutually_exclusive_group(required=True)
    cuerpo.add_argument("--body", help="cuerpo en texto plano; para tildes, preferir --body-file")
    cuerpo.add_argument("--body-file", help="archivo UTF-8 con el cuerpo (camino seguro en PowerShell)")
    p.add_argument("--todos", action="store_true", help="responder a todos (ReplyAll)")
    p.add_argument("--desde-casilla", help="SmtpAddress de la casilla de SALIDA (default: la que recibio el original)")
    p.add_argument("--cc", action="append", help="copia extra que el hilo no trae (repetible)")
    p.add_argument("--quitar", action="append", metavar="TEXTO",
                   help="saca del hilo heredado al destinatario que matchee (repetible); tu propia casilla "
                        "cuando respondes un mail TUYO de Enviados, o el que no debe ver un monto")
    p.add_argument("--adjunto", action="append", help="ruta de archivo a adjuntar (repetible)")
    p.add_argument("--diferir", help='entrega diferida, hora local de pared: "AAAA-MM-DD HH:MM" (actua al ENVIAR)')
    g = p.add_mutually_exclusive_group()
    g.add_argument("--send", action="store_true")
    g.add_argument("--draft", action="store_true")

    p = sub.add_parser("reenviar", help="deja un borrador de reenvio (no envia); ej. acuse de OC que se pide reenviando el mail")
    p.add_argument("entry_id")
    p.add_argument("--to", action="append", required=True, help="destinatario (repetible)")
    casa["reenviar"] = _opciones_casa(p, "reenviar")
    cuerpo = p.add_mutually_exclusive_group(required=True)
    cuerpo.add_argument("--body", help="cuerpo en texto plano; para tildes, preferir --body-file")
    cuerpo.add_argument("--body-file", help="archivo UTF-8 con el cuerpo (camino seguro en PowerShell)")
    p.add_argument("--cc", action="append", help="copia (repetible; el reenvio no hereda ninguna)")
    p.add_argument("--desde-casilla", help="SmtpAddress de la casilla de SALIDA (default: la que recibio el original)")
    p.add_argument("--quitar", action="append", metavar="TEXTO", help="saca al destinatario que matchee (repetible)")
    p.add_argument("--adjunto", action="append", help="ruta de archivo a adjuntar (repetible)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--send", action="store_true")
    g.add_argument("--draft", action="store_true")

    p = sub.add_parser("prueba", help="prueba de acceso a Outlook (a tu propia casilla); valida el alta de un usuario nuevo")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--draft", action="store_true", help="dejar en Borradores en vez de enviar")
    g.add_argument("--display", action="store_true", help="abrir para revision en vez de enviar")

    # --- nuevos: no estaban en la herramienta de Outlook ---------------------------------------------------------
    p = sub.add_parser("borrar", help="manda mails a la Papelera de su casilla (nunca borra para siempre)")
    p.add_argument("entry_id", nargs="+")
    p.add_argument("--ensayo", action="store_true", help="dice qué mails mandaría a la Papelera, sin tocarlos")

    p = sub.add_parser("marcar", help="pone la bandera (la inversa de 'desmarcar')")
    p.add_argument("entry_id", nargs="+")
    p.add_argument("--ensayo", action="store_true", help="dice qué mails tocaría, sin tocarlos")

    p = sub.add_parser("abrir", help="abre un mail o un borrador en una ventana del cliente")
    p.add_argument("entry_id")

    p = sub.add_parser("nuevo", help="deja un borrador de un mail nuevo (no envia); las opciones de outlook_mail.py")
    casa["nuevo"] = _args_nuevo(p, programa)

    p = sub.add_parser("importar", help="importa un árbol de .eml a las carpetas de la casilla, sin duplicar por "
                                        "Message-ID; ensayo por defecto")
    p.add_argument("--origen", required=True, help="el árbol: un directorio por carpeta (nombres saneados con %%XX) "
                                                   "y un .eml por mail")
    p.add_argument("--cuenta", help="SmtpAddress de la casilla (ver 'cuentas'); default = store principal")
    p.add_argument("--raiz", help="carpeta bajo la que va el árbol (alias o ruta; tiene que existir); default = la "
                                  "raíz de la casilla")
    p.add_argument("--aplicar", action="store_true", help="crea las carpetas que faltan, importa y relee el conteo; "
                                                          "sin esta bandera solo cuenta")

    sub.add_parser("capacidades", help="lo que puede y no puede el cliente activo")
    return ap, casa


# ---------------------------------------------------------------------------------------------- despacho
def _ensayo(ad, ids, accion, js=False, papelera=False):
    """Lo que haría el comando, sin tocar nada. Con `papelera`, avisa los mails que ya están ahí (borrar los rehúsa)."""
    filas = []
    for i in ids:
        d = ad.leer(i, cuerpo=False)
        fila = {"entry_id": i, "fecha": d["fecha"], "de": d["de"], "asunto": d["asunto"], "accion": accion}
        if papelera and ad.en_papelera(i):
            fila["accion"] = "ya está en la Papelera: no se tocaría"
        filas.append(fila)
    if js:
        return _json(filas)
    for f in filas:
        print(f"(ensayo) {f['accion']}: {f['fecha']} | {f['de'][:28]:28} | {f['asunto'][:60]}")
        print(f"    id: {f['entry_id']}")


def _en_lote(ids, operar, linea, js):
    """Aplica `operar` a cada id e imprime cada resultado apenas ocurre. Si uno falla, dice cuáles quedaron aplicados
    y propaga el error (con --json, devuelve lo hecho y el error, y sale con 1)."""
    hechos = []
    for i in ids:
        try:
            r = operar(i)
        except Exception as e:
            if js:
                _json(hechos + [{"entry_id": i, "error": f"{type(e).__name__}: {e}"}])
                sys.exit(1)
            if len(ids) > 1:
                aplicados = ", ".join(h.get("_id", "") for h in hechos) or "ninguno"
                print(f"!! falló {i}; ya quedaron aplicados: {aplicados}", file=sys.stderr)
            raise
        hechos.append(dict(r, _id=i))
        if not js:
            linea(r)
    if js:
        _json([{k: v for k, v in h.items() if k != "_id"} | {"entry_id_pedido": h["_id"]} for h in hechos])


def _ordenar(filas, orden):
    if orden == "remitente":
        return sorted(filas, key=lambda m: (m.get("de") or "").casefold())
    if orden == "asunto":
        return sorted(filas, key=lambda m: (m.get("asunto") or "").casefold())
    return filas


def _correr(ad, a, casa):
    js = a.salida_json
    if a.cmd == "actualizar":
        r = ad.actualizar()
        if js:
            return _json(r)
        print(f"Enviar y recibir: {r['segundos']}s")
        for e in r["errores"]:
            print(f"  aviso: {e}")
    elif a.cmd == "cuentas":
        filas = ad.cuentas()
        if js:
            return _json(filas)
        print(f"({len(filas)} casillas, en orden de prioridad de lectura)")
        for c in filas:
            print(f"  {c['smtp']:35} | {c['tipo']:8} {c['pais']:2} | store: {c['store']}")
    elif a.cmd == "gal":
        filas = ad.gal(a.nombre, a.n)
        if js:
            return _json(filas)
        print(f"({len(filas)} coincidencias para '{a.nombre}')")
        for c in filas:
            print(f"  {c['nombre'][:35]:35} | {c['email']:35} | {c['libreta']}")
        if not filas:
            print("  (nada: probá con menos términos, o solo el apellido. NO deduzcas el mail.)")
    elif a.cmd == "listar":
        filas = _ordenar(ad.listar(a.carpeta, a.n, a.no_leidos, cuenta=a.cuenta, todas=a.todas,
                                   actualizar=a.actualizar), a.orden)
        return _json(filas) if js else _print_filas(filas)
    elif a.cmd == "carpetas":
        filas = ad.carpetas(a.carpeta, cuenta=a.cuenta, profundidad=a.profundidad)
        if js:
            return _json(filas)
        print(f"({len(filas)} subcarpetas bajo '{a.carpeta}' — la ruta se pega tal cual en 'mover --carpeta')")
        for f in filas:
            sangria = "  " * f["ruta"].count("/")
            print(f"  {sangria}{f['ruta']:60} | {f['n']:5} items")
    elif a.cmd == "arbol":
        _validar_copia(a)
        lec = ad.propio("arbol")
        censo = lec.arbol(cuenta=a.cuenta, todas=a.todas, clases=a.clases, hasta=a.hasta, pst=a.pst, casilla=a.casilla)
        if a.salida:
            with open(a.salida, "w", encoding="utf-8") as fh:
                json.dump(censo, fh, ensure_ascii=False, indent=1)
        for s in censo:
            tam = f"{s['bytes'] / 1e9:.2f} GB" if s["bytes"] else "sin archivo local"
            total = sum(c["n"] or 0 for c in s["carpetas"])
            print(f"== {s['smtp'] or '(sin casilla)'} | store: {s['store']} | {tam} | "
                  f"{len(s['carpetas'])} carpetas | {total} items")
            print(f"   {s['archivo']}")
            for tipo in sorted({c["tipo"] for c in s["carpetas"]}):
                n = sum(c["n"] or 0 for c in s["carpetas"] if c["tipo"] == tipo)
                print(f"     {tipo:12} {n:8} items")
            if a.clases:
                tot = {}
                for c in s["carpetas"]:
                    for k, v in (c.get("clases") or {}).items():
                        tot[k] = tot.get(k, 0) + v
                print("     clases en carpetas de correo: " + " · ".join(f"{k} {v}" for k, v in tot.items()))
        if a.diff:
            with open(a.diff, encoding="utf-8") as fh:
                difs = lec.arbol_diff(json.load(fh), censo)
            print(f"-- diff contra {a.diff}: {len(difs)} diferencia(s)")
            for d in difs:
                print("   " + d)
        if a.salida:
            print(f">> censo guardado en {a.salida}")
    elif a.cmd == "marcas":
        _validar_copia(a)
        lec = ad.propio("marcas")
        filas = lec.marcas(cuenta=a.cuenta, todas=a.todas, hasta=a.hasta, pst=a.pst, casilla=a.casilla,
                           remitentes=a.remitente)
        with open(a.salida, "w", encoding="utf-8") as fh:
            json.dump(filas, fh, ensure_ascii=False, indent=1)
        por_store = {}
        for f in filas:
            s = por_store.setdefault(f["store"], {"sensitivity": 0, "cco": 0, "sin_message_id": 0, "errores": 0})
            if "error" in f:
                s["errores"] += 1
                continue
            s["sensitivity"] += bool(f["sensitivity"])
            s["cco"] += bool(f["cco"])
            s["sin_message_id"] += not f["message_id"]
        for store, s in por_store.items():
            print(f"== {store}: {s['sensitivity']} con marca · {s['cco']} con Cco · "
                  f"{s['sin_message_id']} sin Message-ID · {s['errores']} carpetas con error")
        print(f">> marcas guardadas en {a.salida}")
    elif a.cmd == "huellas":
        lec = ad.propio("huellas")
        h = lec.huellas(pst=a.pst, store=a.store, raiz=a.raiz,
                        progreso=lambda n: print(f"   ... {n} items", file=sys.stderr))
        with open(a.salida, "w", encoding="utf-8") as fh:
            json.dump(h, fh, ensure_ascii=False, indent=1)
        n_adj = sum(len(i["adjuntos"]) for i in h["items"])
        print(f"== {h['store']} | {h['archivo'] or '(sin archivo)'}: {len(h['carpetas'])} carpetas · "
              f"{len(h['items'])} items · {n_adj} adjuntos hasheados · {len(h['errores'])} errores"
              + (" · montado y desmontado (el lock del .pst sigue hasta cerrar Outlook)" if h["montado_por_huellas"] else ""))
        print(f">> huellas guardadas en {a.salida}")
    elif a.cmd == "buscar":
        filas = ad.buscar(a.de, a.asunto, a.desde, a.hasta, a.no_leidos, a.con_adjuntos, flagueados=a.flagueados,
                          carpeta=a.carpeta, n=a.n, cuenta=a.cuenta, todas=a.todas, recursivo=a.recursivo,
                          actualizar=a.actualizar)
        return _json(filas) if js else _print_filas(filas)
    elif a.cmd == "leer":
        d = ad.leer(a.entry_id, cuerpo=True, limite=None if a.full else 4000)
        if js:
            return _json(d)
        print(f"De     : {d['de']} <{d.get('remitente_email','')}>")
        print(f"Fecha  : {d['fecha']}    ({'NO LEIDO' if d['no_leido'] else 'leido'})")
        print(f"Para   : {d.get('para','')}"
              + (f"  <{'; '.join(d['para_emails'])}>" if d.get("para_emails") else ""))
        if d.get("cc"):
            print(f"CC     : {d['cc']}"
                  + (f"  <{'; '.join(d['cc_emails'])}>" if d.get("cc_emails") else ""))
        print(f"Asunto : {d['asunto']}")
        if d["adjuntos_nombres"]:
            print(f"Adjunt.: {', '.join(d['adjuntos_nombres'])}")
        print("-" * 70)
        print(d["cuerpo"])
        if d.get("truncado"):
            print("\n[... truncado; usa --full para el cuerpo entero ...]")
    elif a.cmd == "adjuntos":
        rutas = ad.guardar_adjuntos(a.entry_id, a.dest)
        if js:
            return _json(rutas)
        print(f">> {len(rutas)} adjunto(s) guardado(s) en {a.dest}:")
        for r in rutas:
            print("   " + r)
    elif a.cmd == "guardar-mail":
        ruta = ad.guardar_mail(a.entry_id, a.dest, nombre=a.nombre)
        if js:
            return _json({"ruta": ruta})
        print(f">> mail guardado como .{ad.formato_mail}: {ruta}")
    elif a.cmd == "reemplazar-adjunto":
        r = ad.reemplazar_adjunto(a.entry_id, a.archivo, nombre=a.nombre)
        if js:
            return _json(r)
        print(f">> reemplazado {r['reemplazado']!r} por {r['nuevo']!r}: {r['asunto']}")
        print(f"   adjuntos: {', '.join(r['adjuntos'])}")
    elif a.cmd == "agregar-adjunto":
        r = ad.agregar_adjunto(a.entry_id, a.archivo)
        if js:
            return _json(r)
        print(f">> agregado {r['nuevo']!r}: {r['asunto']}")
        print(f"   adjuntos: {', '.join(r['adjuntos'])}")
    elif a.cmd == "quitar-adjunto":
        r = ad.quitar_adjunto(a.entry_id, a.nombre)
        if js:
            return _json(r)
        print(f">> quitado {r['quitado']!r}: {r['asunto']}")
        print(f"   adjuntos: {', '.join(r['adjuntos'])}")
    elif a.cmd == "enviar-borrador":
        r = ad.enviar_borrador(a.entry_id, cuenta=a.cuenta)
        if js:
            return _json(r)
        print(f">> ENVIADO a {r['para']} - asunto: {r['asunto']}")
    elif a.cmd == "editar-borrador":
        cuerpo = _cuerpo_cli(a.body, a.body_file) if a.reemplazar is None else None
        r = ad.editar_borrador(a.entry_id, cuerpo, cuenta=a.cuenta, nuevo_asunto=a.asunto,
                               reemplazar=a.reemplazar, por=a.por)
        if js:
            return _json(r)
        print(f">> cuerpo reemplazado en BORRADORES: {r['asunto']}")
        print(f"   Para: {r['para']}")
        if r["cc"]:
            print(f"   CC: {r['cc']}")
        print(f"   adjuntos conservados: {', '.join(r['adjuntos']) or '(ninguno)'}")
        print(f"   id: {r['entry_id']}")
    elif a.cmd == "destinatarios-borrador":
        r = ad.cambiar_destinatarios(a.entry_id, to=a.to, cc=a.cc, cuenta=a.cuenta)
        if js:
            return _json(r)
        print(f">> destinatarios cambiados en BORRADORES: {r['asunto']}")
        print(f"   Para: {'; '.join(r['para'])}")
        print(f"   CC: {'; '.join(r['cc']) or '(ninguno)'}")
        print(f"   adjuntos conservados: {', '.join(r['adjuntos']) or '(ninguno)'}")
        print(f"   id: {r['entry_id']}")
    elif a.cmd == "tablas":
        ts = ad.tablas(a.entry_id, a.min_filas)
        if js:
            return _json(ts)
        print(f">> {len(ts)} tabla(s) con >= {a.min_filas} filas")
        for i, t in enumerate(ts, 1):
            print(f"\n-- tabla {i} ({len(t)} filas)")
            for fila in t:
                print("   " + " | ".join(fila))
    elif a.cmd == "mover":
        if a.ensayo:
            destino = ad.resolver_carpeta(a.carpeta, cuenta=a.cuenta, entry_id=a.entry_id)   # levanta si no existe
            texto = f"movería a «{destino}»" if destino else f"movería a «{a.carpeta}» (sin comprobar la carpeta)"
            return _ensayo(ad, [a.entry_id], texto, js)
        r = ad.mover(a.entry_id, a.carpeta, cuenta=a.cuenta)
        if js:
            return _json(r)
        print(f">> movido a «{r['carpeta']}»: {r['asunto']}")
        if r["entry_id"]:
            print(f"   nuevo id: {r['entry_id']}")
    elif a.cmd == "crear-carpeta":
        r = ad.crear_carpeta(a.ruta, cuenta=a.cuenta)
        if js:
            return _json(r)
        print(f">> {'creada' if r['creada'] else 'ya existía'}: «{r['ruta']}»")
    elif a.cmd == "favorito":
        r = ad.propio("favorito").favorito(a.carpeta, cuenta=a.cuenta, aplicar=a.aplicar)
        return _json(r) if js else print(json.dumps(r, ensure_ascii=False))
    elif a.cmd == "desmarcar":
        if a.ensayo:
            return _ensayo(ad, a.entry_id, "le sacaría la bandera", js)
        _en_lote(a.entry_id, ad.desmarcar, lambda r: print(
            f">> {'SIGUE FLAGUEADO (revisar)' if r['flagueado'] else 'sin bandera'}: {r['asunto']}"), js)
    elif a.cmd == "marcar-leido":
        if a.ensayo:
            return _ensayo(ad, a.entry_id, "lo marcaría como " + ("NO leido" if a.no_leido else "leido"), js)
        _en_lote(a.entry_id, lambda i: ad.marcar_leido(i, leido=not a.no_leido),
                 lambda r: print(f">> {'NO leido' if r['no_leido'] else 'leido'}: {r['asunto']}"), js)
    elif a.cmd == "responder":
        cuerpo = _cuerpo_cli(a.body, a.body_file)
        r = ad.responder(a.entry_id, cuerpo, responder_a_todos=a.todos, attachments=a.adjunto, send=a.send,
                         draft=a.draft, cc=a.cc, desde_casilla=a.desde_casilla, diferir=a.diferir, quitar=a.quitar,
                         **_de_la_casa(a, casa["responder"]))
        return _json({"estado": r}) if js else print(r)
    elif a.cmd == "reenviar":
        cuerpo = _cuerpo_cli(a.body, a.body_file)
        r = ad.reenviar(a.entry_id, a.to, cuerpo, attachments=a.adjunto, send=a.send, draft=a.draft,
                        desde_casilla=a.desde_casilla, quitar=a.quitar, cc=a.cc, **_de_la_casa(a, casa["reenviar"]))
        return _json({"estado": r}) if js else print(r)
    elif a.cmd == "prueba":
        r = ad.prueba(send=not (a.draft or a.display), draft=a.draft)
        return _json({"estado": r}) if js else print(r)
    elif a.cmd == "borrar":
        if a.ensayo:
            return _ensayo(ad, a.entry_id, "iría a la Papelera", js, papelera=True)

        def linea(r):
            print(f">> a la Papelera («{r['carpeta']}»): {r['asunto']}")
            if r["entry_id"]:
                print(f"   nuevo id: {r['entry_id']}")
        _en_lote(a.entry_id, ad.borrar, linea, js)
    elif a.cmd == "marcar":
        if a.ensayo:
            return _ensayo(ad, a.entry_id, "le pondría la bandera", js)
        _en_lote(a.entry_id, ad.marcar, lambda r: print(
            f">> {'con bandera' if r['flagueado'] else 'SIGUE SIN BANDERA (revisar)'}: {r['asunto']}"), js)
    elif a.cmd == "abrir":
        r = ad.abrir(a.entry_id)
        return _json({"estado": r}) if js else print(r)
    elif a.cmd == "nuevo":
        r = _hacer_nuevo(ad, a, casa["nuevo"])
        return _json({"estado": r}) if js else print(r)
    elif a.cmd == "importar":
        r = ad.importar(a.origen, cuenta=a.cuenta, raiz=a.raiz, aplicar=a.aplicar,
                        progreso=lambda n: print(f"   ... {n} mails", file=sys.stderr))
        if js:
            _json(r)
        else:
            _print_importar(r)
        if not r["ok"]:
            sys.exit(1)
    elif a.cmd == "capacidades":
        caps = dict(ad.capacidades)
        caps.setdefault("importar", SIN_IMPORTAR)
        if js:
            return _json({"cliente": ad.nombre, "capacidades": caps})
        print(f"cliente: {ad.nombre}")
        for k, v in caps.items():
            print(f"  {k:20} {'sí' if v is True else v}")


def _utf8():
    try:
        sys.stdout.reconfigure(encoding="utf-8")   # evita el '?' del codepage de consola
    except Exception:
        pass


def main(argv=None, cliente=None, programa="mail"):
    """`python -m mail` y las fachadas de compatibilidad. `cliente` None = el de la configuración."""
    _utf8()
    if cliente is None:              # las políticas de la configuración suman opciones: antes de armar el parser
        from .config import leer
        conf = leer()
        cliente = conf.get("cliente") or "outlook"
        if conf.get("politicas") and politicas.registrada() is None:
            politicas.cargar_archivo(conf["politicas"])
    ap, casa = _parser(programa)
    a = ap.parse_args(argv)
    from . import abrir
    try:
        ad = abrir(cliente)
        if a.salida_json:              # la salida estándar lleva solo el JSON; los avisos del comando, a stderr
            import contextlib
            _SALIDA.append(sys.stdout)
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    _correr(ad, a, casa)
            finally:
                _SALIDA.pop()
        else:
            _correr(ad, a, casa)
    except NoSoportado as e:
        print(f"mail: {e}", file=sys.stderr)
        sys.exit(3)
    except ClienteAusente as e:
        print(f"mail: {e}", file=sys.stderr)
        sys.exit(4)


def main_nuevo(argv=None, programa="outlook_mail", cliente="outlook"):
    """La línea de comandos de `outlook_mail.py`: un mail nuevo y las verificaciones del logo de la firma."""
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="Mandar un mail por Outlook con tu firma nativa.")
    ap.add_argument("--autotest-firma", action="store_true",
                    help="self-test de la firma contra TU PROPIA casilla (nuevo/responder/reenviar): "
                         "verifica en el mail RECIBIDO que el logo viajo entero. No manda a nadie mas.")
    ap.add_argument("--auditar-logo", nargs="?", const=150, type=int, metavar="N",
                    help="LEE los ultimos N enviados (default 150) y reporta cuantos salieron con "
                         "el logo de la firma roto (file:// local), con el adjunto del logo visible "
                         "o huerfano o sano. No manda nada.")
    ap.add_argument("--verificar-logo", metavar="ASUNTO",
                    help="busca en TODO tu store el mail RECIBIDO mas nuevo cuyo asunto contiene "
                         "ASUNTO (p.ej. uno que te mandaste a vos mismo desde la ventana) y verifica "
                         "que el logo llego entero y sin adjunto visible/huerfano. No manda nada.")
    from . import abrir
    if "--autotest-firma" in argv or "--verificar-logo" in argv or "--auditar-logo" in argv:
        red = abrir(cliente).propio("verificaciones de la firma")
        if "--autotest-firma" in argv:
            ok, detalle = red.autotest_firma()
            sys.exit(0 if ok else 1)
        if "--verificar-logo" in argv:
            i = argv.index("--verificar-logo")
            if len(argv) <= i + 1:
                ap.error("--verificar-logo necesita un trozo del asunto")
            sys.exit(0 if red.verificar_logo(argv[i + 1]) else 1)
        i = argv.index("--auditar-logo")
        n = int(argv[i + 1]) if len(argv) > i + 1 and argv[i + 1].isdigit() else 150
        _, defectos = red.auditar_logo(n)
        sys.exit(1 if defectos else 0)
    casa = _args_nuevo(ap, programa)
    a = ap.parse_args(argv)
    print(_hacer_nuevo(abrir(cliente), a, casa))
