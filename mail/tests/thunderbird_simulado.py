"""Un Thunderbird simulado que contesta las órdenes del complemento (`complemento/ordenes.js`) sobre un buzón en
memoria. Lo usan las pruebas del adaptador (en el mismo proceso, como transporte) y las del puente (detrás del host,
por native messaging). Solo datos inventados.

Imita lo que Thunderbird hace distinto de Outlook y el adaptador tiene que manejar: los ids cambian al mover, el
asunto de la cabecera llega sin el «Re: », la redacción trae firma y cita armadas por Thunderbird y un Message-ID
repetido no se importa a la misma carpeta.
"""
import base64
import copy
import email
import email.policy
import email.utils
import itertools
import json
import re
from datetime import datetime, timedelta
from email.message import EmailMessage

PERSONA = "persona@ejemplo.test"
FIRMA = "<b>Persona Prueba</b><br>Area de pruebas"


class ErrorSimulado(Exception):
    pass


def _carpeta(id_, cuenta, nombre, ruta, especial=(), padre=None, nivel=1):
    return {"id": id_, "cuenta": cuenta, "nombre": nombre, "ruta": ruta, "especial": list(especial),
            "raiz": nivel == 0, "padre": padre, "nivel": nivel}


def eml(asunto, de="Ana Prueba <ana@ejemplo.test>", para=f"Persona Prueba <{PERSONA}>", cc=None, texto="Hola.\n",
        html=None, adjuntos=(), dias=0, message_id=None, extra=None, sin_message_id=False):
    m = EmailMessage()
    m["From"] = de
    m["To"] = para
    if cc:
        m["Cc"] = cc
    m["Subject"] = asunto
    m["Date"] = email.utils.format_datetime((datetime(2026, 11, 28, 10, 0) - timedelta(days=dias)).astimezone())
    if not sin_message_id:
        m["Message-ID"] = message_id or email.utils.make_msgid(domain="ejemplo.test")
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(texto)
    if html:
        m.add_alternative(html, subtype="html")
    for nombre, datos in adjuntos:
        m.add_attachment(datos, maintype="application", subtype="octet-stream", filename=nombre)
    return m.as_bytes()


class ThunderbirdSimulado:
    def __init__(self):
        self.ids = itertools.count(1)
        self.pestanas = itertools.count(1)
        self.mensajes = {}
        self.redacciones = {}
        self.abiertos = []
        self.llamadas = []
        self.contactos = []
        self.sesion = "s1"              # la del complemento: cambia si Thunderbird se reinicia
        self.no_guarda = False          # compose.saveMessage no devuelve el mensaje guardado
        self.reply_to = []              # el Reply-To que pone la identidad en cada redacción
        self.importar_sin_mid_no_contesta = True   # como Thunderbird 161: importa sin Message-ID y no contesta
        self.cuentas = [
            {"id": "account1", "nombre": PERSONA, "tipo": "pop3", "raiz": "account1://",
             "identidades": [{"id": "id1", "email": PERSONA, "nombre": "Persona Prueba", "cuenta": "account1",
                              "firma": FIRMA, "firma_texto": False, "html": True},
                             {"id": "id2", "email": "ventas@ejemplo.test", "nombre": "Ventas Prueba",
                              "cuenta": "account1", "firma": "Ventas", "firma_texto": False, "html": True}]},
            {"id": "account2", "nombre": "Carpetas locales", "tipo": "none", "raiz": "account2://", "identidades": []},
        ]
        self.predeterminada = "account1"
        self.carpetas = [
            _carpeta("account1://", "account1", "Root", "/", nivel=0),
            _carpeta("account1://Inbox", "account1", "Bandeja de entrada", "/Inbox", ["inbox"], "account1://"),
            _carpeta("account1://Inbox/Proveedores", "account1", "Proveedores", "/Inbox/Proveedores", (),
                     "account1://Inbox", 2),
            _carpeta("account1://Drafts", "account1", "Borradores", "/Drafts", ["drafts"], "account1://"),
            _carpeta("account1://Sent", "account1", "Enviados", "/Sent", ["sent"], "account1://"),
            _carpeta("account1://Trash", "account1", "Papelera", "/Trash", ["trash"], "account1://"),
            _carpeta("account1://Clientes", "account1", "Clientes", "/Clientes", (), "account1://"),
            _carpeta("account2://", "account2", "Root", "/", nivel=0),
            _carpeta("account2://Trash", "account2", "Papelera", "/Trash", ["trash"], "account2://"),
            _carpeta("account2://Unsent Messages", "account2", "Bandeja de salida", "/Unsent Messages", ["outbox"],
                     "account2://"),
            _carpeta("account2://Archivo", "account2", "Archivo", "/Archivo", (), "account2://"),
        ]

    # --- sembrar ---------------------------------------------------------------------------------------------
    def agregar(self, carpeta, datos, leido=False, bandera=False):
        if not any(c["id"] == carpeta for c in self.carpetas):
            raise ErrorSimulado(f"no existe la carpeta {carpeta}")
        mid = str(self._msg(datos).get("Message-ID") or "").strip().strip("<>")
        if mid and any(m["carpeta"] == carpeta and self._mid(m["eml"]) == mid for m in self.mensajes.values()):
            raise ErrorSimulado("la carpeta ya tiene un mensaje con ese Message-ID")
        n = next(self.ids)
        self.mensajes[n] = {"carpeta": carpeta, "eml": datos, "leido": leido, "bandera": bandera}
        return n

    @staticmethod
    def _msg(datos):
        return email.message_from_bytes(datos, policy=email.policy.default)

    def _mid(self, datos):
        return str(self._msg(datos).get("Message-ID") or "").strip().strip("<>")

    def _nodo(self, id_):
        for c in self.carpetas:
            if c["id"] == id_:
                return c
        raise ErrorSimulado(f"no existe la carpeta {id_}")

    def _cabecera(self, n, entero=False):
        m = self.mensajes.get(n)
        if m is None:
            raise ErrorSimulado(f"Message not found: {n}.")
        msg = self._msg(m["eml"])
        asunto = str(msg.get("Subject") or "")
        if not entero:
            asunto = re.sub(r"^\s*re:\s*", "", asunto, flags=re.I)   # así lo guarda la base de Thunderbird
        fecha = email.utils.parsedate_to_datetime(str(msg.get("Date"))) if msg.get("Date") else None
        lista = lambda k: [email.utils.formataddr(p) if p[0] else p[1]
                           for p in email.utils.getaddresses([str(v) for v in msg.get_all(k) or []]) if p[1]]
        c = self._nodo(m["carpeta"])
        return {"id": n, "fecha": fecha.astimezone().isoformat() if fecha else None,
                "autor": str(msg.get("From") or ""), "asunto": asunto, "para": lista("To"), "cc": lista("Cc"),
                "cco": lista("Bcc"), "leido": m["leido"], "bandera": m["bandera"], "message_id": self._mid(m["eml"]),
                "carpeta": {k: c[k] for k in ("id", "cuenta", "nombre", "ruta", "especial", "raiz")},
                "tamano": len(m["eml"]), "externo": False, "sesion": self.sesion}

    def _adjuntos(self, msg):
        out = []
        for i, p in enumerate(msg.walk()):
            if not p.is_multipart() and p.get_filename():
                out.append({"nombre": p.get_filename(), "parte": f"1.{i}", "tipo": p.get_content_type(),
                            "tamano": len(p.get_payload(decode=True) or b""), "disposicion": "attachment", "cid": ""})
        return out

    # --- transporte --------------------------------------------------------------------------------------------
    def llamar(self, orden, args=None, espera=None):
        """La interfaz de transporte que usa el adaptador. Ida y vuelta por JSON, como por el puente."""
        from mail.thunderbird import puente
        args = json.loads(json.dumps(args or {}))
        self.llamadas.append((orden, args))
        try:
            r = self.atender(orden, args)
        except ErrorSimulado as e:
            raise puente.ErrorComplemento(f"thunderbird: {orden}: {e}", "Error") from None
        return json.loads(json.dumps(r))

    def atender(self, orden, args):
        f = getattr(self, "o_" + str(orden), None)
        if f is None:
            raise ErrorSimulado(f"orden desconocida: {orden}")
        return f(**args)

    def pedidos(self, orden):
        return [a for o, a in self.llamadas if o == orden]

    # --- órdenes (las mismas de ordenes.js) ---------------------------------------------------------------------
    def o_ping(self):
        return {"complemento": "0.1.0", "cliente": "161.0", "sesion": "simulada"}

    def o_cuentas(self):
        return {"predeterminada": self.predeterminada, "cuentas": copy.deepcopy(self.cuentas)}

    def o_carpetas(self, cuenta, conteo=False):
        out = []
        for c in self.carpetas:
            if c["cuenta"] == cuenta:
                d = dict(c, total=None, no_leidos=None)
                if conteo and not c["raiz"]:
                    d["total"] = sum(1 for m in self.mensajes.values() if m["carpeta"] == c["id"])
                    d["no_leidos"] = sum(1 for m in self.mensajes.values() if m["carpeta"] == c["id"] and not m["leido"])
                out.append(d)
        return out

    def o_crear_carpeta(self, padre, nombre):
        if "/" in nombre:
            # Thunderbird 161 la crea, pero su id lleva la «/» como separador y la API después no la encuentra.
            raise ErrorSimulado(f"una carpeta con «/» en el nombre no se puede usar después: {nombre!r}")
        p = self._nodo(padre)
        id_ = padre.rstrip("/") + "/" + nombre if not p["raiz"] else padre + nombre
        nodo = _carpeta(id_, p["cuenta"], nombre, (p["ruta"].rstrip("/") + "/" + nombre), (), padre, p["nivel"] + 1)
        self.carpetas.append(nodo)
        return {k: nodo[k] for k in ("id", "cuenta", "nombre", "ruta", "especial", "raiz")}

    def _en(self, carpeta, incluir_sub=False):
        ids = {carpeta}
        if incluir_sub:
            cambio = True
            while cambio:
                cambio = False
                for c in self.carpetas:
                    if c["padre"] in ids and c["id"] not in ids:
                        ids.add(c["id"])
                        cambio = True
        return [n for n, m in self.mensajes.items() if m["carpeta"] in ids]

    def o_listar(self, carpeta, n=20, noLeidos=False):
        cabs = [self._cabecera(i) for i in self._en(carpeta)]
        if noLeidos:
            cabs = [c for c in cabs if not c["leido"]]
        return sorted(cabs, key=lambda c: c["fecha"] or "", reverse=True)[:n]

    def o_consultar(self, consulta, tope=10000, autorContiene=None):
        out = []
        for i in self._en(consulta["folderId"], consulta.get("includeSubFolders")):
            c = self._cabecera(i)
            msg = self._msg(self.mensajes[i]["eml"])
            fecha = email.utils.parsedate_to_datetime(str(msg["Date"])).timestamp() * 1000
            if "subject" in consulta and consulta["subject"] not in c["asunto"]:
                continue
            if "fromDate" in consulta and fecha <= consulta["fromDate"]:
                continue
            if "toDate" in consulta and fecha >= consulta["toDate"]:
                continue
            if "read" in consulta and c["leido"] != consulta["read"]:
                continue
            if consulta.get("attachment") and not self._adjuntos(msg):
                continue
            if "flagged" in consulta and c["bandera"] != consulta["flagged"]:
                continue
            if autorContiene and autorContiene.lower() not in c["autor"].lower():
                continue
            out.append(c)
            if len(out) >= tope:
                return {"mensajes": out, "truncado": True}
        return {"mensajes": out, "truncado": False}

    def o_detalles_lista(self, ids):
        return {i: {"adjuntos": len(self._adjuntos(self._msg(self.mensajes[i]["eml"]))),
                    "asunto": self._cabecera(i, entero=True)["asunto"]} for i in ids}

    def o_mensaje(self, id, entero=False):
        return self._cabecera(id, entero)

    def o_leer(self, id):
        c = self._cabecera(id, entero=True)
        msg = self._msg(self.mensajes[id]["eml"])
        texto = msg.get_body(preferencelist=("plain",))
        html = msg.get_body(preferencelist=("html",))
        return {"cabecera": c, "message_id": str(msg.get("Message-ID") or ""),
                "en_respuesta_a": str(msg.get("In-Reply-To") or ""), "referencias": str(msg.get("References") or ""),
                "texto": texto.get_content() if texto is not None else re.sub(r"<[^>]+>", "", html.get_content()),
                "html": html.get_content() if html is not None else "", "adjuntos": self._adjuntos(msg)}

    def o_crudo(self, id):
        if id not in self.mensajes:
            raise ErrorSimulado(f"Message not found: {id}.")
        return {"b64": base64.b64encode(b"X-Mozilla-Status: 0001\r\n" + self.mensajes[id]["eml"]).decode()}

    def o_adjunto(self, id, parte):
        msg = self._msg(self.mensajes[id]["eml"])
        for i, p in enumerate(msg.walk()):
            if f"1.{i}" == parte:
                return {"nombre": p.get_filename(), "b64": base64.b64encode(p.get_payload(decode=True)).decode()}
        raise ErrorSimulado(f"no hay parte {parte}")

    def o_libretas(self, buscar):
        return [{"libreta": lib, "vcard": v} for lib, v in self.contactos if buscar.lower() in v.lower()]

    def o_actualizar_mensaje(self, id, cambios):
        m = self.mensajes[id]
        if "read" in cambios:
            m["leido"] = bool(cambios["read"])
        if "flagged" in cambios:
            m["bandera"] = bool(cambios["flagged"])
        return self._cabecera(id)

    def o_mover(self, ids, carpeta):
        self._nodo(carpeta)
        out = []
        for i in ids:
            m = self.mensajes.pop(i)
            nuevo = next(self.ids)
            self.mensajes[nuevo] = dict(m, carpeta=carpeta)
            out.append({"origen": i, "nuevo": nuevo})
        return out

    def o_importar(self, carpeta, b64, propiedades=None):
        datos = base64.b64decode(b64)
        n = self.agregar(carpeta, datos, leido=bool((propiedades or {}).get("read")))
        if self.importar_sin_mid_no_contesta and not self._msg(datos).get("Message-ID"):
            # Como Thunderbird 161 real: lo importa, pero `messages.import` nunca contesta.
            from mail.thunderbird import puente
            raise puente.ErrorComplemento("thunderbird: importar: el complemento no contestó «importar» en 15 s",
                                          "Tiempo")
        return self._cabecera(n)

    # --- redacción ---------------------------------------------------------------------------------------------
    def _identidad(self, id_=None, cuenta=None):
        for a in self.cuentas:
            for i in a["identidades"]:
                if (id_ and i["id"] == id_) or (not id_ and a["id"] == (cuenta or self.predeterminada)):
                    return i
        return self.cuentas[0]["identidades"][0]

    def o_redactar(self, tipo, id=None, detalles=None):
        detalles = detalles or {}
        firma = f'<div class="moz-signature">-- <br>{FIRMA}</div>'
        original = self._cabecera(id, entero=True) if id else None
        ident = self._identidad(detalles.get("identityId"), original["carpeta"]["cuenta"] if original else None)
        d = {"identityId": ident["id"], "from": f"{ident['nombre']} <{ident['email']}>", "to": [], "cc": [],
             "bcc": [], "replyTo": list(self.reply_to), "subject": "", "plainTextBody": "", "isPlainText": False,
             "type": "new", "relatedMessageId": id}
        adjuntos = []
        if tipo == "nuevo":
            cuerpo = "<p><br></p>" + firma
        elif tipo in ("responder", "responder_todos"):
            d["type"] = "reply"
            # Como Thunderbird: la respuesta va al Reply-To del original, si lo trae; si no, a quien lo mandó.
            responder_a = self._msg(self.mensajes[id]["eml"]).get_all("Reply-To") or []
            d["to"] = [email.utils.formataddr(x) if x[0] else x[1]
                       for x in email.utils.getaddresses([str(v) for v in responder_a]) if x[1]] or [original["autor"]]
            if tipo == "responder_todos":
                d["cc"] = [x for x in original["para"] + original["cc"] if ident["email"] not in x]
            d["subject"] = "Re: " + re.sub(r"^\s*re:\s*", "", original["asunto"], flags=re.I)
            texto = self.o_leer(id)["texto"]
            cuerpo = (f'<div class="moz-cite-prefix">{original["autor"]} escribió:<br></div>'
                      f'<blockquote type="cite"><pre>{texto}</pre></blockquote><p><br></p>{firma}')
        elif tipo == "reenviar":
            d["type"] = "forward"
            d["subject"] = "Fwd: " + original["asunto"]
            msg = self._msg(self.mensajes[id]["eml"])
            adjuntos = [(p.get_filename(), p.get_payload(decode=True)) for p in msg.walk()
                        if not p.is_multipart() and p.get_filename()]
            cuerpo = (f'<p><br></p>{firma}<div class="moz-forward-container">-------- Mensaje reenviado --------'
                      f'<br>{self.o_leer(id)["texto"]}</div>')
        else:
            raise ErrorSimulado(f"tipo de redacción desconocido: {tipo}")
        for k in ("to", "cc", "bcc", "replyTo"):
            if k in detalles:
                d[k] = list(detalles[k])
        if "subject" in detalles:
            d["subject"] = detalles["subject"]
        d["body"] = f'<!DOCTYPE html><html><head></head><body>{cuerpo}</body></html>'
        p = next(self.pestanas)
        self.redacciones[p] = {"detalles": d, "tipo": tipo, "original": original, "adjuntos": adjuntos}
        # Lo que suma el complemento (`cabecerasDelRelacionado`): las cabeceras del hilo del mensaje relacionado.
        planos = dict(d, relatedHeaders=self._hilo_original(id) if original else None)
        return {"pestana": p, "ventana": 100 + p, "detalles": planos}

    def _hilo_original(self, id_):
        msg = self._msg(self.mensajes[id_]["eml"])
        return {"messageId": str(msg.get("Message-ID") or ""), "inReplyTo": str(msg.get("In-Reply-To") or ""),
                "references": str(msg.get("References") or "")}

    def _hilo_de_respuesta(self, id_):
        """In-Reply-To y References de una respuesta, como los arma Thunderbird: el Message-ID del respondido, y sus
        References (o su In-Reply-To, si no trae References) más su Message-ID."""
        h = self._hilo_original(id_)
        mid = h["messageId"].strip()
        previas = re.findall(r"<[^<>\s]+>", h["references"]) or re.findall(r"<[^<>\s]+>", h["inReplyTo"])[:1]
        refs = [x for x in previas if x != mid] + ([mid] if mid else [])
        return mid, " ".join(refs)

    def o_guardar_redaccion(self, pestana, detalles=None, adjuntos=None, cerrar=False):
        r = self.redacciones[pestana]
        if self.no_guarda:
            return {"borrador": None}
        d = r["detalles"]
        d.update(detalles or {})
        ident = self._identidad(d["identityId"])
        m = EmailMessage()
        m["From"] = f"{ident['nombre']} <{ident['email']}>"
        if d["to"]:
            m["To"] = ", ".join(d["to"])
        if d["cc"]:
            m["Cc"] = ", ".join(d["cc"])
        if d["bcc"]:
            m["Bcc"] = ", ".join(d["bcc"])
        m["Subject"] = d["subject"]
        m["Message-ID"] = email.utils.make_msgid(domain="ejemplo.test")
        m["Date"] = email.utils.format_datetime(datetime(2026, 11, 28, 12, 0).astimezone())
        if d.get("replyTo"):
            m["Reply-To"] = ", ".join(d["replyTo"])
        if r["original"] and r["tipo"] == "reenviar":
            # Como Thunderbird 161 (medido en real): un reenvío guarda el Message-ID del reenviado en las dos.
            mid = self._hilo_original(r["original"]["id"])["messageId"].strip()
            if mid:
                m["In-Reply-To"] = m["References"] = mid
        elif r["original"]:
            mid, refs = self._hilo_de_respuesta(r["original"]["id"])
            if mid:
                m["In-Reply-To"] = mid
            if refs:
                m["References"] = refs
        m["X-Mozilla-Draft-Info"] = "internal/draft; vcard=0; receipt=0; DSN=0; uuencode=0"
        m["X-Identity-Key"] = ident["id"]
        if d.get("isPlainText"):
            m.set_content(d.get("plainTextBody") or "")
        else:
            m.set_content(d["body"], subtype="html")
        for nombre, datos in r["adjuntos"] + [(a["nombre"], base64.b64decode(a["b64"])) for a in adjuntos or []]:
            m.add_attachment(datos, maintype="application", subtype="octet-stream", filename=nombre)
        cuenta = next(a["id"] for a in self.cuentas if any(i["id"] == ident["id"] for i in a["identidades"]))
        borradores = next(c["id"] for c in self.carpetas if c["cuenta"] == cuenta and "drafts" in c["especial"])
        n = self.agregar(borradores, m.as_bytes(), leido=True)
        if cerrar:
            del self.redacciones[pestana]
        else:
            r["borrador"] = n            # la ventana queda atada al borrador que guardó
        return {"borrador": self._cabecera(n)}

    def o_descartar_redaccion(self, pestana):
        self.redacciones.pop(pestana, None)
        return True

    def o_redacciones(self):
        return [{"pestana": p, "ventana": 100 + p, "asunto": r["detalles"]["subject"], "tipo": r["detalles"]["type"],
                 "relacionado": r["detalles"].get("relatedMessageId"),
                 "borrador": r.get("borrador") or (r["detalles"].get("relatedMessageId")
                                                   if r["detalles"]["type"] == "draft" else None)}
                for p, r in self.redacciones.items()]

    def abrir_borrador_en_ventana(self, n):
        """Lo que hace la persona con doble clic en Borradores: una redacción de tipo «draft» sobre ese mensaje."""
        c = self._cabecera(n, entero=True)
        p = next(self.pestanas)
        self.redacciones[p] = {"detalles": {"subject": c["asunto"], "type": "draft", "relatedMessageId": n},
                               "tipo": "draft", "original": None, "adjuntos": []}
        return p

    def o_abrir(self, id):
        self._cabecera(id)
        self.abiertos.append(id)
        return {"pestana": 7}

    # --- utilidades de las pruebas -----------------------------------------------------------------------------
    def en_carpeta(self, carpeta):
        return {n: self._msg(m["eml"]) for n, m in self.mensajes.items() if m["carpeta"] == carpeta}


class ComplementoPorNativeMessaging:
    """El simulado hablando como el complemento: lee pedidos del host (con trozos) y le contesta."""

    def __init__(self, tb):
        self.tb = tb
        self.trozos = {}
        self.pedidos = 0
        self.partidos = []          # las órdenes que llegaron en trozos

    def recibir(self, m):
        if m.get("tipo") == "hola":
            return None
        if "trozo" in m:
            self.trozos[m["id"]] = self.trozos.get(m["id"], "") + m["trozo"]
            if not m["fin"]:
                return None
            pedido = json.loads(self.trozos.pop(m["id"]))
            self.partidos.append(pedido["orden"])
            pedido["id"] = m["id"]
        else:
            pedido = m
        self.pedidos += 1
        try:
            r = self.tb.atender(pedido["orden"], pedido.get("args") or {})
            return {"id": pedido["id"], "ok": True, "resultado": json.loads(json.dumps(r))}
        except ErrorSimulado as e:
            return {"id": pedido["id"], "ok": False, "tipo": "Error", "error": str(e)}
