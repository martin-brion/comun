"""Programas que corren fuera de los contenedores y de los paquetes del sistema (CONTRATO §3, 0.6.0): el escáner, la
herramienta de respaldo, el motor de contenedores. Cada uno es una pieza más de su servidor (`programa/<nombre>`), con
candidata, maduración, plazo, ventana y nivel, igual que una imagen. Su clase es `ordinario`: no hay escáner de binarios.

La versión que corre la imprime un comando de lectura de la instancia. La nueva sale de las publicaciones de un repositorio
público (por https, sin credenciales; sin las preliminares ni los borradores) o, si es un paquete del sistema, de los
pendientes de la foto: su fecha es la primera vez que el vigía lo vio pendiente. Lo que no se pudo medir queda
«desconocido»: nunca «al día».
"""
import re
from datetime import datetime, timedelta, timezone

from . import analisis, config as _config, estado, versiones as V

# La forma de una versión: la que imprime el comando `version`, la de una publicación y el hueco `{version}`. Sin espacios
# ni caracteres de control, y nunca empieza con un guion.
VERSION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+~:_-]{0,127}$")
_DEBIAN = re.compile(r"^(?:(\d{1,9}):)?(\d{1,9}(?:\.\d{1,9})*)")
TOPE_VERSION_S = 60


def normalizar(texto):
    """Una versión sin la «v» de adelante («v0.58.1» y «0.58.1» son la misma): así se comparan la que imprime el programa
    y la de su publicación, y así la recibe la instancia."""
    texto = (texto or "").strip()
    return texto[1:] if len(texto) > 1 and texto[0] in "vV" and texto[1].isdigit() else texto


def version(argv, leer):
    """La versión que imprime el comando de la instancia (su primera línea), o None si no salió con cero o no tiene forma
    de versión."""
    try:
        rc, salida = leer(list(argv), TOPE_VERSION_S)
    except Exception:
        return None
    if rc != 0 or not isinstance(salida, bytes):
        return None
    lineas = salida.decode("utf-8", "replace").strip().splitlines()
    texto = normalizar(lineas[0]) if lineas else ""
    return texto if VERSION.fullmatch(texto) else None


def _de_paquete(texto):
    """(época, números) de una versión de paquete («1:2.40.1-1~deb12» → (1, (2, 40, 1))), o None."""
    m = _DEBIAN.match(texto or "")
    return (int(m.group(1) or 0), tuple(int(n) for n in m.group(2).split("."))) if m else None


# Una versión de paquete de Debian (deb-version(7)): `[época:]versión[-revisión]`. La versión empieza con un dígito, puede
# tener guiones solo si hay revisión (la revisión es lo que sigue al último) y dos puntos solo si hay época (la época es
# lo que va antes del primero). La foto lee los pendientes de apt: otra forma no se sabe comparar.
_PAQUETE = re.compile(r"(?:(\d{1,9}):)?(?:(\d[A-Za-z0-9.+~:-]*)-([A-Za-z0-9.+~]+)|(\d[A-Za-z0-9.+~:]*))")
# Una versión de origen preliminar: con `~` (va antes que la versión final) o con una palabra de preliminar.
_PRELIMINAR = re.compile(r"(?:^|[^A-Za-z])(?:rc|alpha|beta|dev|pre|preview|nightly|snapshot|test)(?:[^A-Za-z]|$)", re.I)


def _partes(texto):
    """(época, versión, revisión) de una versión de paquete de Debian, o None si no tiene esa forma."""
    m = _PAQUETE.fullmatch(texto or "")
    if not m or (m.group(1) is None and ":" in texto):
        return None                                # sin época, lo de antes de los dos puntos tendría que ser una
    return int(m.group(1) or 0), m.group(2) or m.group(4), m.group(3) or ""


def _orden(c):
    # Como dpkg: `~` antes que todo, incluso que el final; después el final; las letras; y los demás signos.
    if c == "~":
        return -1
    if c == "":
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _comparar_trozo(a, b):
    """La comparación de dpkg de una versión o una revisión: tramos sin dígitos, carácter por carácter con `_orden`, y
    tramos de dígitos, por su valor."""
    i = j = 0
    while i < len(a) or j < len(b):
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            x = _orden(a[i] if i < len(a) and not a[i].isdigit() else "")
            y = _orden(b[j] if j < len(b) and not b[j].isdigit() else "")
            if x != y:
                return -1 if x < y else 1
            i, j = i + 1, j + 1
        di, dj = i, j
        while i < len(a) and a[i].isdigit():
            i += 1
        while j < len(b) and b[j].isdigit():
            j += 1
        x, y = int(a[di:i] or "0"), int(b[dj:j] or "0")
        if x != y:
            return -1 if x < y else 1
    return 0


def comparar_paquete(a, b):
    """-1, 0 o 1 según la versión de paquete `a` sea anterior, igual o posterior a `b`, con la comparación de Debian
    (época, versión y revisión; `~` antes que todo). None si alguna no tiene forma de versión de Debian: lo que no se
    sabe comparar no se propone."""
    pa, pb = _partes(a), _partes(b)
    if pa is None or pb is None:
        return None
    if pa[0] != pb[0]:
        return -1 if pa[0] < pb[0] else 1
    return _comparar_trozo(pa[1], pb[1]) or _comparar_trozo(pa[2], pb[2])


def preliminar_paquete(texto):
    """¿Es una versión preliminar? Se mira la versión de origen, no la revisión: `1.4.3~rc1-1` sí, `1.4.3-1~deb12u1`
    no (una revisión con `~` es una actualización de la distribución)."""
    p = _partes(texto)
    return p is not None and ("~" in p[1] or bool(_PRELIMINAR.search(p[1])))


def _etiqueta(numeros):
    return V.Etiqueta(".".join(map(str, numeros)), "", numeros, "", "", False)


def _vacia(cfg, servidor, p):
    nombre = _config.PROGRAMA + p["nombre"]
    comp = _config.componente(cfg, nombre)
    return comp, {"servidor": servidor, "pieza": nombre, "contenedores": [], "etiqueta": "", "fijada": True,
                  "actual": None, "estado": "desconocido", "motivo": "", "candidata": None, "otras": [], "notas": [],
                  "nivel": comp["nivel"], "expuesto": False, "propia": False, "creada": "", "imagen_id": None,
                  "servicios": [], "playbook": comp.get("playbook"), "programa": p["nombre"]}


def _candidata(cfg, servidor, p, comp, actual, propuesta, tamano, publicada, variante, ahora, nota):
    c = analisis._candidata(cfg, servidor, V.Referencia("programa", p["nombre"], "", ""), comp, actual, propuesta,
                            tamano, publicada, variante, ahora)
    c.update(programa=p["nombre"], nota=nota)
    return c


def _publicadas(cfg, servidor, p, comp, r, actual, fuente, ahora):
    """De las publicaciones del repositorio: el paso más chico disponible y, dentro de él, la versión más nueva que ya
    cumplió la maduración ordinaria (si ninguna, la más nueva). Los pasos más grandes se informan aparte."""
    act = V.etiqueta(actual)
    if act is None or act.previa:
        r["motivo"] = f"no se entiende la versión que corre ({actual})"
        return r
    rama = analisis._rama(comp)
    if rama is not None and act.numeros[:len(rama)] != rama:
        r["estado"] = "fuera de rama"
        r["notas"].append(f"corre {actual}, fuera de su rama declarada ({comp['rama']}): no se propone nada")
        return r
    mejores, fuera_rama = {}, {}
    for e in fuente["etiquetas"]:
        o = V.etiqueta(e["nombre"])
        if o is None or o.previa or not V.misma_familia(act, o) or o.clave <= act.clave:
            continue
        tamano = V.salto(act, o, comp.get("linea"))
        if rama is not None and o.numeros[:len(rama)] != rama:
            fuera_rama.setdefault(tamano, []).append(o)
            continue
        mejores.setdefault(tamano, []).append((o, e))
    otras_rama = [{"version": max(lista, key=lambda o: o.clave).texto, "salto": t, "nota": "fuera de la rama"}
                  for t, lista in sorted(fuera_rama.items(), key=lambda x: V.SALTOS.index(x[0]))]
    limite = datetime.fromtimestamp(ahora, timezone.utc) - timedelta(hours=analisis._maduracion_ordinaria(cfg))
    for tamano, lista in mejores.items():
        lista.sort(key=lambda x: x[0].clave, reverse=True)
        maduras = [x for x in lista if analisis._fecha(x[1]["publicada"]) is not None
                   and analisis._fecha(x[1]["publicada"]) <= limite]
        mejores[tamano] = maduras[0] if maduras else lista[0]
    if not mejores:
        r.update(estado="al día", otras=otras_rama)
        return r
    r["estado"] = "atrasada"
    tamano = next(t for t in V.SALTOS if t in mejores)
    o, e = mejores.pop(tamano)
    r["candidata"] = _candidata(cfg, servidor, p, comp, actual, o.texto, tamano, e["publicada"], act.variante, ahora,
                                f"publicada en {p['fuente']['github']}")
    r["otras"] = [{"version": o2.texto, "salto": t} for t, (o2, _) in
                  sorted(mejores.items(), key=lambda x: V.SALTOS.index(x[0]))] + otras_rama
    return r


def _paquete(cfg, db, servidor, p, comp, r, actual, foto, ahora):
    """De los pendientes de la foto: la versión del paquete que el gestor ofrece. Su fecha de publicación es la primera
    vez que el vigía la vio pendiente (el gestor no da otra)."""
    nombre = p["fuente"]["paquete"]
    paquetes = foto["sistema"]["paquetes"]
    if paquetes is None:
        r["motivo"] = "no se pudo consultar el gestor de paquetes"
        return r
    # Lo que corre se valida antes de cualquier «al día»: una versión sin la forma de Debian no se sabe comparar, ni
    # siquiera con una igual, y lo desconocido no cierra nada.
    if _partes(actual) is None or _de_paquete(actual) is None:
        r["motivo"] = f"no se entiende la versión que corre ({actual}): no tiene la forma de una versión de Debian"
        return r
    pendiente = next((x for x in paquetes if x["nombre"] == nombre), None)
    if pendiente is None or pendiente["a"] == actual:
        r["estado"] = "al día"
        return r
    nueva = pendiente["a"] or ""
    de, a = _de_paquete(actual), _de_paquete(nueva)
    orden = comparar_paquete(nueva, actual)
    if not VERSION.fullmatch(nueva) or de is None or a is None or orden is None:
        r["motivo"] = f"no se entiende la versión que corre ({actual}) o la del paquete ({nueva})"
        return r
    rama = analisis._rama(comp)
    if rama is not None and de[1][:len(rama)] != rama:
        r["estado"] = "fuera de rama"
        r["notas"].append(f"corre {actual}, fuera de su rama declarada ({comp['rama']}): no se propone nada")
        return r
    # Otra época es otra numeración: se toma como un salto mayor, que nunca entra solo.
    tamano = "mayor" if de[0] != a[0] else V.salto(_etiqueta(de[1]), _etiqueta(a[1]), comp.get("linea"))
    if rama is not None and a[1][:len(rama)] != rama:
        r.update(estado="al día", otras=[{"version": nueva, "salto": tamano, "nota": "fuera de la rama"}])
        return r
    # La propuesta tiene que ser posterior a la que corre, por la comparación completa de Debian, y estable: un
    # retroceso o una preliminar se informan y no se proponen.
    if orden <= 0 or preliminar_paquete(nueva):
        nota = "no es posterior a la que corre" if orden <= 0 else "preliminar"
        r.update(estado="al día", otras=[{"version": nueva, "salto": tamano, "nota": f"{nota}: no se propone"}])
        return r
    visto = estado.desde(db, f"visto:paquete:{servidor}:{nombre}={nueva}", True, ahora)
    r["estado"] = "atrasada"
    r["candidata"] = _candidata(cfg, servidor, p, comp, actual, nueva, tamano,
                                analisis._iso(datetime.fromtimestamp(visto, timezone.utc)), "", ahora,
                                f"paquete del sistema {nombre}, pendiente desde que el vigía lo vio")
    return r


def piezas(cfg, servidor, foto, consultar, leer, db, ahora):
    """Una pieza por programa declarado en ese servidor."""
    salida = []
    for p in cfg["programas"]:
        if p["servidor"] != servidor:
            continue
        comp, r = _vacia(cfg, servidor, p)
        actual = version(p["version"], leer)
        if actual is None:
            r["motivo"] = "no se pudo leer la versión que corre"
        elif "paquete" in p["fuente"]:
            r["actual"] = actual
            _paquete(cfg, db, servidor, p, comp, r, actual, foto, ahora)
        else:
            r["actual"] = actual
            fuente = consultar("github", "github.com", p["fuente"]["github"])
            if fuente["estado"] != "ok":
                r["motivo"] = fuente["motivo"]
            else:
                if fuente.get("hay_mas"):
                    r["notas"].append("el repositorio tiene más publicaciones que las consultadas")
                _publicadas(cfg, servidor, p, comp, r, actual, fuente, ahora)
        salida.append(r)
    return salida


def programa(cfg, nombre):
    return next((p for p in cfg["programas"] if p["nombre"] == nombre), None)
