"""Huellas y utilidades de librería estables de Outlook (CONTRATO §7.1), con un solo nombre para importar.

Las funciones siguen definidas en `mail.outlook.lectura`, donde siempre estuvieron: este módulo solo las reexporta.
Así `lectura` no importa ningún archivo nuevo y la parte de Outlook se carga con los mismos archivos de siempre.
Sustituir `lectura.asunto_sha1` hace efecto adentro de `lectura`, pero no cambia lo que importó este módulo.
"""
from .outlook.lectura import (CARPETAS_POR_DEFECTO, asunto_sha1, desmontar_pst, huella_cuerpo,  # noqa: F401
                              outlook_pids, store_por_archivo)

__all__ = ["asunto_sha1", "huella_cuerpo", "outlook_pids", "store_por_archivo", "desmontar_pst",
           "CARPETAS_POR_DEFECTO"]
