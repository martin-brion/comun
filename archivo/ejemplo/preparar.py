"""Prepara la instalación inventada del ejemplo en una carpeta nueva (README, «Cómo se comprueba»).

    python ejemplo/preparar.py <carpeta>

Copia `config.toml`, `padron_correo.json` y `clasificacion.json`, arma el lote `lotes/L1.tar` de la casilla
`ana@ejemplo.test` (seis mails inventados, en el formato de un lote del parser: CONTRATO §5.2) con su censo de
carpetas del cliente (`censo_outlook.json`, el que lee `reconstruir arbol` para cuadrar) y deja un store vacío en
`store/` (CONTRATO §5.1). La carpeta tiene que no existir o estar vacía. Todo es inventado: dominios `.test`.
"""
import os
import shutil
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from archivo.comparar import mundo  # noqa: E402

CASILLA = "ana@ejemplo.test"
LOTE = "L1"
COPIAS = ("config.toml", "padron_correo.json", "clasificacion.json")


def mensajes(m):
    """`[(carpeta, bytes)]` del lote: lo que entra al store y lo que la clasificación deja afuera."""
    return [
        ("Bandeja de entrada", m.mensaje("cliente@cliente.test", CASILLA, "Presupuesto de obra",
                                         cuerpo="Necesitamos el presupuesto de la obra antes del viernes.",
                                         fecha="Mon, 12 Jan 2026 09:00:00 -0300")),
        ("Bandeja de entrada", m.mensaje("dan@ejemplo.test", [CASILLA, "bea@ejemplo.test"], "Avance semanal",
                                         cuerpo="El avance de esta semana va adjunto en el cuerpo.",
                                         fecha="Tue, 13 Jan 2026 10:00:00 -0300")),
        ("Bandeja de entrada/Proveedores", m.mensaje(
            "ventas@proveedor.test", CASILLA, "Lista de precios", cuerpo="Adjuntamos la lista de precios.",
            fecha="Wed, 14 Jan 2026 11:00:00 -0300",
            adjuntos=[("precios.pdf", "application/pdf", b"%PDF-1.4 lista de precios inventada " * 8)])),
        ("Elementos enviados", m.mensaje(CASILLA, "cliente@cliente.test", "RE: Presupuesto de obra",
                                         cuerpo="Te mando el presupuesto el jueves.",
                                         fecha="Mon, 12 Jan 2026 15:00:00 -0300")),
        ("Bandeja de entrada", m.mensaje("novedades@boletin.test", CASILLA, "Novedades del mes",
                                         cuerpo="Las novedades de este mes.", fecha="Thu, 15 Jan 2026 08:00:00 -0300",
                                         cabeceras={"List-Unsubscribe": "<mailto:baja@boletin.test>"})),
        ("Correo no deseado", m.mensaje("ofertas@basura.test", CASILLA, "Oferta imperdible",
                                        fecha="Thu, 15 Jan 2026 07:00:00 -0300")),
    ]


def preparar(carpeta):
    carpeta = os.path.abspath(carpeta)
    if os.path.isdir(carpeta) and os.listdir(carpeta):
        raise SystemExit(f"preparar.py: {carpeta} no está vacía")
    m = mundo.Mundo(carpeta)
    for nombre in COPIAS:
        shutil.copyfile(os.path.join(AQUI, nombre), m.ruta(nombre))
    lote = mensajes(m)
    m.lote_pst(f"lotes/{LOTE}.tar", lote, lote=LOTE, origen="ana.pst")
    por_carpeta = {}
    for nombre, _ in lote:
        por_carpeta[nombre] = por_carpeta.get(nombre, 0) + 1
    m.json("censo_outlook.json", [{"store": "ana", "smtp": CASILLA, "archivo": "ana.pst", "carpetas": [
        {"ruta": c, "n": n, "tipo": "correo"} for c, n in sorted(por_carpeta.items())]}])
    m.store("store")
    return carpeta


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("uso: python ejemplo/preparar.py <carpeta>")
    print(f"Instalación del ejemplo en {preparar(sys.argv[1])}")
