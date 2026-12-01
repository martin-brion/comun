r"""clasificar.py - clasificacion de un mensaje (`clasificacion.json` = el JUICIO -- carpetas
especiales, umbrales de spam, Precedence de boletin; ESTE archivo = el MECANISMO). `ingerir.py` es el
UNICO llamador: nada de este modulo toca disco salvo `cargar_clasificacion`, ni conoce padrón, área ni
bucket (eso sigue siendo, únicamente, `nucleo/modelo.py`).

Clases posibles, en el orden en que se deciden (la primera regla que matchea gana -- CONTRATO.md §5.4):
    no_deseado   carpeta "Correo electrónico no deseado"                          -> descartado
    eliminados   carpeta "Elementos eliminados"  (salvo --eliminados entra)        -> descartado
    borrador     carpeta "Borradores" / "Bandeja de salida"                        -> descartado
    cuarentena   score de SpamAssassin o Rspamd por encima del umbral configurado  -> va a _cuarentena
    boletin      List-Unsubscribe, o Precedence: bulk|list                        -> se guarda, marcado
    negocio      lo que no matcheo ninguna regla anterior                          -> se guarda

Ojo: esto decide la clase de UN mensaje AISLADO. `ingerir.py` aplica esto SOLO la primera vez que ve
una clave de dedupe determinada; una vez que una clave ya está guardada (de este lote o de un lote
anterior, vía el registro del store), cualquier otra copia es "duplicado" sin pasar por acá de nuevo
-- ver el docstring de `ingerir.py` sobre por qué esa capa vive afuera de este módulo.
"""
import json

from . import puntos
from .errores import ConfigError
from .nucleo import headers

#: Cómo se anota el puntaje que no vino en el mensaje si ningún proveedor de `captura` lo dice.
ETIQUETA_SCORE = "rspamd(metadatos)"


def etiqueta_score():
    """El nombre con que se anota el puntaje que vino de los metadatos: el del proveedor de `captura` (CONTRATO
    §2.3); sin proveedor configurado, el de siempre."""
    try:
        return puntos.proveedor("captura").etiqueta_score
    except ConfigError:
        return ETIQUETA_SCORE


def cargar_clasificacion(ruta):
    """Lee y valida lo mínimo de `clasificacion.json`: que existan las claves que el resto del módulo
    da por sentadas (fail-closed: un archivo a medio editar no debe clasificar todo como "negocio" por
    default silencioso)."""
    with open(ruta, encoding="utf-8") as fh:
        cfg = json.load(fh)
    for clave in ("carpetas", "spam", "boletin", "dominios_sensibles"):
        if clave not in cfg:
            raise ValueError(f"clasificacion.json: falta la clave {clave!r}")
    for sub in ("no_deseado", "eliminados", "borrador", "enviados"):
        if sub not in cfg["carpetas"]:
            raise ValueError(f"clasificacion.json: falta carpetas.{sub}")
    for umbral in ("spamassassin_umbral", "rspamd_umbral"):
        if umbral not in cfg["spam"]:
            raise ValueError(f"clasificacion.json: falta spam.{umbral}")
    return cfg


def _carpeta_matchea(carpeta, nombres):
    """`carpeta` (ruta normalizada, separador '/') es alguno de `nombres` o una subcarpeta de uno."""
    carpeta = carpeta or ""
    for nombre in nombres:
        if carpeta == nombre or carpeta.startswith(nombre + "/"):
            return True
    return False


def es_enviados(carpeta, cfg):
    """True si `carpeta` es (o cuelga de) la carpeta de Enviados -- usado por la conciliación para el
    reparto "% con Message-ID (Enviados aparte)" de CONTRATO §5.4, no para descartar nada."""
    return _carpeta_matchea(carpeta, cfg["carpetas"]["enviados"])


def clasificar_carpeta(carpeta, cfg, eliminados_entra):
    """"no_deseado" | "eliminados" | "borrador" | None (ninguna regla de carpeta aplica)."""
    if _carpeta_matchea(carpeta, cfg["carpetas"]["no_deseado"]):
        return "no_deseado"
    if not eliminados_entra and _carpeta_matchea(carpeta, cfg["carpetas"]["eliminados"]):
        return "eliminados"
    if _carpeta_matchea(carpeta, cfg["carpetas"]["borrador"]):
        return "borrador"
    return None


def evaluar_spam(msg, cfg, score_rspamd=None):
    """(es_spam, motivo_o_None): compara contra los DOS motores (un mensaje puede traer las dos
    cabeceras si pasó por SpamAssassin en su momento y después por Rspamd en la recaptura); alcanza con
    que UNO supere su umbral.

    `score_rspamd`: el veredicto de Rspamd que NO viene en el mensaje (la copia BCC de la captura viva no lo
    trae) y que `ingerir.py` saca de los metadatos del server por Message-ID. Se INYECTA: este
    módulo no lee disco. Si el mensaje trae su propio header de Rspamd, manda el header."""
    marcado_sa, score_sa = headers.puntaje_spamassassin(msg)
    if score_sa is not None and score_sa >= cfg["spam"]["spamassassin_umbral"]:
        return True, f"spamassassin score={score_sa}>={cfg['spam']['spamassassin_umbral']}"
    score_rs = headers.puntaje_rspamd(msg)
    origen = "rspamd"
    if score_rs is None and score_rspamd is not None:
        score_rs, origen = score_rspamd, etiqueta_score()
    if score_rs is not None and score_rs >= cfg["spam"]["rspamd_umbral"]:
        return True, f"{origen} score={score_rs}>={cfg['spam']['rspamd_umbral']}"
    return False, None


def clasificar_mensaje(msg, carpeta, cfg, eliminados_entra, score_rspamd=None):
    """{"clase", "motivo"} de UN mensaje ya parseado (`email.message.Message`), aislado (sin mirar
    dedupe: eso lo resuelve `ingerir.py` ANTES de llamar acá). `motivo` es SOLO diagnóstico (va a
    conciliacion.json/informe.txt, nunca contenido de correo). `score_rspamd`: ver `evaluar_spam`."""
    por_carpeta = clasificar_carpeta(carpeta, cfg, eliminados_entra)
    if por_carpeta:
        return {"clase": por_carpeta, "motivo": f"carpeta:{carpeta}"}
    es_spam, motivo_spam = evaluar_spam(msg, cfg, score_rspamd=score_rspamd)
    if es_spam:
        return {"clase": "cuarentena", "motivo": motivo_spam}
    if headers.es_boletin(msg, cfg["boletin"]["precedence"]):
        motivo = ("list-unsubscribe" if headers.valor_header(msg, "List-Unsubscribe")
                  else f"precedence={headers.valor_header(msg, 'Precedence')}")
        return {"clase": "boletin", "motivo": motivo}
    return {"clase": "negocio", "motivo": None}
