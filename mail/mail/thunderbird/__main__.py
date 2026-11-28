"""`python -m mail.thunderbird instalar | desinstalar | estado` (CONTRATO §7.2)."""
import argparse
import json
import sys

from . import instalar as inst


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="python -m mail.thunderbird",
                                 description="Instala el puente entre mail y su complemento de Thunderbird.")
    ap.add_argument("accion", choices=["instalar", "desinstalar", "estado"])
    ap.add_argument("--carpeta", help="carpeta de la instalación (default: %%LOCALAPPDATA%%\\mail-thunderbird)")
    ap.add_argument("--python", help="el python que corre el puente (default: el que corre este comando)")
    a = ap.parse_args(argv)
    if a.accion == "instalar":
        r = inst.instalar(a.carpeta, python=a.python)
        print(f">> puente instalado en {r['carpeta']}")
        print(f"   registrado en {r['clave']}")
        if r["anterior"] and r["anterior"] != r["manifiesto"]:
            print(f"   (reemplaza el registro anterior: {r['anterior']})")
        print(f"   python: {r['python']}")
        print(f"   complemento: {r['xpi']}")
        print("   Falta un paso de la persona: en Thunderbird, Complementos y temas > engranaje > «Instalar")
        print("   complemento desde archivo…», elegir ese .xpi y aceptar los permisos. Después, reiniciar Thunderbird.")
    elif a.accion == "desinstalar":
        r = inst.desinstalar(a.carpeta)
        print(f">> clave del registro: {r['clave'] or 'no estaba'}")
        for ruta in r["archivos"]:
            print(f"   borrado {ruta}")
        print("   El complemento se quita desde Thunderbird (Complementos y temas).")
    else:
        print(json.dumps(inst.estado(a.carpeta), ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
