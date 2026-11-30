r"""baja.py - saca del archivo de correo un mensaje que no debía entrar (p. ej. un mail personal), sin dejar copia.

Un mensaje guardado vive en varios lugares del store y hay que sacarlo de todos a la vez, con el lock tomado
(`nucleo/lock_store.py`) para no cruzarse con la ingesta viva:
  - `store\<area>\<bucket>\<xx>\<clave>.eml`
  - la fila de `_log\registro.sqlite` y de cada copia `_log\registro_*.sqlite` (los respaldos previos)
  - cada shard de `_indice\<area>` y `_vistas\<SAM>` que la tenga, vigente o versión vieja retenida

Los shards publicados no se modifican (vistas.py): en cada carpeta donde el VIGENTE tiene la clave se publica una
versión nueva sin ella (copia local, DELETE, FTS reconstruida, VACUUM) y se reescribe `current.json` al final;
después se borran las versiones no vigentes que la tengan. Los registros sí se editan en el lugar
(`secure_delete` + `VACUUM`: la fila no queda en páginas libres). Deja constancia en `_log\bajas.jsonl` (solo la
clave, la fecha y quién: nada del contenido) y cierra con el cuadre registro <-> índice.

Fuera de alcance (no es el store): la casilla de captura, el lote `.tar` y la bitácora del servicio -- la baja
lo lista como pendiente; `captura purgar` no vacía de la casilla lo que ya no está en el store.

Uso:
    python -m archivo baja --raiz <raíz del store> --clave <sha256> [--clave ...] --trabajo <carpeta LOCAL> [--aplicar]
"""
import argparse
import datetime
import json
import shutil
import sqlite3
import sys
from pathlib import Path

from . import textos, vistas
from .nucleo import lock_store, store_fs

HERE = Path(__file__).resolve().parent


def _ro(ruta):
    return sqlite3.connect(vistas.uri_solo_lectura(ruta), uri=True)


def _tiene(ruta, claves):
    con = _ro(ruta)
    try:
        q = f"SELECT clave FROM mensajes WHERE clave IN ({','.join('?' * len(claves))})"
        return sorted(r[0] for r in con.execute(q, sorted(claves)))
    finally:
        con.close()


def ubicar(raiz, claves):
    """Dónde está cada clave. Solo lectura."""
    raiz = Path(raiz)
    plan = {"eml": [], "registros": {}, "carpetas": {}}
    for reg in sorted((raiz / "_log").glob("registro*.sqlite")):
        con = _ro(reg)
        try:
            q = f"SELECT clave, archivo FROM mensajes WHERE clave IN ({','.join('?' * len(claves))})"
            filas = con.execute(q, sorted(claves)).fetchall()
        finally:
            con.close()
        if filas:
            plan["registros"][reg.name] = sorted(c for c, _ in filas)
        if reg.name == "registro.sqlite":
            for _c, archivo in filas:
                ruta = raiz.joinpath(*store_fs.partes_de(archivo))
                if ruta.is_file():
                    plan["eml"].append(ruta)
    for c in claves:                                   # por si el registro ya no la tiene y el archivo quedó
        for ruta in raiz.glob(f"store/*/*/{c[:2]}/{c}.eml"):
            if ruta not in plan["eml"]:
                plan["eml"].append(ruta)
    for base in ("_indice", "_vistas"):
        for carpeta in sorted(p for p in (raiz / base).iterdir() if p.is_dir()):
            cur = vistas._leer_current(carpeta) or {}
            vigentes = {n: a for a, n in (cur.get("shards") or {}).items()}
            for shard in sorted(carpeta.glob("*_*.sqlite")):
                hay = _tiene(shard, claves)
                if hay:
                    rel = store_fs.relativa(base, carpeta.name)
                    d = plan["carpetas"].setdefault(rel, {"carpeta": carpeta, "vigentes": {}, "viejos": []})
                    if shard.name in vigentes:
                        d["vigentes"][vigentes[shard.name]] = shard.name
                    else:
                        d["viejos"].append(shard.name)
    return plan


def _limpiar_registro(ruta, claves):
    con = sqlite3.connect(str(ruta))
    try:
        con.execute("PRAGMA secure_delete=ON")
        q = f"IN ({','.join('?' * len(claves))})"
        con.execute(f"DELETE FROM mensajes WHERE clave {q}", sorted(claves))
        con.execute(f"DELETE FROM reemplazos WHERE clave {q}", sorted(claves))
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()


def _shard_sin(base, local, claves):
    shutil.copyfile(base, local)
    con = sqlite3.connect(str(local))
    try:
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("PRAGMA secure_delete=ON")
        con.executemany("DELETE FROM mensajes WHERE clave = ?", [(c,) for c in sorted(claves)])
        con.execute("INSERT INTO texto(texto) VALUES('rebuild')")
        con.commit()
        con.execute("VACUUM")
    finally:
        con.close()


def aplicar(raiz, claves, plan, trabajo, lk):
    raiz, trabajo = Path(raiz), Path(trabajo)
    generado = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    hecho = {"publicados": [], "shards_borrados": [], "no_borrados": [], "registros": [], "eml": []}
    for rel, d in sorted(plan["carpetas"].items()):
        carpeta = d["carpeta"]
        borrar = list(d["viejos"])
        if d["vigentes"]:
            cur = vistas._leer_current(carpeta)
            version = vistas.version_siguiente(cur)
            shards = dict(cur["shards"])
            for anio, nombre in sorted(d["vigentes"].items()):
                local = trabajo / "nuevo" / rel.replace("\\", "_") / f"{anio}.sqlite"
                local.parent.mkdir(parents=True, exist_ok=True)
                _shard_sin(carpeta / nombre, local, claves)
                final = carpeta / f"{anio}_{version}.sqlite"
                if final.exists():
                    raise RuntimeError(f"{final} ya existe: nunca se pisa un .sqlite publicado")
                shutil.copyfile(local, final)
                if _tiene(final, claves):
                    raise RuntimeError(f"{final} todavía tiene la clave: no se publica")
                shards[anio] = final.name
                borrar.append(nombre)
                hecho["publicados"].append(store_fs.relativa(rel, final.name))
            nuevo = {"version": version, "generado": generado, "shards": dict(sorted(shards.items())),
                     "cobertura": cur.get("cobertura")}
            tmp = carpeta / "current.json.tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(nuevo, fh, ensure_ascii=False, indent=1)
            tmp.replace(carpeta / "current.json")
        lk.refrescar()
        for nombre in borrar:
            try:
                (carpeta / nombre).unlink()
                hecho["shards_borrados"].append(store_fs.relativa(rel, nombre))
            except OSError as e:                       # abierto por un lector: queda listado, se repite la baja
                hecho["no_borrados"].append(f"{store_fs.relativa(rel, nombre)}: {e}")
    for nombre in sorted(plan["registros"]):
        _limpiar_registro(raiz / "_log" / nombre, claves)
        hecho["registros"].append(nombre)
    for ruta in plan["eml"]:
        ruta.unlink()
        hecho["eml"].append(str(ruta))
    with open(raiz / "_log" / "bajas.jsonl", "a", encoding="utf-8", newline="\n") as fh:
        for c in sorted(claves):
            fh.write(json.dumps({"clave": c, "fecha": generado, "por": lk.dueno}, ensure_ascii=False) + "\n")
    shutil.rmtree(trabajo / "nuevo", ignore_errors=True)   # copias con contenido de correo: no quedan
    return hecho


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raiz", required=True, help=textos.t("baja.ayuda_raiz"))
    ap.add_argument("--clave", action="append", required=True, help="clave sha256 del mensaje (repetible)")
    ap.add_argument("--trabajo", required=True, help="carpeta LOCAL de trabajo")
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()
    claves = {c.strip().lower() for c in a.clave}
    if any(len(c) != 64 or any(ch not in "0123456789abcdef" for ch in c) for c in claves):
        sys.exit("baja.py: --clave es el sha256 completo (64 hex)")
    raiz = Path(a.raiz)
    store_fs.validar_raiz(raiz)                        # el share de verdad, no una carpeta local homónima

    plan = ubicar(raiz, claves)
    print(f"== ubicación de {len(claves)} clave(s)")
    for ruta in plan["eml"]:
        print(f"  eml        {ruta}")
    for nombre, cs in sorted(plan["registros"].items()):
        print(f"  registro   _log\\{nombre} ({len(cs)})")
    for rel, d in sorted(plan["carpetas"].items()):
        for anio, nombre in sorted(d["vigentes"].items()):
            print(f"  vigente    {rel}\\{nombre} -> versión nueva sin la clave")
        for nombre in d["viejos"]:
            print(f"  vieja      {rel}\\{nombre} -> se borra")
    if not (plan["eml"] or plan["registros"] or plan["carpetas"]):
        print("  (no está en el store)")
        return
    print(textos.t("baja.fuera_del_fileserver"))
    if not a.aplicar:
        print("ENSAYO: no se escribió nada. Repetir con --aplicar.")
        return

    trabajo = Path(a.trabajo)
    trabajo.mkdir(parents=True, exist_ok=True)
    with lock_store.tomar(raiz, proceso="baja.py") as lk:
        plan = ubicar(raiz, claves)                    # releído con el lock: lo de antes pudo cambiar
        hecho = aplicar(raiz, claves, plan, trabajo, lk)
        resto = ubicar(raiz, claves)
        cuadre = vistas.cuadre_indice(raiz)
    print(json.dumps(hecho, ensure_ascii=False, indent=1))
    quedan = [str(p) for p in resto["eml"]] + list(resto["registros"]) + \
        [f"{rel}: {sorted(d['vigentes'].values()) + d['viejos']}" for rel, d in resto["carpetas"].items()]
    print("== relectura:", "sin rastros en el store" if not quedan else f"QUEDAN {quedan}")
    print("== cuadre registro <-> índice:", "OK" if cuadre["ok"] else
          {k: (v if isinstance(v, int) else len(v)) for k, v in cuadre.items() if k != "ok"})
    if quedan or not cuadre["ok"]:
        sys.exit(1)



def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8): llama a `main()` sin usar lo
    que devuelve."""
    main()
