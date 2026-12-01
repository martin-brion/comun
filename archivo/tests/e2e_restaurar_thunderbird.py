"""Restauración de punta a punta en un Thunderbird real: el ejemplo (`ejemplo/`, README «Cómo se comprueba») hasta el
árbol, y después `reconstruir thunderbird` (ensayo, `--aplicar`, repetir sin duplicar) -> `comparar` -> `aprobar`.

El Thunderbird es uno aparte, con el perfil y la cuenta inventados de la e2e de `mail` (`mail/tests/e2e_thunderbird.py`):
arranca sin conexión, con el complemento de `mail` y el puente registrado en la carpeta de trabajo. Al final se cierra
por su PID y el registro vuelve a como estaba. El perfil de la persona no se toca. El antivirus de `ingerir --aplicar`
es el clamd de juguete de `test_ejemplo` (solo `127.0.0.1`).

    cd archivo
    python -B tests/e2e_restaurar_thunderbird.py --base <carpeta vacía de trabajo>

No es una prueba de `unittest` (no la levanta `discover`): necesita Thunderbird instalado y abre ventanas. Deja
`resultado.json` en `--base` con cada paso, su código y lo que se verificó (conteos, no contenido).
"""
import argparse
import json
import os
import shlex
import subprocess
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
COMPONENTE = os.path.dirname(AQUI)
MAIL = os.path.join(os.path.dirname(COMPONENTE), "mail")
sys.path.insert(0, AQUI)
sys.path.insert(0, os.path.join(MAIL, "tests"))
sys.path.insert(0, MAIL)

import e2e_thunderbird as tb      # noqa: E402  (el Thunderbird aparte de mail)
import test_ejemplo as ej         # noqa: E402

CONFIG = """[proveedores]
directorio = "archivo_fijo"
permisos = "ninguno"
almacen = "local"
captura = "ninguno"
destino = "thunderbird"
comparacion = "thunderbird"

[antivirus]
destino = "127.0.0.1:{puerto}"
"""


class Corrida:
    def __init__(self, base):
        self.base = base
        self.pasos = []
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                        PYTHONPATH=os.pathsep.join([COMPONENTE, MAIL]))
        self.env.setdefault("USERNAME", "ANA")

    def correr(self, argv, nombre, esperado=0, buscar=()):
        r = subprocess.run([sys.executable, "-B"] + argv, cwd=COMPONENTE, env=self.env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=900)
        faltan = [b for b in buscar if b not in r.stdout]
        ok = r.returncode == esperado and not faltan
        self.pasos.append({"paso": nombre, "codigo": r.returncode, "ok": ok, "faltan": faltan})
        print(f"[{'ok' if ok else 'FALLA'}] {nombre} (código {r.returncode})", flush=True)
        if not ok:
            print(r.stdout[-3000:] + "\n" + r.stderr[-3000:], flush=True)
            raise SystemExit(1)
        return r.stdout


def arbol_del_ejemplo(k, clamd):
    """La cadena del README hasta `reconstruir arbol`, con la configuración de Thunderbird."""
    carpeta = os.path.join(k.base, "ejemplo")
    pasos = ej.comandos_del_readme()
    k.correr(shlex.split(pasos[1])[1:2] + [carpeta], "preparar")
    ruta = os.path.join(carpeta, "config.toml")
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(CONFIG.format(puerto=clamd.puerto))
    k.env["ARCHIVO_CONFIG"] = ruta
    for linea in pasos[3:]:
        argv = [a.replace("$EJ", carpeta) for a in shlex.split(linea)[1:]]
        k.correr(argv, " ".join(argv[2:4]))
    return carpeta


def restaurar(k, carpeta):
    arbol = os.path.join(carpeta, "arbol")
    registro = os.path.join(arbol, "thunderbird.json")
    base = ["-m", "archivo", "reconstruir"]
    cuenta = ["--cuenta", tb.PERSONA]
    k.correr(base + ["thunderbird", "--arbol", arbol] + cuenta, "thunderbird (ensayo)",
             buscar=("ENSAYO: no se importó nada", "5 entrarían"))
    if os.path.exists(registro):
        raise SystemExit("el ensayo dejó thunderbird.json")
    k.correr(base + ["thunderbird", "--arbol", arbol, "--aplicar"] + cuenta, "thunderbird --aplicar",
             buscar=("Restaurado: VERDE",))
    with open(registro, encoding="utf-8") as fh:
        reg = json.load(fh)
    if reg["importar"]["totales"].get("importados") != 5:
        raise SystemExit(f"importados: {reg['importar']['totales']}")
    k.correr(base + ["thunderbird", "--arbol", arbol, "--aplicar"] + cuenta, "thunderbird --aplicar otra vez",
             buscar=("Restaurado: VERDE",))
    with open(registro, encoding="utf-8") as fh:
        if json.load(fh)["importar"]["totales"].get("importados") != 0:
            raise SystemExit("repetir duplicó")
    k.correr(base + ["comparar", "--arbol", arbol, "--pst", registro], "comparar", buscar=("Comparación: VERDE",))
    with open(os.path.join(arbol, "comparacion.json"), encoding="utf-8") as fh:
        comp = json.load(fh)
    k.pasos.append({"paso": "comparacion.json", "verde": comp["verde"], "totales": comp["totales"],
                    "origen": comp["huellas"]["origen"]})
    k.correr(base + ["aprobar", "--arbol", arbol, "--pst", registro, "--aprobado-por", "ANA"], "aprobar")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="carpeta de trabajo (vacía): perfil, instalación y salidas")
    ap.add_argument("--mantener", action="store_true", help="no cierra Thunderbird al final")
    a = ap.parse_args(argv)
    base = os.path.abspath(a.base)
    if os.path.isdir(base) and os.listdir(base):
        raise SystemExit(f"{base} no está vacía")
    os.makedirs(base, exist_ok=True)
    k = Corrida(base)
    clamd = ej.ClamdDeJuguete()
    carpeta = arbol_del_ejemplo(k, clamd)
    clamd.cerrar()
    estado = tb.preparar(base)
    k.env["MAIL_THUNDERBIRD_DIR"] = estado["instalacion"]
    try:
        tb.arrancar(base)
        tb.esperar_puente(base)
        restaurar(k, carpeta)
    finally:
        with open(os.path.join(base, "resultado.json"), "w", encoding="utf-8") as fh:
            json.dump({"pasos": k.pasos, "ok": all(p.get("ok", True) for p in k.pasos)}, fh, indent=1,
                      ensure_ascii=False)
        if not a.mantener:
            tb.cerrar(base)
    print(f"E2E restauración en Thunderbird: {sum(1 for p in k.pasos if p.get('ok'))} pasos ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
