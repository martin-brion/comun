"""Lo que mostró el ensayo de una corrida, para la tarjeta de su aplicación (0.1.0-dev.4). Puro: sin motor ni disco.

Un script que escribe con el contrato común de ensayo y aplicación imprime en su ensayo la propuesta legible y, en una línea
sola, `huella: <hex>`; para aplicar pide el mismo comando más `--huella <hex>`. Esa huella la pone la herramienta, nunca el
modelo (`--huella` es un flag reservado): la toma del ensayo guardado de ESA corrida.

- **Qué es la misma corrida.** La clave ata persona, repo, script, argumentos, el contenido del script, el commit de su repo y
  el contenido de cada archivo que nombra un argumento, medidos DESPUÉS del ensayo (si el ensayo deja un archivo de los
  argumentos, cuenta como quedó). No ata la herramienta: un ensayo con `script_ensayar` vale para `script_aplicar` y para
  `script_operacion` sobre el mismo script con los mismos argumentos.
- **La tarjeta lo muestra primero** (lo que la persona entiende) y la corrida al final. La huella de la tarjeta suma la del
  ensayo: lo que se aprueba es esa corrida con esa huella.
- **Se gasta al aplicar**, salga como salga: repetir una escritura de resultado incierto pide ensayar de nuevo.
- Vive en la memoria del proceso: tras un reinicio no hay ensayo y la tarjeta sale sin él (el script que pide su huella no
  escribe sin ella: hay que ensayar de nuevo).
"""
import hashlib
import json
import re
import time
import unicodedata

VIGENCIA_S = 1800
TOPE_POR_PERSONA = 32
SALIDA_MAX = 20000
# La línea de la huella del ensayo: SOLO `huella: <hex>` (o `huella del ensayo: <hex>`), anclada. Un dato del plan impreso en
# medio de otra línea no cuenta; dos huellas distintas anulan las dos (un dato pudo inyectar la segunda).
_HUELLA_SALIDA = re.compile(r"^[ \t]*huella(?:[ \t]+del[ \t]+ensayo)?[ \t]*[:=][ \t]*`?([0-9a-fA-F]{64})`?[ \t]*\r?$", re.I | re.M)
_LINEA_HUELLA = re.compile(r"^[ \t]*huella(?:[ \t]+del[ \t]+ensayo)?[ \t]*[:=].*$", re.I)
# La línea que el contrato común imprime al final del ensayo para quien lo corre a mano: en el bot el flag y la huella los pone
# la herramienta, y leerla le hacía escribir `--huella` al agente.
_LINEA_PARA_APLICAR = re.compile(r"^[ \t]*ENSAYO:.*(?:--apply|--aplicar).*--huella.*$", re.I)
_VISIBLES = ("\n", "\t", " ")
_PROHIBIDAS = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")

_GUARDADOS = {}       # login -> {clave: {"huella", "salida", "ts"}}


def huella_de_salida(texto):
    """La huella que imprimió el ensayo, en su propia línea; "" si ninguna o si hay dos distintas."""
    distintas = {h.lower() for h in _HUELLA_SALIDA.findall(texto or "")}
    return next(iter(distintas)) if len(distintas) == 1 else ""


def clave(login, repo, script, argv, sha_script, commit, archivos):
    cuerpo = json.dumps(["script_kb_ensayo/1", login, repo, script, list(argv), sha_script, commit,
                         sorted((archivos or {}).items())], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(cuerpo.encode()).hexdigest()


def _vigentes(login):
    ahora = time.time()
    datos = {k: v for k, v in _GUARDADOS.get(login, {}).items() if 0 <= ahora - v["ts"] <= VIGENCIA_S}
    _GUARDADOS[login] = datos
    return datos


def guardar(login, clave_ensayo, salida, rc):
    """El ensayo de esa corrida, si terminó bien; uno que falló borra el anterior (no hay propuesta vigente)."""
    datos = _vigentes(login)
    if rc != 0:
        datos.pop(clave_ensayo, None)
        return
    datos[clave_ensayo] = {"huella": huella_de_salida(salida), "salida": str(salida or "")[:SALIDA_MAX + 1],
                           "ts": time.time()}
    if len(datos) > TOPE_POR_PERSONA:
        for k, _ in sorted(datos.items(), key=lambda kv: kv[1]["ts"])[:len(datos) - TOPE_POR_PERSONA]:
            datos.pop(k, None)


def buscar(login, clave_ensayo):
    """{"huella", "salida"} del ensayo vigente de esa corrida, o None."""
    return _vigentes(login).get(clave_ensayo)


def gastar(login, clave_ensayo):
    _vigentes(login).pop(clave_ensayo, None)


def texto_para_tarjeta(salida):
    """Lo que la persona ve del ensayo: sin la línea de la huella ni la de «para aplicar, el mismo comando con --huella» (eso
    lo pone la herramienta), y con todo lo que no se ve escrito (un control, un override bidi) para que no esconda nada."""
    lineas = [l for l in str(salida or "").replace("\r\n", "\n").split("\n")
              if not _LINEA_HUELLA.fullmatch(l) and not _LINEA_PARA_APLICAR.fullmatch(l)]
    texto = "\n".join(lineas).strip("\n")
    return "".join(c if c in _VISIBLES or unicodedata.category(c) not in _PROHIBIDAS
                   else "\\u%04x" % ord(c) if ord(c) <= 0xFFFF else "\\U%08x" % ord(c) for c in texto)


def bloque(texto):
    """`texto` como bloque de código que no puede cerrar desde adentro (cerco más largo que su racha de acentos graves)."""
    racha = max((len(m) for m in re.findall(r"`+", texto)), default=0)
    cerco = "`" * max(3, racha + 1)
    return f"{cerco}\n{texto}\n{cerco}"
