"""Vigilancia continua (CONTRATO §9): los chequeos que corren cada pocos minutos, con su propio candado, y el latido para
un monitor fuera de banda.

Un chequeo es un sensor: mira una sola cosa y dice `bien`, `mal` o `desconocido`. Decide el vigía: abre un incidente
cuando algo lleva mal más que su tolerancia, lo cierra cuando vuelve a estar bien y avisa en la misma pasada. Lo que no se
pudo medir no abre ni cierra ese incidente y nunca cuenta como bien; si dura más de un día, es otro incidente.

Un chequeo nunca escribe en un servidor: un GET por https, una conexión TLS que solo mira el certificado, una consulta de
RDAP sin credenciales o un comando de lectura que declara la instancia.
"""
import http.client
import json
import re
import socket
import ssl
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from . import censo, corrida, estado, fuentes, informe, repos, sello

BIEN, MAL, DESCONOCIDO = "bien", "mal", "desconocido"
SIN_MEDIR_S = 24 * 3600
# El temporizador no es exacto: un chequeo de cada cinco minutos no se saltea una pasada porque llegó unos segundos antes.
MARGEN_S = 60
TOPE_LATIDO_S = 60
MAX_SALIDA = 65536
_ULTIMO = "chequeo:ultimo:"
# RFC 3339: el desplazamiento horario, con horas de 00 a 23 y minutos de 00 a 59. Fuera de eso la fecha no se entiende.
_FECHA = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$")
_RED = (fuentes.FuenteError, OSError, ValueError, http.client.HTTPException)


def _linea(crudo, largo=200):
    """La primera línea de una salida, saneada: solo caracteres imprimibles y hasta `largo`."""
    if isinstance(crudo, bytes):
        crudo = crudo.decode("utf-8", "replace")
    lineas = str(crudo).strip().splitlines()
    return "".join(c for c in (lineas[0] if lineas else "") if c.isprintable()).strip()[:largo]


def _vence(vence, ahora, minimos, que):
    fecha = informe._cuando(vence, "%Y-%m-%d")
    if vence <= ahora:
        return MAL, f"{que} venció el {fecha}"
    texto = f"{que} vence el {fecha}: faltan {(vence - ahora) // 86400} días"
    if vence - ahora < minimos * 86400:
        return MAL, f"{texto} (el mínimo es {minimos})"
    return BIEN, texto


def _https(ch, pedir):
    try:
        # Sin seguir redirecciones: el estado que se mide es el de la URL declarada, no el de otro servidor.
        codigo, _, cuerpo = pedir(ch["url"], {"Accept": "*/*"}, tope=ch["tope_s"], redirigir=False)
    except _RED as e:
        # Lo que se mide es que se llegue: no llegar (sin conexión, un certificado que no valida) es «mal».
        return MAL, f"no se pudo llegar ({_linea(str(e)) or type(e).__name__})"
    if codigo not in ch["estados"]:
        return MAL, f"respondió {codigo}"
    if ch["contiene"] is not None and ch["contiene"].encode("utf-8") not in cuerpo:
        return MAL, f"respondió {codigo}, pero sin el texto esperado"
    return BIEN, f"respondió {codigo}"


def conectar_tls(host, puerto, tope):
    """El certificado que presenta `host:puerto`, validado con las autoridades del sistema y contra ese nombre. Abre la
    conexión, lee el certificado y la cierra: no manda nada más. Lanza `ssl.SSLCertVerificationError` si no valida y
    `OSError` si no conecta."""
    contexto = ssl.create_default_context()
    with socket.create_connection((host, puerto), timeout=tope) as crudo:
        with contexto.wrap_socket(crudo, server_hostname=host) as s:
            return s.getpeercert()


def _certificado(ch, ahora, conectar):
    donde = f"{ch['host']}:{ch['puerto']}"
    try:
        cert = conectar(ch["host"], ch["puerto"], ch["tope_s"])
    except ssl.SSLCertVerificationError as e:
        # Se llegó y el certificado no valida (vencido, de otro nombre, de una autoridad desconocida): eso está mal, no es
        # una conexión que falla.
        return MAL, f"el certificado de {donde} no valida ({_linea(getattr(e, 'verify_message', None) or str(e))})"
    except (OSError, ValueError) as e:
        return DESCONOCIDO, f"no se pudo conectar a {donde} ({type(e).__name__})"
    try:
        vence = int(ssl.cert_time_to_seconds(cert["notAfter"]))
    except (TypeError, KeyError, ValueError):
        return DESCONOCIDO, f"el certificado de {donde} no dice cuándo vence"
    return _vence(vence, ahora, ch["dias_minimos"], f"el certificado de {donde}")


def _segundos(texto):
    """Una fecha de RDAP (RFC 3339) en segundos, o None si no se entiende."""
    m = _FECHA.fullmatch(texto) if isinstance(texto, str) else None
    if m is None:
        return None
    try:
        base = datetime(*(int(x) for x in m.groups()[:6]), tzinfo=timezone.utc)
    except ValueError:
        return None
    zona = m.group(7)
    corrimiento = 0 if zona == "Z" else (1 if zona[0] == "+" else -1) * (int(zona[1:3]) * 3600 + int(zona[4:6]) * 60)
    return int(base.timestamp()) - corrimiento


def vencimiento_rdap(cuerpo):
    """El vencimiento que da una respuesta RDAP (un evento `expiration`, RFC 9083), en segundos. None si no se entiende:
    sin ese evento, o con uno ilegible. Con más de uno, el más cercano."""
    try:
        eventos = json.loads(cuerpo.decode("utf-8"))["events"]
    except (ValueError, UnicodeDecodeError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(eventos, list):
        return None
    fechas = []
    for e in eventos:
        if isinstance(e, dict) and e.get("eventAction") == "expiration":
            ts = _segundos(e.get("eventDate"))
            if ts is None:
                return None
            fechas.append(ts)
    return min(fechas) if fechas else None


def _dominio(ch, ahora, pedir):
    try:
        codigo, _, cuerpo = pedir(ch["url"], {"Accept": "application/rdap+json, application/json"}, tope=ch["tope_s"],
                                  maximo=1 << 20, redirigir=False)
    except _RED as e:
        return DESCONOCIDO, f"no se pudo consultar el RDAP ({_linea(str(e)) or type(e).__name__})"
    if codigo != 200:
        return DESCONOCIDO, f"el RDAP respondió {codigo}"
    vence = vencimiento_rdap(cuerpo)
    if vence is None:
        return DESCONOCIDO, "la respuesta del RDAP no dice cuándo vence el dominio"
    return _vence(vence, ahora, ch["dias_minimos"], "el dominio")


def _correr(argv, tope):
    """(código, salida) de un comando de la instancia, o (None, motivo) si no existe o no terminó en `tope` segundos. La
    salida va a un archivo temporal, no a la memoria, y se leen sus primeros 64 KiB; si no dice nada, los de la salida de
    errores."""
    with tempfile.TemporaryFile() as salida, tempfile.TemporaryFile() as errores:
        try:
            p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=salida, stderr=errores, timeout=tope)
        except subprocess.TimeoutExpired:
            return None, f"no terminó en {tope} s"
        except OSError as e:
            return None, f"no se pudo correr ({type(e).__name__})"
        salida.seek(0)
        texto = salida.read(MAX_SALIDA)
        if not texto.strip():
            errores.seek(0)
            texto = errores.read(MAX_SALIDA)
        return p.returncode, texto


def _comando(ch, correr):
    codigo, salida = correr(list(ch["comando"]), ch["tope_s"])
    if codigo is None:
        return DESCONOCIDO, _linea(salida) or "no se pudo correr"
    linea = _linea(salida) or "sin salida"
    if codigo == 0:
        return BIEN, linea
    if codigo < 0:
        # Lo cortó una señal: no es un código que eligió el sensor, así que no dice qué ve.
        return DESCONOCIDO, f"lo cortó la señal {-codigo} ({linea})"
    return MAL, f"salió con {codigo}: {linea}"


def medir(ch, ahora, pedir=fuentes.pedir, conectar=conectar_tls, correr=_correr):
    """(resultado, detalle) de un chequeo. Un error inesperado es «desconocido»: ningún camino de error da «bien»."""
    try:
        if ch["tipo"] == "https":
            return _https(ch, pedir)
        if ch["tipo"] == "certificado":
            return _certificado(ch, ahora, conectar)
        if ch["tipo"] == "dominio":
            return _dominio(ch, ahora, pedir)
        return _comando(ch, correr)
    except Exception as e:                                     # un sensor roto no frena a los demás
        return DESCONOCIDO, f"error al medir ({type(e).__name__})"


def _que(ch):
    return {"https": lambda: ch["url"], "certificado": lambda: f"certificado de {ch['host']}:{ch['puerto']}",
            "dominio": lambda: f"vencimiento del dominio, {ch['url']}",
            "comando": lambda: "sensor de la instancia"}[ch["tipo"]]()


def _registrar(db, ch, resultado, detalle, ahora):
    """`chequeo-<nombre>` se abre con `tolerancia_min` en mal y se cierra al volver a bien; lo desconocido no lo toca.
    `chequeo-sin-medir-<nombre>` se abre con más de un día en desconocido y se cierra cuando se vuelve a medir."""
    nombre, tolerancia = ch["nombre"], ch["tolerancia_min"]
    corrida._durable(db, f"chequeo-{nombre}", None if resultado == DESCONOCIDO else resultado == MAL, ahora,
                     tolerancia * 60, "chequeo en mal",
                     f"El chequeo {nombre} ({_que(ch)}) da mal{f' hace {tolerancia} min o más' if tolerancia else ''}: "
                     f"{detalle}.")
    corrida._durable(db, f"chequeo-sin-medir-{nombre}", resultado == DESCONOCIDO, ahora, SIN_MEDIR_S,
                     "chequeo sin medir", f"El chequeo {nombre} ({_que(ch)}) no se puede medir hace más de un día "
                     f"({detalle}): no se sabe si anda.")
    estado.marcar(db, _ULTIMO + nombre, ahora)


def _olvidar(cfg, db, ahora):
    """Un chequeo que la configuración ya no declara: sus incidentes se cierran (lo decidió una persona al sacarlo) y sus
    marcas se borran, para que no vuelva con una historia vieja si se lo declara de nuevo."""
    nombres = {ch["nombre"] for ch in cfg.get("chequeos") or []}
    vigentes = {f"chequeo-{n}" for n in nombres} | {f"chequeo-sin-medir-{n}" for n in nombres}
    estado.cerrar_por_prefijo(db, "chequeo-", ahora, salvo=vigentes)
    for resto in estado.marcas_con(db, "chequeo-"):
        if "chequeo-" + resto not in vigentes:
            estado.desde(db, "chequeo-" + resto, False, ahora)
    for nombre in estado.marcas_con(db, _ULTIMO):
        if nombre not in nombres:
            estado.desde(db, _ULTIMO + nombre, False, ahora)


def _toca(ch, ultimo, ahora):
    # Un reloj que volvió atrás no deja un chequeo sin correr hasta alcanzar la hora vieja.
    return ultimo is None or ultimo > ahora or ahora - ultimo >= ch["cada_min"] * 60 - MARGEN_S


def chequear(cfg, ahora=None, pedir=fuentes.pedir, conectar=conectar_tls, correr=_correr, avisador=corrida._avisador,
             latir_con=corrida._avisador, tomar=censo.tomar, leer_local=repos._correr):
    """Una pasada: los chequeos que tocan según su `cada_min`, sus incidentes, los avisos pendientes (de todo el vigía) y,
    si terminó, el latido. Lleva su propio candado (`chequeo.candado`): no espera a una corrida larga, y dos pasadas de
    `chequear` nunca se encuentran. Lanza `corrida.Ocupado` si hay otra en curso."""
    ahora = int(ahora if ahora is not None else time.time())
    try:
        candado = corrida.Candado(cfg["estado_dir"], "chequeo.candado")
    except corrida.Ocupado:
        raise corrida.Ocupado("hay otra pasada de chequear en curso") from None
    try:
        db = estado.abrir(cfg["estado_dir"])
        try:
            ultimos = estado.marcas_con(db, _ULTIMO)
            hechos = []
            for ch in cfg.get("chequeos") or []:
                if not _toca(ch, ultimos.get(ch["nombre"]), ahora):
                    continue
                # Cada uno se mide fuera de toda transacción y se anota en seguida: un corte no pierde los anteriores.
                resultado, detalle = medir(ch, ahora, pedir, conectar, correr)
                _registrar(db, ch, resultado, detalle, ahora)
                hechos.append({"nombre": ch["nombre"], "tipo": ch["tipo"], "resultado": resultado, "detalle": detalle})
            _olvidar(cfg, db, ahora)
            mirado = _sello(cfg, db, ahora, tomar, leer_local)
            avisos = corrida.avisar(cfg, db, ahora, avisador)
        finally:
            db.close()
        latir(cfg, "chequeo", latir_con)
        return {"ts": ahora, "total": len(cfg.get("chequeos") or []), "chequeos": hechos, "avisos": avisos,
                "sello": mirado}
    finally:
        candado.soltar()


_SELLO = "sello:ultimo"


def _sello(cfg, db, ahora, tomar, leer_local):
    """El sello, si la instancia declaró `sello.cada_min` y toca (CONTRATO §10). Devuelve si se miró."""
    cada = (cfg.get("sello") or {}).get("cada_min")
    if not cada or not _toca({"cada_min": cada}, estado.marcas_con(db, _SELLO).get(""), ahora):
        return False
    sello.revisar_todo(cfg, db, tomar, leer_local, ahora)
    estado.marcar(db, _SELLO, ahora)
    return True


def texto(r):
    lineas = [f"Chequeos: tocaban {len(r['chequeos'])} de {r['total']}."]
    lineas += [f"- {h['nombre']} ({h['tipo']}): {h['resultado']} · {h['detalle']}" for h in r["chequeos"]]
    if r.get("sello"):
        lineas.append("Sello: mirado.")
    return "\n".join(lineas) + "\n"


def _abiertos(cfg):
    try:
        db = estado.abrir(cfg["estado_dir"])
        try:
            return len(estado.incidentes(db))
        finally:
            db.close()
    except Exception:
        return None


def latir(cfg, que, correr=corrida._avisador):
    """El latido para un monitor fuera de banda: el comando `latido` de la instancia, con qué terminó (`corrida`,
    `ejecutor` o `chequeo`) y cuántos incidentes hay abiertos («desconocido» si no se pudieron contar). Se llama solo
    cuando eso terminó bien. Si falla, no frena nada: el monitor se entera porque deja de llegar. Devuelve el código del
    comando, o None."""
    if not cfg.get("latido"):
        return None
    try:
        abiertos = _abiertos(cfg)
        return correr(list(cfg["latido"]) + [que, "desconocido" if abiertos is None else str(abiertos)], TOPE_LATIDO_S)
    except Exception:
        return None
