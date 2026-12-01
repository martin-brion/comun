"""Compatibilidad con la herramienta en uso (CONTRATO §8).

La instalación deja sus archivos de siempre como fachadas cortas. Cada fachada importa primero su módulo de la casa
(que registra configuración, textos, transporte, secretos y plugins) y después llama a `fachada(...)`: desde ahí,
importar el nombre viejo da el heredero del componente, con los extras de la casa sumados. No hay copia ni envoltorio:
es el mismo módulo, así que `from ingerir import _privado`, `ingerir.X = ...` y `patch.object(ingerir, "X")` hacen lo
mismo que antes, también para las llamadas internas del componente.

    \"\"\"<el docstring de siempre>\"\"\"
    import politicas_archivo
    from archivo import compat, ingesta_viva
    compat.fachada(__name__ if __name__ != "__main__" else "ingesta_viva", ingesta_viva, politicas_archivo,
                   politicas_archivo.EXTRAS.get("ingesta_viva"), doc=__doc__)
    if __name__ == "__main__":
        ingesta_viva.como_script()

Un submódulo del paquete viejo es una fachada más: `comun/modelo.py` llama a `fachada("comun.modelo", modelo, ...)` y
`from comun import modelo` da el heredero.

A diferencia de la fachada de `mail`, un extra nunca pisa en silencio un nombre que el heredero ya define: es
`ExtensionError`, salvo que ese nombre venga en `reemplaza`. Y sin `nombres` no se suma nada (no se usa `__all__` del
módulo de la casa, que junta los extras de todos los módulos).
"""
import sys

from .errores import ExtensionError

#: Módulo de la herramienta en uso → su heredero en el componente (diseño §2). Un `None` es un módulo que sigue
#: siendo de la casa.
HEREDEROS = {
    "comun.modelo": "archivo.nucleo.modelo",
    "comun.headers": "archivo.nucleo.headers",
    "comun.store_fs": "archivo.nucleo.store_fs",
    "comun.lock_store": "archivo.nucleo.lock_store",
    "comun.antivirus": "archivo.nucleo.antivirus",
    "comun.bitacora": "archivo.nucleo.bitacora",
    "comun.rutas": "archivo.nucleo.rutas",
    "comun.metadatos": "archivo.plugins.mailcow.metadatos",
    "comun.imap_local": "archivo.plugins.outlook.imap_local",
    "comun.outlook_regen": "archivo.plugins.outlook.outlook_regen",
    "ingerir": "archivo.ingerir",
    "ingesta_viva": "archivo.ingesta_viva",
    "clasificar": "archivo.clasificar",
    "vistas": "archivo.vistas",
    "captura": "archivo.captura",
    "baja": "archivo.baja",
    "reemplazar": "archivo.reemplazar",
    "verificar": "archivo.verificar",
    "acl": "archivo.acl",
    "acl_smb": "archivo.acl_smb",
    "grupos": "archivo.grupos",
    "pst_copiar": "archivo.pst_copiar",
    "foto_remota": "archivo.plugins.ad.foto_remota",
    "reconstruir": "archivo.reconstruir",
    "parsear": "archivo.plugins.pst.parsear",
    "rtf_cuerpo": "archivo.plugins.pst.rtf_cuerpo",
    "consulta": "archivo.consulta",
    "consultar": "archivo.consultar",
    "alerta": "archivo.aviso",
}


def fachada(nombre, impl, extras=None, nombres=None, doc=None, reemplaza=()):
    """Hace que `import <nombre>` dé `impl`, con los `nombres` de `extras` sumados a su espacio de nombres.

    - Un extra con el nombre de algo que `impl` ya define es `ExtensionError`, salvo que venga en `reemplaza`
      (volver a llamar con el mismo objeto no es un choque). Se valida todo antes de sumar nada.
    - Con `doc`, ese docstring pasa a ser el de `impl` (la ayuda de `--help` sale de él).
    - Si `nombre` es un submódulo (`comun.modelo`) y el paquete padre ya está importado, el atributo del padre
      también pasa a ser `impl`.

    Devuelve `impl`."""
    nombres = tuple(nombres or ())
    reemplaza = frozenset(reemplaza or ())
    if nombres and extras is None:
        raise ExtensionError(f"fachada {nombre}: hay nombres de extras y no hay de dónde sacarlos")
    propios = vars(impl)
    for n in nombres:
        if not hasattr(extras, n):
            raise ExtensionError(f"fachada {nombre}: la casa no define el extra {n}")
        if n in propios and propios[n] is not getattr(extras, n) and n not in reemplaza:
            raise ExtensionError(f"fachada {nombre}: el extra {n} pisaría un nombre del componente "
                                 "(si es a propósito, va en reemplaza=)")
    for n in nombres:
        setattr(impl, n, getattr(extras, n))
    if doc is not None:
        impl.__doc__ = doc
    sys.modules[nombre] = impl
    padre, _, hoja = nombre.rpartition(".")
    if padre and padre in sys.modules:
        setattr(sys.modules[padre], hoja, impl)
    return impl
