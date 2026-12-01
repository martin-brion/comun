"""Lo que mostró el ensayo de una corrida, para la tarjeta de su aplicación (0.1.0-dev.4). Puro: sin motor ni disco.

Un script que escribe con el contrato común de ensayo y aplicación imprime en su ensayo la propuesta legible y, en una línea
sola, `huella: <hex>`; para aplicar pide el mismo comando más `--huella <hex>`. Esa huella la pone la herramienta, nunca el
modelo (`--huella` es un flag reservado): la toma del ensayo guardado de ESA corrida.

- **Qué es la misma corrida.** La clave ata persona, repo, script, argumentos, el contenido del script, el commit de su repo y
  de sus dependencias, lo que recibe en el ejecutor (credenciales, destinos y entorno efectivos) y el contenido de cada archivo
  que nombra un argumento. Los archivos que ya estaban se miden ANTES del ensayo y tienen que seguir iguales al terminar (si
  cambiaron durante el ensayo, no queda guardado: no se sabe con qué contenido corrió); los que el ensayo creó cuentan como
  quedaron. El código y los commits, iguales antes y después. No ata la herramienta: un ensayo con `script_ensayar` vale para
  `script_aplicar` y para `script_operacion` si la corrida y lo que recibe son los mismos.
- **La tarjeta lo muestra primero** (lo que la persona entiende) y la corrida al final. La huella de la tarjeta suma la del
  ensayo: lo que se aprueba es esa corrida con esa huella. Si no entra entero, no se recorta: la tarjeta lo dice.
- **Mientras su tarjeta espera, no vence.** Un ensayo que llegó a una tarjeta queda fijado hasta que se aplica (o hasta que
  la persona tiene más de TOPE_FIJADOS tarjetas así). Uno que nunca llegó a una tarjeta vence a los VIGENCIA_S.
- **Se gasta al aplicar**, salga como salga: repetir una escritura de resultado incierto pide ensayar de nuevo.
- Vive en la memoria del proceso: tras un reinicio no hay ensayo y la tarjeta se mide sin él (otra huella: no se aplica la
  aprobada antes; hay que ensayar de nuevo).
"""
import hashlib
import json
import re
import time
import unicodedata

VIGENCIA_S = 1800
TOPE_POR_PERSONA = 32
TOPE_FIJADOS = 16
SALIDA_MAX = 20000
# La línea de la huella del ensayo: SOLO `huella: <hex de 64>` (o `huella del ensayo: <hex>`), anclada. Un dato del plan impreso
# en medio de otra línea no cuenta; dos huellas distintas anulan las dos (un dato pudo inyectar la segunda).
_HUELLA = r"^[ \t]*huella(?:[ \t]+del[ \t]+ensayo)?[ \t]*[:=][ \t]*`?([0-9a-fA-F]{64})`?[ \t]*\r?$"
_HUELLA_SALIDA = re.compile(_HUELLA, re.I | re.M)
_LINEA_HUELLA = re.compile(_HUELLA, re.I)
# La línea que el contrato común imprime al final del ensayo para quien lo corre a mano («Para aplicar, el mismo comando con
# --apply --huella <hex>»): en el bot el flag y la huella los pone la herramienta, y leerla le hacía escribir `--huella` al agente.
# Solo esa forma exacta: cualquier otra línea se muestra.
_LINEA_PARA_APLICAR = re.compile(r"^ENSAYO: no escrib[ií] nada\. Para aplicar, el mismo comando con --apply --huella "
                                 r"[0-9a-fA-F]{64}\r?$")
_VISIBLES = ("\n", "\t", " ")
_PROHIBIDAS = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")

_GUARDADOS = {}       # login -> {clave: {"huella", "salida", "recortada", "ts", "fijado"}}


def huella_de_salida(texto):
    """La huella que imprimió el ensayo, en su propia línea; "" si ninguna o si hay dos distintas."""
    distintas = {h.lower() for h in _HUELLA_SALIDA.findall(texto or "")}
    return next(iter(distintas)) if len(distintas) == 1 else ""


def efectivo(credenciales, destinos, entorno, por_defecto):
    """Lo que el script recibe de verdad en el ejecutor, comparable entre herramientas: None es el default del motor."""
    return {"credenciales": sorted(por_defecto if credenciales is None else credenciales),
            "destinos": "instancia" if destinos is None else sorted(destinos),
            "entorno": dict(sorted((entorno or {}).items()))}


def clave(login, repo, script, argv, sha_script, commits, recibe, archivos):
    cuerpo = json.dumps(["script_kb_ensayo/2", login, repo, script, list(argv), sha_script, sorted((commits or {}).items()),
                         recibe, sorted((archivos or {}).items())], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(cuerpo.encode()).hexdigest()


def estable(antes, despues):
    """(True, archivos para la clave) si el ensayo corrió sobre lo que se midió antes: el mismo código y commits, y cada archivo
    que ya estaba, igual al terminar; los que creó, como quedaron. (False, motivo) si no."""
    if antes["sha"] != despues["sha"] or antes["commits"] != despues["commits"]:
        return False, "el script o su repo cambiaron mientras corría el ensayo"
    cambiados = [a for a, h in antes["archivos"].items() if despues["archivos"].get(a) != h]
    if cambiados:
        return False, ("cambió durante el ensayo " + ", ".join(cambiados[:3]) + " (si es un archivo de salida del script, que "
                       "no exista antes de ensayar)")
    return True, dict(despues["archivos"])


def _vigentes(login):
    ahora = time.time()
    datos = {k: v for k, v in _GUARDADOS.get(login, {}).items() if v["fijado"] or 0 <= ahora - v["ts"] <= VIGENCIA_S}
    _GUARDADOS[login] = datos
    return datos


def guardar(login, clave_ensayo, salida, rc):
    """El ensayo de esa corrida, si terminó bien; uno que falló borra el anterior (no hay propuesta vigente). Uno fijado (su
    tarjeta espera) no lo borra un reensayo que falla ni lo desfija uno que muestra lo mismo; uno que muestra otra cosa lo
    reemplaza, y la tarjeta que esperaba, atada al que mostró (identidad), ya no se aplica: el agente la vuelve a proponer."""
    datos = _vigentes(login)
    previo = datos.get(clave_ensayo)
    fijado = previo is not None and previo["fijado"]
    if rc != 0:
        if not fijado:
            datos.pop(clave_ensayo, None)
        return
    salida = str(salida or "")
    nuevo = {"huella": huella_de_salida(salida), "salida": salida[:SALIDA_MAX], "recortada": len(salida) > SALIDA_MAX,
             "ts": time.time(), "fijado": False}
    if fijado and identidad(nuevo) == identidad(previo):
        return                                  # el mismo ensayo (la misma identidad que ata la tarjeta): sigue fijado
    datos[clave_ensayo] = nuevo
    libres = sorted((kv for kv in datos.items() if not kv[1]["fijado"]), key=lambda kv: kv[1]["ts"])
    for k, _ in libres[:max(0, len(libres) - TOPE_POR_PERSONA)]:
        datos.pop(k, None)


def buscar(login, clave_ensayo):
    """{"huella", "salida", "recortada"} del ensayo vigente de esa corrida, o None."""
    return _vigentes(login).get(clave_ensayo)


def fijar(login, clave_ensayo):
    """El ensayo llegó a una tarjeta: no vence mientras ella espera (hasta TOPE_FIJADOS por persona; el más viejo cede)."""
    datos = _vigentes(login)
    if clave_ensayo not in datos:
        return
    datos[clave_ensayo]["fijado"] = True
    fijados = sorted((kv for kv in datos.items() if kv[1]["fijado"]), key=lambda kv: kv[1]["ts"])
    for k, _ in fijados[:max(0, len(fijados) - TOPE_FIJADOS)]:
        datos.pop(k, None)


def identidad(ensayo):
    """Qué ensayo mostró la tarjeta: entra en su huella. Sin ensayo, "sin-ensayo": si la tarjeta lo mostró y después se perdió
    (un reinicio), la huella es otra y no se aplica."""
    if not ensayo:
        return "sin-ensayo"
    return hashlib.sha256(json.dumps([ensayo["huella"], ensayo["salida"], ensayo["recortada"]]).encode()).hexdigest()


def gastar(login, clave_ensayo):
    _vigentes(login).pop(clave_ensayo, None)


def texto_para_tarjeta(salida):
    """Lo que la persona ve del ensayo: sin la línea de su huella ni la de «para aplicar, el mismo comando con --huella» (eso lo
    pone la herramienta), y con todo lo que no se ve escrito (un control, un override bidi) para que no esconda nada."""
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


def largo(texto):
    """Como cuenta el canal: en unidades UTF-16 (un emoji fuera del plano básico ocupa dos)."""
    return len(texto.encode("utf-16-le")) // 2


NO_ENTRA = ("lo que mostró el ensayo no entra entero en la tarjeta y la persona no puede aprobar lo que no ve: partí la "
            "corrida (menos comprobantes o registros por vez), ensayá cada parte y proponelas de a una")


def seccion(rotulo, ensayo, presupuesto):
    """La sección de la tarjeta con lo que mostró el ensayo, entera, si entra en `presupuesto` (medida terminada, con el
    bloque); si no entra (o se guardó recortado), None: no hay tarjeta (quien llama levanta NO_ENTRA). Nunca recortada."""
    if ensayo.get("recortada"):
        return None
    texto = texto_para_tarjeta(ensayo.get("salida", ""))
    entera = f"{rotulo}:\n" + bloque(texto or "(no mostró nada)")
    return entera if largo(entera) <= presupuesto else None
