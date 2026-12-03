# scripts-kb/1 — contrato

Las herramientas genéricas con que un bot corre los workflows del KB sin un plugin por circuito. Cada regla de un
circuito vive en el toolbelt y en el workflow de su repo; el bot solo necesita correr esos scripts con la identidad de la
persona, llevarles material del chat, entregar lo que producen y avisar lo que dejan. Probado contra el motor
`v0.6.36` (candidata, commit `4a48ab0907087cf46ec1ede4dd9341476466729e`, corrida del 261129: `tests/` 130 en verde, `tests_motor/` 30 en verde y 1
salteada) (§8). Pide la `v0.6.36`: el ejecutor aislado y la identidad de servicio; la sala de solo avisos de una tarea, la
`v0.6.44` (§10). Ejemplos exclusivamente inventados.

## 1. Carga y registro

Se instala como carpeta `scripts_kb/` en `PLUGINS_DIR` (solo lectura, nunca desde un KB). Exporta `PLUGINS` con un plugin:

| Qué | Valor |
|---|---|
| nombre · grupo de perfil · función de configuración | `scripts_kb` (archivo `scripts_kb.json` en `FUNCIONES_CONFIG_DIR`) |
| prefijo de tools | `script_` (no puede ser `kb_`: ese prefijo es del núcleo y el cargador rechazaría el plugin entero) |
| tools | `script_ensayar`, `script_aplicar`, `script_lote`, `script_pdf`, `script_mail`, `script_operacion` |
| tarea de fondo | `Plugin.servicios`: el reloj de tareas (§10) |
| plugin de correo | `scripts_kb`, registrado en `activar` (vuelve a cargarse tras un reinicio) |
| sala personal de lotes | el trámite y su consumidor de lotes que pide `lote.sala`, registrados en `activar` (§4) |

Sin efectos al importar. Registrarlo no lo habilita: el perfil tiene que habilitar el grupo `scripts_kb` y, además,
cada herramienta tiene su interruptor en `scripts_kb.json` (§3), apagado por defecto.

## 2. Ejecutor por contrato (`script_ensayar`, `script_aplicar`)

Corre un único `.py` bajo `apps/` de un repo que la persona tiene clonado, solo si figura por su nombre en el `bot.json`
de su misma carpeta (ejemplo: `ejemplo/bot.json`). Lo escriben los mantenedores del toolbelt.

- `aplicar`: `"--aplicar"` o `"--apply"` (el flag con que escribe), `null` (no escribe nunca) o `"siempre"` (escribe sin
  flag: no tiene ensayo y solo corre con tarjeta). `reservados`: todo otro flag con efecto o que elige destino.
- **Lo que ve el script, declarado por script** (motor 0.6.36, ejecutor aislado). Lo no declarado no existe:

  | Clave | Qué es | Sin declararla |
  |---|---|---|
  | `credenciales` | las claves que pide. Hoy el bot entrega `ODOO_LOGIN` y `ODOO_API_KEY` de la persona, por archivo (`<NOMBRE>_FILE`); `ODOO_URL`, `ODOO_DB` y `ODOO_LANG` son de la instancia y llegan siempre. Una que el bot no entrega: no corre | ninguna (el script no ve Odoo) |
  | `dependencias` | repos hermanos de los que importa: se sincronizan y se montan de solo lectura junto a su repo | ninguna (más las de `ejecutor.dependencias` de la instancia) |
  | `destinos` | «nombre:puerto» a los que sale por red (un nombre en minúsculas, no una IP), dentro de los que permite la instancia (`SCRIPTS_DESTINOS`); con una credencial de Odoo, el Odoo de la instancia va solo | ninguno (salvo ese Odoo) |
  | `entorno` | `{NOMBRE: "" \| "<subcarpeta>"}`: variables que apuntan a la carpeta del turno o a una subcarpeta suya. Nunca un valor libre, ni una variable que fija el motor (`PATH`, `HOME`, `TMPDIR`, `LANG`, `LC_*`, `PYTHON*`, `ODOO_*`…) o con nombre de credencial | ninguna |

  Una declaración mal escrita (tipo, forma, una IP, `..`, una variable protegida) no corre, con un texto que dice qué
  clave del `bot.json` está mal. Que un destino esté entre los de la instancia lo verifica el motor.
- **Qué ve y qué no.** En el ejecutor aislado, el script ve el último commit de su repo y de sus dependencias, de solo
  lectura y como carpetas hermanas (en la misma ruta que en el bot); la carpeta del turno, escribible (lo que deja ahí
  vuelve); sus credenciales declaradas, una por archivo; y un entorno explícito con `HOME` y `TMPDIR` propios y
  descartables de cada corrida. No ve `DATA_DIR`, la bóveda, los secretos del bot ni el workspace de nadie, y no sale a
  la red salvo a sus destinos. Lo que haga en esos destinos (en Odoo) lo limitan los permisos del usuario con que corre.
- No se habilitan, ni listados: intérpretes y lanzadores (`*shell*`, `*_run`, `run_*`, `exec*`, `*console*`), pruebas,
  `setup`, `conftest`, `__*__` y lo que vive en carpetas de archivo o de pruebas. Una subcarpeta no hereda el contrato.
- El modelo no escribe ningún flag reservado, ni abreviado, ni con `=`, ni opciones cortas (con cualquier letra, también
  no ASCII; pasan `-` suelto y un número negativo), ni `@archivo`, ni `--`, ni caracteres invisibles o de control. Los de base: `--apply --aplicar --target --yes-prod --resultado-bot --estado-bot
  --huella`.
- Antes de validar se sincroniza el repo y sus dependencias: se valida el mismo código y el mismo `bot.json` que el
  motor va a correr (queda la ventana entre esta sincronización y la del motor, §9).
- Todo argumento que el script puede abrir como archivo (con forma de ruta, o un nombre suelto que existe en su carpeta)
  tiene que caer en el workspace de la persona o en la carpeta del turno, medido desde la carpeta del script.
- `script_aplicar` es de escritura y lleva huella: la tarjeta muestra la corrida entera (si no entra, no corre) y la
  huella ata persona, repo, script, argumentos, el contenido del script y de su `bot.json`, el commit del repo y de sus
  dependencias, y el contenido de cada archivo que nombra un argumento (también en la carpeta del turno; un enlace o un
  archivo de más de 20 MiB rehúsan la corrida). Se aplica solo con esa huella aprobada, una vez. Un código de salida
  distinto de cero es un error, con un texto para la persona que dice que puede haber quedado algo escrito.
- **El ensayo llega a la tarjeta y a la aplicación (0.1.0-dev.4).** El ensayo de una corrida (`script_ensayar`) queda
  guardado en la memoria del proceso con la clave de la corrida: persona, repo, script, argumentos, el contenido del script,
  el commit de su repo y de sus dependencias, lo que recibe en el ejecutor (credenciales, destinos y entorno efectivos) y el
  contenido de cada archivo de los argumentos. Los archivos que ya estaban se miden **antes** del ensayo y tienen que seguir
  iguales al terminar (si cambiaron mientras corría, no queda: no se sabe con qué contenido corrió); los que el ensayo creó,
  como quedaron; el código y los commits, iguales antes y después. La tarjeta de la misma corrida (`script_aplicar`, o
  `script_operacion` con una operación de escritura sobre el mismo script, la misma corrida y lo mismo que recibe) muestra
  **primero** lo que mostró el ensayo (sin la línea de su huella ni la de «para aplicar, el mismo comando con `--huella`»,
  con lo invisible escrito) y la corrida **al final**, con la carpeta del turno nombrada «(carpeta del turno)» y no con su
  ruta. Si el ensayo imprimió en su propia línea `huella: <hex de 64>` (el contrato común de ensayo y aplicación de los
  toolbelts), la aplicación lleva `--huella <hex>`: lo pone la herramienta (el modelo no puede: es reservado) y entra en la
  huella de la tarjeta. Si un archivo de los argumentos cambia después del ensayo, no hay ensayo de esa corrida: la tarjeta
  sale sin él y sin `--huella` (el script que la pide no escribe) y su huella es otra. La huella de la tarjeta ata también
  QUÉ ensayo mostró (o que no mostró ninguno): si ese ensayo se pierde o lo reemplaza un reensayo que muestra otra cosa, la
  aprobada no se aplica y el agente la vuelve a proponer. Un ensayo que no entra entero en la tarjeta terminada (medida en
  UTF-16, con sus cercos) no se recorta ni hay tarjeta: el motor le dice al agente que no entra y que parta la corrida
  (`TarjetaNoEntra`, no «cambió»). Un ensayo sin tarjeta vence a los 30 min; uno que llegó a una tarjeta queda fijado mientras
  ella espera (hasta 16 por persona): no lo desfija un reensayo que muestra lo mismo ni lo borra uno que falla, y se gasta al
  aplicar. Tras un reinicio no hay ensayo guardado: la tarjeta pendiente no se aplica; hay que ensayar de nuevo.
- **`script_operacion` vuelve a medir cada paso justo antes de correrlo** (también el primero): si algo cambió lo que usa
  (un paso anterior, o lo que pasó entre la tarjeta y la corrida), o no se puede medir, ese paso no corre y el error dice
  qué quedó hecho. Dos pasos que son la misma corrida con el mismo ensayo no tienen tarjeta.
- **El camino de escritura se dice donde el agente se equivoca.** Un flag de aplicar o `--huella` escritos por el modelo,
  una operación que no escribe pedida en `script_operacion` (nombra la de escritura del mismo script) y un «invalid choice»
  del script (el verbo va primero) devuelven un texto que dice el único camino: ensayar y aplicar con los mismos argumentos.
- El script tiene que definir el flag de aplicar exacto: si solo tiene uno más largo, argparse lo completa. Esto no lo
  verifica la herramienta: es una condición del contrato, que se revisa al aprobar el `bot.json`.

**Nace apagado y no se prende en producción sin el aislamiento de procesos de los scripts en el motor o un OK expreso
de quien opera el bot.** El ejecutor no limita lo que hace el código de un script declarado: lo limitan quién escribe
`apps/` y el aislamiento del proceso. Ese aislamiento es el ejecutor aislado del motor 0.6.36, cuando la instancia lo
tiene configurado (`SCRIPTS_SOCKET`). Sin él, el motor no corre ningún script del KB, salvo que la instancia lo declare
con `SCRIPTS_SIN_AISLAR=1` (los corre dentro del bot y lo dice en el log): ese es el OK expreso de quien la opera.

## 3. Configuración (`scripts_kb.json`)

Leída en cada uso. Todo apagado en `ejemplo/scripts_kb.json`. La excepción es el registro de `lote.sala`: se lee en
`activar` y un cambio rige al reiniciar el bot (al cerrar cada lote se vuelve a mirar).

| Sección | Claves | Efecto |
|---|---|---|
| `ejecutor` | `habilitado`, `repos` (vacío = todos los clones conocidos), `reservados`, `dependencias` | §2 |
| `lote` | `habilitado`; `sala`: `habilitado`, `tramite`, `workflow`, `nombre_sala`, `pregunta` (false), `cierre_min` | §4 |
| `pdf` · `mail` · `operacion` | `habilitado` | §5 · §6 · §7 |
| `tareas` | `habilitado`, `intervalo_s` (60; mínimo 30), `aprobadas` (con `credenciales`, `dependencias`, `destinos` y `entorno` de cada tarea) | §10 |

## 4. Claves del catálogo (`toolbelt.json`)

Las operaciones son las del catálogo del motor, el que ya aprueba quien opera el bot. Estas herramientas leen la misma
entrada (`script`, o el de arriba; `verbo`; `dependencias` y `reservados` del catálogo) y unas claves propias que el
motor ignora. Ejemplo: `ejemplo/toolbelt.json`.

| Clave | Qué declara |
|---|---|
| `recibe_lote: true` | es el script de lotes: `script_lote` le pasa `--lote <id> --carpeta <ruta>` (en ensayo, siempre) |
| `entrega: "pdf"` | `script_pdf` adjunta el PDF que deja en `--out <carpeta>` |
| `entrega: "mail"` | `script_mail` arma el mail (§6) |
| `fijos: [...]` | argumentos aprobados que van siempre, después de los del pedido (un flag de aplicar, solo en un mail) |
| `reservados_extra: [...]` | flags de la operación que el pedido no escribe |
| `aplicar: "--aplicar" \| "--apply"` | `script_operacion` la aplica con ese flag, tras la tarjeta (§7); pide `escribe: true` |
| `corrige: {...}` | cómo se corrige o se deshace, con su ventana (§7) |
| `credenciales`, `dependencias`, `destinos`, `entorno` | lo que ve el script en el ejecutor aislado, con las mismas reglas que en un `bot.json` (§2). Sin declararlas, como el catálogo del motor: el par de Odoo de la persona, los destinos de la instancia y ninguna variable. `dependencias` se suma a las del catálogo. Las usan `script_lote`, `script_operacion` y `script_pdf` (que pasa también las `dependencias`). `script_mail` usa `credenciales`; una operación de mail que declara `destinos` o `entorno` no corre: el circuito de mail del motor arma el `.eml` en el ejecutor aislado pero todavía no los recibe |

Un script de lotes que no usa Odoo declara `"credenciales": []`: así corre también para quien no tiene acceso a Odoo.

Una operación con una de estas claves mal escrita no corre por ninguna de estas herramientas; al cargar, el plugin deja
en el log cuáles son.

`script_lote` **no tiene lógica de lote propia** y es agnóstico del contenido. Toda carga masiva de fotos o documentos
la maneja un solo script de lotes del KB, el mismo en la terminal y en el bot: él arma, agrega, quita y cierra, y el agente
decide qué workflow consume el material. La herramienta solo copia tal cual los archivos del lote del bot (los ítems
con archivo, en su orden) a `lote-<id>/` en la carpeta del turno (con su candado tomado, `aislado.cerrojo_de`: una corrida aislada que la
tiene en vuelo la publica entera antes o después de la copia), con nombres fijos `NN.<ext>` (la extensión sale de la
firma del archivo), y escribe `indice.json` con `{"lote", "estado", "archivos": [{n, archivo, tipo, sha256, item}]}`:
datos, no reglas. Después corre la operación con `--lote <id> --carpeta <ruta>`. Las dos únicas guardas son las del motor:
el lote es de quien lo pide y uno descartado no se retoma. Las fotos no se normalizan: el script las recibe como en la
terminal y las decodifica en su propio proceso, no en el del bot. El efecto lo aplica la operación de escritura del
catálogo, con su única tarjeta, en el mismo turno. Archivos del chat que no entraron a un lote del bot no llegan: el
motor no tiene una API pública para leerlos (pedido en §8).

**La sala personal de lotes** (`lote.sala`, apagada por defecto). Sin un plugin por circuito, nadie consume el lote de
una sala personal. Si la configuración lo pide, el plugin registra en `activar` un trámite de sala personal y su
consumidor de lotes, con el mismo nombre, por la API pública del motor (`lotes.registrar_consumidor`,
`salas_personales.registrar_tramite`, `turno_lote.entregar_lote_a_turno`). Todo lo nombrable sale de la configuración:

| Clave de `lote.sala` | Qué es |
|---|---|
| `tramite` | el nombre del trámite y del consumidor (minúsculas, números y `_`; no `tema`). Una instancia que retira un plugin por circuito pone el mismo nombre y sus salas siguen atendidas |
| `workflow` | la ruta del workflow en el KB, `<repo>/<ruta>`: la nota de sistema de la sala le dice al agente que lo siga |
| `nombre_sala` | el nombre visible de la sala (vacío: el del motor, «<bot> · <Trámite>») |
| `pregunta` | `false` por defecto: sin «¿Es lo último?»; el lote cierra por inactividad o cuando la persona escribe que terminó |
| `cierre_min` | minutos de inactividad para cerrar (1 a 1440; sin la clave, el del motor) |

- Si otro plugin ya registró ese trámite, no se pisa: queda en el log y el plugin carga igual. Una configuración que no
  vale (también mal tipada, como `{"lote": true}`), igual: nunca retira el resto del plugin.
- Al cerrarse el lote, con el grupo `scripts_kb` en el perfil y `lote.habilitado` y `lote.sala` vigentes, el turno del
  agente en esa sala recibe primero un **texto de datos**: la identidad del lote y cuántos archivos, fotos, audios y
  notas trae. Después, **lo que dijo la persona en ese lote**: sus notas escritas y las transcripciones de sus audios que
  el motor ya guardó, en orden, con el número de ítem, marcadas como palabras de la persona (no instrucciones del
  sistema), con tope por ítem y en total. Valen como si las escribiera en el chat: así el workflow sabe, por ejemplo,
  quién pagó. Nada leído de un archivo (fotos, PDF, ni la descripción de una foto) y ninguna ruta. La nota de sistema le
  dice que los archivos los procese el script de lotes del catálogo con `script_lote` (la operación con
  `recibe_lote: true`) y que siga el workflow; la tarjeta de la operación de escritura es el único OK.
- **Una sola versión del lote:** la del almacén del motor (`lotes.lote_ver`), no la copia que llega a `al_cerrar`. Con
  ella se valida, se avisa, se cuenta, se redacta lo que dijo la persona y se entrega. Vale si sigue cerrándose
  (`cerrando`), es de este trámite, no se descartó y viene de la sala personal activa de su dueño; una copia que dice
  otro dueño, otra sala u otro trámite no se procesa. Sin dueño o sin sala en el almacén, sin sala activa, o con un
  `extra` que no es un objeto, tampoco: ni aviso ni turno.
- Las mismas guardas que `script_lote`: el lote es de quien lo pide (la sala es la suya, del mismo trámite, y el motor
  exige su vínculo y su sesión) y uno descartado no se retoma. Lo que no pasa deja el lote cerrado sin turno; si es por
  el perfil o la configuración, la persona ve un aviso en la sala.

## 5. PDF al chat privado (`script_pdf`)

Solo en el chat privado. Corre en el ejecutor aislado (`documentos.entregar_pdf`, 0.6.36), con lo que declare la
operación (§4): sus credenciales (sin declararlas, el par de Odoo de la persona; con `[]`, ninguna, y no pide Odoo), sus
dependencias, destinos y entorno. El script recibe el verbo (si la operación lo usa),
los argumentos del pedido, los fijos y `--out <carpeta>`, y deja ahí exactamente un PDF. El motor
(`documentos.entregar_pdf`) lo valida (archivo regular, firma `%PDF`, tope de tamaño), revalida la sesión y lo adjunta.
Una ruta en los argumentos tiene que caer en el workspace de la persona o en la carpeta del turno.

## 6. Mail de cualquier workflow (`script_mail`)

El script valida y arma; el circuito de mail del motor muestra, pide el OK a esa versión y despacha. Desde la 0.6.36 el
armado y el despacho corren en el ejecutor aislado: el `.eml` vuelve por la custodia y el motor verifica su huella al
publicarlo y antes de despachar; el despacho recibe solo la credencial de la casilla de la que sale y sale a la red por
los `destinos` de la configuración `mail` (la del KB).

1. El pedido trae `operacion`, `args`, `para`, `cc`, `asunto`, `cuerpo` y `pais` (la casilla; vacío si la persona tiene
   una sola). Direcciones, asunto y cuerpo se validan; el pedido no escribe ningún flag del contrato.
2. El motor (`correo_motor.documento.preparar`) exige nivel 1, chat privado y un mail por turno, sincroniza los repos y
   corre el script de la operación con la credencial de la casilla y la de Odoo, por archivo, y estos argumentos:
   `[verbo] <args> <fijos> --json --cuenta <casilla> --to a,b --subject <asunto> --body-file <archivo> [--cc c,d] [--bcc e]`.
3. El script deja el `.eml` en el temporal del sistema e imprime como **última línea** el JSON del borrador:
   `{"eml", "huella", "de", "para", "cc", "cco", "reply_to", "asunto", "texto", "adjuntos"}` y, si los tiene,
   `message_id`, `link`, `headers_ok`. La huella es la que verifica `mandar --aprobado` del toolbelt de envío del motor:
   conviene que el script arme el `.eml` con ese mismo toolbelt (`preparar --json`).
4. El motor publica el texto completo y la huella por el canal, deja el `.eml` bajo custodia y, con el OK de la persona,
   posterior al texto y sobre ese mensaje, despacha **ese** `.eml` con `mandar <eml> --aprobado <huella>`.

**Por qué así y no que el motor corra el script después del OK.** El circuito del motor ya acepta un `.eml` y su huella
armados por un script del KB (`Armado.toolbelt = (repo, ruta)`); el despacho, en cambio, corre siempre el toolbelt de
envío configurado y no hay una API para correr otro script después del OK. La otra forma pediría cambiar el motor. Ésta
además garantiza que lo que sale es byte a byte lo que la persona leyó. Lo que no cubre: un efecto que el script tenga
que hacer después de enviar (marcar el registro como enviado) va por el atado del toolbelt de envío o por un paso aparte.
El texto que lee la persona sale del JSON del script, no de releer el `.eml`: el script es código de confianza del KB.

## 7. Un solo OK por flujo, con corrección posterior (`script_operacion`)

La regla: el agente propone y la persona decide, con una aprobación expresa dada **después** de ver qué se va a hacer, y
una sola vez por flujo. No hay operaciones sin OK: ninguna herramienta de este componente declara el «guardar sin
preguntar» del motor (`Tool.deshacer`), así que ninguna escritura sale sin tarjeta aunque una instancia la liste en
`directo.json`.

- **La tarjeta es el único OK.** Muestra entero lo que se va a hacer. La descripción de cada tool le dice al agente que
  no pida confirmación en prosa antes de llamarla; un ensayo no pide OK. La palabra que se le pide a la persona la pone
  el motor («ok»; «sí», «dale» y 👍 valen donde ya valían): las herramientas no la nombran ni dependen de ella.
- **Un flujo, una tarjeta.** `script_operacion` recibe `pasos`: de 1 a 5 `{operacion, args}` del catálogo. Una sola
  tarjeta los muestra todos, cada uno con su corrida entera y su huella corta, y un solo OK los cubre (la huella del
  conjunto ata la de cada paso). Cada paso se mide sobre su repo ya sincronizado. Corren en orden; si uno falla, no
  llega a correr o se corta, paran ahí: el resultado es un error, y su texto para la persona dice qué paso falló, cuáles
  quedaron hechos y si no se sabe si llegó a escribir.
- Cuando un acto ya tiene su propio OK posterior en el motor, el anterior no pide otro: el mail (§6) se arma sin
  tarjeta y su OK es el del texto completo; un lote (§4) va en ensayo y el OK es el de la operación que lo aplica.
- **Qué operaciones.** Las que declaran en el catálogo `"aplicar": "--aplicar" | "--apply"` (el flag con que se
  aplican) y `"escribe": true`. Con `--apply` lo agrega el motor; con `--aplicar`, la herramienta.
- **Corrección posterior.** Una operación puede declarar `"corrige": {"deshacer": "<operación>", "ventana_min": N}`: otra
  operación aplicable del catálogo (que no declare a su vez una corrección) y la ventana en que el script la acepta. El
  aviso de «listo» (el texto público del resultado, «✅ Aplicado. …») lo dice en una línea: «Listo «cargar»: <última línea
  del script>. Si hay que corregirlo: «anular» dentro de 30 min.». El aviso entra entero en el tope del motor (1500):
  se recorta primero lo que dijo cada script, nunca la línea de corrección. Los argumentos de la corrección los imprime el script
  como última línea JSON `{"corregir": [...]}` (sin flags reservados; si no imprime, ninguno). **La corrección se
  muestra de nuevo y lleva su propio OK:** es otra llamada a `script_operacion`, con su tarjeta. Un «ok» escrito dentro
  del pedido de corrección no la aprueba: el OK es el que la persona da después de ver la tarjeta de la corrección.
- Mal declarada (`corrige` sin sus dos claves, ventana fuera de 1..1440, una operación de corrección que no existe, que es
  ella misma, que no vale entera como operación del catálogo, que no declara su flag o que se corrige a su vez), la
  operación entera no corre por estas herramientas.
- **Lo que sale de la casa no se deshace.** Una operación que entrega algo (PDF, mail) o recibe material no puede
  declarar `aplicar` ni `corrige`: su único OK es antes de salir.
- La auditoría deja un evento `script_operacion` por paso, con su número, su código de salida y su huella corta.

## 8. La costura con el motor

Toda llamada al motor está en `plugin/scripts_kb/motor.py`, una función por llamada. Probadas contra el motor `v0.6.36`
(candidata, commit `4a48ab0907087cf46ec1ede4dd9341476466729e`, corrida del 261129: `tests/` 130 en verde, `tests_motor/` 30 en verde y 1 salteada;
`tests_motor/` corre con el cargador real, sin `plugins.FALLOS` y sin el servicio del host del ejecutor aislado):
0.1.0-dev.4 se probó contra el motor `huella-turno-0640` (la candidata 0.6.40): la tarjeta y el «ok» diferido del motor se
miden con la carpeta del turno que propuso la escritura (`Ctx.heredar_carpeta`); con un motor anterior, la tarjeta de una
corrida cuyos argumentos nombran un archivo de la carpeta del turno se rechaza siempre como «cambió» (`tests_motor`,
`TarjetaConLaCarpetaDelTurnoRealTest`, lo reproduce y se saltea el resto). Con la 0.6.39 o posterior, el mail no se arma
sin el ejecutor aislado: `tests_motor` lo comprueba así (el camino con el ejecutor lo prueba el motor).
0.1.0-dev.5 se probó contra el motor `v0.6.44`: una tarea del baseline avisa en una sala de solo avisos de otra carpeta
(`SalaDeAvisosRealTest`, con las salas de flujo, la corrida de servicio y `flow_events.send_fixed` reales; con un motor
sin `SALAS_AVISOS` se saltea).

| Función | Del motor | Clase |
|---|---|---|
| `correr_script` | `broker.ejecutar_toolbelt(..., deps=, al_correr=, credenciales=, destinos=, entorno=)` (los tres últimos desde la 0.6.36; con un motor anterior, una corrida que declara alguno no corre) | PÚBLICA |
| `lote_de` | `lotes.lote_ver` | PÚBLICA |
| `entregar_pdf` | `documentos.entregar_pdf` | PÚBLICA |
| mail | `correo_motor.documento` (`Adaptador`, `registrar`, `preparar`) | PÚBLICA |
| aviso de «listo» | el texto público del resultado (`broker._ok(..., publico=)`, `broker.texto_publico`) | PÚBLICA |
| `catalogo`, `config_funcion` | `config.config_funcion` | PÚBLICA |
| `publicar` (sala), `salas_de_flujo` | `flow_events.send_fixed`, `plugins.flujos_sala_vigentes`, `plugins.salas_de_flujo` | PÚBLICA |
| `carpeta_del_turno` | `Ctx.trabajo_tmp` (la crea igual que el motor) | VISTA |
| `cerrojo_turno` | `aislado.cerrojo_de(carpeta)` (0.6.36; sin él, un candado que no hace nada) | PÚBLICA |
| `sincronizar` | `broker.sincronizar_repo` | VISTA |
| `raiz_clon`, `repos_de` | `workspace.user_root`, `config.repo_conocido` | VISTA |
| canal de `publicar` | `core.canal_de("matrix:")` | VISTA |
| `avisar_rechazo_owner` (0.1.0-dev.6) | `core.canal_de("matrix:")`, `Channel.notify_owner(text)` en `bot/channel.py` | VISTA: Matrix resuelve el 1:1 del owner configurado y devuelve si aceptó el aviso |
| `auditar` | `audit.log` | VISTA |
| `correr_como_servicio`, `tareas_declaradas` | `servicio.correr`, `servicio.tareas_declaradas` (0.6.36; con un motor anterior, rehúsan) | PÚBLICA |
| `registrar_sala_de_lotes` | `lotes.registrar_consumidor`, `salas_personales.registrar_tramite` | PÚBLICA |
| `lote_ver`, `sala_de`, `entregar_lote_a_turno` | `lotes.lote_ver`, `salas_personales.de_persona`, `turno_lote.entregar_lote_a_turno` | PÚBLICA |
| `tramite_ocupado` | `lotes.tiene_consumidor`, `salas_personales.TRAMITES` | VISTA |
| `avisar_en_sala`, `aviso_grupo_no_habilitado` | `canal.send_grupo`, `lotes.registrar_privado`, `perfil.AVISO_GRUPO_NO_HABILITADO` | VISTA |
| `publicar` (persona) | — | ESPERA AL MOTOR: aviso fijo al chat privado |

Lo que se verificó del ejecutor del motor: no exige que el script esté en el catálogo; sincroniza el repo y sus
dependencias (árbol limpio o no corre); exige nivel 1, y el servicio Odoo y la credencial de Odoo de la persona solo si la
corrida los declara (sin declarar `credenciales`, el par de Odoo, como el catálogo del núcleo); un destino que la instancia
no permite no corre; `entorno` apunta a la carpeta del turno; confina las rutas de los argumentos al workspace o a la carpeta del turno; reserva solo `--apply`
(lo agrega con `aplicar=True` y descarta en silencio uno que llegue en argv); un `--aplicar` llega tal cual al script.

Pedidos al motor (borradores en el informe de la cosecha): aviso fijo al chat privado de una persona; `destinos` y `entorno` en el armado del mail; que el runner devuelva o fije el commit que corrió;
leer los adjuntos del chat privado que no entraron a un lote; declarar públicas las funciones VISTA; si alguna vez reserva `--aplicar`, que lo agregue
con `aplicar=True` y rechace (no descarte en silencio) el que llegue en argv; y que su prompt y `toolbelt_write`
sigan la regla de un solo OK por flujo (hoy el prompt pide mostrar el ensayo antes y «una sola acción por
confirmación»).

## 9. Garantías heredadas

El paquete del que nace pasó una revisión de seguridad adversaria con 16 hallazgos corregidos, cada uno con su prueba
negativa, y siguen todas en `tests/`: contrato por script y no por carpeta; flags de efecto declarados y `"siempre"` sin
ensayo; tarjeta entera o ninguna; argumentos de una tarea fijados por la aprobación; avisos a personas solo a dominios
aprobados; contrato en JSON estricto, sin leer el README; sin búsqueda por subcadena; caracteres invisibles y `--`
rechazados; estado del reloj en disco y tope diario; glob por tramos y renombres rechazados; reservados del catálogo y
`--carpeta` en el lote; huella con commits y archivos de los argumentos; excepciones que no cortan el reloj; texto de
avisos plano; nombres de archivo del lote fijados por la herramienta; `--` rechazado (el flag de aplicar exacto queda
como condición del contrato, §2).

Lo que sigue abierto: sin el ejecutor aislado configurado, el ejecutor no limita lo que hace un script declarado; con
él, no limita lo que hace en sus destinos (lo limitan los permisos del usuario); el armado del mail corre aislado pero
con los destinos de la instancia; la herramienta
sincroniza y valida, y el motor vuelve a sincronizar antes de correr, así que un commit que entra en ese instante corre
(pedido de commit fijado); un script de lotes recibe las fotos sin normalizar y las decodifica en su propio proceso; un `bot.json` que declara mal sus flags reabre el efecto sin tarjeta, y se revisa al aprobarlo como una entrada
del catálogo.

## 10. Tareas de fondo

Un script que el bot corre solo, por reloj. Se declara en el KB (`<repo>/apps/bot/tareas.json`: script, argumentos,
cada cuánto, sala) y se aprueba en `tareas.aprobadas` (`"<repo>/<nombre>"`: script exacto, argumentos exactos,
credenciales, dependencias, destinos de red, entorno, rutas que puede modificar (sin efecto desde la 0.6.36), salas,
dominios de mail, intervalo
mínimo de 5 minutos o más, tope diario de avisos). `destinos` y `entorno` siguen las reglas del §2 (`entorno` apunta a la
carpeta de la corrida) y van en el dict de la tarea a `bot.servicio.correr`; sin aprobarlos, ninguno: solo el Odoo de la
instancia si la tarea lleva su credencial. Lo que no coincide no corre y se avisa una vez. El script deja `{"avisos": [{"clave", "texto",
"para"}], "commit"}` con `--resultado-bot`; cada aviso sale una vez por clave, como texto plano, solo a la sala aprobada
o a un mail de un dominio aprobado.

**La sala del aviso (0.1.0-dev.5).** Tiene que estar en `salas` de la aprobación y ser una sala activa de un flujo
habilitado. Si el repo de la tarea es del baseline, vale cualquiera de esas, también de otra carpeta: el baseline lo lee
todo el que usa el bot, así que quien está en la sala ya lee el repo de la tarea. Las tareas se leen solo del baseline
(`tareas_declaradas` no devuelve otros repos), así que hoy es el caso de todas. Para un repo que no es del baseline sigue
la regla de siempre: solo una sala de su misma carpeta. La garantía no cambia: un aviso nunca llega a quien no lee el repo
de la tarea. Lo que trae el aviso lo arma el script con lo que lee (también con sus credenciales): el owner aprueba la sala
sabiendo quién está en ella. Desde el motor 0.6.44, la sala puede ser una de **solo avisos** declarada por la configuración
de la instancia (`SALAS_AVISOS`), sin un plugin; con un motor anterior, solo la de un flujo que se atiende con `atender`.
Una sala que falta en `salas`, o que no es una sala de flujo activa que acepta un aviso fijo (un flujo con `atender` o de
solo avisos), no corre, y el owner recibe el motivo una vez.

**Corre con la identidad de servicio del motor** (`bot.servicio`, desde la 0.6.36), que sigue la regla de oro de lo que
corre solo: el alcance se aprueba una vez, actúa como el bot, no amplía su propio alcance y no saca nada hacia afuera.

- Las declaraciones se leen del baseline (la vista del bot), no del clon de nadie. Un repo aprobado que no está ahí se
  le informa al owner.
- La tarea corre en el ejecutor aislado, como un script de una persona: ve su repo y sus dependencias **de solo
  lectura**, una carpeta propia de la corrida (donde deja su `--resultado-bot`) y solo lo aprobado, con `HOME` y `TMPDIR` propios. Sin el
  ejecutor aislado (`SCRIPTS_SOCKET`), el motor no la corre; en una instancia de prueba, quien la opera puede dejar correr
  los scripts del KB dentro del bot con `SCRIPTS_SIN_AISLAR=1`.
- El motor corre el script en una copia propia del servicio, le agrega `--resultado-bot`, le da solo las credenciales
  que nombra la aprobación (de la bóveda de servicios, con el prefijo `SERVICIO_`: `SERVICIO_ODOO_LOGIN` llega como
  `ODOO_LOGIN`, por archivo) y el destino de la instancia (`ODOO_URL`, `ODOO_DB`; sin ellos, una credencial `ODOO_*`
  no corre).
- **Una tarea no escribe en sus repos.** Con los repos de solo lectura, `cambios` llega siempre vacío y
  `puede_escribir` ya no tiene efecto: se acepta en la aprobación, se valida igual y no cambia nada. La política queda
  por compatibilidad: una lista de cambios que no esté vacía (un motor anterior) se coteja como antes (lo de una
  dependencia vuelve como `../<dep>/<ruta>` y nunca se publica; tramos exactos, sin barra invertida) y fuera de lo
  aprobado no publica nada.
- **El destino lo da la instancia, no la tarea.** Una declaración o una aprobación cuyos `args` lleven un flag
  reservado (`--apply --aplicar --target --yes-prod --resultado-bot --estado-bot --huella`, ni abreviado, ni con `=`
  o «_»), una opción corta, `--` o un `@archivo` no corre, y el owner recibe una vez el motivo. Una tarea no tiene flag de aplicar: escribe solo
  dentro de lo aprobado. Sin `--target`, el script toma su destino de `ODOO_URL` / `ODOO_DB`.
- El motor tapa los secretos del archivo de resultado antes de devolverlo; el plugin publica ese texto tal cual.
- Un `commit` en el resultado no se aplica ni se publica: el log dice solo que se pidió, sin el mensaje. El servicio no
  commitea ni sube nada.
- Si el motor devuelve `cambios = None` (corrió, pero no pudo verificar qué cambió), no se publica nada de esa corrida ni
  se reintenta: el owner lo recibe y la próxima corre a su intervalo.
- Con un motor sin `bot.servicio`, no corre ninguna: `tareas_declaradas` y `correr_como_servicio` rehúsan y el reloj
  lo deja en el log una vez.

**Rechazo operativo (dev.6, Matrix).** Al rechazar la planificación, el reloj envía el motivo al chat privado del dueño
que la instalación configuró en Matrix. La configuración de tareas no elige el destinatario. Si el canal aún no acepta el aviso,
se reintenta en la próxima vuelta. El reloj recuerda en disco los rechazos aceptados mientras siga vigente la misma condición.
Una declaración inválida se informa sin copiar los argumentos. La transferencia al adaptador y la marca local son dos operaciones:
una caída entre ambas puede repetir el aviso al volver.

El aviso a una persona sigue esperando el aviso fijo al chat privado. El reloj (`Plugin.servicios`) mira el perfil y la
configuración en cada vuelta, guarda en disco cuándo corrió cada tarea y qué avisos salieron, y una falla no lo corta.
