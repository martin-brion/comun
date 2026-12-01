"""`python -m archivo.comparar {correr, listar, nombres, base, ps1}` (CONTRATO §8, «Se prueba»; diseño §4).

    correr  --anterior <lado> --fachadas <lado> [--entorno <carpeta>]... [--escenarios <json>] [--solo <id|módulo>]...
            [--informe <json>] [--cobertura <json>] [--tiempo-max <s>] [--base <json>]
    listar  [--escenarios <json>] [--solo <id|módulo>]...
    nombres --fachadas <lado> [--anterior <lado>] [--entorno <carpeta>]... [--solo <módulo>]... [--base <json>]
    base    --verificar --anterior <lado> [--base <json>]
    base    --generar --anterior <lado> --salida <json> [--archivo <clave>]...
    ps1     --anterior <lado> [--fachadas <lado>] [--entorno <carpeta>]... [--solo <script>]...

Un `<lado>` es una carpeta con la herramienta, o con un `lado.json` (receta: `lados.py`). Códigos: `correr` 0 solo si
todo es igual; `nombres`, `base --verificar` y `ps1` 1 con faltantes o cambios; 2 con un error de uso o de escenarios.
"""
import argparse
import os
import sys

from . import EscenarioError, cargar, correr, filtrar, nombres, scripts, validar
from . import base as _base
from .lados import Lado, RecetaError


def _parser():
    ap = argparse.ArgumentParser(prog="python -m archivo.comparar",
                                 description="Compara la herramienta en uso con el motor sobre el mismo mundo inventado.")
    sub = ap.add_subparsers(dest="verbo", required=True)

    c = sub.add_parser("correr", help="corre los escenarios en los dos lados y compara")
    c.add_argument("--anterior", required=True, help="el lado viejo (carpeta o receta)")
    c.add_argument("--fachadas", required=True, help="el lado nuevo: fachadas y componente (carpeta o receta)")
    c.add_argument("--entorno", action="append", default=[], help="carpeta que va a sys.path en los dos lados")
    c.add_argument("--escenarios", help="JSON con los escenarios a correr (en lugar de los incluidos)")
    c.add_argument("--solo", action="append", help="solo este escenario o los de este módulo (repetible)")
    c.add_argument("--informe", help="guarda el detalle en este JSON")
    c.add_argument("--cobertura", help="corre el lado viejo con trace y guarda la cobertura en este JSON")
    c.add_argument("--tiempo-max", type=float, default=300, help="segundos por paso (default 300)")
    c.add_argument("--base", help="otra base portada (default: la del componente)")

    li = sub.add_parser("listar", help="lista los escenarios")
    li.add_argument("--escenarios")
    li.add_argument("--solo", action="append")

    n = sub.add_parser("nombres", help="cada nombre de la base existe en su fachada (R1)")
    n.add_argument("--fachadas", required=True)
    n.add_argument("--anterior", help="si viene, verifica antes la base contra este lado")
    n.add_argument("--entorno", action="append", default=[])
    n.add_argument("--solo", action="append")
    n.add_argument("--base")

    b = sub.add_parser("base", help="verifica o genera la base portada")
    modo = b.add_mutually_exclusive_group(required=True)
    modo.add_argument("--verificar", action="store_true")
    modo.add_argument("--generar", action="store_true")
    b.add_argument("--anterior", required=True)
    b.add_argument("--base", help="la base a verificar (default: la del componente)")
    b.add_argument("--salida", help="--generar: dónde escribir la base")
    b.add_argument("--archivo", action="append", help="--generar: clave de un archivo (repetible; default: las de "
                                                      "la base que ya está en --salida)")

    p = sub.add_parser("ps1", help="cada plantilla armada contra el script viejo, sin comentarios")
    p.add_argument("--anterior", required=True)
    p.add_argument("--fachadas", help="el lado nuevo, con la configuración de la casa (default: este componente)")
    p.add_argument("--entorno", action="append", default=[])
    p.add_argument("--solo", action="append")
    return ap


def _base_verificar(a):
    import tempfile
    import shutil
    lado = Lado(a.anterior, "anterior")
    tmp = tempfile.mkdtemp(prefix="archivo_base_")
    try:
        cache = lado.construir(os.path.join(tmp, "ws"))
        for x in lado.commits:
            print(f"anterior: {x['en'] or '.'} ← git {x['commit']}")
        if a.verificar:
            cambios = _base.verificar(_base.cargar(a.base or _base.BASE), lambda k: lado.archivo(cache, k))
            for x in cambios:
                print("CAMBIO  " + x)
            print("es la versión portada" if not cambios else
                  f"\n{len(cambios)} cambio(s) desde la versión portada: hay que portarlos antes de migrar")
            return 1 if cambios else 0
        if not a.salida:
            print("base --generar va con --salida", file=sys.stderr)
            return 2
        claves = a.archivo
        if not claves:
            if not os.path.isfile(a.salida):
                print("base --generar: sin --archivo hace falta una base en --salida de donde tomar las claves",
                      file=sys.stderr)
                return 2
            claves = [k for k in _base.cargar(a.salida) if not k.startswith("_")]
        rechaza = _base.compuerta_del_repo()
        if rechaza is None:
            print("base --generar: no encuentro la compuerta del repo (scripts/verificar_identificadores.py)",
                  file=sys.stderr)
            return 2
        nueva = _base.generar(lambda k: lado.archivo(cache, k), claves, rechaza)
        _base.guardar(nueva, a.salida)
        ocultos = sum(1 for k, v in nueva.items() if not k.startswith("_") for n in v if n.startswith("#"))
        print(f"base escrita: {len(nueva) - 1} archivos, {ocultos} nombres guardados con hash")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    a = _parser().parse_args(argv)
    try:
        if a.verbo == "listar":
            for e in filtrar(validar(cargar(a.escenarios)), a.solo):
                print(f"{e['id']}\t{e['modulo']}\t{e['clase']}" + ("\tsolo Windows" if e.get("solo_windows") else ""))
            return 0
        if a.verbo == "correr":
            escenarios = filtrar(validar(cargar(a.escenarios)), a.solo)
            return correr(a.anterior, a.fachadas, escenarios, a.entorno, a.tiempo_max, a.informe, a.cobertura, a.base)
        if a.verbo == "nombres":
            if a.anterior:
                r = _base_verificar(argparse.Namespace(anterior=a.anterior, verificar=True, base=a.base))
                if r:
                    print("aviso: la base no es la de --anterior\n")
            return nombres(a.fachadas, a.base, a.solo, a.entorno)
        if a.verbo == "base":
            return _base_verificar(a)
        if a.verbo == "ps1":
            return scripts(a.anterior, a.fachadas, a.solo, a.entorno)
    except (EscenarioError, RecetaError, FileNotFoundError, ValueError) as e:
        print(f"comparar: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
