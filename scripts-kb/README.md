# scripts-kb · correr los workflows del KB desde el chat

Un bot que rutea libre por el KB no necesita un plugin por circuito: cada regla vive en el toolbelt y el workflow de su
repo. Le faltan pocas herramientas genéricas para correr esos scripts como los corre una persona en su PC. Este
componente las trae, como un plugin de instancia del motor. Mecanismo, sin negocio. El contrato está en `CONTRATO.md`.

| Herramienta | Qué hace | Interruptor | Estado |
|---|---|---|---|
| `script_ensayar` · `script_aplicar` | Corre un script del KB declarado en su `bot.json`, con la identidad de la persona; el efecto, tras la tarjeta. El script ve solo lo que declara: credenciales, dependencias, destinos de red y variables hacia la carpeta del turno | `ejecutor` | Probada contra el motor. **No se prende en producción** sin aislamiento de procesos en el motor (el ejecutor aislado de la 0.6.36, configurado) o un OK expreso |
| `script_lote` | Pasa tal cual los archivos del lote del bot (y su identidad `L000000`) al script de lotes del KB que declare el catálogo; el script arma, agrega, quita y cierra | `lote` | Probada contra el motor |
| sala personal de lotes | El trámite y su consumidor de lotes, con el nombre, la sala y el workflow de la configuración: al cerrar el lote, el turno recibe su identidad, cuántos archivos trae y lo que la persona dijo en él (notas y audios transcriptos), y los archivos los procesa `script_lote`. Reemplaza el consumo del lote de un plugin por circuito | `lote.sala` | Probada contra el motor |
| `script_pdf` | Adjunta en el chat privado el PDF que arma una operación con `entrega: "pdf"` | `pdf` | Probada contra el motor |
| `script_mail` | El mail que arma una operación con `entrega: "mail"`: texto completo, OK a esa versión, despacho del mismo `.eml` | `mail` | Probada contra el motor |
| `script_operacion` | Aplica uno o varios pasos del catálogo con UNA tarjeta y un solo OK; el aviso de «listo» dice cómo se corrige cada uno | `operacion` | Probada contra el motor |
| reloj de tareas | Corre por reloj los scripts aprobados, con la identidad de servicio del motor, y publica lo que dejan. El destino lo da la instancia: un flag reservado en la tarea no corre. Una tarea del baseline avisa en cualquier sala de flujo que el owner aprobó (dev.5), también una de solo avisos (motor `v0.6.44`) | `tareas` | Política probada; corre desde el motor `v0.6.36` (con uno anterior, no corre nada) |

Lo demás que un workflow necesita ya lo da el motor: el catálogo (`toolbelt_read` / `toolbelt_write`), Odoo con tarjeta,
el fileserver, el archivo de correo, los generadores, el mail libre y guardar en el KB.

## Instalar

1. Copiar `plugin/scripts_kb/` a `PLUGINS_DIR` (solo lectura) y habilitar el grupo `scripts_kb` en el perfil.
2. Copiar `ejemplo/scripts_kb.json` a `FUNCIONES_CONFIG_DIR` (todo apagado) y prender solo lo que se use. La sala de
   lotes (`lote.sala`) se registra al arrancar: un cambio pide reiniciar el bot. Si la instancia retira un plugin por
   circuito que atendía una sala personal, `lote.sala.tramite` lleva el mismo nombre de trámite y el plugin se retira
   antes (con los dos, gana el primero que lo registra y el otro lo deja en el log).
3. Sumar al catálogo (`toolbelt.json`) las operaciones con sus claves (`ejemplo/toolbelt.json`).
4. Los toolbelts que corran por el ejecutor llevan su `bot.json` (`ejemplo/bot.json`).

Probado con el motor `v0.6.36` (candidata, commit `4a48ab0907087cf46ec1ede4dd9341476466729e`, corrida del 261129: `tests/` 130 en verde,
`tests_motor/` 30 en verde y 1 salteada). Pide la `v0.6.36`.

**Qué ve un script.** Con el ejecutor aislado del motor (`SCRIPTS_SOCKET`), un script del KB ve su repo y sus
dependencias de solo lectura, la carpeta del turno y solo lo que declara su `bot.json` (o la operación del catálogo, o la
aprobación de una tarea): `credenciales`, `dependencias`, `destinos` y `entorno` (CONTRATO.md §2). `HOME` y `TMPDIR`
son propios de cada corrida. No ve los secretos del bot ni el workspace de nadie, ni sale a la red salvo a sus destinos.
Lo que haga en Odoo lo limitan los permisos del usuario con que corre. Sin el ejecutor configurado, el motor no corre
ningún script del KB, salvo `SCRIPTS_SIN_AISLAR=1` (una instancia de prueba que los corre dentro del bot, a sabiendas).

**Un solo OK por flujo.** La tarjeta de cada escritura es el único OK: el agente no pide un «ok» en el chat antes
de llamar la herramienta (lo dicen sus descripciones). Varios actos de un pedido van en una sola llamada a
`script_operacion`. El mail tiene su OK en el texto completo; el lote y el ensayo no piden OK. Ninguna escritura va
sin tarjeta. Lo que se puede corregir lo declara el catálogo y el aviso de «listo» lo dice; una corrección se
muestra de nuevo en su tarjeta y lleva su propio OK (CONTRATO.md §7).

## Dónde está cada cosa

- `plugin/scripts_kb/contrato.py` — política del ejecutor (qué es un script del KB, argumentos, contrato, huella,
  tarjeta, rutas). Pura.
- `plugin/scripts_kb/catalogo.py` — lectura y validación de una operación del catálogo, con su flag de aplicar y su corrección. Pura.
- `plugin/scripts_kb/tareas.py` — política de las tareas de fondo. Pura.
- `plugin/scripts_kb/sala.py` — la sala personal de lotes: su configuración (pura) y el cierre del lote.
- `plugin/scripts_kb/ejecutor.py`, `operaciones.py`, `lote.py`, `fondo.py` — las herramientas.
- `plugin/scripts_kb/motor.py` — **la costura**: cada llamada al motor, con su evidencia.

## Pruebas

```sh
MOTOR_REPO=<clon de motor-chat> MOTOR_REF=v0.6.36 PYTHON=<python con requirements.txt del motor> bash scripts/test.sh
```

Primero `tests/` (política, herramientas y catálogo, sin motor, en cualquier sistema:
`python -m unittest discover -s tests -p "test_*.py"`). Después arma una copia del motor con `git archive` de esa ref,
revisa el árbol con su compuerta de identificadores y corre `tests_motor/` adentro: el paquete por el cargador real sin
`plugins.FALLOS`, sus tools y marcas, la tarjeta y la huella que consume, el ejecutor con `--aplicar` y `--apply`, el
lote desde la base real de lotes (sin normalizar), el PDF entregado, el mail despachado con el OK, varios pasos con una tarjeta y su
corrección, también por la cola de pendientes del motor, la sala de lotes registrada y su cierre, y las tareas con la
identidad de servicio (con un motor sin ella, que rehúsan). Esa parte corre en Linux, con las dependencias del motor.
