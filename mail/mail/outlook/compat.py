"""Compatibilidad con la herramienta de Outlook en uso (CONTRATO §8).

La instalación deja sus archivos de siempre (`outlook_read.py`, `outlook_mail.py`, `outlook_ui.py`) como fachadas
cortas. Cada fachada registra las políticas de la casa y llama a `fachada(...)`: desde ahí, importar el nombre viejo da
el módulo del componente, con los nombres propios de la casa sumados. No hay copia ni envoltorio: es el mismo módulo,
así que `from outlook_read import _por_id`, `outlook_read.X = ...` y `patch.object(outlook_read, "X")` hacen lo mismo
que antes, también para las llamadas internas del componente.

Un ejemplo de fachada, para `outlook_read.py`:

    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "<carpeta del componente>"))
    import politicas_de_la_casa                          # registra sus políticas al importarse
    from mail.outlook import compat, lectura
    compat.fachada("outlook_read", lectura, politicas_de_la_casa, politicas_de_la_casa.EXTRAS_LECTURA)
    if __name__ == "__main__":
        lectura._main()

Los extras de la casa que llaman a funciones del componente tienen que buscarlas por el nombre viejo en el momento de la
llamada (`import outlook_read; outlook_read._por_id(...)`): así una prueba que las sustituye sigue funcionando.
"""
import sys

#: El módulo del componente que reemplaza a cada archivo de la herramienta anterior.
MODULOS = {"outlook_read": "mail.outlook.lectura", "outlook_mail": "mail.outlook.redaccion",
           "outlook_ui": "mail.outlook.ventana"}


def fachada(nombre, impl, extras=None, nombres=None):
    """Hace que `import <nombre>` dé `impl`, con los `nombres` de `extras` sumados a su espacio de nombres.

    Un extra con el nombre de una función del componente la reemplaza: lo usa una casa que necesita su propia versión
    (por ejemplo, un `texto_a_html` con sus avisos). Devuelve `impl`."""
    if extras is not None:
        for n in (nombres if nombres is not None else getattr(extras, "__all__", ())):
            setattr(impl, n, getattr(extras, n))
    sys.modules[nombre] = impl
    return impl
