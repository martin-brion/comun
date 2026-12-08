# Backlog de mejoras · comun

<!-- Uno por repo, en la raíz. Lo cura el dueño del repo. Sin fechas a mano ni pie de historial: la historia vive
     en git.
     Este archivo viaja en las entregas a otra empresa: nada de nombres de empresas, clientes ni instalaciones. -->

Ideas de capacidad, workflow o herramientas que todavía no se construyen. Lo de una sola vez no entra.

| # | Prioridad | Mejora | Dolor | Esfuerzo | Estado | Origen |
|---|---|---|---|---|---|---|
| 1 | Media | informe: citar archivos que no son markdown | Una cita de un script o de una configuración hoy no se puede comprobar: va como «fuente», sin documento | S `[SUPUESTO]` | idea | primer informe armado |
| 2 | Baja | informe: señalar el pasaje exacto dentro del bloque | Se señala el párrafo, el ítem o la fila entera; en un párrafo largo hay que buscar la frase | M `[SUPUESTO]` | idea | primer informe armado |
| 3 | Media | informe: prueba automática del visor de diagramas | El dibujo y la lupa se comprueban a mano en un navegador; un cambio puede romperlos sin que una prueba avise | M `[SUPUESTO]` | idea | primer informe armado |
| 4 | Media | atlas: la plantilla de árbol | Una base muy honda (área → subárea → procedimiento) no entra bien en tres columnas | M `[SUPUESTO]` | idea | atlas del conocimiento |
| 5 | Media | atlas: un vínculo entre documentos lleva a su página | Hoy un vínculo de un documento a otro de la base se muestra como texto con su ruta | S `[SUPUESTO]` | idea | atlas del conocimiento |
| 6 | Baja | atlas: versiones vigentes también en las áreas | El índice de vigentes se lee solo en los eslabones de una cadena | S `[SUPUESTO]` | idea | atlas del conocimiento |
| 7 | Baja | atlas: podar la caché de resúmenes | La caché guarda resúmenes de archivos que ya no existen o cambiaron; no molesta, pero crece | S `[SUPUESTO]` | idea | atlas del conocimiento |
| 8 | Media | vigia: avisos de los proyectos como señal que solo frena | Una versión retirada por un error grave o con una instrucción especial de actualización hoy no se ve: el registro y el escáner no la dicen | M `[SUPUESTO]` | idea | revisión independiente de vigia 0.5.0 |
| 9 | Media | vigia: escáner en una hoja remota | El vigía observa una hoja por ssh pero no la escanea: sin escáner no hay urgencia ni KEV allí, salvo que el vigía corra en la hoja | M `[SUPUESTO]` | idea | revisión independiente de vigia 0.5.0 |
| 10 | Media | gastos: borrador también ante un error de imputación o de categoría | Con ante_error=borrador, una imputación que el validador rechaza o una categoría ambigua siguen frenando el lote entero: la factura necesita cuenta y analítica para verificarse | M `[SUPUESTO]` | idea | pedido de borrador ante errores (gastos 0.1.0-dev.19) |
| 11 | Media | mail: aprobación de un envío por un canal que el agente no maneje | La guarda de envío acepta un `SI` tipeado en una consola; un programa con una pseudoconsola podría tipearlo | M `[SUPUESTO]` | idea | revisión independiente de mail 0.1.0 |
| 12 | Baja | mail: Outlook cerrado sale con código 4 en vez de abrirse | Con Outlook cerrado, el COM lo abre y la llamada puede no volver; la herramienta en uso se comporta así y por eso se mantuvo | S `[SUPUESTO]` | idea | revisión independiente de mail 0.1.0 |
| 13 | Baja | mail: sustituir una función de texto desde `outlook_mail` llega al componente | `texto_a_html` y `_aviso_firma_a_mano` viven en `mail.texto`: un `patch.object(outlook_mail, …)` no cambia lo que el componente usa por dentro | S `[SUPUESTO]` | idea | revisión independiente de mail 0.1.0 |
| 15 | Media | informe: el atlas en niveles para una persona, hasta llegar al markdown | El atlas muestra el markdown de la casa casi tal cual: duro, formal, centrado en la vigencia y el origen. A una persona le faltan uno o dos niveles entre el mapa y el archivo | M `[SUPUESTO]` | idea; una maqueta gustó, falta resolver cómo se llega al markdown | maqueta revisada por el dueño |
| 16 | Media | archivo: la baja frena ante una raíz que no es el store | La baja de un mensaje llama a la validación de la raíz pero no mira su resultado: con una carpeta local que se llama como el store, trabaja ahí y dice que terminó | S `[SUPUESTO]` | aprobada | porte de la herramienta de archivo de correo (archivo 0.1.0-dev.1) |
| 18 | Alta | vigia: plazos que el propio vigía pueda cumplir | Con la maduración y una ventana semanal, una pieza con fallas altas vence su plazo en la operación normal, expuesta (72 h) o interna (7 días): el aviso sale siempre y deja de decir que algo anda mal | M `[SUPUESTO]` | en evaluación | avisos de plazo vencido en uso real (vigia 0.5.0-dev.2) |

Estados: `idea → en evaluación → aprobada → en curso → hecha / descartada`.

## Detalle

### 1 · informe: citar archivos que no son markdown

- **Problema:** el armador convierte todo documento citado como markdown. Un script o un archivo de configuración se vería
  mal, así que hoy esa evidencia va sin cita comprobable.
- **Propuesta:** un archivo que no termina en `.md` se muestra como código, con sus números de línea y las líneas del
  pasaje señaladas.
- **Plan:** elegir el modo por la extensión; prueba con un script inventado; decirlo en el contrato.

### 2 · informe: señalar el pasaje exacto dentro del bloque

- **Problema:** el resaltado cubre el bloque entero que contiene la cita.
- **Propuesta:** marcar además la frase, cuando la cita cae dentro de un solo tramo de texto sin formato en el medio.
- **Plan:** ubicar la cita sobre el texto ya convertido del bloque; si no se puede, queda el bloque como hoy.

### 3 · informe: prueba automática del visor de diagramas

- **Problema:** las pruebas no usan navegador. El visor se comprueba a mano con el ejemplo.
- **Propuesta:** una prueba aparte, que corre solo donde hay un navegador sin ventana, y lee el rastro del visor: cuántos
  diagramas vio y dibujó, también después de abrir un desplegable.
- **Plan:** que no entre en `scripts/test.sh` mientras pida red o un navegador; decidir antes si la librería de
  diagramas viaja dentro del repo.

### 4 · atlas: la plantilla de árbol

- **Problema:** el mapa de la casa dibuja tres columnas (casa, áreas, asistente). Una base con más niveles, o con
  subáreas, se aplana.
- **Propuesta:** un dibujo de jerarquía, hermano del mapa por columnas, que arma el componente sin librería.
- **Plan:** escribirlo primero en el contrato como bloque nuevo; usarlo en el atlas solo cuando la forma declare más de
  un nivel de carpetas.

### 5 · atlas: un vínculo entre documentos lleva a su página

- **Problema:** el conversor muestra un vínculo relativo como texto con su ruta; en el atlas, el documento de destino
  casi siempre tiene página.
- **Propuesta:** si el destino es un documento que el atlas muestra, el vínculo lleva a su página; si no, queda como hoy.
- **Plan:** resolver contra los archivos ya recorridos (como las flechas de la cadena), sin abrir nada; prueba con el
  ejemplo en cadena.

### 6 · atlas: versiones vigentes también en las áreas

- **Problema:** un procedimiento con varias versiones se muestra como varios documentos.
- **Propuesta:** las mismas claves `versiones` e `indice` en `areas`.
- **Plan:** reusar las piezas de la cadena dentro de la carpeta de cada procedimiento.

### 7 · atlas: podar la caché de resúmenes

- **Problema:** `incorporar` suma y reemplaza, pero nunca saca.
- **Propuesta:** un comando que deja en la caché solo los resúmenes vigentes de los archivos que existen.
- **Plan:** mismo cuidado que `incorporar`: se escribe de una vez y dice cuántos sacó.

### 8 · vigia: avisos de los proyectos como señal que solo frena

- **Problema:** 0.5.0 dejó afuera las publicaciones de los proyectos como fuente: lo que se aplica sale del registro y la
  seguridad del escáner y la lista KEV. Pero un proyecto puede retirar una versión por un error que corrompe datos, o
  pedir un paso especial al actualizar, y ninguna de esas dos fuentes lo dice.
- **Propuesta:** una fuente opcional por componente (las notas de versión de su repositorio) que, si una versión
  candidata aparece retirada o con una instrucción especial, la frena y abre un incidente. Nunca habilita nada.
- **Plan:** el contrato primero (qué palabras o marcas cuentan, y que una fuente caída es «desconocido» y no frena todo);
  pruebas con publicaciones inventadas.

### 9 · vigia: escáner en una hoja remota

- **Problema:** el escáner corre donde corre el vigía. Una hoja leída por ssh queda sin vulnerabilidades, sin carril de
  urgencia y sin incidentes de KEV.
- **Propuesta:** que la hoja deje su resultado de escaneo con forma fija, firmado o por un comando forzado de solo
  lectura, y que el vigía lo lea como lee la foto, con su vigencia. Mientras tanto, la salida documentada es correr un
  vigía en cada hoja.
- **Plan:** esquema del resultado y su vigencia en el contrato; pruebas con un resultado vencido, ilegible o de otra
  imagen.

### 10 · gastos: borrador también ante un error de imputación o de categoría

- **Problema:** el pedido de borrador ante errores incluye «imputación o política que hoy rechazan (categoría ambigua,
  validador de imputación)». La 0.1.0-dev.19 no lo cubre: el imputador recibe todo el lote junto (una excepción no se puede
  atribuir a un comprobante) y la factura estándar se verifica línea por línea con la cuenta de la categoría y la analítica.
  La política de conducta no aplica: en el circuito de facturas ya no bloquea.
- **Propuesta:** con ante_error=borrador, un comprobante sin imputación válida o con una categoría que no resuelve entra con
  una cuenta y una analítica «a regularizar» declaradas por empresa y destino, marcado con el motivo; la verificación acepta
  esa forma solo en una factura marcada.
- **Plan:** decidir con el dueño las claves nuevas (cuenta y analítica a regularizar) y si un imputador que falla con todo el
  lote marca todos los comprobantes; pedir al imputador un resultado por línea (`pendiente` por comprobante) en una versión
  nueva de su contrato.

### 11 · mail: aprobación de un envío por un canal que el agente no maneje

- **Problema:** `--send` a un externo pide `SI` en una consola interactiva. Eso prueba que hay una terminal, no que haya
  una persona: un agente que maneje una pseudoconsola podría tipearlo.
- **Propuesta:** la aprobación llega por otro canal, atada al borrador y a sus destinatarios finales: por ejemplo, la
  persona aprieta Enviar en el cliente (que es lo que ya pasa por defecto) o confirma en un aviso del sistema.
- **Plan:** medir si alguien usa `--send` a externos; si no, quitarlo y dejar solo el Enviar de la persona.

### 12 · mail: Outlook cerrado sale con código 4 en vez de abrirse

- **Problema:** con Outlook cerrado, `Dispatch` lo abre y la llamada puede no volver. Thunderbird cerrado sale con código 4.
- **Propuesta:** el adaptador de Outlook usa `ns_sin_arrancar` (ya existe) en sus puntos de entrada y traduce «Outlook no
  está abierto» a `ClienteAusente`.
- **Plan:** con el OK de la instalación que usa la herramienta: cambia lo que ve su gente (hoy el comando abre Outlook).

### 13 · mail: sustituir una función de texto desde `outlook_mail` llega al componente

- **Problema:** las funciones de texto viven en `mail.texto`; sustituirlas en `outlook_mail` (una prueba) no cambia lo que
  usa el componente, salvo que la casa traiga su versión en sus extras.
- **Propuesta:** que `redaccion` llame a esas funciones por su propio nombre, en el momento de la llamada.
- **Plan:** solo si una prueba de una casa lo necesita.

### 14 · mail: el puente de Thunderbird lee `sesion.json` mientras se reemplaza

- **Problema:** en Windows, `TestCadenaEntera` de `test_thunderbird_puente.py` falla una de cada tres o cuatro corridas de
  `scripts/test.sh`. Da `PermissionError` en `leer_sesion` porque lee `sesion.json` justo cuando el host lo reemplaza con
  `os.replace`. Lo mismo le puede pasar a un cliente que arranca junto con el host. Si un cliente tiene el archivo
  abierto, el `os.replace` del host también falla.
- **Propuesta:** `leer_sesion` y `_escribir_sesion` reintentan ante `PermissionError`, unas veces y con una espera corta.
  Una prueba fuerza el choque.
- **Plan:** en la versión siguiente de `mail`. No toca a Outlook.

### 15 · informe: el atlas en niveles para una persona, hasta llegar al markdown
- **Problema:** el atlas de una casa con fuentes, revisión y publicado se lee duro: muestra el markdown que escribió el
  agente, con mucho peso en la vigencia y el origen y un tono formal. Para una persona faltan niveles intermedios.
- **Lo que pidió el dueño:** las tres zonas (Fuentes, Revisión, Publicado) le gustan. Cada tema con un resumen de qué
  trata y de dónde salió, antes del archivo. En Fuentes, lo de un mismo autor agrupado por tipo (libros, podcasts y
  entrevistas, blog, otras publicaciones), y de ahí se profundiza.
- **Abierto:** la segunda maqueta le gustó «mucho más», pero ya no se veían los markdowns. Siempre tiene que poder llegarse
  a lo que el agente usa de verdad para hacer y para corregir. La duda de fondo: una sola estructura que sirva al agente y
  a la persona, o la del agente como fuente y una vista generada para personas, por niveles, que termine en el markdown.
- **Maqueta:** fuera del repo, en la PC del dueño (código y una copia de una casa real; no entra acá).

### 16 · archivo: la baja frena ante una raíz que no es el store
- **Problema:** `validar_raiz` devuelve el motivo como texto en vez de cortar. La ingesta lo mira y frena; la baja lo
  llama y lo ignora. Con `--aplicar` sobre una copia local del store, o sobre el punto de montaje vacío cuando el
  montaje falló, la baja trabaja ahí. Con la carpeta vacía no encuentra nada y no toca nada; con una copia completa,
  borra en la copia y parece que la baja quedó hecha.
- **Por qué no va en 0.1.0-dev.1:** el porte hace exactamente lo mismo que la herramienta en uso, y el comparador lo
  controla. El dueño aprobó corregirlo en la versión siguiente.
- **Plan:** en `archivo` 0.1.0-dev.2, la baja sale con el mismo mensaje y el mismo código que la ingesta ante una raíz
  inválida. Prueba con una carpeta local homónima. El cambio se anota en el pedido de la entrega (lo ve quien la usa).

### 17 · compuerta: caracteres invisibles
- **Problema:** la compuerta revisa nombres, pero no caracteres invisibles (de ancho cero o espacios fuera de lo
  común). Pueden llegar con código copiado de otro lado y viajarían en cada entrega sin que nadie los vea.
- **Propuesta:** `scripts/test.sh` los rechaza en todo el repo, sin excepciones, y una prueba planta uno y espera el
  rechazo.
- **Plan:** S. Lo dispara el dueño, antes de traer código de una copia que no sea la suya.

### 18 · vigia: plazos que el propio vigía pueda cumplir

- **Problema:** el plazo cuenta desde que se detecta la candidata, pero para entrar la versión espera la maduración (7
  días de fábrica) y después la ventana ordinaria (semanal en las instancias): entra entre 7 y 14 días después de
  publicada. Con fallas altas, una pieza expuesta tiene 72 h y una interna, 7 días. Las dos vencen antes de poder
  entrar, sin que nada falle. Bajar la maduración a 3 días no alcanza: con ventana semanal, el aviso sigue saliendo en
  6 de cada 7 casos o más. Se suman dos causas:
  - **La clase del plazo** sale de las altas de lo que corre, aunque la candidata no arregle ninguna.
  - **Herencia de la fecha (error):** en `estado.registrar`, la candidata nueva hereda la fecha de una abierta de la
    misma pieza antes de que el segundo recorrido cierre esa abierta porque la pieza ya se actualizó. Una pieza recién
    actualizada nace con el plazo vencido.
- **Propuesta,** en este orden:
  1. Heredar la fecha solo de una abierta con el mismo `actual`: si la pieza se movió, el plazo empieza de nuevo.
  2. La clase del plazo por lo que arregla la candidata. El escáner revisa la propuesta por su huella, como ya hace en
     la urgencia. Si no arregla altas, la clase es `ordinario`.
  3. Por clase, además del plazo, maduración y ventana. Una candidata que arregla altas en una pieza expuesta madura
     en 24 h `[SUPUESTO]` y entra en la ventana diaria, con la compuerta de arreglo comprobado. Una interna que arregla
     altas, en 3 días `[SUPUESTO]` y también en la diaria. El resto, como hoy. El KEV expuesto sigue sin maduración.
  4. Una configuración que no puede cumplir sus plazos no carga: para cada clase, maduración + espera máxima a su
     ventana + un reintento tiene que caber en el plazo.
- **Descartado:** contar el plazo desde que la versión madura, o desde la primera ventana en que podía entrar. Apaga el
  aviso estirando la exposición sin que nadie lo decida: con 7 días y ventana semanal, una pieza expuesta con altas
  quedaría de 10 a 14 días sin aviso.
- **Relacionados, aparte:** seguir una rama de soporte largo declarada, con su fin de soporte, y proponer la misma
  versión rearmada cuando arregla altas. Con 2 y una rama declarada, una candidata fuera de política deja de vencer
  por ruido sin tocar la regla de 0.5.0 de que una pieza que no se actualiza sola también vence su plazo.
- **Plan:** contrato primero (§1.17, §3 y §6). Pruebas con fechas inventadas para cada clase (publicada, detectada,
  madura, ventana, vence) y la del error, con una pieza actualizada en la misma corrida. Versión menor: 0.6.0.
