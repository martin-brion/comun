"""La API para armar el mundo de un escenario: archivos, padrón, lotes, captura, store, y la configuración de los
dobles y los ganchos (diseño §4.3).

El comparador arma el mundo **una vez** por escenario, en una carpeta aparte, y lo copia tal cual a
`<ws>/mundo` antes de correr cada lado: los dos lados leen los mismos bytes. Todo se arma desde código, con
dominios `.test`; en el repo no hay ningún archivo binario. Solo biblioteca estándar: este módulo también se puede
cargar en el hijo (`hijo.cargar("mundo")`).

    def lote_basico(m):                      # un armador: recibe un Mundo
        m.padron("padron_correo.json", personas=[...], dominios_propios=["ejemplo.test"])
        m.lote_pst("lotes/L1.tar", [("Bandeja de entrada", m.mensaje(de="a@ejemplo.test", ...))], lote="L1")
        m.store("store")
        m.imap(cuentas={"archivo": {"clave": "x", "carpetas": {"INBOX": {"uidvalidity": 7, "mensajes": [...]}}}})

`m.final(rel)` es la ruta absoluta que ese archivo va a tener cuando corra el lado (dentro de `<ws>/mundo`). Lo que
hay que calcular con el código del lado (por ejemplo el `hash` del padrón con la función del lado) va con
`m.preparar(codigo)`: corre en el hijo, antes del escenario, con `mundo` = la carpeta del mundo.
"""
import base64
import email.message
import email.policy
import hashlib
import io
import json
import os
import sqlite3
import tarfile

#: El instante fijo del reloj del hijo (diseño §4.2): 2026-01-15T12:00:00Z.
INSTANTE = 1768478400.0
DOMINIO = "ejemplo.test"


def _fusionar(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _fusionar(a[k], v)
        elif isinstance(v, list) and isinstance(a.get(k), list):
            a[k] = a[k] + v
        else:
            a[k] = v
    return a


def hash_canonico(dic):
    """El `hash` del padrón según CONTRATO §5.3: SHA-256 del JSON canónico de lo público menos `hash` y lo que
    empieza con `_`. Para el lado de la casa, mejor `preparar` con su propia función."""
    publico = {k: v for k, v in dic.items() if k != "hash" and not k.startswith("_")}
    texto = json.dumps(publico, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


class Mundo:
    """Un mundo en armado. `raiz` es donde se escribe ahora; `raiz_final`, donde va a estar cuando corra el lado."""

    def __init__(self, raiz, raiz_final=None):
        self.raiz = os.path.abspath(raiz)
        self.raiz_final = os.path.abspath(raiz_final or raiz)
        os.makedirs(self.raiz, exist_ok=True)
        self.dobles = {}
        self.ganchos = []
        self.preparados = []
        self._limite = 0

    # ------------------------------------------------------------------------------------------ rutas
    def ruta(self, rel):
        partes = [p for p in str(rel).replace("\\", "/").split("/") if p]
        if any(p == ".." for p in partes):
            raise ValueError(f"ruta fuera del mundo: {rel!r}")
        return os.path.join(self.raiz, *partes)

    def final(self, rel=""):
        partes = [p for p in str(rel).replace("\\", "/").split("/") if p]
        return os.path.join(self.raiz_final, *partes)

    def carpeta(self, rel):
        os.makedirs(self.ruta(rel), exist_ok=True)
        return self.ruta(rel)

    # -------------------------------------------------------------------------------------- archivos
    def bytes(self, rel, datos):
        ruta = self.ruta(rel)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as fh:
            fh.write(datos)
        return ruta

    def texto(self, rel, contenido):
        return self.bytes(rel, contenido.encode("utf-8"))

    def json(self, rel, obj, indent=1):
        return self.texto(rel, json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=True) + "\n")

    def jsonl(self, rel, filas):
        return self.texto(rel, "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in filas))

    def sqlite(self, rel, sentencias):
        """Un `.sqlite` armado con esas sentencias, en ese orden."""
        ruta = self.ruta(rel)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        if os.path.exists(ruta):
            os.remove(ruta)
        con = sqlite3.connect(ruta)
        try:
            for s in sentencias:
                if isinstance(s, (list, tuple)):
                    con.execute(s[0], s[1])
                else:
                    con.execute(s)
            con.commit()
        finally:
            con.close()
        return ruta

    def tar(self, rel, miembros, formato=tarfile.GNU_FORMAT):
        """Un `.tar` sin comprimir con `[(nombre, bytes)]`, en ese orden, `mtime=0`, `uid=gid=0`, modo 0644."""
        ruta = self.ruta(rel)
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with tarfile.open(ruta, "w", format=formato, encoding="utf-8") as tf:
            for nombre, datos in miembros:
                info = tarfile.TarInfo(name=nombre)
                info.size, info.mtime, info.mode, info.uid, info.gid = len(datos), 0, 0o644, 0, 0
                tf.addfile(info, io.BytesIO(datos))
        return ruta

    # ------------------------------------------------------------------------------------------ correo
    def mensaje(self, de, para, asunto, cuerpo="Hola.", fecha="Thu, 15 Jan 2026 09:00:00 -0300", message_id=True,
                cc=(), cabeceras=None, adjuntos=(), html=None, partes_extra=()):
        """Los bytes de un `.eml` inventado, siempre los mismos para los mismos datos (fronteras fijas).

        `message_id=True` arma uno con la huella del contenido; `None` no pone la cabecera. `adjuntos` =
        `[(nombre, tipo_mime, bytes)]`; `partes_extra` = `[(tipo_mime, bytes, {cabecera: valor})]` (por ejemplo un
        `text/calendar` o una parte `X-Correo-Archivo-Cuerpo`)."""
        msg = email.message.EmailMessage(policy=email.policy.SMTP)
        msg["From"] = de
        msg["To"] = ", ".join([para] if isinstance(para, str) else para)
        if cc:
            msg["Cc"] = ", ".join([cc] if isinstance(cc, str) else cc)
        msg["Subject"] = asunto
        if fecha is not None:
            msg["Date"] = fecha
        for k, v in (cabeceras or {}).items():
            msg[k] = v
        msg.set_content(cuerpo)
        if html is not None:
            msg.add_alternative(html, subtype="html")
        for nombre, tipo, datos in adjuntos:
            principal, _, sub = tipo.partition("/")
            if principal == "message":
                self._mixto(msg)
                adj = email.message.EmailMessage(policy=email.policy.SMTP)
                adj.set_content(email.message_from_bytes(datos, policy=email.policy.SMTP))
                adj["Content-Disposition"] = f'attachment; filename="{nombre}"'
                msg.attach(adj)
            else:
                msg.add_attachment(datos, maintype=principal, subtype=sub, filename=nombre)
        for tipo, datos, cab in partes_extra:
            principal, _, sub = tipo.partition("/")
            self._mixto(msg)
            parte = email.message.EmailMessage(policy=email.policy.SMTP)
            if principal == "text":
                parte.set_content(datos.decode("utf-8"), subtype=sub)
            else:
                parte.set_content(datos, maintype=principal, subtype=sub)
            for k, v in (cab or {}).items():
                parte[k] = v
            msg.attach(parte)
        self._fronteras(msg)
        if message_id:
            semilla = hashlib.sha256(msg.as_bytes()).hexdigest()[:16]
            msg["Message-ID"] = f"<{semilla}@{DOMINIO}>" if message_id is True else message_id
        return msg.as_bytes()

    @staticmethod
    def _mixto(msg):
        if msg.get_content_type() != "multipart/mixed":
            msg.make_mixed()

    def _fronteras(self, msg):
        if msg.is_multipart():
            self._limite += 1
            msg.set_boundary(f"=_frontera_{self._limite:04d}")
            for p in msg.get_payload():
                self._fronteras(p)

    # ----------------------------------------------------------------------------- formatos del contrato
    def padron(self, rel, personas, dominios_propios=(DOMINIO,), listas=(), dobles=None, externas=(), sistema=(),
               generado="2026-01-14T00:00:00+00:00", hash_con=None, extra=None):
        """El padrón (CONTRATO §5.3). `hash_con=("modulo", "funcion")` calcula el `hash` en el hijo con la función
        del lado que corre (recibe el diccionario); sin él, `hash_canonico` de acá."""
        dic = {"generado": generado, "dominios_propios": list(dominios_propios), "personas": list(personas),
               "listas": list(listas), "dobles": dict(dobles or {}), "externas": list(externas),
               "sistema": list(sistema), "overrides": []}
        dic.update(extra or {})
        dic["hash"] = hash_canonico(dic)
        ruta = self.json(rel, dic)
        if hash_con:
            modulo, funcion = hash_con
            self.preparar(
                "import json, importlib, os\n"
                f"ruta = os.path.join(mundo, *{rel!r}.split('/'))\n"
                "with open(ruta, encoding='utf-8') as fh:\n    d = json.load(fh)\n"
                f"d['hash'] = getattr(importlib.import_module({modulo!r}), {funcion!r})(d)\n"
                "with open(ruta, 'w', encoding='utf-8') as fh:\n"
                "    fh.write(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + '\\n')\n")
        return ruta

    @staticmethod
    def _fila(archivo, carpeta, datos):
        cab = email.message_from_bytes(datos, policy=email.policy.compat32)
        mid, fecha = cab.get("Message-ID"), cab.get("Date")
        return {"archivo": archivo, "carpeta": carpeta, "bytes": len(datos), "sha256": hashlib.sha256(datos).hexdigest(),
                "message_id": str(mid) if mid else None, "fecha": str(fecha) if fecha else None}

    def lote_pst(self, rel, mensajes, lote="L1", origen="prueba.pst", generado="2026-01-14T00:00:00+00:00",
                 log=b"", extra=None):
        """Un lote del parser (CONTRATO §5.2): `mensajes` = `[(carpeta, bytes)]`. Primero los cuatro metadatos,
        después los `.eml`."""
        ordenados = sorted(mensajes, key=lambda t: t[0])
        filas, emls = [], []
        for i, (carpeta, datos) in enumerate(ordenados, 1):
            archivo = f"eml/{carpeta}/{i}.eml"
            filas.append(self._fila(archivo, carpeta, datos))
            emls.append((archivo, datos))
        conteo = {}
        for f in filas:
            conteo[f["carpeta"]] = conteo.get(f["carpeta"], 0) + 1
        lote_json = {"lote": lote, "fuente": "pst", "origen": origen, "sha256_origen": "0" * 64,
                     "herramienta": "prueba", "version": "1.0", "opciones": [], "generado": generado,
                     "n_eml": len(filas), "n_errores": 0}
        lote_json.update(extra or {})
        censo = [{"carpeta": c, "n_eml": n} for c, n in sorted(conteo.items())]
        lineas = "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in filas)
        miembros = [("lote.json", json.dumps(lote_json, ensure_ascii=False, indent=1).encode("utf-8")),
                    ("censo_fuente.json", json.dumps(censo, ensure_ascii=False, indent=1).encode("utf-8")),
                    ("mensajes.jsonl", lineas.encode("utf-8")), ("herramienta.log", log)]
        self.tar(rel, miembros + emls)
        return lote_json, filas

    def lote_captura(self, rel, casilla, mensajes, lote="C1", carpeta="INBOX",
                     generado="2026-01-14T00:00:00+00:00"):
        """Un lote de la captura (CONTRATO §5.2): todos los miembros en orden alfabético."""
        archivos, filas = {}, []
        for i, datos in enumerate(mensajes, 1):
            archivo = f"eml/{carpeta}/{i:05d}.eml"
            archivos[archivo] = datos
            filas.append(self._fila(archivo, carpeta, datos))
        lote_json = {"lote": lote, "fuente": "captura", "origen": casilla, "sha256_origen": None,
                     "herramienta": "prueba", "version": "1.0", "opciones": {}, "generado": generado,
                     "n_eml": len(filas), "n_errores": 0}
        archivos["lote.json"] = json.dumps(lote_json).encode("utf-8")
        archivos["censo_fuente.json"] = json.dumps([{"carpeta": carpeta, "n_eml": len(filas)}]).encode("utf-8")
        archivos["mensajes.jsonl"] = "".join(json.dumps(f) + "\n" for f in filas).encode("utf-8")
        archivos["herramienta.log"] = b""
        self.tar(rel, [(n, archivos[n]) for n in sorted(archivos)], formato=tarfile.DEFAULT_FORMAT)
        return lote_json, filas

    def metadatos(self, base_rel, dia, registros):
        """`<base>/meta/AAAAMMDD.jsonl` (CONTRATO §5.9). Una línea que es texto suelto va tal cual (ilegible)."""
        lineas = "".join((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in registros)
        return self.texto(f"{base_rel}/meta/{dia}.jsonl", lineas)

    def store(self, rel="store", areas=("colectivo", "reservado")):
        """Un store vacío (CONTRATO §5.1)."""
        for a in areas:
            self.carpeta(f"{rel}/store/{a}")
        for c in ("_indice", "_vistas", "_cuarentena", "_log"):
            self.carpeta(f"{rel}/{c}")
        return self.ruta(rel)

    def clasificacion(self, rel, dic=None):
        """Una clasificación inventada con las claves de CONTRATO §5.4."""
        dic = dic or {"carpetas": {"no_deseado": ["Correo no deseado"], "eliminados": ["Elementos eliminados"],
                                   "borrador": ["Borradores"], "enviados": ["Elementos enviados"]},
                      "spam": {"spamassassin_umbral": 5.0, "rspamd_umbral": 15.0},
                      "boletin": {"precedence": ["bulk", "list"]}, "dominios_sensibles": ["sensible.test"]}
        return self.json(rel, dic)

    # ---------------------------------------------------------------------------------- dobles y ganchos
    def doble(self, nombre, cfg):
        """Configura un doble (`smb`, `imap`, `clamd`, `smtp`, `transporte`, `equipo`, `programas`, `denegar`,
        `permitir`, `outlook`): se funde con lo que ya había."""
        actual = self.dobles.get(nombre)
        if isinstance(actual, dict) and isinstance(cfg, dict):
            _fusionar(actual, cfg)
        elif isinstance(actual, list) and isinstance(cfg, (list, tuple)):
            actual.extend(cfg)
        else:
            self.dobles[nombre] = cfg if not isinstance(cfg, tuple) else list(cfg)
        return self.dobles[nombre]

    def imap(self, cuentas, uidplus=True, caido=False):
        """La casilla IMAP inventada. Los mensajes pueden venir como bytes: se guardan en base64."""
        cfg = {"uidplus": uidplus, "caido": caido, "cuentas": {}}
        for usuario, c in cuentas.items():
            carpetas = {}
            for nombre, f in (c.get("carpetas") or {}).items():
                msgs = []
                for i, m in enumerate(f.get("mensajes") or (), 1):
                    m = dict(m) if isinstance(m, dict) else {"crudo": m}
                    if isinstance(m.get("crudo"), bytes):
                        m["crudo_b64"] = base64.b64encode(m.pop("crudo")).decode("ascii")
                    m.setdefault("uid", i)
                    msgs.append(m)
                carpetas[nombre] = dict(f, mensajes=msgs)
            cfg["cuentas"][usuario] = {"clave": c.get("clave", ""), "carpetas": carpetas}
        return self.doble("imap", cfg)

    def smb(self, sids=None, dacl=None, no_se_ve=(), fallas=None):
        return self.doble("smb", {"sids": dict(sids or {}), "dacl": dict(dacl or {}), "no_se_ve": list(no_se_ve),
                                  "fallas": dict(fallas or {})})

    def clamd(self, destinos=("127.0.0.1:3310",), caido=False, caidas=0, firmas=None):
        cfg = {"destinos": list(destinos), "caido": caido, "caidas": caidas}
        if firmas is not None:
            cfg["firmas"] = dict(firmas)
        return self.doble("clamd", cfg)

    def transporte(self, *respuestas, defecto=None):
        cfg = {"respuestas": [dict(r) for r in respuestas]}
        if defecto:
            cfg["defecto"] = dict(defecto)
        return self.doble("transporte", cfg)

    def equipo(self, *respuestas, pcs=None, defecto=None):
        cfg = {"respuestas": [dict(r) for r in respuestas], "pcs": dict(pcs or {})}
        if defecto:
            cfg["defecto"] = dict(defecto)
        return self.doble("equipo", cfg)

    def programa(self, nombre, *respuestas):
        return self.doble("programas", {nombre: [dict(r) for r in respuestas]})

    def gancho(self, modulo, nombre, doble=None, valor=None):
        """Al importarse `modulo` en el hijo, `modulo.nombre` pasa a ser el doble `doble` (`equipo.correr`, ...) o
        `valor`."""
        g = {"modulo": modulo, "nombre": nombre}
        if doble is not None:
            g["doble"] = doble
        else:
            g["valor"] = valor
        self.ganchos.append(g)

    def preparar(self, codigo):
        """Código que corre en el hijo antes del escenario (con `mundo` = la carpeta del mundo)."""
        self.preparados.append(codigo)

    def config(self):
        return {"dobles": self.dobles, "ganchos": self.ganchos, "preparar": self.preparados}

    # ----------------------------------------------------------------------------------------- desde datos
    def desde_dict(self, d, armadores=None, escenario=None):
        """Un mundo descrito en datos (para un `--escenarios <json>`):
        `{"archivos": {"<rel>": "texto" | {"b64": ...} | {"json": ...}}, "carpetas": [...], "dobles": {...},
        "ganchos": [...], "preparar": [...], "armadores": ["<nombre>"], "codigo": "<python con m = este mundo>"}`."""
        for rel in d.get("carpetas") or ():
            self.carpeta(rel)
        for rel, v in (d.get("archivos") or {}).items():
            if isinstance(v, str):
                self.texto(rel, v)
            elif "b64" in v:
                self.bytes(rel, base64.b64decode(v["b64"]))
            elif "json" in v:
                self.json(rel, v["json"])
            elif "jsonl" in v:
                self.jsonl(rel, v["jsonl"])
            else:
                raise ValueError(f"archivo del mundo sin contenido reconocible: {rel}")
        for nombre, cfg in (d.get("dobles") or {}).items():
            self.doble(nombre, cfg)
        for g in d.get("ganchos") or ():
            self.ganchos.append(dict(g))
        for c in d.get("preparar") or ():
            self.preparar(c)
        for nombre in d.get("armadores") or ():
            if not armadores or nombre not in armadores:
                raise ValueError(f"armador de mundo desconocido: {nombre}")
            armadores[nombre](self)
        if d.get("codigo"):
            exec(compile(d["codigo"], "<mundo>", "exec"), {"m": self, "escenario": escenario})
        return self
