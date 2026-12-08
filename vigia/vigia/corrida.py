"""Una corrida completa: foto de cada servidor, fuentes, análisis, estado y registro. Solo observa.

Además de las candidatas, abre los incidentes de lo que solo una persona puede resolver y que duró lo suficiente para no
ser un tropiezo: un servidor que no se deja medir, parches de seguridad del sistema que no entran, un KEV en algo
expuesto sin arreglo publicado, una máquina virtual ausente y el vigía en pausa por demasiado tiempo. Cada uno se
cierra solo cuando deja de pasar.
"""
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timedelta, timezone

from . import analisis, censo, config as _config, escaner, estado, fuentes, informe, maquinas, programas, repos, sello

SIN_MEDIR_S = 24 * 3600
_reloj = time.monotonic             # el tope del escáner es de toda la pasada de un servidor: imágenes y propuestas


class Ocupado(Exception):
    pass


class Candado:
    """Una corrida a la vez, con un bloqueo del sistema operativo sobre `corrida.candado`. Lo tiene el proceso mientras
    vive: si muere (un corte, el reinicio que él mismo pidió), el sistema lo suelta solo. Ni la antigüedad del archivo ni
    su contenido deciden nada: una pasada larga nunca se encuentra con otra."""

    def __init__(self, directorio, nombre="corrida.candado"):
        os.makedirs(directorio, exist_ok=True)
        self._f = open(os.path.join(directorio, nombre), "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            raise Ocupado("hay otra corrida en curso") from None

    def soltar(self):
        try:
            if os.name == "nt":
                import msvcrt
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self._f.close()


def _candado(directorio, ahora=None):
    return Candado(directorio)


def _avisador(argv, tope):
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=tope).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


NOMBRE_MAX = 120                   # con `.cerrado.txt.tmp` y la ruta del estado, bajo los 255 de un nombre y los 260 de una ruta de Windows


def _archivo(i):
    """El nombre del archivo de aviso de un incidente. Un identificador con caracteres fuera de `[A-Za-z0-9_-]` se sanea y
    lleva además, después de un punto, una huella del identificador entero: dos incidentes distintos no comparten archivo.
    Un identificador limpio no tiene puntos, así que el nombre de uno saneado nunca es el de uno limpio (ni su
    `.cerrado`: la huella es hexadecimal)."""
    limpio = _archivo_viejo(i)
    if limpio == i["id"] and len(limpio) <= NOMBRE_MAX:
        return limpio
    return f"{limpio[:NOMBRE_MAX - 13]}.{hashlib.sha256(i['id'].encode('utf-8')).hexdigest()[:12]}"


def _archivo_viejo(i):
    """El nombre que le daban las versiones anteriores, sin huella: dos identificadores podían compartirlo."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", i["id"])


def _cuerpo(i):
    return f"Vigía de parches · {'aviso' if i['evento'] == 'noticia' else i['clase']}\n\n{i['texto']}\n"


def _retirar_viejo(carpeta, i):
    """El aviso abierto que una versión anterior dejó con el nombre sin huella se retira al cerrarse, solo si es el suyo
    (dice su texto): ese nombre podía ser también el de otro incidente, que sigue abierto."""
    if _archivo_viejo(i) == _archivo(i):
        return
    ruta = os.path.join(carpeta, _archivo_viejo(i) + ".txt")
    try:
        with open(ruta, encoding="utf-8") as f:
            suyo = f.read() == _cuerpo(i)
        if suyo:
            os.unlink(ruta)
    except (OSError, UnicodeDecodeError):
        pass


def _avisar(cfg, db, ahora, correr=_avisador):
    """Manda lo pendiente de la cola de avisos (CONTRATO §7), en el orden en que pasó: el aviso de cada apertura de un
    incidente, su recordatorio diario, su cierre y las noticias. Cada evento deja su archivo (§5) y, si la instancia
    definió un comando de aviso, se lo pasa. Antes de llamar al canal se anota que se empezó a mandar; recién cuando el
    comando sale con cero se marca como enviado, por su número de evento. Si falla, se reintenta en la pasada siguiente,
    y lo que sigue de ese mismo incidente espera: no se adelanta a lo que todavía no salió. Un corte antes de marcar lo
    vuelve a mandar: un aviso repetido es preferible a uno perdido. El canal es de la instancia: no puede depender de lo
    que el vigía actualiza."""
    carpeta = os.path.join(cfg["estado_dir"], "avisos")
    rutas, frenados = [], set()
    for e in estado.por_avisar(db, ahora):
        if e["id"] in frenados or not estado.tomar_aviso(db, e["n"], ahora):
            continue
        try:
            os.makedirs(carpeta, exist_ok=True)
            if e["evento"] == "cerrado":
                try:
                    os.unlink(os.path.join(carpeta, _archivo(e) + ".txt"))
                except OSError:
                    pass
                _retirar_viejo(carpeta, e)
                ruta = os.path.join(carpeta, _archivo(e) + ".cerrado.txt")
                informe._escribir(ruta, f"Vigía de parches · resuelto: {e['clase']}\n\nSe resolvió el "
                                        f"{informe._cuando(e['ts'])}. Era:\n\n{e['texto']}\n")
            else:
                ruta = os.path.join(carpeta, _archivo(e) + ".txt")
                informe._escribir(ruta, _cuerpo(e))
        except OSError:
            frenados.add(e["id"])               # no se pudo escribir: queda pendiente y la pasada sigue con los demás
            continue
        rutas.append(ruta)
        if not cfg["aviso"] or correr(list(cfg["aviso"]) + [ruta], 120) == 0:
            estado.aviso_enviado(db, e["n"], ahora)
        else:
            frenados.add(e["id"])
    return rutas


# --- Vigilancia continua (0.6.0, CONTRATO §9): `chequear` avisa con su propio candado, a la par de una corrida. ---
ESPERA_AVISO_S = 30


def avisar(cfg, db, ahora, correr=_avisador):
    """Lo de `_avisar`, con un candado propio de los avisos: la corrida o el ejecutor y `chequear`, que lleva su propio
    candado, pueden avisar a la vez, y un mismo aviso no sale dos veces. Si el candado no se consigue en
    `ESPERA_AVISO_S`, no avisa nada: lo pendiente queda sin marcar y sale en la pasada siguiente."""
    limite = time.monotonic() + ESPERA_AVISO_S
    while True:
        try:
            candado = Candado(cfg["estado_dir"], "aviso.candado")
            break
        except Ocupado:
            if time.monotonic() >= limite:
                return []
            time.sleep(0.2)
    try:
        return _avisar(cfg, db, ahora, correr)
    finally:
        candado.soltar()
# --- fin de la vigilancia continua ---


def latido(cfg, clave, ahora):
    """Deja la hora de la última corrida y de la última pasada del ejecutor: un monitor de afuera la mira (`salud`)."""
    ruta = os.path.join(cfg["estado_dir"], "latido.json")
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        datos = datos if isinstance(datos, dict) else {}
    except (OSError, ValueError):
        datos = {}
    datos[clave] = ahora
    os.makedirs(cfg["estado_dir"], exist_ok=True)
    informe._escribir(ruta, json.dumps(datos, sort_keys=True) + "\n")
    # Vigilancia continua (CONTRATO §9): además, el latido para un monitor fuera de banda, si la instancia lo definió.
    from . import chequeos
    chequeos.latir(cfg, clave)


def salud(cfg, ahora, horas):
    """(código, texto) para un monitor de afuera: 0 si el vigía corrió hace menos de `horas` y no está en pausa de más;
    4 si no. El monitor no puede vivir en lo que el vigía vigila."""
    try:
        with open(os.path.join(cfg["estado_dir"], "latido.json"), encoding="utf-8") as f:
            latidos = json.load(f)
        latidos = latidos if isinstance(latidos, dict) else {}
    except (OSError, ValueError):
        latidos = {}
    ultima = latidos.get("corrida")
    if type(ultima) is not int:
        return 4, "vigía: sin corridas registradas"
    problemas = []
    if ahora - ultima > horas * 3600:
        problemas.append(f"la última corrida fue hace {(ahora - ultima) // 3600} h")
    if cfg["ventana"] or cfg["ventana_urgente"]:
        # El ejecutor deja su latido en cada pasada, aunque esté fuera de la ventana: si no lo deja, su temporizador murió.
        limite = horas if cfg["ventana_urgente"] else 7 * 24 + horas
        pasada = latidos.get("ejecutor")
        if type(pasada) is not int:
            problemas.append("el ejecutor no registró ninguna pasada")
        elif ahora - pasada > limite * 3600:
            problemas.append(f"la última pasada del ejecutor fue hace {(ahora - pasada) // 3600} h")
    pausa = os.path.join(cfg["estado_dir"], "PAUSA")
    if os.path.exists(pausa) and ahora - os.stat(pausa).st_mtime > cfg["pausa_max_dias"] * 86400:
        problemas.append(f"en pausa hace más de {cfg['pausa_max_dias']} días")
    # Solo lectura: la corre un monitor, quizás con otro usuario, y no puede crear ni cambiar nada.
    try:
        ruta = os.path.abspath(os.path.join(cfg["estado_dir"], "vigia.sqlite3")).replace("\\", "/")
        db = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=10)
        try:
            # Un estado que una versión anterior dejó sin poner al día tiene noticias en `incidentes`: van cerradas.
            abiertos = db.execute("SELECT COUNT(*) FROM incidentes WHERE cerrado IS NULL").fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error:
        abiertos = "sin dato"
    if problemas:
        return 4, "vigía: " + "; ".join(problemas) + f" · incidentes abiertos: {abiertos}"
    return 0, f"vigía: bien · incidentes abiertos: {abiertos}"


def correr(cfg, ahora=None, tomar=censo.tomar, pedir=fuentes.pedir, escanear=escaner.escanear, con_fuentes=True,
           leer_local=repos._correr, leer_equipo=censo._leer_equipo):
    ahora = int(ahora if ahora is not None else time.time())
    candado = _candado(cfg["estado_dir"], ahora)
    try:
        resultado = _correr(cfg, ahora, tomar, pedir, escanear, con_fuentes, leer_local, leer_equipo)
        db = estado.abrir(cfg["estado_dir"])
        try:
            resultado["avisos"] = avisar(cfg, db, ahora)
        finally:
            db.close()
        latido(cfg, "corrida", ahora)
        return resultado
    finally:
        candado.soltar()


def _durable(db, clave, activo, ahora, umbral_s, clase, texto):
    """Abre un incidente solo si lo que pasa ya dura `umbral_s`; lo cierra en cuanto deja de pasar. Con `activo` None (no
    se pudo medir) no cambia nada: lo desconocido no abre ni cierra."""
    if activo is None:
        return
    inicio = estado.desde(db, clave, activo, ahora)
    if inicio is not None and ahora - inicio >= umbral_s:
        estado.incidente(db, clave, clase, texto, ahora)
    elif inicio is None:
        estado.cerrar_incidente(db, clave, ahora)


def _sistema(cfg, db, nombre, sis, ahora):
    """Los incidentes del sistema de un servidor: parches automáticos apagados, o de seguridad que no entran."""
    apagadas = None if sis["desatendidas"] is None else sis["desatendidas"] is False
    _durable(db, f"sistema-desatendidas-{nombre}", apagadas, ahora, 0, "parches del sistema",
             f"En {nombre}, los parches automáticos del sistema están apagados: nadie instala los de seguridad.")
    if sis["paquetes"] is None:
        return
    # Se mide la antigüedad de cada paquete pendiente en su versión, no la de «haber alguno»: si la rutina instala los de
    # ayer y hoy aparecen otros, está funcionando.
    claves = {f"{p['nombre']}={p['a']}" for p in sis["paquetes"] if p["seguridad"]}
    mas_viejo = estado.desde_conjunto(db, f"paquete:{nombre}:", claves, ahora)
    clave = f"sistema-seguridad-{nombre}"
    if mas_viejo is not None and ahora - mas_viejo >= cfg["sistema_plazo_h"] * 3600:
        estado.incidente(db, clave, "parches del sistema",
                         f"En {nombre} hay parches de seguridad del sistema pendientes desde hace más de "
                         f"{cfg['sistema_plazo_h']} h: la rutina desatendida no los está instalando.", ahora)
    else:
        # Ninguno pendiente con esa antigüedad: la rutina está avanzando, aunque haya parches recientes.
        estado.cerrar_incidente(db, clave, ahora)


def _urgencia(p):
    """Un KEV que el escáner encuentra en una pieza expuesta, con arreglo publicado: la candidata puede ir por el carril
    de urgencia, si el escáner comprueba que la propuesta ya no lo tiene. Devuelve los KEV, o una lista vacía."""
    v = p.get("vulnerabilidades") or {}
    # Solo una imagen pública: la versión propuesta es otra imagen publicada, que el escáner puede revisar antes. Rehacer
    # una propia sobre su base no prueba que se arregle una falla de sus dependencias.
    if not p.get("candidata") or not p["expuesto"] or p.get("propia") or p.get("sistema") or v.get("estado") != "ok":
        return []
    return list(v.get("kev_con_arreglo") or [])


def _escaneos(cfg, db, propuestas, comando, kev, ahora, restante, escanear):
    """{referencia: resumen} de las propuestas, fijadas por huella. Un escaneo de una huella vale un día (se guarda en el
    estado); las demás se escanean juntas, con lo que queda del tope del escáner en esta pasada."""
    salida, faltan = {}, []
    for c in propuestas:
        guardado = estado.escaneo(db, c["indice"], ahora)
        if guardado is not None:
            salida[c["referencia"]] = guardado
        elif c["referencia"] not in faltan:
            faltan.append(c["referencia"])
    if faltan and comando and restante > 0:
        nuevos = escanear(comando, faltan, kev["cves"], restante)
    else:
        nuevos = {r: {"estado": "desconocido", "motivo": "se acabó el tiempo de la pasada" if comando else
                      "sin escáner para este servidor"} for r in faltan}
    for c in propuestas:
        r = nuevos.get(c["referencia"])
        if r is not None and c["referencia"] not in salida:
            salida[c["referencia"]] = r
            if r.get("estado") == "ok":
                estado.guardar_escaneo(db, c["indice"], {k: r[k] for k in ("estado", "motivo", "total", "altas", "ids",
                                                                           "altas_ids") if k in r}, ahora)
    return salida


def _clasificar(cfg, db, piezas, comando, kev, ahora, restante, escanear):
    """La clase de cada candidata sale de lo que arregla. Si lo que corre tiene fallas altas o KEV, se escanea también la
    propuesta (por su referencia con huella) y se mira cuáles de esas fallas ya no tiene. Con un KEV en algo expuesto
    se prueba además la más nueva del paso; con la misma versión rearmada, se la propone solo si arregla alguna falla
    alta. Devuelve {id de candidata: clase}."""
    propuestas = []
    for p in piezas:
        v = p.get("vulnerabilidades") or {}
        if p.get("sistema") or p.get("propia") or v.get("estado") != "ok" or not (v.get("altas_ids") or v.get("kev")):
            continue
        for c in (p.get("candidata"), p.get("candidata_urgente"), p.get("rearmada")):
            if c and c.get("referencia") and c.get("indice"):
                propuestas.append(c)
    escaneos = _escaneos(cfg, db, propuestas, comando, kev, ahora, restante, escanear) if propuestas else {}
    clases = {}
    for p in piezas:
        if p.get("sistema"):
            continue
        v = p.get("vulnerabilidades")
        if p.get("propia"):
            # Rehacer una propia sobre su base no prueba que se arreglen las fallas de sus dependencias: la base sola no
            # las tiene. Vale la clase de lo que corre, sin prueba de arreglo.
            evaluar = lambda c: analisis.clase(c, v, None)
        else:
            evaluar = lambda c: analisis.clase(c, v, escaneos.get(c.get("referencia")))
        urgente = p.get("candidata_urgente")
        clase_u, arreglo_u = evaluar(urgente) if urgente else (None, None)
        if urgente and _urgencia(p) and kev["estado"] == "ok" and clase_u == "kev_expuesto" and arreglo_u:
            # Con una falla explotada se propone la más nueva del paso, no la madura, si el escáner comprueba que ya no
            # la tiene. Con su escaneo desconocido su clase es la de lo que corre, sin prueba: no desplaza a la madura.
            p["candidata"] = urgente
        rearmada = p.get("rearmada")
        if rearmada:
            clase_r, arreglo_r = evaluar(rearmada)
            if arreglo_r:
                if p.get("candidata"):
                    previa = p["candidata"]
                    p["otras"].insert(0, {"version": previa["propuesta"], "salto": previa["salto"],
                                          "nota": previa["compuerta_version"]})
                p["candidata"], p["estado"] = rearmada, "atrasada"
            else:
                p["notas"].append(f"{rearmada['nota']}: no se propone, " + (
                    "no se pudo comprobar que arregle fallas altas" if arreglo_r is None
                    else "no arregla fallas altas de la que corre"))
                if arreglo_r is None:
                    p["retiene"] = True             # sin poder comprobarlo, lo abierto de esta pieza queda como está
        c = p.get("candidata")
        if not c:
            continue
        clase_, arreglo = evaluar(c)
        c["arreglo"] = arreglo
        if arreglo:
            analisis.madurar(cfg, c, clase_, ahora)
        if clase_ == "kev_expuesto" and arreglo and kev["estado"] == "ok" and not p.get("propia"):
            c["urgencia"] = arreglo
        clases[c["id"]] = clase_
    return clases


def _correr(cfg, ahora, tomar, pedir, escanear, con_fuentes, leer_local=repos._correr, leer_equipo=censo._leer_equipo):
    consultadas = {}

    def consultar(tipo, registro, repo):
        clave = f"{registro}/{repo}"
        if clave not in consultadas:
            if not con_fuentes:
                consultadas[clave] = {"estado": "desconocido", "motivo": "corrida sin fuentes", "etiquetas": [], "hay_mas": False}
            elif tipo == "docker_hub":
                consultadas[clave] = fuentes.docker_hub(repo, pedir)
            elif tipo == "github":
                consultadas[clave] = fuentes.github(repo, pedir)
            else:
                consultadas[clave] = fuentes.registro_oci(registro, repo, pedir, cfg["fuentes"]["destinos"])
        return consultadas[clave]

    db = estado.abrir(cfg["estado_dir"])

    def detalle(registro, repo, tag):
        if not con_fuentes:
            return None
        if registro == "docker.io":
            return fuentes.etiqueta_hub(repo, tag, pedir)
        d = fuentes.detalle_oci(registro, repo, tag, pedir, cfg["fuentes"]["destinos"])
        if d and d.get("indice"):
            # Un registro OCI da la fecha en que se armó la imagen, que puede ser muy anterior a su publicación. La
            # maduración cuenta desde la más tardía entre esa y la primera vez que el vigía vio esa huella.
            visto = estado.desde(db, f"visto:{registro}/{repo}@{d['indice']}", True, ahora)
            vista = analisis._iso(datetime.fromtimestamp(visto, timezone.utc))
            d["publicada"] = max(d["publicada"] or "", vista)
            efectiva = analisis._fecha(d["publicada"])
            if efectiva is not None:
                estado.marcar(db, f"ocifecha:{registro}/{repo}:{tag}", int(efectiva.timestamp()))
        return d

    def fechas(registro, repo):
        """Las fechas de publicación que el vigía ya conoce de las etiquetas de un registro OCI."""
        if registro == "docker.io":
            return {}
        return {t: analisis._iso(datetime.fromtimestamp(v, timezone.utc))
                for t, v in estado.marcas_con(db, f"ocifecha:{registro}/{repo}:").items()}

    kev = fuentes.kev(pedir) if con_fuentes and cfg["fuentes"]["kev"] else {
        "estado": "desconocido", "motivo": "fuente apagada", "cves": set()}
    _durable(db, "fuente-kev", (kev["estado"] != "ok") if con_fuentes and cfg["fuentes"]["kev"] else None, ahora,
             3 * 86400, "fuente sin datos", f"Hace más de tres días que no se puede leer la lista de fallas con "
             f"explotación conocida ({kev.get('motivo', '')}): no se sabe qué es urgente.")
    cambios = {"nuevas": [], "cerradas": [], "descartadas": []}
    servidores = []
    try:
        sello._olvidar(cfg, db, ahora)
        for servidor in cfg["servidores"]:
            antes = estado.movimiento(db, servidor["nombre"])       # el ejecutor, antes de la foto (para el sello)
            t = tomar(servidor, ahora, cfg["foto_vigencia_s"])
            sin_medir = t["estado"] != "ok" or t["foto"]["contenedores"] is None
            _durable(db, f"sin-medir-{servidor['nombre']}", sin_medir, ahora, SIN_MEDIR_S, "servidor sin medir",
                     f"El vigía no puede medir {servidor['nombre']} desde hace más de un día "
                     f"({t['motivo'] or 'no se pueden listar sus contenedores'}): no sabe qué corre ni qué le falta.")
            if t["estado"] != "ok":
                servidores.append({"nombre": t["nombre"], "estado": "desconocido", "motivo": t["motivo"], "sistema": None,
                                   "piezas": None, "errores": []})
                continue
            foto = t["foto"]
            # Mientras el ejecutor tiene algo abierto ahí (un corte lo dejó), o si se movió mientras se medía, lo que cambió
            # puede ser obra suya: no se mira.
            sello.revisar_servidor(cfg, db, servidor["nombre"], foto, ahora, antes)
            sis = analisis.sistema(foto)
            _sistema(cfg, db, servidor["nombre"], sis, ahora)
            piezas = analisis.piezas(cfg, servidor["nombre"], foto, consultar, detalle, ahora, fechas)
            if piezas is not None:
                # Los programas son piezas más del servidor; el sistema sigue siendo la última.
                piezas[-1:-1] = programas.piezas(cfg, servidor["nombre"], foto, consultar, leer_local, db, ahora)
                ids = sorted({p["imagen_id"] for p in piezas if p["imagen_id"]})
                # Una hoja remota se escanea con su propio escáner (un comando de la instancia que lo corre en la hoja).
                comando = _config.escaner_de(cfg, servidor)
                inicio = _reloj()
                if servidor["lector"] == "local" or comando:
                    vulnerabilidades = escanear(comando, ids, kev["cves"], cfg["escaner"]["tope_s"])
                else:
                    vulnerabilidades = {i: {"estado": "desconocido", "motivo": "el escáner corre en el propio servidor"}
                                        for i in ids}
                escaneo = None
                if comando and ids:
                    fallidas = [i for i in ids if (vulnerabilidades.get(i) or {}).get("estado") != "ok"]
                    escaneo = bool(fallidas)
                _durable(db, f"escaner-{servidor['nombre']}", escaneo, ahora, SIN_MEDIR_S, "escáner sin resultados",
                         f"En {servidor['nombre']} el escáner no da resultado para alguna imagen hace más de un día: de "
                         "esas no se sabe qué vulnerabilidades hay ni qué es urgente.")
                # Las piezas públicas que hace días no se pueden comparar con lo publicado (salvo las que la
                # configuración deja sin fuente a propósito).
                ciegas = [p["pieza"] for p in piezas if p["estado"] == "desconocido" and not p.get("propia")
                          and not p.get("sistema") and p["pieza"] != "(sin referencia)"
                          and p["motivo"] not in ("registro sin fuente aprobada", "fuente apagada en la configuración")]
                # Y las que tienen una versión nueva sin fecha (el detalle del registro falla): esperarían para siempre sin
                # que nada avise. La que no tiene huella ya la avisa «trabada», si se aplica sola.
                ciegas += [p["pieza"] for p in piezas if p.get("candidata")
                           and p["candidata"]["compuerta_version"] == "espera: sin fecha de publicación"]
                _durable(db, f"fuentes-{servidor['nombre']}", bool(ciegas) if con_fuentes else None, ahora, 3 * 86400,
                         "piezas sin poder saber", f"En {servidor['nombre']} hay piezas que hace más de tres días no se "
                         f"pueden comparar con lo publicado: {', '.join(sorted(set(ciegas))[:10])}.")
                for p in piezas:
                    p["vulnerabilidades"] = vulnerabilidades.get(p["imagen_id"]) if p["imagen_id"] else None
                restante = cfg["escaner"]["tope_s"] - (_reloj() - inicio)
                clases = _clasificar(cfg, db, piezas, comando, kev, ahora, restante, escanear)
                c = estado.registrar(db, servidor["nombre"], piezas, ahora)
                for clave in cambios:
                    cambios[clave] += c[clave]
                presentes = set()
                for p in piezas:
                    presentes |= _kev(cfg, db, servidor["nombre"], p, ahora, kev["estado"] == "ok")
                    if p.get("candidata"):
                        desde = estado.detectada(db, p["candidata"]["id"]) or ahora
                        p["candidata"]["detectada"] = desde
                        # El reinicio pendiente cuenta como un parche de seguridad: casi siempre lo es.
                        vuln = {"altas": 1} if p.get("sistema") else p["vulnerabilidades"]
                        p["candidata"]["plazo"] = analisis.plazo(cfg, p["candidata"], vuln, desde,
                                                                 clases.get(p["candidata"]["id"]))
                        cid = p["candidata"]["id"]
                        if analisis._fecha(p["candidata"]["plazo"]["vence"]).timestamp() < ahora:
                            estado.incidente(db, f"plazo-{cid}", "plazo vencido",
                                             f"En {servidor['nombre']}, {p['pieza']} sigue en {p['candidata']['actual']}: el "
                                             f"plazo para pasar a {p['candidata']['propuesta']} venció el "
                                             f"{p['candidata']['plazo']['vence'][:10]}.", ahora)
                        elif p.get("sistema") or estado.marca(db, estado.ORIGEN + cid) is not None:
                            # Cambió la versión de la que parte y su plazo empezó de nuevo: el vencido era del atraso
                            # de antes, que terminó. O es el reinicio, cuyo plazo no depende de ninguna medición (su
                            # clase es la declarada): si la configuración lo cambió y no venció, el vencido ya no
                            # corresponde. Solo por eso: lo que no se pudo medir no cierra un plazo.
                            estado.cerrar_incidente(db, f"plazo-{cid}", ahora)
                        estado.quitar_marca(db, estado.ORIGEN + cid)
                # Solo se cierran acá los de piezas que ya no corren; los demás los abre o cierra su propia medición.
                for prefijo in ("kev:", "kevimg:"):
                    estado.cerrar_por_prefijo(db, f"{prefijo}{servidor['nombre']}:", ahora, salvo=presentes)
                for identificador in c["cerradas"] + c["descartadas"]:
                    for clase in ("plazo", "fallo", "trabada"):
                        estado.cerrar_incidente(db, f"{clase}-{identificador}", ahora)
                    estado.desbloquear(db, identificador)
                    estado.quitar_marca(db, estado.ORIGEN + identificador)
                # Lo roto o a medias (`roto-`, `ambiguo-`) no lo cierra el observador: ver la versión no prueba que
                # funcione ni que hayan vuelto todos sus servicios. Lo cierra una persona (`resuelto`).
                _soporte(cfg, db, servidor["nombre"], piezas, ahora)
            servidores.append({"nombre": servidor["nombre"], "estado": "ok", "motivo": "",
                               "sistema": sis, "piezas": piezas, "errores": foto["errores"]})
        _pausa(cfg, db, ahora)
        _incumplibles(cfg, db, ahora)
        censo_vm = None
        if cfg["maquinas"]:
            censo_vm = maquinas.leer(cfg["maquinas"], ahora)
            vistos = set()
            for clave, clase, texto in maquinas.hallazgos(cfg["maquinas"], censo_vm):
                vistos.add(clave)
                estado.incidente(db, clave, clase, texto, ahora)
            if censo_vm["estado"] == "ok":
                estado.cerrar_por_prefijo(db, "maquina", ahora, salvo=vistos)
        lista_repos = repos.revisar(cfg, pedir, leer_local, con_fuentes) if cfg["repos"] else []
        sello.revisar_repos(cfg, db, {x["nombre"]: x["local"] for x in lista_repos}, ahora)
        lista_equipos = _equipos(cfg, db, ahora, leer_equipo)
        corrida = {"ts": ahora, "servidores": servidores, "cambios": cambios,
                   "kev": {"estado": kev["estado"], "motivo": kev.get("motivo", "")},
                   "fuentes": {k: {"estado": v["estado"], "motivo": v["motivo"]} for k, v in consultadas.items()},
                   "maquinas": censo_vm, "repos": lista_repos, "equipos": lista_equipos,
                   "incidentes": estado.incidentes(db)}
        corrida["ficha"] = informe.publicar(cfg["registro_dir"], corrida)
        texto = informe.resumen(corrida)
        informe._escribir(os.path.join(cfg["estado_dir"], "resumen.txt"), texto)
        estado.anotar_corrida(db, ahora, {
            "servidores": {s["nombre"]: s["estado"] for s in servidores},
            "nuevas": len(cambios["nuevas"]), "cerradas": len(cambios["cerradas"]), "descartadas": len(cambios["descartadas"])})
        corrida["resumen"] = texto
        corrida["_kev"] = kev["cves"]
        return corrida
    finally:
        db.close()


def _kev(cfg, db, servidor, p, ahora, kev_ok=True):
    """Los incidentes de fallas con explotación conocida en una pieza expuesta: sin arreglo publicado (en seguida), o con
    arreglo pero sin una imagen nueva que el vigía pueda aplicar (pasado el plazo de urgencia). Con el escaneo
    desconocido, no cambia nada. Devuelve las claves de la pieza."""
    sufijo = analisis.identificador(servidor, p["pieza"], "kev", "")
    sin, img = f"kev:{servidor}:{sufijo}", f"kevimg:{servidor}:{sufijo}"
    v = p.get("vulnerabilidades") or {}
    # Hacen falta las dos mediciones: el escaneo y la lista KEV. Sin la lista, «no hay KEV» no se sabe.
    medido = v.get("estado") == "ok" and p["expuesto"] and kev_ok
    if not p["expuesto"]:
        medido, v = True, {}
    if not medido:
        return {sin, img}
    _durable(db, sin, bool(v.get("kev_sin_arreglo")), ahora, 0, "falla explotada sin arreglo",
             f"En {servidor}, {p['pieza']} da a internet y tiene fallas con explotación conocida sin arreglo publicado "
             f"({', '.join((v.get('kev_sin_arreglo') or [])[:10])}). El vigía no puede arreglarlo: hace falta mitigarlo "
             "a mano.")
    # Sin imagen nueva es también una candidata que el escáner comprobó que no arregla ninguno de esos KEV.
    c = p.get("candidata") or {}
    sin_imagen = bool(v.get("kev_con_arreglo")) and (not c or (c.get("arreglo") is not None and not c.get("urgencia")))
    _durable(db, img, sin_imagen, ahora, cfg["clases"]["kev_expuesto"]["plazo_h"] * 3600, "falla explotada sin imagen nueva",
             f"En {servidor}, {p['pieza']} da a internet y tiene fallas con explotación conocida "
             f"({', '.join((v.get('kev_con_arreglo') or [])[:10])}) que ya tienen arreglo, pero no hay una imagen nueva "
             "que el vigía pueda aplicar. Hace falta una persona.")
    return {sin, img}


def _pausa(cfg, db, ahora):
    ruta = os.path.join(cfg["estado_dir"], "PAUSA")
    try:
        vieja = ahora - os.stat(ruta).st_mtime > cfg["pausa_max_dias"] * 86400
    except OSError:
        vieja = False
    if vieja:
        estado.incidente(db, "pausa", "vigía en pausa",
                         f"El vigía está en pausa (archivo PAUSA) hace más de {cfg['pausa_max_dias']} días: no aplica nada.",
                         ahora)
    else:
        estado.cerrar_incidente(db, "pausa", ahora)


def _incumplibles(cfg, db, ahora):
    """Una configuración que no puede cumplir sus plazos lo avisa: la configuración igual carga (dejar de vigilar sería
    peor), pero un plazo vencido de esas clases no diría que algo anda mal."""
    fallan = _config.incumplibles(cfg)
    if not fallan:
        estado.cerrar_incidente(db, "plazos-incumplibles", ahora)
        return
    estado.incidente(db, "plazos-incumplibles", "plazos incumplibles",
                     "La configuración no puede cumplir sus plazos: " + "; ".join(
                         f"{clase} pide {horas} h entre maduración y espera a su ventana, y su plazo es de {plazo} h"
                         for clase, horas, plazo in fallan)
                     + ". Esos plazos vencerían en la operación normal: hace falta una ventana diaria (ventana_urgente), "
                       "una maduración más corta o un plazo más largo (clases).", ahora)


def _soporte(cfg, db, servidor, piezas, ahora):
    """Una pieza que sigue una rama declarada con su fin de soporte cerca pide decidir el paso a otra rama. Se cierra
    cuando la configuración cambia la rama o la fecha, o cuando la pieza deja de correr."""
    activas = {}
    for p in piezas:
        comp = _config.componente(cfg, p["pieza"])
        if p.get("sistema") or not comp.get("soporte_hasta"):
            continue
        hasta = datetime.fromisoformat(comp["soporte_hasta"]).replace(tzinfo=timezone.utc)
        if ahora >= (hasta - timedelta(days=cfg["aviso_soporte_dias"])).timestamp():
            activas[f"{p['pieza']}|{comp['rama']}|{comp['soporte_hasta']}"] = (p["pieza"], comp)
    prefijo = f"soporte:{servidor}:"
    for clave in estado.marcas_con(db, prefijo):
        if clave not in activas:
            estado.cerrar_incidente(db, f"soporte-{servidor}-{clave.split('|', 1)[0]}", ahora)
            estado.desde(db, prefijo + clave, False, ahora)
    for clave, (pieza, comp) in sorted(activas.items()):
        estado.desde(db, prefijo + clave, True, ahora)
        estado.incidente(db, f"soporte-{servidor}-{pieza}", "fin de soporte",
                         f"En {servidor}, {pieza} sigue la rama {comp['rama']}, con soporte hasta el "
                         f"{comp['soporte_hasta']}: hay que decidir el paso a otra rama y declararlo en la configuración "
                         "(rama y soporte_hasta).", ahora)


# --- 0.6.0, etapa 3: los equipos que se actualizan por su vía (CONTRATO §11). El vigía no aplica nada ahí: verifica que
# se apliquen y llama a una persona si no. ---
_DE_EQUIPO = ("sin-medir", "automaticas", "seguridad", "reinicio", "version")


def _equipos(cfg, db, ahora, leer):
    """Lee cada equipo y abre o cierra sus incidentes. Un campo en `null` (no se pudo medir) no abre ni cierra el suyo, y
    una lectura inválida no cambia nada salvo, pasado un día, `equipo-sin-medir-<nombre>`."""
    vigentes = {f"equipo-{k}-{e['nombre']}" for e in cfg["equipos"] for k in _DE_EQUIPO}
    estado.cerrar_por_prefijo(db, "equipo-", ahora, salvo=vigentes)
    nombres = {e["nombre"] for e in cfg["equipos"]}
    for prefijo in ("equipo-pend:", "equipo-version:"):
        for resto in estado.marcas_con(db, prefijo):
            if resto.split(":", 1)[0] not in nombres:
                estado.desde(db, prefijo + resto, False, ahora)
    for resto in estado.marcas_con(db, "equipo-"):
        if "equipo-" + resto not in vigentes and not resto.startswith(("pend:", "version:")):
            estado.desde(db, "equipo-" + resto, False, ahora)
    lista = []
    for e in cfg["equipos"]:
        n = e["nombre"]
        t = censo.tomar_equipo(e, ahora, cfg["foto_vigencia_s"], leer)
        lista.append(t)
        _durable(db, f"equipo-sin-medir-{n}", t["estado"] != "ok", ahora, SIN_MEDIR_S, "equipo sin medir",
                 f"El vigía no puede leer el equipo {n} desde hace más de un día ({t['motivo'] or 'sin lectura'}): no "
                 "sabe si se está actualizando.")
        if t["estado"] != "ok":
            continue
        x = t["lectura"]
        _durable(db, f"equipo-automaticas-{n}", None if x["automaticas"] is None else not x["automaticas"], ahora, 0,
                 "equipo sin actualizaciones automáticas",
                 f"En {n}, las actualizaciones automáticas están apagadas: nadie instala lo que sale.")
        plazo = cfg["sistema_plazo_h"]
        _durable(db, f"equipo-reinicio-{n}", x["reinicio_pedido"], ahora, plazo * 3600, "equipo pide reinicio",
                 f"{n} pide reiniciar hace más de {plazo} h: lo instalado no está en uso hasta que se reinicie.")
        if x["pendientes"] is not None:
            # Cada pendiente de seguridad cuenta desde que apareció, por su nombre: si los de ayer entran y hoy salen
            # otros, se está actualizando.
            seguridad = {p["nombre"] for p in x["pendientes"] if p["seguridad"]}
            mas_viejo = estado.desde_conjunto(db, f"equipo-pend:{n}:", seguridad, ahora)
            if mas_viejo is not None and ahora - mas_viejo >= plazo * 3600:
                viejos = sorted(c for c, d in estado.marcas_con(db, f"equipo-pend:{n}:").items()
                                if ahora - d >= plazo * 3600)
                estado.incidente(db, f"equipo-seguridad-{n}", "equipo con parches de seguridad pendientes",
                                 f"En {n} hay actualizaciones de seguridad pendientes desde hace más de {plazo} h: "
                                 f"{', '.join(viejos[:10])}{' y más' if len(viejos) > 10 else ''}.", ahora)
            else:
                estado.cerrar_incidente(db, f"equipo-seguridad-{n}", ahora)
        if x["version"] is not None and x["disponible"] is not None:
            # El atraso cuenta desde que la versión que corre quedó atrás: si se actualiza y sale otra, empieza de nuevo.
            atrasada = {x["version"]} if x["disponible"] != x["version"] else set()
            desde = estado.desde_conjunto(db, f"equipo-version:{n}:", atrasada, ahora)
            ordinario = cfg["clases"]["ordinario"]["plazo_h"]
            if desde is not None and ahora - desde >= ordinario * 3600:
                estado.incidente(db, f"equipo-version-{n}", "equipo atrasado",
                                 f"{n} corre {x['version']} y hay {x['disponible']} disponible desde hace más de "
                                 f"{ordinario} h: no se está actualizando por su vía.", ahora)
            else:
                estado.cerrar_incidente(db, f"equipo-version-{n}", ahora)
    return lista
