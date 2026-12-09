#!/usr/bin/env python3
"""Genera un módulo de Odoo 18 que viste el backend con el color de una marca.

    python marca_odoo.py --marca <marca.json> --modulo <nombre_marca> --nombre "<Nombre>" \
        [--barra "#RRGGBB"] [--icono <icono.png>] [--salida <carpeta de addons>] [--aplicar]

Lee `color_marca` (#RRGGBB) de la ficha de marca y escribe <salida>/<modulo>/: botones, enlaces, barra superior y
grilla de aplicaciones (web_responsive) en modo claro y oscuro (web_dark_mode), más el ícono de la pestaña si se da
uno. Los colores derivados salen de cuentas de contraste WCAG: el texto chico pide 4,5:1.

Ensayo por defecto: muestra colores y archivos, no escribe. `--aplicar` escribe; si la carpeta ya existe, la
reemplaza solo si la generó esta herramienta. Mismas entradas, mismos bytes. Nunca instala ni toca una base.
Solo biblioteca estándar.
"""
import argparse
import colorsys
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
from xml.sax.saxutils import escape

VERSION = "0.1.0-dev.1"
MARCA_GENERADO = "Generado por `marca_odoo.py`"
BLANCO, NEGRO = "#FFFFFF", "#000000"
FONDO_OSCURO = "#1F1F1F"  # fondo de las vistas en web_dark_mode ($o-gray-200)
TEXTO_GRILLA = "#1F1F1F"
MINIMO = 4.5
HEXA = re.compile(r"#[0-9A-Fa-f]{6}")
MODULO = re.compile(r"[a-z][a-z0-9_]*")
SCSS = "static/src/scss/"
PROPIOS = {"README.md", "__init__.py", "__manifest__.py", SCSS + "primary_variables.scss",
           SCSS + "primary_variables.dark.scss", "static/src/img/favicon.png", "views/favicon.xml"}


class Error(Exception):
    pass


# --- Colores -----------------------------------------------------------------------------------------------

def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def mezclar(color, con, t):
    """`color` llevado hacia `con` en la proporción t (0 = igual, 1 = `con`)."""
    return "#%02X%02X%02X" % tuple(round(a + (b - a) * t) for a, b in zip(rgb(color), rgb(con)))


def aclarar(color, puntos):
    """El `lighten()` de Sass: suma puntos de luminosidad HSL."""
    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb(color)))
    return "#%02X%02X%02X" % tuple(round(v * 255) for v in colorsys.hls_to_rgb(h, min(1, l + puntos), s))


def luminancia(color):
    def canal(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (canal(v) for v in rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a, b):
    claro, oscuro = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def legible(color, hacia, contra, estados=(0,)):
    """El primer paso de 1 % de `color` hacia `hacia` que contrasta MINIMO con `contra`, también aclarado en cada
    uno de `estados` (puntos de luminosidad que suma un hover o un activo)."""
    for paso in range(101):
        candidato = mezclar(color, hacia, paso / 100)
        if all(contraste(aclarar(candidato, e), contra) >= MINIMO for e in estados):
            return candidato
    raise Error("ningún tono de %s llega a %s:1 contra %s" % (color, MINIMO, contra))


def paleta(marca, barra=None):
    accion = legible(marca, NEGRO, BLANCO)                     # botones y enlaces, letra blanca
    barra = legible(barra or accion, NEGRO, BLANCO)            # barra superior, letra blanca en los dos modos
    return {
        "marca": marca,
        "accion": accion,
        # web_dark_mode aclara el botón 5 y 10 puntos al pasar y al apretar, con la letra blanca.
        "boton_oscuro": legible(accion, NEGRO, BLANCO, estados=(0, 0.05, 0.10)),
        "barra": barra,
        "barra_borde": mezclar(barra, NEGRO, 0.2),
        "enlace_oscuro": legible(marca, BLANCO, FONDO_OSCURO),  # enlaces sobre el fondo oscuro
        # Grilla de aplicaciones: queda clara en los dos modos, como la deja web_responsive con web_dark_mode.
        "tinte": mezclar(marca, BLANCO, 0.85),
        "tinte_resalte": mezclar(marca, BLANCO, 0.92),
    }


def razon(a, b):
    return ("%.1f" % contraste(a, b)).replace(".", ",")


# --- Archivos del módulo -----------------------------------------------------------------------------------

def scss(p, oscuro):
    boton = p["boton_oscuro"] if oscuro else p["accion"]
    cabeza = "// %s desde la ficha de marca: no se edita a mano (se cambia la ficha y se regenera).\n" % MARCA_GENERADO
    if oscuro:
        cabeza += ("// Modo oscuro (web_dark_mode). Define todo lo que define primary_variables.scss: esa hoja también\n"
                   "// entra en el paquete oscuro, detrás de esta, y con !default gana la primera que define cada variable.\n"
                   "\n// Botones con letra blanca: %s da %s:1, y aclarado al pasar y al apretar sigue en %s:1 o más.\n"
                   % (boton, razon(boton, BLANCO), str(MINIMO).replace(".", ",")))
        enlace = ("// Enlaces y acciones secundarias: %s, %s:1 sobre el fondo oscuro de las vistas.\n"
                  "$o-enterprise-action-color: %s !default;\n"
                  % (p["enlace_oscuro"], razon(p["enlace_oscuro"], FONDO_OSCURO), p["enlace_oscuro"]))
    else:
        cabeza += ("// Modo claro. Entra antes que las variables de web: todas usan !default y gana la primera.\n"
                   "// Color de la marca: %s.\n\n// Botones y enlaces con letra blanca: %s da %s:1.\n"
                   % (p["marca"], boton, razon(boton, BLANCO)))
        enlace = "$o-enterprise-action-color: %s !default;\n" % p["accion"]
    return (cabeza
            + "$o-brand-odoo: %s !default;\n$o-brand-primary: %s !default;\n" % (boton, boton)
            + enlace + "\n"
            "// Barra superior: %s con letra blanca, %s:1.\n" % (p["barra"], razon(p["barra"], BLANCO))
            + "$o-navbar-background: %s !default;\n" % p["barra"]
            + "$o-navbar-border-bottom: 1px solid %s !default;\n" % p["barra_borde"]
            + "$o-navbar-entry-color: #FFFFFF !default;\n"
            + "$o-navbar-entry-bg--hover: rgba(#000000, .1) !default;\n\n"
            "// Grilla de aplicaciones (web_responsive): un tinte claro de la marca, %s:1 con su letra.\n"
            % razon(p["tinte"], TEXTO_GRILLA)
            + "$app-menu-background-color: %s !default;\n" % p["tinte"]
            + "$app-menu-text-color: %s !default;\n" % TEXTO_GRILLA
            + "$app-menu-item-highlight: %s !default;\n" % p["tinte_resalte"])


def manifiesto(modulo, nombre, con_icono):
    raiz = "%s/%s" % (modulo, SCSS)
    datos = "['views/favicon.xml']" if con_icono else "[]"
    return (
        "# %s desde la ficha de marca: no se edita a mano (se cambia la ficha y se regenera).\n" % MARCA_GENERADO
        + "{\n"
        "    'name': %r,\n" % ("%s · colores del backend" % nombre)
        + "    'version': '18.0.1.0.0',\n"
        "    'summary': 'Botones, enlaces, barra superior y grilla de aplicaciones con el color de la marca, "
        "en modo claro y oscuro',\n"
        "    'category': 'Hidden/Tools',\n"
        "    'author': %r,\n" % nombre
        + "    'license': 'LGPL-3',\n"
        "    'depends': ['web'],\n"
        "    'data': %s,\n" % datos
        + "    'assets': {\n"
        "        'web._assets_primary_variables': [\n"
        "            ('before', 'web/static/src/scss/primary_variables.scss',\n"
        "             '%sprimary_variables.scss'),\n" % raiz
        + "        ],\n"
        "        # Lo usa web_dark_mode; sin él, este paquete no se arma y la línea no hace nada.\n"
        "        'web.assets_variables_dark': [\n"
        "            ('before', '%sprimary_variables.scss',\n" % raiz
        + "             '%sprimary_variables.dark.scss'),\n" % raiz
        + "        ],\n"
        "    },\n"
        "    'installable': True,\n"
        "    'application': False,\n"
        "}\n")


def favicon_xml(modulo, nombre):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<odoo>\n'
            "    <!-- %s. Ícono de la pestaña; si una página fija el suyo (x_icon, un sitio web), manda ese. -->\n"
            % MARCA_GENERADO.replace("`", "")
            + '    <template id="favicon" inherit_id="web.layout" name="%s: ícono de la pestaña">\n'
            % escape(nombre, {'"': "&quot;"})
            + "        <xpath expr=\"//link[@rel='shortcut icon']\" position=\"attributes\">\n"
            "            <attribute name=\"t-att-href\">x_icon or '/%s/static/src/img/favicon.png'</attribute>\n" % modulo
            + '            <attribute name="type"></attribute>\n'
            "        </xpath>\n    </template>\n</odoo>\n")


def cabeza_leeme(modulo):
    """Lo que identifica una carpeta generada por esta herramienta: el README empieza exactamente así."""
    return "# %s\n\n%s " % (modulo, MARCA_GENERADO)


def leeme(modulo, nombre, p, comando, icono_sha):
    filas = [
        ("Marca (ficha)", p["marca"], "—"),
        ("Botones y enlaces, modo claro", p["accion"], "%s:1 con letra blanca" % razon(p["accion"], BLANCO)),
        ("Botones, modo oscuro", p["boton_oscuro"], "%s:1 con letra blanca, y 4,5:1 o más al pasar y al apretar"
         % razon(p["boton_oscuro"], BLANCO)),
        ("Barra superior, los dos modos", p["barra"], "%s:1 con letra blanca" % razon(p["barra"], BLANCO)),
        ("Enlaces, modo oscuro", p["enlace_oscuro"], "%s:1 sobre %s" % (razon(p["enlace_oscuro"], FONDO_OSCURO),
                                                                      FONDO_OSCURO)),
        ("Grilla de aplicaciones, los dos modos", p["tinte"], "%s:1 con letra %s" % (razon(p["tinte"], TEXTO_GRILLA),
                                                                                   TEXTO_GRILLA)),
    ]
    tabla = "\n".join("| %s | `%s` | %s |" % f for f in filas)
    icono = ("\nÍcono de la pestaña: `static/src/img/favicon.png`, sha256 `%s`.\n" % icono_sha) if icono_sha else ""
    return (cabeza_leeme(modulo) + "%s desde la ficha de marca de %s. No se edita a mano: se cambia la ficha y se\n"
            "regenera con el mismo comando.\n\n```\n%s\n```\n\n| Qué | Color | Contraste |\n|---|---|---|\n%s\n%s\n"
            "Tipografía y logo del acceso no son de este módulo: el logo es el de la compañía en Odoo.\n"
            % (VERSION, nombre, comando, tabla, icono))


# --- Corrida -----------------------------------------------------------------------------------------------

def png_cuadrado(datos):
    if not (datos.startswith(b"\x89PNG\r\n\x1a\n") and len(datos) > 33 and datos[12:16] == b"IHDR"):
        raise Error("--icono tiene que ser un PNG")
    ancho, alto = struct.unpack(">II", datos[16:24])
    if not ancho or ancho != alto:
        raise Error("--icono tiene que ser cuadrado (es %dx%d)" % (ancho, alto))


def generar(marca_json, modulo, nombre, barra=None, icono=None):
    """Devuelve ({ruta relativa: bytes}, paleta). No escribe nada."""
    if not MODULO.fullmatch(modulo):
        raise Error("--modulo: minúsculas, dígitos y _, empezando por letra")
    if not nombre.strip():
        raise Error("--nombre vacío")
    try:
        ficha = json.loads(Path(marca_json).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Error("no se pudo leer la ficha: %s" % e)
    color = ficha.get("color_marca") if isinstance(ficha, dict) else None
    if not isinstance(color, str) or not HEXA.fullmatch(color):
        raise Error("la ficha no trae color_marca como #RRGGBB")
    if barra is not None and not HEXA.fullmatch(barra):
        raise Error("--barra tiene que ser #RRGGBB")
    p = paleta(color.upper(), barra and barra.upper())
    archivos = {
        "__init__.py": b"",
        SCSS + "primary_variables.scss": scss(p, oscuro=False).encode(),
        SCSS + "primary_variables.dark.scss": scss(p, oscuro=True).encode(),
    }
    comando = "python marca_odoo.py --marca <ficha> --modulo %s --nombre %s" % (modulo, json.dumps(nombre, ensure_ascii=False))
    if barra:
        comando += " --barra \"%s\"" % barra.upper()
    icono_sha = None
    if icono:
        try:
            datos = Path(icono).read_bytes()
        except OSError as e:
            raise Error("no se pudo leer el ícono: %s" % e)
        png_cuadrado(datos)
        icono_sha = hashlib.sha256(datos).hexdigest()
        archivos["static/src/img/favicon.png"] = datos
        archivos["views/favicon.xml"] = favicon_xml(modulo, nombre).encode()
        comando += " --icono <icono.png>"
    archivos["__manifest__.py"] = manifiesto(modulo, nombre, bool(icono)).encode()
    archivos["README.md"] = leeme(modulo, nombre, p, comando, icono_sha).encode()
    return archivos, p


def generada(carpeta, modulo):
    """Si la carpeta es una que escribió esta herramienta: su README empieza como el nuestro y no tiene archivos
    ajenos (se admite el caché de Python que deja Odoo)."""
    leeme = carpeta / "README.md"
    if not leeme.is_file() or not leeme.read_bytes().startswith(cabeza_leeme(modulo).encode()):
        return False
    for archivo in carpeta.rglob("*"):
        relativa = archivo.relative_to(carpeta).as_posix()
        if archivo.is_file() and relativa not in PROPIOS and "__pycache__" not in archivo.parts:
            return False
    return True


def escribir(destino, modulo, archivos):
    """Escribe en una carpeta hermana, relee, y recién entonces reemplaza la anterior."""
    destino = Path(destino)
    if destino.exists() and not generada(destino, modulo):
        raise Error("%s ya existe y no lo generó esta herramienta: no se pisa" % destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    nueva = Path(tempfile.mkdtemp(prefix=".%s.nueva." % modulo, dir=destino.parent))
    try:
        for ruta, datos in sorted(archivos.items()):
            archivo = nueva / ruta
            archivo.parent.mkdir(parents=True, exist_ok=True)
            archivo.write_bytes(datos)
            if archivo.read_bytes() != datos:
                raise Error("%s no quedó igual al releerlo" % archivo)
        vieja = None
        if destino.exists():
            vieja = Path(tempfile.mkdtemp(prefix=".%s.vieja." % modulo, dir=destino.parent))
            vieja.rmdir()
            destino.rename(vieja)
        nueva.rename(destino)
    except BaseException:
        shutil.rmtree(nueva, ignore_errors=True)
        raise
    if vieja:
        shutil.rmtree(vieja, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--marca", required=True, help="ficha de marca (JSON con color_marca)")
    ap.add_argument("--modulo", required=True, help="nombre técnico del módulo, p. ej. ejemplo_marca")
    ap.add_argument("--nombre", required=True, help="nombre visible de la marca")
    ap.add_argument("--barra", help="fondo de la barra superior (#RRGGBB); sin él, el color de acción")
    ap.add_argument("--icono", help="PNG cuadrado para el ícono de la pestaña")
    ap.add_argument("--salida", default=".", help="carpeta de addons donde va el módulo")
    ap.add_argument("--aplicar", action="store_true", help="escribe; sin esto, ensayo")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        archivos, p = generar(a.marca, a.modulo, a.nombre, a.barra, a.icono)
        destino = Path(a.salida) / a.modulo
        for clave in ("marca", "accion", "boton_oscuro", "barra", "enlace_oscuro", "tinte"):
            print("%-14s %s" % (clave, p[clave]))
        for ruta, datos in sorted(archivos.items()):
            print("  %s (%d bytes)" % (ruta, len(datos)))
        if a.aplicar:
            escribir(destino, a.modulo, archivos)
            print("escrito: %s" % destino)
        else:
            print("ensayo: no se escribió nada (con --aplicar se escribe %s)" % destino)
    except (Error, OSError) as e:
        print("marca_odoo: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
