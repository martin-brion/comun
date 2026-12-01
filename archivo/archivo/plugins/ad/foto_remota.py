r"""foto_remota.py - foto de los .pst de OTRO equipo del parque por el transporte (CONTRATO §2.4), sin visita ni nada
instalado en él. Es también el proveedor `ad` del punto `archivo.fuente/1` (capacidades `relevar`, `foto`,
`subida_directa` y `limpiar`).

Primer paso de la carga histórica cuando la casilla vive en otro equipo: la foto local en el equipo de la persona es lo
ÚNICO que necesita su cliente de correo cerrado (minutos); después la foto se sube al share desde el equipo de soporte
con `pst-copiar copiar --foto` y el censo se saca sobre una copia. Corre `foto_pst_remoto` DENTRO del equipo, armado
desde su plantilla con la configuración (`outlook.pc.*`), por el transporte registrado.

    foto-remota relevar <PC> [--json <salida.json>]       # paso 0, solo lectura: .pst, perfiles, espacio, energía
    foto-remota ensayo  <PC> [--pst "<ruta>" ...]         # los gates de aplicar, sin escribir
    foto-remota aplicar <PC> [--pst "<ruta>" ...]         # la foto (rehúsa con el cliente abierto: no lo cierra)
    foto-remota limpiar <PC> --sello AAAAMMDD_HHMMSS [--aplicar]
                                                          # borra la foto del equipo: solo si CADA .pst ya está en un
                                                          # lote del share con el mismo SHA-256 y la misma foto
    foto-remota esperar | preparar | terminar | censo      # ver `--help` de cada uno

Invariantes que impone el código:
  - Cliente abierto en el equipo = no hay foto: lo cierra la persona (matarlo a distancia puede dañar el .pst).
  - Copia y SHA-256 en una pasada, origen intacto (tamaño y fecha) y relectura de la copia: lo verifica el script.
  - La foto queda en una carpeta con ACL propia (sistema, administradores y quien la sacó), fuera del perfil.
  - `limpiar` sin --aplicar es ensayo, y con --aplicar rehúsa si un .pst de la foto no está subido y releído.

Lo que depende de la instalación: la carpeta de la foto y las tareas (`outlook.pc.*`), la carpeta de lotes en el
servidor (`lotes.base`, `lotes.base_servidor`), el dominio de la cuenta de equipo (`permisos.dominio_netbios`) y el
transporte. El transporte puede traer dos métodos propios (opcionales): `validar_equipo(nombre) -> nombre` y
`forzar_destino(ip)` (la opción `--host`).
"""
import argparse
import base64
import datetime as dt
import json
import ntpath
import os
import re
import sys
import time
from pathlib import Path

from ... import config, puntos, textos, transporte
from ...errores import ArchivoError, ConfigError, ExtensionError, NoAplica
from . import permisos

AQUI = Path(__file__).resolve().parent
REPO = AQUI.parents[2]           # R1: el nombre existía; el componente no lo usa

#: Las plantillas de los scripts (se arman con la configuración antes de subirlos).
SCRIPT = AQUI / "ps1" / "foto_pst_remoto.ps1.plantilla"
SCRIPT_DC = AQUI / "ps1" / "lote-escritura-pc.ps1.plantilla"
DESTINO = config.valor("outlook.pc.carpeta_foto")
MANIFIESTO_FOTO = "manifest_foto.json"
MANIFIESTO_LOTE = "manifest_lote.json"
#: La carpeta de lotes vista desde esta PC (`lotes.base`) y desde el servidor (`lotes.base_servidor`). Sin configurar,
#: `None`.
BASE_LOTES = config.valor("lotes.base", None)
BASE_DC = config.valor("lotes.base_servidor", None)

#: Lo que `outlook.pc.espera` trae por defecto (CONTRATO §3.2).
ESPERA_DEFECTO = {"desde": "18:00", "hasta": "23:30", "cada_s": 120, "chequeos": 2, "pausa_s": 300, "max_h": 16}

capacidades = frozenset({"relevar", "foto", "subida_directa", "limpiar"})

#: Los textos genéricos de las claves que todavía no están en `archivo.textos` (pedido P7-a-T2).
_GENERICOS = {
    "foto_remota.preparar_ensayo": "ENSAYO: nada escrito. Repetir con --aplicar (con el OK de quien aprueba).",
}


def _texto(clave, **valores):
    """El texto de la instalación o el genérico (`archivo.textos`); si la clave todavía no está allí, el de `_GENERICOS`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        if clave not in _GENERICOS:
            raise
        return _GENERICOS[clave].format(**valores)


def _base_lotes():
    if not BASE_LOTES:
        raise ConfigError("Falta la clave de configuración lotes.base")
    return BASE_LOTES


def _base_dc():
    if not BASE_DC:
        raise ConfigError("Falta la clave de configuración lotes.base_servidor")
    return BASE_DC


def unc(pc, ruta_local):
    """C:\\x\\y en la PC -> \\\\PC\\C$\\x\\y (share administrativo: lo abre el soporte, admin local por directiva)."""
    unidad, resto = ntpath.splitdrive(ruta_local)  # ruta de Windows de la PC, venga de donde corra el soporte
    return f"\\\\{pc}\\{unidad[0].upper()}$" + resto


class FallaRemota(Exception):
    pass


# El proceso que bloquea la foto. Solo el ENSAYO GENERAL con un .pst falso (que ningun cliente abre) lo cambia, con
# --proceso: con un .pst real, el cliente abierto siempre corta.
PROCESO = config.valor("outlook.proceso")


def _remoto(pc, modo, pst=(), sello="", plan=""):
    with permisos.script_armado("foto_pst_remoto") as ruta:
        out, err = transporte.vigente().equipo(pc, ruta, modo, "|".join(pst), DESTINO, sello, PROCESO, plan)
    if err is not None:
        raise FallaRemota(err)
    return json.loads(out[out.index("{"):])


def _dc(params):
    """`lote-escritura-pc` en el servidor de archivos (el permiso temporal de la cuenta de equipo): el perfil
    `escritura_equipo` de `permisos.temporal_lote`. `params` son los del script (`Carpeta`, `Pc`, `Modo`, `Esperado`,
    `Aplicar`); devuelve el JSON del script. Si el script o el transporte fallan, sale con su mensaje."""
    proveedor = puntos.exigir("permisos", puntos.proveedor("permisos"), "temporal_lote")
    try:
        return proveedor.temporal_lote("escritura_equipo", params["Carpeta"], params["Modo"], params.get("Esperado"),
                                       bool(params.get("Aplicar")), params["Pc"])
    except ArchivoError as exc:
        if isinstance(exc, (NoAplica, ConfigError, ExtensionError)) or getattr(exc, "codigo", None) is None:
            raise
        sys.exit(getattr(exc, "error", "") or str(exc))


def nombre_lote(fecha, archivo, de):
    """'AAAAMMDD correo <casilla> de <quien>' (`lotes.nombre`): la casilla es el nombre del .pst (uno por cuenta POP)."""
    casilla = re.sub(r"\.pst$", "", archivo, flags=re.I)
    if (not re.fullmatch(r"\d{8}", fecha) or not re.fullmatch(config.valor("aprobacion.formato_iniciales"), de)
            or not re.fullmatch(r"[^\\/:*?\"<>|]+", casilla)):
        sys.exit(f"lote invalido: fecha {fecha!r}, archivo {archivo!r}, de {de!r}")
    return config.valor("lotes.nombre").format(fecha=fecha, casilla=casilla, iniciales=de)


def _gb(b):
    return f"{(b or 0) / 1e9:.2f} GB"


def cmd_relevar(a):
    d = _remoto(a.pc, "relevar")
    if a.json:
        Path(a.json).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    eq, ol = d.get("equipo") or {}, d.get("outlook") or {}
    print(f"{d['pc']}: dominio {eq.get('dominio')} | sesion {eq.get('usuario_interactivo')} | uptime {eq.get('uptime_h')} h")
    print(f"  Outlook {ol.get('version')} | abierto: {json.dumps(ol.get('abierto'), ensure_ascii=False)}")
    pst = d.get("pst")
    if isinstance(pst, dict):
        print(f"  .pst: ERROR {pst.get('error')}")
    for p in pst if isinstance(pst, list) else []:
        print(f"  .pst {p['gb']:>7} GB  {p['ruta']}  (escrito {p['escrito_utc']})")
    print(f"  total .pst: {d.get('pst_total_gb')} GB | discos: {json.dumps(d.get('discos'), ensure_ascii=False)}")
    for u in d.get("perfiles_outlook") if isinstance(d.get("perfiles_outlook"), list) else []:
        print(f"  perfil de {u['usuario']} | idioma {u.get('idioma_office')}")
        for p in u.get("perfiles") or []:
            for c in p.get("cuentas") or []:
                print(f"    cuenta {c.get('correo') or c.get('cuenta')} -> {c.get('entrega_pst')}")
            for s in p.get("stores") or []:
                print(f"    store  {s.get('nombre')!r} -> {s.get('pst')}")
    print(f"  energia: {json.dumps(d.get('energia'), ensure_ascii=False)}")
    print(f"  red: {json.dumps(d.get('red'), ensure_ascii=False)}")
    if d.get("errores_busqueda"):
        print(f"  (carpetas que no se pudieron listar: {len(d['errores_busqueda'])}, en el --json; un .pst ahi "
              "lo muestran igual los perfiles de Outlook)")
    return 0


def _gates(d):
    g = d.get("gates") or {}
    print(f"{d['pc']}: foto {g.get('destino')} | {_gb(g.get('total_bytes'))} de .pst | libre {_gb(g.get('libre_bytes'))}")
    for p in g.get("pst") or []:
        print(f"  {_gb(p['bytes']):>10}  {p['origen']}")
    for p in g.get("problemas") or []:
        print(f"  !! {p}")
    return g


def cmd_ensayo(a):
    d = _remoto(a.pc, "ensayo", a.pst or ())
    g = _gates(d)
    print(d.get("resultado"))
    return 1 if g.get("problemas") else 0


def cmd_aplicar(a, sello=""):
    d = _remoto(a.pc, "aplicar", a.pst or (), sello)
    g = _gates(d)
    if g.get("problemas"):
        print(d.get("resultado"))
        return 1
    m = d["manifiesto"]
    for p in m.get("pst") or []:
        print(f"  OK {p['archivo']}  sha256 {p['sha256'][:16]}…  {p['duracion_s']} s")
    print(f"{d.get('resultado')}\n  corte {m['corte_utc']} | 📁 {unc(a.pc, m['carpeta'])}")
    if a.json:
        Path(a.json).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if m.get("completo") else 1


def _log(msg):
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


def _hora(texto):
    h, m = (int(x) for x in texto.split(":"))
    return dt.datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)


def _mantener_despierta(si):
    """Esta PC (la de soporte) no se duerme mientras espera: ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    (con Modern Standby, que se apague la pantalla puede dormirla)."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000003 if si else 0x80000000)
    except Exception:
        pass


def listo_para_foto(d, consecutivos, requeridos, subida=False):
    """Decision de `esperar` sobre un ensayo: ('foto' | 'esperar' | 'cortar', consecutivos). Solo Outlook abierto
    es motivo de espera; cualquier otro problema (espacio, foto ya existente, .pst faltante) corta. Con `subida`
    (directo al share) el espacio local no aplica: la foto local no existe y el destino lo valida `_plan_listo`."""
    g = d.get("gates") or {}
    otros = [p for p in g.get("problemas") or [] if not p.startswith("Outlook abierto")
             and not (subida and p.startswith("espacio en "))]
    if otros:
        return "cortar", 0
    if g.get("outlook_abierto"):
        return "esperar", 0
    consecutivos += 1
    return ("foto" if consecutivos >= requeridos else "esperar"), consecutivos


def cmd_esperar(a):
    """Vigila la PC desde --desde hasta --hasta y saca la foto en cuanto Outlook lleva cerrado --consecutivos
    chequeos seguidos (cerrar y reabrir Outlook no la dispara). Una PC que no contesta es espera, no error."""
    desde, hasta = _hora(a.desde), _hora(a.hasta)
    if hasta <= desde:
        hasta += dt.timedelta(days=1)
    if a.subida:
        plan = _plan(a.subida)
        a.pst = [i["origen"] for i in plan["items"]]
        _log(f"vigilo {a.pc} de {a.desde} a {a.hasta}, cada {a.cada} s; subida directa de {len(a.pst)} .pst a:\n  "
             + "\n  ".join(i["destino"] for i in plan["items"]))
    if not a.pst:
        # la lista se fija al arrancar (un ensayo sin --pst barre los discos de la PC: no se repite cada chequeo)
        g = _remoto(a.pc, "ensayo").get("gates") or {}
        a.pst = [p["origen"] for p in g.get("pst") or []]
        if not a.pst:
            sys.exit(f"{a.pc}: no se encontraron .pst")
        _log(f"vigilo {a.pc} de {a.desde} a {a.hasta}, cada {a.cada} s; foto de {len(a.pst)} .pst "
             f"({_gb(g.get('total_bytes'))}):\n  " + "\n  ".join(a.pst))
    _mantener_despierta(True)
    try:
        consecutivos = 0
        while True:
            ahora = dt.datetime.now()
            if ahora >= hasta:
                _log(f"son las {a.hasta} y no hubo foto: Outlook siguio abierto o la PC no contesto")
                return 2
            if ahora < desde:
                time.sleep(min(a.cada, (desde - ahora).total_seconds()))
                continue
            try:
                d = _remoto(a.pc, "ensayo", a.pst or ())
            except FallaRemota as e:
                consecutivos = 0
                _log(f"{a.pc} no contesta: {str(e).strip().splitlines()[-1][:200]}")
                time.sleep(a.cada)
                continue
            accion, consecutivos = listo_para_foto(d, consecutivos, a.consecutivos, bool(a.subida))
            g = d.get("gates") or {}
            if accion == "cortar":
                _gates(d)
                _log("problema que no se resuelve esperando: no se saca la foto")
                return 1
            if accion == "foto":
                _log(f"Outlook cerrado {consecutivos} chequeos seguidos: "
                     + ("subo directo al share" if a.subida else "saco la foto") + f" ({_gb(g.get('total_bytes'))})")
                return _subir(a) if a.subida else cmd_aplicar(a)
            _log("Outlook abierto: espero" if g.get("outlook_abierto")
                 else f"Outlook cerrado ({consecutivos}/{a.consecutivos})")
            time.sleep(a.cada)
    finally:
        _mantener_despierta(False)


# ------------------------------------------------------------------------------------------
# Subida DIRECTA al share: carpetas de lote + ACE temporal de <PC>$, tarea SYSTEM, cierre
# ------------------------------------------------------------------------------------------
def _previa(trabajo, lote):
    return Path(trabajo) / f"dacl_previa_{lote}.json"


def cmd_preparar(a):
    """Crea UNA carpeta de lote nueva por .pst bajo la base del share y le da a <PC>$ Modify temporal (servidor), y
    deja plan_subida.json en --trabajo. Ensayo por defecto."""
    if not os.path.isdir(a.base):
        sys.exit(f"la base no existe en el share: {a.base} -- no se crea: buscar la casa real")
    trabajo = Path(a.trabajo)
    if not trabajo.is_dir():
        sys.exit(f"--trabajo no existe: {trabajo}")
    plan_f = trabajo / "plan_subida.json"
    if plan_f.exists():
        sys.exit(f"ya hay un plan en {plan_f}: una subida preparada sin terminar")
    g = _remoto(a.pc, "ensayo", a.pst or ()).get("gates") or {}
    items = []
    for p in g.get("pst") or []:
        lote = nombre_lote(a.fecha, p["archivo"], a.de)
        items.append({"origen": p["origen"], "archivo": p["archivo"], "bytes": p["bytes"], "lote": lote,
                      "destino": os.path.join(a.base, lote)})
    if not items:
        sys.exit(f"{a.pc}: no hay .pst")
    problemas = [f"ya existe {i['destino']}" for i in items if os.path.exists(i["destino"])]
    for i in items:
        print(f"  {_gb(i['bytes']):>10}  {i['origen']}\n              -> {i['destino']}")
    print(f"  ACE temporal: {config.valor('permisos.dominio_netbios')}\\{a.pc}$ Modify (heredable) en cada carpeta, "
          f"con respaldo de la DACL en {config.valor('permisos.carpeta_respaldos')}")
    for p in problemas:
        print(f"  !! {p}")
    if not a.aplicar:
        print("ENSAYO con problemas." if problemas else _texto("foto_remota.preparar_ensayo"))
        return 1 if problemas else 0
    if problemas:
        sys.exit("no se aplica con problemas pendientes")
    for i in items:
        os.mkdir(i["destino"])                      # solo la carpeta del lote: la base ya existia
        carpeta = _base_dc() + "\\" + i["lote"]
        e = _dc({"Carpeta": carpeta, "Pc": a.pc, "Modo": "Estado"})
        _previa(trabajo, i["lote"]).write_text(json.dumps({"lote": i["lote"], "carpeta": carpeta, "sid": e["Sid"],
                                                           "sddl": e["Sddl"]}, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
        r = _dc({"Carpeta": carpeta, "Pc": a.pc, "Modo": "Agregar", "Esperado": e["Sddl"], "Aplicar": True})
        if r.get("Problemas"):
            sys.exit(f"{i['lote']}: {r['Problemas']} (respaldo {r.get('Respaldo')}; restaurar: {r.get('Restaurar')})")
        print(f"  OK {i['lote']}: ACE {r['Explicitas']} (respaldo {r['Respaldo']})")
    plan_f.write_text(json.dumps({"pc": a.pc, "de": a.de, "fecha": a.fecha, "items": items}, ensure_ascii=False,
                                 indent=1), encoding="utf-8")
    print(f"plan: {plan_f}")
    return 0


def _plan(ruta):
    with open(ruta, encoding="utf-8") as fh:
        return json.load(fh)


def _plan_listo(plan):
    """Antes de programar: cada carpeta existe, esta vacia y tiene la ACE de la PC (si no, la tarea fallaria)."""
    problemas = []
    for i in plan["items"]:
        if not os.path.isdir(i["destino"]):
            problemas.append(f"no existe {i['destino']}")
        elif os.listdir(i["destino"]):
            problemas.append(f"no esta vacia {i['destino']}")
        else:
            e = _dc({"Carpeta": _base_dc() + "\\" + i["lote"], "Pc": plan["pc"], "Modo": "Estado"})
            if not e.get("Explicitas"):
                problemas.append(f"sin ACE de {plan['pc']}$: {i['lote']}")
    return problemas


def manifiesto_lote(item, entrada, res):
    """manifest_lote.json de un .pst subido directo (mismas claves que `pst-copiar copiar` + las de la foto)."""
    return {
        "lote": item["lote"], "origen": entrada["origen"], "archivo": entrada["archivo"], "bytes": entrada["bytes"],
        "sha256": entrada["sha256"], "copiado": res["corte_utc"], "duracion_s": entrada.get("copia_s"),
        "via_local": False, "transitoria": True, "gates_borrado": {"conciliacion": None, "regeneracion": None},
        "pc": res["pc"], "corte_utc": res["corte_utc"],
        "subida": {"modo": "directa: tarea SYSTEM con la cuenta de equipo", "sello": res["sello"],
                   "releido_sha256": entrada.get("releido_sha256"), "relectura_s": entrada.get("relectura_s")},
    }


def terminar(pc, plan_f, sello, aplicar=True):
    """Cierre de la subida: resultado -> manifest_lote.json de cada .pst releido OK -> se quitan las ACE (DACL igual a
    la previa, archivos a nombre de Administradores) -> se retira la tarea y sus metadatos de la PC."""
    from ... import pst_copiar
    plan = _plan(plan_f)
    d = _remoto(pc, "estado", sello=sello)
    res = d.get("resultado")
    tarea = (d.get("tarea") or {}).get("estado")
    if not res:
        sys.exit(f"{pc}: la subida {sello} no tiene resultado todavia (tarea: {tarea}; estado: {d.get('estado')})")
    trabajo = Path(plan_f).parent
    (trabajo / f"resultado_subida_{sello}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    por_archivo = {e["archivo"].lower(): e for e in res.get("pst") or []}
    ok, mal = [], []
    for i in plan["items"]:
        e = por_archivo.get(i["archivo"].lower())
        dest = os.path.join(i["destino"], i["archivo"])
        if e and e.get("ok") and os.path.isfile(dest) and os.path.getsize(dest) == e["bytes"]:
            ok.append((i, e))
        else:
            mal.append(i["lote"])
    print(f"{pc}: subida {sello} {'completa' if res.get('completo') else 'INCOMPLETA'} (corte {res['corte_utc']}"
          f"{'; ' + res['error'] if res.get('error') else ''})")
    if not aplicar:
        print(f"  ENSAYO: escribiria {len(ok)} manifiestos, quitaria {len(plan['items'])} ACE y retiraria la tarea")
        return 0 if not mal else 1
    problemas = []    # no cortan: la tarea se retira igual y se informa todo al final
    for i in plan["items"]:
        previa = _previa(trabajo, i["lote"])
        p = json.loads(previa.read_text(encoding="utf-8"))
        q = _dc({"Carpeta": p["carpeta"], "Pc": pc, "Modo": "Quitar", "Esperado": p["sddl"], "Aplicar": True})
        if not q.get("Igual") or q.get("DeLaCuenta"):
            problemas.append(f"{i['lote']}: la DACL no volvio a la previa o quedan archivos de {pc}$: {q}")
            mal.append(i["lote"])
        else:
            previa.replace(previa.with_name(previa.stem + ".restaurada.json"))
    for i, e in ok:
        if i["lote"] in mal:
            continue
        m = manifiesto_lote(i, e, res)
        m["dueno_en_destino"] = pst_copiar._dueno(os.path.join(i["destino"], i["archivo"]))
        with open(os.path.join(i["destino"], MANIFIESTO_LOTE), "w", encoding="utf-8") as fh:
            json.dump(m, fh, ensure_ascii=False, indent=1)
        print(f"  OK {i['lote']}: sha256 {e['sha256'][:16]}… releido · {_gb(e['bytes'])} · 📁 {i['destino']}")
    for lote in dict.fromkeys(mal):
        print(f"  !! {lote}: sin manifiesto (sin subir, sin relectura igual o con la DACL por revisar)")
    for p in problemas:
        print(f"  !! {p}")
    r = _remoto(pc, "retirar", sello=sello)
    print(f"  tarea retirada: {not r.get('tarea_existe')} · metadatos borrados: {not r.get('carpeta_existe')} · "
          f"pantalla AC {r.get('pantalla_ac')} s")
    if not problemas:
        Path(plan_f).replace(Path(plan_f).with_name(f"plan_subida_{sello}.terminado.json"))
    return 0 if not mal else 1


def cmd_terminar(a):
    if not re.fullmatch(r"\d{8}_\d{6}", a.sello):
        sys.exit(f"--sello invalido {a.sello!r}")
    return terminar(a.pc, a.subida, a.sello, a.aplicar)


def _subir(a):
    """`esperar --subida`: con Outlook cerrado, programa la tarea SYSTEM y la sigue hasta el resultado; despues cierra."""
    plan = _plan(a.subida)
    if plan["pc"] != a.pc:
        sys.exit(f"el plan es de {plan['pc']}, no de {a.pc}")
    problemas = _plan_listo(plan)
    if problemas:
        sys.exit("la subida no esta preparada: " + "; ".join(problemas))
    sello = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    cuerpo = [{"origen": i["origen"], "destino": i["destino"]} for i in plan["items"]]
    _remoto(a.pc, "programar", sello=sello,
            plan=base64.b64encode(json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")).decode())
    _log(f"subida programada: tarea {config.valor('outlook.pc.tarea_prefijo')}{sello} (SYSTEM) en {a.pc}")
    limite = dt.datetime.now() + dt.timedelta(hours=a.horas_subida)
    ultimo = None
    while dt.datetime.now() < limite:
        time.sleep(a.cada_subida)
        try:
            d = _remoto(a.pc, "estado", sello=sello)
        except FallaRemota as e:
            _log(f"{a.pc} no contesta: {str(e).strip().splitlines()[-1][:200]}")
            continue
        est, tarea = d.get("estado") or {}, (d.get("tarea") or {})
        linea = (f"{est.get('fase')} {est.get('item') or ''} {_gb(est.get('hechos_bytes'))} de "
                 f"{_gb(est.get('total_bytes'))} · tarea {tarea.get('estado')} {tarea.get('codigo')}")
        if linea != ultimo:
            _log(linea)
            ultimo = linea
        if d.get("resultado"):
            return terminar(a.pc, a.subida, sello)
        if tarea.get("estado") not in ("Running", "Queued") and est.get("fase") != "terminado":
            _log("la tarea no esta corriendo y no hay resultado: se corta (ver 'terminar' o 'estado')")
            return 1
    _log(f"pasaron {a.horas_subida} h sin resultado: queda corriendo; cerrar con `terminar --sello {sello}`")
    return 1


def cmd_censo(a):
    """Censo de carpetas de los .pst del cliente ABIERTO de la persona (en su sesion, solo metadatos): lo toma el
    primer proveedor de `fuente` con la capacidad `censo_remoto`."""
    proveedor = puntos.primero_con("fuente", "censo_remoto")
    if proveedor is None:
        raise NoAplica("archivo.fuente", "censo_remoto", puntos.nombre_configurado("fuente"))
    try:
        d = proveedor.censo_remoto(a.pc, segundos=a.segundos)
    except RuntimeError as e:
        raise FallaRemota(str(e)) from None
    if d.get("error"):
        sys.exit(f"{a.pc}: el censo fallo en la sesion de la persona: {d['error']}")
    Path(a.json).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for s in d.get("stores") or []:
        print(f"{s['nombre']}: {s['items']} items en {len(s['carpetas'])} carpetas · archivo {_gb(s['bytes_archivo'])} "
              f"· entrega {s.get('cuentas_que_entregan')} · {s['segundos']} s")
    print(f"censo completo en {a.json}")
    return 0


def subidos(man, base):
    """Para cada .pst de la foto, el lote del share que lo tiene: mismo sello, mismo SHA-256 y el archivo con su
    tamano. Devuelve (encontrados {archivo: carpeta}, faltantes [archivo])."""
    lotes = []
    for n in os.listdir(base):
        f = os.path.join(base, n, MANIFIESTO_LOTE)
        if os.path.isfile(f):
            try:
                with open(f, encoding="utf-8") as fh:
                    lotes.append((os.path.join(base, n), json.load(fh)))
            except (OSError, ValueError):
                continue
    encontrados, faltantes = {}, []
    for p in man.get("pst") or []:
        ok = [c for c, m in lotes
              if (m.get("foto") or {}).get("sello") == man.get("sello") and m.get("sha256") == p["sha256"]
              and os.path.isfile(os.path.join(c, m["archivo"])) and os.path.getsize(os.path.join(c, m["archivo"])) == p["bytes"]]
        if ok:
            encontrados[p["archivo"]] = ok[0]
        else:
            faltantes.append(p["archivo"])
    return encontrados, faltantes


def cmd_limpiar(a):
    if not re.fullmatch(r"\d{8}_\d{6}", a.sello):
        sys.exit(f"--sello invalido {a.sello!r} (AAAAMMDD_HHMMSS, el de la foto)")
    carpeta = unc(a.pc, os.path.join(DESTINO, a.sello))
    with open(os.path.join(carpeta, MANIFIESTO_FOTO), encoding="utf-8-sig") as fh:
        man = json.load(fh)
    encontrados, faltantes = subidos(man, a.base)
    for arch, lote in encontrados.items():
        print(f"  subido  {arch} -> {lote}")
    for arch in faltantes:
        print(f"  !! sin subir (o con otra huella): {arch}")
    if not man.get("pst"):
        print("  (la foto no tiene .pst terminados)")
    if not a.aplicar:
        print("ENSAYO con faltantes: no se borra la foto." if faltantes else
              f"ENSAYO: se borraria {carpeta}. Repetir con --aplicar.")
        return 1 if faltantes else 0
    if faltantes:
        sys.exit("no se borra la foto: hay .pst sin subir al share")
    d = _remoto(a.pc, "limpiar", (), a.sello)
    if d.get("existe"):
        sys.exit(f"la foto sigue existiendo despues de borrarla: {d.get('borrado')}")
    print(f"OK foto borrada (releido: no existe) {carpeta}")
    return 0


def _validar_equipo(pc):
    """El nombre del equipo, validado y normalizado. Si el transporte registrado trae `validar_equipo`, lo hace él;
    si no, el componente (nombre NetBIOS: letras, números, guiones y guion bajo, hasta 15, en mayúsculas)."""
    validar = getattr(transporte.vigente(), "validar_equipo", None)
    if callable(validar):
        return validar(pc)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,15}", pc):
        sys.exit(f"nombre de PC invalido: '{pc}' (NetBIOS: letras, numeros, guiones y guion bajo, hasta 15)")
    return pc.upper()


def _forzar_destino(ip):
    """`--host <ip>`: el transporte conecta por esa IP en lugar del nombre (si sabe)."""
    forzar = getattr(transporte.vigente(), "forzar_destino", None)
    if not callable(forzar):
        sys.exit("--host: el transporte registrado no sabe conectar por una IP")
    forzar(ip)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    espera = dict(ESPERA_DEFECTO, **(config.valor("outlook.pc.espera") or {}))
    ap = argparse.ArgumentParser(description="Foto de los .pst de otra PC por WinRM (backfill del archivo de correo).")
    ap.add_argument("--host", help="IP a la que conectar si el nombre no llega (NTLM, identidad verificada)")
    ap.add_argument("--proceso", default=config.valor("outlook.proceso"),
                    help=argparse.SUPPRESS)  # SOLO ensayo general con .pst falso
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("relevar", help="paso 0, solo lectura")
    p.add_argument("pc")
    p.add_argument("--json", help="guarda el relevamiento completo")
    for nombre, ayuda in (("ensayo", "gates de la foto, sin escribir"), ("aplicar", "saca la foto"),
                          ("esperar", "vigila y saca la foto cuando la persona cierra Outlook")):
        p = sub.add_parser(nombre, help=ayuda)
        p.add_argument("pc")
        p.add_argument("--pst", action="append", help="ruta del .pst en la PC (repetible; default: todos)")
        p.add_argument("--json", help="guarda el manifiesto de la foto (aplicar, esperar)")
        if nombre == "esperar":
            p.add_argument("--desde", default=espera["desde"],
                           help=f"HH:MM en que empieza a vigilar (default {espera['desde']})")
            p.add_argument("--hasta", default=espera["hasta"],
                           help=f"HH:MM en que se rinde (default {espera['hasta']})")
            p.add_argument("--cada", type=int, default=espera["cada_s"],
                           help=f"segundos entre chequeos (default {espera['cada_s']})")
            p.add_argument("--consecutivos", type=int, default=espera["chequeos"],
                           help=f"chequeos seguidos con Outlook cerrado antes de la foto (default {espera['chequeos']})")
            p.add_argument("--subida", help="plan_subida.json de `preparar`: sube directo al share en vez de la foto local")
            p.add_argument("--cada-subida", type=int, default=espera["pausa_s"],
                           help=f"segundos entre chequeos de la subida (default {espera['pausa_s']})")
            p.add_argument("--horas-subida", type=float, default=espera["max_h"],
                           help=f"cuanto se sigue la subida (default {espera['max_h']:g} h)")
    p = sub.add_parser("preparar", help="carpetas de lote + ACE temporal de <PC>$ para la subida directa")
    p.add_argument("pc")
    p.add_argument("--de", required=True, help="iniciales de la persona duena de los .pst (nombre del lote)")
    p.add_argument("--fecha", default=dt.date.today().strftime("%Y%m%d"), help="AAAAMMDD del lote (default hoy)")
    p.add_argument("--trabajo", required=True, help="carpeta local de trabajo (plan, DACL previas, resultado)")
    p.add_argument("--pst", action="append", help="ruta del .pst en la PC (repetible; default: todos)")
    p.add_argument("--base", default=BASE_LOTES)
    p.add_argument("--aplicar", action="store_true")
    p = sub.add_parser("censo", help="carpetas y conteos de los .pst del Outlook abierto de la persona (solo lectura)")
    p.add_argument("pc")
    p.add_argument("--json", required=True, help="donde guardar el censo completo")
    p.add_argument("--segundos", type=int, default=900, help="tope de espera (default 900)")
    p = sub.add_parser("terminar", help="cierre de una subida directa: manifiestos, ACE quitadas, tarea retirada")
    p.add_argument("pc")
    p.add_argument("--subida", required=True, help="plan_subida.json")
    p.add_argument("--sello", required=True)
    p.add_argument("--aplicar", action="store_true")
    p = sub.add_parser("limpiar", help="borra la foto de la PC una vez subida (ensayo sin --aplicar)")
    p.add_argument("pc")
    p.add_argument("--sello", required=True)
    p.add_argument("--base", default=BASE_LOTES, help=f"carpeta de los lotes en el share (default {BASE_LOTES})")
    p.add_argument("--aplicar", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd in ("preparar", "limpiar") and a.base is None:
        _base_lotes()
        a.base = BASE_LOTES
    a.pc = _validar_equipo(a.pc)
    global PROCESO
    PROCESO = a.proceso
    if a.host:
        _forzar_destino(a.host)
    try:
        return {"relevar": cmd_relevar, "ensayo": cmd_ensayo, "aplicar": cmd_aplicar, "esperar": cmd_esperar,
                "limpiar": cmd_limpiar, "preparar": cmd_preparar, "terminar": cmd_terminar, "censo": cmd_censo}[a.cmd](a)
    except FallaRemota as e:
        sys.exit(f"{a.pc}: fallo remoto:\n{e}")


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__"` del módulo en uso: `sys.exit(main())`."""
    sys.exit(main())


# ------------------------------------------------------------------------------------------
# El proveedor `ad` de `archivo.fuente/1` (CONTRATO §2.3): la foto de los archivos de datos de otro equipo
# ------------------------------------------------------------------------------------------
def relevar(equipo):
    """El relevamiento de solo lectura del equipo: archivos de datos, perfiles, cliente abierto, discos, energía, red."""
    return _remoto(equipo, "relevar")


def foto(equipo, archivos=(), sello=None, aplicar=False):
    """La foto de los archivos de datos de `equipo` (todos si `archivos` está vacío), con su SHA-256 y el manifiesto.
    Ensayo por defecto (el dict trae `gates` y `resultado`); con `aplicar`, la saca y suma `manifiesto`. Con el cliente
    abierto no hay foto: los `gates.problemas` lo dicen."""
    return _remoto(equipo, "aplicar" if aplicar else "ensayo", tuple(archivos or ()), sello or "")


def subida_directa(equipo, plan, aplicar=False):
    """La subida directa de `plan` (la ruta de un `plan_subida.json` de `preparar`). Sin `aplicar`, revisa que cada
    carpeta de lote exista, esté vacía y tenga la ACE temporal del equipo: `{"problemas": [...]}`. Con `aplicar`, y sin
    problemas, programa la tarea en el equipo, la sigue hasta el resultado y cierra (`terminar`): `{"ok", "codigo",
    "problemas"}`. Usa `permisos.temporal_lote("escritura_equipo")`."""
    datos = _plan(plan)
    problemas = _plan_listo(datos)
    if not aplicar or problemas:
        return {"ok": False, "codigo": None, "problemas": problemas}
    espera = dict(ESPERA_DEFECTO, **(config.valor("outlook.pc.espera") or {}))
    ns = argparse.Namespace(pc=equipo, subida=str(plan), cada_subida=espera["pausa_s"], horas_subida=espera["max_h"])
    codigo = _subir(ns)
    return {"ok": codigo == 0, "codigo": codigo, "problemas": []}


def limpiar(equipo, aplicar=False, sello=None, base=None):
    """Borra la foto `sello` del equipo, solo si cada `.pst` ya está en un lote del share (`base`, por defecto
    `lotes.base`) con el mismo SHA-256 y la misma foto. Ensayo por defecto. Devuelve `{"ok", "codigo"}`; un rechazo es
    `{"ok": False, "motivo": ...}`."""
    if not sello:
        raise ValueError("limpiar: falta el sello de la foto")
    if base is None:
        _base_lotes()
        base = BASE_LOTES
    ns = argparse.Namespace(pc=equipo, sello=sello, base=base, aplicar=aplicar)
    try:
        codigo = cmd_limpiar(ns)
    except SystemExit as exc:
        return {"ok": False, "codigo": 1, "motivo": str(exc.code)}
    return {"ok": codigo == 0, "codigo": codigo}
