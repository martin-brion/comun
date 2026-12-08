"""python -m vigia correr --config vigia.json [--sin-fuentes]   una corrida; imprime el resumen
python -m vigia resumen --config vigia.json                  el resumen de la última corrida
python -m vigia aplicar --config vigia.json [--presente]     una pasada del ejecutor, en su ventana
python -m vigia salud --config vigia.json [--horas 26]       para un monitor de afuera: 0 bien, 4 si no corre o está en pausa
python -m vigia resuelto --config vigia.json <incidente>      una persona cierra un incidente y levanta su bloqueo
python -m vigia foto                                         la foto de este servidor, en JSON
python -m vigia chequear --config vigia.json                 los chequeos que tocan (cada 5 minutos), con su candado
python -m vigia sellar --config vigia.json <servidor> <servicio|repo>   una persona acepta lo que corre como lo sellado
"""
import argparse
import json
import os
import sys
import time

from . import censo, chequeos, config, corrida, ejecutor, foto, sello


def main(argv=None):
    p = argparse.ArgumentParser(prog="vigia", description="Vigía de parches: observa, deja registro y aplica lo que pasa todas las compuertas.")
    sub = p.add_subparsers(dest="orden", required=True)
    c = sub.add_parser("correr")
    c.add_argument("--config", required=True)
    c.add_argument("--sin-fuentes", action="store_true", help="no consulta internet: solo la foto")
    r = sub.add_parser("resumen")
    r.add_argument("--config", required=True)
    a = sub.add_parser("aplicar")
    a.add_argument("--config", required=True)
    a.add_argument("--presente", action="store_true",
                   help="el dueño está mirando: habilita el estreno de un tipo de acción y correr fuera de la ventana")
    sa = sub.add_parser("salud")
    sa.add_argument("--config", required=True)
    sa.add_argument("--horas", type=int, default=26, help="cuántas horas sin una corrida ya es una falla")
    rs = sub.add_parser("resuelto", help="una persona dice que un incidente está resuelto")
    rs.add_argument("--config", required=True)
    rs.add_argument("incidente")
    sub.add_parser("foto")
    ch = sub.add_parser("chequear", help="los chequeos que tocan: https, certificado, dominio y sensores de la instancia")
    ch.add_argument("--config", required=True)
    se = sub.add_parser("sellar", help="una persona acepta lo que corre (o el commit de un repositorio) como lo sellado")
    se.add_argument("--config", required=True)
    se.add_argument("servidor")
    se.add_argument("cual", metavar="servicio|repo")
    args = p.parse_args(argv)
    salida = sys.stdout
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8")
    if args.orden == "foto":
        json.dump(foto.tomar(), salida)
        salida.write("\n")
        return 0
    try:
        cfg = config.cargar(args.config)
    except config.ConfigError as e:
        print(f"vigia: {e}", file=sys.stderr)
        return 2
    if args.orden == "resuelto":
        if ejecutor.resuelto(cfg, args.incidente, int(time.time())):
            salida.write(f"vigía: {args.incidente} resuelto\n")
            return 0
        print(f"vigia: no hay un incidente abierto {args.incidente}", file=sys.stderr)
        return 1
    if args.orden == "sellar":
        # El pase de un despliegue legítimo (CONTRATO §10): mide lo que corre y lo deja como lo sellado.
        hecho, texto = sello.sellar(cfg, args.servidor, args.cual, int(time.time()), censo.tomar)
        if hecho:
            salida.write(f"vigía: {texto}\n")
            return 0
        print(f"vigia: {texto}", file=sys.stderr)
        return 1
    if args.orden == "salud":
        codigo, texto = corrida.salud(cfg, int(time.time()), args.horas)
        salida.write(texto + "\n")
        return codigo
    if args.orden == "resumen":
        try:
            with open(os.path.join(cfg["estado_dir"], "resumen.txt"), encoding="utf-8") as f:
                salida.write(f.read())
            return 0
        except OSError:
            print("vigia: todavía no hay una corrida", file=sys.stderr)
            return 1
    if args.orden == "chequear":
        # Vigilancia continua (CONTRATO §9): su propio candado; 3 si hay otra pasada de chequear en curso.
        try:
            salida.write(chequeos.texto(chequeos.chequear(cfg)))
            return 0
        except corrida.Ocupado as e:
            print(f"vigia: {e}", file=sys.stderr)
            return 3
    try:
        if args.orden == "aplicar":
            acta = ejecutor.aplicar(cfg, presente=args.presente)
            hechas = sum(1 for p in acta["pasos"] if p["resultado"] == "aplicada")
            salida.write(f"Ejecutor: {hechas} aplicadas de {len(acta['pasos'])} candidatas"
                         + (f"; no siguió: {acta['motivo']}" if acta["motivo"] else "") + f"\nActa: {acta.get('ficha', '')}\n")
            return 0
        resultado = corrida.correr(cfg, con_fuentes=not args.sin_fuentes)
    except corrida.Ocupado as e:
        print(f"vigia: {e}", file=sys.stderr)
        return 3
    salida.write(resultado["resumen"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
