"""Adaptador de Thunderbird (CONTRATO §7.2): la interfaz común sobre el puente y el complemento.

Devuelve los mismos diccionarios que el de Outlook (§3), así la línea de comandos imprime igual para los dos. Lo que
Thunderbird no puede hacer sale con `NoSoportado` (código 3): enviar, `actualizar` y la entrega diferida.

Decisiones propias de este cliente, cada una con su porqué en el comentario que la resuelve:

- **El id** es `<número>.<huella>`: el número es el id de la API (vale mientras Thunderbird no se reinicie) y la
  huella son 8 hex del SHA-1 de la sesión del complemento, ese número, la carpeta y el `Message-ID`. Después de un
  reinicio el número puede apuntar a otro mail, o a otra copia del mismo en otra carpeta: la huella no coincide y el
  comando se niega, en vez de mover o borrar el equivocado. Dos mails sin `Message-ID` no comparten huella.
- **Las carpetas** se nombran como en Outlook (alias o ruta con `/`). Una ruta suelta se busca debajo de la bandeja de
  entrada (como en Outlook) y en la raíz de la casilla (donde Thunderbird suele tener las carpetas propias); si
  aparece en las dos, se pide la ruta completa. `raiz` (o `/`) es la raíz de la casilla.
- **`mover` sin `--cuenta`** queda en la casilla del mail (Outlook usa la casilla principal): un mail de otra cuenta
  no cruza de cuenta sin pedirlo.
- **Los borradores** los arma Thunderbird en su ventana de redacción (firma, cita y cabeceras del hilo); el texto
  propio va arriba y se guarda con `compose.saveMessage`. Con `--draft` la ventana se cierra al guardar.
- **Cambiar un borrador** es reescribir su `.eml`, importarlo a Borradores y mandar el viejo a la Papelera
  (`borrador.py`): la API no edita un borrador en el lugar. Es también el camino de In-Reply-To y References cuando
  una política los cambia al armar (`_escribir_hilo`): la API de redacción no deja escribirlos.
- **`arbol` y `huellas`** (lo que en Outlook es `propio`): el censo de carpetas y la huella de cada mail, con el
  formato de Outlook (CONTRATO §3.1). Las huellas se calculan en Python sobre el mail crudo (`getRaw`), con las
  mismas reglas que usa el archivo de correo sobre un `.eml` (`mail.huella_eml`): lo que Thunderbird sabe de cada
  mail (la carpeta y la marca de leído) se suma desde afuera.
- **`importar`** (CONTRATO §2.6): un árbol de `.eml` a las carpetas de la casilla. Thunderbird no importa un mail cuyo
  `Message-ID` ya está en la carpeta, y a los que no tienen les inventa uno: el adaptador decide antes qué entra (por
  `Message-ID`, o por asunto, fecha y remitente) y relee el conteo de cada carpeta al final.
"""
import base64
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, time as dtime
from email.parser import BytesParser
from email.policy import compat32
from email.utils import parseaddr

from .. import huella_eml, politicas
from ..adaptador import Adaptador as _Base, leer_arbol_eml
from ..huellas import asunto_sha1
from ..texto import _direcciones, _lista, texto_a_html
from . import borrador as B
from . import puente

SIN_ENVIO = "el complemento no tiene permiso para enviar: la persona manda el borrador desde Thunderbird"
SIN_ACTUALIZAR = ("la API de complementos de Thunderbird no tiene cómo pedirle que baje el correo: lo baja "
                  "Thunderbird solo, según la configuración de cada cuenta")
SIN_DIFERIR = "Thunderbird no tiene entrega diferida"
TOPE_BUSQUEDA = 10000

_ALIAS = {
    "inbox": "inbox", "bandeja": "inbox", "entrada": "inbox", "bandeja de entrada": "inbox",
    "enviados": "sent", "sent": "sent",
    "borradores": "drafts", "drafts": "drafts",
    "eliminados": "trash", "papelera": "trash", "deleted": "trash", "trash": "trash",
    "salida": "outbox", "outbox": "outbox", "bandeja de salida": "outbox",
    "junk": "junk", "spam": "junk", "no deseado": "junk", "correo electrónico no deseado": "junk",
    "plantillas": "templates", "templates": "templates",
    "archivo": "archives", "archivos": "archives", "archives": "archives",
}
_RAIZ = {"raiz", "raíz", "/"}


class CarpetaInexistente(LookupError):
    """La carpeta pedida no está en esa casilla."""


class _NoQuedo(RuntimeError):
    """Lo releído de un borrador reescrito no es lo que se armó."""


def _huella(cab):
    """8 hex del SHA-1 de dónde está el mail y en qué sesión: la sesión del complemento (cambia al reiniciar
    Thunderbird), el número de la API, la carpeta y el `Message-ID`."""
    clave = json.dumps([cab.get("sesion") or "", cab.get("id"), (cab.get("carpeta") or {}).get("id") or "",
                        cab.get("message_id") or ""])
    return hashlib.sha1(clave.encode("utf-8")).hexdigest()[:8]


def id_de(cab):
    """El id que imprime la CLI: `<id de la API>.<huella>`."""
    return f"{cab['id']}.{_huella(cab)}"


def _fecha_local(iso):
    if not iso:
        return "?"
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return "?"
    if d.tzinfo is not None:
        d = d.astimezone()
    return d.strftime("%Y-%m-%d %H:%M")


def _ms(dia, fin=False):
    """`AAAA-MM-DD` en hora local → milisegundos desde 1970, con un margen de 1 ms hacia afuera (la API dice
    «después de» y «antes de»; el filtro exacto se repite sobre la fecha local)."""
    d = date.fromisoformat(str(dia)[:10])
    t = datetime.combine(d, dtime(23, 59, 59, 999000) if fin else dtime.min)
    return int(t.timestamp() * 1000) + (1 if fin else -1)


def _nombre(mailbox):
    nombre, direccion = parseaddr(mailbox or "")
    return nombre or direccion or (mailbox or "")


def _nombre_archivo(nombre):
    limpio = re.sub(r'[\\/:*?"<>|\r\n]+', "_", os.path.basename(nombre or "") or "adjunto").strip(". ")
    return limpio or "adjunto"


def _vcard(texto):
    """(nombre, [emails]) de una vCard: FN (o N) y los EMAIL, el preferido primero."""
    lineas = []
    for linea in (texto or "").replace("\r\n", "\n").split("\n"):
        if linea[:1] in (" ", "\t") and lineas:
            lineas[-1] += linea[1:]
        else:
            lineas.append(linea)
    fn, n, preferidos, otros = "", "", [], []
    for linea in lineas:
        if ":" not in linea:
            continue
        clave, valor = linea.split(":", 1)
        propiedad = clave.split(";")[0].split(".")[-1].upper()
        valor = valor.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\\\", "\\").strip()
        if propiedad == "FN":
            fn = valor
        elif propiedad == "N":
            partes = linea.split(":", 1)[1].split(";")
            n = " ".join(p.strip() for p in (partes[1:2] + partes[:1]) if p.strip())
        elif propiedad == "EMAIL" and valor:
            (preferidos if "PREF=1" in clave.upper() else otros).append(valor)
    return fn or n, preferidos + otros


def _hijos(arbol, padre_id):
    return [c for c in arbol if c.get("padre") == padre_id]


def _especial(arbol, uso):
    candidatas = [c for c in arbol if uso in (c.get("especial") or [])]
    return min(candidatas, key=lambda c: c.get("nivel", 0)) if candidatas else None


def _bajar(arbol, base, tramos):
    """Desciende por nombre, sin mayúsculas. Greedy como en Outlook: una carpeta puede llevar '/' en el nombre."""
    actual, i = base, 0
    while i < len(tramos):
        for j in range(len(tramos), i, -1):
            buscado = "/".join(tramos[i:j]).strip().lower()
            hijo = next((h for h in _hijos(arbol, actual["id"]) if (h["nombre"] or "").strip().lower() == buscado),
                        None)
            if hijo is not None:
                actual, i = hijo, j
                break
        else:
            return None
    return actual


def _etiqueta(nodo):
    """El nombre con que se muestra una carpeta en una ruta: la raíz de la casilla es `raiz` (la API la llama
    «Root»), que es también como se la pide."""
    return "raiz" if nodo.get("nivel") == 0 else nodo["nombre"]


def _ruta_desde(arbol, nodo, base):
    """Los nombres de `base` (excluida) a `nodo`, con '/'. None si `nodo` no cuelga de `base`."""
    por_id = {c["id"]: c for c in arbol}
    tramos, actual = [], nodo
    while actual is not None and actual["id"] != base["id"]:
        tramos.append(actual["nombre"])
        actual = por_id.get(actual.get("padre"))
    if actual is None:
        return None
    return "/".join(reversed(tramos))


def _ruta_larga(ruta):
    ruta = os.path.abspath(ruta)
    if os.name == "nt" and len(ruta) >= 260 and not ruta.startswith("\\\\?\\"):
        return "\\\\?\\" + ruta
    return ruta


# Las carpetas cuyos mails todavía no se mandaron: `unsent` de la huella y `sent` en falso (en Outlook lo marca el
# mensaje; en Thunderbird, la carpeta donde está).
_SIN_ENVIAR = {"drafts", "outbox"}
_TODO = 10 ** 9
PROGRESO_CADA = 250        # items entre un aviso de progreso y el siguiente
REINTENTOS_CONTEO = 5      # veces que se relee el conteo de una carpeta antes de dar la diferencia por cierta
ESPERA_CONTEO = 0.5        # segundos entre una relectura y la siguiente
ESPERA_SIN_MID = 15        # segundos que se espera a `importar` un mail sin Message-ID: Thunderbird lo importa pero
                           # no contesta (compara el Message-ID que inventa con el vacío); después se relee la carpeta
BARRA_EN_NOMBRE = "∕"  # «∕»: Thunderbird separa las carpetas de una ruta con «/», y una carpeta con «/» en el
                           # nombre se crea pero después no se encuentra (medido en Thunderbird 161 real)


def nombre_en_cliente(nombre):
    """El nombre con que una carpeta del árbol queda en Thunderbird: igual, salvo «/» → «∕» (CONTRATO §2.6)."""
    return nombre.replace("/", BARRA_EN_NOMBRE)


def _recorrido(arbol, base):
    """[(niveles, nodo)] de todo lo que cuelga de `base` (excluido), en el orden del árbol y sin tope de profundidad.
    `niveles` son los nombres desde `base`."""
    out = []
    pila = [((), h) for h in reversed(_hijos(arbol, base["id"]))]
    while pila:
        niveles, nodo = pila.pop()
        niveles = niveles + (nodo["nombre"],)
        out.append((list(niveles), nodo))
        pila.extend((niveles, h) for h in reversed(_hijos(arbol, nodo["id"])))
    return out


class _Censo:
    """`arbol` y `huellas` de Thunderbird, con las claves y la forma de `mail.outlook.lectura` (CONTRATO §3.1). Lo
    que Outlook mira por COM acá sale de la API de complementos (carpetas con su conteo, lista de mails y mail crudo)
    y de `mail.huella_eml`. Es solo lectura: no marca nada como leído ni mueve nada."""

    def __init__(self, adaptador):
        self._ad = adaptador

    def _nodos(self, cuenta):
        """El árbol de la casilla, pedido de nuevo (un censo no usa el que el adaptador guardó) y con conteos."""
        return self._ad._llamar("carpetas", cuenta=cuenta["id"], conteo=True)

    def arbol(self, cuenta=None, todas=False, clases=False, hasta=None, pst=None, casilla=None):
        """El censo de una casilla (o de todas con `todas`): `[{store, smtp, archivo, bytes, hasta_utc, carpetas:
        [{ruta, n, tipo}]}]`, con todas las carpetas desde la raíz. En Thunderbird `archivo` es "" y `bytes` None (no
        hay un archivo de datos por casilla que medir), y `tipo` es siempre `correo`: sus carpetas solo guardan mail."""
        if pst or casilla:
            self._ad._no("arbol --pst", "Thunderbird no tiene archivos de datos que montar")
        if clases:
            self._ad._no("arbol --clases", "la clase de cada mail hay que leerla del mail: está en `huellas`")
        if hasta:
            self._ad._no("arbol --hasta", "Thunderbird no guarda cuándo entró cada mail")
        cuentas = list(self._ad._todas()["cuentas"]) if todas else [self._ad._cuenta(cuenta)]
        out = []
        for a in cuentas:
            nodos = self._nodos(a)
            raiz = next(c for c in nodos if c.get("nivel") == 0)
            filas = []
            for niveles, f in _recorrido(nodos, raiz):
                n = f.get("total")
                filas.append({"ruta": "/".join(niveles), "n": n,
                              "tipo": "correo" if n is not None else "error: sin conteo"})
            out.append({"store": a["nombre"], "smtp": self._ad._smtp(a), "archivo": "", "bytes": None,
                        "hasta_utc": hasta, "carpetas": filas})
        return out

    @staticmethod
    def arbol_diff(antes, despues):
        """Lo mismo que el de Outlook: lo que falta, sobra o cambió de conteo entre dos censos."""
        from ..outlook import lectura
        return lectura.arbol_diff(antes, despues)

    def huellas(self, pst=None, store=None, raiz=None, ns=None, progreso=None):
        """La huella de cada mail de una casilla (`store`: su dirección o su nombre), desde la raíz o desde `raiz`
        (los nombres de carpeta, un nivel por elemento):

        `{store, archivo, montado_por_huellas, raiz, carpetas: [{niveles, ruta, n, tipo, por_defecto}], items,
        errores}`, con las filas de `mail.huella_eml.huella_item`. `por_defecto` es toda carpeta con un uso especial
        en Thunderbird (entrada, enviados, borradores, papelera, no deseado, salida, plantillas, archivo)."""
        if pst:
            self._ad._no("huellas --pst", "Thunderbird no tiene archivos de datos que montar")
        if not store:
            raise ValueError("huellas: pasá la casilla (store); un archivo PST es de Outlook")
        a = self._ad._cuenta(store)
        nodos = self._nodos(a)
        base = next(c for c in nodos if c.get("nivel") == 0)
        for nombre in raiz or ():
            base = next((h for h in _hijos(nodos, base["id"]) if h["nombre"] == nombre), None)
            if base is None:
                raise ValueError(f"no existe la carpeta {nombre!r} bajo la raíz pedida")
        carpetas, items, errores = [], [], []
        for niveles, f in _recorrido(nodos, base):
            especial = set(f.get("especial") or ())
            carpetas.append({"niveles": niveles, "ruta": "/".join(niveles), "n": f.get("total"),
                             "tipo": "correo", "por_defecto": bool(especial)})
            sin_enviar = bool(especial & _SIN_ENVIAR)
            try:
                cabs = sorted(self._ad._llamar("listar", carpeta=f["id"], n=_TODO), key=lambda c: c["id"])
            except puente.PuenteAusente:
                raise
            except Exception as e:
                errores.append({"carpeta": niveles, "error": f"{type(e).__name__}: {e}"[:200]})
                continue
            if f.get("total") is not None and f["total"] != len(cabs):
                errores.append({"carpeta": niveles, "error": f"el conteo de la carpeta dice {f['total']} mails y la "
                                                              f"lista trajo {len(cabs)}"})
            for i, cab in enumerate(cabs, 1):
                try:
                    datos = base64.b64decode(self._ad._llamar("crudo", id=cab["id"])["b64"])
                    items.append(huella_eml.huella_item(datos, niveles, leido=bool(cab.get("leido")),
                                                        sent=not sin_enviar, unsent=sin_enviar))
                except puente.PuenteAusente:
                    raise
                except Exception as e:
                    errores.append({"carpeta": niveles, "indice": i, "error": f"{type(e).__name__}: {e}"[:200]})
                if progreso and items and len(items) % PROGRESO_CADA == 0:
                    progreso(len(items))
        return {"store": a["nombre"], "archivo": "", "montado_por_huellas": False, "raiz": list(raiz or []),
                "carpetas": carpetas, "items": items, "errores": errores}


class Adaptador(_Base):
    nombre = "thunderbird"
    formato_mail = "eml"
    capacidades = {
        "lectura": True, "cambios": True, "borradores": True,
        "actualizar": "no: " + SIN_ACTUALIZAR,
        "gal": "libretas de Thunderbird",
        "editar_en_el_lugar": "no: guarda un borrador nuevo y manda el viejo a la Papelera",
        "envio": "no: el complemento no tiene ese permiso",
        "tablas": True,
        "guardar_mail": ".eml",
        "propio": "arbol y huellas (el censo de carpetas y la huella de cada mail)",
        "importar": "un árbol de .eml: ensayo por defecto; con --aplicar crea carpetas e importa sin duplicar",
    }

    def __init__(self, carpeta=None, transporte=None, espera=None):
        """`carpeta`: la de la instalación del puente (default `MAIL_THUNDERBIRD_DIR` o `%LOCALAPPDATA%`).
        `transporte`: cualquier objeto con `llamar(orden, args, espera=None)` (las pruebas pasan un complemento
        simulado)."""
        self._t = transporte if transporte is not None else puente.Cliente(carpeta, espera=espera or puente.ESPERA)
        self._datos_cuentas = None
        self._arboles = {}

    def _llamar(self, orden, espera=None, **args):
        return self._t.llamar(orden, args, espera=espera)

    def propio(self, que):
        """Lo propio de este cliente: `arbol` y `huellas`, con el formato de Outlook. `marcas`, `favorito` y las
        verificaciones del logo de la firma son de Outlook."""
        if que in ("arbol", "huellas"):
            return _Censo(self)
        self._no(que, "es propio de Outlook")

    # --- casillas y carpetas ---------------------------------------------------------------------------------
    def _todas(self):
        if self._datos_cuentas is None:
            self._datos_cuentas = self._llamar("cuentas")
        return self._datos_cuentas

    @staticmethod
    def _smtp(cuenta):
        return cuenta["identidades"][0]["email"] if cuenta.get("identidades") else ""

    def _cuenta(self, cuenta=None):
        """La cuenta de Thunderbird por dirección de alguna de sus identidades o por nombre; sin `cuenta`, la
        predeterminada. Acepta también el diccionario de la cuenta (lo usa `--todas`)."""
        if isinstance(cuenta, dict):
            return cuenta
        datos = self._todas()
        if not cuenta:
            for a in datos["cuentas"]:
                if a["id"] == datos.get("predeterminada"):
                    return a
            con_identidad = [a for a in datos["cuentas"] if a.get("identidades")]
            if not (con_identidad or datos["cuentas"]):
                raise RuntimeError("este Thunderbird no tiene ninguna cuenta")
            return (con_identidad or datos["cuentas"])[0]
        c = cuenta.strip().lower()
        for a in datos["cuentas"]:
            if (a["nombre"] or "").lower() == c or any((i["email"] or "").lower() == c for i in a["identidades"]):
                return a
        raise ValueError(f"no hay una casilla {cuenta!r} en este Thunderbird (ver 'cuentas')")

    def _identidad(self, smtp):
        c = (smtp or "").strip().lower()
        for a in self._todas()["cuentas"]:
            for i in a["identidades"]:
                if (i["email"] or "").lower() == c:
                    return i
        return None

    def _arbol(self, cuenta_id, conteo=False):
        clave = (cuenta_id, bool(conteo))
        if clave not in self._arboles:
            self._arboles[clave] = self._llamar("carpetas", cuenta=cuenta_id, conteo=bool(conteo))
        return self._arboles[clave]

    def _carpeta(self, nombre, cuenta=None, conteo=False):
        """La carpeta por alias o por ruta (ver el docstring del módulo). Devuelve el nodo del árbol.

        El árbol se guarda por instancia; si la carpeta no aparece, se vuelve a pedir una vez (Thunderbird crea
        Borradores al guardar el primero, y otra herramienta pudo crear carpetas)."""
        a = self._cuenta(cuenta)
        try:
            return self._buscar_carpeta(nombre, a, conteo)
        except CarpetaInexistente:
            self._arboles.pop((a["id"], bool(conteo)), None)
            return self._buscar_carpeta(nombre, a, conteo)

    def _buscar_carpeta(self, nombre, a, conteo):
        arbol = self._arbol(a["id"], conteo)
        raiz = next(c for c in arbol if c.get("nivel") == 0)
        donde = f"en la casilla {self._smtp(a) or a['nombre']}"

        def especial(uso):
            f = _especial(arbol, uso)
            if f is None:
                raise CarpetaInexistente(f"no hay carpeta «{uso}» {donde}")
            return f

        if not nombre:
            return especial("inbox")
        clave = nombre.strip().lower()
        if clave in _RAIZ:
            return raiz
        # Un alias es la carpeta especial si la casilla la tiene; si no, el nombre se busca como ruta (una carpeta
        # propia puede llamarse «Archivo»).
        if clave in _ALIAS and _especial(arbol, _ALIAS[clave]) is not None:
            return especial(_ALIAS[clave])
        absoluta = nombre.strip().startswith("/")
        tramos = [t for t in nombre.replace("\\", "/").split("/") if t.strip()]
        primero = tramos[0].strip().lower()
        if absoluta or primero in _RAIZ:
            bases = [raiz]
            tramos = tramos if absoluta else tramos[1:]
        elif primero in _ALIAS and _especial(arbol, _ALIAS[primero]) is not None:
            bases, tramos = [especial(_ALIAS[primero])], tramos[1:]
        else:
            entrada = _especial(arbol, "inbox")
            if entrada is not None and primero == (entrada["nombre"] or "").strip().lower():
                bases, tramos = [entrada], tramos[1:]
            else:
                bases = [b for b in (entrada, raiz) if b is not None]
        hallados = {}
        for b in bases:
            f = _bajar(arbol, b, tramos)
            if f is not None:
                hallados[f["id"]] = f
        if len(hallados) == 1:
            return next(iter(hallados.values()))
        if len(hallados) > 1:
            raise CarpetaInexistente(f"«{nombre}» es ambigua {donde}: está debajo de la bandeja de entrada y en la "
                                     f"raíz. Pasá la ruta completa («Bandeja de entrada/…» o «raiz/…»)")
        raise CarpetaInexistente(f"no existe la carpeta «{nombre}» {donde} (ver 'carpetas --carpeta raiz')")

    @staticmethod
    def _no_salida(f):
        if "outbox" in (f.get("especial") or []):
            raise ValueError("la Bandeja de salida no se lee (CONTRATO §4.7)")

    def cuentas(self):
        datos = self._todas()
        out = []
        for a in datos["cuentas"]:
            smtp = self._smtp(a)
            tipo, pais = politicas.casilla(smtp)
            out.append({"smtp": smtp, "store": a["nombre"], "tipo": tipo, "pais": pais,
                        "_def": a["id"] == datos.get("predeterminada")})
        out.sort(key=lambda f: (politicas.prioridad(f["tipo"], f["pais"]), 0 if f["_def"] else 1, f["smtp"]))
        for f in out:
            f.pop("_def", None)
        return out

    def carpetas(self, raiz="inbox", cuenta=None, profundidad=3):
        base = self._carpeta(raiz, cuenta, conteo=True)
        arbol = self._arbol(self._cuenta(cuenta)["id"], True)
        out = []

        def bajar(f, prefijo, nivel):
            for sub in _hijos(arbol, f["id"]):
                ruta = f"{prefijo}/{sub['nombre']}" if prefijo else sub["nombre"]
                out.append({"ruta": ruta, "n": sub.get("total") or 0})
                if nivel < profundidad:
                    bajar(sub, ruta, nivel + 1)

        bajar(base, "", 1)
        return out

    # --- ids y filas ---------------------------------------------------------------------------------------
    def _cab(self, entry_id):
        """La cabecera del mail de un id de la CLI, comprobando que sigue siendo el mismo mail."""
        texto = str(entry_id or "").strip()
        m = re.fullmatch(r"(\d+)\.([0-9a-f]{8})", texto)
        if not m:
            raise ValueError(f"id de Thunderbird inválido: {entry_id!r} (es el que imprimen listar y buscar: "
                             f"número.huella)")
        falta = (f"el id {texto} ya no es de un mail de esta sesión de Thunderbird (se reinició, o el mail se "
                 f"movió): buscalo de nuevo con 'buscar'")
        try:
            cab = self._llamar("mensaje", id=int(m.group(1)), entero=True)
        except puente.ErrorComplemento as e:
            raise LookupError(f"{falta} [{e}]") from None
        if not cab or _huella(cab) != m.group(2):
            raise LookupError(falta)
        return cab

    def _meta(self, cab, adjuntos=0):
        return {
            "fecha": _fecha_local(cab.get("fecha")),
            "no_leido": not cab.get("leido"),
            "flagueado": bool(cab.get("bandera")),
            "de": _nombre(cab.get("autor")),
            "asunto": cab.get("asunto") or "",
            "adjuntos": int(adjuntos or 0),
            "entry_id": id_de(cab),
        }

    def _filas(self, cabs):
        """Las filas de §3. La cabecera de la API no trae la cantidad de adjuntos y guarda las respuestas sin el
        «Re: » (así las tiene la base de Thunderbird): los dos datos se piden aparte, solo para las filas que
        quedan."""
        extra = self._llamar("detalles_lista", ids=[c["id"] for c in cabs]) if cabs else {}
        filas = []
        for c in cabs:
            d = extra.get(str(c["id"])) or {}
            fila = self._meta(c, d.get("adjuntos"))
            fila["asunto"] = d.get("asunto") or fila["asunto"]
            filas.append(fila)
        return filas

    def _en_todas(self, fn, n=50, **kw):
        """Como `en_todas` de Outlook: la misma consulta en cada casilla, más nuevos primero, con el origen en
        `casilla`. Una casilla sin la carpeta pedida se saltea y queda dicho en `_avisos`."""
        out, avisos = [], []
        for a in self._todas()["cuentas"]:
            origen = self._smtp(a) or a["nombre"]
            try:
                for m in fn(n=n, cuenta=a, **kw):
                    m["casilla"] = origen
                    out.append(m)
            except puente.PuenteAusente:
                raise                   # sin puente no hay casilla que barrer: código 4, no un aviso
            except CarpetaInexistente:
                avisos.append(f"{origen} (no tiene la carpeta pedida)")
            except Exception as e:
                avisos.append(f"{origen} ({e.__class__.__name__}: {str(e)[:60]})")
        out.sort(key=lambda m: m.get("fecha", ""), reverse=True)
        out = out[:n]
        if avisos:
            if not out:
                out = [{"_avisos": avisos}]
            else:
                out[0]["_avisos"] = avisos
        return out

    # --- lectura -------------------------------------------------------------------------------------------
    def listar(self, carpeta="inbox", n=20, no_leidos=False, cuenta=None, todas=False, actualizar=False):
        if actualizar:
            self._no("listar --actualizar", SIN_ACTUALIZAR)
        if todas:
            return self._en_todas(self._listar, carpeta=carpeta, n=n, no_leidos=no_leidos)
        return self._listar(carpeta=carpeta, n=n, no_leidos=no_leidos, cuenta=cuenta)

    def _listar(self, carpeta="inbox", n=20, no_leidos=False, cuenta=None):
        f = self._carpeta(carpeta, cuenta)
        self._no_salida(f)
        return self._filas(self._llamar("listar", carpeta=f["id"], n=n, noLeidos=bool(no_leidos)))

    def buscar(self, de=None, asunto=None, desde=None, hasta=None, no_leidos=None, con_adjuntos=None,
               flagueados=None, carpeta="inbox", n=50, cuenta=None, todas=False, recursivo=False, actualizar=None):
        # `actualizar=None` (el automático de Outlook) acá no puede refrescar: se busca sin refrescar.
        if actualizar:
            self._no("buscar --actualizar", SIN_ACTUALIZAR)
        kw = dict(de=de, asunto=asunto, desde=desde, hasta=hasta, no_leidos=no_leidos, con_adjuntos=con_adjuntos,
                  flagueados=flagueados, carpeta=carpeta, recursivo=recursivo)
        if todas:
            return self._en_todas(self._buscar, n=n, **kw)
        return self._buscar(n=n, cuenta=cuenta, **kw)

    def _buscar(self, de=None, asunto=None, desde=None, hasta=None, no_leidos=None, con_adjuntos=None,
                flagueados=None, carpeta="inbox", n=50, cuenta=None, recursivo=False):
        a = self._cuenta(cuenta)
        base = self._carpeta(carpeta, a)
        self._no_salida(base)
        consulta = {"folderId": base["id"]}
        if recursivo:
            consulta["includeSubFolders"] = True
        # La base de Thunderbird guarda el asunto de una respuesta sin el «Re: » (y la consulta compara contra
        # ese): un «Re: X» se busca como «X».
        asunto = re.sub(r"^\s*re\s*:\s*", "", asunto, flags=re.I) if asunto else asunto
        if asunto:
            consulta["subject"] = asunto
        if desde:
            consulta["fromDate"] = _ms(desde)
        if hasta:
            consulta["toDate"] = _ms(hasta, fin=True)
        if no_leidos:
            consulta["read"] = False
        if con_adjuntos:
            consulta["attachment"] = True
        if flagueados:
            consulta["flagged"] = True
        r = self._llamar("consultar", consulta=consulta, tope=TOPE_BUSQUEDA, autorContiene=de or None)

        def coincide(c):     # lo mismo que `_coincide_busqueda` de Outlook, sobre la fecha local
            if de and de.casefold() not in (c.get("autor") or "").casefold():
                return False
            if asunto and asunto.casefold() not in (c.get("asunto") or "").casefold():
                return False
            fecha = _fecha_local(c.get("fecha"))[:10]
            if desde and fecha < str(desde)[:10]:
                return False
            if hasta and fecha > str(hasta)[:10]:
                return False
            return True

        cabs = sorted((c for c in r["mensajes"] if coincide(c)), key=lambda c: _fecha_local(c.get("fecha")),
                      reverse=True)[:n]
        filas = self._filas(cabs)
        if recursivo:
            arbol = self._arbol(a["id"])
            por_id = {c["id"]: c for c in arbol}
            for fila, c in zip(filas, cabs):
                nodo = por_id.get((c.get("carpeta") or {}).get("id"))
                sub = _ruta_desde(arbol, nodo, base) if nodo else None
                fila["carpeta"] = "/".join(x for x in (_etiqueta(base), sub) if x)
        if r.get("truncado"):
            aviso = f"la búsqueda trajo más de {TOPE_BUSQUEDA} mails: acotala (fechas, remitente, carpeta)"
            if filas:
                filas[0].setdefault("_avisos", []).append(aviso)
            else:
                filas = [{"_avisos": [aviso]}]
        return filas

    def leer(self, entry_id, cuerpo=True, limite=None):
        cab = self._cab(entry_id)
        r = self._llamar("leer", id=cab["id"])
        c = r.get("cabecera") or cab
        d = self._meta(c, len(r.get("adjuntos") or []))
        d["para"] = "; ".join(_nombre(x) for x in c.get("para") or [])
        d["cc"] = "; ".join(_nombre(x) for x in c.get("cc") or [])
        d["remitente_email"] = parseaddr(c.get("autor") or "")[1]
        d["para_emails"] = [B.direccion(x) for x in c.get("para") or []]
        d["cc_emails"] = [B.direccion(x) for x in c.get("cc") or []]
        d["adjuntos_nombres"] = [a["nombre"] for a in r.get("adjuntos") or []]
        d["message_id"] = r.get("message_id") or (f"<{c.get('message_id')}>" if c.get("message_id") else "")
        d["en_respuesta_a"] = r.get("en_respuesta_a") or ""
        d["referencias"] = r.get("referencias") or ""
        if cuerpo:
            texto = r.get("texto") or ""
            d["cuerpo"] = texto[:limite] if limite else texto
            d["truncado"] = bool(limite and len(texto) > limite)
        return d

    def tablas(self, entry_id, min_filas=2):
        cab = self._cab(entry_id)
        return B.tablas_html(self._llamar("leer", id=cab["id"]).get("html") or "", min_filas)

    def guardar_adjuntos(self, entry_id, dest, solo=None):
        cab = self._cab(entry_id)
        r = self._llamar("leer", id=cab["id"])
        os.makedirs(dest, exist_ok=True)
        rutas = []
        for a in r.get("adjuntos") or []:
            if solo and a["nombre"] not in solo:
                continue
            datos = base64.b64decode(self._llamar("adjunto", id=cab["id"], parte=a["parte"])["b64"])
            base, ext = os.path.splitext(_nombre_archivo(a["nombre"]))
            ruta, n = os.path.join(dest, base + ext), 1
            while os.path.exists(ruta):          # nombres repetidos (capturas `image.png`): sufijo, nunca se pisan
                n += 1
                ruta = os.path.join(dest, f"{base}_{n}{ext}")
            with open(_ruta_larga(ruta), "wb") as fh:
                fh.write(datos)
            rutas.append(ruta)
        return rutas

    def guardar_mail(self, entry_id, dest, nombre=None):
        cab = self._cab(entry_id)
        datos = base64.b64decode(self._llamar("crudo", id=cab["id"])["b64"])
        os.makedirs(dest, exist_ok=True)
        if not nombre:
            m = self._meta(cab)
            fecha = re.sub(r"[^0-9]", "", m["fecha"][:10]) + "_" + re.sub(r"[^0-9]", "", m["fecha"][11:16])
            asunto = re.sub(r'[\\/:*?"<>|\r\n]+', " ", m["asunto"] or "mail").strip()
            nombre = f"{fecha} {asunto}".strip("_ ")
        if nombre.lower().endswith(".eml"):
            nombre = nombre[:-4]
        tope = max(20, 250 - len(os.path.abspath(dest)) - 5)
        ruta = os.path.join(dest, nombre[:min(120, tope)].rstrip(". ") + ".eml")
        with open(ruta, "wb") as fh:
            fh.write(datos)
        return ruta

    def gal(self, nombre, n=10):
        terminos = [t.lower() for t in (nombre or "").split() if t]
        if not terminos:
            raise ValueError("gal(): pasá al menos un término de búsqueda (nombre o apellido).")
        out = []
        for c in self._llamar("libretas", buscar=max(terminos, key=len)):
            nm, mails = _vcard(c.get("vcard"))
            if mails and all(t in nm.lower() for t in terminos):
                out.append({"nombre": nm, "email": mails[0], "libreta": c.get("libreta") or ""})
                if len(out) >= n:
                    break
        return out

    # --- cambios -------------------------------------------------------------------------------------------
    def _mover_cab(self, cab, destino):
        if (cab.get("carpeta") or {}).get("id") == destino["id"]:
            return id_de(cab)
        r = self._llamar("mover", ids=[cab["id"]], carpeta=destino["id"])
        nuevo = r[0].get("nuevo") if r else None
        if not nuevo:
            return None
        return id_de(dict(cab, id=nuevo, carpeta=dict(cab.get("carpeta") or {}, id=destino["id"])))

    def mover(self, entry_id, carpeta, cuenta=None):
        cab = self._cab(entry_id)
        donde = cuenta or self._cuenta_de(cab)
        destino = self._carpeta(carpeta, donde)
        return {"asunto": cab.get("asunto") or "", "carpeta": destino["nombre"],
                "entry_id": self._mover_cab(cab, destino)}

    def _cuenta_de(self, cab):
        cuenta_id = (cab.get("carpeta") or {}).get("cuenta")
        for a in self._todas()["cuentas"]:
            if a["id"] == cuenta_id:
                return a
        return None

    def crear_carpeta(self, ruta, cuenta=None):
        absoluta = (ruta or "").strip().startswith("/")
        tramos = [t.strip() for t in (ruta or "").replace("\\", "/").split("/") if t.strip()]
        if len(tramos) < (1 if absoluta else 2):
            raise ValueError("Pasa la ruta completa del destino, con el padre: 'raiz/Proveedores' o "
                             "'Proveedores/Empresa'")
        nombre = tramos[-1]
        padre = self._carpeta(("/" if absoluta else "") + "/".join(tramos[:-1]) or "/", cuenta)
        a = self._cuenta(cuenta)
        existente = next((h for h in _hijos(self._arbol(a["id"]), padre["id"])
                          if (h["nombre"] or "").lower() == nombre.lower()), None)
        if existente is not None:
            return {"carpeta": existente["nombre"], "ruta": f"{_etiqueta(padre)}/{existente['nombre']}",
                    "creada": False}
        f = self._llamar("crear_carpeta", padre=padre["id"], nombre=nombre)
        self._arboles.clear()
        return {"carpeta": f["nombre"], "ruta": f"{_etiqueta(padre)}/{f['nombre']}", "creada": True}

    def _papelera(self, cab):
        a = self._cuenta_de(cab)
        papelera = _especial(self._arbol(a["id"]), "trash") if a else None
        if papelera is None:
            raise RuntimeError("la casilla del mail no tiene Papelera: no se borra (el conector nunca borra para "
                               "siempre)")
        return papelera

    def resolver_carpeta(self, carpeta, cuenta=None, entry_id=None):
        """El nombre de la carpeta para `--ensayo`, sin tocar nada; levanta si no existe. Con `entry_id` y sin
        `cuenta` se busca en la casilla del mail, que es donde `mover` la busca; sin ninguno de los dos, en la
        predeterminada."""
        donde = cuenta
        if donde is None and entry_id is not None:
            donde = self._cuenta_de(self._cab(entry_id))
        return self._carpeta(carpeta, donde)["nombre"]

    def en_papelera(self, entry_id):
        """True si el mail ya está en la Papelera de su casilla (`borrar` lo rehúsa), sin tocarlo."""
        cab = self._cab(entry_id)
        carpeta = cab.get("carpeta") or {}
        if "trash" in (carpeta.get("especial") or []):
            return True
        a = self._cuenta_de(cab)
        papelera = _especial(self._arbol(a["id"]), "trash") if a else None
        return bool(papelera and papelera["id"] == carpeta.get("id"))

    def borrar(self, entry_id):
        cab = self._cab(entry_id)
        papelera = self._papelera(cab)
        carpeta = cab.get("carpeta") or {}
        if carpeta.get("id") == papelera["id"] or "trash" in (carpeta.get("especial") or []):
            raise RuntimeError("el mail ya está en la Papelera: vaciarla queda en manos de la persona")
        return {"asunto": cab.get("asunto") or "", "carpeta": papelera["nombre"],
                "entry_id": self._mover_cab(cab, papelera)}

    def _cambiar(self, entry_id, cambios):
        cab = self._cab(entry_id)
        return cab, self._llamar("actualizar_mensaje", id=cab["id"], cambios=cambios)

    def marcar_leido(self, entry_id, leido=True):
        cab, r = self._cambiar(entry_id, {"read": bool(leido)})
        return {"asunto": cab.get("asunto") or "", "no_leido": not r.get("leido")}

    def marcar(self, entry_id):
        cab, r = self._cambiar(entry_id, {"flagged": True})
        return {"asunto": cab.get("asunto") or "", "flagueado": bool(r.get("bandera"))}

    def desmarcar(self, entry_id):
        cab, r = self._cambiar(entry_id, {"flagged": False})
        return {"asunto": cab.get("asunto") or "", "flagueado": bool(r.get("bandera"))}

    def actualizar(self):
        self._no("actualizar", SIN_ACTUALIZAR)

    # --- borradores ----------------------------------------------------------------------------------------
    @staticmethod
    def _cuerpo_html(cuerpo):
        """El mismo criterio que `_cuerpo_html` de Outlook: texto plano se convierte; HTML pasa tal cual."""
        if not cuerpo:
            return ""
        if B.es_html(cuerpo):
            return cuerpo
        return politicas.cuerpo_html(cuerpo, {})

    @staticmethod
    def _leer_adjuntos(attachments):
        out = []
        for a in _lista(attachments):
            ruta = os.path.abspath(a)
            if not os.path.isfile(_ruta_larga(ruta)):
                raise FileNotFoundError(f"adjunto no encontrado: {ruta}")
            with open(_ruta_larga(ruta), "rb") as fh:
                out.append({"nombre": os.path.basename(ruta), "b64": base64.b64encode(fh.read()).decode("ascii")})
        return out

    def _redactar(self, operacion, tipo, id_=None, detalles=None, cuerpo_html="", quitar=None, cc_extra=None,
                  attachments=None, draft=False, opciones=None, politicas_de=()):
        """Abre la redacción en Thunderbird, pone el texto propio arriba, aplica las políticas y la guarda en
        Borradores. Si algo falla con la ventana abierta, la cierra sin guardar.

        `politicas_de` dice qué puntos de §5 corren y en qué orden, el mismo de Outlook en cada operación:
        `responder` corre `con_cuerpo`, saca a los de `--quitar`, suma las copias y corre `despues_de_armar`;
        `reenviar` saca a los de `--quitar` antes de `con_cuerpo`; un mail nuevo (`crear`) solo corre `con_cuerpo`.
        `antes_de_despachar` no corre nunca: es el punto de la guarda de envío y Thunderbird no envía."""
        adjuntos = self._leer_adjuntos(attachments)          # antes de abrir la ventana: falla sin dejar nada
        r = self._llamar("redactar", tipo=tipo, id=id_, detalles=detalles or {})
        pestana = r["pestana"]
        try:
            b = B.Borrador(r["detalles"], operacion)
            b.poner_cuerpo(cuerpo_html)
            quitados, notas = [], []
            for punto in politicas_de or ("quitar",):
                if punto == "con_cuerpo":
                    politicas.con_cuerpo(operacion, b, opciones)
                elif punto == "quitar":
                    quitados = B.quitar_destinatarios(b, quitar)
                    for d in _direcciones(cc_extra):   # copias que el hilo no traía, sin pisar las heredadas
                        if d.lower() not in "; ".join(b.cc).lower():
                            b.cc.append(d)
                elif punto == "despues_de_armar":
                    notas = politicas.despues_de_armar(operacion, b, opciones)
            hilo = b.hilo_cambiado()
            # Si las políticas cambiaron In-Reply-To o References, la ventana se cierra al guardar: esas cabeceras
            # se escriben reescribiendo el borrador guardado, y una ventana abierta lo pisaría al volver a guardar.
            g = self._llamar("guardar_redaccion", pestana=pestana, detalles=b.cambios(), adjuntos=adjuntos,
                             cerrar=bool(draft or hilo))
        except BaseException:
            try:
                self._llamar("descartar_redaccion", pestana=pestana)
            except Exception:
                pass
            raise
        if not g.get("borrador"):
            # Thunderbird no devolvió el mensaje guardado: no se da por guardado. La ventana queda abierta con lo
            # escrito (el complemento no la cierra), para que la persona lo guarde o lo descarte.
            raise RuntimeError("Thunderbird no confirmó que guardó el borrador: no se da por guardado. La ventana "
                               "de redacción quedó abierta con el texto: guardalo o descartalo desde ahí")
        guardado = g["borrador"]
        if hilo:
            guardado = self._escribir_hilo(guardado, hilo)
            notas = list(notas or []) + [f"[hilo del borrador reescrito: {', '.join(sorted(hilo))}]"]
            if not draft:
                # La ventana de redacción se cerró: se muestra el borrador nuevo, que se edita con «Editar».
                try:
                    self._llamar("abrir", id=guardado["id"])
                except Exception as e:
                    notas.append(f"[no se pudo abrir el borrador ({e.__class__.__name__}): está en Borradores]")
        return b, guardado, quitados, notas

    def _escribir_hilo(self, guardado, hilo):
        """In-Reply-To y References que cambió una política, escritos en el borrador recién guardado.

        La API de redacción no deja escribirlas (`ComposeDetails.customHeaders` solo acepta `X-`, `List-` y
        `MSIP_Labels`; comprobado en `test_thunderbird_esquemas`): se va por el camino de los cambios a un borrador
        guardado (`_reescribir`), que lo relee y recién entonces manda el viejo a la Papelera."""
        def esperado(a):
            irt = hilo[B.EN_RESPUESTA_A] if B.EN_RESPUESTA_A in hilo else a["hilo"][0]
            refs = hilo[B.REFERENCIAS] if B.REFERENCIAS in hilo else a["hilo"][1]
            return (irt or "", " ".join((refs or "").split()))

        def invariantes(a, d):
            ok = {k: d[k] == a[k] for k in ("asunto", "para", "cc", "cco", "adjuntos", "adjuntos_huellas", "cuerpo")}
            ok["hilo"] = d["hilo"] == esperado(a)
            return ok

        try:
            nueva, _, _ = self._reescribir(id_de(guardado), lambda m: B.cambiar_hilo(m, hilo), invariantes)
        except Exception as e:
            texto = (f"las políticas cambiaron {', '.join(sorted(hilo))} y no se pudo escribir en el borrador ({e}). "
                     f"El borrador guardado conserva las cabeceras de antes: no lo envíes así")
            if isinstance(e, puente.PuenteAusente):
                raise puente.PuenteAusente(texto) from e
            raise RuntimeError(texto) from e
        return nueva

    def nuevo(self, to, subject, cuerpo, cc=None, bcc=None, attachments=None, cuenta=None, send=False, draft=False,
              diferir=None, **opciones):
        if send:
            self._no("enviar (--send)", SIN_ENVIO)
        if diferir:
            self._no("--diferir", SIN_DIFERIR)
        # Los dos llamados de Outlook (`redaccion.enviar` y `redaccion.crear`), con sus datos, en el mismo orden:
        # `enviar` ve el cuerpo como llegó; `crear`, ya pasado a HTML, como en `redaccion.crear`.
        politicas.antes_de_armar("enviar", dict(cuerpo=cuerpo, attachments=attachments, to=to, cc=cc, bcc=bcc),
                                 opciones)
        html = cuerpo if (not cuerpo or B.es_html(cuerpo)) else texto_a_html(cuerpo)
        politicas.antes_de_armar("crear", dict(to=to, cc=cc, bcc=bcc, cuerpo=html, attachments=attachments),
                                 opciones)
        if cuenta is None:
            cuenta = politicas.cuenta_por_defecto(opciones)
        detalles = {"to": _direcciones(to), "cc": _direcciones(cc), "bcc": _direcciones(bcc), "subject": subject}
        if cuenta:
            i = self._identidad(cuenta)
            if i is None:
                raise ValueError(f"no hay una identidad {cuenta!r} en este Thunderbird (ver 'cuentas')")
            detalles["identityId"] = i["id"]
        b, _, _, notas = self._redactar("crear", "nuevo", detalles=detalles, cuerpo_html=html or "",
                                        attachments=attachments, draft=draft, opciones=opciones,
                                        politicas_de=("con_cuerpo",))
        cola = "".join("  " + n for n in notas)
        if draft:
            return f">> guardado en BORRADORES (revisalo en Thunderbird): {subject}{cola}"
        return f">> BORRADOR en carpeta Borradores y ABIERTO en ventana (revisa y dale Enviar): {subject}{cola}"

    def _salida(self, desde_casilla, detalles):
        """La identidad de salida pedida; si no es de este Thunderbird, sale la del original y se dice."""
        if not desde_casilla:
            return ""
        i = self._identidad(desde_casilla)
        if i is None:
            return f"  [{desde_casilla} no es una identidad de este Thunderbird: sale por la del original]"
        detalles["identityId"] = i["id"]
        return ""

    def responder(self, entry_id, cuerpo, responder_a_todos=False, attachments=None, send=False, draft=False,
                  cc=None, desde_casilla=None, diferir=None, quitar=None, **opciones):
        if send:                        # lo que este cliente no puede, antes de cualquier política (código 3)
            self._no("enviar (--send)", SIN_ENVIO)
        if diferir:
            self._no("--diferir", SIN_DIFERIR)
        politicas.antes_de_armar("responder", dict(cuerpo=cuerpo, attachments=attachments, cc=cc), opciones)
        cab = self._cab(entry_id)
        detalles = {}
        aviso = self._salida(desde_casilla, detalles)
        b, _, quitados, notas = self._redactar(
            "responder", "responder_todos" if responder_a_todos else "responder", id_=cab["id"], detalles=detalles,
            cuerpo_html=self._cuerpo_html(cuerpo), quitar=quitar, cc_extra=cc, attachments=attachments, draft=draft,
            opciones=opciones, politicas_de=("con_cuerpo", "quitar", "despues_de_armar"))
        fuera = f"  [fuera del hilo: {', '.join(quitados)}]" if quitados else ""
        fuera += aviso + "".join("  " + n for n in notas)
        if draft:
            return f">> respuesta en BORRADORES (revisala en Thunderbird): {b.asunto}{fuera}"
        return f">> respuesta en BORRADORES y ABIERTA en ventana (revisa y dale Enviar): {b.asunto}{fuera}"

    def reenviar(self, entry_id, to, cuerpo="", attachments=None, send=False, draft=False, desde_casilla=None,
                 quitar=None, cc=None, **opciones):
        if send:                        # lo que este cliente no puede, antes de cualquier política (código 3)
            self._no("enviar (--send)", SIN_ENVIO)
        politicas.antes_de_armar("reenviar", dict(cuerpo=cuerpo, attachments=attachments, to=to, cc=cc), opciones)
        cab = self._cab(entry_id)
        detalles = {"to": _direcciones(to)}
        if cc:
            detalles["cc"] = _direcciones(cc)
        aviso = self._salida(desde_casilla, detalles)
        b, _, quitados, notas = self._redactar(
            "reenviar", "reenviar", id_=cab["id"], detalles=detalles, cuerpo_html=self._cuerpo_html(cuerpo),
            quitar=quitar, attachments=attachments, draft=draft, opciones=opciones,
            politicas_de=("quitar", "con_cuerpo", "despues_de_armar"))
        fuera = f"  [fuera: {', '.join(quitados)}]" if quitados else ""
        fuera += aviso + "".join("  " + n for n in notas)
        if draft:
            return f">> reenvio en BORRADORES: {b.asunto}{fuera}"
        return f">> reenvio en BORRADORES y ABIERTO en ventana (revisa y dale Enviar): {b.asunto}{fuera}"

    # --- cambios a un borrador guardado: uno nuevo y el viejo a la Papelera ----------------------------------
    def _no_abierto(self, cab):
        """Una ventana de redacción abierta sobre este borrador: la que lo guardó o la que lo abrió desde Borradores
        (el complemento las ata por id; el asunto no identifica nada)."""
        for r in self._llamar("redacciones"):
            if r.get("borrador") == cab["id"]:
                raise RuntimeError("el borrador esta abierto en una ventana: cerrala GUARDANDO y repeti "
                                   "(si no, al guardar o enviar desde ahi pisa el cambio)")

    def _reescribir(self, entry_id, cambiar, invariantes):
        """Reescribe el `.eml` del borrador con `cambiar(msg)`, lo importa a su carpeta, lo verifica y recién entonces
        manda el viejo a la Papelera.

        - La Papelera se busca antes de importar: sin ella no se cambia nada.
        - Lo releído se compara con lo que se armó (cuerpo, sobre, hilo y los bytes de cada adjunto) y con
          `invariantes(antes, despues)`, lo que la operación promete conservar o cambiar.
        - Si algo falla después de importar (la relectura, la verificación, mover el viejo), el nuevo va a la
          Papelera y el viejo queda."""
        cab = self._cab(entry_id)
        carpeta = cab.get("carpeta") or {}
        if "drafts" not in (carpeta.get("especial") or []):
            raise RuntimeError("el mail no es un borrador (no está en Borradores): no se modifica")
        papelera = self._papelera(cab)
        self._no_abierto(cab)
        msg = B.leer_eml(base64.b64decode(self._llamar("crudo", id=cab["id"])["b64"]))
        antes = B.resumen(msg)
        cambiar(msg)
        B.renovar(msg)
        datos = B.a_bytes(msg)
        esperado = B.resumen(B.leer_eml(datos))
        nueva = self._llamar("importar", carpeta=carpeta["id"], propiedades={"read": True},
                             b64=base64.b64encode(datos).decode("ascii"))
        try:
            despues = B.resumen(B.leer_eml(base64.b64decode(self._llamar("crudo", id=nueva["id"])["b64"])))
            ok = invariantes(antes, despues)
            ok.update({f"igual_a_lo_armado.{k}": despues[k] == v for k, v in esperado.items()})
            malos = sorted(k for k, v in ok.items() if not v)
            if malos:
                raise _NoQuedo(f"el borrador nuevo no quedó como se esperaba (difiere: {', '.join(malos)})")
            self._llamar("mover", ids=[cab["id"]], carpeta=papelera["id"])
        except Exception as e:
            try:
                self._llamar("mover", ids=[nueva["id"]], carpeta=papelera["id"])
                destino = "el nuevo fue a la Papelera"
            except Exception:
                destino = f"el nuevo ({id_de(nueva)}) no se pudo mandar a la Papelera: quedaron los dos"
            motivo = str(e) if isinstance(e, _NoQuedo) else (
                f"falló después de importar el borrador nuevo ({e.__class__.__name__}: {e})")
            texto = f"{motivo}; {destino} y el original sigue en Borradores"
            if isinstance(e, puente.PuenteAusente):
                raise puente.PuenteAusente(texto) from e
            raise RuntimeError(texto) from e
        return nueva, antes, despues

    def editar_borrador(self, entry_id, cuerpo=None, cuenta=None, nuevo_asunto=None, reemplazar=None, por=None):
        if reemplazar is not None and cuerpo:
            raise ValueError("elegi cuerpo completo o reemplazo literal")
        if reemplazar is None and not (cuerpo or "").strip():
            raise ValueError("el cuerpo nuevo esta vacio")
        if reemplazar is None and por is not None:
            raise ValueError("--por requiere --reemplazar")
        if nuevo_asunto is not None and (not nuevo_asunto.strip() or "\n" in nuevo_asunto or "\r" in nuevo_asunto):
            raise ValueError("el asunto nuevo debe ser una línea no vacía")

        def cambiar(msg):
            if reemplazar is not None:
                B.reemplazar_literal(msg, reemplazar, por)
            else:
                B.cambiar_cuerpo(msg, self._cuerpo_html(cuerpo))
            if nuevo_asunto is not None:
                B.cambiar_asunto(msg, nuevo_asunto.strip())

        def invariantes(a, d):
            return {"asunto": d["asunto"] == (nuevo_asunto.strip() if nuevo_asunto is not None else a["asunto"]),
                    "para": d["para"] == a["para"], "cc": d["cc"] == a["cc"], "cco": d["cco"] == a["cco"],
                    "adjuntos": d["adjuntos"] == a["adjuntos"], "hilo": d["hilo"] == a["hilo"],
                    "bytes_de_los_adjuntos": d["adjuntos_huellas"] == a["adjuntos_huellas"]}

        nueva, _, d = self._reescribir(entry_id, cambiar, invariantes)
        return {"asunto": d["asunto"], "para": "; ".join(d["para"]), "cc": "; ".join(d["cc"]),
                "cco": "; ".join(d["cco"]), "adjuntos": d["adjuntos"], "entry_id": id_de(nueva)}

    def cambiar_destinatarios(self, entry_id, to=None, cc=None, cuenta=None):
        if to is None and cc is None:
            raise ValueError("nada que cambiar: pasar to y/o cc")
        para_nuevo = _direcciones(to) if to is not None else None
        cc_nuevo = _direcciones(cc) if cc is not None else None
        if para_nuevo is not None and not para_nuevo:
            raise ValueError("el Para no puede quedar vacio")

        def invariantes(a, d):
            ok = {k: d[k] == a[k] for k in ("asunto", "cco", "adjuntos", "adjuntos_huellas", "hilo", "cuerpo")}
            if para_nuevo is not None:
                ok["para"] = sorted(d["para"]) == sorted(B.direccion(x) for x in para_nuevo)
            if cc_nuevo is not None:
                ok["cc"] = sorted(d["cc"]) == sorted(B.direccion(x) for x in cc_nuevo)
            return ok

        nueva, _, d = self._reescribir(entry_id, lambda m: B.cambiar_destinatarios(m, para_nuevo, cc_nuevo),
                                       invariantes)
        return {"asunto": d["asunto"], "para": d["para"], "cc": d["cc"], "adjuntos": d["adjuntos"],
                "entry_id": id_de(nueva)}

    def _adjuntos_igual(self, esperado):
        def invariantes(a, d):
            ok = {k: d[k] == a[k] for k in ("asunto", "para", "cc", "cco", "hilo", "cuerpo")}
            ok["adjuntos"] = sorted(n.casefold() for n in d["adjuntos"]) == sorted(esperado(a["adjuntos"]))
            return ok
        return invariantes

    def agregar_adjunto(self, entry_id, archivo):
        ruta = os.path.abspath(archivo)
        if not os.path.isfile(_ruta_larga(ruta)):
            raise FileNotFoundError(f"adjunto no encontrado: {ruta}")
        nuevo = os.path.basename(ruta)

        def cambiar(msg):
            if any(n.casefold() == nuevo.casefold() for n in B.nombres_adjuntos(msg)):
                raise RuntimeError(f"el borrador ya tiene un adjunto llamado {nuevo!r}: {B.nombres_adjuntos(msg)}")
            B.agregar_adjunto(msg, _ruta_larga(ruta), nuevo)

        nueva, _, d = self._reescribir(
            entry_id, cambiar, self._adjuntos_igual(lambda a: [n.casefold() for n in a] + [nuevo.casefold()]))
        return {"asunto": d["asunto"], "nuevo": nuevo, "adjuntos": d["adjuntos"], "entry_id": id_de(nueva)}

    def quitar_adjunto(self, entry_id, nombre):
        def esperado(a):
            out = [n.casefold() for n in a]
            out.remove(nombre.casefold())
            return out

        nueva, _, d = self._reescribir(entry_id, lambda m: B.quitar_adjunto(m, nombre),
                                       self._adjuntos_igual(esperado))
        return {"asunto": d["asunto"], "quitado": nombre, "adjuntos": d["adjuntos"], "entry_id": id_de(nueva)}

    def reemplazar_adjunto(self, entry_id, archivo, nombre=None):
        ruta = os.path.abspath(archivo)
        if not os.path.isfile(_ruta_larga(ruta)):
            raise FileNotFoundError(f"adjunto nuevo no encontrado: {ruta}")
        objetivo = nombre or os.path.basename(ruta)
        nuevo = os.path.basename(ruta)

        def cambiar(msg):
            B.quitar_adjunto(msg, objetivo)
            B.agregar_adjunto(msg, _ruta_larga(ruta), nuevo)

        def esperado(a):
            out = [n.casefold() for n in a]
            out.remove(objetivo.casefold())
            return out + [nuevo.casefold()]

        nueva, _, d = self._reescribir(entry_id, cambiar, self._adjuntos_igual(esperado))
        return {"asunto": d["asunto"], "reemplazado": objetivo, "nuevo": nuevo, "adjuntos": d["adjuntos"],
                "entry_id": id_de(nueva)}

    def abrir(self, entry_id):
        cab = self._cab(entry_id)
        self._llamar("abrir", id=cab["id"])
        return f">> abierto en ventana: {cab.get('asunto') or ''}"

    def prueba(self, send=True, draft=False):
        if send:
            self._no("prueba con envío", SIN_ENVIO + "; usá --draft o --display")
        asunto, cuerpo, nota = politicas.prueba()
        destino = self._smtp(self._cuenta(None))
        if not destino:
            raise RuntimeError("la cuenta predeterminada de Thunderbird no tiene dirección propia")
        self._redactar("prueba", "nuevo", detalles={"to": [destino], "subject": asunto}, cuerpo_html=cuerpo,
                       draft=draft, opciones={})          # como `prueba_acceso` de Outlook: sin puntos de armado
        if draft:
            return f">> prueba en BORRADORES para {destino}.{nota}"
        return f">> prueba abierta para revision ({destino}).{nota}"

    # --- importar un árbol de .eml ---------------------------------------------------------------------------
    @staticmethod
    def _clave(datos):
        """Con qué se reconoce un mail ya importado: su `Message-ID` normalizado; sin él, la huella del asunto, la
        fecha UTC al segundo y el remitente. Lee solo las cabeceras."""
        msg = BytesParser(policy=compat32).parsebytes(datos, headersonly=True)
        mid = huella_eml.normalizar_message_id(huella_eml.valor_header(msg, "Message-ID"))
        if mid:
            return ("mid", mid)
        return ("sin_mid", asunto_sha1(huella_eml.decodificar_asunto(msg.get("Subject"))),
                huella_eml.fecha_utc(huella_eml.valor_header(msg, "Date")),
                huella_eml.direccion_normalizada(huella_eml.remitente(msg)))

    def _claves_del_destino(self, carpeta_id, con_crudo):
        """El conjunto de claves de lo que ya está en una carpeta. Por `Message-ID` alcanza con la lista; si el árbol
        trae mails sin `Message-ID`, se lee el crudo de cada uno (Thunderbird inventa un `Message-ID` para los que no
        lo tienen: no sirve para comparar)."""
        cabs = self._llamar("listar", carpeta=carpeta_id, n=_TODO)
        claves = set()
        for cab in cabs:
            if con_crudo:
                datos = base64.b64decode(self._llamar("crudo", id=cab["id"])["b64"])
                claves.add(self._clave(datos))
            else:
                mid = huella_eml.normalizar_message_id(cab.get("message_id"))
                if mid:
                    claves.add(("mid", mid))
        return claves

    @staticmethod
    def _hijo(nodos, padre, nombre):
        """La carpeta hija de `padre` con ese nombre, sin mayúsculas ni blancos de borde (así las busca `_bajar`)."""
        buscado = nombre_en_cliente(nombre).strip().casefold()
        return next((h for h in _hijos(nodos, padre["id"]) if (h["nombre"] or "").strip().casefold() == buscado),
                    None)

    def _contar(self, cuenta_id):
        return {c["id"]: c.get("total") for c in self._llamar("carpetas", cuenta=cuenta_id, conteo=True)}

    def importar(self, origen, cuenta=None, raiz=None, aplicar=False, progreso=None):
        """Un árbol de `.eml` a la casilla (CONTRATO §2.6). Ensayo por defecto: por carpeta, cuántos mails hay en el
        árbol, cuántos ya están y cuántos entrarían. Con `aplicar`: crea las carpetas que faltan (con el nombre exacto),
        importa lo que no está y relee el conteo de cada carpeta.

        `{cuenta, raiz, aplicar, ok, carpetas: [{ruta, niveles, existe, en_arbol, repetidos, ya_estan, entrarian,
        antes, errores y, con `aplicar`, creada, importados, despues, ok}], totales, sin_carpeta, ignorados,
        errores}`. `ok` es que no hubo ningún error y que, después de importar, cada carpeta tiene lo que tenía más lo
        importado."""
        arbol = leer_arbol_eml(_ruta_larga(origen))
        a = self._cuenta(cuenta)
        nodos = self._llamar("carpetas", cuenta=a["id"], conteo=True)
        base = self._carpeta(raiz or "raiz", a, conteo=True)
        informe = {"cuenta": self._smtp(a) or a["nombre"], "raiz": raiz or "raiz", "aplicar": bool(aplicar),
                   "ok": True, "carpetas": [], "sin_carpeta": len(arbol["sueltos"]),
                   "ignorados": arbol["ignorados"], "errores": list(arbol["errores"])}
        if arbol["sueltos"]:
            informe["errores"].append(f"{len(arbol['sueltos'])} .eml cuelgan directo del origen, sin carpeta: no "
                                      f"se importan")
        # El plan: de cada carpeta del árbol, dónde va (si existe) y qué claves trae. Una carpeta del primer nivel
        # que la casa fusiona va a la carpeta especial del cliente (CONTRATO §2.6).
        fusionar = politicas.carpetas_especiales()
        por_niveles = {(): base}
        plan = []
        # Dos carpetas del árbol pueden ir al mismo destino (las que se fusionan en una especial): comparten lo que el
        # destino ya tiene y las claves vistas, para que un mail que está en las dos entre una sola vez.
        ya_por_destino, vistas_por_destino = {}, {}
        for c in arbol["carpetas"]:
            niveles = tuple(c["niveles"])
            padre = por_niveles.get(niveles[:-1])
            claves, errores = [], []
            uso = fusionar.get(niveles[0].strip().casefold()) if len(niveles) == 1 else None
            if uso:
                nodo = _especial(nodos, uso)
                if nodo is None:
                    errores.append(f"la casilla todavía no tiene su carpeta especial «{uso}»: creala en Thunderbird "
                                   f"(o usala una vez) y repetí")
            else:
                nodo = self._hijo(nodos, padre, niveles[-1]) if padre is not None else None
            por_niveles[niveles] = nodo
            for ruta in c["archivos"]:
                try:
                    with open(ruta, "rb") as fh:
                        claves.append(self._clave(fh.read()))
                except OSError as e:
                    claves.append(None)
                    errores.append(f"no se pudo leer {os.path.basename(ruta)}: {e.__class__.__name__}")
            if nodo is not None and "outbox" in (nodo.get("especial") or []):
                errores.append("la Bandeja de salida no se importa (CONTRATO §4.7)")
                ya = set()
            elif nodo is not None:
                sin_mid = any(k and k[0] == "sin_mid" for k in claves)
                previo = ya_por_destino.get(nodo["id"])
                if previo is None or (sin_mid and not previo[0]):
                    previo = ya_por_destino[nodo["id"]] = (sin_mid, self._claves_del_destino(nodo["id"], sin_mid))
                ya = previo[1]
            else:
                ya = set()
            vistas = vistas_por_destino.setdefault(nodo["id"], set()) if nodo is not None else set()
            pendientes, repetidos, ya_estan = [], 0, 0
            for ruta, k in zip(c["archivos"], claves):
                if k is None:
                    continue
                if k in vistas:
                    repetidos += 1
                elif k in ya:
                    vistas.add(k)
                    ya_estan += 1
                else:
                    vistas.add(k)
                    pendientes.append(ruta)
            fila = {"ruta": "/".join(niveles), "niveles": list(niveles), "existe": nodo is not None,
                    "especial": uso, "destino": (nodo or {}).get("nombre"),
                    "en_arbol": len(c["archivos"]), "repetidos": repetidos, "ya_estan": ya_estan,
                    "entrarian": len(pendientes), "antes": (nodo.get("total") or 0) if nodo is not None else 0,
                    "errores": errores}
            plan.append((fila, pendientes, nodo))
            informe["carpetas"].append(fila)
        if aplicar:
            self._aplicar_importar(a, base, plan, informe, progreso)
        for fila in informe["carpetas"]:
            informe["errores"].extend(f"{fila['ruta']}: {e}" for e in fila["errores"])
        informe["totales"] = {k: sum(f[k] for f in informe["carpetas"])
                              for k in ("en_arbol", "repetidos", "ya_estan", "entrarian")}
        if aplicar:
            informe["totales"]["importados"] = sum(f["importados"] for f in informe["carpetas"])
        informe["ok"] = not informe["errores"] and all(f.get("ok", True) for f in informe["carpetas"])
        return informe

    def _importar_uno(self, carpeta_id, datos):
        """Importa un mail. Uno sin `Message-ID` va con una espera corta: Thunderbird lo importa pero no contesta, así
        que si se vence la espera se relee la carpeta y se lo busca por su huella (asunto, fecha y remitente)."""
        clave = self._clave(datos)
        sin_mid = clave[0] == "sin_mid"
        try:
            self._llamar("importar", espera=ESPERA_SIN_MID if sin_mid else None, carpeta=carpeta_id,
                         propiedades={"read": True}, b64=base64.b64encode(datos).decode("ascii"))
        except puente.ErrorComplemento as e:
            if not (sin_mid and e.tipo == "Tiempo"):
                raise
            if clave not in self._claves_del_destino(carpeta_id, True):
                raise RuntimeError(f"Thunderbird no contestó y el mail (sin Message-ID) no está en la carpeta "
                                      f"al releerla") from None

    def _aplicar_importar(self, a, base, plan, informe, progreso):
        """Crea lo que falta, importa y relee el conteo (ver `importar`)."""
        nodos_por_niveles = {(): base}
        hechos = 0
        for fila, pendientes, nodo in plan:
            niveles = tuple(fila["niveles"])
            fila.update({"creada": False, "importados": 0})
            padre = nodos_por_niveles.get(niveles[:-1])
            if nodo is None and padre is not None and not fila["especial"]:
                try:
                    nodo = self._llamar("crear_carpeta", padre=padre["id"], nombre=nombre_en_cliente(niveles[-1]))
                    fila["creada"] = True
                    self._arboles.clear()
                except puente.PuenteAusente:
                    raise
                except Exception as e:
                    fila["errores"].append(f"no se pudo crear la carpeta: {e.__class__.__name__}: {e}"[:300])
            nodos_por_niveles[niveles] = nodo
            if nodo is None or "outbox" in (nodo.get("especial") or []):
                continue
            fila["_id"] = nodo["id"]
            for ruta in pendientes:
                try:
                    with open(ruta, "rb") as fh:
                        datos = fh.read()
                    self._importar_uno(nodo["id"], datos)
                    fila["importados"] += 1
                    hechos += 1
                except puente.PuenteAusente:
                    raise
                except Exception as e:
                    fila["errores"].append(f"{os.path.basename(ruta)}: {e.__class__.__name__}: {e}"[:300])
                if progreso and hechos and hechos % PROGRESO_CADA == 0:
                    progreso(hechos)
        # La relectura: el conteo de cada carpeta tiene que ser lo que tenía más lo importado. Thunderbird tarda un
        # instante en actualizarlo: se vuelve a mirar unas veces antes de dar la diferencia por cierta.
        # Las filas que van al mismo destino se verifican juntas: lo que tenía más lo que importaron todas.
        esperado_por_id = {}
        for f in informe["carpetas"]:
            if "_id" in f:
                antes, suma = esperado_por_id.get(f["_id"], (f["antes"], 0))
                esperado_por_id[f["_id"]] = (antes, suma + f["importados"])
        esperado_por_id = {k: antes + suma for k, (antes, suma) in esperado_por_id.items()}
        conteo = {}
        for intento in range(REINTENTOS_CONTEO):
            conteo = self._contar(a["id"])
            if all(conteo.get(k) == v for k, v in esperado_por_id.items()):
                break
            if intento < REINTENTOS_CONTEO - 1:
                time.sleep(ESPERA_CONTEO)
        for f in informe["carpetas"]:
            nid = f.pop("_id", None)
            f["despues"] = conteo.get(nid) if nid is not None else None
            esperado = esperado_por_id.get(nid)
            if nid is not None and f["despues"] != esperado:
                f["errores"].append(f"el conteo da {f['despues']} y tendría que dar {esperado}")
            f["ok"] = nid is not None and not f["errores"]
