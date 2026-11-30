r"""verificar.py - `acceso`: recorre una MUESTRA de rutas del archivo de correo con la
identidad EN CURSO (se corre bajo `runas /netonly` como el DOBLE de una persona) y la compara contra lo que el modelo
en sombra dice que esa persona debería poder abrir.
Imprime discrepancias y sale con código ≠ 0 si encuentra alguna -- la única forma de confirmar
que NTFS quedó igual al modelo es abriendo de verdad, con la cuenta real, nunca leyendo DACLs
"de arriba" (eso ya lo hace `acl verificar`, que compara el PLAN contra la DACL; esto compara
el MODELO contra lo que un USUARIO consigue abrir).

Qué prueba (el modelo de acceso, CONTRATO §5: "una sola función" -- `nucleo/modelo.py` -- decide quién
lee qué; `vistas.py` reusa esa misma función para saber quién es miembro de cada bucket, y este
módulo la reusa a su vez vía `vistas.miembros_reales_por_bucket`/`vistas.rol_de`, así que la
regla nunca se recalcula dos veces):
    - un `.eml` de muestra por CLASE de bucket: (área, propio|ajeno a `--como`), hasta
      `--muestra` buckets por clase (desde `buckets.json` + un `.eml` de ejemplo por bucket
      sacado de `--filas`, `indice_filas.jsonl`);
    - las carpetas de índice `_indice/reservado` y `_indice/colectivo` (solo la dirección / la dirección
      y los mandos medios);
    - `_cuarentena` (solo la dirección);
    - la vista propia (`_vistas/<--como>`) y hasta `--muestra` vistas AJENAS.

`no_existe` (la ruta todavía no se publicó) NUNCA es una discrepancia: se informa aparte, no se
adivina si hubiera dado concedido o denegado.

Uso:
    python -m archivo verificar acceso --como <SAM> --raiz <raíz del store> --padron padron_correo.json \
        --buckets buckets.json --filas indice_filas.jsonl [--muestra 2]

(la identidad que hay que usar para correr esto es el DOBLE de `--como`, vía
`runas /netonly /user:<doble> python ...` -- este módulo no lo hace por vos: eso es operación,
no código, y depende de la credencial del doble en el gestor de secretos.)
"""
import argparse
import os
import sys
from pathlib import Path

from . import textos, vistas  # vistas: miembros_reales_por_bucket / rol_de / identidades_con_vista
from .nucleo import modelo

HERE = Path(__file__).resolve().parent

CLASES_ARCHIVO = {"eml_colectivo_propio", "eml_colectivo_ajeno", "eml_reservado_propio", "eml_reservado_ajeno"}


# ------------------------------------------------------------------------------------------
# Muestra (PURA: padron + buckets.json + filas -> lista de {clase, ruta_relativa, tipo, esperado})
# ------------------------------------------------------------------------------------------

def _archivo_de_bucket(bucket_id, filas):
    for f in filas:
        if f["bucket"] == bucket_id:
            return f["archivo"]
    return None


def _muestra_buckets_por_clase(buckets, miembros_por_bucket, como_sam, n_por_clase):
    clases = {}
    for b in buckets:
        propio = como_sam in miembros_por_bucket.get(b["bucket"], ())
        clases.setdefault((b["area"], propio), []).append(b)
    seleccion = []
    for clave in sorted(clases, key=lambda c: (c[0], not c[1])):
        seleccion.extend(clases[clave][:n_por_clase])
    return seleccion


def construir_muestra(como_sam, padron, buckets, filas, n_por_clase=2):
    r"""Lista determinista de rutas a probar (relativas a la raíz de "Correo Archivado") con lo
    que el modelo EN SOMBRA espera para cada una. Rehúsa si `como_sam` no tiene doble: sin
    doble no hay con qué `runas /netonly` representarlo -- no tiene
    sentido armar una muestra para una identidad que no se puede probar."""
    dobles = padron.get("dobles", {})
    if como_sam not in dobles:
        raise ValueError(textos.t("verificar.sin_doble", como=como_sam))
    rol = vistas.rol_de(como_sam, padron)
    es_socio = rol == modelo.ROL_DIRECCION
    miembros_por_bucket = vistas.miembros_reales_por_bucket(buckets, padron)
    muestra = []

    for b in _muestra_buckets_por_clase(buckets, miembros_por_bucket, como_sam, n_por_clase):
        archivo = _archivo_de_bucket(b["bucket"], filas)
        if archivo is None:
            continue
        propio = como_sam in miembros_por_bucket.get(b["bucket"], ())
        # El modelo de acceso (CONTRATO §5): lo colectivo lo leen además los mandos medios (la ACE de área, o en sombra la
        # del grupo del piloto): un colectivo ajeno se le concede a un mando medio.
        muestra.append({
            "clase": f"eml_{b['area']}_{'propio' if propio else 'ajeno'}",
            "ruta_relativa": archivo, "tipo": "archivo",
            "esperado": es_socio or propio or (b["area"] == "colectivo" and rol == modelo.ROL_MANDO_MEDIO),
        })

    muestra.append({"clase": "indice_reservado", "ruta_relativa": "_indice\\reservado",
                    "tipo": "carpeta", "esperado": es_socio})
    muestra.append({"clase": "indice_colectivo", "ruta_relativa": "_indice\\colectivo",
                    "tipo": "carpeta", "esperado": es_socio or rol == modelo.ROL_MANDO_MEDIO})
    muestra.append({"clase": "cuarentena", "ruta_relativa": "_cuarentena",
                    "tipo": "carpeta", "esperado": es_socio})

    con_vista = vistas.identidades_con_vista(padron, sombra=True)
    if not es_socio and como_sam in con_vista:
        muestra.append({"clase": "vista_propia", "ruta_relativa": f"_vistas\\{como_sam}",
                        "tipo": "carpeta", "esperado": True})
    for sam in [s for s in con_vista if s != como_sam][:n_por_clase]:
        muestra.append({"clase": "vista_ajena", "ruta_relativa": f"_vistas\\{sam}",
                        "tipo": "carpeta", "esperado": es_socio})
    return muestra


# ------------------------------------------------------------------------------------------
# Apertura real + comparacion (el hook `abrir` es inyectable para no depender de NTFS real)
# ------------------------------------------------------------------------------------------

def _abrir_default(ruta, tipo):
    """`PermissionError` -> "denegado"; `FileNotFoundError` (o carpeta padre inexistente) ->
    "no_existe" (todavía no se publicó esa vista/bucket: ni concedido ni denegado, no se
    adivina). Cualquier otro error se deja propagar tal cual: no se lo camufla de discrepancia."""
    try:
        if tipo == "carpeta":
            with os.scandir(ruta) as it:
                next(it, None)
        else:
            with open(ruta, "rb"):
                pass
        return "concedido"
    except PermissionError:
        return "denegado"
    except (FileNotFoundError, NotADirectoryError):
        return "no_existe"


def evaluar(muestra, raiz, abrir=_abrir_default):
    """Corre `abrir` sobre cada item de `muestra` y separa discrepancias (resultado real
    distinto de lo esperado) de lo que no se pudo probar (`no_existe`)."""
    discrepancias, sin_verificar = [], []
    for item in muestra:
        resultado = abrir(Path(raiz) / item["ruta_relativa"], item["tipo"])
        if resultado == "no_existe":
            sin_verificar.append(item)
            continue
        concedido = resultado == "concedido"
        if concedido != item["esperado"]:
            discrepancias.append(dict(item, resultado=resultado))
    return discrepancias, sin_verificar


# ------------------------------------------------------------------------------------------

def cmd_acceso(a):
    padron = modelo.cargar_padron(a.padron)
    buckets = vistas.leer_buckets(a.buckets)
    filas = vistas.leer_filas(a.filas)
    muestra = construir_muestra(a.como, padron, buckets, filas, n_por_clase=a.muestra)
    discrepancias, sin_verificar = evaluar(muestra, a.raiz)

    for item in sin_verificar:
        print(f"  ? {item['clase']:<18} {item['ruta_relativa']} -- no existe todavía "
             "(¿no se publicó? no cuenta como discrepancia)")

    if not discrepancias:
        print(f"OK -- {len(muestra) - len(sin_verificar)} ruta(s) verificada(s) para --como "
             f"{a.como}, sin discrepancias ({len(sin_verificar)} sin poder probar).")
        return 0

    print(f"DISCREPANCIAS para --como {a.como} ({len(discrepancias)}):")
    for d in discrepancias:
        esperado = "concedido" if d["esperado"] else "denegado"
        print(f"  ! {d['clase']:<18} {d['ruta_relativa']} -- esperado {esperado}, "
             f"resultado {d['resultado']}")
    return 1


def main(argv=None):
    """`argv` permite correr esto en proceso (quien llama pone la identidad de prueba en el hilo)."""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("acceso", help="abre una muestra con la identidad en curso y compara contra el modelo en sombra")
    p.add_argument("--como", required=True, help="SAM real que este runas /netonly representa")
    p.add_argument("--raiz", required=True, help=textos.t("verificar.ayuda_raiz"))
    p.add_argument("--padron", required=True)
    p.add_argument("--buckets", required=True)
    p.add_argument("--filas", required=True, help="indice_filas.jsonl (da un .eml de muestra por bucket)")
    p.add_argument("--muestra", type=int, default=2, help="buckets/vistas ajenas por clase (default 2)")

    a = ap.parse_args(argv)
    return {"acceso": cmd_acceso}[a.cmd](a)



def como_script():
    """Lo que hacía el bloque `if __name__ == "__main__":` de la herramienta (CONTRATO §8)."""
    sys.exit(main())
