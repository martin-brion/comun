r"""modelo.py - CASA UNICA de la funcion de lectores del archivo de correo.

Implementa, y no reimplementa nadie mas, el modelo de acceso: quien puede leer un mensaje, derivado de quienes lo
tocan (remitente, destinatarios, dueño de la casilla y marcas del cliente). Seccion por seccion:

    identidad_de, cadena                                     la identidad de cada direccion y su cadena de jefes
    participantes, valvula, area                             a que area va cada mensaje
    bucket_id, grupos_de_bucket, miembros_grupo,
    incoherencia_de_fila                                     el bucket (carpeta) y sus grupos; la fila del registro
                                                             cuadra con su carpeta
    el parametro `sombra` de miembros_grupo                  piloto: dobles de prueba, nunca cuentas reales

Los nombres de los roles, los campos del padron que los marcan y los prefijos de lista y de grupo salen de la
configuracion (`directorio.*`); sin configurar valen `direccion`, `mando_medio`, `operativo`, `DL-` y `lectores-`.

Funciones PURAS: nada de red, nada de directorio, nada de WinRM. La UNICA I/O es `cargar_padron()`, que lee del
disco el `padron_correo.json` YA CONGELADO por quien arma el padron (archivo local, no un sistema remoto). Todo lo
demas recibe el padron ya cargado (por `cargar_padron()` o `verificar_padron()`) y estructuras de datos en memoria
(direcciones, marcas, buckets): quien orquesta la I/O remota es siempre OTRO modulo.

Contrato de `padron_correo.json`:
    {"generado", "hash", "dominios_propios": [...],
     "personas": [{"sam", "nombre", "casillas": [...], "jefe": "<sam>"|null,
                   "activo", "<campo de direccion>", "<campo de mando medio>", "odoo_ids": [...],
                   "cuenta_ad": bool (default True si falta -- False = alta de directorio pendiente; la excluye
                                      de `miembros_grupo` en produccion)}],
     "listas":   [{"id": "<prefijo de lista><NOMBRE>", "casilla", "miembros": ["<sam>", …] | null}],
     "dobles":   {"<sam real>": "<cuenta de prueba>"},
     "externas": ["<direccion de dominio propio que igual es externa>", …],
     "sistema":  ["<direccion de dominio propio que no es de nadie: notificaciones, rebotes>", …],
     "overrides": [...]}

`cargar_padron()`/`verificar_padron()` devuelven ese dict AUMENTADO con indices privados
(`_personas`, `_listas`, `_por_casilla`, `_dominios_propios`, `_externas`, `_sistema`): las demas funciones
de este modulo requieren esa forma indexada (lo chequean y avisan claro si reciben el dict crudo).
"""
import hashlib
import json
from email.utils import parseaddr

from .. import config

# Lo que cambia de una instalacion a otra (CONTRATO §3.2, [directorio]); se lee al importar el modulo.
PREFIJO_LISTA = config.valor("directorio.prefijo_lista")
PREFIJO_GRUPO = config.valor("directorio.prefijo_grupo")
ROL_DIRECCION = config.valor("directorio.roles.direccion.id")
CAMPO_DIRECCION = config.valor("directorio.roles.direccion.campo")
ROL_MANDO_MEDIO = config.valor("directorio.roles.mando_medio.id")
CAMPO_MANDO_MEDIO = config.valor("directorio.roles.mando_medio.campo")
ROL_OPERATIVO = config.valor("directorio.roles.operativo.id")


EXTERNA = "externa"
DESCONOCIDA = "desconocida-propia"
SISTEMA = "sistema"

_CLAVES_PUBLICAS_PADRON = (
    "generado", "hash", "dominios_propios", "personas", "listas", "dobles", "overrides",
)


# ---------------------------------------------------------------------------------------
# Carga y verificacion (padron congelado con hash en cada lote)
# ---------------------------------------------------------------------------------------

def hash_padron(crudo):
    """Hash de contenido del padron: todo lo publico MENOS el propio campo `hash` (y menos
    cualquier indice privado `_*`, por si alguien lo llama sobre un padron ya indexado -- no
    pasa en el flujo normal, pero hace la funcion idempotente en vez de fallar en silencio).

    JSON canonico (claves ordenadas, sin espacios, `ensure_ascii`) para que el mismo contenido
    de <cualquier maquina> hashee IGUAL: es la unica forma de que `padron.py` (quien lo
    escribe) y `comun/modelo.py` (quien lo verifica) queden de acuerdo sin compartir estado.
    """
    resto = {k: v for k, v in crudo.items() if k != "hash" and not k.startswith("_")}
    canonico = json.dumps(resto, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def verificar_padron(crudo):
    """Valida el hash de un padron YA EN MEMORIA (dict, tal cual sale de `json.load`) y
    devuelve la version INDEXADA que consume el resto de este modulo. Separada de
    `cargar_padron` para poder testear con un padron sintetico sin tocar el disco.

    Rehusa (ValueError) si el hash no coincide (el archivo se edito a mano o esta corrupto)
    o si el padron tiene una casilla duplicada entre personas/listas (esa ambiguedad la tiene
    que resolver `padron.py` ANTES de escribir; el fail-closed aca es no adivinar cual vale).
    """
    esperado = hash_padron(crudo)
    if crudo.get("hash") != esperado:
        raise ValueError(
            f"hash del padron no coincide: el archivo declara {crudo.get('hash')!r}, "
            f"el contenido da {esperado!r} -- ¿se edito a mano o quedo a mitad de escribir?")
    return _indexar(crudo)


def cargar_padron(ruta):
    """Lee `padron_correo.json` de disco (I/O LOCAL, no remota) y lo verifica. `ruta` es un
    `str` o `pathlib.Path` a un archivo ya escrito por `padron.py`."""
    with open(ruta, encoding="utf-8") as fh:
        crudo = json.load(fh)
    return verificar_padron(crudo)


def _indexar(crudo):
    """Agrega los indices privados que usa el resto del modulo. No muta `crudo`: devuelve un
    dict nuevo (shallow copy + las claves `_*`)."""
    personas = {}
    for p in crudo.get("personas", []):
        sam = p["sam"]
        if sam in personas:
            raise ValueError(f"SAM duplicado en personas del padron: {sam!r}")
        personas[sam] = p
    listas = {}
    for lst in crudo.get("listas", []):
        lid = lst["id"]
        if lid in listas:
            raise ValueError(f"id de lista duplicado en el padron: {lid!r}")
        listas[lid] = lst

    por_casilla = {}

    def _registrar(direccion, identidad):
        clave = _normalizar_direccion(direccion)
        if not clave:
            return
        previo = por_casilla.get(clave)
        if previo is not None and previo != identidad:
            raise ValueError(
                f"casilla duplicada en el padron entre dos identidades distintas: "
                f"{direccion!r} -> {previo!r} y {identidad!r}")
        por_casilla[clave] = identidad

    for sam, p in personas.items():
        for c in p.get("casillas") or ():
            _registrar(c, sam)
    for lid, lst in listas.items():
        if lst.get("casilla"):
            _registrar(lst["casilla"], lid)

    # "externas": direcciones de dominio PROPIO que igual cuentan como externas (p. ej. un
    # representante comercial que usa una casilla de nuestro dominio pero no es de la casa).
    # Una direccion no puede ser a la vez externa y una identidad propia:
    # eso es una contradiccion en el padron, no algo que se pueda resolver adivinando.
    externas = set()
    for d in crudo.get("externas", []):
        clave = _normalizar_direccion(d)
        if not clave:
            continue
        if clave in por_casilla:
            raise ValueError(
                f"direccion declarada 'externas' pero TAMBIEN asignada a una identidad propia "
                f"({por_casilla[clave]!r}): {d!r} -- resolver la contradiccion, no adivinar")
        externas.add(clave)

    # "sistema": direcciones de dominio PROPIO que no son de ninguna persona ni lista (notificaciones,
    # rebotes): no cuentan como participante.
    sistema = set()
    for d in crudo.get("sistema", []):
        clave = _normalizar_direccion(d)
        if not clave:
            continue
        if clave in por_casilla or clave in externas:
            raise ValueError(
                f"direccion declarada 'sistema' pero TAMBIEN identidad propia o externa: {d!r} "
                f"-- resolver la contradiccion, no adivinar")
        sistema.add(clave)

    indexado = dict(crudo)
    indexado["_personas"] = personas
    indexado["_listas"] = listas
    indexado["_por_casilla"] = por_casilla
    indexado["_dominios_propios"] = {d.lower() for d in crudo.get("dominios_propios", [])}
    indexado["_externas"] = externas
    indexado["_sistema"] = sistema
    return indexado


def _requiere_indexado(padron):
    if "_personas" not in padron:
        raise ValueError(
            "el padron no esta indexado: obtenelo de cargar_padron()/verificar_padron(), "
            "nunca del JSON crudo")


# ---------------------------------------------------------------------------------------
# Direcciones e identidades
# ---------------------------------------------------------------------------------------

def _normalizar_direccion(direccion):
    """Direccion comparable: solo el `addr` (tolera `"Nombre" <a@b.com>` ademas del bareback
    `a@b.com`), recortada y en minusculas. Nunca crashea con basura: una direccion vacia o
    invalida normaliza a `""` (identidad_de la trata como desconocida, fail-closed)."""
    _, addr = parseaddr(direccion or "")
    return addr.strip().lower()


def _dominio(direccion):
    clave = _normalizar_direccion(direccion)
    return clave.rsplit("@", 1)[1] if "@" in clave else ""


def identidad_de(direccion, padron):
    """SAM, "<prefijo de lista><NOMBRE>", EXTERNA o DESCONOCIDA: una
    direccion de dominio no-propio es externa; una de dominio propio sin match en el padron
    es desconocida-propia (fail-closed: nunca se inventa una identidad).

    `padron["externas"]` (§2, override manual) fuerza EXTERNA aunque el dominio sea propio --
    p. ej. un representante comercial externo que usa una casilla de nuestro dominio. Se
    chequea PRIMERO: una direccion ahi nunca llega a mirar `_por_casilla`. `padron["sistema"]`
    da SISTEMA: una direccion propia que no es de nadie y que `participantes()` ignora.
    """
    _requiere_indexado(padron)
    clave = _normalizar_direccion(direccion)
    if clave in padron["_externas"]:
        return EXTERNA
    if clave in padron.get("_sistema", ()):
        return SISTEMA
    dominio = clave.rsplit("@", 1)[1] if "@" in clave else None
    if dominio is None or dominio not in padron["_dominios_propios"]:
        return EXTERNA
    identidad = padron["_por_casilla"].get(clave)
    return identidad if identidad is not None else DESCONOCIDA


def _rol(identidad, padron):
    """El rol de direccion | el de mando medio | el operativo (los tres, de `directorio.roles.*`) | 'lista' |
    'desconocida' (nunca revienta con un id raro: lo trata como desconocida, fail-closed)."""
    if isinstance(identidad, str) and identidad.startswith(PREFIJO_LISTA):
        return "lista"
    p = padron["_personas"].get(identidad)
    if p is None:
        return "desconocida"
    if p.get(CAMPO_DIRECCION):
        return ROL_DIRECCION
    if p.get(CAMPO_MANDO_MEDIO):
        return ROL_MANDO_MEDIO
    return ROL_OPERATIVO


def identidades_con_rol(rol, padron):
    """Todos los SAM de personas con ese rol (el de direccion o el de mando medio), en el orden del padron.
    Sirve para lo que no nace de un bucket puntual sino de "todos los X" -- p. ej. `grupos.py` arma el grupo del
    piloto con los dobles de TODOS los mandos medios, no de los que aparecen en tal o cual bucket."""
    _requiere_indexado(padron)
    return [sam for sam in padron["_personas"] if _rol(sam, padron) == rol]


# ---------------------------------------------------------------------------------------
# cadena()
# ---------------------------------------------------------------------------------------

def cadena(identidad, padron):
    """cadena(x) del Modelo: x + sus jefes hacia arriba hasta un socio (de direccion), EXCLUIDO (si `x` ya
    es socio, su cadena es directamente vacia: el socio corta su propia cadena tambien -- no
    hace falta, porque la direccion ya lee todo por la union externa de lectores(M), pero mantiene
    la funcion consistente con "hasta un socio, excluido").

    Con una identidad de LISTA (con el prefijo de lista): la union de las cadenas de sus miembros (el orden
    de aparicion se conserva, sin duplicados). Si la lista existe pero su membresia es `null`
    (nunca relevada) devuelve `None` == "desconocida", NUNCA `[]`: hay diferencia entre "no
    tiene a nadie" (lista vacia, valida) y "no sabemos quien esta adentro".

    Guarda contra ciclos en el grafo de jefes (un dato mal cargado, jefe(A)=B y jefe(B)=A, no
    puede colgar esto): corta en cuanto revisita una identidad ya vista, sin reventar.
    """
    _requiere_indexado(padron)
    if isinstance(identidad, str) and identidad.startswith(PREFIJO_LISTA):
        lista = padron["_listas"].get(identidad)
        if lista is None or lista.get("miembros") is None:
            return None
        vistos, resultado = set(), []
        for miembro in lista["miembros"]:
            if miembro not in padron["_personas"]:
                continue      # referencia sin resolver: no se adivina, se omite (fail-closed)
            for sam in (cadena(miembro, padron) or ()):
                if sam not in vistos:
                    vistos.add(sam)
                    resultado.append(sam)
        return resultado

    resultado, visto = [], set()
    actual = identidad
    while actual and actual not in visto:
        visto.add(actual)
        p = padron["_personas"].get(actual)
        if p is None or p.get(CAMPO_DIRECCION):
            break
        resultado.append(actual)
        actual = p.get("jefe")
    return resultado


# ---------------------------------------------------------------------------------------
# participantes() y valvula()
# ---------------------------------------------------------------------------------------

def _como_lista(valor):
    if valor is None:
        return []
    if isinstance(valor, (list, tuple, set)):
        return list(valor)
    return [valor]


def _direcciones_del_mensaje(de, para, cc, dueno, marcas):
    """Todas las direcciones que 'tocan' el mensaje para los chequeos de §3: From/To/Cc, el
    dueño de la casilla-fuente (la copia que se esta mirando) y los destinatarios recuperados de
    `marcas`. Outlook guarda To+Cc en `para` y Bcc en `cco`: readpst puede dejar solo nombres
    visibles en To/Cc del .eml, y el Bcc no viaja en el .eml salvo para quien lo escribio."""
    direcciones = _como_lista(de) + list(para or ()) + list(cc or ()) + [dueno]
    for m in marcas or ():
        direcciones += list(m.get("para") or ())
        direcciones += list(m.get("cco") or ())
    return direcciones


def participantes(*, de, para=(), cc=(), dueno, marcas=(), padron):
    """P(M) del Modelo: direcciones PROPIAS entre From/To/Cc/Bcc(marcas) +
    el dueño de la casilla-fuente, resueltas a identidad (SAM o id de lista, sin duplicados, en
    orden de aparicion). Devuelve tambien las dos banderas:

        {"identidades": [...], "hay_externos": bool, "hay_desconocidos": bool}

    Una direccion EXTERNA solo prende `hay_externos` (nunca entra a `identidades`: no es propia). Una DESCONOCIDA (dominio propio sin match en el padron) prende `hay_desconocidos`
    -- eso es lo que hace fail-closed a `area()` mas abajo. Una de SISTEMA no hace nada: ni abre
    ni cierra.
    """
    _requiere_indexado(padron)
    identidades, hay_externos, hay_desconocidos = [], False, False
    for direccion in _direcciones_del_mensaje(de, para, cc, dueno, marcas):
        if not direccion:
            continue
        identidad = identidad_de(direccion, padron)
        if identidad == SISTEMA:
            continue
        if identidad == EXTERNA:
            hay_externos = True
        elif identidad == DESCONOCIDA:
            hay_desconocidos = True
        elif identidad not in identidades:
            identidades.append(identidad)
    return {"identidades": identidades, "hay_externos": hay_externos, "hay_desconocidos": hay_desconocidos}


def valvula(*, de, para=(), cc=(), dueno, marcas=(), padron, dominios_sensibles=()):
    """valvula(M) del Modelo: un remitente PROPIO marco el mensaje Privado/Confidencial
    (Sensitivity>0 en `marcas`, con `de` de dominio propio -- lo marcado por un externo NO
    cuenta) o algun participante (incluido el Cco de las marcas) es de un dominio de
    `dominios_sensibles` (la lista en si vive en `clasificacion.json`; esta funcion no lo lee,
    solo recibe la lista ya cargada -- ningun modulo de `comun/` toca disco salvo
    `cargar_padron`)."""
    _requiere_indexado(padron)
    sensibles = {d.lower() for d in dominios_sensibles or ()}
    direcciones = _direcciones_del_mensaje(de, para, cc, dueno, marcas)
    if any(_dominio(d) in sensibles for d in direcciones if d):
        return True
    dominios_propios = padron["_dominios_propios"]
    for m in marcas or ():
        if (m.get("sensitivity") or 0) > 0 and _dominio(m.get("de") or "") in dominios_propios:
            return True
    return False


# ---------------------------------------------------------------------------------------
# area()
# ---------------------------------------------------------------------------------------

def area(resultado_participantes, es_valvula, padron):
    """area(M) del Modelo, EXACTAMENTE:

        gestion_interna ⇔ todos los participantes propios son socios o mandos medios
                          y no hay direcciones externas en From/To/Cc
        area = colectivo ⇔ ∃ participante no-socio ∧ ¬gestion_interna ∧ ¬valvula
               reservado  en otro caso (incluye identidades desconocidas: fail-closed)

    `resultado_participantes` es el dict que devuelve `participantes()` (o su misma forma:
    {"identidades", "hay_externos", "hay_desconocidos"}); `es_valvula` es el bool de
    `valvula()` ya evaluado (se separa para que el llamador lo calcule una sola vez, aunque
    haga falta en mas de un mensaje del mismo hilo).
    """
    _requiere_indexado(padron)
    if resultado_participantes["hay_desconocidos"] or es_valvula:
        return "reservado"
    identidades = resultado_participantes["identidades"]
    hay_no_socio = any(_rol(i, padron) != ROL_DIRECCION for i in identidades)
    gestion_interna = (not resultado_participantes["hay_externos"]
                        and all(_rol(i, padron) in (ROL_DIRECCION, ROL_MANDO_MEDIO) for i in identidades))
    return "colectivo" if (hay_no_socio and not gestion_interna) else "reservado"


# ---------------------------------------------------------------------------------------
# bucket_id() / grupos_de_bucket() / miembros_grupo()
# ---------------------------------------------------------------------------------------

def bucket_id(area, identidades):
    """Hash corto y ESTABLE de un bucket = (area, conjunto ordenado de identidades). "Conjunto": el orden y los duplicados de `identidades` no importan
    (se ordena y se deduplica antes de hashear), asi que llamarla dos veces con el mismo
    conjunto en distinto orden da el MISMO id. 12 hex (48 bits): sobra para que no choquen los
    buckets reales y el nombre de carpeta queda corto."""
    clave = area + "|" + ",".join(sorted(set(identidades)))
    return hashlib.sha256(clave.encode("utf-8")).hexdigest()[:12]


AREAS = ("colectivo", "reservado")


def ubicacion_de_fila(archivo):
    """`(area, bucket, xx, nombre)` de la ruta `archivo` de una fila del registro
    (`store\\<area>\\<bucket>\\<xx>\\<clave>.eml`, con `\\` o con `/`), o `None` si no tiene esa forma."""
    partes = [p for p in str(archivo or "").replace("/", "\\").split("\\") if p]
    if len(partes) != 5 or partes[0] != "store" or partes[1] not in AREAS:
        return None
    return tuple(partes[1:])


def incoherencia_de_fila(clave, fila):
    """None si la fila del registro cuadra consigo misma; si no, el motivo (str, sin contenido de correo).

    La RUTA `archivo` es la verdad: es la carpeta donde está el `.eml`, y quien lo lee lo deciden las ACE de esa
    carpeta. `area` y `bucket` son columnas DERIVADAS de la ruta y tienen que coincidir con
    ella; y la carpeta tiene que ser la del bucket que el modelo da para (area, identidades): `bucket_id(area,
    identidades)`. Una fila que no cumple algo de esto es un dato corrupto (el caso real, 261004: 53 filas con la
    carpeta bien y `bucket` en el id del primer bucket que tuvo el mensaje, antes de fundirse con otra ocurrencia)."""
    u = ubicacion_de_fila(fila.get("archivo"))
    if u is None:
        return "archivo fuera de store\\<area>\\<bucket>\\<xx>\\<clave>.eml"
    area_ruta, bucket_ruta, xx, nombre = u
    if xx != clave[:2] or nombre != f"{clave}.eml":
        return "archivo no lleva el reparto <xx> ni el nombre <clave>.eml de su clave"
    if fila.get("area") != area_ruta:
        return f"area {fila.get('area')!r} distinta de la carpeta {area_ruta!r}"
    if fila.get("bucket") != bucket_ruta:
        return f"bucket {fila.get('bucket')!r} distinto de la carpeta {bucket_ruta!r}"
    if bucket_ruta != bucket_id(area_ruta, fila.get("identidades") or ()):
        return "la carpeta no es bucket_id(area, identidades) (¿mensaje en un bucket que no le corresponde?)"
    return None


def grupos_de_bucket(identidades, padron):
    """`<prefijo de grupo><id>` por cada identidad NO-socio del conjunto (los socios leen por la ACE de
    direccion en la raiz, nunca por un grupo de bucket). Orden
    estable (alfabetico) para que el plan de ACL sea reproducible."""
    _requiere_indexado(padron)
    return sorted(f"{PREFIJO_GRUPO}{i}" for i in identidades if _rol(i, padron) != ROL_DIRECCION)


def miembros_grupo(identidad, sombra, padron):
    """Miembros DIRECTOS (sin anidamiento) del grupo `<prefijo de grupo><identidad>`: `cadena(identidad)`
    resuelta a SAMs reales -- o, durante el piloto en sombra, a sus DOBLES de prueba
    (`padron["dobles"]`); el miembro real que no tenga doble se OMITE (nunca se lo reemplaza
    por una cuenta real, y nunca se inventa un doble).

    En PRODUCCION, ademas, se omite quien no tenga cuenta en el directorio todavia (persona.cuenta_ad ==
    False: alta pendiente -- no se puede agregar a un grupo una cuenta que no existe). Sigue
    siendo una identidad de pleno derecho para `cadena()`/`area()` (su correo lo sigue leyendo
    su cadena, lo colectivo y los socios); lo unico que cambia es que ELLA MISMA no puede ser
    miembro de ningun grupo hasta que se le cree la cuenta. Ausencia del campo == tiene
    cuenta (default True): no rompe padrones viejos que no lo declaran.

    Una identidad cuya cadena es `None` (lista sin membresia conocida) da grupo VACIO: sin
    saber quien esta adentro, fail-closed es no meter a nadie, no adivinar."""
    _requiere_indexado(padron)
    reales = cadena(identidad, padron) or []
    if not sombra:
        return [sam for sam in reales if padron["_personas"].get(sam, {}).get("cuenta_ad", True)]
    # Sin distinguir mayúsculas: el directorio tiene SAM en minúscula y el padrón las lleva en
    # mayúscula; un doble que no matchea por una letra dejaría el grupo vacío en silencio.
    dobles = {k.upper(): v for k, v in padron.get("dobles", {}).items()}
    return [dobles[sam.upper()] for sam in reales if sam.upper() in dobles]
