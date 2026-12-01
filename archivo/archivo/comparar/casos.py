"""Los datos inventados de cada caso, sobre la API de `mundo.py` (diseño §4.3).

Cada armador recibe un `Mundo` y deja ahí lo que necesita un escenario (padrón, clasificación, lotes, store, dobles).
`MUNDOS` los registra por nombre: un escenario dice `"mundo": "ingesta"` o una lista de nombres, que se arman en
ese orden sobre el mismo mundo. Todo se arma desde código, con dominios `.test` y nombres inventados; nada de esto
nombra a una instalación ni lleva un dato real. Lo que hay que calcular con el código del lado que corre (el `hash`
del padrón, la huella del asunto de una marca) va con `preparar`: corre en el hijo, con la herramienta que se está
probando.

Convenciones del mundo (rutas relativas a `<ws>/mundo`):

    padron_correo.json  clasificacion.json  marcas_outlook.json  censo_outlook.json
    lotes/L1.tar        lotes/L2.tar        (PST)
    base/               (la ingesta viva: lotes/ar/*.tar, meta/AAAAMMDD.jsonl, padron_correo.json, ingesta/)
    store/              (con `store/store/{colectivo,reservado}`, `_indice`, `_vistas`, `_cuarentena`, `_log`)
    trabajo/            salida local de cada corrida
"""
import datetime
import email.utils

DOM = "ejemplo.test"
EXTERNO = "cliente.test"
SENSIBLE = "contable.test"
CASILLA = "ana@ejemplo.test"
CASILLA_VIVA = "archivo@ejemplo.test"
LOTE = "L1"
HASH_PADRON = ("comun.modelo", "hash_padron")
FIRMA_MALWARE = "FIRMA-DE-PRUEBA-DEL-DOBLE"
DIA_VIVO = "20260115"


# ------------------------------------------------------------------------------------------------------ padrón
def persona(sam, jefe=None, nombre=None, socio=False, mm=False, activo=True, casillas=None, cuenta_ad=None,
            odoo_ids=(1,)):
    p = {"sam": sam, "nombre": nombre or sam.title(), "casillas": casillas or [f"{sam.lower()}@{DOM}"],
         "jefe": jefe, "activo": activo, "socio": socio, "mm": mm, "odoo_ids": list(odoo_ids)}
    if cuenta_ad is not None:
        p["cuenta_ad"] = cuenta_ad
    return p


def personas_base():
    """Siete personas con cadena de jefes (una de dirección, dos mandos medios, cuatro operativos) y tres más: una
    sin cuenta en el directorio, una inactiva y un ex empleado."""
    return [
        persona("ANA", None, "Ana Ejemplo", socio=True, casillas=[CASILLA]),
        persona("BEA", "ANA", "Beatriz Prueba", mm=True),
        persona("CAR", "ANA", "Carlos Demo", mm=True),
        persona("DAN", "BEA"), persona("EVA", "BEA"), persona("FER", "CAR"), persona("GIO", "FER"),
        persona("HUG", "CAR", cuenta_ad=False),
        persona("INA", "BEA", activo=False),
        persona("JUL", None, activo=False, casillas=[f"jul@{DOM}", f"julio.antiguo@{DOM}"]),
    ]


DOBLES = {"BEA": "tst-bea", "CAR": "tst-car", "DAN": "tst-dan"}


def padron(m, rel="padron_correo.json", personas=None, **kw):
    """El padrón común, con el `hash` calculado por la función del lado que corre."""
    kw.setdefault("listas", [{"id": "DL-TODOS", "casilla": f"todos@{DOM}", "miembros": ["ANA", "BEA", "CAR"]},
                             {"id": "DL-SINMIEMBROS", "casilla": f"sinmiembros@{DOM}", "miembros": None}])
    kw.setdefault("externas", [f"agente@{DOM}"])
    kw.setdefault("sistema", [f"avisos@{DOM}"])
    kw.setdefault("dobles", dict(DOBLES))
    kw.setdefault("hash_con", HASH_PADRON)
    return m.padron(rel, personas if personas is not None else personas_base(), **kw)


def clasificacion(m, rel="clasificacion.json"):
    return m.json(rel, {
        "carpetas": {"no_deseado": ["Correo no deseado"], "eliminados": ["Elementos eliminados"],
                     "borrador": ["Borradores", "Bandeja de salida"], "enviados": ["Elementos enviados"]},
        "spam": {"spamassassin_umbral": 5.0, "rspamd_umbral": 15.0},
        "boletin": {"precedence": ["bulk", "list"]}, "dominios_sensibles": [SENSIBLE]})


def padrones_rotos(m):
    """Un padrón por cada rechazo de `modelo._indexar` (SAM duplicado, lista duplicada, casilla compartida, externa
    que es identidad, sistema que es identidad)."""
    base = personas_base()[:3]
    casos = {
        "sam_duplicado": dict(personas=base + [persona("ANA")]),
        "lista_duplicada": dict(personas=base, listas=[{"id": "DL-A", "casilla": f"a@{DOM}", "miembros": None},
                                                       {"id": "DL-A", "casilla": f"b@{DOM}", "miembros": None}]),
        "casilla_compartida": dict(personas=base + [persona("ZED", casillas=[CASILLA])]),
        "externa_propia": dict(personas=base, externas=[CASILLA]),
        "sistema_propia": dict(personas=base, sistema=[CASILLA]),
    }
    for nombre, kw in casos.items():
        padron(m, f"rotos/{nombre}.json", **kw)


# ----------------------------------------------------------------------------------------------------- mensajes
def _fecha(dia, hora=9):
    return email.utils.format_datetime(datetime.datetime(2026, 1, dia, hora, 0, 0, tzinfo=datetime.timezone(
        datetime.timedelta(hours=-3))))


def eml_lf(de, para, asunto, mid, cuerpo=b"", partes=b"", dia=5, extra=b""):
    """Un `.eml` con fines de línea LF, como los deja el parser de PST (las marcas del parser exigen `\\n`)."""
    cab = (f"From: {de}\nTo: {para}\nSubject: {asunto}\nMessage-ID: <{mid}>\nDate: {_fecha(dia)}\n"
           "MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary=\"=_lf\"\n").encode("utf-8") + extra + b"\n"
    return cab + (b"--=_lf\nContent-Type: text/plain; charset=\"utf-8\"\n\n" + cuerpo + b"\n" if cuerpo else b"") \
        + partes + b"--=_lf--\n"


def mensajes_pst(m):
    """`[(carpeta, bytes)]`: cada uno cubre una regla de clasificación, una fila de la tabla del modelo de acceso o
    una forma del contenido (adjunto `message/rfc822`, convocatoria, cuerpo solo RTF, malware, fecha inválida)."""
    dup = m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "Reunion de equipo", fecha=_fecha(5))
    sin_id = m.mensaje(f"ana@{DOM}", f"agente@{EXTERNO}", "Propuesta comercial", fecha=_fecha(6, 10),
                       message_id=None)
    reenviado = m.mensaje(f"gio@{DOM}", f"fer@{DOM}", "Mensaje reenviado", fecha=_fecha(3))
    solo_rtf = eml_lf(f"eva@{DOM}", f"dan@{DOM}", "Cuerpo solo en formato RTF", "rtf1@ejemplo.test",
                      partes=b"--=_lf\nContent-Type: text/html; charset=\"utf-8\"\nX-Correo-Archivo-Cuerpo: rtf-html\n\n"
                             b"<p>texto recuperado</p>\n")
    return [
        ("Bandeja de entrada", dup),
        ("Bandeja de entrada/Archivo", dup),                                  # el mismo Message-ID en dos carpetas
        ("Elementos enviados", sin_id),                                       # sin Message-ID: clave de respaldo
        ("Bandeja de entrada", m.mensaje("spam@spam.test", CASILLA, "Gane dinero ya", fecha=_fecha(7),
                                         cabeceras={"X-Spam-Status": "Yes, score=8.5 required=5.0"})),
        ("Bandeja de entrada", m.mensaje(f"boletin@{EXTERNO}", CASILLA, "Novedades de la semana", fecha=_fecha(8),
                                         cabeceras={"List-Unsubscribe": "<mailto:baja@cliente.test>"})),
        ("Elementos eliminados", m.mensaje(f"dan@{DOM}", CASILLA, "Mensaje que se borro", fecha=_fecha(4))),
        ("Correo no deseado", m.mensaje("viejo@basura.test", CASILLA, "Oferta especial", fecha=_fecha(3))),
        ("Bandeja de entrada", m.mensaje(f"bea@{DOM}", f"agente@{EXTERNO}", "Seguimiento", fecha=_fecha(9))),
        ("Bandeja de entrada", m.mensaje(f"ana@{DOM}", f"sinmiembros@{DOM}", "Aviso a la lista", fecha=_fecha(10))),
        ("Bandeja de entrada", m.mensaje(f"nuevo@{DOM}", CASILLA, "Persona sin alta", fecha=_fecha(11))),
        ("Bandeja de entrada", m.mensaje(f"bea@{DOM}", f"asesor@{SENSIBLE}", "Consulta contable", fecha=_fecha(12))),
        ("Bandeja de entrada", m.mensaje(f"ana@{DOM}", f"dan@{DOM}", "Pedido", fecha=_fecha(13))),
        ("Bandeja de entrada", m.mensaje(f"bea@{DOM}", f"ana@{DOM}", "Informe interno", fecha=_fecha(14))),
        ("Bandeja de entrada", m.mensaje(f"eva@{DOM}", f"dan@{DOM}", "Con mensaje adjunto", fecha=_fecha(15),
                                         adjuntos=[("reenviado.eml", "message/rfc822", reenviado),
                                                   ("plano.pdf", "application/pdf", b"%PDF-1.4 prueba")])),
        ("Bandeja de entrada", m.mensaje(f"fer@{DOM}", f"gio@{DOM}", "Convocatoria", fecha=_fecha(16),
                                         partes_extra=[("text/calendar", b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n",
                                                        {})])),
        ("Bandeja de entrada", solo_rtf),
        ("Bandeja de entrada", m.mensaje(f"fer@{DOM}", f"gio@{DOM}", "Adjunto con virus", fecha=_fecha(17),
                                         cuerpo=f"x {FIRMA_MALWARE} x")),
        ("Bandeja de entrada", m.mensaje(f"gio@{DOM}", f"fer@{DOM}, destino-roto", "Fecha y destinatarios raros",
                                         fecha="Thu, 15 Jan 2026 09:00:00 -05", cc="otro@@roto")),
        ("Bandeja de entrada", m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "=?utf-8?q?Caf=C3=A9_con_leche?=",
                                         fecha=_fecha(18))),
    ]


def conteo_por_carpeta(mensajes):
    c = {}
    for carpeta, _ in mensajes:
        c[carpeta] = c.get(carpeta, 0) + 1
    return c


PREPARAR_MARCAS = '''
import json, os, sys
sys.path.insert(0, modulos)
import ingerir
asunto_sha1 = ingerir.asunto_sha1
marca = {"carpeta": "Elementos enviados", "message_id": None, "sensitivity": 2, "cco": ["fer@ejemplo.test"],
         "de": "ana@ejemplo.test", "para": ["agente@cliente.test"], "fecha_utc": "2026-01-06T13:00:00Z",
         "asunto_sha1": asunto_sha1("Propuesta comercial"), "n_adjuntos": 0}
os.makedirs(os.path.dirname(os.path.join(mundo, %(rel)r)) or mundo, exist_ok=True)
with open(os.path.join(mundo, %(rel)r), "w", encoding="utf-8") as fh:
    json.dump([marca], fh, ensure_ascii=False, indent=1)
'''


def marcas(m, rel="marcas_outlook.json"):
    """La marca de Outlook del mensaje sin Message-ID (`Propuesta comercial`): Cco interno y sensibilidad. La huella del
    asunto sale de la función del lado que corre."""
    m.preparar(PREPARAR_MARCAS % {"rel": rel})


def censo(m, mensajes, rel="censo_outlook.json", archivo="prueba.pst"):
    carpetas = [{"ruta": c, "n": n, "tipo": "correo", "clases": {"nota": n, "reporte": 0, "reunion": 0, "otro": 0}}
                for c, n in sorted(conteo_por_carpeta(mensajes).items())]
    return m.json(rel, [{"store": "prueba", "smtp": CASILLA, "archivo": archivo, "bytes": 1, "carpetas": carpetas}])


# ----------------------------------------------------------------------------------------------------- armadores
def ingesta(m):
    """El mundo de `ingerir`: padrón, clasificación, marcas, censo, un lote de PST de 19 mensajes y un store vacío."""
    padron(m)
    clasificacion(m)
    mensajes = mensajes_pst(m)
    m.lote_pst("lotes/L1.tar", mensajes, lote=LOTE)
    marcas(m)
    censo(m, mensajes)
    m.store("store")
    m.clamd()
    m.carpeta("trabajo")


def lote_segundo(m):
    """Un segundo lote (`L2`) que repite dos mensajes del primero y suma uno nuevo: da duplicados contra el registro."""
    dup = m.mensaje(f"dan@{DOM}", f"eva@{DOM}", "Reunion de equipo", fecha=_fecha(5))
    nuevo = m.mensaje(f"gio@{DOM}", f"dan@{DOM}", "Mensaje del segundo lote", fecha=_fecha(19))
    m.lote_pst("lotes/L2.tar", [("Bandeja de entrada", dup), ("Bandeja de entrada", nuevo)], lote="L2")


def padron_solo(m):
    padron(m)
    clasificacion(m)
    m.carpeta("trabajo")


# ---------------------------------------------------------------------------------- la ingesta viva (captura)
def mensajes_viva(m):
    """C1 entrante · C2 saliente con Cco interno (solo en el sobre) · C3 spam (solo Rspamd lo sabe) · C4 sin metadatos
    todavía · C5 sin Message-ID."""
    return [
        m.mensaje(f"agente@{EXTERNO}", f"dan@{DOM}", "Pedido", fecha=_fecha(14), message_id="<c1@cliente.test>"),
        m.mensaje(f"ana@{DOM}", f"agente@{EXTERNO}", "Propuesta", fecha=_fecha(14, 10), message_id="<c2@ejemplo.test>"),
        m.mensaje("ofertas@spam.test", f"bea@{DOM}", "Gane", fecha=_fecha(14, 11), message_id="<c3@spam.test>"),
        m.mensaje(f"otro@{EXTERNO}", f"dan@{DOM}", "Consulta", fecha=_fecha(14, 12), message_id="<c4@cliente.test>"),
        m.mensaje(f"gio@{DOM}", f"agente@{EXTERNO}", "Sin identificador", fecha=_fecha(14, 13), message_id=None),
    ]


def meta_viva(sin=("c4@cliente.test",)):
    t = 1768400000
    regs = [
        {"t": "rspamd", "unix_time": t, "message_id": "c1@cliente.test", "action": "no action", "score": 1.2},
        {"t": "postfix", "qid": "A1", "message_id": "c1@cliente.test", "bcc": False, "completo": True,
         "entregas": [{"to": f"dan@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
        {"t": "rspamd", "unix_time": t, "message_id": "c2@ejemplo.test", "action": "no action", "score": 0.1},
        {"t": "postfix", "qid": "A2", "message_id": "c2@ejemplo.test", "bcc": False, "completo": True,
         "entregas": [{"to": f"agente@{EXTERNO}", "orig_to": None, "status": "sent",
                       "ses_id": "0100019a-aaaa-bbbb-cccc-000000000001-000000"},
                      {"to": f"fer@{DOM}", "orig_to": None, "status": "sent", "ses_id": None},
                      {"to": CASILLA_VIVA, "orig_to": None, "status": "sent", "ses_id": None}]},
        {"t": "postfix", "qid": "B2", "message_id": "c2@ejemplo.test", "bcc": True, "completo": True,
         "entregas": [{"to": f"eva@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
        {"t": "rspamd", "unix_time": t, "message_id": "c3@spam.test", "action": "add header", "score": 15.4},
        {"t": "postfix", "qid": "A3", "message_id": "c3@spam.test", "bcc": False, "completo": True,
         "entregas": [{"to": f"bea@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
        {"t": "rspamd", "unix_time": t, "message_id": "c4@cliente.test", "action": "no action", "score": 0.5},
        {"t": "postfix", "qid": "A4", "message_id": "c4@cliente.test", "bcc": False, "completo": True,
         "entregas": [{"to": f"dan@{DOM}", "orig_to": None, "status": "sent", "ses_id": None}]},
    ]
    return [r for r in regs if r["message_id"] not in set(sin)]



def mensajes_dsn():
    """Un aviso de rebote (DSN) y una respuesta automática del receptor, con fines de línea LF."""
    rebote = (f"From: MAILER-DAEMON@{DOM}\nTo: {CASILLA}\nSubject: Undelivered Mail Returned to Sender\n"
              f"Date: {_fecha(14, 14)}\nMessage-ID: <dsn1@{DOM}>\nMIME-Version: 1.0\n"
              "Content-Type: multipart/report; report-type=delivery-status; boundary=\"=_dsn\"\n\n"
              "--=_dsn\nContent-Type: text/plain\n\nNo se pudo entregar.\n"
              "--=_dsn\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; mx.ejemplo.test\n\n"
              "Final-Recipient: rfc822; nadie@cliente.test\nAction: failed\nStatus: 5.1.1\n"
              "Diagnostic-Code: smtp; 550 5.1.1 usuario desconocido\n"
              "--=_dsn\nContent-Type: text/rfc822-headers\n\nMessage-ID: <c2@ejemplo.test>\nFrom: ana@ejemplo.test\n"
              "--=_dsn--\n").encode("utf-8")
    auto = (f"From: MAILER-DAEMON@{DOM}\nTo: {CASILLA}\nSubject: Re: Propuesta\nDate: {_fecha(14, 15)}\n"
            f"Message-ID: <dsn2@{DOM}>\nContent-Type: text/plain\n\nEstoy fuera de la oficina.\n").encode("utf-8")
    return [rebote, auto]


def grupos_smb(m, extras=()):
    """El directorio de juguete: un SID para cada grupo `FS-Correo-<SAM>` del padrón y el del piloto."""
    sids = {}
    for i, p in enumerate(personas_base(), 1):
        sids["FS-Correo-" + p["sam"]] = [f"S-1-5-21-1-2-3-{1100 + i}", "Domain Group"]
    sids["FS-Correo-Piloto-MM"] = ["S-1-5-21-1-2-3-1200", "Domain Group"]
    for i, lista in enumerate(("DL-TODOS", "DL-SINMIEMBROS"), 1):
        sids["FS-Correo-" + lista] = [f"S-1-5-21-1-2-3-{1300 + i}", "Domain Group"]
    for i, doble in enumerate(sorted(DOBLES.values()), 1):
        sids[doble] = [f"S-1-5-21-1-2-3-{1400 + i}", "User"]
    for n in extras:
        sids.pop(n, None)
    return m.smb(sids=sids)


def viva(m, grupos=True):
    """El mundo de la ingesta viva en una base aislada: un lote de captura en `base/lotes/ar`, sus metadatos, el padrón
    congelado, el store vacío y el directorio de juguete."""
    base = "base"
    padron(m, f"{base}/padron_correo.json")
    clasificacion(m)
    msgs = mensajes_viva(m)
    m.lote_captura(f"{base}/lotes/ar/C1.tar", CASILLA_VIVA, msgs, lote="C1", generado="2026-01-14T12:00:00+00:00")
    m.metadatos(f"{base}", DIA_VIVO, meta_viva())
    m.store("store")
    m.clamd()
    m.carpeta("run")
    grupos_smb(m) if grupos else m.smb(sids={})
    m.imap(cuentas={CASILLA_VIVA: {"clave": "clave-imap-de-prueba", "carpetas": {
        "INBOX": {"uidvalidity": 7, "mensajes": msgs + mensajes_dsn()}, "Enviados": {"uidvalidity": 8, "mensajes": []}}}})


def backfill(m):
    """El mundo del backfill de un PST en una base aislada: el de `ingerir` más el directorio de juguete."""
    ingesta(m)
    m.carpeta("run")
    grupos_smb(m)


ENV_VIVA = {"SVC_CORREO_ARCHIVO_USER": "DOMINIO\\svc-prueba", "SVC_CORREO_ARCHIVO_PASS": "clave-de-prueba",
            "MAIL_ARCHIVO_EJEMPLO_USER": CASILLA_VIVA, "MAIL_ARCHIVO_EJEMPLO_PASS": "clave-imap-de-prueba"}


def lock_ajeno(m, fresco=True):
    """Un lock del store de otro dueño: fresco (11:30) o viejo (más de 6 h)."""
    ref = "2026-01-15T11:30:00+00:00" if fresco else "2026-01-14T00:00:00+00:00"
    m.json("store/_log/ingesta.lock", {"dueno": "otro.test:alguien", "host": "otro.test", "pid": 99,
                                       "proceso": "backfill", "tomado": ref, "refrescado": ref})



# ---------------------------------------------------------------------------------------------- un .pst y su lote
PST_BYTES = (b"contenido de prueba de un archivo de correo\n" * 40)
LOTE_PST = "20260115 correo ana de ABC"
PC = "PC01"


def pst(m):
    """Un `.pst` de juguete (texto: no hace falta que sea uno de verdad), la base del share, el censo de Outlook y el
    doble de `tasklist` (sin Outlook abierto). El manifiesto de la foto de otra PC queda junto al `.pst`."""
    import hashlib
    m.bytes("pst/ana.pst", PST_BYTES)
    m.carpeta("share")
    m.carpeta("foto_local")
    m.programa("tasklist", {"rc": 0, "salida": "INFO: no hay tareas en ejecucion.\n"})
    m.json("censo/censo.json", [{"store": "prueba", "smtp": CASILLA, "archivo": m.final("pst/ana.pst"),
                                 "bytes": len(PST_BYTES), "carpetas": [{"ruta": "Bandeja de entrada", "n": 3}]}])
    m.json("pst/manifest_foto.json", {
        "pc": PC, "corte_utc": "2026-01-15T11:00:00Z", "sello": "20260115_110000",
        "pst": [{"archivo": "ana.pst", "origen": "C:\\Users\\prueba\\ana.pst",
                 "sha256": hashlib.sha256(PST_BYTES).hexdigest(), "bytes": len(PST_BYTES)}]})


def fotos(m):
    """`soporte_pc._correr` y `soporte_pc._pc_ok` pasan a ser el doble del transporte a un equipo (`equipo`)."""
    m.gancho("soporte_pc", "_correr", doble="equipo.correr")
    m.gancho("soporte_pc", "_pc_ok", doble="equipo.pc_ok")


def outlook_abierto(m):
    m.programa("tasklist", {"rc": 0, "salida": "OUTLOOK.EXE                   4242 Console   1    120.000 KB\n"})


# ------------------------------------------------------------------------------------- pasos de una cadena
ARGV_INGERIR = ["--tar", "{mundo}/lotes/L1.tar", "--padron", "{mundo}/padron_correo.json", "--casilla", CASILLA,
                "--lote", LOTE, "--clasificacion", "{mundo}/clasificacion.json", "--trabajo", "{mundo}/trabajo",
                "--marcas", "{mundo}/marcas_outlook.json", "--censo", "{mundo}/censo_outlook.json"]


def paso_ingerir(aplicar=True, extra=()):
    """`ingerir.py` sobre el lote L1 (con `--aplicar` al store del mundo)."""
    return {"clase": "modulo", "script": "ingerir",
            "argv": ARGV_INGERIR + (["--store", "{mundo}/store", "--aplicar", "--permitir-store-local"]
                                    if aplicar else []) + list(extra)}


def paso_vistas(incremental=False, extra=(), salida="vistas_local"):
    """`vistas.py` sobre lo que dejó `ingerir`, publicando en el store del mundo (sombra)."""
    return {"clase": "modulo", "script": "vistas",
            "argv": ["--filas", "{mundo}/trabajo/indice_filas.jsonl", "--buckets", "{mundo}/trabajo/buckets.json",
                     "--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/" + salida, "--sombra",
                     "--publicar", "{mundo}/store", "--permitir-no-unc"] + (["--incremental"] if incremental else [])
            + list(extra)}


def cadena_store(*pasos):
    """Un store ya ingerido y publicado (ingerir --aplicar, vistas --publicar) y después los `pasos`."""
    return [paso_ingerir(), paso_vistas()] + list(pasos)


MUNDOS = {
    "ingesta": ingesta,
    "lote_segundo": lote_segundo,
    "padron_solo": padron_solo,
    "padrones_rotos": padrones_rotos,
    "grupos_smb": grupos_smb,
    "pst": pst,
    "fotos": fotos,
    "outlook_abierto": outlook_abierto,
    "viva": viva,
    "viva_sin_grupos": lambda m: viva(m, grupos=False),
    "viva_sin_uidplus": lambda m: (viva(m), m.doble("imap", {"uidplus": False})),
    "backfill": backfill,
    "lock_fresco_ajeno": lambda m: lock_ajeno(m, True),
    "lock_viejo_ajeno": lambda m: lock_ajeno(m, False),
}
