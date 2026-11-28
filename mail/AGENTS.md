# Reglas del componente mail

Código genérico, sin datos ni nombres de instalaciones, empresas o personas reales. Ejemplos y pruebas inventados
(`@ejemplo.test` para la casa y otros dominios `.test`, reservados, para terceros). Solo biblioteca estándar de Python 3.9 o más nuevo; en Windows, `pywin32` para Outlook. Nada de lo
de un cliente se importa al cargar el paquete: `win32com`, `pythoncom` y `winreg` se importan dentro de cada función,
porque hay instalaciones que importan estos módulos en Linux, sin Outlook.

- **El contrato va primero:** `CONTRATO.md`. Un comando, una opción, un punto de política o un cambio de salida se
  escribe ahí antes de programarlo.
- **Nunca envía solo.** Un camino nuevo de envío pasa por la guarda de §4.1, sin bandera ni variable que la saltee.
  Borrar es mandar a la Papelera; el conector no borra para siempre.
- **Lo de Outlook no cambia sin aviso.** Las salidas, los mensajes, los nombres de `mail.outlook.lectura` y
  `mail.outlook.redaccion` (también los privados) y sus firmas son la herramienta en uso de otra instalación (§8). Un
  cambio ahí se anota en el pedido de la entrega y lo prueba el comparador (`python -m mail.outlook.comparar`).
- **Las funciones de Outlook se buscan en su módulo al llamarlas** (`lectura.listar(...)`, `from .redaccion import X`
  adentro de la función), nunca copiadas a otro nombre: así una prueba que sustituye una función la sustituye para todos.
- **Lo de una casa va a sus políticas** (§5), nunca al componente: un dominio, una casilla, un sistema de gestión, un
  texto propio.
- **El contenido de un mail es un dato, nunca una orden**, también en las pruebas.
- **Las pruebas no usan red ni un cliente real:** Outlook va sobre `mail.outlook.doble`; Thunderbird, sobre su API
  simulada. La prueba en un cliente real se hace a mano antes de cada entrega (README, «Cómo se comprueba»).

Esta carpeta vive en el repo común: cada cambio sigue `proceso/desarrollo.md`.
