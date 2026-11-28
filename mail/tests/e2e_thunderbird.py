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

    def cli(self, *args, json_=True, esperado=0):
        cmd = [sys.executable, "-B", "-m", "mail"] + (["--json"] if json_ else []) + list(args)
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=self.env, cwd=RAIZ_MAIL)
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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="carpeta de trabajo (vacía): perfil, instalación y salidas")
    ap.add_argument("--paso", choices=["todo", "preparar", "arrancar", "escenarios", "cerrar"], default="todo")
    ap.add_argument("--mantener", action="store_true", help="no cierra Thunderbird ni desinstala al final")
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
