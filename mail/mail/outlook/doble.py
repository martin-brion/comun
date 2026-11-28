"""Outlook simulado: el modelo de objetos de COM en memoria, con un buzón inventado (CONTRATO §8 y §10).

Sirve para probar el adaptador de Outlook sin Outlook y para comparar la herramienta anterior con la nueva sobre el
mismo buzón (`comparar.py`). No imita todo Outlook: imita lo que usan `lectura` y `redaccion`, con el mismo tipo de
fallas (una carpeta que no existe levanta una excepción, `Restrict` filtra lo que filtra Outlook, un borrador de
respuesta en línea no acepta `Move()`).

    from mail.outlook import doble
    with doble.instalar(doble.BUZON_EJEMPLO) as app:      # reemplaza win32com, pythoncom y winreg
        from mail.outlook import lectura
        print(lectura.listar("inbox"))

Todo es determinista: los EntryID salen de un contador y la hora de "ahora" es fija. Dos corridas con el mismo buzón y
los mismos pasos dejan el mismo estado (`app.estado()`).
"""
import contextlib
import copy
import datetime as _dt
import html as _html
import json
import os
import re
import sys
import tempfile
import types

AHORA = _dt.datetime(2026, 11, 28, 10, 0, 0)

# olDefaultFolders -> nombre de la carpeta en un Outlook en castellano
CARPETAS_POR_DEFECTO = {6: "Bandeja de entrada", 5: "Elementos enviados", 16: "Borradores", 3: "Elementos eliminados",
                        4: "Bandeja de salida", 23: "Correo electrónico no deseado"}

PR = "http://schemas.microsoft.com/mapi/proptag/"
P_MESSAGE_ID = PR + "0x1035001F"
P_SMTP = PR + "0x39FE001F"
P_SUBMIT = PR + "0x00390040"
P_CREACION = PR + "0x30070040"
P_ENTREGA = PR + "0x0E060040"
P_FLAGS = PR + "0x0E070003"
P_SENDER_SMTP = PR + "0x5D01001F"
P_FROM_SMTP = PR + "0x5D02001F"
P_FROM_EMAIL = PR + "0x0065001F"
P_IN_REPLY_TO = PR + "0x1042001F"
P_REFERENCES = PR + "0x1039001F"
P_CLASE = PR + "0x001A001F"
P_CID = PR + "0x3712001F"
P_MIME = PR + "0x370E001F"
P_OCULTO = PR + "0x7FFE000B"
P_UNSUB = "http://schemas.microsoft.com/mapi/string/{00020386-0000-0000-C000-000000000046}/list-unsubscribe"


class com_error(Exception):
    """Como `pywintypes.com_error`: el nombre de la clase es lo que miran algunos mensajes."""


def _falla(texto):
    return com_error(-2147352567, "Ocurrió una excepción.", (4096, "Microsoft Outlook", texto, None, 0, -2147221233),
                     None)


class _Fecha(_dt.datetime):
    """Un datetime como los de pywin32 (tiene `strftime` y se compara)."""


def _fecha(valor):
    if valor is None:
        return None
    if isinstance(valor, _dt.datetime):
        d = valor
    else:
        s = str(valor).replace("T", " ").rstrip("Z")
        d = _dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S" if s.count(":") == 2 else "%Y-%m-%d %H:%M")
    return _Fecha(d.year, d.month, d.day, d.hour, d.minute, d.second)


def _texto_de_html(h):
    h = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", h or "")
    h = re.sub(r"(?i)<br\s*/?>", "\n", h)
    h = re.sub(r"(?i)</t[dh]>", "\t", h)
    h = re.sub(r"(?i)</(p|div|tr|li|h[1-6]|table)>", "\n", h)
    h = re.sub(r"(?i)<a\b[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\2 <\1>", h)
    h = re.sub(r"<[^>]+>", "", h)
    t = _html.unescape(h)
    return re.sub(r"\n{3,}", "\n\n", t).strip() + "\n"


# ------------------------------------------------------------------------------------------- colecciones
class _Coleccion:
    def __init__(self, elementos=None):
        self._e = list(elementos or [])

    @property
    def Count(self):
        return len(self._e)

    def Item(self, i):
        if isinstance(i, int):
            if not 1 <= i <= len(self._e):
                raise _falla("índice fuera de rango")
            return self._e[i - 1]
        return self[i]

    def __iter__(self):
        return iter(list(self._e))

    def __len__(self):
        return len(self._e)


class PropertyAccessor:
    def __init__(self, props, solo_guardado=None):
        self._p = props
        self._solo_guardado = solo_guardado   # función: True si el dueño todavía no se guardó nunca

    def GetProperty(self, tag):
        if tag not in self._p:
            raise _falla(f"La propiedad «{tag}» no existe")
        return self._p[tag]

    def SetProperty(self, tag, valor):
        if self._solo_guardado is not None and self._solo_guardado():
            raise _falla("La propiedad no admite esta operación")
        self._p[tag] = valor

    def DeleteProperty(self, tag):
        self._p.pop(tag, None)


# ------------------------------------------------------------------------------------------- destinatarios
class Recipient:
    def __init__(self, item, direccion, nombre=None, tipo=1):
        self._item = item
        d = (direccion or "").strip()
        m = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', d)
        if m:
            nombre, d = (nombre or m.group(1).strip() or None), m.group(2).strip()
        self.Address = d
        self.Name = nombre or item.app._nombre_de(d) or d
        self.Type = tipo
        self.PropertyAccessor = PropertyAccessor({P_SMTP: d.lower()} if "@" in d else {})

    def _dict(self):
        return {"tipo": self.Type, "direccion": self.Address, "nombre": self.Name}


class Recipients(_Coleccion):
    def __init__(self, item):
        super().__init__()
        self._item = item

    def Add(self, direccion):
        r = Recipient(self._item, direccion)
        self._e.append(r)
        return r

    def Remove(self, i):
        del self._e[i - 1]

    def ResolveAll(self):
        return all("@" in (r.Address or "") for r in self._e)


# --------------------------------------------------------------------------------------------- adjuntos
class Attachment:
    def __init__(self, item, nombre, datos, tipo=1, oculto=False):
        self._item = item
        self.FileName = nombre
        self.DisplayName = nombre
        self.Type = tipo
        self._datos = datos
        self.PropertyAccessor = PropertyAccessor({P_OCULTO: bool(oculto)}, solo_guardado=lambda: not item._guardado)

    def SaveAsFile(self, ruta):
        with open(ruta, "wb") as fh:
            fh.write(self._datos)

    def Delete(self):
        self._item.Attachments._e.remove(self)

    def _dict(self):
        p = self.PropertyAccessor._p
        return {"nombre": self.FileName, "bytes": len(self._datos), "tipo": self.Type, "cid": p.get(P_CID),
                "oculto": bool(p.get(P_OCULTO)), "mime": p.get(P_MIME)}


class Attachments(_Coleccion):
    def __init__(self, item):
        super().__init__()
        self._item = item

    def Add(self, ruta, tipo=1, posicion=None, nombre=None):
        if len(ruta) >= 260:
            raise _falla("No se encuentra la ruta de acceso. Compruebe que la ruta de acceso es correcta.")
        if not os.path.isfile(ruta):
            raise _falla("No se encuentra el archivo.")
        with open(ruta, "rb") as fh:
            datos = fh.read()
        limite = self._item.app.limite_adjuntos
        if limite and sum(len(a._datos) for a in self._e) + len(datos) > limite:
            raise _falla("El tamaño de los datos adjuntos es más grande de lo que permite el servidor.")
        a = Attachment(self._item, nombre or os.path.basename(ruta), datos, tipo, oculto=(posicion == 0))
        self._e.append(a)
        return a


# ------------------------------------------------------------------------------------------------ items
class _OleObj:
    def __init__(self, item):
        self._item = item

    def Invoke(self, dispid, lcid, flags, retorno, valor):
        if dispid == 0xFAD1:
            self._item._cuenta = valor
            return None
        raise _falla("dispid desconocido")


class MailItem:
    Class = 43

    def __init__(self, app, parent=None):
        self.app = app
        self.Application = app
        self.Parent = parent
        self.EntryID = None
        self.MessageClass = "IPM.Note"
        self.Subject = ""
        self._html = ""
        self._body = None
        self.SenderName = ""
        self.SenderEmailAddress = ""
        self.SenderEmailType = "SMTP"
        self.ReceivedTime = _fecha(AHORA)
        self.SentOn = _fecha(AHORA)
        self.UnRead = False
        self.FlagStatus = 0
        self.Sent = False
        self.Sensitivity = 0
        self.Recipients = Recipients(self)
        self.ReplyRecipients = Recipients(self)
        self.Attachments = Attachments(self)
        self.PropertyAccessor = PropertyAccessor({P_CLASE: "IPM.Note"})
        self.DeferredDeliveryTime = None
        self._cuenta = None
        self._guardado = False
        self._en_linea = False
        self._oleobj_ = _OleObj(self)

    # cuerpo
    @property
    def HTMLBody(self):
        return self._html

    @HTMLBody.setter
    def HTMLBody(self, valor):
        self._html = valor or ""
        self._body = None

    @property
    def Body(self):
        return self._body if self._body is not None else (_texto_de_html(self._html) if self._html else "")

    @Body.setter
    def Body(self, valor):
        self._body = valor or ""

    # destinatarios como texto (lo que muestra Outlook: el nombre visible)
    def _campo(self, tipo):
        return "; ".join(r.Name for r in self.Recipients if r.Type == tipo)

    def _poner(self, tipo, valor):
        self.Recipients._e = [r for r in self.Recipients if r.Type != tipo]
        for d in [s for s in re.split(r";", valor or "") if s.strip()]:
            r = self.Recipients.Add(d.strip())
            r.Type = tipo

    To = property(lambda s: s._campo(1), lambda s, v: s._poner(1, v))
    CC = property(lambda s: s._campo(2), lambda s, v: s._poner(2, v))
    BCC = property(lambda s: s._campo(3), lambda s, v: s._poner(3, v))

    @property
    def SendUsingAccount(self):
        if self._cuenta is not None:
            return self._cuenta
        st = self.Parent.Store if self.Parent is not None else self.app.ns.DefaultStore
        return self.app._cuenta_de_store(st)

    @SendUsingAccount.setter
    def SendUsingAccount(self, acc):
        # Como en pywin32: la asignación directa de una propiedad de objeto no pega.
        pass

    @property
    def GetInspector(self):
        acc = self.SendUsingAccount
        firma = self.app._firma_nueva_html(acc.SmtpAddress if acc else None)
        if firma and not self._html:
            self._html = firma
        return Inspector(self)

    # acciones
    def _store(self):
        if self.Parent is not None:
            return self.Parent.Store
        acc = self._cuenta
        return acc.DeliveryStore if acc is not None else self.app.ns.DefaultStore

    def Save(self):
        if self.Parent is None:
            self._store().GetDefaultFolder(16)._entrar(self)
        self._guardado = True

    def Display(self, modal=False):
        self.app.ventanas.append(self)
        self.app.registro.append(("Display", self.EntryID, self.Subject))

    def Close(self, modo):
        if self in self.app.ventanas:
            self.app.ventanas.remove(self)

    def Move(self, destino):
        if self._en_linea:
            raise _falla("No se puede usar este método con un elemento de correo de respuesta en línea.")
        origen = self.Parent
        if origen is not None:
            origen._salir(self)
        destino._entrar(self, nuevo_id=True)
        return self

    def Delete(self):
        papelera = self._store().GetDefaultFolder(3)
        if self.Parent is papelera:
            papelera._salir(self)
            self.app.registro.append(("Borrado definitivo", self.EntryID, self.Subject))
            return
        self.Parent._salir(self)
        papelera._entrar(self, nuevo_id=True)
        self._en_linea = False

    def ClearTaskFlag(self):
        self.FlagStatus = 0

    def MarkAsTask(self, cuando):
        self.FlagStatus = 2

    def SaveAs(self, ruta, formato):
        if len(ruta) > 250:
            raise _falla("Error en la operación.")
        with open(ruta, "w", encoding="utf-8") as fh:
            json.dump(self._dict(), fh, ensure_ascii=False, indent=1)

    def _copia_para(self, prefijo):
        r = MailItem(self.app)
        r.Subject = f"{prefijo}: {self.Subject}"
        acc = self.app._cuenta_de_store(self.Parent.Store) if self.Parent is not None else None
        r._cuenta = acc
        cita = (f'<div><div style="border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0cm 0cm 0cm">'
                f'<p class=MsoNormal><a name="_MailOriginal"><b>De:</b> {_html.escape(self.SenderName)} '
                f'&lt;{_html.escape(self.SenderEmailAddress)}&gt;<br><b>Enviado el:</b> '
                f'{self.ReceivedTime.strftime("%d/%m/%Y %H:%M")}<br><b>Asunto:</b> {_html.escape(self.Subject)}'
                f'</a></p></div></div>')
        original = re.search(r"(?is)<body[^>]*>(.*)</body>", self._html or "")
        original = original.group(1) if original else (self._html or "")
        firma = ""
        if acc is not None and self.app._firma_respuesta_automatica(acc.SmtpAddress):
            firma = ('<table><tr><td><a name="_MailAutoSig"></a>'
                     + self.app._firma_cuerpo(acc.SmtpAddress, "Reply-Forward Signature") + "</td></tr></table>")
        r._html = ('<html><head><meta charset="utf-8"></head><body lang=ES-AR><div class=WordSection1>'
                   '<p class=MsoNormal><o:p>&nbsp;</o:p></p>' + firma + cita + original + "</div></body></html>")
        mid = self.PropertyAccessor._p.get(P_MESSAGE_ID)
        if mid:
            r.PropertyAccessor._p[P_IN_REPLY_TO] = mid
            refs = (self.PropertyAccessor._p.get(P_REFERENCES, "") + " " + mid).strip()
            r.PropertyAccessor._p[P_REFERENCES] = refs
        r._en_linea = prefijo == "RE"
        return r

    def Reply(self):
        r = self._copia_para("RE")
        r.Recipients.Add(f'"{self.SenderName}" <{self.SenderEmailAddress}>').Type = 1
        return r

    def ReplyAll(self):
        r = self.Reply()
        propia = (r.SendUsingAccount.SmtpAddress or "").lower() if r.SendUsingAccount else ""
        vistos = {self.SenderEmailAddress.lower()}
        for x in self.Recipients:
            if x.Type in (1, 2) and x.Address.lower() not in vistos and x.Address.lower() != propia:
                vistos.add(x.Address.lower())
                r.Recipients.Add(x.Address).Type = x.Type
        return r

    def Forward(self):
        f = self._copia_para("RV")
        for a in self.Attachments:
            f.Attachments._e.append(Attachment(f, a.FileName, a._datos, a.Type, bool(a.PropertyAccessor._p.get(P_OCULTO))))
        return f

    def Send(self):
        if not self.Recipients.Count:
            raise _falla("Outlook no reconoce uno o más nombres.")
        st = self._store()
        if self.Parent is not None:
            self.Parent._salir(self)
        self.Sent = True
        self.SentOn = _fecha(AHORA)
        self.app.enviados.append(self._dict())
        destino = st.GetDefaultFolder(4 if self.DeferredDeliveryTime else 5)
        destino._entrar(self, nuevo_id=True)

    def _dict(self):
        p = self.PropertyAccessor._p
        cuenta = self._cuenta.SmtpAddress if self._cuenta is not None else None
        return {"asunto": self.Subject, "html": self._html, "body": self._body,
                "destinatarios": [r._dict() for r in self.Recipients],
                "adjuntos": [a._dict() for a in self.Attachments],
                "de": [self.SenderName, self.SenderEmailAddress], "no_leido": bool(self.UnRead),
                "bandera": self.FlagStatus, "enviado": self.Sent, "cuenta_salida": cuenta,
                "diferido": self.DeferredDeliveryTime, "in_reply_to": p.get(P_IN_REPLY_TO),
                "references": p.get(P_REFERENCES)}


class Inspector:
    def __init__(self, item):
        self.CurrentItem = item


# ----------------------------------------------------------------------------------------------- Restrict
_DASL = re.compile(r'"(?P<prop>[^"]+)"\s*(?P<op>LIKE|>=|<=|=|>|<)\s*(?P<val>\'(?:[^\']|\'\')*\'|\d+)', re.I)
_JET = re.compile(r"\[(?P<prop>\w+)\]\s*(?P<op>>=|<=|=|>|<)\s*(?P<val>'(?:[^']|'')*'|\d+)")


def _valor_dasl(it, prop):
    corto = prop.rsplit(":", 1)[-1] if prop.startswith("urn:") else prop
    if corto == "subject":
        return it.Subject or ""
    if corto == "fromname":
        return it.SenderName or ""
    if corto == "fromemail":
        return it.SenderEmailAddress or ""
    if corto == "datereceived":
        return it.ReceivedTime.strftime("%Y-%m-%d %H:%M")
    if corto == "read":
        return 0 if it.UnRead else 1
    if corto == "hasattachment":
        return 1 if it.Attachments.Count else 0
    if prop == P_CLASE:
        return it.MessageClass or ""
    if prop.startswith(PR):
        return it.PropertyAccessor._p.get(prop)
    raise _falla(f"propiedad desconocida en el filtro: {prop}")


def _compara(valor, op, crudo):
    if crudo.startswith("'"):
        obj = crudo[1:-1].replace("''", "'")
    else:
        obj = int(crudo)
    if op.upper() == "LIKE":
        patron = "^" + ".*".join(re.escape(p) for p in obj.split("%")) + "$"
        return re.match(patron, str(valor or ""), re.I | re.S) is not None
    if isinstance(obj, str) and not isinstance(valor, str):
        valor = str(valor)
    if isinstance(obj, str):
        valor, obj = valor.casefold(), obj.casefold()
    return {"=": valor == obj, ">=": valor >= obj, "<=": valor <= obj, ">": valor > obj, "<": valor < obj}[op]


def _filtro(filtro):
    """Una función item -> bool para los filtros que arma la herramienta (DASL con AND/OR, Jet con una condición)."""
    if filtro.startswith("@SQL="):
        cuerpo = filtro[5:]
        if "FlagStatus" in cuerpo or "0x10900003" in cuerpo:
            return lambda it: False           # en Outlook, Restrict por bandera devuelve 0 sin error
        grupos = [g for g in re.split(r"\)\s+AND\s+\(|\s+AND\s+", cuerpo)]

        def pasa(it):
            for g in grupos:
                alternativas = [m.groupdict() for m in _DASL.finditer(g)]
                if not alternativas:
                    raise _falla(f"filtro inválido: {g}")
                if not any(_compara(_valor_dasl(it, a["prop"]), a["op"], a["val"]) for a in alternativas):
                    return False
            return True
        return pasa
    m = _JET.search(filtro)
    if not m:
        raise _falla(f"filtro inválido: {filtro}")
    prop, op, val = m.group("prop"), m.group("op"), m.group("val")

    def pasa_jet(it):
        if prop == "FlagStatus":
            return False
        return _compara(getattr(it, prop, None), op, val)
    return pasa_jet


class Items(_Coleccion):
    def __init__(self, carpeta, elementos=None):
        super().__init__(elementos if elementos is not None else carpeta._items)
        self._carpeta = carpeta

    def Sort(self, prop, desc=False):
        campo = prop.strip("[]")
        self._e.sort(key=lambda it: getattr(it, campo, None) or _fecha(AHORA), reverse=bool(desc))

    def Restrict(self, filtro):
        f = _filtro(filtro)
        return Items(self._carpeta, [it for it in self._e if f(it)])


# ----------------------------------------------------------------------------------------------- carpetas
class Folders(_Coleccion):
    def __init__(self, padre):
        super().__init__()
        self._padre = padre

    def __getitem__(self, nombre):
        for f in self._e:
            if f.Name == nombre:
                return f
        raise _falla(f"No se encuentra la carpeta «{nombre}».")

    def Add(self, nombre):
        for f in self._e:
            if f.Name == nombre:
                raise _falla("No se puede crear la carpeta: ya existe.")
        f = Folder(self._padre.Store, nombre, self._padre)
        self._e.append(f)
        return f


class Folder:
    def __init__(self, store, nombre, padre=None, tipo=0):
        self.Store = store
        self.StoreID = store.StoreID
        self.Name = nombre
        self.Parent = padre
        self.DefaultItemType = tipo
        self.EntryID = store.app._nuevo_id("F")
        self.Folders = Folders(self)
        self._items = []

    @property
    def Items(self):
        return Items(self)

    @property
    def FolderPath(self):
        tramos, f = [], self
        while f is not None:
            tramos.append(f.Name)
            f = f.Parent
        return "\\\\" + "\\".join(reversed(tramos))

    def _entrar(self, it, nuevo_id=False):
        it.Parent = self
        if it.EntryID is None or nuevo_id:
            it.EntryID = self.Store.app._nuevo_id("M")
        self._items.append(it)

    def _salir(self, it):
        self._items.remove(it)

    def _ruta(self):
        tramos, f = [], self
        while f.Parent is not None:
            tramos.append(f.Name)
            f = f.Parent
        return "/".join(reversed(tramos))


class Store:
    def __init__(self, app, nombre, archivo=""):
        self.app = app
        self.DisplayName = nombre
        self.StoreID = app._nuevo_id("S")
        self.FilePath = archivo
        self._raiz = Folder(self, nombre)
        self._por_defecto = {}
        for const, n in CARPETAS_POR_DEFECTO.items():
            f = self._raiz.Folders.Add(n)
            self._por_defecto[const] = f

    def GetRootFolder(self):
        return self._raiz

    def GetDefaultFolder(self, const):
        if const not in self._por_defecto:
            raise _falla("carpeta por defecto desconocida")
        return self._por_defecto[const]

    def _carpeta(self, ruta):
        """La carpeta de `ruta` ('Bandeja de entrada/Proveedores', o una lista de tramos si un nombre lleva '/'),
        creándola si falta."""
        f = self._raiz
        tramos = ruta if isinstance(ruta, (list, tuple)) else ruta.split("/")
        for t in [t for t in tramos if t]:
            try:
                f = f.Folders[t]
            except com_error:
                f = f.Folders.Add(t)
        return f


class Account:
    def __init__(self, smtp, store):
        self.SmtpAddress = smtp
        self.DisplayName = smtp
        self.DeliveryStore = store


class AddressEntry:
    def __init__(self, nombre, direccion, exchange=False):
        self.Name = nombre
        self.Address = "/o=ExchangeLabs/ou=Exchange/cn=Recipients/cn=" + nombre.replace(" ", "") if exchange else direccion
        self._smtp = direccion
        self._exchange = exchange

    def GetExchangeUser(self):
        if not self._exchange:
            return None
        return types.SimpleNamespace(PrimarySmtpAddress=self._smtp)

    def GetContact(self):
        return None if self._exchange else types.SimpleNamespace(Email1Address=self._smtp)


class SyncObject:
    def __init__(self, ns):
        self._ns = ns

    def Start(self):
        self._ns.app.registro.append(("Enviar y recibir",))


class Namespace:
    def __init__(self, app):
        self.app = app
        self.Application = app
        self.Accounts = _Coleccion()
        self.Stores = _Coleccion()
        self.AddressLists = _Coleccion()
        self.SyncObjects = _Coleccion([SyncObject(self)])
        self.DefaultStore = None

    def GetDefaultFolder(self, const):
        return self.DefaultStore.GetDefaultFolder(const)

    def GetItemFromID(self, entry_id, store_id=None):
        for st in self.Stores:
            if store_id and st.StoreID != store_id:
                continue
            encontrado = self.app._buscar_item(st, entry_id)
            if encontrado is not None:
                return encontrado
        raise _falla("No se encuentra el elemento.")

    def SendAndReceive(self, mostrar):
        self.app.registro.append(("Enviar y recibir",))

    def AddStoreEx(self, ruta, tipo):
        st = Store(self.app, os.path.splitext(os.path.basename(ruta))[0], ruta)
        self.Stores._e.append(st)

    def RemoveStore(self, raiz):
        self.Stores._e = [s for s in self.Stores if s.GetRootFolder() is not raiz]

    def OpenSharedItem(self, ruta):
        raise _falla("No se puede abrir el archivo.")


class Application:
    """Outlook.Application simulado. `estado()` da una foto serializable de todo el buzón."""

    def __init__(self, buzon, raiz_firmas):
        self._contador = 0
        self.ns = Namespace(self)
        self.Session = self.ns
        self.Inspectors = _Coleccion()
        self.ventanas = []
        self.enviados = []
        self.registro = []
        self.limite_adjuntos = buzon.get("limite_adjuntos")
        self._buzon = buzon
        self._raiz_firmas = raiz_firmas
        self._nombres = {}
        for c in buzon["cuentas"]:
            st = Store(self, c.get("store") or c["smtp"], c.get("archivo", ""))
            self.ns.Stores._e.append(st)
            self.ns.Accounts._e.append(Account(c["smtp"], st))
            for ruta in c.get("carpetas", []):
                st._carpeta(ruta)
        self.ns.DefaultStore = self.ns.Stores._e[0]
        libretas = {}
        for e in buzon.get("libreta", []):
            libretas.setdefault(e.get("libreta", "Contactos"), []).append(
                AddressEntry(e["nombre"], e["email"], e.get("exchange", False)))
            self._nombres[e["email"].lower()] = e["nombre"]
        for nombre, entradas in libretas.items():
            al = types.SimpleNamespace(Name=nombre, AddressEntries=_Coleccion(entradas))
            self.ns.AddressLists._e.append(al)
        for m in buzon.get("mails", []):
            self._cargar(m)

    # internos
    def _nuevo_id(self, prefijo):
        self._contador += 1
        return f"{prefijo}{self._contador:06d}" + "0" * 40

    def _nombre_de(self, direccion):
        return self._nombres.get((direccion or "").lower())

    def _cuenta_de_store(self, st):
        for acc in self.ns.Accounts:
            if acc.DeliveryStore is st:
                return acc
        return None

    def _buscar_item(self, st, entry_id):
        pila = [st.GetRootFolder()]
        while pila:
            f = pila.pop()
            for it in f._items:
                if it.EntryID == entry_id:
                    return it
            pila.extend(f.Folders)
        return None

    def _cargar(self, m):
        st = next(s for s in self.ns.Stores if s.DisplayName == m.get("store", self.ns.Stores._e[0].DisplayName))
        it = MailItem(self)
        it.Subject = m.get("asunto", "")
        it._html = m.get("html", "")
        if "texto" in m:
            it._body = m["texto"]
        nombre, direccion = m.get("de", ["", ""])
        it.SenderName, it.SenderEmailAddress = nombre, direccion
        it.ReceivedTime = _fecha(m.get("fecha", AHORA))
        it.SentOn = it.ReceivedTime
        it.UnRead = bool(m.get("no_leido", False))
        it.FlagStatus = 2 if m.get("bandera") else 0
        it.Sent = bool(m.get("enviado", True))
        it.Sensitivity = int(m.get("sensitivity", 0))
        it.MessageClass = m.get("clase", "IPM.Note")
        if m.get("clase", "IPM.Note").startswith("REPORT"):
            it.Class = 46
        for tipo, campo in ((1, "para"), (2, "cc"), (3, "cco")):
            for d in m.get(campo, []):
                it.Recipients.Add(d).Type = tipo
        for a in m.get("adjuntos", []):
            datos = a["datos"].encode("utf-8") if isinstance(a.get("datos"), str) else a.get("datos", b"")
            it.Attachments._e.append(Attachment(it, a["nombre"], datos, a.get("tipo", 1), a.get("oculto", False)))
        p = it.PropertyAccessor._p
        p[P_CLASE] = it.MessageClass
        if m.get("message_id"):
            p[P_MESSAGE_ID] = m["message_id"]
        p[P_SUBMIT] = it.ReceivedTime
        p[P_CREACION] = _fecha(m.get("creado", it.ReceivedTime))
        p[P_ENTREGA] = it.ReceivedTime
        p[P_FLAGS] = 1 if not it.UnRead else 0
        p[P_FROM_SMTP] = direccion.lower()
        if m.get("list_unsubscribe"):
            p[P_UNSUB] = m["list_unsubscribe"]
        it._guardado = True
        if m.get("borrador_en_linea"):
            it._en_linea = True
        st._carpeta(m.get("carpeta", "Bandeja de entrada"))._entrar(it)
        if m.get("abierto_en_ventana"):
            self.Inspectors._e.append(Inspector(it))

    def _firma(self, smtp):
        return (self._buzon.get("firmas") or {}).get((smtp or "").lower())

    def _firma_respuesta_automatica(self, smtp):
        f = self._firma(smtp)
        return bool(f and f.get("respuesta_automatica"))

    def _firma_cuerpo(self, smtp, clave="New Signature"):
        f = self._firma(smtp)
        return f["html"] if f else ""

    def _firma_nueva_html(self, smtp):
        f = self._firma(smtp)
        return f["html"] if f else None

    # API pública de Outlook
    def GetNamespace(self, nombre):
        return self.ns

    def CreateItem(self, tipo):
        return MailItem(self)

    def ActiveExplorer(self):
        return None

    # foto
    def estado(self):
        stores = []
        for st in self.ns.Stores:
            carpetas = []
            pila = [(st.GetRootFolder(), "")]
            while pila:
                f, ruta = pila.pop(0)
                for sub in f.Folders:
                    r = f"{ruta}/{sub.Name}" if ruta else sub.Name
                    carpetas.append({"ruta": r, "items": [dict(it._dict(), id=it.EntryID) for it in sub._items]})
                    pila.append((sub, r))
            stores.append({"store": st.DisplayName, "carpetas": carpetas})
        return {"stores": stores, "enviados": self.enviados, "ventanas": [v.Subject for v in self.ventanas],
                "registro": self.registro}


# ------------------------------------------------------------------------------------------------ registro
class _Clave:
    def __init__(self, ruta, nodo):
        self.ruta, self.nodo = ruta, nodo


def _winreg(arbol):
    """Un `winreg` sobre un diccionario: {"HKCU": {"Software": {...: {"valor": x}}}}. Las claves llevan dict; los
    valores, cualquier otra cosa."""
    m = types.ModuleType("winreg")
    m.HKEY_CURRENT_USER, m.HKEY_CLASSES_ROOT, m.HKEY_LOCAL_MACHINE = "HKCU", "HKCR", "HKLM"

    def OpenKey(raiz, ruta, *a, **k):
        nodo = arbol.get(raiz, {})
        for t in [t for t in ruta.split("\\") if t]:
            hijos = {kk.lower(): vv for kk, vv in nodo.items() if isinstance(vv, dict)}
            if t.lower() not in hijos:
                raise FileNotFoundError(2, "El sistema no puede encontrar el archivo especificado")
            nodo = hijos[t.lower()]
        return _Clave(ruta, nodo)

    def QueryValueEx(clave, nombre):
        v = clave.nodo.get(nombre, clave.nodo.get("" if nombre == "" else nombre))
        if v is None or isinstance(v, dict):
            raise FileNotFoundError(2, "El sistema no puede encontrar el archivo especificado")
        return v, 1

    def QueryInfoKey(clave):
        subs = [k for k, v in clave.nodo.items() if isinstance(v, dict)]
        return len(subs), len(clave.nodo) - len(subs), 0

    def EnumKey(clave, i):
        subs = [k for k, v in clave.nodo.items() if isinstance(v, dict)]
        if i >= len(subs):
            raise OSError("no hay más claves")
        return subs[i]

    m.OpenKey, m.QueryValueEx, m.QueryInfoKey, m.EnumKey = OpenKey, QueryValueEx, QueryInfoKey, EnumKey
    m.CloseKey = lambda clave: None
    m.OpenKeyEx = OpenKey
    return m


def _registro_y_firmas(buzon, raiz):
    """Arma el registro simulado y la carpeta de firmas en `raiz` (hace de %APPDATA%)."""
    perfiles = {}
    carpeta = os.path.join(raiz, "Microsoft", "Firmas")
    os.makedirs(carpeta, exist_ok=True)
    for i, (smtp, f) in enumerate(sorted((buzon.get("firmas") or {}).items()), 1):
        nombre = f.get("nombre", f"Firma {i}")
        perfiles[f"{i:032x}"] = {"Email": smtp, "New Signature": nombre,
                                 "Reply-Forward Signature": f.get("nombre_respuesta", nombre)}
        archivos = os.path.join(carpeta, nombre + "_archivos")
        os.makedirs(archivos, exist_ok=True)
        html = f["html"]
        if f.get("logo"):
            with open(os.path.join(archivos, "logo.png"), "wb") as fh:
                fh.write(_png(f["logo"]))
            html = html.replace("LOGO", f"{nombre}_archivos/logo.png")
        f["html"] = html
        with open(os.path.join(carpeta, nombre + ".htm"), "w", encoding="utf-8") as fh:
            fh.write(f'<html><head><meta charset="utf-8"></head><body>{html}</body></html>')
    return {"HKCU": {"Software": {"Microsoft": {"Office": {"16.0": {
        "Outlook": {"Profiles": {"Outlook": {"9375CFF0413111d3B88A00104B2A6676": perfiles}}},
        "Common": {"General": {"Signatures": "Firmas"}}}}}}},
        "HKCR": {"Outlook.Application": {"CurVer": {"": "Outlook.Application.16"}}}}


def _png(lado):
    """Un PNG válido de `lado`x`lado//4` píxeles, sin librerías."""
    import struct
    import zlib
    ancho, alto = int(lado), max(1, int(lado) // 4)
    fila = b"\x00" + b"\x10\x20\x30" * ancho
    datos = zlib.compress(fila * alto)

    def bloque(tipo, contenido):
        return struct.pack(">I", len(contenido)) + tipo + contenido + struct.pack(">I", zlib.crc32(tipo + contenido) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + bloque(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0))
            + bloque(b"IDAT", datos) + bloque(b"IEND", b""))


@contextlib.contextmanager
def instalar(buzon):
    """Reemplaza `win32com.client`, `pythoncom` y `winreg` por los simulados y apunta %APPDATA% a una carpeta
    temporal con las firmas del buzón. Devuelve la `Application`. Al salir deja todo como estaba."""
    buzon = copy.deepcopy(buzon)
    raiz = tempfile.mkdtemp(prefix="outlook_doble_")
    reg = _winreg(_registro_y_firmas(buzon, raiz))
    app = Application(buzon, raiz)

    w32 = types.ModuleType("win32com")
    cliente = types.ModuleType("win32com.client")

    def Dispatch(nombre):
        if nombre != "Outlook.Application":
            raise _falla(f"clase no registrada: {nombre}")
        return app

    class _ConEventos:
        def __init__(self, obj, clase):
            self._obj, self._ev = obj, clase()

        def Start(self):
            self._obj.Start()
            self._ev.OnSyncEnd()

    cliente.Dispatch = Dispatch
    cliente.DispatchWithEvents = lambda obj, clase: _ConEventos(obj, clase)
    w32.client = cliente
    pcom = types.ModuleType("pythoncom")
    pcom.PumpWaitingMessages = lambda: None
    pcom.DISPATCH_PROPERTYPUTREF = 8
    pcom.com_error = com_error
    pywintypes = types.ModuleType("pywintypes")
    pywintypes.com_error = com_error

    nuevos = {"win32com": w32, "win32com.client": cliente, "pythoncom": pcom, "pywintypes": pywintypes, "winreg": reg}
    previos = {k: sys.modules.get(k) for k in nuevos}
    appdata = os.environ.get("APPDATA")
    sys.modules.update(nuevos)
    os.environ["APPDATA"] = raiz
    try:
        yield app
    finally:
        for k, v in previos.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        if appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = appdata
        import shutil
        shutil.rmtree(raiz, ignore_errors=True)


# --------------------------------------------------------------------------------------------- el ejemplo
_FIRMA_ANA = ('<table><tr><td><img src="LOGO" width="120"></td><td><b>Ana Prueba</b><br>Compras<br>'
              'ana@ejemplo.test</td></tr></table>')

BUZON_EJEMPLO = {
    "cuentas": [
        {"smtp": "ana@ejemplo.test", "carpetas": ["Bandeja de entrada/01 Clientes/Planta Norte",
                                                  "Bandeja de entrada/02 Proveedores/Tornillos del Sur",
                                                  ["Bandeja de entrada", "Soporte / IT"]]},
        {"smtp": "ventas@ejemplo.test", "carpetas": ["Bandeja de entrada/Licitaciones"]},
    ],
    "firmas": {"ana@ejemplo.test": {"nombre": "Ana", "html": _FIRMA_ANA, "logo": 400, "respuesta_automatica": False}},
    "libreta": [
        {"nombre": "Pedro Prueba", "email": "pedro@proveedor.test"},
        {"nombre": "Juan Carlos Pérez", "email": "jperez@cliente.test", "libreta": "Libreta global", "exchange": True},
        {"nombre": "Ana Prueba", "email": "ana@ejemplo.test"},
        {"nombre": "Beto Interno", "email": "beto@ejemplo.test"},
    ],
    "mails": [
        {"asunto": "Cotización de tornillos M8", "de": ["Pedro Prueba", "pedro@proveedor.test"],
         "para": ["ana@ejemplo.test"], "cc": ["beto@ejemplo.test"], "fecha": "2026-11-27 09:15", "no_leido": True,
         "message_id": "<cot-m8@proveedor.test>",
         "html": "<html><body><p>Hola Ana,</p><p>Te paso la cotización pedida.</p>"
                 "<table><tr><th>Ítem</th><th>Precio</th></tr><tr><td>M8x20</td><td>10</td></tr>"
                 "<tr><td>M8x40</td><td>14</td></tr></table><p>Saludos.</p></body></html>",
         "adjuntos": [{"nombre": "cotizacion.pdf", "datos": "%PDF-1.4 inventado"},
                      {"nombre": "image.png", "datos": "png1"}, {"nombre": "image.png", "datos": "png2"}]},
        {"asunto": "Pedido de visita a planta", "de": ["Juan Carlos Pérez", "jperez@cliente.test"],
         "para": ["ana@ejemplo.test", "ventas@ejemplo.test"], "fecha": "2026-11-26 16:40", "bandera": True,
         "message_id": "<visita@cliente.test>",
         "html": "<html><body><p>¿Pueden venir el martes?</p></body></html>"},
        {"asunto": "Boletín semanal", "de": ["Novedades", "boletin@noticias.test"], "para": ["ana@ejemplo.test"],
         "fecha": "2026-11-25 08:00", "list_unsubscribe": "<mailto:baja@noticias.test>",
         "html": "<html><body><p>Novedades de la semana.</p></body></html>"},
        {"asunto": "Licitación 45/2026", "de": ["Compras Municipio", "compras@municipio.test"],
         "para": ["ventas@ejemplo.test"], "store": "ventas@ejemplo.test", "fecha": "2026-11-27 11:30",
         "no_leido": True, "carpeta": "Bandeja de entrada",
         "html": "<html><body><p>Adjuntamos el pliego.</p></body></html>",
         "adjuntos": [{"nombre": "pliego.pdf", "datos": "%PDF-1.4 pliego"}]},
        {"asunto": "Viejo pedido archivado", "de": ["Juan Carlos Pérez", "jperez@cliente.test"],
         "para": ["ana@ejemplo.test"], "fecha": "2026-10-02 10:00", "carpeta": "Bandeja de entrada/01 Clientes/Planta Norte",
         "html": "<html><body><p>Pedido de octubre.</p></body></html>"},
        {"asunto": "Propuesta enviada", "de": ["Ana Prueba", "ana@ejemplo.test"], "para": ["jperez@cliente.test"],
         "cco": ["ana@ejemplo.test"], "fecha": "2026-11-20 12:00", "carpeta": "Elementos enviados",
         "message_id": "<propuesta@ejemplo.test>", "sensitivity": 2,
         "html": "<html><body><p>Adjunto la propuesta.</p></body></html>"},
        {"asunto": "Informe largo", "de": ["Beto Interno", "beto@ejemplo.test"], "para": ["ana@ejemplo.test"],
         "fecha": "2026-11-24 17:05", "texto": "Informe mensual.\n\n" + "Línea de detalle con datos inventados. " * 140,
         "html": "<html><body><p>Informe mensual.</p></body></html>"},
        {"asunto": "Borrador a medio hacer", "de": ["Ana Prueba", "ana@ejemplo.test"], "para": ["pedro@proveedor.test"],
         "fecha": "2026-11-27 18:00", "carpeta": "Borradores", "enviado": False,
         "html": "<p style='margin:0 0 10px 0'>Texto viejo del borrador.</p><html><body>" + _FIRMA_ANA + "</body></html>",
         "adjuntos": [{"nombre": "plano.pdf", "datos": "%PDF-1.4 plano"}]},
    ],
}
