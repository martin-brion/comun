r"""metadatos.py - lo que la copia BCC de la captura viva NO trae, leído de `meta/AAAAMMDD.jsonl` por Message-ID.

La copia que recibe la casilla de archivo (por BCC) es el mensaje ORIGINAL: sin veredicto de Rspamd ni sobre de
Postfix. Los dos los guarda un proceso del servidor de correo en archivos diarios (CONTRATO §5.9) que se traen al
servicio. Este módulo los indexa por Message-ID
normalizado (`headers.normalizar_message_id`, la misma normalización que la clave de dedupe):

    Metadatos.cargar(dir, desde_dia=None)   lee los .jsonl (deduplica: el proceso que los escribe puede repetir tras un corte)
    estado(mid)    "completo" (hay Rspamd Y Postfix fuera del BCC) | "parcial" (uno de los dos) | "ausente"
    score(mid)     el mayor puntaje de Rspamd para ese Message-ID, o None
    sobre(mid)     {"destinatarios": [...], "ses_ids": [...]}: entregas[].to / orig_to de los registros de Postfix
                   que NO son la copia BCC (`bcc: true`) y sin las casillas de archivo (`archivo@`, `archivo+x@`);
                   los `ses_id` que puso SES en lo que salió por él

Sin juicio de negocio: qué dirección es propia, qué umbral es spam y qué pasa con lo que no tiene metadatos lo
deciden `ingerir.py`, `clasificar.py` y `nucleo/modelo.py`. La única I/O es `cargar`.
"""
import collections
import json
from pathlib import Path

from ... import config
from ...nucleo import headers

#: Partes locales de las casillas de archivo (`captura.locales_archivo`).
LOCALES_ARCHIVO = tuple(config.valor("captura.locales_archivo"))


def es_casilla_archivo(direccion, locales=LOCALES_ARCHIVO):
    """`archivo@<dom>` o `archivo+<id>@<dom>`: la cinta transportadora, nunca un participante."""
    local = (direccion or "").strip().lower().rsplit("@", 1)[0]
    return any(local == l or local.startswith(l + "+") for l in locales)


def _mid(valor):
    return headers.normalizar_message_id(valor)


class Metadatos:
    def __init__(self, registros=(), locales_archivo=LOCALES_ARCHIVO):
        self.locales_archivo = tuple(locales_archivo)
        self.rspamd = collections.defaultdict(list)
        self.postfix = collections.defaultdict(list)
        self.huecos = []
        self.lineas_invalidas = 0
        vistos = set()
        for r in registros:
            clave = json.dumps(r, sort_keys=True, ensure_ascii=False)
            if clave in vistos:
                continue
            vistos.add(clave)
            tipo = r.get("t")
            if tipo == "hueco":
                self.huecos.append(r)
                continue
            mid = _mid(r.get("message_id"))
            if not mid:
                continue
            if tipo == "rspamd":
                self.rspamd[mid].append(r)
            elif tipo == "postfix":
                self.postfix[mid].append(r)

    @classmethod
    def cargar(cls, directorio, desde_dia=None, **kw):
        """Lee `<directorio>/AAAAMMDD.jsonl` (los de `desde_dia` en adelante, si se da). Una línea ilegible se
        cuenta en `lineas_invalidas` y se saltea (un corte a mitad de escritura en el VPS)."""
        registros, invalidas = [], 0
        for ruta in sorted(Path(directorio).glob("*.jsonl")):
            if desde_dia and ruta.stem < desde_dia:
                continue
            with open(ruta, encoding="utf-8", errors="replace") as fh:
                for linea in fh:
                    linea = linea.strip()
                    if not linea:
                        continue
                    try:
                        registros.append(json.loads(linea))
                    except ValueError:
                        invalidas += 1
        m = cls(registros, **kw)
        m.lineas_invalidas = invalidas
        return m

    def _postfix_validos(self, mid):
        return [r for r in self.postfix.get(_mid(mid), ()) if not r.get("bcc")]

    def estado(self, mid):
        mid = _mid(mid)
        tiene_r = bool(self.rspamd.get(mid))
        tiene_p = bool(self._postfix_validos(mid))
        if tiene_r and tiene_p:
            return "completo"
        if tiene_r or tiene_p:
            return "parcial"
        return "ausente"

    def score(self, mid):
        puntajes = []
        for r in self.rspamd.get(_mid(mid), ()):
            try:
                puntajes.append(float(r.get("score")))
            except (TypeError, ValueError):
                continue
        return max(puntajes) if puntajes else None

    def sobre(self, mid):
        destinatarios, ses = set(), set()
        for r in self._postfix_validos(mid):
            for e in r.get("entregas") or ():
                for campo in ("to", "orig_to"):
                    d = (e.get(campo) or "").strip().lower()
                    if d and "@" in d and not es_casilla_archivo(d, self.locales_archivo):
                        destinatarios.add(d)
                if e.get("ses_id"):
                    ses.add(e["ses_id"])
        return {"destinatarios": sorted(destinatarios), "ses_ids": sorted(ses)}


# --- lo que el proveedor `captura/1` de mailcow delega acá (plugins/mailcow/captura.py)

def cargar_metadatos(fuente, desde_dia=None):
    """`Metadatos.cargar(fuente, desde_dia)`: `fuente` es la carpeta con los `AAAAMMDD.jsonl`."""
    return Metadatos.cargar(fuente, desde_dia=desde_dia)


def dias_disponibles(fuente):
    """Los días (`AAAAMMDD`) que hay en `fuente`, ordenados. Solo lectura."""
    return sorted(p.stem for p in Path(fuente).glob("*.jsonl"))
