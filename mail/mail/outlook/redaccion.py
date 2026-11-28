"""Redacción en Outlook por COM: mail nuevo con la firma de la casilla, logo incrustado y envío con guarda (ver CONTRATO §7.1)."""
import argparse
import datetime as _dt
import os
import re
import sys
from html import escape

from .. import politicas
from ..texto import (NOTA_IA, _BOLD_RE, _CIERRE_AMPLIO, _CIERRE_ES, _FIRMA_INLINE,  # noqa: F401
                     _NOMBRE_PROPIO, _SOLO_CIERRE, _SOLO_NOMBRE, _URL_RE, _aviso_firma_a_mano,
                     _direcciones, _linkify, _lista, texto_a_html)
from . import ventana as outlook_ui   # Display con watchdog: ningun proceso queda rehen de una ventana de Outlook

CUENTA_DEFAULT = None   # None = cuenta default del Outlook que corre (agnostico: no cablea a nadie)

_OL_MAIL_ITEM = 0   # olMailItem
_OLE_EPOCH = _dt.datetime(1899, 12, 30)   # dia 0 del OLE Automation date (ver _ole_date_local)


_MAX_RUTA_COM = 250   # Outlook (Attachments.Add) no abre rutas de 260+ caracteres: "La ruta de acceso no existe"


def agregar_adjunto(mail, ruta):
    """Adjunta `ruta` al item y devuelve el Attachment. Falla ruidoso si el archivo no existe.

    Las carpetas de cotizaciones de un servidor de archivos superan MAX_PATH con facilidad, y
    Outlook no las abre. Con una ruta larga se adjunta una copia temporal con el MISMO
    nombre de archivo: el destinatario ve el nombre original y el contenido es identico."""
    ap = os.path.abspath(ruta)
    if not os.path.isfile(ap):
        raise FileNotFoundError(f"adjunto no encontrado: {ap}")
    if len(ap) < _MAX_RUTA_COM:
        return mail.Attachments.Add(ap)
    import shutil, tempfile
    tmp = os.path.join(tempfile.mkdtemp(prefix="adj_"), os.path.basename(ap))
    shutil.copyfile(ap, tmp)
    try:
        return mail.Attachments.Add(tmp)
    finally:
        try:
            os.remove(tmp)
            os.rmdir(os.path.dirname(tmp))
        except OSError:
            pass


def _ole_date_local(cuando):
    """`cuando` (datetime LOCAL naive, o str 'AAAA-MM-DD HH:MM[:SS]') -> OLE Automation date (float)
    para asignar a MailItem.DeferredDeliveryTime (entrega diferida / "no entregar antes de").

    OJO -el porque del float, no es capricho-: Outlook interpreta DeferredDeliveryTime como hora
    LOCAL DE PARED, y el OLE date son los dias-desde-1899-12-30 SIN tz. Si en cambio le pasas un
    `datetime` de Python, pywin32 lo marshalla a VT_DATE tratandolo como local y guardando el
    equivalente en UTC; sumado a la conversion local->UTC que hace Outlook para PR_DEFERRED_SEND_TIME,
    la entrega termina corrida +offset (p.ej. con UTC-3: un pedido de 09:00 sale
    12:00). Pasando el FLOAT salteamos la conversion de pywin32 y la entrega cae EXACTA
    en la hora de pared pedida, DST-safe y sin aritmetica de offset. Si te llega un datetime aware, lo
    bajamos a wall-clock local antes de convertir."""
    if isinstance(cuando, str):
        s = cuando.strip().replace("T", " ")
        fmt = "%Y-%m-%d %H:%M:%S" if s.count(":") >= 2 else "%Y-%m-%d %H:%M"
        cuando = _dt.datetime.strptime(s, fmt)
    elif isinstance(cuando, _dt.datetime) and cuando.tzinfo is not None:
        cuando = cuando.astimezone().replace(tzinfo=None)   # aware -> hora de pared local, sin tz
    return (cuando - _OLE_EPOCH).total_seconds() / 86400.0


def _cuenta(app, smtp):
    """Devuelve la Account de Outlook cuyo SmtpAddress coincide con `smtp` (o None)."""
    for acc in app.Session.Accounts:
        try:
            if (acc.SmtpAddress or "").lower() == smtp.lower():
                return acc
        except Exception:
            pass
    return None


def usar_cuenta(item, smtp, app=None):
    """Fija la casilla de SALIDA de `item` (mail nuevo, Reply() o Forward()) en la cuenta del perfil
    cuyo SmtpAddress es `smtp`. Devuelve True si pego; False si el perfil no la tiene o COM la
    rechaza -> el item sale por la cuenta que Outlook eligio solo (la default en un mail nuevo, la
    que recibio el original en un Reply/Forward): NUNCA rompe el flujo.

    Se llama ANTES de armar el HTMLBody: la firma se resuelve por SendUsingAccount (ver firma_html /
    firma_respuesta_html), asi que setearla despues deja la firma de la casilla equivocada.

    OJO: la asignacion directa (item.SendUsingAccount = acc) NO pega en pywin32 -por ser propiedad
    de objeto-; hay que invocarla con PROPERTYPUTREF (dispid 0xFAD1 = SendUsingAccount)."""
    if not smtp:
        return False
    if app is None:
        import win32com.client as win32          # import lazy, como el resto del modulo
        app = win32.Dispatch("Outlook.Application")
    acc = _cuenta(app, smtp)
    if acc is None:
        return False
    try:
        import pythoncom
        item._oleobj_.Invoke(0xFAD1, 0, pythoncom.DISPATCH_PROPERTYPUTREF, 0, acc)
        return True
    except Exception:
        return False


# MAPI proptags para incrustar imagenes inline (cid)
_PR_ATTACH_CONTENT_ID = "http://schemas.microsoft.com/mapi/proptag/0x3712001F"
_PR_ATTACH_MIME_TAG = "http://schemas.microsoft.com/mapi/proptag/0x370E001F"
_PR_ATTACHMENT_HIDDEN = "http://schemas.microsoft.com/mapi/proptag/0x7FFE000B"
_OL_BY_VALUE = 1     # olByValue
_POS_OCULTO = 0      # Attachments.Add(..., Position=0) = adjunto OCULTO (doc del OOM; ver abajo)


def _incrustar_imagenes_locales(mail):
    """La firma nativa referencia el logo como `file:///…/logo.png`. El editor de Outlook NO carga
    imagenes `file://` (las bloquea): en el borrador se ve el recuadro roto y, al dar Enviar desde
    la ventana, re-incrusta lo que muestra -- un PLACEHOLDER vacio de ~200-340 bytes en lugar del
    logo (medido en dos casillas; el logo real pesa ~58 KB). Aca lo
    arreglamos nosotros: cada imagen local del cuerpo se adjunta como inline (cid) OCULTO y el
    `src` pasa a `cid:`. Vale para los cuatro caminos (nuevo / responder / reenviar / atado a
    un sistema externo) y los tres despachos (ventana, borrador, Send programatico): el `cid:` es la UNICA via
    por la que el logo llega entero. Devuelve cuantas incrusto.

    COMO SE OCULTA, y por que asi: `Attachments.Add(ruta, olByValue, Position=0, nombre)`. Es la
    via documentada del OOM ("a value of 0 specifies that the attachment should be hidden") y la
    aplica Outlook mismo -> PR_ATTACHMENT_HIDDEN queda True y PERSISTE, en IMAP incluido, tanto
    en items nuevos como en Reply()/Forward() (verificado sobre 4 variantes). La via
    anterior, `PropertyAccessor.SetProperty(PR_ATTACHMENT_HIDDEN, True)`, NO persiste en este
    store: se relee True en memoria y vuelve a False en el mismo Save(), sin excepcion, con
    cualquier orden, lote o re-set que se pruebe -- ese era el origen del adjunto huerfano. PR_ATTACH_FLAGS no se toca: tira "no admite esta operacion" en un item nuevo (y en el
    try compartido de antes se llevaba puesto al HIDDEN) y Outlook lo pone solo (=4) al enviar.
    Extended MAPI (lo que usa Redemption) no es opcion: Python de 64 bits contra Office x86.

    POR QUE IMPORTA QUE QUEDE OCULTO: al dar Enviar desde la ventana el editor (Word)
    re-incrusta la imagen que muestra con su propio cid (`image00X.png@…`, ~9 KB, oculto). Si
    nuestro adjunto NO esta oculto, queda listado para el destinatario como un archivo mas al
    lado del adjunto real (15/16 enviados reales, cotizaciones incluidas). Oculto, no se lista;
    y al re-serializar, Outlook lo DESCARTA (en el recibido queda solo su image00X: 1 imagen, 0
    huerfanos -- medido). El Send() programatico de un mail NUEVO no pasa por el editor y
    el adjunto viaja tal cual (oculto); el de un Reply()/Forward() SI re-serializa igual que la
    ventana (image00X, deduplicando el logo propio con el de la cita).

    Si en algun perfil el oculto NO pegara, se AVISA por stderr y el adjunto SE QUEDA igual:
    criterio adoptado: "un presupuesto con la firma sin logo es peor que el adjunto de mas".
    Lo que NO se hace, porque se midio y pierde el logo: deshacer el adjunto y dejar el `file://`
    (-> placeholder vacio), y borrar el adjunto con la ventana ya abierta (Word no
    retiene la imagen: desaparece del borrador)."""
    import mimetypes
    import re
    import urllib.parse
    body = mail.HTMLBody or ""
    srcs = re.findall(r'src="(file:[^"]+)"', body, flags=re.I)
    if not srcs:
        return 0
    # PERSISTIR ANTES DE PROPIETIZAR. Las propiedades MAPI de un Attachment necesitan el item
    # guardado: sobre un item recien construido por Reply()/Forward() el SetProperty falla con
    # "la propiedad no admite esta operacion" (-2147024891). Ese era el origen REAL de que el logo
    # saliera "a veces si y a veces no" -- no el azar: los mails NUEVOS venian de un CreateItem que
    # sí lo aceptaba, y las RESPUESTAS/REENVIOS no. Un Save() aca lo vuelve determinista para los
    # tres caminos (el item se guarda igual dos lineas despues, en enviar/responder).
    try:
        mail.Save()
    except Exception:
        pass
    # Content-IDs ya presentes en el item: la cita de un Reply/Forward hereda sus adjuntos inline,
    # y si el mail citado salio de esta misma herramienta su logo YA se llama sig0_logo.png. Repetir
    # el cid dejaria DOS adjuntos con el mismo Content-ID (resolucion ambigua en el cliente del
    # destinatario) -> el nombre nuevo saltea los ocupados.
    ocupados = set()
    for k in range(1, mail.Attachments.Count + 1):
        try:
            ocupados.add(mail.Attachments.Item(k).PropertyAccessor.GetProperty(_PR_ATTACH_CONTENT_ID))
        except Exception:
            pass
    incrustadas = {}
    for src in srcs:
        if src in incrustadas:
            continue
        ruta = urllib.parse.unquote(src)
        ruta = re.sub(r"^file:/{2,3}", "", ruta).replace("/", "\\")
        if not os.path.isfile(ruta):
            continue
        if not _en_carpeta_de_firmas(ruta):
            # Solo se incrusta la firma de la casilla. Un `file:` que llega en el HTML de un mail citado (o pegado en
            # un cuerpo) no se lee del disco: adjuntarlo mandaría al destinatario un archivo de esta PC.
            continue
        n = len(incrustadas)
        base = os.path.basename(ruta).replace(" ", "_")
        cid = f"sig{n}_{base}"
        while cid in ocupados:
            n += 1
            cid = f"sig{n}_{base}"
        # Position=0 => OCULTO (ver docstring): es lo unico que hace que el adjunto no se liste.
        att = mail.Attachments.Add(ruta, _OL_BY_VALUE, _POS_OCULTO, os.path.basename(ruta))
        # El Content-ID se SETEA y se VERIFICA releyendolo: es lo unico que hace que el `cid:` del
        # body resuelva, y va SOLO en su propio try (una propiedad cosmetica no puede voltear a la
        # esencial). Antes esto era un `except: pass` que igual reescribia el src a `cid:` -> si el
        # SetProperty fallaba, la imagen quedaba ROTA de forma definitiva y en silencio. Regla general:
        # handle verificable, y fallar ruidoso.
        ok = False
        try:
            pa = att.PropertyAccessor
            pa.SetProperty(_PR_ATTACH_CONTENT_ID, cid)
            ok = pa.GetProperty(_PR_ATTACH_CONTENT_ID) == cid
        except Exception as e:
            print(f"[outlook_mail] no pude marcar inline {os.path.basename(ruta)}: {e}",
                  file=sys.stderr)
        if not ok:
            # sin Content-ID no hay `cid:` que valga: fuera el adjunto y el src sigue file:// (en
            # la ventana se ve; al destinatario le llega ROTO). Queda dicho por stderr, no mudo.
            try:
                att.Delete()
            except Exception:
                pass
            print(f"[outlook_mail] OJO: {os.path.basename(ruta)} queda como file:// (sin cid) -> "
                  "el logo NO va a llegar al destinatario; revisa el borrador", file=sys.stderr)
            continue
        # Cosmetica best-effort: el MIME tag que Outlook pone en sus propias imagenes inline (lo
        # deriva de la extension al enviar; declararlo ya en el borrador no cuesta nada).
        try:
            att.PropertyAccessor.SetProperty(
                _PR_ATTACH_MIME_TAG, mimetypes.guess_type(ruta)[0] or "application/octet-stream")
        except Exception:
            pass
        incrustadas[src] = cid
        ocupados.add(cid)
    if not incrustadas:
        return 0
    for src, cid in incrustadas.items():
        body = body.replace(src, "cid:" + cid)
    mail.HTMLBody = body
    # El OCULTO se verifica sobre el item GUARDADO (es donde la via PropertyAccessor lo perdia):
    # si en algun perfil no pega, que se sepa -- pero el adjunto se queda (ver docstring).
    try:
        mail.Save()
    except Exception:
        pass
    for k in range(1, mail.Attachments.Count + 1):
        try:
            att = mail.Attachments.Item(k)
            if att.PropertyAccessor.GetProperty(_PR_ATTACH_CONTENT_ID) not in incrustadas.values():
                continue
            if not bool(att.PropertyAccessor.GetProperty(_PR_ATTACHMENT_HIDDEN)):
                print(f"[outlook_mail] OJO: {att.FileName} va inline SIN ocultar (este perfil no "
                      "acepto Position=0): el destinatario puede verlo listado como adjunto. "
                      "El logo llega igual.", file=sys.stderr)
        except Exception:
            pass
    return len(incrustadas)


def crear(to, subject, cuerpo, cc=None, bcc=None, attachments=None, cuenta=CUENTA_DEFAULT,
          firma_disco=False, diferir=None, **opciones):
    """Crea el MailItem en Outlook con tu firma nativa y lo devuelve SIN enviar/abrir/guardar
    (eso lo decide enviar()). `cuerpo` acepta TEXTO PLANO o HTML: si es prosa en texto plano
    (sin tags), se convierte sola con texto_a_html (párrafos por línea en blanco); si ya es HTML, se respeta tal cual. Devuelve (app, mail).

    Las `opciones` extra las interpreta la politica de la casa (`politicas.antes_de_armar`,
      `con_cuerpo`, `cuenta_por_defecto`): p.ej. a que casilla sale si no forzas `cuenta`.
    `diferir` (datetime LOCAL naive o str 'AAAA-MM-DD HH:MM'): entrega diferida ("no entregar antes
      de") en HORA LOCAL DE PARED. Se setea via OLE date float para que caiga EXACTA en esa hora -no
      corrida por tz- (ver `_ole_date_local`). La diferida recien actua cuando el mail se ENVIA: queda
      en el Outbox hasta esa hora (con Outlook abierto). Con el flujo default (Save+Display) la ventana
      muestra el banner "No entregar antes de ..." y vos das Enviar.
    `firma_disco`: la firma nativa se LEE SIEMPRE DEL DISCO (firma_html -> src file:/// -> incrustada
      como `cid:` determinista), en envio Y en borrador; el logo entra inline en ambos. El flag solo
      gobierna el FALLBACK cuando la cuenta no tiene firma en disco:
      - False (borrador/Display): cae a GetInspector (Outlook la inserta; sirve para abrir/guardar
        aunque deje el inspector abierto).
      - True (send=True): NUNCA cae a GetInspector (dejaria el item con inspector abierto y romperia
        el Send() programatico) -> sin firma en disco, va sin firma."""
    # Robustez de formato: aceptar prosa en TEXTO PLANO. Si `cuerpo` no
    # parece HTML, convertirlo con texto_a_html (parrafos por linea en blanco). Asi un caller que
    # pasa prosa con \n\n NO termina en una sola linea -como HTML los \n colapsan-. Es el cuello de
    # botella de crear/enviar/preparar, asi que arregla los tres.
    if cuerpo and not re.search(r"</?(div|p|br|ul|ol|li|table|tr|td|h[1-6]|b|strong|i|em|span|a)\b",
                                cuerpo, re.I):
        cuerpo = texto_a_html(cuerpo)
    politicas.antes_de_armar("crear", dict(to=to, cc=cc, bcc=bcc, cuerpo=cuerpo, attachments=attachments),
                             opciones)
    import win32com.client as win32
    app = win32.Dispatch("Outlook.Application")
    # 0) cuenta de salida: si no se forzo una, la elige `politicas.cuenta_por_defecto`.
    #    Una `cuenta` explicita siempre gana.
    if cuenta is None:
        cuenta = politicas.cuenta_por_defecto(opciones)
    mail = app.CreateItem(_OL_MAIL_ITEM)
    # separador PUNTO Y COMA (no coma): es el que Outlook parsea siempre -- ver _direcciones
    mail.To = "; ".join(_direcciones(to))
    if cc:
        mail.CC = "; ".join(_direcciones(cc))
    if bcc:
        mail.BCC = "; ".join(_direcciones(bcc))
    mail.Subject = subject
    # 1) cuenta de salida ANTES de la firma: asi GetInspector inserta la firma nativa de ESA cuenta
    #    (la elegida por la politica) y no la de la default, y firma_html(cuenta) lee la correcta. Sin
    #    cuenta -> sale por la default del perfil (agnostico). OJO: la asignacion directa
    #    (mail.SendUsingAccount = acc) NO pega en pywin32 -por ser propiedad de objeto-; hay que
    #    invocarla con PROPERTYPUTREF (dispid 0xFAD1 = SendUsingAccount).
    if cuenta:
        usar_cuenta(mail, cuenta, app)   # si no pega, sale por la cuenta default igual
    # 2) firma nativa, SIEMPRE leida del DISCO (firma_html reescribe cada src a file:/// absoluto ->
    #    _incrustar_imagenes_locales la vuelve `cid:` DETERMINISTA). Vale para envio Y borrador: el
    #    logo entra inline en los dos. Antes el borrador la sacaba de GetInspector, que a veces
    #    devolvia un src NO-file: (ruta relativa / referencia que Outlook solo resuelve al abrir la
    #    ventana) -> el regex file: del incrustador no enganchaba -> logo como RECUADRO INVISIBLE en
    #    borrador (se arreglaba alternando el "De:", que forzaba re-insercion). Leyendo del disco el
    #    src es file:/// siempre -> el cid entra siempre. GetInspector queda SOLO de fallback para el
    #    borrador cuando la cuenta no tiene firma en disco; en envio NUNCA se lo toca (dejaria el item
    #    con inspector abierto y romperia el Send() programatico -> sin firma en disco, va sin firma).
    firma = firma_html(cuenta)
    if firma is None and not firma_disco:
        _ = mail.GetInspector
        firma = mail.HTMLBody or ""
    firma = firma or ""
    # 3) tu cuerpo va ARRIBA de la firma
    mail.HTMLBody = (cuerpo or "") + firma
    politicas.con_cuerpo("crear", mail, opciones)
    # 3b) incrustar el logo de la firma como inline (cid) OCULTO, en TODOS los despachos (ventana,
    #     draft y send): un `file://` el editor no lo carga -> roto en el borrador y placeholder
    #     vacio al enviar (ver _incrustar_imagenes_locales).
    _incrustar_imagenes_locales(mail)
    # 4) adjuntos (ruta absoluta; falla ruidoso si no existe)
    for a in _lista(attachments):
        agregar_adjunto(mail, a)
    # 5) entrega diferida (opcional): hora LOCAL de pared via OLE date float (ver _ole_date_local)
    if diferir is not None:
        mail.DeferredDeliveryTime = _ole_date_local(diferir)
    return app, mail


def _dominios_de_la_casa():
    """Dominios propios = los de las casillas del perfil de Outlook que corre (via
    lectura.cuentas). Agnostico: no se cablea ningun dominio. Si no se pueden leer,
    devuelve vacio -> todo destinatario cuenta como externo (falla hacia el lado seguro)."""
    try:
        from .lectura import cuentas  # import diferido (sin ciclo)
        return {(c.get("smtp") or "").split("@")[-1].lower() for c in cuentas() if c.get("smtp")}
    except Exception:
        return set()


def _es_interno(destinatario, dominios):
    """True solo si `destinatario` es una dirección SMTP con '@' cuyo dominio es de la casa. Acepta la forma
    '"Pérez, Ana" <ana@dominio>' y mayúsculas. Un nombre pelado, un DN X.500 o algo sin '@' es externo: falla hacia el
    lado seguro (un nombre visible igual a un dominio propio no lo vuelve interno)."""
    from email.utils import parseaddr
    direccion = parseaddr(str(destinatario or ""))[1].strip()
    if "@" not in direccion:
        return False
    return direccion.rsplit("@", 1)[1].strip().lower() in dominios


def _direcciones_de_item(item):
    """Las direcciones reales de los Recipients de un item ya armado: `Address` si es SMTP; si no (Exchange),
    PR_SMTP_ADDRESS; si tampoco, el nombre visible, que la guarda trata como externo."""
    out = []
    for i in range(1, int(item.Recipients.Count) + 1):
        r = item.Recipients.Item(i)
        direccion = getattr(r, "Address", "") or ""
        if "@" not in direccion:
            try:
                direccion = r.PropertyAccessor.GetProperty(
                    "http://schemas.microsoft.com/mapi/proptag/0x39FE001F") or direccion
            except Exception:
                pass
        out.append(direccion or getattr(r, "Name", "") or "?")
    return out


def _confirmar_despacho(destinatarios, dest_legible):
    """Guarda human-in-the-loop POR CODIGO, mismo alcance
    que la regla de uso: mail INTERNO (todos los destinatarios de un dominio de la casa) pasa
    -- lo cubre la regla de uso (send=True solo tras OK explicito del usuario) --; con AL MENOS
    UN destinatario EXTERNO (cliente/proveedor/tercero) exige confirmacion interactiva por
    consola (tipear SI), SIN bypass: un agente corre sin consola -> aborta solo y queda el
    camino default (borrador + ventana). No es flag ni env var A PROPOSITO. (prueba_acceso NO pasa por aca: self-test a la propia
    casilla.)"""
    dominios = _dominios_de_la_casa()
    externos = [d for d in destinatarios if not _es_interno(d, dominios)]
    if not externos:
        print("Despacho INTERNO (todos los destinatarios son de la casa): " + dest_legible)
        return
    if not sys.stdin.isatty():
        raise RuntimeError(
            "DESPACHO BLOQUEADO: hay destinatarios EXTERNOS (" + ", ".join(externos) + ") y "
            "send=True a externos exige confirmacion humana interactiva; no hay consola. Usa "
            "el camino default (borrador en Borradores + ventana) y que la persona de Enviar.")
    print("Vas a ENVIAR este mail directo (sin revision en Outlook) a EXTERNOS: " + ", ".join(externos))
    try:
        ok = input("Confirmar despacho (tipear SI): ").strip()
    except EOFError:
        # el stdin NUL de un agente/harness puede reportar isatty()=True y recien morir aca con
        # EOF: es el MISMO caso "no hay consola" -> mismo bloqueo instructivo (el Send no ocurre).
        raise RuntimeError(
            "DESPACHO BLOQUEADO: hay destinatarios EXTERNOS (" + ", ".join(externos) + ") y no "
            "hay consola interactiva real (EOF al pedir la confirmacion). Usa el camino default "
            "(borrador en Borradores + ventana) y que la persona de Enviar.")
    if ok != "SI":
        raise RuntimeError("Despacho cancelado: no se confirmo con SI.")


def confirmar_despacho_item(item):
    """La MISMA guarda de _confirmar_despacho aplicada a un item COM YA ARMADO (Reply/Forward/
    invitacion de calendario): junta las direcciones de sus Recipients y delega. La llaman los
    otros caminos de despacho: lectura.responder/reenviar, el despacho atado a un sistema externo y
    el de invitaciones de calendario (antes despachaban SIN guarda: bastaba un --send para
    que el mail saliera a un externo sin confirmacion, a contramano de la regla de uso y de
    esta misma guarda). Un Recipient sin direccion resoluble (nombre pelado, DN X.500) cuenta como
    EXTERNO: falla hacia el lado seguro, igual que _dominios_de_la_casa."""
    politicas.antes_de_despachar(item)
    dests = _direcciones_de_item(item)
    _confirmar_despacho(dests, ", ".join(dests) if dests else "(sin destinatarios)")


def enviar(to, subject, cuerpo, cc=None, bcc=None, attachments=None,
           cuenta=CUENTA_DEFAULT, send=False, draft=False, diferir=None, **opciones):
    """Arma el mail (con tu firma) y por DEFECTO lo deja en BORRADORES y lo ABRE en una ventana
    independiente (Save + Display): queda a la vista y no se pierde si cerras la ventana.
       Las `opciones` extra las interpreta la politica de la casa (`politicas.antes_de_armar`,
                     `cuenta_por_defecto`; ver crear).
       `diferir` (datetime LOCAL naive o str 'AAAA-MM-DD HH:MM') -> entrega diferida en HORA LOCAL
                     de pared (ver crear/_ole_date_local). Recordar: la diferida actua al ENVIAR
                     (el mail espera en el Outbox hasta esa hora, con Outlook abierto). Con el
                     default (Save+Display) la ventana muestra "No entregar antes de ..." y das
                     Enviar vos; con send=True ya queda en el Outbox programado.
       send=True  -> lo envia directo (sin revisar). La firma se lee del DISCO (firma_disco=True)
                     en vez de GetInspector, para que el Send() programatico ande CON la firma
                     nativa (GetInspector deja el item con inspector abierto y rompe Send).
       draft=True -> SOLO lo guarda en Borradores (no abre ventana; util headless/batch).
    Devuelve un texto de estado."""
    politicas.antes_de_armar("enviar", dict(cuerpo=cuerpo, attachments=attachments, to=to, cc=cc, bcc=bcc),
                             opciones)
    app, mail = crear(to, subject, cuerpo, cc, bcc, attachments, cuenta, firma_disco=send,
                      diferir=diferir, **opciones)
    dest = mail.To + ((" | cc " + mail.CC) if cc else "")
    cola = f" [diferido a {diferir}]" if diferir is not None else ""
    if send:
        # La guarda mira el item ya armado, no lo que se pidió: una política pudo cambiar los destinatarios.
        politicas.antes_de_despachar(mail)
        _confirmar_despacho(_direcciones_de_item(mail), dest)
        mail.Send()
        sede = "al OUTBOX (sale a la hora diferida)" if diferir is not None else "ENVIADO"
        return f">> {sede} a {dest} - asunto: {subject}{cola}"
    if draft:
        mail.Save()
        return f">> guardado en BORRADORES (revisalo en Outlook): {subject}{cola}"
    # default: borrador persistido EN la carpeta Borradores + abierto en ventana independiente.
    mail.Save()          # queda en Borradores aunque cierres la ventana (no se pasa por alto)
    # ventana no-modal para revisar/editar y dar Enviar, con watchdog (ver ventana: un Display
    # trabado dejaba el proceso vivo para siempre, reteniendo su directorio dentro del workspace)
    outlook_ui.mostrar(mail, aviso=f">> BORRADOR guardado en Borradores (revisalo en Outlook): {subject}")
    return f">> BORRADOR en carpeta Borradores y ABIERTO en ventana (revisa y dale Enviar): {subject}{cola}"


# --- Firma nativa desde el DISCO (sin GetInspector) -----------------------------------------
# Para mandar (send=True) CON la firma nativa: GetInspector la inserta pero deja el item con
# inspector abierto -> rompe el Send() programatico. Solucion: leer la firma del disco
# (%APPDATA%\Microsoft\<Firmas|Signatures>\<nombre>.htm) y resolver CUAL es por el registro
# ('New Signature' por cuenta). Agnostico: depende de la config de quien corre, no cablea a nadie.

def _firma_name_registro(email, clave="New Signature"):
    """Nombre de la firma de la cuenta `email`, leido del registro de Outlook
    (HKCU\\Software\\Microsoft\\Office\\<ver>\\Outlook\\Profiles). None si la cuenta no tiene firma.

    `clave` elige CUAL de las dos firmas que Outlook configura por cuenta:
      - 'New Signature'           -> la del mail NUEVO (default; la que usa crear/enviar).
      - 'Reply-Forward Signature' -> la que Outlook inserta solo en RESPUESTAS y REENVIOS.
    Son distintas por diseño (mucha gente pone la firma completa en el mail nuevo y una corta en
    la respuesta) -> un helper que responde un hilo NO puede asumir la primera. En un perfil
    las dos pueden apuntar a la misma, pero eso es config de ESA maquina, no una garantia:
    conviene reportarlo para que sea verificable, no supuesto."""
    import winreg
    email = (email or "").strip().lower()
    if not email:
        return None

    def walk(path):
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return
        yield k
        try:
            nsub, _, _ = winreg.QueryInfoKey(k)
            for i in range(nsub):
                yield from walk(path + "\\" + winreg.EnumKey(k, i))
        except OSError:
            pass

    def val(k, name):
        try:
            v, _ = winreg.QueryValueEx(k, name)
            return v.decode("utf-16-le").rstrip("\x00") if isinstance(v, (bytes, bytearray)) else v
        except OSError:
            return None

    for ver in ("16.0", "15.0", "14.0"):
        for k in walk(r"Software\Microsoft\Office\%s\Outlook\Profiles" % ver):
            em = val(k, "Email")
            if em and em.strip().lower() == email:
                ns = val(k, clave)
                if ns:
                    return ns
    return None


def firma_html(email=None, clave="New Signature"):
    """HTML de la firma nativa de la cuenta `email` (None = casilla default del perfil), leido del
    DISCO, con los src de imagenes reescritos a file:/// absoluto (para que _incrustar_imagenes_locales
    los pueda inline-ar como cid). Devuelve None si la cuenta no tiene firma configurada. Resuelve
    cual firma por el registro (`_firma_name_registro`) -> agnostico, no cablea a nadie.
    `clave` elige CUAL firma (ver _firma_name_registro): 'Reply-Forward Signature' para
    respuestas/reenvios; si la cuenta no la tiene configurada cae a la del mail nuevo -- una
    respuesta a un cliente sin firma alguna es justo el defecto a evitar, no un
    default aceptable."""
    import re
    import urllib.parse
    import win32com.client as win32
    if not email:
        try:
            email = _smtp_propia(win32.Dispatch("Outlook.Application"))
        except Exception:
            return None
    name = _firma_name_registro(email, clave)
    if not name and clave != "New Signature":
        name = _firma_name_registro(email)
    if not name:
        return None
    # La carpeta de firmas la LOCALIZA Office por idioma de la UI ("Firmas" en espanol):
    # cablearla dejaba esta funcion devolviendo None en toda maquina en espanol -> mail de la
    # herramienta sin firma (send=True) o con la vieja via GetInspector (borrador). Casa unica
    # del nombre real: `_sig_dir`.
    sig_dir = _sig_dir()
    htm = os.path.join(sig_dir, name + ".htm")
    if not os.path.isfile(htm):
        return None
    # El .htm de una firma creada a mano en Outlook viene en windows-1252 (lo declara su <meta>);
    # solo las que instala esta herramienta son utf-8. Asumir utf-8 con errors="replace"
    # convertia cada acento en U+FFFD antes de llegar a Outlook.
    with open(htm, "rb") as fh:
        crudo = fh.read()
    # OJO con las comillas: Outlook declara `charset=windows-1252` PELADO (dentro de un
    # content="..."), pero un `<meta charset='utf-8'>` lleva el valor entrecomillado. Sin
    # aceptar la comilla el match fallaba justo en las firmas propias (utf-8) -> caian al
    # default windows-1252 y cada tilde salia mojibake ("Andres" -> "AndrÃ©s").
    m = re.search(rb"""charset=["']?([\w-]+)""", crudo)
    enc = m.group(1).decode("ascii") if m else "windows-1252"
    try:
        html = crudo.decode(enc)
    except (LookupError, UnicodeDecodeError):
        html = crudo.decode("windows-1252", errors="replace")

    def _file_url(rel):
        rel = urllib.parse.unquote(rel)
        absruta = os.path.normpath(os.path.join(sig_dir, rel))
        return "file:///" + urllib.parse.quote(absruta.replace("\\", "/"))

    return re.sub(r'src="([^"]+)"', lambda m: 'src="%s"' % _file_url(m.group(1)), html)


# Donde ARRANCA la cita del original en un Reply()/Forward(): bookmark _MailOriginal (Word) o el
# banner "De:/From:". Todo lo anterior es la zona de composicion propia del item.
_CITA_ORIGINAL = re.compile(r"_MailOriginal|<b>\s*(?:De|From)\s*:\s*</b>", re.I)


def _alinear_html_firma(html, firma, email):
    """Sustituye solo la tabla AutoSig propia, conservando cuerpo y cita byte a byte."""
    import html as html_lib
    import re
    marca = re.search(r'<a\b[^>]*\bname=[\"\']_MailAutoSig[\"\'][^>]*>', html, re.I)
    if not marca:
        return html
    cita = re.search(r'<a\b[^>]*\bname=[\"\']_MailOriginal[\"\'][^>]*>', html, re.I)
    limite = cita.start() if cita else len(html)
    if marca.start() >= limite:
        return html
    pila, tablas = [], []
    for tag in re.finditer(r'</?table\b[^>]*>', html[:limite], re.I):
        if tag.group().startswith('</'):
            if pila:
                inicio = pila.pop()
                if inicio <= marca.start() < tag.end():
                    tablas.append((inicio, tag.end()))
        else:
            pila.append(tag.start())
    if not tablas:
        raise RuntimeError('AutoSig sin tabla propia delimitable; no se modifica la firma')
    inicio, fin = max(tablas, key=lambda par: par[1] - par[0])
    if email.casefold() in html[inicio:fin].casefold():
        return html
    previo = re.sub(r'<!--[\s\S]*?-->|<[^>]+>', '', html[inicio:marca.start()])
    if html_lib.unescape(previo).strip():
        raise RuntimeError('La tabla AutoSig contiene texto anterior; no se reemplaza el cuerpo')
    if not firma or email.casefold() not in firma.casefold():
        raise RuntimeError('La firma de disco no corresponde a la casilla de salida')
    body = re.search(r'<body\b[^>]*>([\s\S]*?)</body\s*>', firma, re.I)
    fragmento = body.group(1) if body else firma
    # Mantener el marcador para que el editor de cuerpo siga preservando esta firma.
    if re.search(r'<td\b[^>]*>', fragmento, re.I):
        fragmento = re.sub(r'<td\b[^>]*>', lambda m: m.group() + '<a name="_MailAutoSig"></a>', fragmento, count=1, flags=re.I)
    else:
        fragmento = '<table><tr><td><a name="_MailAutoSig"></a>' + fragmento + '</td></tr></table>'
    return html[:inicio] + fragmento + html[fin:]


def alinear_firma_respuesta(item):
    """Corrige AutoSig heredada de otra cuenta tras usar_cuenta; nunca envia ni muestra."""
    email = item.SendUsingAccount.SmtpAddress
    actual = item.HTMLBody or ''
    nuevo = _alinear_html_firma(actual, firma_html(email, clave='Reply-Forward Signature'), email)
    if nuevo == actual:
        return False
    item.HTMLBody = nuevo
    _incrustar_imagenes_locales(item)
    return True


def firma_respuesta_html(item):
    """HTML de la firma de RESPUESTA para un item Reply()/Forward() ya construido, leida del DISCO.
    El caller la inserta entre su cuerpo y la cita del hilo. Devuelve "" si NO corresponde
    insertar: porque Outlook ya la puso el, o porque la cuenta no tiene firma configurada.

    POR QUE EXISTE: sin 'Reply-Forward Signature' configurada en el registro, Reply()/Forward()
    por COM devuelven el item SIN firma (Outlook la insertaria recien en el inspector de la UI,
    y pisar HTMLBody antes la suprime tambien ahi) -> la respuesta programatica salia PELADA
    hacia clientes.

    POR QUE PUEDE DEVOLVER "": CON 'Reply-Forward Signature' configurada (la deja
    el instalador de firmas), Outlook SI auto-inserta su firma en el Reply()/Forward() por COM
    (bookmark _MailAutoSig, ANTES de la cita) -- verificado; insertar la del disco encima
    la DUPLICABA (borrador de respuesta con dos firmas). Se chequea el estado real de ESTE item, no
    el registro: si _MailAutoSig aparece en la zona de composicion (antes de la cita; la cita
    puede traer bookmarks propios del original, por eso el corte), Outlook ya firmo y no hay que
    sumar nada.

    Resuelve la casilla por la que va a SALIR el item (SendUsingAccount: Outlook rutea la
    respuesta por la que recibio el original) y usa su 'Reply-Forward Signature' (fallback: la
    del mail nuevo; ver firma_html)."""
    html = item.HTMLBody or ""
    m = _CITA_ORIGINAL.search(html)
    if "_MailAutoSig" in (html[:m.start()] if m else html):
        return ""
    try:
        casilla = item.SendUsingAccount.SmtpAddress
    except Exception:
        casilla = None
    return firma_html(casilla, clave="Reply-Forward Signature") or ""


# --- Prueba de acceso a Outlook (smoke test del alta de un usuario nuevo) -------------------
# Manda un mail a la PROPIA casilla del perfil para validar que el componente COM puede crear y
# enviar correo en esa maquina. El asunto y el cuerpo los arma `politicas.prueba`. Incluye la
# firma nativa (leida del disco, sin GetInspector -> el autosend anda; ver firma_html). Si la
# cuenta no tiene firma configurada, va sin ella.


def _smtp_propia(app):
    """SmtpAddress de la casilla default del perfil (a donde se manda la prueba de acceso).
    Agnostico: depende de quien corre, no cablea a nadie."""
    try:
        default_id = app.Session.DefaultStore.StoreID
        for acc in app.Session.Accounts:
            try:
                if acc.DeliveryStore.StoreID == default_id:
                    return acc.SmtpAddress
            except Exception:
                pass
    except Exception:
        pass
    try:
        return app.Session.Accounts.Item(1).SmtpAddress
    except Exception:
        return None


def prueba_acceso(to=None, send=True, draft=False, joke=None, con_firma=True):
    """PRUEBA DE ACCESO a Outlook: manda un mail a la PROPIA casilla default del perfil para
    validar el alta de un usuario nuevo (que el componente COM puede crear y mandar correo en esa
    maquina). El contenido lo arma `politicas.prueba`. `to=None` -> tu propia casilla.
    Por default ENVIA (send=True): es un self-test, no rompe el human-in-the-loop porque el
    destino es uno mismo. `con_firma=True` agrega la firma nativa LEYENDOLA DEL DISCO (sin
    GetInspector, asi el autosend anda); si la cuenta no tiene firma configurada, va sin ella.
    Devuelve un texto de estado."""
    import win32com.client as win32
    app = win32.Dispatch("Outlook.Application")
    destino = to or _smtp_propia(app)
    if not destino:
        raise RuntimeError("no pude resolver tu casilla default del perfil para mandar la prueba")
    asunto, cuerpo, nota = politicas.prueba(joke)
    firma = firma_html(destino) if con_firma else None
    mail = app.CreateItem(_OL_MAIL_ITEM)
    mail.To = destino
    mail.Subject = asunto
    mail.HTMLBody = cuerpo + (firma or "")   # firma del disco (sin GetInspector) -> el Send anda
    if firma:
        _incrustar_imagenes_locales(mail)   # logo inline (cid) oculto: unica via
    if send:
        propia = (_smtp_propia(app) or "").strip().lower()
        if (destino or "").strip().lower() != propia:
            # la excepción a la guarda es solo la casilla propia: otro `to` pasa por la guarda como cualquier envío
            _confirmar_despacho(_direcciones_de_item(mail), destino)
        mail.Send()
        return f">> PRUEBA ENVIADA a {destino} (revisa tu inbox).{nota}"
    if draft:
        mail.Save()
        return f">> prueba en BORRADORES para {destino}.{nota}"
    # (esta rama NO guarda: la prueba vive solo en la ventana -> si no abre, se rehace el comando)
    outlook_ui.mostrar(mail, aviso=f">> la ventana de la prueba a {destino} no abrio; volve a correr el comando.")
    return f">> prueba abierta para revision ({destino}).{nota}"


_CARPETAS_NO_RECIBIDO = (5, 4, 16, 3)   # Enviados · Bandeja de salida · Borradores · Eliminados


def _logo_en_disco(email):
    """Bytes del logo de la firma de `email`, leido del DISCO (None si la cuenta no tiene firma
    con logo). Es el patron contra el que se compara lo que LLEGA (autotest / --verificar-logo)."""
    import urllib.parse
    f = firma_html(email)
    if not f:
        return None
    m = re.search(r'src="(file:[^"]+)"', f, flags=re.I)
    if not m:
        return None
    ruta = re.sub(r"^file:/{2,3}", "", urllib.parse.unquote(m.group(1))).replace("/", "\\")
    if not os.path.isfile(ruta):
        return None
    with open(ruta, "rb") as fh:
        return fh.read()


def _png_dims(b):
    """(ancho, alto) de un PNG por su IHDR, o None si no es PNG."""
    import struct
    if b and len(b) >= 24 and b[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", b[16:24])
    return None


def _buscar_recibido(ns, asunto_frag):
    """El mail RECIBIDO mas nuevo cuyo asunto contiene `asunto_frag`, buscado en TODO el store
    default (todas las carpetas, no solo la Bandeja) menos Enviados/Salida/Borradores/Eliminados.
    Devuelve (item, ruta_de_carpeta) o (None, None).

    Por que el store entero: una regla de Outlook del usuario puede archivar el mail apenas llega
    -- caso real: una regla del usuario lo mandaba a otra carpeta y el autotest daba
    FALLA con el mail ya en la casilla (falso negativo). Por que se excluyen esas cuatro: un mail
    a uno mismo tambien esta en Enviados, y esa copia es el item tal como se COMPUSO, no el MIME
    que llego; verificar ahi es verificar el borrador, justo lo que estos tests no hacen."""
    excluir = set()
    for k in _CARPETAS_NO_RECIBIDO:
        try:
            excluir.add(ns.GetDefaultFolder(k).EntryID)
        except Exception:
            pass
    filtro = "@SQL=\"urn:schemas:httpmail:subject\" LIKE '%%%s%%'" % asunto_frag.replace("'", "''")
    mejor = [None, None, None]   # item, ReceivedTime, ruta

    def bajar(f, ruta):
        try:
            if f.EntryID in excluir:
                return
        except Exception:
            return
        try:
            sel = f.Items.Restrict(filtro)
            for i in range(1, sel.Count + 1):
                it = sel.Item(i)
                try:
                    t = it.ReceivedTime
                except Exception:
                    continue
                if mejor[0] is None or t > mejor[1]:
                    mejor[:] = [it, t, ruta]
        except Exception:
            pass
        try:
            for sub in f.Folders:
                bajar(sub, ruta + "/" + (sub.Name or "?"))
        except Exception:
            pass

    raiz = ns.DefaultStore.GetRootFolder()
    bajar(raiz, raiz.Name or "")
    return mejor[0], mejor[2]


def _logo_compatible(b, logo_esperado):
    """¿El PNG `b` es el logo de la firma? Bytes identicos a los del disco (viajo tal cual, o
    Outlook lo dedup­lico entero), o misma PROPORCION (±5 %) y tamaño real (>= 1 KB): el editor lo
    re-escala y re-codifica (203x41 / ~9 KB contra 1963x400 / 58 KB, medido) y el
    placeholder vacio que mete por un `file://` pesa 187-339 bytes."""
    if not b:
        return False
    if b == logo_esperado:
        return True
    d, dl = _png_dims(b), _png_dims(logo_esperado)
    if not (d and dl and d[1] and dl[1]) or len(b) < 1000:
        return False
    prop = dl[0] / dl[1]
    return abs(d[0] / d[1] - prop) <= 0.05 * prop


def verificar_logo_recibido(it, logo_esperado, etiqueta="recibido", verbose=True):
    """Sobre un mail RECIBIDO: ¿el logo de NUESTRA firma llego entero y limpio? Devuelve
    (ok, problemas). Lo que se chequea:

      1. Ningun `src="file://"` en el body (logo local: llega roto).
      2. Ningun adjunto `sig*` nuestro VISIBLE (HIDDEN=False explicito: el destinatario lo ve
         listado) ni HUERFANO (sin referencia en el body).
      3. En la ZONA PROPIA del mail (lo anterior a la cita -bookmark `_MailOriginal` o banner
         "De:"-, o el body entero si no hay cita) hay al menos una imagen `cid:` que resuelve a
         un adjunto y ES el logo (`_logo_compatible`), y ninguna imagen `cid:` de esa zona queda
         sin adjunto (seria la firma con el recuadro roto).

    POR QUE POR ZONA y no por el prefijo `sig*` del cid (criterio anterior): Outlook re-serializa
    el cuerpo al enviar -- SIEMPRE desde la ventana, y TAMBIEN en el Send() programatico de un
    Reply()/Forward() -- y re-incrusta las imagenes con sus propios cids (`image00X.png@…`),
    deduplicando (el logo de la firma propia y el de la cita comparten adjunto: uno entero de
    58 KB para el VML y uno re-escalado de ~9 KB para el <img>) y descartando los nuestros. El
    `sig*` solo sobrevive en el Send() programatico de un mail NUEVO; con el prefijo como
    criterio, responder/reenviar daban FALLA sobre mails sanos (medido). Y matchear por
    bytes cualquier cid del body taparia el bug de la respuesta SIN firma propia donde el
    logo de la cita coincide con el del disco): por eso solo cuenta la zona propia."""
    import tempfile
    body = it.HTMLBody or ""
    m = _CITA_ORIGINAL.search(body)
    propia = body[:m.start()] if m else body
    files = re.findall(r'src="(file:[^"]+)"', body, flags=re.I)
    refs = re.findall(r'src="cid:([^"]+)"', body, flags=re.I)
    refs_propias = list(dict.fromkeys(re.findall(r'src="cid:([^"]+)"', propia, flags=re.I)))
    adj, visibles = {}, []
    for k in range(1, it.Attachments.Count + 1):
        att = it.Attachments.Item(k)
        try:
            c = att.PropertyAccessor.GetProperty(_PR_ATTACH_CONTENT_ID)
        except Exception:
            continue
        adj[c] = att
        # En un item RECIBIDO (parseado del MIME) PR_ATTACHMENT_HIDDEN puede no existir (tira al
        # leerla, incluso en la imagen inline que Outlook no lista): "no se pudo leer" NO es
        # "visible". Solo cuenta como visible un False explicito.
        try:
            oculto = bool(att.PropertyAccessor.GetProperty(_PR_ATTACHMENT_HIDDEN))
        except Exception:
            oculto = None
        if isinstance(c, str) and c.startswith("sig") and oculto is False:
            visibles.append(c)
    problemas, notas = [], []
    if files:
        problemas.append("quedaron %d src file:// (logo local, llega roto)" % len(files))
    huerf = [c for c in adj if isinstance(c, str) and c.startswith("sig") and c not in refs]
    if huerf:
        problemas.append("adjunto inline HUERFANO (sin referencia en el body): %s"
                         % ", ".join(huerf))
    if visibles:
        problemas.append("adjunto inline VISIBLE para el destinatario (no oculto): %s"
                         % ", ".join(visibles))

    def _bytes_adj(att):
        tmp = os.path.join(tempfile.gettempdir(), "_autotest_logo.png")
        try:
            att.SaveAsFile(tmp)
            with open(tmp, "rb") as fh:
                return fh.read()
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    try:
        rotas = [r for r in refs_propias if r not in adj]
        if rotas:
            problemas.append("imagen de la firma sin adjunto (cid roto): %s" % ", ".join(rotas))
        logos, vistos = [], []
        for r in refs_propias:
            if r not in adj:
                continue
            b = _bytes_adj(adj[r])
            d = _png_dims(b)
            desc = "%s (%d bytes%s)" % (r, len(b), ", %dx%d" % d if d else "")
            vistos.append(desc)
            if _logo_compatible(b, logo_esperado):
                logos.append(desc + (" =disco" if b == logo_esperado else ""))
        if logos:
            notas.append("logo propio: " + ", ".join(logos))
        elif vistos:
            problemas.append("ninguna imagen de la zona propia es el logo: %s" % ", ".join(vistos))
        elif any(r in adj for r in refs):
            problemas.append("la firma PROPIA no viajo (solo hay imagenes en la cita: %s)"
                             % ", ".join(r for r in refs if r in adj))
        else:
            problemas.append("no hay ninguna imagen cid: resuelta a un adjunto")
    except Exception as e:
        problemas.append("no pude bajar el adjunto del logo: %s" % e)
    if verbose:
        estado = "OK" if not problemas else "FALLA"
        print("   [%s] %s%s%s" % (etiqueta, estado,
                                  (" -> " + "; ".join(problemas)) if problemas else "",
                                  (" · " + "; ".join(notas)) if notas else ""), flush=True)
    return not problemas, problemas


def verificar_logo(asunto_frag, verbose=True):
    """`--verificar-logo ASUNTO`: busca en TODO tu store el mail RECIBIDO mas nuevo cuyo asunto
    contiene `asunto_frag` y verifica que el logo llego entero y sin adjunto visible/huerfano
    (mismo criterio que el autotest: verificar_logo_recibido). Es la contraparte de
    --autotest-firma para el camino que el autotest NO puede ejercitar solo: el Enviar HUMANO
    desde la ventana. Uso: mandate un mail a vos mismo desde el borrador que dejo
    la herramienta y corre esto con un trozo del asunto. No manda nada. Devuelve True/False."""
    import win32com.client as win32
    app = win32.Dispatch("Outlook.Application")
    ns = app.GetNamespace("MAPI")
    propia = _smtp_propia(app)
    logo = _logo_en_disco(propia)
    if not logo:
        raise RuntimeError("la cuenta %s no tiene firma con logo en disco" % propia)
    it, ruta = _buscar_recibido(ns, asunto_frag)
    if it is None:
        print(">> no encontre ningun mail recibido con %r en el asunto (se barrio todo el store "
              "menos Enviados/Salida/Borradores/Eliminados)" % asunto_frag, flush=True)
        return False
    if verbose:
        try:
            f = it.ReceivedTime.strftime("%y%m%d %H:%M")
        except Exception:
            f = "?"
        print(">> %s | %s | carpeta: %s" % (f, (it.Subject or "")[:70], ruta), flush=True)
    ok, _ = verificar_logo_recibido(it, logo, etiqueta="ventana", verbose=verbose)
    return ok


def autotest_firma(espera_seg=300, verbose=True):
    """SELF-TEST DE LA FIRMA de punta a punta, contra TU PROPIA casilla: manda un mail NUEVO, le
    RESPONDE y lo REENVIA (los tres caminos que arman un mail en este componente), espera a que
    lleguen y verifica EN EL MAIL RECIBIDO que el logo viajo de verdad -- o sea: que el `src` es un
    `cid:`, que existe un adjunto con ESE Content-ID, y que sus bytes son los del logo del disco.

    Por que existe: mirar el borrador NO alcanza. Lo que le llega al destinatario es el MIME, y un
    logo referenciado como `file:///C:\\Users\\...` se ve perfecto en la maquina que lo escribio y
    llega roto a todos los demas. Este test mide el lado que importa.

    Es la contraparte de `prueba_acceso` (mismo criterio: destino = uno mismo, asi que el
    human-in-the-loop no aplica -- no hay un tercero que pueda recibir algo sin revisar) pero para
    la FIRMA, y cubriendo los tres caminos: el de mail nuevo ya andaba y el de responder/reenviar
    era el que dejaba el logo colgado de una ruta local. Util en cada alta de usuario, despues de
    instalar la firma (instalador de firmas) y ante cualquier "che, el logo a veces no sale".

    Devuelve (ok, detalle) -- ok=True si los tres caminos llegaron con el logo entero."""
    import time
    import win32com.client as win32
    from . import lectura as orr

    app = win32.Dispatch("Outlook.Application")
    ns = app.GetNamespace("MAPI")
    propia = _smtp_propia(app)
    if not propia:
        raise RuntimeError("no pude resolver tu casilla default del perfil")

    marca = "AUTOTEST-FIRMA-%d" % int(time.time())
    logo_esperado = _logo_en_disco(propia)
    if not logo_esperado:
        raise RuntimeError(
            "la cuenta %s no tiene firma con logo en disco -> instalala primero "
            "(instalador de firmas)" % propia)

    def _log(s):
        if verbose:
            print(s, flush=True)

    def _esperar(asunto_frag, timeout):
        """Espera un mail cuyo asunto contenga `asunto_frag` en TODO el store (no solo la Bandeja:
        una regla del usuario puede archivarlo apenas llega -- ver _buscar_recibido). POP3/IMAP ->
        forzamos ciclos de Send/Receive en vez de quedarnos esperando al timer de Outlook."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                ns.SendAndReceive(False)
            except Exception:
                pass
            it, ruta = _buscar_recibido(ns, asunto_frag)
            if it is not None:
                if ruta and not ruta.lower().endswith(("bandeja de entrada", "inbox")):
                    _log("   (encontrado en %s)" % ruta)
                return it
            time.sleep(6)
        return None

    def _verificar(it, etiqueta):
        ok, _ = verificar_logo_recibido(it, logo_esperado, etiqueta, verbose=verbose)
        return ok

    resultados = {}

    # 1) mail NUEVO
    _log(">> 1/3 mail NUEVO a %s" % propia)
    asunto_n = "%s nuevo" % marca
    enviar(propia, asunto_n, texto_a_html(
        "Self-test de la firma (camino: mail nuevo).\n\nSaludos cordiales."), send=True)
    it_n = _esperar(asunto_n, espera_seg)
    resultados["nuevo"] = _verificar(it_n, "nuevo") if it_n else False
    if not it_n:
        _log("   [nuevo] FALLA -> no llego en %ds" % espera_seg)

    # 2) RESPONDER y 3) REENVIAR sobre el que acaba de llegar
    if it_n:
        _log(">> 2/3 RESPONDER")
        orr.responder(it_n.EntryID, "Self-test de la firma (camino: responder). %s resp\n\n"
                      "Saludos cordiales." % marca, send=True)
        it_r = _esperar("RE: " + asunto_n, espera_seg)
        resultados["responder"] = _verificar(it_r, "responder") if it_r else False
        if not it_r:
            _log("   [responder] FALLA -> no llego en %ds" % espera_seg)

        _log(">> 3/3 REENVIAR")
        orr.reenviar(it_n.EntryID, propia, cuerpo="Self-test de la firma (camino: reenviar).\n\n"
                     "Saludos cordiales.", send=True)
        it_f = _esperar("RV: " + asunto_n, espera_seg) or _esperar("FW: " + asunto_n, 30)
        resultados["reenviar"] = _verificar(it_f, "reenviar") if it_f else False
        if not it_f:
            _log("   [reenviar] FALLA -> no llego en %ds" % espera_seg)
    else:
        resultados["responder"] = resultados["reenviar"] = False

    ok = all(resultados.values())
    detalle = " | ".join("%s=%s" % (k, "OK" if v else "FALLA") for k, v in resultados.items())
    _log("\n>> AUTOTEST FIRMA: %s  (%s)  [marca %s]" % ("OK" if ok else "FALLA", detalle, marca))
    return ok, detalle


def auditar_logo(n=150, verbose=True):
    """Audita los ultimos `n` mails de ENVIADOS y reporta cuantos salieron con el logo de la firma
    SANO (`cid:` resuelto), cuantos COLGADO de una ruta local (`file:///…/<carpeta de firmas>/…`), que es
    como le llega roto al destinatario, y cuantos con un adjunto inline `sig*` HUERFANO (sin
    referencia en el body) o VISIBLE (no oculto): en los dos casos el destinatario lo ve listado
    como un archivo mas junto al adjunto real. Corta por tipo
    (respuesta/reenvio vs mail nuevo) porque los defectos no se reparten parejo.

    Es LECTURA pura (no toca ni manda nada). Existe porque estos defectos son INVISIBLES desde la
    maquina que los produce -el logo se ve perfecto en tu Enviados, ya que el file:// resuelve en TU
    disco, y el adjunto de mas ahi no llama la atencion- y solo se notan del lado que recibe. Sin
    medirlo, se percibe como "a veces sale y a veces no" y no se diagnostica nunca: esta medicion
    mostro 78% de rotura en respuestas contra 3% en mails nuevos y ubico la causa, y 15/47
    enviados con el logo huerfano de 64 KB, incluidas cotizaciones a clientes.

    Devuelve (tabla, defectos) -- tabla {tipo: {"ok": n, "roto": n, "huerf": n}},
    defectos [(fecha, asunto, tipo + defecto)]."""
    import win32com.client as win32
    # el `file:///` roto apunta a la carpeta de firmas REAL, que Office localiza por idioma
    # ("Firmas" en espanol): con "Signatures" cableado, en esas maquinas esta auditoria daba
    # 0 rotos SIEMPRE -- un "todo OK" que no medía nada
    sig_folder = _sig_dir_nombre()
    app = win32.Dispatch("Outlook.Application")
    items = app.GetNamespace("MAPI").GetDefaultFolder(5).Items   # 5 = Enviados
    items.Sort("[SentOn]", True)

    tabla = {"respuesta/reenvio": {"ok": 0, "roto": 0, "huerf": 0},
             "mail nuevo": {"ok": 0, "roto": 0, "huerf": 0}}
    defectos = []
    for i in range(1, min(n, items.Count) + 1):
        try:
            it = items.Item(i)
            cuerpo = it.HTMLBody or ""
            asunto = it.Subject or ""
        except Exception:
            continue
        roto = bool(re.search(r'src="file:[^"]*' + re.escape(sig_folder), cuerpo, flags=re.I))
        sano = bool(re.search(r'src="cid:(sig\d+_|image00[12])', cuerpo, flags=re.I))
        # adjunto inline NUESTRO (cid sig*) que el destinatario ve listado como un archivo mas
        # porque quedo SIN referencia en el body (el editor re-incrusto la imagen con su
        # propio cid al enviar y el nuestro quedo de residuo) o porque salio VISIBLE (no oculto:
        # PR_ATTACHMENT_HIDDEN=False, el defecto de fondo).
        huerf = []
        try:
            refs = set(re.findall(r'src="cid:([^"]+)"', cuerpo, flags=re.I))
            for k in range(1, it.Attachments.Count + 1):
                try:
                    a = it.Attachments.Item(k)
                    c = a.PropertyAccessor.GetProperty(_PR_ATTACH_CONTENT_ID)
                except Exception:
                    continue
                if not (isinstance(c, str) and c.startswith("sig")):
                    continue
                try:
                    oculto = bool(a.PropertyAccessor.GetProperty(_PR_ATTACHMENT_HIDDEN))
                except Exception:
                    oculto = False
                if c not in refs:
                    huerf.append(c + " (sin referencia)")
                elif not oculto:
                    huerf.append(c + " (visible)")
        except Exception:
            pass
        if not (roto or sano or huerf):
            continue          # sin firma con imagen -> no dice nada
        tipo = ("respuesta/reenvio"
                if asunto.upper().startswith(("RE:", "RV:", "FW:", "RES:", "FWD:"))
                else "mail nuevo")
        tabla[tipo]["roto" if roto else "ok"] += 1
        try:
            f = it.SentOn.strftime("%y%m%d %H:%M")
        except Exception:
            f = "?"
        if roto:
            defectos.append((f, asunto[:60], tipo + " · logo roto (file://)"))
        if huerf:
            tabla[tipo]["huerf"] += 1
            defectos.append((f, asunto[:60], tipo + " · adjunto " + ", ".join(huerf)))

    if verbose:
        print("=== logo de la firma en los ultimos %d mails enviados ===\n" % n)
        print("  %-20s %6s %6s %6s" % ("tipo", "OK", "ROTO", "HUERF"))
        for tipo, d in tabla.items():
            print("  %-20s %6d %6d %6d" % (tipo, d["ok"], d["roto"], d["huerf"]))
        if defectos:
            print("\n--- salieron con defecto (lo ve el destinatario) ---")
            for f, a, t in defectos:
                print("  %s  [%s]  %s" % (f, t, a))
        else:
            print("\n>> ninguno con el logo roto ni huerfano.")
    return tabla, defectos


_OFFICE_VERS = ("16.0", "15.0", "14.0", "12.0")


def _office_ver_outlook():
    """Versión de Office cuyo Outlook tiene perfiles en esta máquina ("16.0", "14.0", ...), o None. No alcanza con la
    primera que exista: pueden convivir dos Office, cada uno con su nombre de carpeta de firmas. Hasta Outlook 2010 el
    perfil puede vivir solo en `Windows Messaging Subsystem`: ahí se pregunta al COM registrado."""
    import winreg
    for ver in _OFFICE_VERS:
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Office\%s\Outlook\Profiles" % ver)
        except OSError:
            continue
        try:
            nsub, _, _ = winreg.QueryInfoKey(k)
        except OSError:
            nsub = 0
        finally:
            winreg.CloseKey(k)
        if nsub:
            return ver
    try:
        k = winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Outlook.Application\CurVer")
        try:
            cur, _ = winreg.QueryValueEx(k, "")
        finally:
            winreg.CloseKey(k)
        maj = str(cur).rsplit(".", 1)[-1]
        if maj.isdigit() and (maj + ".0") in _OFFICE_VERS:
            return maj + ".0"
    except OSError:
        pass
    return None


def _sig_dir_nombre():
    r"""Nombre real de la carpeta de firmas. Office la traduce según el idioma («Firmas», «Signatures»,
    «Signaturen») y la publica en HKCU\Software\Microsoft\Office\<ver>\Common\General, valor `Signatures`.
    Con el nombre en inglés escrito a mano, en un Office en castellano la firma no se encuentra y el mail sale sin ella."""
    import winreg
    ver = _office_ver_outlook()
    vers = ([ver] if ver else []) + [v for v in _OFFICE_VERS if v != ver]
    for v in vers:
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Office\%s\Common\General" % v)
        except OSError:
            continue
        try:
            val, _ = winreg.QueryValueEx(k, "Signatures")
        except OSError:
            val = None
        finally:
            winreg.CloseKey(k)
        if val and str(val).strip():
            return str(val).strip()
    return "Signatures"


def _sig_dir():
    r"""%APPDATA%\Microsoft\<carpeta de firmas traducida>. Ver `_sig_dir_nombre`."""
    nombre = _sig_dir_nombre()
    if os.path.isabs(nombre):
        return nombre
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", nombre)


def _en_carpeta_de_firmas(ruta):
    """True si `ruta` está dentro de la carpeta de firmas de Outlook (lo único que `_incrustar_imagenes_locales` lee
    del disco). Si no se puede saber cuál es la carpeta, False."""
    try:
        base = os.path.normcase(os.path.abspath(_sig_dir()))
    except Exception:
        return False
    r = os.path.normcase(os.path.abspath(ruta))
    return r.startswith(base + os.sep)


def _main(argv=None):
    from ..cli import main_nuevo
    return main_nuevo(argv, programa="outlook_mail")


if __name__ == "__main__":
    _main()
