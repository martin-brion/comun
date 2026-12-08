# vigia · vigía de parches

Mira qué corre en cada servidor, lo compara con lo publicado, deja registro y, en su ventana, aplica lo que pasa todas las
compuertas. Nace de la especificación del vigía que ya corría de un lado; se escribe de cero para que los dos lados usen
la misma pieza. Desde 0.5.0 cubre también lo que ese vigía miraba y este no (máquinas virtuales, repositorios montados,
KEV sin arreglo, el vigía caído), así que alcanza con uno solo.

La meta es que trabaje sin supervisión: llama a una persona solo por lo que no puede resolver solo (CONTRATO §7), y lo
que se arregla solo no lo avisa.

Solo biblioteca estándar de Python (3.9 en adelante). No es un plugin del bot: es un servicio del servidor.

## Qué hace

**Observar** (`python -m vigia correr`):

1. **Foto** de cada servidor (`vigia/foto.py`): distribución, kernel, reinicio pedido, paquetes pendientes y su origen,
   contenedores en marcha y sus imágenes. Un solo archivo que corre sin instalar nada: `python3 - < foto.py`.
2. **Fuentes**: el índice público de Docker Hub, cualquier registro OCI aprobado en la configuración y la lista de
   vulnerabilidades explotadas (KEV). Solo https, sin credenciales. Una imagen propia nunca se nombra hacia afuera.
3. **Análisis**: para cada imagen, la versión que corre (aunque esté detrás de una etiqueta flotante), el paso más chico
   disponible, su tamaño (parche, menor, mayor) y si pasaría la compuerta de versión. Para una imagen propia con base
   declarada, si la base se renovó después de armarla.
4. **Estado**: cada candidata guarda cuándo se detectó; el plazo se cuenta desde ahí y sobrevive a los reinicios. Si la
   pieza se actualiza a mitad de camino (cambia la versión de la que parte), el plazo empieza de nuevo.
5. **Sistema**: el reinicio que pide la rutina desatendida de la distribución es una candidata más (pieza `sistema`).
6. **Clases**: si lo que corre tiene fallas altas o KEV, el escáner mira también la propuesta; el plazo, la maduración y
   la ventana salen de lo que la propuesta arregla. Un KEV que deja de estar, en una pieza `expuesto`, pide un día y
   entra en la ventana diaria; una falla alta arreglada, unos días. Lo que entra antes de la maduración ordinaria se
   comprueba de nuevo antes de aplicarlo. También: la misma versión rearmada con el arreglo, y una rama de soporte
   declarada con su fin.
7. **Programas** (0.6.0): lo que corre fuera de los contenedores (el escáner, la herramienta de respaldo, el motor de
   contenedores) es una pieza más, `programa/<nombre>`. La versión que corre la imprime un comando de lectura; la nueva
   sale de las publicaciones de su repositorio público o, si es un paquete del sistema, de los pendientes de la foto:
   solo si es posterior por la comparación de versiones de Debian y estable (un retroceso o una preliminar se informan).
8. **Equipos** (0.6.0): lo que se actualiza por su vía (un hipervisor, un controlador de dominio). Un lector de la
   instancia, que solo lee, dice qué versión corre, qué tiene pendiente, si pide reinicio y si se actualiza solo. El
   vigía no aplica nada ahí: avisa si no se está actualizando (CONTRATO §11).
9. **Sello** (0.6.0): lo que cambia sin que lo cambie el vigía abre `deriva-…`; `python -m vigia sellar` es el pase de
   un despliegue legítimo (CONTRATO §10).
10. **Incidentes** de lo que dura y solo una persona resuelve: servidor sin medir, parches de seguridad que no entran,
   KEV sin arreglo en algo expuesto, máquina virtual ausente, pausa de más, plazos que la configuración no puede
   cumplir, fin de soporte cerca.
11. **Registro**: una ficha Markdown por corrida, con índice, un resumen corto para una persona y un latido para un
   monitor de afuera (`python -m vigia salud`).

**Aplicar** (`python -m vigia aplicar`): una pasada del ejecutor.

1. Si existe `<estado_dir>/PAUSA`, no hace nada.
2. Resuelve lo que un corte dejó a medias, midiendo. No repite ninguna acción.
3. Fuera de la ventana no sigue (salvo `--presente`). Un servidor por ventana. En la ventana de urgencia solo toma lo
   urgente, sin esperar la maduración y después de comprobar con el escáner que la versión nueva ya no tiene la falla.
   Lo que limita la ventana es su cierre, no una cantidad (0.6.0-dev.4): antes de empezar cada candidata estima cuánto
   va a tardar y, si no termina antes del cierre, no la empieza y sigue con las demás.
4. Observa de nuevo y, para cada candidata, pasa las compuertas en orden: versión, tipo de acción habilitado, acciones
   definidas, estreno, imagen fija por huella, vuelta atrás exacta, servicios, sin escalar, sin deriva, respaldo
   vigente y cierre de la ventana.
5. Para cada servicio que usa la imagen: deja la intención en el diario, llama `aplicar_imagen`, espera a que el servicio
   corra **con esa imagen** y esté sano, y llama `verificar`. Si algo falla, llama `volver_imagen` con la referencia
   exacta que había y verifica de nuevo. Una pieza con datos se copia antes y, si falla, se repone esa copia primero.
   Un programa: `instalar_programa`, espera a que imprima la versión pedida y llama `verificar_programa`; si algo falla,
   `volver_programa` con la versión exacta que había.
6. El reinicio del servidor va último: mide el arranque, reinicia, espera que vuelva todo y verifica.
7. Lo que el vigía cambió y verificó queda sellado. Cada pasada, aunque no aplique nada, mira también el sello.
8. Deja un acta con cada compuerta y, si hace falta una persona, un aviso. Un estreno pendiente o una candidata trabada
   dos ventanas seguidas también se avisan: nada queda frenado en silencio.

**Vigilar** (`python -m vigia chequear`, cada 5 minutos; CONTRATO §9): un motor, muchos sensores.

1. Corre los **chequeos** que tocan según su `cada_min`, con su propio candado: no espera a una corrida larga.
2. Cada uno dice `bien`, `mal` o `desconocido`. `https`: un GET a una URL, con el estado y, si se pide, un texto
   esperados; no llegar es «mal». `certificado`: los días que le quedan al certificado de un servidor, validado con las
   autoridades del sistema. `dominio`: los días que le quedan al dominio, por RDAP (una fecha que no es RFC 3339 válida
   es «desconocido»). `comando`: un sensor de la instancia, que solo lee y dice qué ve en su primera línea; cero es
   «bien». Un chequeo no sigue redirecciones: mide la URL declarada, y una redirección es su estado (para el RDAP, se
   declara el del registro del dominio).
3. Lo que lleva mal más que su tolerancia (10 minutos de fábrica) abre `chequeo-<nombre>`, con lo que vio el sensor, y lo
   avisa en la misma pasada; se cierra cuando vuelve a estar bien. Lo que no se puede medir no abre ni cierra nada; si
   dura más de un día, abre `chequeo-sin-medir-<nombre>`.
4. Al final de cada corrida, pasada del ejecutor y `chequear` que terminaron bien, llama el **latido** de la instancia:
   un monitor fuera de banda avisa cuando deja de llegar.

Así, la salud de una aplicación, la cola de un correo o las alertas de un almacenamiento dejan de ser un vigilante
aparte: son una línea de `chequeos` y un script que solo lee.

Lo que no se pudo saber queda «desconocido». Nunca «al día», nunca «cero vulnerabilidades».

## Lo que el ejecutor no sabe hacer por sí mismo

Nada en un servidor. Llama **acciones con nombre**, de una lista cerrada, que la instancia define como comandos en lista:

| Acción | Recibe | Tiene que |
|---|---|---|
| `respaldo_vigente` | nada | salir con cero solo si hay un respaldo verificado del día |
| `aplicar_imagen` | `{servicio}`, `{referencia}` | dejar ese servicio corriendo con esa imagen fijada por huella |
| `verificar` | `{servicio}` | probar que el servicio funciona de verdad, no solo que arrancó |
| `volver_imagen` | `{servicio}`, `{referencia}` | dejarlo corriendo con la imagen anterior |
| `respaldar_datos` | `{servicio}`, `{marca}` | detener el servicio, copiar sus datos bajo esa marca, comprobar la copia y dejarlo detenido |
| `restaurar_datos` | `{servicio}`, `{marca}` | detenerlo, reponer exactamente esa copia y dejarlo detenido |
| `construir_propia` | `{servicio}`, `{base}` | armar la imagen propia de ese servicio, la misma versión, sobre esa base, con la base en sus rótulos, y probarla aislada; sin tocar lo que corre y conservando la de hoy |
| `aplicar_propia` | `{servicio}`, `{base}` | dejar el servicio corriendo con la imagen armada sobre esa base |
| `volver_propia` | `{servicio}`, `{base}` | dejarlo corriendo con la imagen armada sobre la base anterior |
| `reiniciar` | nada | reiniciar el servidor |
| `verificar_servidor` | nada | probar que el servidor quedó bien después de arrancar |
| `instalar_programa` | `{programa}`, `{version}` | bajar esa versión del programa, verificar su firma e instalarla |
| `verificar_programa` | `{programa}` | probar que el programa funciona de verdad |
| `volver_programa` | `{programa}`, `{version}` | instalar la versión que corría antes |

Toda acción de un servicio puede usar también `{proyecto}`, el proyecto de compose: hace falta cuando dos proyectos tienen
un servicio con el mismo nombre.

La salida de una acción no se guarda: solo si salió con cero. Los valores se validan antes de armar el comando.

Cinco tipos de acción (`playbook`):

- `imagen`, para un servicio cuya vuelta atrás es volver a la imagen anterior. **No sirve para una pieza que migra datos
  al actualizarse** (una base, un servidor de chat, un forge): volver a la imagen no deshace la migración.
- `datos`, para esas piezas. Copia los datos del servicio justo antes, con una marca de ese intento. Si la versión nueva
  falla, repone esa copia y después levanta la imagen anterior. Usa las seis acciones.
- `propia`, para una imagen que arma la instancia. Cuando su base tiene una versión nueva, la rehace igual sobre esa base,
  la prueba aislada, la pone a correr, la verifica y, si algo falla, vuelve a la que había. Para saber qué base tiene, la
  imagen tiene que decirlo en sus rótulos (`org.opencontainers.image.base.name` y `.base.digest`): la instancia los pone
  al armarla.

- `reinicio`, para la pieza `sistema`. **No tiene vuelta atrás**: va último en la pasada, nunca después de una falla, y
  si el servidor no vuelve o no vuelve todo lo que corría, escala. Si el vigía corre en el mismo servidor, el reinicio lo
  corta: la instancia corre una pasada de `aplicar` al arrancar y esa pasada lo resuelve midiendo.
- `programa`, para un programa de `programas`. Lo que se mide es la versión que imprime; su vuelta atrás es instalar la
  versión exacta de hoy. Verificar la firma de lo que baja es de la instancia.

**El aviso.** Cada incidente deja un archivo y, si la instancia definió `aviso`, se lo pasa a ese comando. Una instancia
avisa por chat y otra por mail: el vigía no sabe cuál, y el canal no puede depender de lo que el vigía actualiza. Los
avisos van en una cola durable, en el estado (CONTRATO §7): quien abre o cierra un incidente deja el evento pendiente
(«se abrió la apertura N», «se cerró la apertura N») en la misma transacción, y quien avisa anota que lo empieza a
mandar antes de llamar al canal y lo marca como enviado, por su número, recién cuando el canal lo acepta. Un corte antes
de marcarlo lo vuelve a mandar: un aviso repetido es preferible a uno perdido. Si el incidente se cierra y se vuelve a
abrir mientras sale su aviso, salen ese aviso, su cierre y el de la reapertura, en orden. El archivo se llama como el
incidente; si su identificador tiene caracteres que no van en un nombre de archivo (`/`, `.`, `:`), se cambian por `-` y
se agrega, después de un punto, una huella del identificador, para que dos incidentes no compartan archivo (CONTRATO §5).

**Dos capas de respaldo.** `respaldo_vigente` mira el respaldo general (la copia de la máquina o del servidor entero): es
la condición para empezar. La copia del tipo `datos` es la vuelta atrás de un solo servicio. El vigía no sabe qué
sistema hay detrás de ninguna de las dos: lo dicen los comandos de la instancia, y cambiar de servicio de respaldo es
cambiar esas líneas.

Odoo pide además su ensayo en la copia de pruebas: todavía no está.

## Lo que todavía no hace

- Odoo: ensayo en la copia de pruebas con batería antes y después. Hasta entonces, Odoo queda con nivel `nunca`.
- Instalar paquetes del sistema: los instala la rutina desatendida de la distribución; el vigía avisa si no entran.
- Actualizar un addon montado: solo informa si su commit es distinto del remoto (y, con `sellado`, si cambió sin el
  vigía).
- Actualizar un equipo: solo lo lee y avisa. El lector de ejemplo para Windows no se probó contra un equipo real.
- Las dependencias de las aplicaciones propias: entran al rehacer la imagen (`propia`).

**Lo que se dejó afuera a propósito.** El dictamen de un modelo (solo podía frenar, y un «sin objeciones» nunca fue
permiso: las compuertas ya frenan con datos) y las publicaciones de proyectos como fuente de imágenes (lo que se puede
aplicar es lo que está en el registro de imágenes; el escáner y la lista de explotadas cubren la seguridad). Un programa
no tiene registro: para él, su publicación es la fuente (0.6.0).

## Uso

```
python -m vigia correr --config vigia.json     # observa; imprime el resumen
python -m vigia correr --config vigia.json --sin-fuentes
python -m vigia resumen --config vigia.json    # el de la última corrida
python -m vigia aplicar --config vigia.json    # una pasada del ejecutor, en su ventana
python -m vigia aplicar --config vigia.json --presente   # con el dueño mirando: estrena un tipo de acción
python -m vigia salud --config vigia.json      # para un monitor de afuera: 0 bien, 4 si no corre o está en pausa de más
python -m vigia resuelto --config vigia.json <incidente>   # una persona: «esto ya está», levanta el bloqueo
python -m vigia foto                           # la foto de este servidor, en JSON
python -m vigia chequear --config vigia.json   # los chequeos que tocan; 3 si hay otra pasada de chequear en curso
python -m vigia sellar --config vigia.json <servidor> <servicio|repo>   # una persona acepta lo que corre como lo sellado
```

La primera corrida no pide instalar nada en el servidor: desde otra máquina, con un lector por ssh (ver el ejemplo).
Para dejarlo fijo: temporizadores con `OnCalendar` y `Persistent=true`, nunca relativos al último arranque, y comprobar
la próxima corrida después de cada reinicio (`verificar_servidor`). Con lo mínimo de supervisión:

- `correr` todos los días (de noche, por el escáner);
- `aplicar` todos los días dentro de la ventana de urgencia y en la ventana ordinaria; y una vez al arrancar el servidor,
  para resolver un reinicio que cortó al propio vigía;
- `salud` desde un monitor que no vive en lo que el vigía vigila, con aviso si da distinto de cero.
- `chequear` cada 5 minutos (`OnCalendar=*:0/5`), si hay `chequeos` o `sello.cada_min`; con `latido`, también es el
  que más seguido late.

**Una hoja remota** (lector por ssh) se observa; para que tenga vulnerabilidades, clases, urgencia y la compuerta de
arreglo comprobado, se le declara su propio `escaner`: un comando, en lista, que corre el escáner en la hoja (por
ejemplo, el mismo ssh con `trivy image --quiet --format json`). Sin él, su escáner queda «desconocido».

## Configuración

`ejemplo/vigia.json` tiene todas las claves. Lo que nombra a la instancia vive ahí y fuera de este repo.

| Clave | Qué es |
|---|---|
| `servidores` | Lista de `{nombre, lector, escaner}`. `lector` es `"local"` o un comando (lista) que recibe `foto.py` por la entrada. `escaner` (opcional) es el comando (lista) del escáner propio de una hoja; se le agrega la imagen. |
| `propias` | Prefijos de imágenes propias. No se consultan afuera. |
| `componentes` | Por pieza (`registro/repositorio`): `nivel` (`nunca`, `patch`, `minor`), `expuesto`, `linea`, `base`, `playbook`, `nota`, `rama`, `soporte_hasta` y `sello` (CONTRATO §10). |
| `por_defecto` | Lo que vale para una pieza sin declarar. De fábrica: `nivel: nunca`, sin tipo de acción. |
| `clases` | Por clase (`kev_expuesto`, `alta_expuesta`, `alta_interna`, `ordinario`): `plazo_h`, `maduracion_h` y `ventana` (`diaria` u `ordinaria`). De fábrica: 24/0/diaria, 72/24/diaria, 168/72/diaria y 720/168/ordinaria (CONTRATO §3). |
| `clases.sistema` | Opcional (0.6.0-dev.3): `plazo_h` y `ventana` para el reinicio que pide el sistema, sin mover las imágenes. Con `ordinaria`, el reinicio espera la ventana ordinaria; sin declararla, toma `alta_interna` (CONTRATO §3). Solo la usa la pieza `sistema`. |
| `maduracion_dias`, `plazos_h` | Las claves de antes: la maduración de `ordinario`, en días, y el plazo de cada clase. Siguen valiendo; si dicen distinto que `clases`, no carga. |
| `aviso_soporte_dias` | Cuántos días antes del `soporte_hasta` de una rama se pide decidir. De fábrica, 90. |
| `fuentes` | `docker_hub`, `kev`, la lista de `registros` OCI aprobados y `destinos`: los servidores adonde puede mandar un registro aprobado (su ficha de acceso, el almacén de sus capas). Un registro fuera de la lista no se consulta; una redirección o una ficha fuera de `destinos`, tampoco. |
| `escaner` | `comando` (lista; se le agrega la imagen) y `tope_s` de toda la pasada. Sin comando: «desconocido». |
| `ventana` | `{dias, desde, hasta}`: días 0 (lunes) a 6 y un tramo del mismo día, en la hora del servidor. Sin ventana no aplica solo. |
| `playbooks` | Tipos de acción habilitados. De fábrica, ninguno. |
| `acciones` | Por servidor: las acciones con nombre, cada una un comando en lista con sus huecos. |
| `duracion_s` | Por tipo de acción, cuántos segundos se estima que tarda un intento cuando todavía no hubo ninguno de ese tipo en ese servidor: por servicio en `imagen`, `datos` y `propia`; entero en `reinicio` y `programa`. De fábrica: 1200, 1800, 3600, 1800 y 900. Con intentos aplicados antes vale lo que tardó el más lento de los últimos tres, más la mitad (al menos cinco minutos); una falla reciente solo puede subir esa cuenta. Lo que no termina antes del cierre de la ventana no se empieza (CONTRATO §6). |
| `max_por_ventana` | Opcional: cuántas candidatas se aplican como mucho en una ventana, sin contar el reinicio. Sin declararlo no hay tope por cantidad: lo que limita es el cierre de la ventana. |
| `espera_salud_s` | Cuánto se espera a que un servicio quede sano con la imagen nueva. De fábrica, 180. |
| `aviso` | Comando (lista) que recibe la ruta del archivo de un aviso. El canal no puede depender de lo que el vigía actualiza. |
| `ventana_urgente` | La ventana diaria: `{desde, hasta}` y, opcional, `dias` (de fábrica, todos). Solo toma lo de una clase `diaria` que ya pasaría. Sin ella, esas clases caen en la ordinaria y se abre `plazos-incumplibles`. |
| `espera_reinicio_s` | Cuánto se espera a que el servidor arranque de nuevo. De fábrica, 1200. |
| `sistema_plazo_h` | Horas con parches de seguridad del sistema pendientes antes de avisar. De fábrica, 72. |
| `pausa_max_dias` | Días con el archivo `PAUSA` antes de avisar. De fábrica, 7. |
| `maquinas` | `{archivo, vigencia_s, esperadas: {nombre: {servidor, apagada, sin_vigia}}}`: el censo de máquinas virtuales (CONTRATO §8). |
| `repos` | Lista de `{nombre, servidor, local, remoto, rama, sellado}`: repositorios montados, por commit (CONTRATO §8). Con `sellado`, un commit que cambia sin el vigía abre `deriva-repo-<nombre>` (§10). |
| `chequeos` | Lista de `{nombre, tipo, cada_min, tolerancia_min, tope_s}` y las claves de su tipo: `https` (`url`, `estados`, `contiene`), `certificado` (`host`, `puerto`, `dias_minimos`), `dominio` (`url` del RDAP, `dias_minimos`) o `comando` (`comando`, en lista). Ver CONTRATO §9. |
| `latido` | Comando (lista) que se llama al terminar bien cada corrida, pasada del ejecutor y `chequear`, con qué terminó y cuántos incidentes hay abiertos. Es para un monitor fuera de banda; si falla, no frena nada. |
| `sello` | `{cada_min}`: cada cuánto mira el sello `chequear` (de 1 a 10080). Sin esta clave lo miran solo la corrida y el ejecutor. Qué se sella lo dice `sello` en cada componente y `sellado` en cada repositorio (CONTRATO §10). |
| `equipos` | Lista de `{nombre, lector, tope_s}`: lo que se actualiza por su vía. `lector` es un comando (lista) que solo lee e imprime la lectura de `esquema: 1`; `tope_s`, de 1 a 600 (de fábrica, 120). Ver CONTRATO §11 y `ejemplo/equipo-windows.ps1`. |
| `programas` | Lista de `{nombre, servidor, version, fuente}` y, como un componente, `nivel`, `linea`, `rama`, `soporte_hasta`, `playbook` (solo `programa`) y `nota`. `version` es un comando (lista) que imprime la versión que corre; `fuente`, `{"github": "dueño/repo"}` o `{"paquete": "nombre"}`. No hereda `por_defecto`. Ver CONTRATO §3. |

La pieza `sistema` se declara como cualquier componente: `"sistema": {"nivel": "patch", "playbook": "reinicio"}`. De
fábrica tiene nivel `nunca`: el vigía solo informa que el servidor pide reinicio.
| `estado_dir`, `registro_dir` | Dónde guarda el estado y dónde publica fichas y actas. |
| `foto_vigencia_s` | Cuánto puede diferir la hora de una foto. De fábrica, 900. |

`linea` dice cuántos números de adelante forman la línea que un parche no cambia. Sirve para una versión por
calendario: con `linea: 1`, de `2026.10.0` a `2026.11.0` es un parche.

`rama` es el comienzo de la versión que se sostiene (por ejemplo `"1.4"`): lo de otra rama se informa y no se propone.
Una imagen propia que corre fuera de su rama (por su etiqueta o por su rótulo de versión) tampoco se rehace.
`soporte_hasta` (`AAAA-MM-DD`, solo con `rama`) es el fin de soporte de esa rama; desde `aviso_soporte_dias` antes, un
incidente pide decidir el paso a otra.

## Pruebas

`bash scripts/test.sh`. Datos inventados, sin red y sin tocar ningún servidor. Cubren: versiones y referencias, la foto
y su limpieza, las fuentes con una red de mentira, el análisis, el estado entre corridas, el escáner, la corrida entera y
el ejecutor contra un servidor de mentira: compuertas, intención antes del efecto, falla con vuelta atrás, vuelta atrás
fallida, corte a mitad de camino sin repetir la acción, tope y un servidor por ventana; y el tipo `datos`: copia antes,
restauración de esa copia exacta, copia fallida, restauración fallida y cortes durante la copia y la restauración.
`tests/test_unico.py` cubre lo de 0.5.0 (y, en `Revision`, `RecuperarTrasUnCorte` y `ReinicioRoto`, un caso por cada
hallazgo de la revisión independiente): contenedor desde un ID, proyecto de compose, aviso de cierre y noticias, estreno
pendiente y candidata trabada, urgencia (aplica sin madurar solo con el arreglo comprobado), reinicio (bien, sin volver,
sin reiniciar, después de una falla, cortando al propio vigía), servidor sin medir, pausa de más, latido y salud,
parches del sistema, censo de máquinas y repositorios. `tests/test_cobertura.py` cubre lo de 0.6.0 (y la clase `sistema` de dev.3), un caso por regla:
la candidata nueva que no hereda el atraso, la clase por lo que arregla la propuesta, el escaneo guardado un día y dentro
del tope, las clases y sus claves viejas, la ventana diaria con el arreglo comprobado, los plazos incumplibles, la
versión rearmada, la rama de soporte y la hoja con su escáner.
`tests/test_chequeos.py` cubre la vigilancia continua de 0.6.0: cada tipo de chequeo (con un `pedir` de mentira para
https y RDAP, una conexión TLS de mentira y comandos de mentira que corren acá), sus incidentes y avisos, lo que toca según
`cada_min`, los dos candados nuevos y el latido.
En los dos archivos, `Revision060` tiene un caso por cada hallazgo de la revisión independiente de 0.6.0-dev.1, con su
número: la propia fuera de su rama, el aviso de una reapertura durante otro envío, la redirección que no se sigue, el
archivo de aviso sin colisiones, la fecha RDAP fuera de rango, la urgencia sin arreglo probado y la herencia con el
origen cambiado.
`tests/test_sello.py`, `tests/test_equipos.py` y `tests/test_programas.py`
cubren 0.6.0-dev.2, un caso por regla: la deriva, su pase y el resellado tras aplicar, volver y resolver un corte, cuándo se
mira y lo que el ejecutor deja escalado; la lectura de un equipo, bien y fuera de forma, y cada uno de sus incidentes; un
programa de punta a punta, con su vuelta atrás, sus fallas y cada corte.
`RevisionDev2` (en `test_programas.py`, `test_cobertura.py`, `test_equipos.py` y `test_sello.py`) tiene un caso por cada
hallazgo de la revisión independiente de 0.6.0-dev.2, con su número: la comparación de versiones de paquete de Debian (sin
retrocesos ni preliminares), el sello suspendido solo en lo que el intento tocó, el nombre de aviso de un identificador
saneado, el lector de Windows ante una búsqueda incompleta (una prueba de texto: no se puede probar acá contra Windows
Update), el cierre de una apertura cuyo primer aviso salía, el contenedor detenido que no se sella, la fecha fuera de
rango que no corta la corrida, la validación del movimiento y la decisión del sello en una sola transacción (con el
ejecutor en otro hilo) y el plazo vencido que se cierra si cambia el origen.
`RevisionDev2b` (en `test_cobertura.py`, `test_programas.py` y `test_sello.py`) tiene un caso por cada hallazgo de la
revisión de esas correcciones, con su número, y la cola de avisos que corrige los tres primeros: la reapertura que no se
intercala con la confirmación de otro proceso, el cierre que no ocupa el identificador de otro incidente, un corte antes
de mandar, después de mandar y antes de marcar, y durante una reapertura, dos procesos que avisan a la vez, el archivo
como aviso sin comando y el recordatorio diario, lo retirado y lo que se borra a los 90 días, y la migración de un estado
de 0.5.0 y de 0.6.0-dev.2 (también con dos procesos que lo abren a la vez); lo que corre sin forma de Debian, que queda
desconocido y no cierra nada; el intento que se reconoce por su número y no por la hora (mismo segundo y reloj
atrasado, al escalar y tras un corte); y la versión de origen con dos puntos cuando hay época.
`RevisionCola` (en `test_cobertura.py`) tiene un caso por cada hallazgo de la revisión de la cola de avisos, con su número:
el nombre de archivo de un identificador largo, acotado con una huella, y el error de archivo que deja el evento pendiente
sin frenar a los otros incidentes; el índice de la cola y el plan de la consulta de recordatorios (se verifica con
`EXPLAIN QUERY PLAN`, sin medir tiempos) y el estado viejo que recibe el índice solo; y la noticia ya emitida que no
vuelve a salir después de la limpieza de los 90 días. La prueba de dos procesos que avisan a la vez ahora falla si uno de
sus hilos lanza una excepción.
`tests/test_tiempo.py` cubre 0.6.0-dev.4, un caso por regla: la candidata que no entra antes del cierre y la más corta
que entra después, el reinicio que también tiene que entrar, `--presente` sin cierre, lo que no entra por la hora (no es
trabada) y lo que no entra en ninguna ventana (sí, a la segunda), el salto de la hora del servidor, la estimación sin
antecedentes (de fábrica, por tipo y por servicio) y con ellos (el más lento de los últimos tres, la falla que deja
contar el de fábrica, lo que cortó un corte que no se anota), el tope opcional, el reinicio fuera del tope, la
configuración y el estado viejo que recibe la tabla. Suma un caso por hallazgo de la revisión de dev.4: la duración
medida con un reloj monótono (con un salto de la hora, la muestra no se guarda), la falla que se divide solo por los
servicios que recorrió y que nunca baja lo que dijeron las aplicadas, el cierre que se vuelve a mirar entre el escaneo y
el respaldo, y lo que entra en otra ventana en que puede entrar, que no es trabado. Y de la revisión de esas
correcciones: lo que la ordinaria le tapa a la diaria no cuenta para el largo (si la parte en dos, vale el pedazo libre
más largo), y un día sin ordinaria la diaria cuenta entera.
