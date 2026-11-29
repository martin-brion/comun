"""juguete.py - una herramienta vieja inventada para probar el comparador (tests/test_comparar.py).

Busca su workspace al importarse, como las herramientas de verdad: sube por las carpetas hasta encontrar
`infra/dc01`. Cada subverbo toca un doble distinto o escribe algo en el mundo.
"""
import argparse
import datetime
import getpass
import hashlib
import io
import json
import os
import platform
import secrets
import signal
import smtplib
import socket
import sqlite3
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback
import uuid
from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _raiz_workspace():
    for p in HERE.parents:
        if (p / "infra" / "dc01").is_dir():
            return p
    sys.exit("juguete.py: no encuentro el workspace (falta infra/dc01)")


RAIZ = _raiz_workspace()
sys.path.insert(0, str(RAIZ / "infra" / "dc01"))
import dc01  # noqa: E402

AREAS = ("colectivo", "reservado")


def cmd_escribir(a):
    salida = Path(a.salida)
    salida.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".tmp") as fh:
        temporal = Path(fh.name).name
    datos = {"generado": datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "local": datetime.datetime.now().isoformat(), "hoy": datetime.date.today().isoformat(),
             "uuid": str(uuid.uuid4()), "token": secrets.token_hex(4), "pid": os.getpid(),
             "usuario": getpass.getuser(), "equipo": platform.node(), "temporal": temporal}
    (salida / "datos.json").write_text(json.dumps(datos, indent=1, sort_keys=True), encoding="utf-8")
    (salida / "texto.txt").write_text("linea de texto del juguete\n", encoding="utf-8")
    con = sqlite3.connect(salida / "registro.sqlite")
    con.execute("CREATE TABLE filas (nombre TEXT, valor INTEGER)")
    con.execute("INSERT INTO filas VALUES ('a', 1)")
    con.execute("INSERT INTO filas VALUES ('b', 2)")
    con.commit()
    con.close()
    with tarfile.open(salida / "lote.tar", "w") as tf:
        contenido = b"miembro del lote\n"
        info = tarfile.TarInfo("eml/1.eml")
        info.size, info.mtime = len(contenido), int(time.time())
        tf.addfile(info, io.BytesIO(contenido))
    print(f"escrito a las {time.strftime('%H:%M:%S')}: {len(datos)} datos")
    return 0


def cmd_antivirus(a):
    datos = Path(a.archivo).read_bytes()
    try:
        with socket.create_connection(("127.0.0.1", 3310), timeout=10) as s:
            s.sendall(b"zINSTREAM\0" + struct.pack("!I", len(datos)) + datos + struct.pack("!I", 0))
            resp = b""
            while not resp.endswith(b"\0"):
                parte = s.recv(4096)
                if not parte:
                    break
                resp += parte
    except OSError as e:
        print(f"antivirus caído ({type(e).__name__})", file=sys.stderr)
        return 2
    texto = resp.rstrip(b"\0").decode()
    print(texto)
    return 1 if texto.endswith("FOUND") else 0


def _correr(argv):
    p = subprocess.run(argv, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def cmd_smb(a):
    rc, out, _err = _correr(["rpcclient", "-A", "auth.txt", "servidor.test", "-c", f"lookupnames {a.grupo}"])
    if rc != 0:
        print(f"no existe el grupo {a.grupo}", file=sys.stderr)
        return 1
    sid = out.split()[1]
    rc, out, _err = _correr(["smbcacls", "//servidor.test/datos", a.ruta, "-A", "auth.txt", "--numeric"])
    if sid in out:
        print("ya estaba")
        return 0
    rc, out, _err = _correr(["smbcacls", "//servidor.test/datos", a.ruta, "-A", "auth.txt", "--add",
                             f"ACL:{sid}:ALLOWED/OI|CI/0x001200a9"])
    rc, out, _err = _correr(["smbcacls", "//servidor.test/datos", a.ruta, "-A", "auth.txt", "--numeric"])
    print("agregada" if sid in out else "no se ve")
    return 0 if sid in out else 1


def cmd_imap(a):
    import imaplib
    m = imaplib.IMAP4_SSL("imap.ejemplo.test", 993)
    m.login(a.usuario, a.clave)
    m.select('"INBOX"', readonly=not a.purgar)
    _t, datos = m.uid("SEARCH", None, "ALL")
    uids = datos[0].split()
    _t, resp = m.uid("FETCH", b",".join(uids).decode(), "(UID RFC822.SIZE BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
    for parte in resp:
        if isinstance(parte, tuple):
            print(parte[0].decode().split(" (")[0], parte[1].decode().strip())
    if a.purgar:
        m.uid("STORE", b",".join(uids).decode(), "+FLAGS.SILENT", r"(\Deleted)")
        print(m.uid("EXPUNGE", b",".join(uids).decode())[0])
    m.logout()
    return 0


def cmd_smtp(a):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "aviso@ejemplo.test", a.para, "Aviso del juguete"
    msg.set_content("La corrida falló.")
    with smtplib.SMTP_SSL("smtp.ejemplo.test", 465) as s:
        s.login("aviso", "clave-de-prueba")
        s.send_message(msg)
    print("aviso enviado")
    return 0


def cmd_transporte(a):
    dc01._prefix = dc01.ADMIN_PREFIX
    plan = Path(a.plan)
    plan.write_text(json.dumps({"modo": a.modo}), encoding="utf-8")
    if dc01.cmd_put(str(plan), "remoto\\_planes") != 0:
        sys.exit("juguete.py: no se pudo subir el plan")
    rc = dc01.cmd_runfile(str(HERE / "ps1" / "tarea.ps1"), ["-Modo", a.modo])
    print(f"tarea: rc={rc}")
    return rc


def cmd_esperar(a):
    t0 = time.monotonic()
    for _ in range(a.veces):
        time.sleep(30)
    print(f"esperé {time.monotonic() - t0:.1f} s; son las {time.strftime('%H:%M:%S')}")
    return 0


def cmd_conjunto(a):
    print(list({f"palabra-{i}" for i in range(20)}))
    return 0


def cmd_bucle(a):
    t = time.time()
    while time.time() < t + 1:
        pass
    return 0


def cmd_caer(a):
    os._exit(7)


def huella_store(store):
    store = Path(store)
    st = (store / "_log" / "registro.sqlite").stat()
    partes = [["registro", st.st_size, st.st_mtime_ns]]
    for area in AREAS:
        carpeta = store / "_indice" / area
        ruta = carpeta / "current.json"
        if not ruta.is_file():
            partes.append([area, None])
            continue
        crudo = ruta.read_bytes()
        partes.append([area, hashlib.sha256(crudo).hexdigest()])
        for _anio, nombre in sorted((json.loads(crudo).get("shards") or {}).items()):
            s = (carpeta / nombre).stat()
            partes.append([area, nombre, s.st_size, s.st_mtime_ns])
    return hashlib.sha256(json.dumps(partes, sort_keys=True).encode("utf-8")).hexdigest()


def cmd_cuadre(a):
    store = Path(a.store)
    (store / "_log").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(store / "_log" / "registro.sqlite")
    con.execute("CREATE TABLE mensajes (clave TEXT PRIMARY KEY)")
    con.execute("INSERT INTO mensajes VALUES ('k1')")
    con.commit()
    con.close()
    indice = store / "_indice" / "colectivo"
    indice.mkdir(parents=True, exist_ok=True)
    (indice / "2026_1.sqlite").write_bytes(b"shard inventado\n")
    (indice / "current.json").write_text(json.dumps({"version": 1, "shards": {"2026": "2026_1.sqlite"}}),
                                         encoding="utf-8")
    ruta = Path(a.base) / "ingesta" / "cuadre_verificado.json"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps({"huella": huella_store(store), "dia": time.strftime("%Y%m%d")}), encoding="utf-8")
    print("cuadre guardado")
    return 0


def cmd_senal(a):
    lock = Path(a.lock)

    def terminar(_n, _f):
        lock.unlink()
        print("terminado por TERM")
        sys.exit(143)

    signal.signal(signal.SIGTERM, terminar)
    lock.write_text("tomado", encoding="utf-8")
    for i in range(5):
        print(f"vuelta {i}")
        time.sleep(1)
    lock.unlink()
    print("fin")
    return 0


def cmd_fallar(a):
    raise ValueError("el juguete falla a propósito")


def _fondo(valor):
    return int(valor)


def cmd_trazar(a):
    try:
        _fondo("no es un numero")
    except ValueError:
        traceback.print_exc()
        return 1
    return 0


def sumar(a, b):
    return {"suma": a + b, "conjunto": {"x", "y"}, "ahora": datetime.datetime.now()}


def nunca_llamada():
    return "nadie me llama"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="verbo", required=True)
    s = sub.add_parser("escribir")
    s.add_argument("--salida", required=True)
    s = sub.add_parser("antivirus")
    s.add_argument("--archivo", required=True)
    s = sub.add_parser("smb")
    s.add_argument("--ruta", required=True)
    s.add_argument("--grupo", required=True)
    s = sub.add_parser("imap")
    s.add_argument("--usuario", required=True)
    s.add_argument("--clave", required=True)
    s.add_argument("--purgar", action="store_true")
    s = sub.add_parser("smtp")
    s.add_argument("--para", required=True)
    s = sub.add_parser("transporte")
    s.add_argument("--modo", required=True)
    s.add_argument("--plan", required=True)
    s = sub.add_parser("esperar")
    s.add_argument("--veces", type=int, default=2)
    for nombre in ("conjunto", "bucle", "caer", "fallar", "trazar"):
        sub.add_parser(nombre)
    s = sub.add_parser("cuadre")
    s.add_argument("--store", required=True)
    s.add_argument("--base", required=True)
    s = sub.add_parser("senal")
    s.add_argument("--lock", required=True)
    a = ap.parse_args()
    return globals()["cmd_" + a.verbo](a)


if __name__ == "__main__":
    sys.exit(main())
