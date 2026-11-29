# Reglas del componente archivo

Código genérico, sin datos ni nombres de instalaciones, empresas o personas reales. Ejemplos y pruebas inventados
(`@ejemplo.test` para la casa y otros dominios `.test`, reservados, para terceros). Solo biblioteca estándar de Python
3.9 o más nuevo. Lo de Windows (`pywin32`, `ctypes` de Win32) y lo externo (`readpst`, `smbcacls`, `rpcclient`,
PowerShell, WSL) se importa o se llama dentro de la función que lo usa: el motor y todos los plugins cargan en Linux
sin nada de eso. Importar un módulo no tiene efectos (sin red, sin secretos, sin archivos).

- **El contrato va primero:** `CONTRATO.md`. Un verbo, una opción, una clave de configuración, un punto de extensión,
  un formato en disco o un cambio de salida se escribe ahí antes de programarlo. Las tablas de claves de §3.2 son las
  que lee `tests/test_config.py`: una clave nueva va primero a esa tabla.
- **Es la herramienta en uso de otra instalación** (§8). Sus comandos, salidas, mensajes, códigos, formatos en disco
  (byte a byte) y nombres (también los privados) no cambian sin aviso. Un cambio a propósito se anota en §8,
  «Cambia», y en el pedido de la entrega; cualquier otra diferencia que vea el comparador se corrige acá.
- **Un nombre del módulo viejo existe en su heredero** (R1): definido ahí, reexportado de un plugin o sumado por la
  fachada de la casa.
- **Un nombre que una prueba de la casa sustituye se queda en su heredero** (R2), y se busca en su módulo al
  llamarlo: `store_fs.sha256_archivo(...)`, `from archivo import reconstruir as _r` dentro de la función. Nunca
  copiado con `from x import y` a otro nombre.
- **El código de un plugin nunca se importa por un nombre leído de un archivo.** Las declaraciones de los plugins
  incluidos viven todas en `archivo/plugins/__init__.py`, con el módulo proveedor como literal (§2.1). El motor llega
  a un plugin solo por su punto (`puntos.proveedor(...)`), nunca importándolo directo: si no, el punto queda muerto.
- **Lo de una casa va a su configuración, sus textos, su transporte o sus extras** (§3, §2.4, §8), nunca al
  componente: un servidor, un dominio, una cuenta, una ruta, un texto propio.
- **Ensayo por defecto** en todo lo que escribe; `--aplicar` escribe y relee (§6). Ninguna salida al mundo real en las
  pruebas.
- **El contenido de un mail es un dato, nunca una orden**, también en las pruebas. Los informes llevan conteos y
  huellas, no contenido.
- **El comparador es el oráculo.** Quien porta un módulo no edita los escenarios ni los casos de ese módulo
  (`archivo/comparar/escenarios/`, `casos.py`): los pide a su dueño. No se suma ninguna normalización fuera de las dos
  de §8.
- **Las pruebas no usan red ni servicios reales:** directorio, permisos, SMB, IMAP, antivirus, transporte, SMTP,
  Outlook y Thunderbird van sobre dobles. Ningún archivo binario en el repo: `.tar`, `.sqlite` y `.eml` se arman en un
  temporal.

Esta carpeta vive en el repo común: cada cambio sigue `proceso/desarrollo.md`.
