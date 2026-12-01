"""Proveedor `outlook` de `archivo.destino/1` (CONTRATO §2.3): restaurar el árbol regenerado a un archivo de datos de
Outlook nuevo, por un IMAP local efímero (`imap_local`) y un perfil aparte (`outlook_regen`), y tomar las huellas de
ese archivo por COM (`mail.outlook.lectura.huellas`) sobre una copia.

Trae dos verbos propios de `reconstruir`: `pst` (árbol -> archivo de datos nuevo -> `pst.json`, CONTRATO §5.14) e
`imap` (levantar | estado | vaciar | detener el IMAP efímero). Lo del motor (`cargar_arbol`, `validar_arbol`,
`_espacio`, `_sha_pst`, `ErrorFatal`...) se busca en `archivo.reconstruir` al llamarlo (R2): sustituir
`reconstruir._espacio` o `reconstruir.shutil.disk_usage` en una prueba lo sustituye también acá.

Importar este módulo no tiene efectos: `imap_local` y `outlook_regen` leen la configuración ya registrada y no
importan nada de Windows.
"""
import collections
import contextlib
import datetime
import hashlib
import os
import shutil
import time
from pathlib import Path

from archivo import textos

from mail.outlook import lectura as outlook_read  # noqa: E402  (huellas y pids de Outlook por COM)

from . import imap_local, outlook_regen

nombre = "outlook"
origen_huellas = "com"
capacidades = frozenset({"restaurar", "huellas"})
#: Los errores del destino que `reconstruir` muestra como «reconstruir.py <verbo>: ERROR -- …» (código 2).
errores = (imap_local.ErrorIMAP, outlook_regen.ErrorOutlook)


def _r():
    from archivo import reconstruir
    return reconstruir


def _nombre_imap():
    """Cómo se nombra el IMAP efímero en las líneas de estado (`reconstruir.nombre_imap`)."""
    return imap_local._texto("reconstruir.nombre_imap", "IMAP local")


# =========================================================================================
# pst
# =========================================================================================

def plan_subida(datos, raiz):
    """Plan de `imap_local.Subida`: cada carpeta que el árbol crea (vacías incluidas) con su nombre IMAP, y
    cada ítem del manifiesto (archivo local + SHA-256) en la suya. Rehúsa si los conteos del manifiesto no son
    los de `carpetas.json` o si una carpeta de primer nivel se llama como la raíz IMAP."""
    ErrorFatal = _r().ErrorFatal
    nodos = [c for c in datos["carpetas"]["carpetas"] if c.get("creada")]
    for c in nodos:
        if len(c["niveles"]) == 1 and c["niveles"][0].casefold() == raiz.casefold():
            raise ErrorFatal(f"el árbol trae una carpeta de primer nivel {raiz!r}: elegí otra --raiz-imap")
    por_niveles = {tuple(c["niveles"]): imap_local.ruta_imap(raiz, c["niveles"]) for c in nodos}
    if len(set(por_niveles.values())) != len(por_niveles):
        raise ErrorFatal("dos carpetas del árbol dan el mismo nombre IMAP")
    items = []
    for it in datos["manifiesto"]["items"]:
        niv = tuple(it["carpeta_outlook"]["niveles"])
        if niv not in por_niveles:
            raise ErrorFatal(f"el ítem {it['clave']} va a una carpeta que carpetas.json no crea: {'/'.join(niv)!r}")
        items.append({"clave": it["clave"], "ruta_imap": por_niveles[niv], "sha256": it["sha256"],
                      "archivo": os.path.join(datos["dir"], *it["archivo"].split("/"))})
    items.sort(key=lambda x: (x["ruta_imap"], x["clave"]))
    cuenta = collections.Counter(i["ruta_imap"] for i in items)
    for c in nodos:
        if cuenta.get(por_niveles[tuple(c["niveles"])], 0) != c["n_arbol"]:
            raise ErrorFatal(f"carpetas.json dice {c['n_arbol']} ítem(s) en {'/'.join(c['niveles'])!r} y el "
                             "manifiesto trae otra cantidad")
    esperado_imap = {tuple(r.split(imap_local.SEPARADOR)[1:]): cuenta.get(r, 0) for r in por_niveles.values()}
    return {"raiz": raiz, "carpetas": sorted(por_niveles.values(), key=lambda s: (s.count("/"), s)),
            "items": items, "por_niveles": por_niveles, "esperado_imap": esperado_imap}


def _nombre_pst(man, ts):
    etiqueta = man["lote"] if man.get("modo") == "lote" else f"restore {man.get('sam')}"
    nombre = f"{etiqueta} regenerado {ts}.pst"
    if set(nombre) & _r()._PROHIBIDOS_ARCHIVO:
        raise _r().ErrorFatal(f"el nombre del PST no es válido en Windows: {nombre!r}")
    return nombre


def _vaciar(fabrica, raiz):
    im = fabrica()
    try:
        return imap_local.vaciar(im, raiz)
    finally:
        with contextlib.suppress(Exception):
            im.logout()


def _ensayo_pst(a, plan, dest):
    r = _r()
    saneados = convocatorias = sin_fecha = distintos = 0
    for it in plan["items"]:
        datos = r._leer_largo(it["archivo"])
        if hashlib.sha256(datos).hexdigest() != it["sha256"]:
            distintos += 1
            continue
        saneados += bool(imap_local.sanear_destinatarios(datos)[1])
        convocatorias += bool(imap_local.sanear_convocatorias(datos)[1])
        sin_fecha += imap_local.internaldate(datos)[1]
    print(f"  ENSAYO: {saneados} mensaje(s) con To/Cc de readpst "
          f"({'se sanean en la copia que se sube' if a.sanear_destinatarios else 'NO se sanean'}) · {convocatorias} "
          f"convocatoria(s) con el SUMMARY sin decodificar ({'se sanean' if a.sanear_convocatorias else 'NO se sanean'}) "
          f"· {sin_fecha} sin Date (INTERNALDATE = hora de la subida) · {distintos} .eml distinto(s) del manifiesto")
    if dest.loopback:
        try:
            est = imap_local.estado()
            print(f"  {_nombre_imap()}: instalado {est['dovecot']} · conf al día {est['conf_al_dia']} · vivo "
                  f"{est['vivo']} · puerto {'atiende' if est['saludo'] else 'libre'}")
        except imap_local.ErrorIMAP as e:
            print(f"  !! {_nombre_imap()}: {e}")
    pids = outlook_read.outlook_pids()
    perfil = outlook_regen.PERFIL_F8
    print(f"  Outlook: {f'cerrado (se abre con el perfil {perfil})' if not pids else f'{len(pids)} proceso(s): el perfil se verifica al correr'}")
    print("ENSAYO: no se subió nada ni se tocó Outlook." + (" Hay .eml distintos: NO seguir." if distintos else
                                                             " Repetir sin --ensayo."))
    return 1 if distintos else 0


def _conteo_json(conteo):
    return {"/".join(k): v for k, v in sorted(conteo.items())}


def _cierre_pst(registro, sesion, ref, fabrica, raiz):
    """Pase lo que pase: vaciar el IMAP (el correo no queda en el WSL), esperar que el perfil lo refleje,
    soltar el Store COM y cerrar Outlook (el SHA-256 del PST se toma con Outlook cerrado)."""
    cierre = registro.setdefault("imap_vaciado", {})
    try:
        cierre["despues"] = _vaciar(fabrica, raiz)
    except Exception as e:
        cierre["error"] = f"{type(e).__name__}: {e}"
        registro["error"] = registro.get("error") or ("NO se pudo vaciar el IMAP: el correo quedó en el WSL "
                                                      "(`reconstruir.py imap vaciar`) -- " + cierre["error"])
    if ref.get("store") is not None:
        try:
            cierre["outlook_sin_copia"] = outlook_regen.esperar_borrado_imap(sesion.ns, ref["store"], raiz)
        except Exception:
            cierre["outlook_sin_copia"] = False
    ref["store"] = None
    registro["outlook"]["dialogos_clave"] = sesion.dialogos_completados()
    try:
        sesion.cerrar(forzar=True)
    except Exception as e:
        registro["outlook"]["cierre"] = f"{type(e).__name__}: {e}"
        registro["error"] = registro.get("error") or f"Outlook no se cerró: {e}"


def cmd_pst(a):
    r = _r()
    datos = r.cargar_arbol(a.arbol)
    problemas = r.validar_arbol(datos)
    for p in problemas:
        print(f"  !! {p}")
    if problemas:
        print("reconstruir.py pst: el árbol no está en condiciones de regenerarse")
        return 1
    perfil = outlook_regen.PERFIL_F8
    pst_dir = r._dir_local(a.pst_dir, "--pst-dir")
    dest = imap_local.destino(a.imap, a.permitir_imap_remoto, a.cred_imap)
    plan = plan_subida(datos, a.raiz_imap)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    ruta_pst = os.path.join(pst_dir, _nombre_pst(datos["manifiesto"], ts))
    esperado = outlook_regen.conteo_esperado(datos["carpetas"]["carpetas"])
    print(f"Regeneración a PST: {r._etiqueta(datos)}")
    print(f"  {len(plan['items'])} ítems en {len(plan['carpetas'])} carpetas -> IMAP {dest.host}:{dest.puerto} "
          f"bajo {a.raiz_imap!r} -> {ruta_pst}")
    tamano = sum(int(i.get("bytes") or 0) for i in datos["manifiesto"]["items"])
    libre = r._espacio(pst_dir, int(tamano * 1.3) + (256 << 20), "el PST nuevo")   # PST ≈ árbol + margen
    print(f"  árbol {tamano / 1e9:.2f} GB · libres en --pst-dir {libre / 1e9:.1f} GB (el perfil {perfil} y el WSL "
          "crecen otro tanto en C:)")
    if a.ensayo:
        return _ensayo_pst(a, plan, dest)

    registro = dict(r._cabecera(datos), ok=False, error=None, generado=r._ahora_iso(), arbol=datos["dir"],
                    pst={"archivo": ruta_pst, "bytes": None, "sha256": None},
                    imap={"host": dest.host, "puerto": dest.puerto, "raiz": a.raiz_imap, "loopback": dest.loopback},
                    sanear_destinatarios=a.sanear_destinatarios, sanear_convocatorias=a.sanear_convocatorias,
                    outlook={}, tiempos={})
    fabrica = lambda: imap_local.conectar(dest)  # noqa: E731
    conteo, perfil_previo = None, None
    t0 = time.monotonic()
    try:
        servicio = imap_local.servicio(a.minutos) if dest.loopback else contextlib.nullcontext({"acciones": []})
        with servicio as srv:
            registro["imap"]["servidor"] = srv
            vigia = outlook_regen.VigiaClave(dest.usuario, dest.clave) if dest.loopback else None
            try:
                sesion = outlook_regen.preparar(outlook_regen.PERFIL_F8, cerrar_otro=a.cerrar_outlook, vigia=vigia)
            except Exception:
                if vigia:
                    vigia.detener()
                raise
            perfil_previo = sesion.perfil_previo
            registro["outlook"].update(perfil=sesion.perfil, abierto_por_mi=sesion.abierto_por_mi,
                                       perfil_previo=perfil_previo)
            ref = {"store": None}           # la única referencia al Store COM: se suelta antes de cerrar Outlook
            try:
                ref["store"] = outlook_regen.store_de_cuenta(sesion.ns)
                registro["imap_vaciado"] = {"antes": _vaciar(fabrica, a.raiz_imap)}
                if not outlook_regen.esperar_borrado_imap(sesion.ns, ref["store"], a.raiz_imap):
                    raise outlook_regen.ErrorOutlook(f"el perfil {perfil} sigue mostrando una {a.raiz_imap!r} vieja "
                                                     "después de vaciar el servidor: no se sube encima")
                subida = imap_local.Subida(fabrica, a.raiz_imap, progreso=print)
                try:
                    registro["subida"] = subida.subir(plan, sanear=a.sanear_destinatarios, leer=r._leer_largo,
                                                      convocatorias=a.sanear_convocatorias)
                finally:
                    subida.cerrar()
                registro["sync"] = outlook_regen.sincronizar(sesion.ns, ref["store"], a.raiz_imap,
                                                             plan["esperado_imap"], a.timeout_sync * 60, progreso=print)
                res = outlook_regen.regenerar_pst(sesion.ns, ref["store"], a.raiz_imap, ruta_pst,
                                                  imap_local.nombre_desde_imap, progreso=print)
                conteo = res["conteo"]
                registro["acomodo"] = res["acomodo"]
                registro["tiempos"].update(copia_s=res["copia_s"], acomodo_s=res["acomodo_s"])
            finally:
                _cierre_pst(registro, sesion, ref, fabrica, a.raiz_imap)
    except r.ErrorFatal:
        raise
    except Exception as e:
        registro["error"] = registro.get("error") or f"{type(e).__name__}: {e}"
    if registro["error"] is None and os.path.isfile(ruta_pst):
        if outlook_regen.esperar_liberado(ruta_pst):
            registro["pst"]["bytes"], registro["pst"]["sha256"] = r._sha_pst(ruta_pst)
            # Con Outlook cerrado (montado, el PST está bloqueado en exclusiva y no se puede leer la cabecera).
            try:
                registro["pst"]["version"] = outlook_regen.exigir_pst_unicode(ruta_pst)
            except outlook_regen.ErrorOutlook as e:
                registro["error"] = str(e)
        else:
            registro["error"] = "el PST sigue bloqueado después de cerrar Outlook: no se tomó el SHA-256"
    if conteo is not None:
        cmp = outlook_regen.comparar_conteo(conteo, esperado)
        registro["conteo"] = dict(cmp, obtenido=_conteo_json(conteo))
    if perfil_previo:
        with contextlib.suppress(Exception):
            outlook_regen.reabrir(perfil_previo)
            registro["outlook"]["reabierto"] = perfil_previo
    registro["tiempos"]["total_s"] = round(time.monotonic() - t0, 1)
    registro["ok"] = registro["error"] is None and bool((registro.get("conteo") or {}).get("ok"))
    r._json(os.path.join(datos["dir"], r.PST_JSON), registro)

    sub = registro.get("subida") or {}
    print(f"PST regenerado: {'OK' if registro['ok'] else 'NO'} -- {ruta_pst}")
    if sub:
        print(f"  subida: {sub.get('mensajes')} mensajes · {sub.get('saneados_mensajes')} con To/Cc saneados · "
              f"{sub.get('saneados_convocatorias')} convocatoria(s) con el SUMMARY saneado · "
              f"{sub.get('sin_fecha_internaldate_ahora')} sin Date · {sub.get('reintentos')} reintentos")
    if registro.get("conteo"):
        c = registro["conteo"]
        print(f"  conteo por carpeta vs carpetas.json: {'OK' if c['ok'] else 'NO CUADRA'} · faltantes "
              f"{len(c['faltantes'])} · sobrantes {len(c['sobrantes'])} · distintas {c['distintas']} · por defecto "
              f"del PST {len(c['por_defecto'])}")
    v = registro.get("imap_vaciado") or {}
    print(f"  IMAP vaciado: antes {v.get('antes')} · después {v.get('despues')} carpeta(s) · perfil {perfil} sin "
          f"copia {v.get('outlook_sin_copia')}")
    if registro["pst"]["sha256"]:
        print(f"  sha256 {registro['pst']['sha256']} · {registro['pst']['bytes'] / 1e6:.1f} MB")
    if registro["error"]:
        print(f"  !! {registro['error']}")
    print(f"  \U0001F4C4 {os.path.join(datos['dir'], r.PST_JSON)}")
    return 0 if registro["ok"] else (2 if registro["error"] else 1)


# =========================================================================================
# imap: el IMAP efímero
# =========================================================================================

def cmd_imap(a):
    if a.accion == "estado":
        est = imap_local.estado()
        print(f"{_nombre_imap()} ({est['distro']}): instalado {est['dovecot']} · usuario {est['usuario']} · buzón "
              f"{est['buzon']} · conf al día {est['conf_al_dia']} · vivo {est['vivo']} · keepalives "
              f"{est['keepalives']}")
        print(f"  {imap_local.HOST}:{imap_local.PUERTO}: {est['saludo'] or 'nadie atiende'}")
        if est["vivo"] and est["saludo"]:
            im = imap_local.conectar(imap_local.destino())
            try:
                nombres = [n for n, _f in imap_local.listar(im, a.raiz_imap)
                           + imap_local.listar(im, a.raiz_imap + imap_local.SEPARADOR + "*")]
                n = sum(imap_local.contar(im, x) for x in nombres)
            finally:
                with contextlib.suppress(Exception):
                    im.logout()
            print(f"  {a.raiz_imap!r}: {len(nombres)} carpeta(s), {n} mensaje(s)"
                  + (" -- quedó correo: `reconstruir.py imap vaciar`" if n else ""))
    elif a.accion == "levantar":
        imap_local.keepalive_desprendido(a.minutos)
        info = imap_local.levantar()
        print(f"{_nombre_imap()} arriba: {info['saludo']}")
        print(f"  {'; '.join(info['acciones']) or 'ya estaba al día'} · keepalive por {a.minutos} min (o hasta "
              "`imap detener`); `pst` igual mantiene el suyo")
    elif a.accion == "vaciar":
        dest = imap_local.destino(a.imap, a.permitir_imap_remoto, a.cred_imap)
        ctx = imap_local.servicio(15) if dest.loopback else contextlib.nullcontext()
        with ctx:
            n = _vaciar(lambda: imap_local.conectar(dest), a.raiz_imap)
        print(f"IMAP {dest.host}:{dest.puerto}: {n} carpeta(s) bajo {a.raiz_imap!r} borradas")
    elif a.accion == "detener":
        imap_local.detener()
        print(f"{_nombre_imap()} y keepalives detenidos")
    return 0


def _args_imap(p):
    p.add_argument("--imap", help=f"host:puerto del IMAP (default 127.0.0.1:143, {imap_local._el_servidor()})")
    p.add_argument("--permitir-imap-remoto", action="store_true",
                   help="permite un IMAP que no es loopback (a futuro; exige --cred-imap)")
    p.add_argument("--cred-imap", help=imap_local._texto("reconstruir.ayuda_cred_imap",
                                                         "prefijo de los secretos (PREFIJO_USER / PREFIJO_PASS) "
                                                         "para otro IMAP"))
    p.add_argument("--raiz-imap", default=imap_local.RAIZ_IMAP,
                   help=f"carpeta raíz del árbol en el IMAP (default {imap_local.RAIZ_IMAP!r})")


def _parser_pst(sub):
    p = sub.add_parser("pst", help=textos.t("reconstruir.ayuda_pst", perfil=outlook_regen.PERFIL_F8))
    p.add_argument("--arbol", required=True, help="carpeta de salida de `arbol` (manifiesto, carpetas, esperado, cuadre)")
    p.add_argument("--pst-dir", required=True, help="carpeta LOCAL existente donde se crea el PST (nombre nuevo con hora)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--sanear-destinatarios", dest="sanear_destinatarios", action="store_true", default=True,
                   help="(default) reescribe en la COPIA que se sube los To/Cc con formas de readpst")
    g.add_argument("--no-sanear-destinatarios", dest="sanear_destinatarios", action="store_false",
                   help="sube los .eml tal cual")
    p.add_argument("--no-sanear-convocatorias", dest="sanear_convocatorias", action="store_false", default=True,
                   help="no decodifica en la copia que se sube el SUMMARY que readpst dejó en RFC 2047 "
                        "(default: se decodifica; sin eso Outlook muestra ilegible el asunto de la convocatoria)")
    p.add_argument("--cerrar-outlook", action="store_true",
                   help="si Outlook corre con otro perfil, lo cierra (solo sin ventanas de mail abiertas) y al final lo reabre")
    p.add_argument("--timeout-sync", type=int, default=240, help="minutos máximos esperando que Outlook sincronice")
    p.add_argument("--minutos", type=int, default=480, help="tope del keepalive del WSL durante la corrida")
    p.add_argument("--ensayo", action="store_true", help="valida el árbol y arma el plan sin subir nada ni tocar Outlook")
    _args_imap(p)


def _parser_imap(sub):
    p = sub.add_parser("imap", help=imap_local._texto("reconstruir.ayuda_imap",
                                                      "el IMAP local efímero: levantar | estado | vaciar | detener"))
    p.add_argument("accion", choices=("levantar", "estado", "vaciar", "detener"))
    p.add_argument("--minutos", type=int, default=240, help="levantar: tope del keepalive desprendido")
    _args_imap(p)


#: Los verbos propios que este destino suma a `reconstruir` (el motor los ubica en su lugar de la ayuda).
verbos = {"pst": (_parser_pst, cmd_pst), "imap": (_parser_imap, cmd_imap)}


# =========================================================================================
# Los miembros de `archivo.destino/1`
# =========================================================================================

def _opciones(opciones, **fijas):
    """Las opciones de `pst` con sus valores por defecto, completadas con las que se pasan."""
    import argparse
    p = argparse.ArgumentParser()
    _parser_pst(p.add_subparsers(dest="cmd"))
    base = vars(p.parse_args(["pst", "--arbol", "-", "--pst-dir", "-"]))
    base.update(vars(opciones) if isinstance(opciones, argparse.Namespace) else dict(opciones or {}))
    base.update(fijas)
    return argparse.Namespace(**base)


def ensayo(arbol, opciones):
    """`reconstruir pst --ensayo`: valida el árbol y arma el plan sin subir nada ni tocar Outlook. El código de salida."""
    return cmd_pst(_opciones(opciones, arbol=arbol, ensayo=True))


def restaurar(arbol, opciones, progreso=print):
    """`reconstruir pst`: el archivo de datos nuevo. Devuelve el registro del destino (`pst.json`, CONTRATO §5.14)."""
    a = _opciones(opciones, arbol=arbol, ensayo=False)
    cmd_pst(a)
    return _r()._cargar_json(os.path.join(os.path.abspath(arbol), _r().PST_JSON))


def limpiar(opciones):
    """Vacía el IMAP efímero (`reconstruir imap vaciar`): `{"carpetas_borradas": n}`."""
    a = _opciones(opciones)
    dest = imap_local.destino(a.imap, a.permitir_imap_remoto, a.cred_imap)
    ctx = imap_local.servicio(15) if dest.loopback else contextlib.nullcontext()
    with ctx:
        n = _vaciar(lambda: imap_local.conectar(dest), a.raiz_imap)
    return {"carpetas_borradas": n}


def huellas(referencia, opciones, progreso=print):
    """Las huellas del archivo de datos regenerado por COM, sobre una COPIA (el original no se monta: su SHA-256 es el
    que se aprueba). `referencia` = `{"archivo", "bytes", "sha256"}` del archivo ya hasheado; al volver lleva
    `copia_de_trabajo` (`{"archivo", "borrada"}`). `opciones`: `cerrar_outlook`, `copia_dir`."""
    r = _r()
    pst, n_bytes, sha = referencia["archivo"], referencia["bytes"], referencia["sha256"]
    copia_dir = getattr(opciones, "copia_dir", None)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dir_copia = r._dir_local(copia_dir, "--copia-dir") if copia_dir else os.path.dirname(pst)
    r._espacio(dir_copia, int(n_bytes * 1.05) + (64 << 20), "la copia de trabajo del PST")
    copia = os.path.join(dir_copia, f"{Path(pst).stem} comparar {ts}.pst")
    shutil.copyfile(pst, copia)
    if r._sha256_archivo(copia) != sha:
        os.remove(copia)
        raise r.ErrorFatal("la copia de trabajo del PST no relee igual al original")
    copia_info = {"archivo": copia, "borrada": False}
    referencia["copia_de_trabajo"] = copia_info
    vigia = outlook_regen.VigiaClave(imap_local.USUARIO_F8, imap_local.CLAVE_F8)
    try:
        sesion = outlook_regen.preparar(outlook_regen.PERFIL_F8, cerrar_otro=getattr(opciones, "cerrar_outlook", False),
                                        vigia=vigia)
    except Exception:
        vigia.detener()
        os.remove(copia)
        raise
    try:
        progreso(f"Huellas por COM de una copia del PST (el original no se monta): {copia}")
        h = outlook_read.huellas(pst=copia, ns=sesion.ns, progreso=lambda n: progreso(f"  huellas: {n} ítems…"))
    finally:
        if sesion.abierto_por_mi:
            with contextlib.suppress(Exception):
                sesion.cerrar(forzar=True)
            if outlook_regen.esperar_liberado(copia, 60):
                with contextlib.suppress(OSError):
                    os.remove(copia)
                    copia_info["borrada"] = True
        elif sesion.vigia:
            sesion.vigia.detener()
        if sesion.perfil_previo:
            with contextlib.suppress(Exception):
                outlook_regen.reabrir(sesion.perfil_previo)
    return h
