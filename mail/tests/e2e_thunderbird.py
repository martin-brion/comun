"""Prueba de punta a punta del adaptador de Thunderbird contra un Thunderbird real (README, «Cómo se comprueba
Thunderbird»).

Arma un perfil aparte con una cuenta POP inventada (que nunca se conecta: Thunderbird arranca sin conexión) y las
Carpetas locales, le instala el complemento, registra el puente apuntando a una carpeta de trabajo, arranca
`thunderbird.exe -no-remote -profile <perfil>`, siembra mails `.eml` inventados y corre los comandos de la CLI
(`python -m mail --json …`) contra ese Thunderbird. Al final cierra ese Thunderbird por su PID y deja el registro como
estaba. El perfil de la persona no se toca: ni se lee ni se le instala nada.

    cd mail
    python -B tests/e2e_thunderbird.py --base <carpeta vacía de trabajo>      # todo
    python -B tests/e2e_thunderbird.py --base <carpeta> --mantener            # deja Thunderbird abierto

No es una prueba de `unittest` (no la levanta `discover`): necesita Thunderbird instalado y abre ventanas.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import time
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from datetime import datetime, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ_MAIL = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ_MAIL)

from mail.thunderbird import instalar as inst      # noqa: E402
from mail.thunderbird import puente                # noqa: E402
from mail.thunderbird.adaptador import nombre_en_cliente  # noqa: E402

THUNDERBIRD = os.environ.get("MAIL_E2E_THUNDERBIRD", r"C:\Program Files\Mozilla Thunderbird\thunderbird.exe")
PERSONA = "persona@ejemplo.test"

PREFS = {
    "mail.shell.checkDefaultClient": False,
    "mail.provider.suppress_dialog_on_startup": True,
    "mailnews.start_page.enabled": False,
    "mail.rights.version": 1,
    "mail.winsearch.firstRunDone": True,
    "mail.inappnotifications.enabled": False,
    "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False,
    "app.update.auto": False,
    "extensions.autoDisableScopes": 0,
    "extensions.enabledScopes": 15,
    "extensions.startupScanScopes": 15,
    "xpinstall.signatures.required": False,
    "offline.startup_state": 3,                  # siempre sin conexión: la cuenta inventada nunca sale a la red
    "browser.dom.window.dump.enabled": True,
    "devtools.console.stdout.chrome": True,
    # Carpetas locales
    "mail.server.server1.type": "none",
    "mail.server.server1.hostname": "Local Folders",
    "mail.server.server1.userName": "nobody",
    "mail.server.server1.name": "Carpetas locales",
    "mail.server.server1.directory-rel": "[ProfD]Mail/Local Folders",
    "mail.account.account1.server": "server1",
    # cuenta POP inventada
    "mail.server.server2.type": "pop3",
    "mail.server.server2.hostname": "pop.ejemplo.test",
    "mail.server.server2.userName": "persona",
    "mail.server.server2.name": PERSONA,
    "mail.server.server2.port": 110,
    "mail.server.server2.login_at_startup": False,
    "mail.server.server2.check_new_mail": False,
    "mail.server.server2.download_on_biff": False,
    "mail.server.server2.directory-rel": "[ProfD]Mail/pop.ejemplo.test",
    "mail.identity.id1.useremail": PERSONA,
    "mail.identity.id1.fullName": "Persona Prueba",
    "mail.identity.id1.htmlSigText": "<b>Persona Prueba</b><br>Area de pruebas",
    "mail.identity.id1.htmlSigFormat": True,
    "mail.identity.id1.compose_html": True,
    "mail.identity.id1.valid": True,
    # Reply-To de la identidad: el sistema de gestión inventado de las políticas del ejemplo (lo saca --fuera-del-sistema)
    "mail.identity.id1.reply_to": "catchall@ejemplo.test",
    "mail.identity.id1.smtpServer": "smtp1",
    "mail.smtpserver.smtp1.hostname": "smtp.ejemplo.test",
    "mail.smtpserver.smtp1.port": 587,
    "mail.smtpserver.smtp1.username": "persona",
    "mail.smtpservers": "smtp1",
    "mail.smtp.defaultserver": "smtp1",
    "mail.account.account2.server": "server2",
    "mail.account.account2.identities": "id1",
    "mail.accountmanager.accounts": "account2,account1",
    "mail.accountmanager.defaultaccount": "account2",
    "mail.accountmanager.localfoldersserver": "server1",
}


def _pref(clave, valor):
    return f"user_pref({json.dumps(clave)}, {json.dumps(valor)});\n"


def preparar(base):
    """Perfil, instalación del puente (en `base/instalacion`) y el complemento en el perfil."""
    perfil = os.path.join(base, "perfil")
    os.makedirs(os.path.join(perfil, "extensions"), exist_ok=True)
    with open(os.path.join(perfil, "user.js"), "w", encoding="utf-8") as fh:
        fh.writelines(_pref(k, v) for k, v in PREFS.items())
    r = inst.instalar(os.path.join(base, "instalacion"))
    with open(r["xpi"], "rb") as fh:
        datos = fh.read()
    with open(os.path.join(perfil, "extensions", puente.ID_COMPLEMENTO + ".xpi"), "wb") as fh:
        fh.write(datos)
    estado = {"perfil": perfil, "instalacion": r["carpeta"], "registro_anterior": r["anterior"]}
    _guardar(base, estado)
    return estado


def _guardar(base, estado):
    with open(os.path.join(base, "e2e.json"), "w", encoding="utf-8") as fh:
        json.dump(estado, fh, indent=1)


def _cargar(base):
    with open(os.path.join(base, "e2e.json"), encoding="utf-8") as fh:
        return json.load(fh)


def arrancar(base):
    estado = _cargar(base)
    log = open(os.path.join(base, "thunderbird.log"), "ab")
    p = subprocess.Popen([THUNDERBIRD, "-no-remote", "-profile", estado["perfil"]], stdout=log, stderr=log)
    estado["pid"] = p.pid
    _guardar(base, estado)
    return p.pid


def esperar_puente(base, segundos=120):
    estado = _cargar(base)
    t0 = time.time()
    ultimo = None
    while time.time() - t0 < segundos:
        try:
            c = puente.Cliente(estado["instalacion"], espera=15)
            r = c.llamar("ping", espera=15)
            c.cerrar()
            return r
        except Exception as e:
            ultimo = e
            time.sleep(1)
    raise RuntimeError(f"el puente no contestó en {segundos} s: {ultimo}")


def _pids_del_perfil(perfil):
    """Los procesos de Thunderbird de ESTE perfil, por su línea de comandos (nunca por nombre)."""
    ps = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
          "Get-CimInstance Win32_Process -Filter \"Name='thunderbird.exe'\" | "
          "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout.strip()
    if not out:
        return []
    filas = json.loads(out)
    filas = filas if isinstance(filas, list) else [filas]
    clave = os.path.normcase(perfil)
    return [f["ProcessId"] for f in filas if clave in os.path.normcase(f.get("CommandLine") or "")]


def cerrar(base, desinstalar=True):
    estado = _cargar(base)
    pids = set(_pids_del_perfil(estado["perfil"]))
    if estado.get("pid"):
        pids.add(estado["pid"])
    for pid in sorted(pids):
        subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True)
    time.sleep(5)
    for pid in sorted(set(_pids_del_perfil(estado["perfil"]))):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    if desinstalar:
        inst.desinstalar(estado["instalacion"])
        if estado.get("registro_anterior"):
            inst.RegistroWindows().escribir(inst.CLAVE, estado["registro_anterior"])


# ------------------------------------------------------------------------------------------------- mails
def _eml(asunto, de, cuerpo_texto, html=None, adjunto=None, dias=0, message_id=None):
    m = EmailMessage()
    m["From"] = de
    m["To"] = f"Persona Prueba <{PERSONA}>"
    m["Cc"] = "Bruno Ensayo <bruno@ejemplo.test>"
    m["Subject"] = asunto
    m["Date"] = format_datetime((datetime.now() - timedelta(days=dias)).astimezone())
    m["Message-ID"] = message_id or make_msgid(domain="ejemplo.test")
    m.set_content(cuerpo_texto)
    if html:
        m.add_alternative(html, subtype="html")
    if adjunto:
        nombre, datos = adjunto
        m.add_attachment(datos, maintype="application", subtype="octet-stream", filename=nombre)
    return m.as_bytes()


MAILS = [
    ("Pedido de cotización 001", "Ana Prueba <ana@ejemplo.test>", "Hola, ¿nos pasan precio por 10 unidades?\n",
     None, None, 3),
    ("Lista de precios", "Carla Inventada <carla@ejemplo.test>", "Va la lista en la tabla.\n",
     "<p>Va la lista:</p><table><tr><th>Item</th><th>Precio</th></tr><tr><td>Tornillo</td><td>10</td></tr>"
     "<tr><td>Tuerca</td><td>5</td></tr></table>", ("lista.bin", b"\x00\x01datos inventados"), 2),
    ("Consulta de plazo", "Ana Prueba <ana@ejemplo.test>", "¿Para cuándo estaría?\n", None, None, 1),
]


def sembrar(ad):
    """Los mails inventados a la bandeja de entrada de la cuenta POP. En un perfil nuevo Thunderbird crea las
    carpetas de la cuenta unos segundos después de arrancar: se espera a que aparezca la bandeja de entrada."""
    for _ in range(60):
        try:
            entrada = ad._carpeta("inbox", PERSONA)
            break
        except LookupError:
            time.sleep(1)
    else:
        entrada = ad._carpeta("inbox", PERSONA)
    hechos = []
    for asunto, de, texto, html, adj, dias in MAILS:
        datos = _eml(asunto, de, texto, html, adj, dias)
        hechos.append(ad._llamar("importar", carpeta=entrada["id"], b64=base64.b64encode(datos).decode("ascii"),
                                 propiedades={"read": False}))
    return hechos


# --------------------------------------------------------------------------------------------- escenarios
class Corrida:
    def __init__(self, base):
        self.base = base
        self.estado = _cargar(base)
        self.resultados = []
        conf = os.path.join(base, "mail.toml")
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write('cliente = "thunderbird"\n')
        self.env = dict(os.environ, MAIL_CONFIG=conf, MAIL_THUNDERBIRD_DIR=self.estado["instalacion"],
                        PYTHONPATH=RAIZ_MAIL, PYTHONIOENCODING="utf-8")

    def cli(self, *args, json_=True, esperado=0, env=None):
        cmd = [sys.executable, "-B", "-m", "mail"] + (["--json"] if json_ else []) + list(args)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env or self.env, cwd=RAIZ_MAIL)
        if p.returncode != esperado:
            raise AssertionError(f"{' '.join(args)}: código {p.returncode} (esperaba {esperado})\n{p.stdout}\n"
                                 f"{p.stderr}")
        if json_ and esperado == 0:
            return json.loads(p.stdout)
        return p.stdout + p.stderr

    def paso(self, nombre, fn):
        try:
            detalle = fn()
            self.resultados.append((nombre, True, detalle))
            print(f"[ok]    {nombre}: {detalle}")
        except Exception as e:
            self.resultados.append((nombre, False, str(e)))
            print(f"[FALLA] {nombre}: {e}")


def _crudo(ad, entry_id):
    cab = ad._cab(entry_id)
    return base64.b64decode(ad._llamar("crudo", id=cab["id"])["b64"]).decode("utf-8", "replace")


def escenarios(base):
    from mail.thunderbird import Adaptador
    from mail.thunderbird import borrador as B
    k = Corrida(base)
    ad = Adaptador(k.estado["instalacion"])
    estado = {}

    k.paso("sembrar 3 mails inventados", lambda: len(sembrar(ad)))
    k.paso("capacidades", lambda: k.cli("capacidades")["capacidades"]["envio"])
    k.paso("cuentas", lambda: [c["smtp"] or c["store"] for c in k.cli("cuentas")])
    k.paso("carpetas --carpeta raiz", lambda: [c["ruta"] for c in k.cli("carpetas", "--carpeta", "raiz")])

    def listar():
        filas = k.cli("listar", "--n", "10")
        assert len(filas) == 3, filas
        estado["filas"] = {f["asunto"]: f for f in filas}
        assert filas[0]["asunto"] == "Consulta de plazo", "más nuevo primero"
        assert all(f["no_leido"] for f in filas)
        assert estado["filas"]["Lista de precios"]["adjuntos"] == 1
        return [(f["fecha"], f["de"], f["asunto"], f["entry_id"]) for f in filas]
    k.paso("listar", listar)
    if "filas" not in estado:
        return k
    cotizacion = estado["filas"]["Pedido de cotización 001"]["entry_id"]
    precios = estado["filas"]["Lista de precios"]["entry_id"]
    plazo = estado["filas"]["Consulta de plazo"]["entry_id"]

    def leer():
        d = k.cli("leer", cotizacion)
        assert "10 unidades" in d["cuerpo"], d
        assert d["remitente_email"] == "ana@ejemplo.test" and d["message_id"].startswith("<"), d
        assert d["cc_emails"] == ["bruno@ejemplo.test"], d
        return {x: d[x] for x in ("de", "para", "cc", "message_id")}
    k.paso("leer", leer)
    k.paso("leer en texto", lambda: k.cli("leer", plazo, json_=False).splitlines()[0])
    k.paso("tablas", lambda: k.cli("tablas", precios))
    k.paso("buscar --de ana", lambda: [f["asunto"] for f in k.cli("buscar", "--de", "ana")])
    k.paso("buscar --asunto precios --con-adjuntos",
           lambda: [f["asunto"] for f in k.cli("buscar", "--asunto", "precios", "--con-adjuntos")])
    k.paso("buscar --todas", lambda: [(f["asunto"], f.get("casilla")) for f in k.cli("buscar", "--de", "ana",
                                                                                         "--todas")])
    k.paso("adjuntos", lambda: k.cli("adjuntos", precios, "--dest", os.path.join(base, "adjuntos")))
    k.paso("guardar-mail", lambda: k.cli("guardar-mail", precios, "--dest", os.path.join(base, "guardados")))
    k.paso("gal (libreta vacía)", lambda: k.cli("gal", "ana"))

    def marcas():
        assert k.cli("marcar-leido", plazo)[0]["no_leido"] is False
        assert k.cli("marcar-leido", plazo, "--no-leido")[0]["no_leido"] is True
        assert k.cli("marcar", plazo)[0]["flagueado"] is True
        assert [f["asunto"] for f in k.cli("buscar", "--flagueados")] == ["Consulta de plazo"]
        assert k.cli("desmarcar", plazo)[0]["flagueado"] is False
        return "leído, no leído, bandera, búsqueda por bandera, sin bandera"
    k.paso("marcar-leido / marcar / desmarcar", marcas)
    k.paso("--ensayo no toca", lambda: k.cli("borrar", plazo, "--ensayo", json_=False).strip())

    def carpetas_y_mover():
        r = k.cli("crear-carpeta", "raiz/Proveedores")
        assert r["creada"] is True, r
        assert k.cli("crear-carpeta", "raiz/Proveedores")["creada"] is False
        m = k.cli("mover", precios, "--carpeta", "Proveedores")
        assert m["entry_id"] and m["entry_id"] != precios, m
        estado["precios_movido"] = m["entry_id"]
        d = k.cli("leer", m["entry_id"])
        assert d["asunto"] == "Lista de precios"
        viejo = k.cli("leer", precios, esperado=1, json_=False)
        assert "ya no es de un mail" in viejo, viejo
        rec = k.cli("buscar", "--asunto", "precios", "--carpeta", "raiz", "--recursivo")
        return {"mover": m, "recursivo": [(f["asunto"], f.get("carpeta")) for f in rec]}
    k.paso("crear-carpeta y mover (id nuevo; el viejo se niega)", carpetas_y_mover)

    def borrar():
        r = k.cli("borrar", plazo)[0]
        assert r["entry_id"], r
        otra = k.cli("borrar", r["entry_id"], esperado=1, json_=False)
        assert "ya está en la Papelera" in otra, otra
        ensayo = k.cli("borrar", r["entry_id"], "--ensayo")
        assert ensayo[0]["accion"].startswith("ya está en la Papelera"), ensayo
        return r
    k.paso("borrar (a la Papelera; dos veces se niega)", borrar)

    def nuevo():
        r = k.cli("nuevo", "--to", "bruno@ejemplo.test", "--subject", "Nuevo de prueba",
                  "--body", "Primera línea.\n\nSegunda línea.", "--draft")
        borradores = k.cli("listar", "--carpeta", "borradores")
        b = next(f for f in borradores if f["asunto"] == "Nuevo de prueba")
        estado["nuevo"] = b["entry_id"]
        crudo = _crudo(ad, b["entry_id"])
        assert "Primera l" in crudo and "Persona Prueba" in crudo, "texto y firma"
        return r["estado"]
    k.paso("nuevo --draft (con firma)", nuevo)

    def responder():
        r = k.cli("responder", cotizacion, "--body", "Gracias, va la cotización.", "--draft")
        b = next(f for f in k.cli("listar", "--carpeta", "borradores") if f["asunto"].startswith("Re: Pedido"))
        estado["respuesta"] = b["entry_id"]
        original = k.cli("leer", cotizacion)["message_id"]
        crudo = _crudo(ad, b["entry_id"])
        cab = crudo.split("\r\n\r\n", 1)[0]
        assert original in cab, "el Message-ID del original en las cabeceras"
        msg = B.leer_eml(crudo.encode("utf-8"))
        assert (msg.get("In-Reply-To") or "").strip() == original, msg.get("In-Reply-To")
        assert original in (msg.get("References") or ""), msg.get("References")
        html = B.parte_html(msg).get_content()
        assert html.find("Gracias, va la") < html.find("moz-cite-prefix"), "el texto propio arriba de la cita"
        assert "10 unidades" in html, "la cita"
        return {"estado": r["estado"], "In-Reply-To": msg.get("In-Reply-To"), "References": msg.get("References")}
    k.paso("responder --draft (en el hilo)", responder)

    def responder_eml():
        # El otro camino que pedía el encargo: armar la respuesta como .eml en Python e importarla a Borradores.
        original = k.cli("leer", cotizacion)
        borradores = ad._carpeta("borradores", PERSONA)
        m = EmailMessage()
        m["From"] = f"Persona Prueba <{PERSONA}>"
        m["To"] = "Ana Prueba <ana@ejemplo.test>"
        m["Subject"] = "Re: Pedido de cotización 001 (por eml)"
        m["In-Reply-To"] = original["message_id"]
        m["References"] = original["message_id"]
        m["Message-ID"] = make_msgid(domain="ejemplo.test")
        m["X-Mozilla-Draft-Info"] = "internal/draft; vcard=0; receipt=0; DSN=0; uuencode=0; attachmentreminder=0"
        m.set_content("<p>Respuesta armada en Python</p>", subtype="html")
        h = ad._llamar("importar", carpeta=borradores["id"], b64=base64.b64encode(m.as_bytes()).decode("ascii"),
                       propiedades={"read": True})
        crudo = B.leer_eml(base64.b64decode(ad._llamar("crudo", id=h["id"])["b64"]))
        estado["eml"] = h
        return {"In-Reply-To": crudo.get("In-Reply-To"), "carpeta": h["carpeta"]["nombre"]}
    k.paso("camino alternativo: respuesta .eml importada", responder_eml)

    def reenviar():
        r = k.cli("reenviar", estado.get("precios_movido") or precios, "--to", "dario@ejemplo.test",
                  "--body", "Te reenvío la lista.", "--draft")
        b = next(f for f in k.cli("listar", "--carpeta", "borradores") if "Lista de precios" in f["asunto"])
        estado["reenvio"] = b["entry_id"]
        return {"estado": r["estado"], "adjuntos": b["adjuntos"]}
    k.paso("reenviar --draft", reenviar)

    def editar():
        r = k.cli("editar-borrador", estado["respuesta"], "--body", "Texto corregido.")
        assert r["entry_id"] != estado["respuesta"]
        msg = B.leer_eml(_crudo(ad, r["entry_id"]).encode("utf-8"))
        html = B.parte_html(msg).get_content()
        assert "Texto corregido" in html and "Gracias, va la" not in html and "10 unidades" in html
        assert msg.get("In-Reply-To"), "el hilo sigue"
        estado["respuesta"] = r["entry_id"]
        papelera = [f["asunto"] for f in k.cli("listar", "--carpeta", "papelera")]
        return {"nuevo_id": r["entry_id"], "papelera": papelera}
    k.paso("editar-borrador (nuevo borrador, el viejo a la Papelera, el hilo sigue)", editar)

    def destinatarios():
        r = k.cli("destinatarios-borrador", estado["nuevo"], "--to", "elena@ejemplo.test", "--cc", "fede@ejemplo.test")
        assert r["para"] == ["elena@ejemplo.test"] and r["cc"] == ["fede@ejemplo.test"], r
        estado["nuevo"] = r["entry_id"]
        return r
    k.paso("destinatarios-borrador", destinatarios)

    def adjuntos_borrador():
        archivo = os.path.join(base, "anexo.txt")
        with open(archivo, "w", encoding="utf-8") as fh:
            fh.write("anexo inventado\n")
        r = k.cli("agregar-adjunto", estado["nuevo"], "--archivo", archivo)
        assert r["adjuntos"] == ["anexo.txt"], r
        nuevo_id = k.cli("buscar", "--asunto", "Nuevo de prueba", "--carpeta", "borradores")[0]["entry_id"]
        assert r["entry_id"] == nuevo_id, (r, nuevo_id)
        q = k.cli("quitar-adjunto", nuevo_id, "--nombre", "anexo.txt")
        assert q["adjuntos"] == [], q
        return {"agregar": r, "quitar": q}
    k.paso("agregar-adjunto / quitar-adjunto", adjuntos_borrador)

    k.paso("envío: no soportado (código 3)",
           lambda: k.cli("nuevo", "--to", "x@ejemplo.test", "--subject", "x", "--body", "x", "--send",
                         esperado=3, json_=False).strip())
    k.paso("actualizar: no soportado (código 3)", lambda: k.cli("actualizar", esperado=3, json_=False).strip())

    def nuevo_con_ventana():
        r = k.cli("nuevo", "--to", "bruno@ejemplo.test", "--subject", "Con ventana", "--body", "Queda abierto.")
        abiertas = ad._llamar("redacciones")
        assert any(x["asunto"] == "Con ventana" for x in abiertas), abiertas
        return {"estado": r["estado"], "ventanas": [x["asunto"] for x in abiertas]}
    k.paso("nuevo sin --draft (queda la ventana abierta)", nuevo_con_ventana)

    def abierto_se_niega():
        b = next(f for f in k.cli("listar", "--carpeta", "borradores") if f["asunto"] == "Con ventana")
        salida = k.cli("editar-borrador", b["entry_id"], "--body", "no", esperado=1, json_=False)
        assert "abierto en una ventana" in salida, salida
        return "se niega"
    k.paso("editar-borrador con la ventana abierta", abierto_se_niega)

    def responder_a_todos():
        r = k.cli("responder", cotizacion, "--todos", "--quitar", "bruno", "--cc", "elena@ejemplo.test",
                  "--body", "A todos menos Bruno.", "--draft")
        b = next(f for f in k.cli("buscar", "--asunto", "Re: Pedido", "--carpeta", "borradores")
                 if "menos Bruno" in _crudo(ad, f["entry_id"]))
        msg = B.leer_eml(_crudo(ad, b["entry_id"]).encode("utf-8"))
        assert "bruno" not in (str(msg.get("To")) + str(msg.get("Cc"))).lower(), (msg.get("To"), msg.get("Cc"))
        assert "elena@ejemplo.test" in str(msg.get("Cc")), msg.get("Cc")
        return {"estado": r["estado"], "To": str(msg.get("To")), "Cc": str(msg.get("Cc"))}
    k.paso("responder --todos --quitar --cc", responder_a_todos)
    k.paso("abrir", lambda: k.cli("abrir", cotizacion)["estado"])
    return k


# ------------------------------------------------------------------------------------------ dev.2: importar e hilo
POLITICAS_EJEMPLO = os.path.join(RAIZ_MAIL, "ejemplo", "fachadas", "politicas_de_la_casa.py")
IRT_TAG, REFS_TAG = ("http://schemas.microsoft.com/mapi/proptag/0x1042001F",
                     "http://schemas.microsoft.com/mapi/proptag/0x1039001F")

# Las políticas del ejemplo, tal cual, más una nota de lo que ve cada punto (destinatarios y PropertyAccessor), para
# comparar lo que dice el borrador con lo que Thunderbird guarda.
_POLITICAS_E2E = '''import importlib.util, json, os, sys
_spec = importlib.util.spec_from_file_location("politicas_ejemplo_e2e", %r)
_m = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _m
_spec.loader.exec_module(_m)
EXTRAS_LECTURA, EXTRAS_REDACCION = _m.EXTRAS_LECTURA, _m.EXTRAS_REDACCION
opciones, casilla, prioridad, antes_de_armar = _m.opciones, _m.casilla, _m.prioridad, _m.antes_de_armar


def _prop(b, tag):
    try:
        return b.PropertyAccessor.GetProperty(tag)
    except Exception as e:
        return "<" + type(e).__name__ + ">"


def _anotar(punto, operacion, b):
    recs = b.Recipients
    fila = {"punto": punto, "operacion": operacion, "asunto": b.Subject,
            "recipients": [[recs.Item(i).Address, recs.Item(i).Type] for i in range(1, recs.Count + 1)],
            "reply_to": [b.ReplyRecipients.Item(i).Address for i in range(1, b.ReplyRecipients.Count + 1)],
            "in_reply_to": _prop(b, %r), "references": _prop(b, %r)}
    with open(os.environ["MAIL_E2E_NOTAS"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps(fila, ensure_ascii=False) + "\\n")


def con_cuerpo(operacion, b, o):
    _anotar("con_cuerpo:antes", operacion, b)
    r = _m.con_cuerpo(operacion, b, o)
    _anotar("con_cuerpo:despues", operacion, b)
    return r


def despues_de_armar(operacion, b, o):
    r = _m.despues_de_armar(operacion, b, o)
    _anotar("despues_de_armar", operacion, b)
    return r


from mail import politicas as _p
_p.registrar(sys.modules[__name__])
'''


def _eml_libre(cabeceras, texto, adjunto=None):
    m = EmailMessage()
    for k, v in cabeceras.items():
        if v is not None:
            m[k] = v
    m.set_content(texto)
    if adjunto:
        nombre, datos = adjunto
        m.add_attachment(datos, maintype="application", subtype="octet-stream", filename=nombre)
    return m.as_bytes()


# Tres carpetas y 20 mails inventados. El nombre del directorio va saneado como lo deja el archivo (`%XX`): la tercera
# carpeta se llama «Obras/Norte 50%», y en Thunderbird queda «Obras∕Norte 50%» (`nombre_en_cliente`, CONTRATO §2.6).
ARBOL = [("Archivo 2025", ["Archivo 2025"], 8), ("Archivo 2025/Facturas", ["Archivo 2025", "Facturas"], 6),
         ("Obras%2FNorte 50%25", ["Obras/Norte 50%"], 6)]


def armar_arbol(base):
    """El árbol de `.eml` para `importar`: devuelve {ruta: (niveles, bytes)}."""
    raiz = os.path.join(base, "arbol")
    hechos = {}
    n = 0
    for dirrel, niveles, cuantos in ARBOL:
        d = os.path.join(raiz, *dirrel.split("/"))
        os.makedirs(d, exist_ok=True)
        for i in range(cuantos):
            n += 1
            fecha = format_datetime(datetime(2025, 3, 1 + n, 9, n, 7).astimezone())
            sin_mid = niveles == ["Archivo 2025", "Facturas"] and i == 0
            cab = {"From": f"Proveedor {n:02d} <prov{n:02d}@proveedor.test>",
                   "To": f"Persona Prueba <{PERSONA}>", "Cc": "Bruno Ensayo <bruno@ejemplo.test>" if n % 3 == 0 else None,
                   "Subject": f"{'RE: ' if n % 4 == 0 else ''}Archivo {n:02d} {'ñandú' if n % 5 == 0 else 'mensaje'}",
                   "Date": fecha, "Message-ID": None if sin_mid else f"<archivo-{n:02d}.e2e@ejemplo.test>"}
            adj = (f"factura{n:02d}.bin", bytes(range(n, n + 40))) if n % 2 == 0 else None
            datos = _eml_libre(cab, f"Mensaje inventado número {n} del archivo.\nSegunda línea.\n", adj)
            ruta = os.path.join(d, f"{n:04d}.eml")
            with open(ruta, "wb") as fh:
                fh.write(datos)
            hechos[ruta] = (niveles, datos)
    with open(os.path.join(raiz, "manifiesto.json"), "w", encoding="utf-8") as fh:
        fh.write("{}\n")                                       # lo que no es .eml se ignora y se cuenta
    return raiz, hechos


ABUELO, PADRE, LARGO = "<abuelo-1.e2e@ejemplo.test>", "<gestion-200.e2e@sistema.ejemplo.test>", "<largo-1.e2e@ejemplo.test>"
REFS_LARGAS = [f"<hilo-{i:02d}.{i * 7919:08d}.e2e@ejemplo.test>" for i in range(1, 41)]


def _ids(texto):
    import re
    return re.findall(r"<[^<>]+>", texto or "")


def _cabeceras(ad, entry_id):
    from mail.thunderbird import borrador as B
    msg = B.leer_eml(_crudo(ad, entry_id).encode("utf-8"))
    return {k: " ".join(str(msg.get(k) or "").split()) for k in ("To", "Cc", "Reply-To", "In-Reply-To", "References")}


def _notas(ruta, operacion, punto="despues_de_armar"):
    if not os.path.exists(ruta):
        return []
    with open(ruta, encoding="utf-8") as fh:
        filas = [json.loads(x) for x in fh if x.strip()]
    return [f for f in filas if f["operacion"] == operacion and f["punto"] == punto]


def escenarios_dev2(k, ad, base):
    """Lo de 0.1.0-dev.2 en el Thunderbird real: importar, huellas, políticas del ejemplo, cabeceras del hilo."""
    from mail import huella_eml
    estado = {}
    cuenta = ad._cuenta(PERSONA)
    notas = os.path.join(base, "notas_politicas.jsonl")
    pol = os.path.join(base, "politicas_e2e.py")
    with open(pol, "w", encoding="utf-8") as fh:
        fh.write(_POLITICAS_E2E % (POLITICAS_EJEMPLO, IRT_TAG, REFS_TAG))
    conf = os.path.join(base, "mail_politicas.toml")
    with open(conf, "w", encoding="utf-8") as fh:
        fh.write('cliente = "thunderbird"\npoliticas = ' + json.dumps(pol) + "\n")
    env_pol = dict(k.env, MAIL_CONFIG=conf, MAIL_E2E_NOTAS=notas)

    raiz, hechos = armar_arbol(base)
    estado["arbol"] = raiz

    def ensayo():
        r = k.cli("importar", "--origen", raiz)
        t = r["totales"]
        assert r["aplicar"] is False and r["ok"] is True, r
        assert t["en_arbol"] == 20 and t["entrarian"] == 20 and t["ya_estan"] == 0, t
        assert [c["existe"] for c in r["carpetas"]] == [False, False, False], r["carpetas"]
        assert r["ignorados"] == 1, r
        return {"carpetas": [(c["ruta"], c["en_arbol"], c["entrarian"]) for c in r["carpetas"]], "totales": t}
    k.paso("importar: ensayo (3 carpetas nuevas, 20 entrarían, nada tocado)", ensayo)

    def aplicar():
        r = k.cli("importar", "--origen", raiz, "--aplicar")
        assert r["ok"] is True, r
        assert r["totales"]["importados"] == 20, r["totales"]
        filas = [(c["niveles"], c["creada"], c["antes"], c["importados"], c["despues"]) for c in r["carpetas"]]
        assert [f[4] for f in filas] == [8, 6, 6], filas
        # getFolderInfo enseguida, de otro proceso: el conteo ya es el nuevo
        nodos = ad._llamar("carpetas", cuenta=cuenta["id"], conteo=True)
        por_nombre = {n["nombre"]: n.get("total") for n in nodos}
        inmediato = [por_nombre.get(nombre_en_cliente(x)) for x in ("Archivo 2025", "Facturas", "Obras/Norte 50%")]
        assert inmediato == [8, 6, 6], inmediato
        return {"carpetas": filas, "getFolderInfo_inmediato": inmediato}
    k.paso("importar --aplicar (crea con '/' y '%', importa 20, relee el conteo)", aplicar)

    def reimportar():
        e = k.cli("importar", "--origen", raiz)
        assert e["totales"]["ya_estan"] == 20 and e["totales"]["entrarian"] == 0, e["totales"]
        r = k.cli("importar", "--origen", raiz, "--aplicar")
        assert r["ok"] is True and r["totales"]["importados"] == 0, r["totales"]
        assert [c["despues"] for c in r["carpetas"]] == [8, 6, 6], r["carpetas"]
        return {"ensayo": e["totales"], "aplicar": r["totales"],
                "sin_mid": [c["ya_estan"] for c in e["carpetas"] if c["niveles"] == ["Archivo 2025", "Facturas"]]}
    k.paso("reimportar: ya están los 20 (también el sin Message-ID), no duplica", reimportar)

    def huellas():
        salida = os.path.join(base, "huellas.json")
        k.cli("huellas", "--store", PERSONA, "--json", salida, json_=False)
        with open(salida, encoding="utf-8") as fh:
            h = json.load(fh)
        en_cliente = lambda n: [nombre_en_cliente(x) for x in n]  # noqa: E731
        nuestras = {tuple(en_cliente(n)) for n, _ in hechos.values()}
        reales = [i for i in h["items"] if tuple(i["carpeta"]) in nuestras]
        esperado = [huella_eml.huella_item(d, en_cliente(n), leido=True, sent=True, unsent=False)
                    for n, d in hechos.values()]
        clave = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False)  # noqa: E731
        faltan = sorted(set(map(clave, esperado)) - set(map(clave, reales)))
        sobran = sorted(set(map(clave, reales)) - set(map(clave, esperado)))
        with open(os.path.join(base, "huellas_diferencias.json"), "w", encoding="utf-8") as fh:
            json.dump({"faltan": faltan, "sobran": sobran}, fh, ensure_ascii=False, indent=1)
        assert len(reales) == 20 and not faltan and not sobran, f"{len(reales)} huellas; faltan {len(faltan)}, " \
                                                                f"sobran {len(sobran)} (huellas_diferencias.json)"
        carpetas = {tuple(c["niveles"]): c["n"] for c in h["carpetas"] if tuple(c["niveles"]) in nuestras}
        assert not h["errores"], h["errores"]
        sin_mid = [i["message_id"] for i in reales if i["carpeta"] == ["Archivo 2025", "Facturas"]]
        return {"items": len(reales), "carpetas": {"/".join(c): n for c, n in carpetas.items()},
                "message_id_vacio_del_sin_mid": "" in sin_mid}
    k.paso("huellas de lo importado = las del árbol (huella_item sobre los .eml de origen)", huellas)

    # --- el hilo: abuelo, padre del sistema de gestión inventado, y un hilo con References largas ----------------
    def sembrar_hilo():
        entrada = ad._carpeta("inbox", PERSONA)
        mails = [
            {"From": "Ana Prueba <ana@ejemplo.test>", "To": f"Persona Prueba <{PERSONA}>", "Subject": "Obra norte",
             "Date": format_datetime((datetime.now() - timedelta(days=2)).astimezone()), "Message-ID": ABUELO},
            {"From": "Ana Prueba <ana@ejemplo.test>", "To": f"Persona Prueba <{PERSONA}>, catchall@ejemplo.test",
             "Cc": "Bruno Ensayo <bruno@ejemplo.test>", "Subject": "Re: Obra norte [gestión]",
             "Date": format_datetime((datetime.now() - timedelta(days=1)).astimezone()), "Message-ID": PADRE,
             "In-Reply-To": "<gestion-150.e2e@sistema.ejemplo.test>",
             "References": f"{ABUELO} <gestion-150.e2e@sistema.ejemplo.test>"},
            {"From": "Carla Inventada <carla@ejemplo.test>", "To": f"Persona Prueba <{PERSONA}>",
             "Subject": "Re: Hilo larguísimo", "Date": format_datetime(datetime.now().astimezone()),
             "Message-ID": LARGO, "In-Reply-To": REFS_LARGAS[-1], "References": " ".join(REFS_LARGAS)},
        ]
        for cab in mails:
            datos = _eml_libre(cab, f"Texto inventado de {cab['Subject']}.\n")
            ad._llamar("importar", carpeta=entrada["id"], b64=base64.b64encode(datos).decode("ascii"),
                       propiedades={"read": True})
        for asunto in ("Re: Obra norte [gestión]", "Re: Hilo larguísimo"):
            fila = next(f for f in k.cli("buscar", "--asunto", asunto, "--carpeta", "inbox") if f["asunto"] == asunto)
            estado[asunto] = fila["entry_id"]
        return list(estado)[1:]
    k.paso("sembrar el hilo (abuelo, padre con catchall, hilo de 40 References)", sembrar_hilo)
    padre, largo = estado.get("Re: Obra norte [gestión]"), estado.get("Re: Hilo larguísimo")
    if not padre:
        return k

    def borrador_con(texto):
        for f in k.cli("listar", "--carpeta", "borradores", "--n", "200"):
            if texto in _crudo(ad, f["entry_id"]):
                yield f

    def respuesta_politicas():
        r = k.cli("responder", padre, "--todos", "--body", "Respuesta con politicas.", "--draft", env=env_pol)
        bs = list(borrador_con("Respuesta con politicas."))
        assert len(bs) == 1, bs
        c = _cabeceras(ad, bs[0]["entry_id"])
        assert "catchall@" not in c["To"] and "catchall@ejemplo.test" in c["Cc"], c
        assert "ana@ejemplo.test" in c["To"] and "bruno@ejemplo.test" in c["Cc"], c
        assert c["In-Reply-To"] == PADRE, c
        assert _ids(c["References"]) == [ABUELO, "<gestion-150.e2e@sistema.ejemplo.test>", PADRE], c
        n = _notas(notas, "responder")[-1]
        assert n["in_reply_to"] == c["In-Reply-To"] and _ids(n["references"]) == _ids(c["References"]), (n, c)
        return {"estado": r["estado"], "guardado": c, "PropertyAccessor": [n["in_reply_to"], n["references"]]}
    k.paso("responder --todos con las políticas del ejemplo (catchall a CC; hilo del borrador = lo guardado)",
           respuesta_politicas)

    def fuera_del_sistema():
        r = k.cli("responder", padre, "--todos", "--fuera-del-sistema", "--body", "Fuera del sistema.", "--draft",
                  env=env_pol)
        bs = list(borrador_con("Fuera del sistema."))
        assert len(bs) == 1, f"{len(bs)} borradores con ese texto"
        c = _cabeceras(ad, bs[0]["entry_id"])
        assert "catchall@" not in (c["To"] + c["Cc"] + c["Reply-To"]), c
        assert c["In-Reply-To"] == "", c
        assert _ids(c["References"]) == [ABUELO], c
        en_papelera = [f for f in k.cli("listar", "--carpeta", "papelera", "--n", "200")
                       if "Fuera del sistema." in _crudo(ad, f["entry_id"])]
        assert len(en_papelera) == 1, f"{len(en_papelera)} en la Papelera"
        vieja = _cabeceras(ad, en_papelera[0]["entry_id"])
        abiertas = [x for x in ad._llamar("redacciones") if "Obra norte" in (x.get("asunto") or "")]
        assert not abiertas, abiertas
        return {"estado": r["estado"], "guardado": c, "el_guardado_antes_a_la_papelera": vieja}
    k.paso("--fuera-del-sistema: reescribe el hilo, el guardado de antes a la Papelera, sin ventana", fuera_del_sistema)

    def fuera_con_ventana():
        r = k.cli("responder", padre, "--fuera-del-sistema", "--body", "Fuera con ventana.", env=env_pol)
        bs = list(borrador_con("Fuera con ventana."))
        assert len(bs) == 1, f"{len(bs)} borradores con ese texto"
        c = _cabeceras(ad, bs[0]["entry_id"])
        assert c["In-Reply-To"] == "" and _ids(c["References"]) == [ABUELO], c
        abiertas = [x for x in ad._llamar("redacciones") if "Obra norte" in (x.get("asunto") or "")]
        assert not abiertas, "queda una redacción abierta que pisaría el cambio"
        return {"estado": r["estado"], "guardado": c}
    k.paso("--fuera-del-sistema sin --draft: la redacción se cierra y se muestra el borrador nuevo", fuera_con_ventana)

    def references_largas():
        r = k.cli("responder", largo, "--body", "Respuesta al hilo largo.", "--draft", env=env_pol)
        bs = list(borrador_con("Respuesta al hilo largo."))
        assert len(bs) == 1, bs
        c = _cabeceras(ad, bs[0]["entry_id"])
        n = _notas(notas, "responder")[-1]
        guardadas, del_borrador = _ids(c["References"]), _ids(n["references"])
        assert c["In-Reply-To"] == LARGO and n["in_reply_to"] == LARGO, (c, n)
        assert del_borrador == REFS_LARGAS + [LARGO], del_borrador
        assert guardadas[-1] == LARGO, guardadas[-3:]
        return {"estado": r["estado"], "ids_guardados": len(guardadas), "ids_del_borrador": len(del_borrador),
                "iguales": guardadas == del_borrador,
                "faltan_en_lo_guardado": [i for i in del_borrador if i not in guardadas]}
    k.paso("References largas (40 ids + el respondido): lo que dice el borrador y lo que guarda Thunderbird",
           references_largas)

    def reenvio():
        r = k.cli("reenviar", padre, "--to", "dario@ejemplo.test", "--body", "Reenvio con politicas.", "--draft",
                  env=env_pol)
        bs = list(borrador_con("Reenvio con politicas."))
        assert len(bs) == 1, bs
        c = _cabeceras(ad, bs[0]["entry_id"])
        n = _notas(notas, "reenviar")[-1]
        sin = "<PropiedadInexistente>"
        return {"estado": r["estado"], "guardado": {x: c[x] for x in ("In-Reply-To", "References")},
                "PropertyAccessor": [n["in_reply_to"], n["references"]],
                "coinciden": (n["in_reply_to"] == sin) == (c["In-Reply-To"] == "") and
                             (n["references"] == sin) == (c["References"] == "")}
    k.paso("reenviar --draft: qué cabeceras del hilo arma Thunderbird (y qué dice el PropertyAccessor)", reenvio)
    return k


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="carpeta de trabajo (vacía): perfil, instalación y salidas")
    ap.add_argument("--paso", choices=["todo", "preparar", "arrancar", "escenarios", "cerrar"], default="todo")
    ap.add_argument("--mantener", action="store_true", help="no cierra Thunderbird ni desinstala al final")
    ap.add_argument("--solo-dev1", action="store_true", help="solo los pasos de 0.1.0-dev.1 (sin importar ni el hilo)")
    a = ap.parse_args(argv)
    base = os.path.abspath(a.base)
    os.makedirs(base, exist_ok=True)
    if a.paso in ("todo", "preparar"):
        print(json.dumps(preparar(base), ensure_ascii=False))
    if a.paso in ("todo", "arrancar"):
        print("pid", arrancar(base))
        print("ping", esperar_puente(base))
    k = None
    if a.paso in ("todo", "escenarios"):
        k = escenarios(base)
        if not a.solo_dev1:
            from mail.thunderbird import Adaptador
            escenarios_dev2(k, Adaptador(k.estado["instalacion"]), base)
        malos = [r for r in k.resultados if not r[1]]
        print(f"\n{len(k.resultados) - len(malos)} de {len(k.resultados)} pasos bien")
        with open(os.path.join(base, "resultado.json"), "w", encoding="utf-8") as fh:
            json.dump(k.resultados, fh, ensure_ascii=False, indent=1, default=str)
    if (a.paso == "todo" and not a.mantener) or a.paso == "cerrar":
        cerrar(base)
    if k is not None and any(not r[1] for r in k.resultados):
        sys.exit(1)


if __name__ == "__main__":
    main()
