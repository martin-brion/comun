# Contrato de vigia

Versión del contrato: 0.6.0-dev.4. Lo que sigue no cambia sin decirlo en el pedido antes de cortar.

## 1. Reglas que no se negocian

1. **Observar no escribe.** `correr` no ejecuta ninguna escritura en un servidor: los únicos comandos son los de
   `foto.py` (listar e inspeccionar contenedores e imágenes, consultar paquetes, leer cinco archivos del sistema), el
   escáner (el de la instancia o el propio de un servidor, §8) y los comandos de lectura que la instancia declara en
   `repos` (el commit local de un repositorio), en `equipos` (el lector de un equipo, §11) y en `programas` (la versión
   que corre, §3). Mirar el sello (§10) usa esa misma foto y esos mismos comandos. Un lector de equipo solo lee.
2. **Desconocido no es bueno.** Una foto ausente, vencida o ilegible, una fuente caída o un escaneo cortado dejan el
   dato en «desconocido». No cierran ni descartan candidatas y no se informan como «al día» ni como «cero».
3. **La foto es de otra máquina.** Se reconstruye campo por campo, con tipos y tamaños fijos. Un campo de más no pasa;
   un texto fuera de forma frena la foto entera. La lectura de un equipo (§11), igual.
4. **Nada propio sale.** Una imagen cuyo nombre empieza con un prefijo de `propias` no se consulta en ninguna fuente.
   Hacia afuera solo va el nombre público de una imagen, por https y sin credenciales. Un registro que no está en
   `fuentes.registros` no se consulta, y una consulta a un registro solo va a ese registro y a los servidores que la
   instancia aprobó en `fuentes.destinos` (el de las fichas de acceso, el almacén de las capas): ni la paginación, ni
   la ficha, ni una redirección llevan a otro. Las publicaciones de un programa (§3) se consultan en su repositorio
   público, por https, sin credenciales y solo a ese servidor: lo único que sale es el nombre del repositorio.
5. **El nivel de fábrica es `nunca`.** Una pieza admite aplicación automática solo si la instancia lo declara. Un salto
   mayor queda siempre afuera, cualquiera sea el nivel.
6. **Sin maduración no pasa.** Una versión sin fecha de publicación conocida espera, salvo la de una clase con
   maduración cero y el arreglo comprobado (§3). La maduración es la de la clase de la candidata solo con el arreglo
   comprobado por el escáner; sin esa prueba, la ordinaria.
7. **Un KEV no es una alarma por sí solo.** Acorta el plazo y abre el carril de urgencia solo con aplicabilidad
   verificada: el escáner lo encuentra en la imagen que corre, con una versión que lo arregla, y la pieza está declarada
   `expuesto`. Si no, cuenta como una vulnerabilidad alta. Para la urgencia, además, el escáner tiene que comprobar que
   la propuesta ya no lo tiene; si no pudo mirarla, acorta el plazo pero no apura nada (§3). Un KEV sin arreglo en algo
   expuesto es un incidente.
8. **Una corrida a la vez.** El candado es un bloqueo del sistema operativo que tiene el proceso mientras vive: si
   muere (un corte, el reinicio que él mismo pidió), el sistema lo suelta. Ni la antigüedad ni el contenido del archivo
   deciden nada.
9. **El ejecutor no improvisa.** Solo llama acciones con nombre de la lista cerrada de §6, definidas por la instancia como
   comandos en lista. Nunca arma una línea de shell. Los valores de los huecos se validan contra un patrón fijo, de punta
   a punta (sin saltos de línea ni caracteres de control); la foto, igual. Si una acción pasa sus argumentos por ssh,
   el ssh los vuelve a leer como una línea: la instancia los pasa como datos (por ejemplo, un comando forzado que solo
   lee sus argumentos), nunca a un shell.
10. **La intención va antes que el efecto.** Cada acción que cambia algo deja su entrada en el diario antes de correr, y
    su resultado después. La entrada lleva el número del intento en que corre (regla 12): lo que tocó un intento se
    reconoce por ese número, nunca por la hora, que dos intentos pueden compartir o que puede ir hacia atrás.
11. **Que el comando salga bien no alcanza.** Una aplicación vale cuando el servicio corre con la huella pedida, está
    sano y pasó `verificar`. La de un programa, cuando imprime la versión pedida y pasó `verificar_programa`.
12. **Un corte no se resuelve repitiendo.** Cada intento sobre una candidata queda abierto, aparte del diario, desde
    antes de su primer paso hasta que termina: un corte ENTRE dos pasos también se encuentra. Lo que quedó a medias se
    mide: si corre sano lo anterior en todos sus servicios y verifica, quedó como estaba; si corre sano lo nuevo, se lo
    **verifica** (`verificar`) y recién entonces está hecho; si no, se escala y en ese servidor no se aplica nada más hasta que una
    persona diga que está resuelto (`resuelto`). Ese bloqueo sobrevive entre pasadas. En un programa, lo que se mide es
    la versión que imprime; si no se la puede leer, escala.
13. **Sin vuelta atrás exacta no se aplica.** Hace falta la referencia con huella de lo que corre hoy; de un programa, la
    versión exacta que corre hoy.
    Una pieza con datos, además, se copia antes bajo una marca de ese intento, y solo esa copia se repone.
14. **El estreno es con el dueño.** La primera aplicación de cada tipo de acción pide `--presente`. Un estreno que falla
    no cuenta. Un estreno listo y sin hacer se avisa, una vez.
15. **Nada por silencio.** Sin ventana definida, sin tipo de acción habilitado o con el archivo `PAUSA`, no aplica.
    Una candidata escalada espera a una persona.
16. **Nada trabado en silencio, nada de más.** A una persona se la llama solo por lo que el vigía no puede resolver
    solo (§7). Lo que se arregla solo no se avisa; lo que dura, sí. Un incidente avisado avisa también su cierre.
17. **La urgencia no saltea compuertas: solo la espera.** Una candidata que arregla fallas altas de lo que corre madura
    según su clase y entra en la ventana de su clase (§3); todas las demás compuertas valen igual. Si entra antes de
    cumplir la maduración ordinaria, o es urgente por un KEV (también si ya maduró), el escáner vuelve a mirar la versión
    propuesta antes de aplicarla y tiene que seguir sin esas fallas. La propuesta urgente por un KEV es la versión más
    nueva del paso, no la madura, si el escáner comprueba que ya no lo tiene. Solo para una imagen pública con el tipo
    `imagen` o `datos`, y, por un KEV, con la lista KEV leída.
18. **El reinicio no tiene vuelta atrás.** Va último en la pasada, nunca después de una falla de esa pasada, solo con el
    arranque medible, y si algo no vuelve escala.

## 2. La foto (`esquema: 1`)

```
{"esquema": 1, "tomada": <segundos>,
 "sistema": {"id", "version", "nombre", "kernel_en_uso", "kernels": [..] | null, "reinicio_pedido": bool,
             "paquetes": [{"nombre", "de", "a", "origen", "seguridad": bool}] | null, "listas_al": <segundos> | null,
             "desatendidas": bool | null, "arrancado": <segundos> | null},
 "docker": {"version": texto | null},
 "contenedores": [{"nombre", "imagen_ref", "imagen_id", "creado", "estado", "salud", "proyecto", "servicio"}] | null,
 "imagenes": {"<imagen_id>": {"tags": [..], "digests": [..], "creada", "etiquetas": {..}}},
 "errores": [texto]}
```

`null` es «no se pudo medir»; una hora de `listas_al` que no se puede representar como fecha, también. `arrancado` es
`btime` de `/proc/stat` y se suma en 0.5.0 sin cambiar el esquema: una foto
sin ese campo vale igual (el reinicio queda sin poder medirse). De los rótulos de una imagen solo viajan cuatro: nombre y huella de la base, versión y
revisión. No viajan variables de entorno, montajes, comandos ni configuración de los servicios.

## 3. Una pieza y su candidata

Una pieza es una imagen distinta que corre en un servidor. Estados: `al día`, `atrasada`, `propia`, `base renovada`,
`fuera de rama`, `desconocido`. Un contenedor creado desde el ID de su imagen (`sha256:…` o su forma corta) no se consulta como si fuera un
repositorio: se usa una etiqueta local de esa imagen, una propia antes que cualquier otra, y sin ninguna queda «sin
referencia».

**El sistema** de cada servidor es una pieza más, `sistema`, siempre la última de la lista: `al día`, `reinicio pedido`
o `desconocido`. Los paquetes los instala la rutina desatendida de la distribución; lo que le queda al vigía es el
reinicio que esa rutina pide (`/var/run/reboot-required`, o un kernel más nuevo instalado sin usar). Su candidata propone
el kernel más nuevo, o `<kernel> reiniciado`; no tiene maduración (lo instalado ya está instalado) y toma la clase
`alta_interna`, o `alta_expuesta` si se declara `expuesto`: con `ventana_urgente`, el reinicio pedido entra la madrugada
siguiente. Si la instancia declara la clase `sistema` (§3), el reinicio toma su plazo y su ventana. Su nivel y su tipo de acción salen del componente `sistema` de la configuración.

**Un programa** (0.6.0) es lo que corre fuera de los contenedores y de los paquetes que instala la rutina desatendida: el
escáner, la herramienta de respaldo, el motor de contenedores. Se declara en `programas` y es una pieza más de su
servidor, `programa/<nombre>`, con candidata, maduración, plazo, ventana y nivel, igual que una imagen; va antes del
sistema. Su clase es `ordinario`: no hay escáner de binarios.

- **Qué declara:** `nombre` (en minúsculas, dígitos y guiones), `servidor`, `version` (un comando de lectura, en lista,
  que imprime la versión que corre en su primera línea), `fuente` y, como un componente, `nivel`, `linea`, `rama`,
  `soporte_hasta`, `playbook` (solo `programa`) y `nota`. No hereda `por_defecto`: de fábrica, nivel `nunca`. Un
  componente no puede llamarse `programa/…`.
- **La versión que corre:** la primera línea del comando, con salida cero, en hasta 60 s. Se compara sin la «v» de
  adelante (`v0.58.1` y `0.58.1` son la misma) y tiene que tener forma de versión (`^[0-9A-Za-z][0-9A-Za-z.+~:_-]{0,127}$`).
  Si no, la pieza queda `desconocido`, nunca `al día`.
- **La versión nueva** (`fuente`, una de dos): `{"github": "dueño/repo"}`, las publicaciones de un repositorio público
  (las primeras 100; sin borradores ni preliminares, y una publicación que no dice que no lo es tampoco cuenta), con la
  candidata elegida como la de una imagen; o `{"paquete": "nombre"}`, un paquete del sistema: la versión disponible
  sale de los pendientes de la foto, su fecha de publicación es la primera vez que el vigía la vio pendiente, y otra
  época (`1:…`) es un salto mayor. Con `paquete`, el comando `version` imprime la versión como la escribe el gestor de
  paquetes. La propuesta tiene que ser posterior a la que corre por la comparación de versiones de Debian (época,
  versión y revisión, con `~` antes que todo, incluso que el final; la forma es la de deb-version: la versión de origen
  admite `:` si hay época, como `1:2:3`, y `-` si hay revisión) y estable (su versión de origen sin `~` ni una
  palabra de preliminar como `rc` o `beta`; una revisión con `~`, como `-1~deb12u1`, es estable). Un retroceso o una
  preliminar se informan en `otras` y no se proponen; una versión que no tiene la forma de Debian deja la pieza
  `desconocido`: la foto lee los pendientes de apt, y otra forma no se sabe comparar. La que corre se valida antes que
  nada: sin esa forma la pieza queda `desconocido` aunque no haya nada pendiente o el pendiente sea esa misma versión
  letra por letra, y lo abierto queda como estaba.
- La candidata de un programa no tiene `indice`, `referencia` ni `anterior`: su vuelta atrás es `actual` (§6).

La candidata es el paso más chico disponible dentro de la misma familia de etiquetas (mismo prefijo, misma variante,
misma cantidad de números; las preliminares no cuentan) y, dentro de ese paso, la versión más nueva que ya cumplió la
maduración ordinaria (si ninguna, la más nueva): si salen parches seguido, uno maduro no espera para siempre al
siguiente. Los pasos más grandes se informan aparte, sin proponerlos. Si una etiqueta flotante apunta hoy a otra imagen y
no se sabe qué versión corre, la candidata queda `fuera`: no se puede medir el salto. Una candidata que reemplaza a otra
abierta de la misma pieza hereda su fecha de detección, solo si las dos parten de la misma versión: si la pieza se
actualizó, el atraso anterior terminó y el plazo empieza de nuevo. Lo mismo si sigue abierta la misma propuesta y cambia
la versión de la que parte (`1.4.2 → 1.4.4`, alguien pasa a `1.4.3`): su fecha se recalcula como la de una nueva y, si
el plazo nuevo no venció, el incidente de su plazo vencido se cierra. Lo mismo el reinicio de la pieza `sistema`, cuyo
plazo no depende de ninguna medición: si la configuración cambia su clase o su plazo y el vigente no venció, el vencido
se cierra. Solo por eso: lo que no se pudo medir no cierra un plazo.

**El plazo y su clase.** El plazo cuenta desde que se detecta la candidata, y su clase sale de lo que la candidata
arregla. Si la imagen que corre tiene fallas altas o críticas o KEV (un KEV cuenta como alta), en la misma corrida y
dentro del tope del escáner se escanea también la propuesta, por su referencia con huella; un escaneo de una huella vale
24 h y se guarda en el estado. «Arregla» una falla quiere decir que su identificador ya no aparece en el escaneo de la
propuesta.

| Clase | Cuándo | `plazo_h` | `maduracion_h` | `ventana` |
|---|---|---|---|---|
| `kev_expuesto` | deja de tener al menos uno de los KEV con arreglo de lo que corre, en una pieza `expuesto` | 24 | 0 | `diaria` |
| `alta_expuesta`, `alta_interna` | deja de tener al menos una falla alta o crítica de lo que corre | 72, 168 | 24, 72 | `diaria` |
| `ordinario` | no arregla ninguna | 720 | 168 | `ordinaria` |

Son los valores de fábrica de la clave `clases`. `diaria` es `ventana_urgente`; sin ella, una clase diaria cae en la
ordinaria. `plazos_h` (el plazo de cada clase) y `maduracion_dias` (la maduración de `ordinario`) siguen valiendo; si una
de ellas y `clases` dicen distinto sobre lo mismo, la configuración no carga.

- **La clase `sistema`** (0.6.0-dev.3) es opcional, y declarada va entera: `plazo_h` y `ventana` (`ordinaria` o `diaria`).
  No tiene maduración: si viene `maduracion_h`, solo vale 0. La usa únicamente la candidata de reinicio de la pieza
  `sistema`, para su plazo y su ventana: ninguna otra pieza la toma, tampoco por el escaneo, y las imágenes no cambian. Con
  ventana `ordinaria`, el reinicio pedido se acumula hasta la ventana ordinaria y no entra en la diaria. Sin declararla, el
  reinicio toma `alta_interna` (o `alta_expuesta`) como antes. `plazos_h` no la nombra. Una clase mal formada, o con un
  valor que no es de la lista, no carga; una incumplible se mide como las demás (abajo).

- **Escaneo de la propuesta desconocido** (no se pudo, se acabó el tope, una hoja sin escáner propio): vale la clase de lo
  que corre, que es el plazo más corto, pero la candidata no toma la maduración de su clase: sin prueba de arreglo nada
  se apura. Lo mismo en una imagen propia: su propuesta es la base, que sola no tiene las fallas de sus dependencias.
- **La maduración** de una candidata con el arreglo comprobado es la de su clase (`madura`, `compuerta_version`). Si así
  pasaría antes de cumplir la ordinaria, queda `anticipada`: antes de aplicarla, el escáner vuelve a mirar la propuesta
  (§6, compuerta 10) y cada aplicación así deja una noticia. Con maduración cero no hace falta la fecha de publicación.
- **La ventana:** en la diaria entran solo las candidatas de una clase `diaria` (la de `sistema`, solo la del reinicio) que ya pasarían; en la ordinaria, todas.
- **Una configuración que no puede cumplir sus plazos lo avisa:** para cada clase, la maduración más el período de su
  ventana (la mayor distancia entre dos días de esa ventana) tiene que caber en el plazo. Si no, se abre
  `plazos-incumplibles` con las clases que fallan, y la configuración igual carga: dejar de vigilar sería peor. Una
  clase sin ventana no se mide: el vigía no la aplica solo.

**La misma versión, rearmada.** Una etiqueta fija pública puede apuntar a otra huella sin cambiar de versión, cuando el
proyecto la rearma sobre su sistema base al día. Si la huella publicada de la versión que corre es otra que la que corre y
no hay otra candidata, o la que hay queda `fuera`, se escanea la rearmada: si deja de tener al menos una falla alta de lo
que corre, es la candidata (la misma versión, con la huella nueva; `salto` `patch`, `rearmada`, nota «misma versión,
rearmada el …» y maduración por su clase). La que quedaba fuera pasa a `otras`. Sin esa prueba solo se informa: un
proyecto rearma seguido, y rearmar por rearmar no suma. La cierra la huella nueva corriendo, no el nombre de la versión;
si un día no se la puede comprobar, lo abierto queda como está.

**Rama de soporte declarada.** Un componente puede declarar `rama` (el comienzo de la versión, por ejemplo `1.4`) y
`soporte_hasta` (`AAAA-MM-DD`). Una versión fuera de la rama no es candidata: se informa en `otras` («fuera de la rama»)
y no abre plazo. Una pieza que corre fuera de su rama queda `fuera de rama`, se informa y no propone nada (lo abierto de
ella se descarta). Vale también para una imagen propia, que no se rehace: cuentan su etiqueta y su rótulo
`org.opencontainers.image.version`, y uno fuera de la rama alcanza; sin ninguno de los dos queda «desconocido». Desde `aviso_soporte_dias` antes del fin (de fábrica, 90), el incidente `soporte-<servidor>-<pieza>`
pide decidir el paso a otra rama. Sin `rama`, todo sigue como antes, y una pieza que no se actualiza sola sigue venciendo
su plazo y avisando.

**La fecha de publicación** es la del índice público, o, en otro registro OCI, la más tardía entre la fecha de armado de
la imagen y la primera vez que el vigía vio esa huella: un registro solo da la fecha de armado, que puede ser muy
anterior a la de publicación. Las fechas ya conocidas de corridas anteriores cuentan al elegir la versión madura.

**Una imagen propia** no se consulta afuera: se consulta su base. Si la imagen dice en sus rótulos sobre qué base se armó,
con nombre y huella (`org.opencontainers.image.base.name` y `org.opencontainers.image.base.digest`), y esa etiqueta de la
base apunta hoy a otra huella, la candidata es rehacer la misma imagen sobre la base nueva: `salto` `patch`, `actual` y
`propuesta` dicen `base <12 primeros de la huella>`, `referencia` es la base nueva con huella y `anterior`, la base de hoy
con huella; `version`, el rótulo `org.opencontainers.image.version` de la imagen que corre. La pieza propia informa
`base` con la que corre, y la candidata se cierra cuando todas las imágenes con ese nombre corren sobre la nueva o sobre
su base al día. Sin la huella en los rótulos solo se avisa que la base se renovó, por fecha: no se propone rehacerla.
Si la configuración declara una `base` y los rótulos nombran otra, no se propone nada: lo aprobado es lo declarado. Una
base que es otra imagen propia no se consulta afuera. Con la fuente de la base caída, la pieza queda «desconocido».

```
{"id", "servidor", "pieza", "actual", "propuesta", "salto": "patch" | "minor" | "mayor", "publicada", "madura",
 "nivel", "expuesto", "compuerta_version", "nota", "detectada", "plazo": {"clase", "vence"},
 "indice", "referencia", "anterior", "arreglo": [..] | null, "anticipada", "urgencia", "rearmada"}
```

`arreglo` son las fallas de lo que corre que la propuesta ya no tiene (en `kev_expuesto`, los KEV; en las altas, las
altas), `[]` si se comprobó que no arregla ninguna y `null` si no se sabe. `anticipada`, `urgencia` y `rearmada` solo
aparecen cuando valen.

`referencia` es la imagen propuesta fijada por huella (`registro/repo:versión@sha256:…`); `anterior`, la que corre hoy,
también con huella. Sin alguna de las dos el ejecutor no aplica.

`id` es estable: sale del servidor, la pieza, la variante y la versión propuesta (en una rearmada, también su huella).
`urgencia` (opcional) lista los KEV con arreglo de la imagen que corre que la propuesta ya no tiene, si la pieza está
declarada `expuesto` y no es propia. Un informe
del escáner con cualquier parte ilegible es «desconocido» entero: nunca cuenta como limpio (`Vulnerabilities` ausente o
`null` es «sin hallazgos» en ese objetivo; cualquier otra cosa que no sea una lista, no). `compuerta_version` vale `pasaría`,
`espera: …` o `fuera: …`. Es la primera de las compuertas del ejecutor (§6).

## 4. Estados de una candidata

`detectada` → `aplicando` → `cerrada`. Además: `esperando` (un intento falló y se volvió atrás; se reintenta en otra
ventana), `escalada` (dos fallas, una vuelta atrás fallida o algo a medias: espera a una persona) y `descartada` (la
reemplazó otra, o la pieza dejó de correr). El observador cierra o descarta cualquiera de las abiertas cuando mide que
la pieza ya corre esa versión; no toca una que está `aplicando`.

Reservados: `evaluada`, `ensayada`, `programada`. `ensayada` va a significar: aplicada sobre la copia de pruebas y
aprobada por su batería, antes y después.

## 5. Salidas

- `<registro_dir>/<año>/<mes>/<AAMMDD-HHMMSS>.md`: la ficha de la corrida. `<registro_dir>/indice.md`: el índice.
- `<registro_dir>/<año>/<mes>/<AAMMDD-HHMMSS>-ejecutor.md`: el acta de una pasada del ejecutor, con cada compuerta.
- `<estado_dir>/resumen.txt`: el resumen de la última corrida, para una persona.
- `<estado_dir>/avisos/<incidente>.txt`: un archivo por incidente que pide aviso. Uno al abrirse y un recordatorio por día.
  También uno por noticia (un aviso de una sola vez, sin nada que cerrar). Cada archivo es un evento de la cola de avisos
  (§7), y se escribe cuando ese evento sale. `<incidente>` es su identificador; si tiene caracteres fuera de
  `[A-Za-z0-9_-]`, se cambian por `-` y se agrega `.` y los 12 primeros de la huella (sha256) del identificador entero:
  dos incidentes distintos no comparten archivo. Un identificador limpio no tiene puntos, así que el nombre de uno
  saneado nunca es el de uno limpio. Si el nombre pasa de 120 caracteres (el cierre y el temporal suman 16 más, y la
  ruta del estado también cuenta), se corta a 107 y se le agrega la misma huella: un identificador largo y limpio
  también lleva punto y huella. Un archivo que no se puede escribir deja ese evento pendiente y la pasada sigue con los
  demás incidentes.
- `<estado_dir>/avisos/<incidente>.cerrado.txt`: el cierre de un incidente cuyo aviso salió o se empezó a mandar (pudo
  haber llegado). Al escribirlo se retira el archivo abierto; el comando de aviso lo recibe igual que los otros. El
  archivo abierto que una versión anterior dejó con el nombre sin huella se retira también, si dice el texto de este
  incidente: ese nombre podía ser el de otro.
- `<estado_dir>/latido.json`: la hora de la última corrida (`corrida`) y de la última pasada del ejecutor (`ejecutor`).
- `<estado_dir>/vigia.sqlite3`: el estado, el diario, los incidentes, la cola de avisos (§7), los escaneos de las
  propuestas (valen un día) y lo que tardó cada intento que el ejecutor siguió de punta a punta (§6). No se edita a mano. Una versión nueva suma sus tablas y columnas al abrirlo, sin perder lo
  que había, una sola vez aunque dos procesos lo abran a la vez. Un estado de 0.6.0-dev.2 o anterior, que guardaba el
  aviso en la fila del incidente y las noticias como incidentes, pasa a la cola: lo pendiente (un aviso, un cierre, una
  noticia) queda pendiente, y lo que ya salió queda como salido y no se vuelve a mandar. Su diario, sin el número de
  intento de cada entrada (§1, regla 10), lo recibe una vez por la hora, como lo leía esa versión.
- `<estado_dir>/PAUSA`: si existe, el ejecutor no hace nada. Lo crea y lo borra una persona.

Códigos de salida de `python -m vigia`: 0 bien, 1 sin corrida previa (o, en `resuelto`, sin ese incidente abierto), 2
configuración inválida, 3 otra corrida en curso, 4 (solo `salud`) el vigía no corrió en las últimas `--horas` (26 de
fábrica), el ejecutor no dejó su latido (en `--horas` si hay ventana de urgencia; si no, en una semana más esas horas) o
está en pausa de más. `salud` es para un monitor que vive fuera de lo que el vigía vigila: el vigía no puede avisar que
está muerto. Solo lee.

`python -m vigia resuelto --config … <incidente>`: una persona dice que un incidente está resuelto. Se cierra (y se
avisa su cierre), se levanta el bloqueo del servidor y la candidata escalada vuelve a quedar a la vista.

`python -m vigia sellar --config … <servidor> <servicio|repo>`: una persona acepta lo que corre como lo sellado (§10). Sale
con 0 si quedó sellado, 1 si no se pudo (no se pudo medir, no existe, no corre, no tiene sello, o el ejecutor tiene algo
abierto en ese servidor o se movió mientras se medía) y 2 con la configuración inválida.

La ficha de la corrida suma, si hay `equipos`, la lectura de cada uno (§11).

## 6. El ejecutor

**Tipos de acción.**

- `imagen`: reemplaza la imagen de un servicio de compose por otra fijada por huella. Su vuelta atrás es la imagen
  anterior, así que **no vale para una pieza que migra datos al actualizarse**.
- `datos`: lo mismo, para una pieza que guarda datos. Antes de aplicar llama `respaldar_datos` con una marca propia de
  ese intento. Si la versión nueva falla, llama `restaurar_datos` con esa misma marca y recién después `volver_imagen`:
  la imagen anterior nunca arranca sobre datos que la nueva ya migró. Cada tipo tiene su propio estreno.
- `propia`: rehace una imagen propia, igual, sobre la versión nueva de su base (§3). Primero `construir_propia` la arma y la
  prueba aislada, sin tocar lo que corre; recién después `aplicar_propia` la pone a correr. Lo que se mide es la huella de
  la base en los rótulos de la imagen con que corre el servicio. Su vuelta atrás es la imagen armada sobre la base
  anterior, que la instancia conserva: `volver_propia`. Como no cambia el código, no migra datos. Solo vale para una pieza
  propia, y una pieza propia solo admite este tipo: con otro se pondría a correr la imagen base sola.

- `reinicio`: reinicia el servidor cuando su sistema lo pide (§3). Antes mide cuándo arrancó y qué servicios de compose
  corren sanos; llama `reiniciar`; espera hasta `espera_reinicio_s` a que el servidor arranque de nuevo (el arranque
  medido cambia); espera hasta `espera_salud_s` a que vuelvan a correr sanos todos los que corrían; y llama
  `verificar_servidor`. **No tiene vuelta atrás**: si no arranca, no responde o no vuelve todo, escala. Si no llegó a
  reiniciar (sigue arriba con el mismo arranque), nada cambió y cuenta como un intento fallido. Solo vale para la pieza
  `sistema`, y la pieza `sistema` solo admite este tipo.

- `programa` (0.6.0): instala otra versión de un programa (§3). `instalar_programa` la baja, verifica su firma y la
  instala (verificar la firma es de la instancia); lo que se mide después es la versión que imprime su comando
  `version`. Su vuelta atrás es instalar la versión exacta que corre hoy: `volver_programa`. Solo vale para un
  programa, y un programa solo admite este tipo. No se sella (§10): lo que se mide de él es su versión.

El respaldo es de la instancia. El vigía pide por nombre (¿hay uno vigente?, copiá esto, reponé esto) y no sabe qué
sistema responde: cambiar de servicio de respaldo es cambiar los comandos de `acciones`.

**Acciones con nombre** (por servidor, en `acciones`):

| Acción | Huecos | Contrato |
|---|---|---|
| `respaldo_vigente` | — | Cero solo si hay un respaldo verificado y vigente. No hace el respaldo. |
| `aplicar_imagen` | `{servicio}`, `{referencia}` | Deja el servicio corriendo con esa imagen. Repetirla con los mismos valores no cambia nada. |
| `verificar` | `{servicio}` | Cero solo si el servicio funciona de verdad. |
| `volver_imagen` | `{servicio}`, `{referencia}` | Deja el servicio corriendo con la imagen anterior. |
| `respaldar_datos` | `{servicio}`, `{marca}` | Detiene el servicio, copia sus datos bajo esa marca, comprueba la copia y lo deja **detenido**. Cero solo con la copia comprobada. |
| `restaurar_datos` | `{servicio}`, `{marca}` | Detiene el servicio, repone los datos de esa marca y lo deja **detenido**. Cero solo si quedaron repuestos. Sin esa marca, falla: nunca repone otra copia. |
| `construir_propia` | `{servicio}`, `{base}` | Arma la imagen de ese servicio, la misma versión que corre, sobre esa base, con su nombre y su huella en los rótulos, y la prueba aislada (sin red ni datos reales). Cero solo si quedó armada y pasó su prueba. No cambia lo que corre. Conserva la imagen que corre hoy. Repetirla con los mismos valores no cambia nada. |
| `aplicar_propia` | `{servicio}`, `{base}` | Deja el servicio corriendo con la imagen armada sobre esa base. Sin esa imagen armada, falla. |
| `volver_propia` | `{servicio}`, `{base}` | Deja el servicio corriendo con la imagen armada sobre esa base anterior, la que conservó. |
| `reiniciar` | — | Reinicia el servidor. Puede no volver (corta la conexión o al propio vigía): el vigía no mira su salida sino el arranque. |
| `verificar_servidor` | — | Cero solo si el servidor quedó bien después de arrancar: lo que la instancia sepa que un reinicio puede romper (temporizadores sin próxima corrida, montajes, servicios fuera de compose). No cambia nada. |
| `instalar_programa` | `{programa}`, `{version}` | Baja esa versión del programa, verifica su firma y la instala. Repetirla con los mismos valores no cambia nada. |
| `verificar_programa` | `{programa}` | Cero solo si el programa funciona de verdad. No cambia nada. |
| `volver_programa` | `{programa}`, `{version}` | Instala esa versión, la que corría antes. |

Un intento, sus incidentes y el bloqueo del servidor se escriben antes de dar el intento por cerrado; escalar (candidata,
incidente y bloqueo) y `resuelto` (incidente, bloqueo y candidata) son cada uno una sola transacción, y `resuelto` se
puede repetir para completar uno que un corte dejó a medias. Lo resuelto tras un corte cuenta en el tope de su ventana,
si se declara, y, si fue por urgencia, deja su noticia. El latido del ejecutor lo deja solo una pasada que terminó sin
error.

Toda acción que recibe `{servicio}` puede recibir además `{proyecto}`, el proyecto de compose
(`^[a-z0-9][a-z0-9_-]{0,62}$`). Si todas las acciones de servicio de un tipo lo usan, dos proyectos pueden tener un
servicio con el mismo nombre; si no, el nombre del servicio tiene que ser único en todo el servidor.

`{servicio}` es el nombre del servicio de compose (`^[a-z0-9][a-z0-9_.-]{0,62}$`); `{referencia}` y `{base}`, una imagen
con huella; `{marca}`, un identificador que pone el vigía (`^m[0-9]{9,12}$`); `{programa}`, el nombre de un programa
(`^[a-z0-9][a-z0-9-]{0,62}$`); `{version}`, una versión sin la «v» de adelante, con la forma de §3. Una acción tiene 15 minutos, y `construir_propia` una
hora; pasado ese tiempo cuenta como falla. `reiniciar` tiene cinco minutos para salir, pero lo que vale es el arranque medido.

Con `datos`, lo que el servicio haya escrito entre la copia y la restauración se pierde: por eso la copia se toma con el
servicio detenido y justo antes. Retirar copias viejas es de la instancia, y nunca la de un intento que quedó a medias.

**Orden de un intento con `datos`.** `respaldar_datos` → `aplicar_imagen` → sano con la huella pedida → `verificar`. Si la
copia falla, no aplica: `volver_imagen` levanta lo que había. Si falla después, `restaurar_datos` → `volver_imagen` →
sano → `verificar`. Si la restauración falla, no levanta la imagen anterior: escala y frena la ventana.

**Orden de un intento con `propia`.** `construir_propia` → `aplicar_propia` → sano, sobre la base pedida y en la misma
versión → `verificar`. La instancia pone en el rótulo de la base exactamente la huella que recibió en `{base}`.
Si el armado falla, no se tocó nada: queda como estaba y cuenta como un intento fallido. Si falla después,
`volver_propia` → sano sobre la base anterior → `verificar`.

**Orden de un intento con `programa`.** `instalar_programa` → imprime la versión pedida (se la mide hasta
`espera_salud_s`) → `verificar_programa`. Si algo falla, `volver_programa` con la versión de hoy → imprime esa versión →
`verificar_programa`. Si la vuelta atrás falla, escala como una imagen.

**Tras un corte.** Un reinicio a medias se resuelve midiendo el arranque: si cambió, volvió todo lo que corría y
`verificar_servidor` da cero, está hecho (y cuenta como estreno si lo era); si no cambió pasado `espera_reinicio_s`, no se
aplicó; mientras el servidor recién arranca, espera; si arrancó y no volvió todo, escala. Para que esto pase cuando el
vigía corre en el mismo servidor, la instancia corre una pasada de `aplicar` al arrancar. Un armado a medias con el servicio sobre la base de siempre es «no aplicado». Una copia a medias con el servicio corriendo lo de siempre es «no aplicado». Una copia a medias con el
servicio detenido, o una restauración a medias, es ambiguo: no se mide cómo quedaron los datos desde afuera. El aviso
dice la marca de la copia de ese intento. Un programa a medias se resuelve midiendo la versión que imprime, sin repetir
ninguna acción que cambie algo: si imprime la nueva y pasa `verificar_programa`, está hecho; si imprime la de antes y
pasa `verificar_programa`, quedó como estaba; si imprime otra, no verifica o no se la puede leer, escala.

**Compuertas**, en este orden; la primera que frena deja la candidata «bloqueada» y el acta dice cuál:

1. Versión: `pasaría`.
2. Tipo de acción: la pieza declara uno y está en `playbooks`.
3. Acciones: el servidor define todas las del tipo.
4. Estreno: el tipo ya se aplicó bien una vez, o la pasada es `--presente`.
5. Imagen fija: se conoce la huella de la versión propuesta.
6. Vuelta atrás: se conoce la huella de la imagen de hoy.
7. Servicios: cada contenedor que usa la imagen es un servicio de compose que se puede nombrar sin ambigüedad.
8. Sin escalar.
9. Sin deriva (0.6.0): ninguno de sus servicios tiene una deriva abierta (§10). El vigía no aplica encima de algo que no
   sabe quién cambió. No cuenta para `trabada`: la deriva ya llamó a una persona.
10. Arreglo comprobado, si la candidata entra antes de la maduración ordinaria (`anticipada`) o es urgente por un KEV:
   el escáner vuelve a revisar la versión propuesta (por su referencia con huella, sin usar el escaneo guardado) y ya no
   encuentra esas fallas. Sin un escáner para ese servidor (el local o el propio de una hoja), no pasa.
11. Respaldo: `respaldo_vigente` salió con cero. Va después de las demás porque es la única que corre un comando del
    servidor; solo la sigue el cierre.
12. Cierre de la ventana (0.6.0-dev.4): por lo que se estima que tarda, el intento termina antes de que cierre la ventana
    en que está (su `hasta`). Se mira con la hora de ese momento, antes de 10 y otra vez justo antes de 11: si ya no
    entra, esos comandos no se corren (un escaneo largo no deja correr un respaldo que ya no entra). Si lo estimado no
    entra entero en ninguna de las ventanas en que puede entrar esa candidata (la ordinaria y, si es de una clase diaria,
    la diaria), frena en **largo de la ventana**, que solo destraba una persona; si entra en otra, espera esa y no es
    trabada. De la diaria cuenta lo que la candidata puede usar de verdad: sin lo que le tapa la ordinaria (que tiene
    prioridad) los días que hay las dos; si la ordinaria la parte en dos, el pedazo libre más largo, no la suma. Entre
    los días vale el mayor: un día sin ordinaria, la diaria cuenta entera. Con `--presente` no hay ventana, y tampoco
    esta compuerta.

El tipo `reinicio` cambia 5 a 7 por **arranque medible**: la foto dice cuándo arrancó el servidor. El tipo `programa`
cambia 5 a 7 por **vuelta atrás**: la versión de hoy y la propuesta tienen forma de versión (§3). Ninguno de los dos
pasa por la 9.

Además: la ventana (o `--presente`), un servidor por día de ventana, el archivo `PAUSA`, el tope `max_por_ventana` si la
instancia lo declara y, para el reinicio, que nada haya fallado antes en la misma pasada (va último).

**Lo que limita una ventana es su cierre, no una cantidad (0.6.0-dev.4).** La pasada mira la ventana solo al empezar; lo
que cuida que no siga después del cierre es la compuerta 12. Una candidata que no entra queda bloqueada y la pasada sigue
con las demás: una más corta puede entrar.

- **La estimación.** Lo que tardó el más lento de los últimos tres intentos aplicados del mismo tipo en ese servidor, más
  la mitad y al menos cinco minutos. En `imagen`, `datos` y `propia` se cuenta por servicio y se multiplica por los
  servicios de la candidata. Sin ninguno aplicado, el valor de fábrica del tipo, que la instancia cambia con
  `duracion_s`: 1200 s `imagen`, 1800 `datos` y 3600 `propia` (por servicio), 1800 `reinicio` y 900 `programa`. Una
  falla no dice cuánto tarda una aplicación entera: si uno de los últimos tres intentos falló y, contado igual (por
  servicio recorrido, más la mitad), da más, vale ese; si da menos, no baja nada. Lo desconocido estima de más, nunca de menos: ante la
  duda, no se empieza.
- **Lo que se anota.** Lo que tardó un intento, desde que la candidata pasa a `aplicando` hasta que se sabe cómo quedó,
  solo si el ejecutor lo siguió de punta a punta en una misma pasada, y sobre cuántos servicios llegó a pasar (una falla
  en el primero de diez cuenta uno). Se mide con un reloj monótono del proceso, que no salta si cambia la hora; si en el
  medio la hora del servidor y ese reloj difieren en más de un minuto (un salto de la hora o el equipo suspendido), la
  muestra no se guarda. Uno que un corte interrumpió (también el reinicio que corta al propio vigía) no se anota: no se
  sabe cuánto tardó. Un estado de una versión anterior no tiene nada anotado: estima con los valores de fábrica.
- **La hora del cierre.** La del servidor. Si en la ventana la hora del servidor salta, vale el cierre más temprano.
- **El tope por cantidad.** `max_por_ventana` es opcional: sin declararlo no hay. Declarado, vale como antes para todo
  menos el reinicio, que no cuenta para ningún tope por cantidad. El reinicio sigue yendo último, solo si la pasada salió
  limpia, y también tiene que terminar antes del cierre.

**Dos ventanas.** La ordinaria (`ventana`) toma todas las candidatas. La diaria (`ventana_urgente`, todos los días de
fábrica) toma solo las de una clase `diaria` que ya pasarían (§3), en el servidor que ya la tomó ese día o, si no, en el
que tiene la de plazo más corto. Cada una lleva su propio cierre y, si se declara, su propio tope. Cada candidata que
entró sin esperar la maduración ordinaria deja una noticia.

**Varios servicios con la misma imagen.** Se aplican de a uno. Si uno falla y quedó como estaba, los que ya habían
cambiado vuelven también; con `datos` eso no se hace a ciegas: se escala. Una candidata se intenta una sola vez por pasada.

**Resultado de una candidata.** `aplicada`; `falló; quedó como estaba` (a la segunda se escala y se avisa); o `falló y la
vuelta atrás también` (se escala, se avisa y la ventana se frena ahí).

**El aviso.** Cada evento de la cola de avisos (§7) deja su archivo (§5) y, si la instancia definió `aviso`, se le pasa
ese archivo a ese comando. Por dónde llega a una persona (un chat, un mail) lo decide la instancia: el canal no puede
depender de lo que el vigía actualiza.

## 7. Incidentes: cuándo se llama a una persona

Un aviso por incidente, un recordatorio por día mientras siga abierto y uno cuando se cierra. Nunca un aviso de éxito,
salvo la noticia de una aplicación por urgencia (y las del sello, §10). Lo que no se pudo medir no abre ni cierra un
incidente.

**La cola de avisos.** El aviso no va en la fila del incidente, que una reapertura reemplaza: va en una cola durable, en
el estado, aparte de los incidentes. Cada vez que un incidente se abre (o se vuelve a abrir) se cuenta una apertura, N.

- **Quién escribe.** Quien abre o cierra un incidente deja el evento pendiente («se abrió la apertura N», «se cerró la
  apertura N») en la misma transacción que cambia el incidente, con el permiso de escritura tomado antes de leerlo:
  ningún otro proceso escribe en el medio. Una noticia es un evento suelto, con su propio identificador: no ocupa el de
  un incidente, y la misma noticia no se encola dos veces. El recordatorio lo deja quien avisa, cuando el último aviso
  de esa apertura salió hace un día o más y no tiene nada pendiente.
- **Quién marca.** Quien avisa, con el candado de los avisos (§9): toma los pendientes en el orden en que pasaron, anota
  que empieza a mandar cada uno **antes** de llamar al canal y lo marca como enviado, por su número de evento, recién
  cuando el comando de aviso sale con cero. Si no, se reintenta en la pasada siguiente, y lo que sigue de ese incidente
  espera: no se adelanta a lo que no salió. Dos procesos no mandan a la vez: el segundo espera el candado y encuentra
  marcado lo que ya salió.
- **Un corte o un canal que falla.** Un evento que se empezó a mandar y no se marcó vuelve a salir: un aviso repetido es
  preferible a uno perdido. Como pudo haber llegado, el cierre de su apertura también se avisa.
- **Lo que ya no hace falta.** Al cerrarse una apertura, lo suyo que nadie empezó a mandar se retira: un recordatorio y,
  si nunca se empezó a mandar, su aviso. En ese caso el cierre no se anuncia: no se avisó nada que cerrar.

Así, si mientras sale el aviso de un incidente otro proceso lo cierra y lo vuelve a abrir, salen el aviso de la apertura
vieja, su cierre y el de la nueva, en ese orden. Lo que ya salió, o se retiró, se borra de la cola a los 90 días. Que una noticia ya
salió se guarda aparte (una marca `noticia:<identificador>` en el estado) y no se borra con la cola: la misma noticia no
sale de nuevo tras la limpieza. Los recordatorios se calculan con una sola consulta agrupada y el índice
`avisos_por_incidente` (el estado viejo lo recibe al abrirse), para que la transacción de escritura sea corta.

| Incidente | Se abre | Se cierra |
|---|---|---|
| `roto-<candidata>` | vuelta atrás fallida, algo a medias con datos, o un reinicio que no volvió bien. Bloquea el servidor | solo `resuelto`: ver la versión no prueba que funcione ni que hayan vuelto todos los servicios |
| `ambiguo-<candidata>` | un corte dejó algo que no se puede acreditar. Bloquea el servidor | solo `resuelto` |
| `fallo-<candidata>` | una candidata no entró en dos intentos | la candidata se cierra o se descarta |
| `plazo-<candidata>` | se venció el plazo de la candidata | la candidata se cierra; cambia la versión de la que parte (§3), o el plazo del reinicio, y el plazo nuevo no venció |
| `estreno-<tipo>` | una candidata frena solo por el estreno | el tipo se estrena |
| `trabada-<candidata>` | dos ventanas seguidas frena en la misma compuerta de persona (acciones, imagen fija, vuelta atrás, servicios, arranque medible, largo de la ventana) | pasa esa compuerta o la candidata se cierra |
| `respaldo:<servidor>` | dos ventanas seguidas sin respaldo vigente | `respaldo_vigente` vuelve a dar cero |
| `sin-medir-<servidor>` | más de un día sin poder medir el servidor o listar sus contenedores | se lo vuelve a medir |
| `escaner-<servidor>` | con escáner para ese servidor (el de la instancia o el suyo), más de un día sin resultado para alguna imagen | da resultado para todas |
| `fuentes-<servidor>` | más de tres días con piezas públicas que no se pueden comparar con lo publicado (salvo las que la configuración deja sin fuente) | se las vuelve a comparar |
| `fuente-kev` | más de tres días sin poder leer la lista KEV | se la vuelve a leer |
| `sistema-desatendidas-<servidor>` | la rutina desatendida del sistema está apagada | se prende |
| `sistema-seguridad-<servidor>` | un mismo parche de seguridad del sistema (paquete y versión) pendiente por más de `sistema_plazo_h` | ya no queda ninguno con esa antigüedad |
| `kev:<servidor>:<pieza>` | una pieza expuesta tiene un KEV sin arreglo publicado | un escaneo válido y la lista KEV leída dicen que ya no, o la pieza dejó de correr |
| `kevimg:<servidor>:<pieza>` | una pieza expuesta tiene un KEV con arreglo pero no hay imagen nueva que aplicar (tampoco cuenta una candidata que el escáner comprobó que no arregla ninguno), por más que el plazo `kev_expuesto` | aparece una candidata que lo arregla o que no se pudo escanear, o lo anterior |
| `plazos-incumplibles` | para alguna clase, la maduración más el período de su ventana no cabe en su plazo (§3) | la configuración cambia y caben |
| `soporte-<servidor>-<pieza>` | faltan menos de `aviso_soporte_dias` para el `soporte_hasta` de su rama | la configuración cambia la rama o la fecha (si con los valores nuevos sigue cerca, se abre de nuevo), o la pieza deja de correr |
| `pausa` | el archivo `PAUSA` tiene más de `pausa_max_dias` | se borra |
| `maquinas-censo`, `maquina-…` | el censo de máquinas no se puede leer; una esperada falta o está detenida; una corre sin que la lea un servidor del vigía y sin estar excluida a propósito (`sin_vigia`); una entrada trae el nombre o el estado fuera de forma (`maquina-fuera-de-forma-<nombre saneado>`) | deja de pasar |

Los de la vigilancia continua (`chequeo-<nombre>`, `chequeo-sin-medir-<nombre>`) están en §9; los del sello
(`deriva-…`), en §10, y los de los equipos (`equipo-…-<nombre>`), en §11.

## 8. Lo que solo informa

- **Una hoja remota con escáner propio** (`servidores[].escaner`): un comando de la instancia, en lista, que corre el
  escáner en la hoja y devuelve su salida; se le agrega la imagen (el ID de una que corre, o la referencia con huella de
  una propuesta). Con él, la hoja tiene vulnerabilidades, clases, urgencia y la compuerta de arreglo comprobado. Sin él,
  queda como antes: «desconocido». Si pasa por ssh, la instancia trata la imagen como un dato (regla 9).

- **Censo de máquinas virtuales** (`maquinas`): un archivo que deja la instancia, `{"tomada", "maquinas": [{"nombre",
  "estado"}]}`, con `estado` en `corriendo`, `apagada` u otro; se compara con las esperadas (`{servidor, apagada,
  sin_vigia}`). No enciende ni apaga nada. Una entrada con el nombre o el estado fuera de forma no invalida el
  resto: se informa aparte, con el nombre saneado (solo letras, dígitos, `.`, `_` y `-`, recortado, más un sufijo de
  su huella), y no se toma por ausente ni detenida. Una entrada que no es un objeto con un nombre de texto sí invalida
  el archivo entero.
- **Repositorios montados** (`repos`): el commit local (un comando de lectura de la instancia) contra la punta de su rama
  en el remoto, por https y el protocolo de git, sin credenciales. `al día`, `distinto del remoto` o `desconocido`. No
  propone nada: un addon se actualiza por su carril.

## 9. Vigilancia continua: `chequear` y `latido` (0.6.0)

Un motor, muchos sensores. Lo propio de cada aplicación (su salud, su cola, sus alertas) queda como un **chequeo**: un
sensor que el vigía corre con su cadencia y que solo dice `bien`, `mal` o `desconocido`. Decide el vigía: abre y cierra
los incidentes y avisa (§7). Así, un vigilante suelto se retira cambiando un servicio entero por una línea de
configuración y un script que solo lee.

**`python -m vigia chequear --config …`**, para un temporizador de cada 5 minutos. Lleva su propio candado
(`<estado_dir>/chequeo.candado`, con las reglas del de la corrida): no espera a una corrida larga, y dos pasadas de
`chequear` nunca se encuentran. Corre los chequeos que tocan según su `cada_min`, con un minuto de margen porque el
temporizador no es exacto (un reloj que vuelve atrás no los deja sin correr). Anota cada uno apenas lo mide, avisa lo
pendiente en la misma pasada y, si terminó, late. No mira `PAUSA`: no aplica nada. Sale con 0 si la pasada terminó
(aunque un chequeo dé mal: eso lo avisa el vigía), 2 con la configuración inválida y 3 si hay otra pasada de `chequear`
en curso.

**Chequear no escribe.** Un chequeo nunca escribe en un servidor: es un GET por https, una conexión TLS que solo lee el
certificado, una consulta RDAP o un comando de lectura que declara la instancia (como el de `repos`). Las URL son solo
https, sin credenciales, y lo único que sale es lo que la instancia declaró. **Un chequeo no sigue redirecciones:** el
estado que mide es el de la URL declarada, y una redirección es ese estado (un 302 es «mal» si no está en `estados`; en
`dominio`, «desconocido»). El RDAP que se declara es el del registro del dominio, no un servicio que redirige a él.

**Tipos.** Todos llevan `nombre` (único, en minúsculas, dígitos y guiones; `sin-medir-…` queda reservado), `tipo`,
`cada_min`, `tolerancia_min` (de fábrica, 10) y `tope_s` (de 1 a 300).

| Tipo | Claves | `bien` | `mal` | `desconocido` |
|---|---|---|---|---|
| `https` | `url`; `estados` (de fábrica, `[200]`); `contiene`, opcional | el estado está en `estados` y, si se pide, el cuerpo contiene el texto | otro estado (también una redirección, que no se sigue), el cuerpo sin el texto, o no se llega: sin conexión, un certificado que no valida. Lo que se mide es que se llegue | un error inesperado |
| `certificado` | `host`; `puerto` (443); `dias_minimos` (21) | al certificado, validado con las autoridades del sistema y contra ese nombre, le quedan al menos `dias_minimos` días | le quedan menos, o no valida: vencido, de otro nombre o de una autoridad desconocida. Se llegó y lo que presenta está mal | la conexión falla, o el certificado no dice cuándo vence |
| `dominio` | `url` del RDAP; `dias_minimos` (30) | al dominio le quedan al menos `dias_minimos` días (el evento `expiration` más cercano) | le quedan menos, o ya venció | una respuesta distinta de 200 (también una redirección, que no se sigue), una consulta que falla o una respuesta que no se entiende: sin `expiration`, o con uno ilegible (una fecha que no es RFC 3339 válida, también por un desplazamiento horario fuera de rango) |
| `comando` | `comando`, en lista | sale con cero | sale con otro código | no existe, no termina en `tope_s` o lo corta una señal |

`cada_min` de fábrica: 5 para `https` y `comando`, 60 para `certificado` y 1440 para `dominio` (un servidor de RDAP limita
las consultas). `tope_s` de fábrica: 20, 20, 30 y 60. Cualquier otro error al medir es `desconocido`, nunca `bien`, y no
frena a los demás chequeos.

**Lo que ve el sensor.** De un `comando`, la primera línea de su salida (si no dice nada, la de su salida de errores),
saneada (solo caracteres imprimibles y hasta 200), va al detalle y al texto del incidente: es el sensor de una aplicación
y tiene que decir qué ve. Se leen hasta 64 KiB y el resto se descarta.

**Incidentes.**

| Incidente | Se abre | Se cierra |
|---|---|---|
| `chequeo-<nombre>` | lleva `tolerancia_min` minutos en `mal`, contados desde la primera medición en mal (con 0, en seguida; con un `cada_min` mayor, en la medición siguiente) | vuelve a `bien`. `desconocido` no lo abre, no lo cierra y no reinicia la cuenta |
| `chequeo-sin-medir-<nombre>` | lleva más de un día en `desconocido` | se lo vuelve a medir, bien o mal |

Un chequeo que la configuración deja de declarar cierra sus dos incidentes (lo decidió una persona al sacarlo) y olvida su
historia: si se lo declara de nuevo, empieza de cero.

**Avisos.** Salen en la misma pasada, por el mismo camino que todos (§6, «El aviso»; §7): lo urgente ya no espera a la
corrida diaria. La corrida o el ejecutor y `chequear` pueden avisar a la vez, así que avisar lleva su propio candado
(`<estado_dir>/aviso.candado`) y un aviso no sale dos veces (salvo tras un corte antes de marcarlo, §7). Si no se
consigue en 30 s, esa pasada no avisa nada y lo pendiente sale en la siguiente.

**`latido`.** Un comando de la instancia, en lista, para un monitor fuera de banda que avisa cuando el latido deja de
llegar: el vigía no puede avisar que está muerto. Se llama al final de cada corrida, de cada pasada del ejecutor y de cada
`chequear` que terminaron bien (una pasada que falla no late), con dos argumentos: qué terminó (`corrida`, `ejecutor` o
`chequeo`) y cuántos incidentes hay abiertos (`desconocido` si no se pudieron contar). Tiene un minuto. Si falla, no frena
nada ni se reintenta: el monitor se entera porque deja de llegar. `salud` sigue igual, y `chequear` no toca
`latido.json`.

## 10. Sello: lo que cambia sin que lo cambie el vigía (0.6.0)

El vigía sabe qué cambió él. Lo que cambia sin él (un despliegue a mano, otra herramienta, alguien que entró) puede ser
legítimo o no: lo decide una persona.

**Qué se sella.** Con `sello: true` en un componente (o en `por_defecto`, para todos), cada servicio de esa pieza: los ID
de imagen con que corren sus contenedores en marcha (`running`). Un contenedor detenido, o que se detuvo entre la lista y
la inspección, no cuenta. Un servicio se nombra `proyecto/servicio` en compose y, si no, por el nombre
del contenedor. Con `sellado: true` en un repositorio de `repos`, su commit local. Lo sellado se guarda en el estado.

**Cuándo se mira.** En cada corrida; en cada pasada del ejecutor, también la que no aplica nada (fuera de la ventana, sin
servidor para hoy o con el servidor esperando a una persona); y, si se declara `sello.cada_min` (de 1 a 10080), en
`chequear`, con su mismo margen. Un servidor donde el ejecutor tiene un paso o un intento abierto no se mira, y tampoco
si el ejecutor se movió mientras se lo medía: el que está cambiando algo es el vigía. Queda para la mirada siguiente.
Esa validación y la decisión sobre el sello son una sola transacción de la base, con el permiso de escritura tomado
desde el principio: el ejecutor deja su intención con una escritura antes de cambiar algo, así que o se movió antes (y
no se decide nada) o espera y se mueve después, sobre lo ya decidido.

| Caso | Qué hace |
|---|---|
| un servicio o un repositorio que aparece por primera vez | se sella y deja una noticia (una por servidor y mirada) |
| corre lo sellado | nada; si había una deriva abierta, se cierra |
| corre otra cosa, y no la cambió el vigía | abre `deriva-<servidor>-<servicio>` o `deriva-repo-<nombre>`: «corre otra cosa que lo sellado, y no la cambió el vigía». El texto dice cómo aceptarlo |
| no se pudo medir, o el servicio no tiene ningún contenedor en marcha | nada: lo que no se mide no abre ni cierra, y de lo que no corre no se sabe qué correría. Ni se sella ni cierra una deriva; su sello y su deriva quedan como estaban |
| una aplicación o una vuelta atrás del vigía, ya verificadas (también la que se resuelve tras un corte) | lo que quedó corriendo se sella antes de dar el intento por cerrado |
| algo que el ejecutor deja roto o a medias (`roto-…`, `ambiguo-…`) | el sello de los servicios que ese intento tocó (los que dejaron en el diario la intención de aplicar, volver, copiar o reponer) queda suspendido: no es una deriva, lo cambió el vigía. Los que el intento no llegó a tocar se siguen mirando. Cuando el incidente se cierra (`resuelto`), lo que corre se sella y deja una noticia |
| la configuración deja de sellarlo (o deja de declarar el servidor o el repositorio) | se olvida y su deriva se cierra: lo decidió una persona |

**El pase.** `python -m vigia sellar --config … <servidor> <servicio|repo>` (§5) mide en ese momento lo que corre y lo deja
como lo sellado; la deriva se cierra. Así entra un despliegue legítimo. Acepta `proyecto/servicio` o solo el servicio si
no hay dos con ese nombre. No sella lo que no se pudo medir, ni lo que no corre (un servicio sin contenedores en
marcha), ni algo sin sello, ni en un servidor donde el ejecutor tiene algo abierto o se movió mientras se medía (la
misma validación, en la misma transacción que el pase).

**Con una deriva abierta** el ejecutor no aplica nada sobre ese servicio (§6, compuerta 9).

| Incidente | Se abre | Se cierra |
|---|---|---|
| `deriva-<servidor>-<servicio>` | un servicio sellado corre otra cosa, y no la cambió el vigía | vuelve a lo sellado, `sellar`, o la configuración deja de sellarlo |
| `deriva-repo-<nombre>` | el commit local de un repositorio con `sellado` cambió | vuelve al sellado, `sellar`, o la configuración deja de sellarlo |

## 11. Equipos: lo que se actualiza por su vía (0.6.0)

Un host de hipervisor, un controlador de dominio, un almacenamiento o un gateway se actualizan por su propia vía. El vigía
no aplica nada ahí: lee y llama a una persona si no se están actualizando.

**Qué se declara.** En `equipos`, cada uno con `nombre` (en minúsculas, dígitos y guiones), `lector` (un comando de la
instancia, en lista, que solo lee) y `tope_s` (de 1 a 600; de fábrica, 120). Se lee en cada corrida.

**La lectura** (`esquema: 1`), lo que imprime el lector, en UTF-8 (con o sin BOM), hasta 1 MiB:

```
{"esquema": 1, "tomada": <segundos>, "version": texto | null, "disponible": texto | null,
 "pendientes": [{"nombre", "seguridad": bool}] | null, "reinicio_pedido": bool | null,
 "automaticas": bool | null, "ultima_instalacion": <segundos> | null}
```

Se reconstruye campo por campo, como la foto (regla 3): un campo de más o de menos, un tipo distinto, un texto fuera de
forma, una hora que no se puede representar como fecha o una lectura de hace más de `foto_vigencia_s` invalidan la
lectura entera: esa lectura es «desconocido» y la corrida sigue con los demás. `null` es «no se pudo medir»: no abre ni
cierra el incidente de ese campo. Un lector que falla, no termina en `tope_s` o imprime otra cosa es «desconocido».

| Incidente | Se abre | Se cierra |
|---|---|---|
| `equipo-sin-medir-<nombre>` | más de un día sin una lectura válida | hay una lectura válida |
| `equipo-automaticas-<nombre>` | las actualizaciones automáticas están apagadas | se prenden |
| `equipo-seguridad-<nombre>` | un pendiente de seguridad, por su nombre, lleva más de `sistema_plazo_h` | no queda ninguno con esa antigüedad |
| `equipo-reinicio-<nombre>` | pide reiniciar hace más de `sistema_plazo_h` | ya no lo pide |
| `equipo-version-<nombre>` | hay una `disponible` distinta de `version` desde hace más que el plazo `ordinario`, contado desde que esa `version` quedó atrás (si se actualiza y sale otra, empieza de nuevo) | `version` alcanza a `disponible`, o cambia y el atraso nuevo todavía no llega al plazo |

Un equipo que la configuración deja de declarar cierra sus incidentes y olvida su historia.

**El lector de ejemplo para Windows** (`ejemplo/equipo-windows.ps1`) lee Windows Update, el registro y la directiva de
actualizaciones; no instala, no baja ni cambia nada. Una búsqueda de Windows Update que no terminó bien del todo (un
resultado distinto de «salió bien», o con advertencias: puede ser parcial) da `pendientes: null`, nunca una lista vacía.
**No se probó contra un equipo real.**
