"""Proveedor `eml` de `archivo.destino/1` (CONTRATO §2.3): el árbol `.eml` solo.

`reconstruir arbol` deja el árbol en disco y eso es la restauración: no hay cliente al que subirlo ni huellas que
tomarle. Sin `restaurar` ni `huellas` (`capacidades` vacías), sin verbos propios, y `origen_huellas = ""`: `comparar`
anda solo con `--huellas` de archivo y `aprobar` sale con `NoAplica` (código 3).

Es el destino por defecto (`proveedores.destino`). Importar este módulo no tiene efectos.
"""
nombre = "eml"
origen_huellas = ""
capacidades = frozenset()
verbos = {}
