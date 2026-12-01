r"""consultar: el verbo de `consulta`: `buscar`, `leer` y `cobertura` sobre el archivo de correo, con la identidad en
curso ("como sí misma"). Para el agente de cada persona.

    python -m archivo consultar [--raiz <raíz del archivo>] buscar [q] [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD]
        [--de <remitente>] [--para <destinatario>] [--cc <copia>] [--asunto <texto>] [--adjunto <nombre>]
        [--con-adjuntos] [--message-id <id>] [--casilla <casilla>] [--carpeta <carpeta>] [--lote <lote>]
        [--clase negocio|boletin] [--limite 20] [--huella]
    python -m archivo consultar leer <clave-o-message-id>
    python -m archivo consultar cobertura

Todo sale por stdout como JSON (`ensure_ascii=False`, UTF-8), pensado para que lo lea un agente. El campo `aviso` de
cada respuesta es el mismo texto siempre: no es parte del contenido de ningún mensaje. Sale 0 si `estado == "ok"` y 1 si
no. La raíz por defecto es `consulta.raiz` (CONTRATO §3.2).
"""
import argparse
import json
import sys
from pathlib import Path

from . import consulta, textos

HERE = Path(__file__).resolve().parent


def _imprimir(resultado):
    print(json.dumps(resultado, ensure_ascii=False, indent=1))
    return 0 if resultado.get("estado") == "ok" else 1


def cmd_buscar(a):
    resultado = consulta.buscar(a.q, desde=a.desde, hasta=a.hasta, de=a.de, para=a.para,
                                clase=a.clase, limite=a.limite, raiz=a.raiz,
                                **{k: getattr(a, k) for k in consulta.FILTROS_EXTRA},
                                recortar=not a.huella)   # la huella se mide ANTES del recorte
    return _imprimir(consulta.huella(resultado) if a.huella else resultado)


def cmd_leer(a):
    return _imprimir(consulta.leer(a.identificador, raiz=a.raiz))


def cmd_cobertura(a):
    return _imprimir(consulta.cobertura(raiz=a.raiz))


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raiz", default=consulta.RAIZ_DEFAULT, help=textos.t("consultar.ayuda_raiz"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("buscar", help="FTS5 por texto libre, con filtros opcionales")
    p.add_argument("q", nargs="?", default="", help="texto a buscar (vacío = solo filtros)")
    p.add_argument("--desde", help="AAAA-MM-DD (o timestamp ISO completo)")
    p.add_argument("--hasta", help="AAAA-MM-DD (o timestamp ISO completo)")
    p.add_argument("--de", help="substring del remitente")
    p.add_argument("--para", help="substring de algún destinatario")
    p.add_argument("--cc", help="substring de algún destinatario en copia")
    p.add_argument("--asunto", help="substring del asunto")
    p.add_argument("--adjunto", help="substring del nombre de algún adjunto")
    p.add_argument("--con-adjuntos", action="store_true", help="solo los que traen adjuntos")
    p.add_argument("--message-id", help="el Message-ID exacto (con o sin <>)")
    p.add_argument("--casilla", help="substring de la casilla de la que vino")
    p.add_argument("--carpeta", help="substring de la carpeta de la que vino")
    p.add_argument("--lote", help="substring del lote por el que entró")
    p.add_argument("--clase", choices=("negocio", "boletin"))
    p.add_argument("--limite", type=int, default=20)
    p.add_argument("--huella", action="store_true",
                   help="imprime solo estado, n, claves_sha256, fuentes, fuentes_fallidas, "
                        "versiones y cobertura (sin asunto, remitente ni cuerpo)")

    p = sub.add_parser("leer", help="metadatos + cuerpo + adjuntos (sin bytes) de un mensaje")
    p.add_argument("identificador", help="clave (sha256 del dedupe) o Message-ID")

    sub.add_parser("cobertura", help="desde/hasta, casillas-fuente y lotes visibles ahora")

    a = ap.parse_args()
    if not a.raiz:
        ap.error("falta --raiz (o la clave de configuración consulta.raiz)")
    return {"buscar": cmd_buscar, "leer": cmd_leer, "cobertura": cmd_cobertura}[a.cmd](a)


def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
