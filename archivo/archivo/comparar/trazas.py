"""Normalización 3 (diseño §7.6 D5): las líneas de marco de una traza de Python en stderr.

Ante una falla inesperada un verbo imprime la traza (`traceback.print_exc`). En el lado nuevo esa traza apunta a los
archivos del componente y no a los de la instalación (CONTRATO §8, «Cambia»). Se normaliza solo eso: cada línea de
marco (`  File "…", line N, in f`) y las líneas de fuente y de marcas (`^^^^`) que le siguen pasan a una sola línea
`  File "<marco>"`. Se conservan, y se comparan, el encabezado (`Traceback (most recent call last):`), la cantidad de
marcos y la línea final con el tipo y el mensaje de la excepción.
"""
import re

MARCO = re.compile(r'^(?P<pre> {2}[ |+\-]*|[ ]*[|+][ |+\-]*)File ".*", line \d+(?:, in .*)?$')


def sin_marcos(texto):
    """`texto` con cada marco de traza reducido a `File "<marco>"`; lo que no es un marco queda igual."""
    if not isinstance(texto, str) or "File \"" not in texto:
        return texto
    lineas = texto.split("\n")
    salida = []
    i = 0
    while i < len(lineas):
        m = MARCO.match(lineas[i])
        if m is None:
            salida.append(lineas[i])
            i += 1
            continue
        pre = m.group("pre")
        salida.append(pre + 'File "<marco>"')
        i += 1
        # la fuente y las marcas del marco: con más sangría que la línea `File`, y nunca otro marco
        while i < len(lineas) and lineas[i].startswith(pre + "  ") and MARCO.match(lineas[i]) is None:
            i += 1
    return "\n".join(salida)
