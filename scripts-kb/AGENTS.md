# Reglas del componente scripts-kb

Código genérico, sin datos ni nombres de instalaciones, empresas, circuitos o personas reales. Ejemplos y pruebas
exclusivamente inventados. Sin secretos en archivos, logs o commits. No registra efectos al importarse: declara
`PLUGINS` y registra el plugin de correo en `activar`, dentro del cargador transaccional del motor.

El contrato precede a los cambios: `CONTRATO.md`. Toda llamada al motor pasa por `plugin/scripts_kb/motor.py`, con su
evidencia (PÚBLICA, VISTA o ESPERA AL MOTOR). No se modifica el motor desde este componente: lo que falta va como pedido.
Las pruebas contra el motor usan `git archive` de una ref exacta, entorno aislado y el cargador real.

Invariantes que no se aflojan sin el OK del dueño escrito en el pedido:
- El ejecutor por contrato (`script_ensayar`, `script_aplicar`) nace apagado y no se prende en producción sin el
  aislamiento de procesos de los scripts en el motor o un OK expreso de quien opera el bot.
- Ninguna escritura va sin tarjeta, y la tarjeta es el único OK del flujo: muestra entero lo que se va a hacer y la
  herramienta no supone un «ok» previo en el chat. Una corrección se muestra de nuevo y lleva su
  propio OK. Lo que sale de la casa no declara corrección.
- Un mail sale solo por el circuito de mail del motor, con el texto completo y el OK de la persona a esa versión.

Todo en verde antes de entregar (`scripts/test.sh`). Esta carpeta vive en el repo común: cada cambio sigue
`proceso/desarrollo.md`.
