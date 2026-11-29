"""archivo_fijo: el proveedor de `archivo.directorio/1` de una instalación sin grupos que administrar (CONTRATO §2.3,
§7).

El padrón congelado alcanza: quién lee cada cosa se decide con él (`nucleo.modelo`) y los permisos del servidor de
archivos los pone otro (o nadie). `administra_grupos` es `False`, las capacidades son vacías y `grupos ensayo` y
`grupos aplicar` salen con `NoAplica`, código 3.

Importarlo no tiene efectos.
"""

nombre = "archivo_fijo"
administra_grupos = False
capacidades = frozenset()
