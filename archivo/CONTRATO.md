# archivo — contrato

Genérico: los ejemplos usan dominios `.test` y nombres inventados. Lo de una instalación va a su configuración y a su
módulo de la casa, nunca acá. Las rutas de este documento son relativas al paquete `archivo/` (en el repo,
`archivo/archivo/`), salvo que digan otra cosa.

Un archivo de correo en un servidor de archivos propio. Toma el histórico desde el archivo de datos de cada persona
y lo nuevo desde una casilla que recibe copia de todo. Guarda cada mensaje una sola vez, lo indexa con permisos por
persona y por área, deja consultarlo y lo restaura a un cliente de correo.

El componente es un **motor** con **puntos de extensión**. Lo que depende de una pieza concreta (el directorio de
usuarios, el servidor de archivos, el servidor de correo, el cliente) es un **plugin** que implementa uno o más
puntos.

## 1. Las piezas

| Pieza | Qué es | Dónde |
|---|---|---|
| Núcleo | Modelo de lectores, lectura de cabeceras, rutas del store, lock, antivirus, bitácora | `archivo/nucleo/` |
| Motor | Ingesta, captura viva, índices y vistas, consulta, baja, reemplazo de cuerpos, verificación de acceso, planes de grupos y de permisos, copia de lotes, regeneración y comparación | `archivo/*.py` |
| Extensiones | El registro de puntos y proveedores, y la resolución por nombre | `archivo/extensiones.py`, `archivo/puntos.py` |
| Configuración | Claves, tipos y valores por defecto; textos; secretos; transporte | `archivo/config.py`, `archivo/textos.py`, `archivo/secretos.py`, `archivo/transporte.py` |
| Plantillas | El armado de los scripts de PowerShell y de configuración desde sus marcadores (§2.5) | `archivo/plantillas.py` |
| Plugins incluidos | `ad`, `archivo_fijo`, `ninguno`, `smb`, `local`, `mailcow`, `pst`, `outlook`, `thunderbird`, `eml`, `correo`. Las declaraciones de todos, juntas (§2.1) | `archivo/plugins/__init__.py`; el código, en `archivo/plugins/<plugin>/` o `archivo/plugins/<plugin>.py` |
| Compatibilidad | La fachada de los nombres de la herramienta en uso | `archivo/compat.py` |
| Comparador | La herramienta en uso contra el motor, sobre las mismas entradas inventadas | `archivo/comparar/` |
| Base portada | La huella de cada función de la herramienta en uso, tal como se portó | `archivo/comparar/base_portada.json` |

Requisitos: Python 3.9 o más nuevo y solo biblioteca estándar. Lo de Windows (`pywin32`, `ctypes` de Win32) y lo
externo (`readpst`, `smbcacls`, `rpcclient`, PowerShell, Dovecot) se importa o se llama dentro de la función que lo
usa: el motor y todos los plugins cargan en Linux sin nada de eso.

Depende de `mail` 0.1.0-dev.2 o más nuevo: `asunto_sha1` y `huella_cuerpo` (`mail.huellas`), lo de Outlook por COM
(`mail.outlook.lectura`: `arbol`, `marcas`, `huellas`, `outlook_pids`, `store_por_archivo`, `desmontar_pst`,
`CARPETAS_POR_DEFECTO`) y lo de Thunderbird (`importar`, `arbol`, `huellas`). El motor no copia nada de eso.

## 2. Puntos de extensión

Cada punto es un contrato con nombre y versión. Un plugin declara qué puntos implementa; el motor elige el
proveedor de cada punto por el nombre que dice la configuración.

### 2.1 Cómo se declara un plugin

Un plugin es un módulo que expone `PLUGIN`:

```python
from archivo import extensiones as ext

PLUGIN = ext.Plugin(nombre="ejemplo", extensiones=(
    ext.Extension("archivo.directorio", 1, "ejemplo", DirectorioEjemplo()),
    ext.Extension("archivo.permisos", 1, "ejemplo", PermisosEjemplo()),
))
```

- `Plugin(nombre, extensiones=(), puntos_extension=())`. `nombre` cumple `^[a-z][a-z0-9_]{0,40}$`.
- `Extension(punto, version, nombre, proveedor)`. `punto` cumple `^[a-z][a-z0-9_.]{0,79}$`; `version` es un
  entero ≥ 1; `nombre` cumple `^[a-z][a-z0-9_]{0,40}$`; `proveedor` es cualquier objeto con los métodos y
  atributos del punto (una instancia, un `SimpleNamespace`, un módulo), o el nombre de un módulo **escrito como
  literal en el código** del plugin (`"archivo.plugins.ad.directorio"`), que se importa recién al resolver. Un
  proveedor perezoso que todavía no se puede importar sale en `diagnosticos()` y, al resolverlo, da `ExtensionError`.
- `PuntoExtension(id, version, validar)`. Los ocho puntos de §2.3 los declara el motor en `archivo/puntos.py`. Un
  plugin puede declarar puntos propios con la misma forma.
- La clave de un punto es `(id, version)` y la de un proveedor, `(punto, version, nombre)`. Las dos son únicas.

**Los plugins incluidos.** Sus declaraciones viven **todas juntas** en `archivo/plugins/__init__.py`, en la tupla
literal `INCLUIDOS = (Plugin(...), ...)`, y no en el `__init__.py` de cada plugin, que queda vacío. Cada `Extension`
de un incluido lleva un **proveedor perezoso**: el nombre de su módulo como literal. El módulo **es** el proveedor:
sus atributos de nivel superior son los miembros del punto. Importar `archivo.plugins` no importa ningún módulo de
plugin.

| Plugin | Punto | Módulo proveedor |
|---|---|---|
| `ad` | `archivo.directorio/1` | `archivo.plugins.ad.directorio` |
| `ad` | `archivo.permisos/1` | `archivo.plugins.ad.permisos` |
| `ad` | `archivo.fuente/1` | `archivo.plugins.ad.foto_remota` |
| `archivo_fijo` | `archivo.directorio/1` | `archivo.plugins.archivo_fijo` |
| `ninguno` | `archivo.permisos/1`, `archivo.captura/1`, `archivo.aviso/1` | `archivo.plugins.ninguno` (un módulo que cumple los tres) |
| `smb` | `archivo.almacen/1` | `archivo.plugins.smb` |
| `local` | `archivo.almacen/1` | `archivo.plugins.local` |
| `mailcow` | `archivo.captura/1` | `archivo.plugins.mailcow.captura` |
| `pst` | `archivo.fuente/1` | `archivo.plugins.pst.parsear` |
| `outlook` | `archivo.fuente/1` | `archivo.plugins.outlook.fuente` |
| `outlook` | `archivo.destino/1` | `archivo.plugins.outlook.destino` |
| `outlook` | `archivo.comparacion/1` | `archivo.plugins.outlook.comparacion` |
| `thunderbird` | `archivo.destino/1` | `archivo.plugins.thunderbird.destino` |
| `thunderbird` | `archivo.comparacion/1` | `archivo.plugins.thunderbird.comparacion` |
| `eml` | `archivo.destino/1` | `archivo.plugins.eml` |
| `correo` | `archivo.aviso/1` | `archivo.plugins.correo` |

En todos, el `nombre` de la `Extension` es el del plugin.

**Un plugin de una instalación** expone su `PLUGIN` en su propio módulo, con proveedores perezosos o ya construidos, y
lo registra su módulo de la casa por código (§2.2).

**Importar un módulo proveedor no tiene efectos:** no lee configuración que no esté registrada, no abre archivos ni
red, no lee secretos y no importa nada de Windows ni de un programa externo (eso va dentro de la función que lo usa,
§1). Así `diagnosticos()` puede importarlo sin riesgo.

### 2.2 Cómo se cargan y se resuelven

- **El código de un plugin nunca se importa por un nombre leído de un archivo.** El motor importa los puntos y los
  plugins incluidos desde una lista fija escrita en código (`archivo.plugins.INCLUIDOS`). Un plugin propio de una
  instalación lo registra su módulo de la casa, por código: `ext.registrar(PLUGIN)`.
- **La configuración solo nombra al proveedor** de cada punto (`[proveedores]`, §3). Un nombre que no cumple la
  expresión de §2.1 o que nadie registró falla cerrado: `ExtensionError` y código de salida 2, antes de leer o
  escribir nada. No hay proveedor por defecto para `directorio`, `almacen` y `fuente`: sin configurar, el verbo que
  los necesita falla igual. Para `permisos`, `captura` y `aviso` el valor explícito `ninguno` es un proveedor que no
  hace nada.
- `ext.registrar(plugin)` valida todo el plugin antes de registrar nada: un plugin con una declaración inválida o
  duplicada no queda registrado a medias (`ExtensionError`).
- `ext.resolver(punto, version, nombre)` devuelve el proveedor después de correr el validador del punto sobre él. El
  validador mira la forma (qué métodos y atributos tiene, de qué tipo) y nunca ejecuta al proveedor. En un punto con
  `capacidades`, exige siempre los miembros sin capacidad y, de los demás, solo los de las capacidades que el
  proveedor declara: un proveedor de `fuente` con `{"parsear"}` no necesita `censo`. Si el validador lanza o
  devuelve `False`: `ExtensionError("Proveedor incompatible con el contrato")`.
- Un proveedor perezoso se importa la primera vez que se resuelve y queda en caché. Si el módulo no se puede
  importar: `ExtensionError` que nombra el módulo y el punto.
- Las capacidades: cada punto que tiene el miembro `capacidades` dice en su tabla, columna «Capacidad», a qué
  capacidad pertenece cada miembro; los que dicen «—» son siempre obligatorios. Si el motor necesita una capacidad que
  el proveedor no declara, no llama al miembro: levanta `NoAplica(punto, capacidad)`.
- `ext.diagnosticos()` revisa cada proveedor registrado contra su punto y devuelve la lista de problemas. Importa los
  proveedores perezosos (sin efectos, §2.1), pero nunca llama a un miembro del proveedor. Un módulo que no se puede
  importar es un diagnóstico, no una excepción. Lo muestra `python -m archivo plugins`.
- `ext.quitar(nombre)` saca todo lo que registró un plugin (lo usan las pruebas).
- Una capacidad que un proveedor no tiene levanta `NoAplica(punto, que)`: el verbo sale con código 3 y un mensaje que
  dice qué falta y qué proveedor está configurado.

### 2.3 Los ocho puntos

Tipos comunes:

- `Padron`: el padrón **indexado** (§5.3): el diccionario público más `_personas`, `_listas`, `_por_casilla`,
  `_dominios_propios`, `_externas` y `_sistema`. Lo devuelven `nucleo.modelo.cargar_padron` y `verificar_padron`.
- `Bloque`: `{"ruta": str, "aces": [Ace]}`, con `ruta` relativa a la raíz del archivo y separada con `\`.
- `Ace`: `{"grupo": str, "mascara": int, "herencia": "ContainerInherit,ObjectInherit" | "None"}`. Las máscaras son
  las de NTFS: lectura `131241`, modificar `197055`, control total `2032127`. Un plugin que no es NTFS las traduce.
- `Salida de script`: la tupla `(codigo: int, salida: str, error: str)` tal como la devuelve el transporte. El
  proveedor no la interpreta: el motor arma con ella las dos formas de la herramienta en uso, que se escriben en
  disco y no cambian (§5.11): la de `acl` (`{"Modo", "ExitCode", "Error", "Resultado" | "Salida"}`) y la de
  `grupos` (`{"Plan", "ExitCode", "Error", "Resultado" | "Salida"}`). En las dos, `Error` es el texto de `error`,
  `""` si no hubo; `Resultado` es el JSON de `salida` si `codigo == 0` y, si no, `Salida` es el texto.

Errores comunes (`archivo.errores`): `ArchivoError` (base), `ExtensionError` (y `ValueError`), `ConfigError`,
`NoAplica`. Un proveedor que falla lanza la excepción que corresponda; el motor nunca sigue en silencio.

#### `archivo.directorio/1`: los grupos de lectura y quién está adentro

El padrón (personas, roles, jefes, casillas, listas) llega **congelado** con su hash (§5.3): lo arma la instalación
con sus sistemas. El motor calcula de él, con funciones puras, la identidad de cada dirección, los lectores de cada
mensaje, los buckets y los miembros exactos de cada grupo (`nucleo.modelo`). Este punto es el directorio que tiene
esos grupos.

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `nombre` | — | `str` | | |
| `administra_grupos` | — | `bool` | | `False`: el directorio no tiene grupos que crear (el motor no arma plan de grupos) |
| `estado_grupos` | `grupos` | `(identidades: list[str]) -> dict` | `{"Groups": [{"SamAccountName", "SID", "Members": [str]}], "Usuarios": [{"Sam", "DN": str \| None}]}`, con las listas ya normalizadas (cero, uno o muchos miembros dan siempre una lista) | Solo lectura. Rechaza una identidad que no cumpla `^[A-Za-z0-9._-]+$` (`ValueError`). Falla del directorio: `ArchivoError` |
| `ejecutar_plan_grupos` | `grupos` | `(plan: dict, aplicar: bool) -> Salida de script` | En `salida`, el JSON del script. Ensayo: `{"Mode", "Before", "Actions", "Writes": false}`. Aplicar: `{"Mode", "Applied", "Before", "CreatedUsers", "Groups"}` | Con `aplicar=False` no escribe. Con `aplicar=True` crea grupos, ajusta la membresía exacta y relee; rehúsa un grupo fuera del prefijo, una identidad o una membresía que cambió desde el plan. El motor arma la huella de ensayo con la forma de `grupos` (§5.11) |
| `cuenta_servicio` | `cuenta_servicio` | `(aplicar: bool, clave: str \| None = None) -> dict` | Ensayo: `{"Mode", "Writes", "Existe", "Cuenta", "Ou"}`. Aplicar: `{"Mode", "Applied", "Cuenta"}` | La clave nunca va en la línea de comandos |
| `capacidades` | — | `frozenset[str]` | `{"grupos", "cuenta_servicio"}` o un subconjunto | |

Validador: los atributos existen y son del tipo de la tabla; los métodos son llamables.

Plugins: `ad` (Active Directory, por el transporte de §2.4) y `archivo_fijo` (`administra_grupos = False`,
`capacidades` vacías: `grupos ensayo` y `grupos aplicar` salen con `NoAplica`, código 3).

#### `archivo.permisos/1`: la lectura heredable de cada carpeta

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `abrir_cliente` | — | `(opciones) -> ContextManager[Cliente \| None]` | Un cliente con `resolver(nombre) -> (sid, tipo) \| None`, `leer_dacl(rel) -> [{"sid", "permitido", "flags", "mascara"}]` y `agregar(rel, sid, mascara, herencia) -> None`; `None` si el proveedor no tiene permisos que poner | Si `opciones.cliente_smb` existe (pruebas), lo devuelve tal cual. La credencial vive en un archivo temporal de modo 600 que se borra al salir; nunca en la línea de comandos. Sin credencial: `RuntimeError`. Con `ninguno`, devuelve `None` sin leer ningún secreto |
| `correr_plan` | `plan` | `(plan: Path, plan_sha256: str, modo: "Ensayar" \| "Verificar" \| "Aplicar") -> Salida de script` | En `salida`, el JSON del script. Ensayar y Verificar: `{"Mode", "Bloques", "ConFaltantes", "Diagnostico": [{"Ruta", "Existe", "Faltan"}], "Writes": false}`. Aplicar: `{"Mode", "Applied", "Backup", "Cambios", "Diagnostico"}` | Sube el plan, comprueba su SHA-256 del otro lado, respalda la DACL antes de aplicar, concede solo lo que falta y relee. Rehúsa una ruta que no existe o que sale de la raíz. El motor arma el resultado con la forma de `acl` (§5.11) |
| `bootstrap` | `bootstrap` | `(aplicar: bool, evidencia: str \| None = None) -> dict` | Ensayo: `{"Raiz", "Existe", "Protegida", "ReglasActuales", "Faltan", "CuentaQueCorre", "ConservaAcceso", "BaseQueQueda", "HerenciaQueSeCorta", "Mode", "Writes": false}`. Aplicar: `{"Mode", "Applied", "Creada", "Protegida", "Reglas", "Subcarpetas"}` | Crea la raíz con DACL protegida y sus subcarpetas (§5.1). Rehúsa si la cuenta que corre perdería el acceso o si la raíz ya existe y hereda |
| `temporal_lote` | `temporal_lote` | `(perfil: "lectura_servicio" \| "escritura_equipo", carpeta: str, modo: "Estado" \| "Agregar" \| "Quitar", esperado: str \| None, aplicar: bool, equipo: str \| None = None) -> dict` | Las salidas de cada modo (§5.12) | Una sola carpeta directamente bajo la base de lotes. Foto del descriptor antes, respaldo, cambio y comprobación de igualdad después. `escritura_equipo` exige la carpeta vacía; `lectura_servicio`, su manifiesto de lote |
| `ace_servicio` | `ace_servicio` | `(aplicar: bool) -> dict` | Ensayo: `{"Mode", "Writes", "Cuenta", "Antes"}`. Aplicar: `{"Mode", "Applied", "Cuenta", "Respaldo", "Despues"}` | Modificar y cambiar permisos, heredable, solo en las carpetas de trabajo de la ingesta |
| `capacidades` | — | `frozenset[str]` | `{"cliente", "plan", "bootstrap", "temporal_lote", "ace_servicio"}` o un subconjunto | |

El plan simbólico (qué grupo lee qué carpeta, §5.11) lo arma el motor (`acl.construir_plan`). Un proveedor solo lo
aplica. También son del motor, porque trabajan sobre la interfaz del cliente y no sobre un programa externo:
`asegurar(bloques, cliente, aplicar=True) -> {"carpetas", "agregadas", "faltan", "sin_grupo"}` (por bloque lee,
agrega lo que falta y relee; un grupo inexistente vuelve en `sin_grupo`; si la relectura no ve la ACE,
`RuntimeError`), `bloques_nuevos`, `identidad_de_grupo` y `tiene_ace` (`archivo.acl_smb`). Si el proveedor no
tiene la capacidad `cliente`, el motor no llama a `asegurar` y la corrida sigue sin poner permisos.

Plugins: `ad` (NTFS: desde Windows por PowerShell remoto, con el transporte de §2.4, y desde Linux por SMB con
`rpcclient` y `smbcacls`) y `ninguno` (`capacidades` vacías; `abrir_cliente` devuelve `None` y lo demás levanta
`NoAplica`).

#### `archivo.almacen/1`: llegar al store

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `validar_raiz` | — | `(ruta, permitir_local: bool = False, mounts: str \| None = None) -> str \| None` | `None` si la raíz vale; si no, el motivo | Nunca lanza. `permitir_local` es solo para pruebas |
| `montar` | `montar` | `() -> None` | | |
| `desmontar` | `montar` | `() -> None` | | |
| `capacidades` | — | `frozenset[str]` | `{"montar"}` o vacío | |

`nucleo.store_fs.validar_raiz` sigue siendo un nombre del motor (lo usan otros módulos y las pruebas de una
instalación lo sustituyen) y delega en el `validar_raiz` del proveedor configurado.

`es_remota` y `ruta_larga` no son del punto: son ayudas de rutas del motor (`archivo.nucleo.rutas`). Las usa también
lo que no es el store (el árbol regenerado, la copia de trabajo de un lote) y valen igual con cualquier almacén.

El motor escribe sobre la raíz ya montada, con `pathlib`, y exige del sistema de archivos dos garantías que no
delega: crear un archivo solo si no existe (`O_CREAT | O_EXCL`, el lock) y renombrar sin pisar (`renameat2` con
`RENAME_NOREPLACE` en Linux; `os.rename` en Windows). Si el sistema de archivos no da la segunda, el motor rehúsa
publicar (`RenombreNoSoportado`) y nunca cae a un renombre que pisa.

Plugins: `smb` (Windows: la raíz es una ruta UNC; Linux: un montaje CIFS que figura en `/proc/self/mounts`; un
directorio local con el mismo nombre no vale) y `local` (una carpeta local que existe).

#### `archivo.captura/1`: lo que la copia no trae

La copia que recibe la casilla de archivo no trae el puntaje del antispam, el sobre real (destinatarios, Cco) ni los
ids que puso el relay. Este punto da esos datos y lo propio del servidor de correo para bajar la copia por IMAP.

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `cargar_metadatos` | — | `(fuente: str, desde_dia: str \| None = None) -> Metadatos \| None` | `None` = este proveedor no tiene metadatos (la ingesta no espera a nadie) | Una línea ilegible se cuenta y se saltea |
| `dias_disponibles` | — | `(fuente: str) -> list[str]` | Los días (`AAAAMMDD`) que hay, ordenados | Solo lectura |
| `etiqueta_score` | — | `str` | El nombre con que la clasificación anota el puntaje que vino de acá | |
| `aviso_sin_metadatos` | — | `str` | El texto que acompaña el aviso de metadatos viejos | |
| `host_imap` | `imap` | `str` | Sale de `captura.host` | |
| `puerto_imap` | `imap` | `int` | Sale de `captura.puerto` | |
| `timeout_imap` | `imap` | `int` | Sale de `captura.timeout` | |
| `prefijo_credencial` | `imap` | `(casilla: str) -> str` | El prefijo de los secretos `<prefijo>_USER` y `<prefijo>_PASS` de esa casilla | |
| `campos_spam` | `imap` | `tuple[str, ...]` | Las cabeceras de antispam que `listar` y `bajar` informan si vienen | |
| `capacidades` | — | `frozenset[str]` | `{"imap"}` o vacío | |

Sin la capacidad `imap`, los verbos de `captura` salen con `NoAplica` (código 3).

`Metadatos`: `huecos: list`, `lineas_invalidas: int`, `estado(mid) -> "completo" | "parcial" | "ausente"`,
`score(mid) -> float | None`, `sobre(mid) -> {"destinatarios": [...], "ses_ids": [...]}`.

Las cabeceras que dicen a qué casilla llegó la copia (`Delivered-To`, `X-Original-To`) no son del punto: el motor
las lee fijas y `captura listar` las muestra con esos nombres. No van al lote.

Plugins: `mailcow` (Rspamd y el sobre de Postfix, en archivos diarios `AAAAMMDD.jsonl`, §5.9; capacidad `imap`) y
`ninguno` (`cargar_metadatos` devuelve `None`, `dias_disponibles` devuelve `[]`, `capacidades` vacías).

**Quién implementa qué en `mailcow`.** `plugins/mailcow/captura.py` es el proveedor de `captura/1` y tiene toda la
superficie de la tabla. `cargar_metadatos` y `dias_disponibles` delegan en `plugins/mailcow/metadatos.py`, que lee los
archivos diarios y define `Metadatos`; el host, el puerto, el timeout, el prefijo de las credenciales y los campos de
spam salen de la configuración (`[captura]`), no del código del plugin. Quien necesita algo más del proveedor lo pide
por este punto, no importa `metadatos.py` por su cuenta.

#### `archivo.fuente/1`: de dónde sale un lote

Cada miembro, salvo `capacidades`, pertenece a la capacidad de su mismo nombre.

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `capacidades` | — | `frozenset[str]` | `pst`: `{"parsear"}`; `outlook`: `{"censo", "marcas", "censo_remoto", "cliente_abierto"}`; `ad`: `{"relevar", "foto", "subida_directa", "limpiar"}` | El validador exige solo los miembros de las capacidades declaradas (§2.2) |
| `cliente_abierto` | `cliente_abierto` | `() -> bool` | Si el cliente que tiene abierto el archivo de datos está corriendo en este equipo | Solo lectura. `pst-copiar copiar` rehúsa copiar con el cliente abierto (sin `--foto`). Ante la duda, `True`. Sin ningún proveedor con esta capacidad, `copiar` exige `--foto` o `--via-local` |
| `parsear` | `parsear` | `(pst, lote, out, sha256=None, jobs=0, semilla=None) -> {"tar", "sha256_tar", "lote_json"}` | El lote `.tar` (§5.2) y su `.tar.sha256` | Determinista: mismo archivo y misma semilla, mismos bytes. Borra cada `.eml` del disco al meterlo al tar |
| `censo` | `censo` | `(origen, **opciones) -> dict` | El censo de carpetas (§5.7) | Solo lectura |
| `marcas` | `marcas` | `(origen, **opciones) -> list` | Las marcas (§5.8) | Solo lectura |
| `censo_remoto` | `censo_remoto` | `(equipo, **opciones) -> dict` | El censo tomado dentro de la sesión de la persona en otro equipo | Solo lectura; lanza y retira una tarea en ese equipo |
| `relevar` | `relevar` | `(equipo) -> dict` | Equipo, cliente abierto, archivos de datos, perfiles, discos, energía, red | Solo lectura |
| `foto` | `foto` | `(equipo, archivos=(), sello=None, aplicar=False) -> dict` | La foto de los archivos de datos con su SHA-256 | Ensayo por defecto. Con el cliente abierto, no hay foto |
| `subida_directa` | `subida_directa` | `(equipo, plan, aplicar=False) -> dict` | Lo subido, con su relectura | Usa `permisos.temporal_lote("escritura_equipo")` y `almacen` |
| `limpiar` | `limpiar` | `(equipo, aplicar=False) -> dict` | Lo retirado | Ensayo por defecto |

Plugins: `pst` (`readpst` en contenedor, con el cuerpo que solo viene en RTF), `outlook` (censo y marcas por COM,
en el equipo propio con `mail` y en otro equipo por una tarea en la sesión de la persona) y `ad` (la foto del
archivo de datos de otro equipo del dominio).

#### `archivo.destino/1`: restaurar a un cliente

| Miembro | Capacidad | Firma | Devuelve | Errores y efectos |
|---|---|---|---|---|
| `nombre` | — | `str` | | |
| `origen_huellas` | — | `str` | `""` si el destino no tiene `huellas`. Si no, lo que `comparacion.json` anota en `huellas.origen` cuando las huellas las tomó este destino. `aprobar` exige este valor | |
| `ensayo` | `restaurar` | `(arbol, opciones) -> int` | El código de salida | No escribe |
| `restaurar` | `restaurar` | `(arbol, opciones, progreso=print) -> dict` | El registro del destino (para `outlook`, `pst.json`, §5.14) | Escribe solo en el destino de la restauración, con relectura y conteo por carpeta |
| `huellas` | `huellas` | `(referencia, opciones, progreso=print) -> dict` | Las huellas del cliente (§5.15) | Solo lectura, sobre una copia si el cliente modifica lo que abre |
| `limpiar` | `restaurar` | `(opciones) -> dict` | | Vacía lo efímero que usó la restauración |
| `verbos` | — | `dict[str, (armar_parser, correr)]` | Verbos propios que el motor suma a `reconstruir` (`outlook`: `pst`, `imap`; `thunderbird`: `thunderbird`) | El motor tiene el orden de los subverbos escrito en código, con un lugar reservado para cada verbo de destino conocido: `arbol`, `pst`, `comparar`, `excepciones`, `esperado`, `aprobar`, `imap`. Un verbo de destino sin lugar reservado va al final. Así `--help` y `usage` salen en el mismo orden que hoy |
| `capacidades` | — | `frozenset[str]` | `{"restaurar", "huellas"}` o un subconjunto | |
| `verificar_antes_de_aprobar` | `huellas` (opcional) | `(referencia, datos, comparacion, opciones) -> list[str]` | Los motivos para no aprobar; `[]` si el destino sigue como en la comparación verde | Solo lectura. Lo tiene un destino vivo (`thunderbird`: vuelve a tomar las huellas de la casilla y a compararlas); `aprobar` lo llama antes de escribir la aprobación |

Plugins: `outlook` (un archivo de datos nuevo armado por un IMAP local efímero y un perfil aparte), `thunderbird`
(`reconstruir thunderbird` restaura con `mail importar` a una casilla del Thunderbird de quien lo corre, ensayo por
defecto, y deja `thunderbird.json`, §5.14; las huellas son las de `mail huellas` de esa casilla, con las carpetas
traducidas a los nombres del árbol; `origen_huellas = "thunderbird"`; en `comparar` y `aprobar`, `--pst` es el
`thunderbird.json`) y `eml` (el árbol solo: `capacidades` vacías, `verbos` vacío, `origen_huellas = ""`; sin `huellas`, no habilita
`aprobar`, que sale con `NoAplica`).

#### `archivo.comparacion/1`: lo que difiere sin ser pérdida

| Miembro | Firma | Devuelve | Notas |
|---|---|---|---|
| `nombre` | `str` | | |
| `reglas` | `() -> dict[str, str]` | Nombre de regla → descripción, en el orden en que se evalúan | Se suman a las del motor (`sin_fecha`, `remitente_sin_direccion`, `cuerpo_alternativo_mime`) |
| `decodificar_asunto` | `(valor: str) -> str` | El asunto como lo muestra ese cliente | Alimenta `asunto_sha1` de `esperado.json` |
| `verificar_par` | `(esperado: dict, cliente: dict) -> list[tuple[str, str \| None]]` | `(campo, regla)` por cada diferencia; `regla = None` es desvío | El orden de la lista es el de `detalle` en `comparacion.json` |
| `emparejar_extra` | `(esperados, del_cliente, libres_e, libres_c) -> list` | Pares que el cliente arma distinto (por ejemplo, convocatorias por su resumen) | Corre después de las pasadas del motor |
| `carpetas_sistema` | `() -> set[str]` | Carpetas que el cliente crea solo y que el árbol no trae | |
| `cuerpo_ratio`, `cuerpo_dif_min` | `float`, `int` | Cuándo dos largos de cuerpo son «muy distintos» | |

Plugins: `outlook` (TNEF, convocatorias, avisos de entrega, lo que deja `readpst`, carpetas por defecto) y
`thunderbird` (sin reglas sobre el mensaje: Thunderbird guarda el `.eml` tal cual y las dos huellas salen del mismo
cálculo, así que toda diferencia en asunto, fecha, remitente, destinatarios, adjuntos o cuerpo es un desvío; enviado y
sin enviar no se comparan, porque Thunderbird los deduce de la carpeta y no del mensaje; las carpetas por defecto las
marca `mail huellas`, y una vacía que el árbol no trae es la regla `carpeta_por_defecto_pst`, el nombre con que la
anota el motor). Toda regla que el motor anota tiene su descripción en `reglas()` de cada comparación o en las del
motor.

#### `archivo.aviso/1`: avisar que una corrida falló

| Miembro | Firma | Efectos |
|---|---|---|
| `nombre` | `str` | |
| `avisar` | `(asunto: str, cuerpo: str) -> None` | Manda el aviso. Falla con la excepción del canal |

El motor decide cuándo avisar (un aviso por incidente y por día) y arma el cuerpo con las últimas líneas del log
saneadas: cada dirección de correo se reemplaza por `(direccion)` y nunca va contenido de un mensaje.

Plugins: `correo` (SMTP con TLS y usuario) y `ninguno`.

### 2.4 El transporte (no es un punto)

Los plugins que corren algo en otro equipo (`ad`, `outlook` remoto) lo hacen por un transporte que la instalación
registra por código (`archivo.transporte.registrar(t)`). El componente no trae uno: cómo llega una instalación a sus
servidores y con qué credenciales es suyo.

```python
class Transporte(Protocol):
    def servidor(self, nivel: str, script: Path, params: dict | None = None,
                 clave: str | None = None) -> tuple[int, str, str]: ...     # (código, stdout, stderr)
    def servidor_comando(self, nivel: str, texto: str) -> tuple[int, str, str]: ...
    def subir(self, nivel: str, local: Path, carpeta_remota: str) -> int: ...
    def equipo(self, equipo: str, script: Path, *args: str) -> tuple[str | None, str | None]: ...
```

- `nivel` es `"directorio"` (usuarios y grupos) o `"archivos"` (el servidor de archivos). Va en cada llamada: no hay
  un nivel global.
- `clave` viaja como secreto del transporte (por ejemplo, `SecureString`), nunca en la línea de comandos.
- `servidor` admite scripts de hasta el tamaño que diga el transporte; un script más grande va por `equipo`.
- Sin transporte registrado, lo que lo necesita levanta `NoAplica`.

### 2.5 Scripts de PowerShell

Los `.ps1` de los plugins `ad` y `outlook` son plantillas: un marcador se reemplaza por el valor de esa clave de
configuración antes de subir el script. El marcador dice en qué comillas está, y `plantillas.py` comprueba,
recorriendo la línea, que de verdad esté ahí; un marcador fuera de comillas o en otras comillas que las declaradas
es un error de la plantilla (salvo `{{l:clave}}`, que se declara fuera de comillas):

| Marcador | Dónde va | Se rechaza (`ConfigError`) |
|---|---|---|
| `{{s:clave}}` | dentro de comillas simples `'…'` | comilla simple (y sus variantes tipográficas, que PowerShell también toma como comilla), retorno, salto de línea |
| `{{d:clave}}` | dentro de comillas dobles `"…"` | comilla doble (y variantes), `$`, comilla invertida, retorno, salto de línea |
| `{{l:clave}}` | valor de línea sin comillas (el resto de la línea en un `.conf` o `.prf`) | retorno, salto de línea, NUL |

`{{l:clave}}` es para archivos de configuración que no son PowerShell: el valor ocupa el resto de su línea tal cual,
sin escapes, y por eso no puede traer nada que corte la línea ni un NUL. Quien escribe la plantilla elige el marcador
que corresponde a su contexto: `{{l:…}}` no se comprueba contra comillas.

Lo que se sube es el script ya armado; su SHA-256 va en el resultado. Los comentarios de una plantilla son del
componente y genéricos: el script armado puede diferir del de una instalación solo en comentarios.

## 3. Configuración

### 3.1 Dónde vive

- **Por código:** el módulo de la casa llama a `archivo.config.registrar(dic)` antes de importar cualquier módulo del
  motor. Es lo que hacen las fachadas (§8).
- **Por archivo:** `ARCHIVO_CONFIG` apunta a un `.toml` (Python 3.11 o más nuevo) o a un `.json`. Nunca dentro del
  componente.
- Las dos fuentes no se mezclan: si hay registro por código, el archivo se ignora y `python -m archivo config` lo
  dice.
- Una clave desconocida o de otro tipo es `ConfigError` al registrar. Una clave que falta toma su valor por defecto.
  Una clave sin valor por defecto que hace falta frena el verbo con `ConfigError` y código 2.
- `python -m archivo config` muestra la configuración vigente, con el origen de cada valor (defecto, código,
  archivo), sin secretos.

Las constantes de módulo que dependen de la configuración (por ejemplo, `ingesta_viva.BASE`) se calculan al
importar el módulo. Por eso la configuración se registra antes. Asignarlas después (`ingerir.REINTENTOS_RED = ()`)
sigue funcionando: el motor las lee del módulo en el momento de usarlas.

### 3.2 Claves

Forma de las tablas, que `tests/test_config.py` lee y compara con lo que declara `archivo/config.py` (exactamente
las mismas claves, con el mismo tipo y el mismo valor por defecto):

- Cada sección va bajo un encabezado `#### [<sección>]`, con una sola tabla `| Clave | Tipo | Defecto | Qué es |`.
- Cada fila trae **una** clave, entre comillas invertidas y relativa a la sección. La clave completa es
  `<sección>.<clave>` (por ejemplo `permisos.smb.servidor`); en el `.toml` es la tabla `[permisos]` con la clave
  `smb.servidor`, o el diccionario anidado. La sección `[textos]` es la excepción: su única clave es `textos`.
- Tipos: `str`, `int`, `float`, `bool`, `list[str]`, `list[int]`, `list[Ace]` (§2.3), `dict[str, str]`, `dict`.
- Defecto: un literal JSON entre comillas invertidas, o `—` = sin valor por defecto (si un verbo la necesita y falta,
  `ConfigError` y código 2).

Los nombres de secretos son nombres, nunca valores: el valor se pide al gestor de secretos de la instalación
(`archivo.secretos.registrar(funcion)`; sin registrar, `os.environ`).

#### [proveedores]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `directorio` | str | — | `ad` \| `archivo_fijo` \| uno registrado |
| `permisos` | str | — | `ad` \| `ninguno` |
| `almacen` | str | — | `smb` \| `local` |
| `captura` | str | — | `mailcow` \| `ninguno` |
| `fuente` | list[str] | `[]` | Los que se usan: `pst`, `outlook`, `ad` |
| `destino` | str | `"eml"` | `outlook` \| `thunderbird` \| `eml` |
| `comparacion` | str | — | `outlook` \| `thunderbird` |
| `aviso` | str | `"ninguno"` | `correo` \| `ninguno` |

#### [directorio]

El modelo de lectores (§5.3).

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `roles.direccion.id` | str | `"direccion"` | El id del rol de dirección (sale en `vistas.json`, `manifiesto.json`) |
| `roles.direccion.campo` | str | `"direccion"` | El campo booleano del padrón que lo marca |
| `roles.mando_medio.id` | str | `"mando_medio"` | El id del rol de mando medio |
| `roles.mando_medio.campo` | str | `"mando_medio"` | El campo booleano del padrón que lo marca |
| `roles.operativo.id` | str | `"operativo"` | El rol de quien no tiene ninguno de los dos campos |
| `prefijo_lista` | str | `"DL-"` | Prefijo de las identidades de lista |
| `prefijo_grupo` | str | `"lectores-"` | Grupo de lectura de una identidad: `<prefijo_grupo><identidad>`. Una sola fuente para todos los módulos que lo usan |
| `plantilla_cuenta_vista` | str | `"{sam}"` | Quién lee la vista personal de `<sam>` en producción |
| `grupo_area.colectivo` | str | — | Quién lee el área colectiva (mandos medios) |
| `piloto.grupo_area_colectivo` | str | `""` | El mismo, durante un piloto en sombra |
| `piloto.prefijo_doble` | str | `"prueba-"` | Prefijo obligatorio de una cuenta de prueba que el motor puede crear |
| `ad.dominio_dns` | str | — | Para el plugin `ad`: sufijo de los nombres principales |
| `ad.ou_grupos` | str | — | DN donde viven los grupos de lectura |
| `ad.ou_usuarios_prueba` | str | — | DN de las cuentas de prueba |
| `ad.ou_cuentas_servicio` | str | — | DN de la cuenta de servicio |
| `ad.descripcion_cuenta_servicio` | str | `"Cuenta de servicio del archivo de correo"` | La descripción con que se crea esa cuenta |

#### [permisos]

Las tres formas de la raíz (`smb.raiz`, `servidor.raiz_subida`, `servidor.raiz_local`) son claves aparte aunque en
una instalación coincidan: una no se deriva de la otra.

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `base_raiz` | list[Ace] | — | Las ACE de la raíz, en orden (salen así en el plan) |
| `principal_listar` | str | — | Quién puede listar la raíz y las carpetas estructurales, sin heredar |
| `principales_conocidos` | dict[str, str] | `{}` | Nombre → SID fijo o RID relativo al dominio (`"-513"`) |
| `grupo_admins` | str | — | El grupo de administradores del archivo (`bootstrap`) |
| `dominio_netbios` | str | — | Dominio por defecto de la credencial SMB y de las cuentas de equipo |
| `credencial` | str | — | Prefijo de los secretos de la cuenta de servicio (`<prefijo>_USER`, `<prefijo>_PASS`) |
| `cuenta_servicio` | str | — | El nombre de la cuenta de servicio |
| `smb.servidor` | str | — | El servidor donde está la raíz del archivo |
| `smb.share` | str | — | El recurso compartido donde está la raíz del archivo |
| `smb.raiz` | str | — | La raíz del archivo como ruta **dentro del recurso compartido** (la que usa el cliente SMB) |
| `servidor.raiz_subida` | str | — | La raíz como ruta **relativa a la carpeta base de `subir`** del transporte (adónde se suben planes y respaldos) |
| `servidor.raiz_local` | str | — | La raíz como ruta **absoluta en el servidor de archivos** (la que leen los `.ps1`) |
| `servidor.padre_local` | str | — | La carpeta, en el servidor, de la que la raíz deja de heredar (`bootstrap`) |
| `carpeta_respaldos` | str | `"_acl"` | Carpeta, bajo la raíz, de los planes y respaldos de DACL |

#### [almacen]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `raiz` | str | — | La raíz del archivo (UNC o punto de montaje) |
| `smb.aviso_montaje` | str | `"el montaje"` | Cómo se nombra el montaje en el mensaje de una raíz inválida |
| `smb.tipos_cifs` | list[str] | `["cifs", "smb3"]` | Los tipos de sistema de archivos de `/proc/self/mounts` que valen como montaje SMB |

#### [servicio]

La corrida desatendida.

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `base` | str | — | Carpeta local del servicio (lotes, metadatos, bitácora, estado) |
| `dueno_lock` | str | `""` | Dueño del lock de la corrida; vacío = `<equipo>:<usuario>` |
| `runtime` | str | `""` | Carpeta de la credencial temporal; vacío = `RUNTIME_DIRECTORY` o el temporal del sistema |
| `hilos_relectura` | int | `4` | 1 a 8 |

#### [captura]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `host` | str | — | Servidor IMAP de la casilla de archivo |
| `puerto` | int | `993` | Puerto IMAP con TLS |
| `timeout` | int | `90` | Segundos |
| `etiquetas_dominio` | dict[str, str] | `{}` | Dominio → etiqueta del prefijo de credencial; sin etiqueta, el primer label en mayúsculas |
| `locales_archivo` | list[str] | `["archivo"]` | Partes locales de las casillas de archivo (`archivo`, `archivo+<id>`) |
| `pendiente_horas` | float | `48` | Cuánto espera un mensaje a sus metadatos |
| `dias_purga` | int | `7` | Antigüedad mínima de lo que `purgar` saca de la casilla |

#### [antivirus]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `destino` | str | `"127.0.0.1:3310"` | Dónde escucha el antivirus (`host:puerto`) |
| `edad_max_firmas_dias` | int | `3` | Con firmas más viejas que esto, el antivirus cuenta como caído |

#### [ingesta]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `reintentos_red` | list[int] | `[30, 90, 180, 300, 600, 600]` | Esperas, en segundos, ante un error de red al leer el store |

#### [clasificacion]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `ruta` | str | — | El archivo de reglas (§5.4). Es el default de `--clasificacion` |

#### [aprobacion]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `formato_iniciales` | str | `"[A-Z]{2,4}"` | Quién aprueba se anota con estas iniciales. Se aplica **siempre** con `re.fullmatch`: `ABCDE`, `abc`, `AB1` y `AB\n` no pasan |
| `dispensa_por` | list[str] | — | Quiénes pueden dar una dispensa de borrado (son las `choices` de `--dispensado-por`) |

#### [restore]

Adónde va lo que no tiene carpeta de origen propia en una restauración por persona.

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `carpeta_recibidos` | str | `"Recibidos"` | Lo recibido |
| `carpeta_enviados` | str | `"Enviados"` | Lo enviado |

#### [lotes]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `base` | str | — | La carpeta de lotes en el servidor de archivos, vista desde la PC |
| `base_servidor` | str | — | La misma carpeta, vista desde el servidor |
| `nombre` | str | `"{fecha} correo {casilla} de {iniciales}"` | El nombre de un lote |

#### [outlook]

Plugins `outlook` y `pst`.

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `perfil` | str | `"archivo-regenerado"` | El perfil aparte de la regeneración |
| `cuenta` | str | `"regenerado@regenerado.test"` | La dirección de la cuenta IMAP local de ese perfil (sin red: solo `127.0.0.1`) |
| `usuario` | str | `"regenerado"` | El usuario de esa cuenta |
| `clave` | str | `"x"` | La clave de esa cuenta (local y efímera: no es un secreto) |
| `raiz_imap` | str | `"Regenerado"` | La carpeta raíz de la cuenta |
| `dialogos` | dict | `{"titulo": "Correo electrónico de Internet", "clase": "rctrl_renwnd32", "id_usuario": 355, "id_clave": 350, "id_guardar": 351, "id_aceptar": 1}` | Título, clase e ids de los controles del diálogo de clave de Outlook en español |
| `carpetas_sistema` | list[str] | `["Carpetas de búsqueda", "Search Folders"]` | Carpetas que Outlook crea solo |
| `proceso` | str | `"OUTLOOK"` | El nombre del proceso del cliente (`fuente.cliente_abierto`) |
| `imap_efimero.distro` | str | — | La distribución de WSL del IMAP efímero |
| `imap_efimero.raiz` | str | `"/srv/regenerado"` | La carpeta del IMAP efímero dentro de esa distribución |
| `imap_efimero.nombre` | str | `"regenerado"` | El nombre de la instancia del IMAP efímero: su conf (`/etc/dovecot/<nombre>.conf`), su carpeta de ejecución, sus logs y sus keepalives |
| `imap_efimero.usuario_sistema` | str | `"regenerado"` | El usuario de sistema dueño del buzón del IMAP efímero |
| `nombre_cuenta` | str | `"Archivo regenerado"` | El nombre visible de la cuenta IMAP del perfil aparte (`AccountName`, `DisplayName` del `.prf`) |
| `pc.carpeta_foto` | str | `"C:\\ProgramData\\archivo\\foto"` | Carpeta privada de la foto en el otro equipo |
| `pc.tarea_carpeta` | str | `"\\archivo\\"` | La carpeta del programador de tareas |
| `pc.tarea_prefijo` | str | `"archivo-foto-"` | El prefijo de la tarea de la foto |
| `pc.tarea_censo` | str | `"archivo-censo"` | El nombre de la tarea del censo |
| `pc.carpeta_censo` | str | `"archivo\\censo"` | Carpeta del censo **relativa a la carpeta local de datos de la persona** (`%LOCALAPPDATA%`). Las plantillas la componen: dentro de la sesión, con `$env:LOCALAPPDATA`; desde afuera, bajo el perfil, con el prefijo `AppData\Local\` escrito en la plantilla. Nunca lleva `%VAR%` |
| `pc.espera` | dict | `{"desde": "18:00", "hasta": "23:30", "cada_s": 120, "chequeos": 2, "pausa_s": 300, "max_h": 16}` | La ventana y el ritmo de la espera de la foto |

#### [aviso]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `host` | str | — | Servidor SMTP |
| `puerto` | int | `465` | Puerto SMTP con TLS |
| `para` | list[str] | — | Destinatarios del aviso |
| `credencial` | str | — | Prefijo de los secretos de la cuenta SMTP |
| `log` | str | — | El log de la corrida, del que salen las últimas líneas |
| `estado` | str | — | El estado de la ingesta (`estado_ingesta.json`, §5.10) |

#### [consulta]

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `raiz` | str | — | La raíz del archivo que consulta `consultar` si no se pasa `--raiz` (es `consulta.RAIZ_DEFAULT`). Puede diferir de `almacen.raiz`: la consulta corre en las PC, con la ruta UNC; el servicio, con el montaje |

#### [textos]

Los textos que una instalación ve distintos de los genéricos: ayudas de opciones, avisos, mensajes de error, partes
de `informe.txt`, y las descripciones que el motor escribe en el plan de grupos y en el directorio. La lista de claves
de texto está en `archivo/textos.py`, cada una con su texto genérico. Un texto con campos (`{identidad}`, `{hace_de}`)
se arma con `str.format` y su lista de campos es parte de la clave: un texto registrado con otros campos es
`ConfigError`. Una clave de texto desconocida, también.

| Clave | Tipo | Defecto | Qué es |
|---|---|---|---|
| `textos` | dict[str, str] | `{}` | Clave de texto → texto de la instalación |

## 4. Verbos

`python -m archivo <verbo> ...` o `python -m archivo.<modulo> ...`. Cada verbo tiene las mismas opciones, salidas y
códigos que el módulo del mismo nombre de la herramienta en uso (§8). Ensayo por defecto en todo lo que escribe.

- El verbo es el nombre del módulo con `-` en lugar de `_`: `ingesta-viva` → `archivo.ingesta_viva`, `acl-smb` →
  `archivo.acl_smb`, `pst-copiar` → `archivo.pst_copiar`, `foto-remota` → `archivo.plugins.ad.foto_remota`,
  `parsear` → `archivo.plugins.pst.parsear`, `consultar` → `archivo.consultar`. `python -m archivo` despacha al
  `como_script()` de ese módulo (§8), con el resto de los argumentos.
- Códigos comunes a todos los verbos, además de los de la tabla: 2 ante `ConfigError` o `ExtensionError` (antes de
  leer o escribir nada); 3 ante `NoAplica`, con un mensaje que dice qué capacidad falta y qué proveedor está
  configurado.

| Verbo | Subverbos y opciones principales | Códigos |
|---|---|---|
| `ingerir` | `--tar --padron --casilla --lote --clasificacion --trabajo` (requeridos); `--marcas --censo --store --eliminados {entra,no} --excluir-carpeta --aplicar --antivirus --meta --pendiente-horas`; `--bytes-dir` \| `--bytes-desde-tar` | 0; 1 con algo sin explicar; 1 con mensaje (`--aplicar` sin `--store`, antivirus caído); 2 de argparse |
| `ingesta-viva` | `correr`, `backfill` (`--tar --casilla --censo --marcas --excluir-carpeta`), `lock {estado,tomar,refrescar,liberar} [--forzar]`, `indice {verificar,reparar}`, `registro {verificar,reparar,buckets}` | `correr`/`backfill`: 0 si `ok`, 1 si no; señal TERM: 143 |
| `vistas` | `--filas --buckets --padron --salida --sombra --publicar --incremental --actualizadas --cuerpos --reemplazar --materializar --solo --optimizar-indices --aplicar` | 0; 1 con problemas; 2 de argparse |
| `captura` | `listar --casilla --n`; `rebotes --casilla --desde --grep`; `bajar --casilla --lote --out --estado`; `purgar --casilla --bitacora --store --dias --aplicar`; todos `--host --cred` | `bajar`: 1 con errores de FETCH; mensaje y 1 ante UIDVALIDITY cambiada o sin UIDPLUS |
| `baja` | `--raiz --clave (repetible) --trabajo --aplicar` | 1 si quedan rastros o el cuadre no da |
| `reemplazar` | `--tar --store --trabajo --aplicar` | 0 sin rechazados, si no 1 |
| `verificar` | `acceso --como --raiz --padron --buckets --filas --muestra` | 0 sin discrepancias |
| `consultar` | `--raiz`; `buscar [q] --desde --hasta --de --para --cc --asunto --adjunto --con-adjuntos --message-id --casilla --carpeta --lote --clase --limite --huella`; `leer <id>`; `cobertura` | 0 si `estado == "ok"` |
| `acl` | `plan --padron --buckets [--sombra] --salida [--vistas]`; `ensayar \| aplicar \| verificar --plan`; `bootstrap [--aplicar] [--evidencia]` | 0; 1 con faltantes o rechazo |
| `acl-smb` | `--padron --buckets [--vistas] [--sombra] --authfile [--servidor --share] [--aplicar]` | 1 con `faltan` o `sin_grupo` |
| `grupos` | `ensayo --padron --buckets [--sombra] --plan`; `aplicar --plan` | 3 con un directorio que no administra grupos |
| `pst-copiar` | `copiar`, `verificar`, `borrar`, `cerrar-automatico` | |
| `foto-remota` | `relevar`, `ensayo`, `aplicar`, `esperar`, `limpiar`, `preparar`, `terminar`, `censo` | |
| `parsear` | `--pst --lote --out [--sha256 --jobs --semilla]` | |
| `reconstruir` | En este orden: `arbol`, `pst` (del destino), `comparar`, `excepciones`, `esperado`, `aprobar`, `imap` (del destino). Con un destino que no los trae, esos dos no aparecen (§2.3, `destino.verbos`) | 0; 1; 2 error fatal |
| `aviso` | `--log --estado [--ahora]` | 0 |
| `plugins` | — | Lista puntos, proveedores, el configurado de cada punto y los diagnósticos. 1 con diagnósticos |
| `config` | — | La configuración vigente, sin secretos |
| `version` | — | `VERSION` |

## 5. Formatos (los de la herramienta en uso, tal cual)

### 5.1 El store

```
<raíz>/
  store/colectivo/<bucket>/<xx>/<clave>.eml      un .eml una sola vez; <xx> = los dos primeros hex de la clave
  store/reservado/<bucket>/<xx>/<clave>.eml
  _indice/colectivo/  _indice/reservado/          índices por año (§5.6)
  _vistas/<sam>/                                  vista personal (§5.6)
  _cuarentena/<lote>/<clave>.eml                  lo que no entra (antivirus, cifrado, sin explicar)
  _log/registro.sqlite                            el registro (§5.5)
  _log/ingesta.lock                               el lock (§5.10)
  _log/bajas.jsonl                                {clave, fecha, por} por cada baja
  _acl/                                           planes y respaldos de DACL
```

- `<bucket>` = `sha256(area + "|" + ",".join(sorted(set(identidades))))[:12]`.
- Las rutas que guarda el registro son relativas a la raíz y van **siempre con `\`**, también cuando escribe Linux.
- Un `.eml` se escribe en `<archivo>.parcial`, con `fsync`, control de tamaño y `os.replace`.
- No se crean árboles arriba de lo que ya existe: `store/<area>` tiene que existir; una carpeta nueva de bucket o de
  vista se crea vacía y recibe su ACE antes del primer archivo.

### 5.2 El lote `<lote>.tar`

Tar sin comprimir, que la ingesta lee sin extraer. El parser escribe primero los cuatro metadatos y después los
`.eml`; la captura escribe todos en orden alfabético. Miembros con `mtime=0`, `uid=gid=0`, modo `0644`.

```
lote.json          {"lote", "fuente": "pst"|"captura", "origen", "sha256_origen", "herramienta", "version" ("1.0"),
                    "opciones", "generado" (ISO UTC), "n_eml", "n_errores"}
                   el parser suma "semilla_readpst" y "cuerpo_rtf" {rtf_descartado, cuerpo_rtf_html|texto|plano,
                   rtf_sin_convertir, anomalias}
censo_fuente.json  [{"carpeta": "<ruta con / desde la raíz>", "n_eml": n}]
mensajes.jsonl     {"archivo": "eml/<carpeta>/<n>.eml", "carpeta", "bytes", "sha256", "message_id" | null,
                    "fecha" | null} por línea
herramienta.log    la salida de errores de la herramienta
eml/<carpeta>/<n>.eml
```

Un cuerpo que solo venía como RTF comprimido entra como primera parte, con la cabecera de parte
`X-Correo-Archivo-Cuerpo: rtf-html | rtf-texto | rtf-plano` (y `rtf-conservado` en el `rtf-body.rtf` que queda si no
se pudo convertir). La clave de dedupe ignora esas partes.

### 5.3 El padrón `padron_correo.json`

```
{"generado", "hash", "dominios_propios": [...],
 "personas": [{"sam", "nombre", "casillas": [...], "jefe": "<sam>" | null, "activo",
               "<campo de dirección>", "<campo de mando medio>", "cuenta_ad": bool (falta = true), ...}],
 "listas":   [{"id": "<prefijo_lista><NOMBRE>", "casilla", "miembros": ["<sam>", ...] | null}],
 "dobles":   {"<sam>": "<cuenta de prueba>"},
 "externas": ["<dirección de dominio propio que es de alguien de afuera>"],
 "sistema":  ["<dirección de dominio propio que no es de nadie>"],
 "overrides": [...]}
```

- `hash` = SHA-256 del JSON canónico (claves ordenadas, `ensure_ascii`, separadores `,` y `:`) de todo lo público
  menos `hash` y lo que empieza con `_`. Un campo propio de la instalación entra al hash aunque el motor no lo lea.
- Rechazos (`ValueError`): hash distinto, `sam` o id de lista repetidos, una casilla en dos identidades, una
  dirección en `externas` que también es de una identidad, una de `sistema` que también es identidad o externa.
- Identidad de una dirección: `externas` primero (externa), después `sistema`, después dominio no propio (externa),
  después la casilla (persona o lista), y si no, `desconocida-propia`.
- Lectores: la cadena de una persona es ella y sus jefes hasta alguien de dirección, excluido. Área `reservado` si
  hay una identidad desconocida o la válvula; `colectivo` si hay alguien que no es de dirección y no es gestión
  interna (todos de dirección o mando medio y sin externos); si no, `reservado`. Un grupo de lectura por identidad
  que no es de dirección.

### 5.4 La clasificación

`{"carpetas": {"no_deseado": [...], "eliminados": [...], "borrador": [...], "enviados": [...]},
"spam": {"spamassassin_umbral": float, "rspamd_umbral": float}, "boletin": {"precedence": [...]},
"dominios_sensibles": [...]}`. Las cuatro primeras claves son obligatorias. Las claves `_` y `*_comentario` son
comentarios. Las reglas con nombre de la conciliación: `no_deseado`, `eliminados`, `borrador`, `cuarentena`,
`boletin`, `negocio`, `excluida`, `sin_metadatos_vencido`, `sin_message_id`.

### 5.5 El registro `_log/registro.sqlite`

- `mensajes(clave PRIMARY KEY, area, bucket, archivo, identidades, fuentes)`; `identidades` y `fuentes` en JSON,
  `fuentes = [{"casilla", "carpeta", "lote"}]`. `clave` = SHA-256 hex de la clave de dedupe.
- `reemplazos(clave, lote, regla, sha256_previo, sha256_nuevo, fecha)`.
- Invariante: la ruta `archivo` es la verdad; `area` y `bucket` son los de esa carpeta y la carpeta es
  `bucket_id(area, identidades)`. Un registro con una fila que no lo cumple no se escribe.
- Se arma en local y se publica sin pisar: `registro_publicacion_<tipo>_<AAAAMMDDTHHMMSS>_<hex8>.sqlite` creado con
  modo `xb`, el vigente apartado con un renombre sin pisar, el nuevo en su lugar, relectura del SHA-256 y recién ahí
  se retira el anterior. Ante una falla, `PublicacionRegistroError(mensaje, estado)`.
- La clave de dedupe es el `Message-ID` normalizado; sin él, la de respaldo: `fecha_utc` al segundo + `de` + `para`
  ordenados + `asunto_sha1` + cantidad de adjuntos. Un `Message-ID` reutilizado para otro envío (distinta fecha,
  remitente o huella del asunto) se guarda aparte con la clave
  `SHA256("message-id-reutilizado-v1|" + mid + "|" + JSON(firma))`.

### 5.6 Índices y vistas

- Carpeta `_indice/<area>/` o `_vistas/<sam>/`: `current.json` = `{"version", "generado", "shards": {"<AAAA>":
  "<AAAA>_<version>.sqlite"}, "cobertura": {...}}` y un `.sqlite` por año (el año 0 = sin fecha legible).
- Cada `.sqlite`: `mensajes(clave PRIMARY KEY, message_id, fecha_utc, de, para, cc, asunto, cuerpo, clase, area,
  bucket, archivo, adjuntos, fuentes)` y `texto USING fts5(asunto, cuerpo, de, para, content='mensajes',
  content_rowid='rowid', tokenize='unicode61 remove_diacritics 2')`.
- Se abren con `file:<ruta>?mode=ro&immutable=1` (UNC: `file:////servidor/share/ruta?...`).
- Se publican copiando una versión nueva y reescribiendo `current.json` al final; nunca se modifica un `.sqlite`
  publicado. Quedan las 3 últimas versiones de cada año (0 si la publicación borró filas: las viejas tienen cuerpos).
- `indice_filas.jsonl` (una fila por mensaje guardado): `{"clave", "message_id", "fecha_utc", "anio", "de", "para",
  "cc", "cco", "asunto", "cuerpo" (texto, hasta 64 KiB), "adjuntos": [{"nombre", "tipo", "bytes"}], "clase",
  "area", "bucket", "archivo", "identidades", "fuentes", "sensitivity", "in_reply_to", "referencias", "ses_ids"}`.
  `ses_ids` son los ids del relay de salida (el nombre del campo se conserva).
- `indice_actualizadas.jsonl`: `{"clave", "anio", "area_previa", "bucket_previo", "archivo_previo",
  "identidades_previas", "area", "bucket", "archivo", "identidades", "fuentes"}`.
- `vistas.json`: `{"sombra", "generado", "vistas": [{"sam", "rol", "n", "cuenta_acl"}]}`.
- Cuadre: registro = índice (`faltan`, `sobran`, `area_distinta`, `repetidas`, `bucket_distinto`,
  `registro_incoherente`).

### 5.7 Conciliación y salidas de una ingesta (`--trabajo`)

- `conciliacion.json` (`indent=1`, claves ordenadas): contadores por regla, `carpetas` con
  `duplicados_misma_fuente`, `totales` (con `message_id_reutilizado`), el bloque `metadatos` y el bloque `cuerpos`
  `{"sin_cuerpo", "sin_cuerpo_adjunto", "desde_rtf": {...}, "parser", "parser_descartaba_rtf"}`. Una ingesta no
  cierra con un ítem sin explicar.
- `buckets.json` (`indent=1`, orden `(area, bucket)`): `[{"bucket", "area", "identidades", "grupos", "n"}]`.
- `informe.txt`, `registro.sqlite` (local), `corrida.json` `{"lote", "casilla", "dueno", "fuente", "aplicar",
  "eliminados", "antivirus", "generado"}`.
- `por_mensaje` (ingesta viva): `{"archivo", "carpeta", "sha256", "bytes", "message_id", "clave", "destino",
  "regla", "meta"}`, con `destino` ∈ `guardado | duplicado | cuarentena | malware | no_deseado | eliminados |
  borrador | error_parser | pendiente_meta`.
- Censo de carpetas del cliente: el de `mail arbol --clases`. Marcas: el de `mail marcas` (§5.8).

### 5.8 Marcas

`[{"store", "carpeta", "message_id" | null, "sensitivity" (0-3), "cco": [...], "de", "para": [...] (To+Cc,
ordenados), "fecha_utc" ("AAAA-MM-DDTHH:MM:SSZ"), "asunto_sha1", "n_adjuntos"}]`: solo ítems con sensibilidad
mayor que 0 o con Cco.

### 5.9 Metadatos de la captura (`mailcow`)

`<base>/meta/AAAAMMDD.jsonl`, por `Message-ID`: registros `rspamd` (`score`, `action`), `postfix`
(`entregas[].to/orig_to/ses_id`, `bcc`) y `hueco`. Completo = hay Rspamd y Postfix fuera de la copia. El sobre son
las entregas de los registros con `bcc: false`, sin las casillas de archivo. Un mensaje sin metadatos completos queda
`pendiente_meta` hasta `pendiente_horas` desde el `generado` del lote; después entra con `sin_metadatos_vencido`.
Sin `Message-ID` entra en el acto con `sin_message_id`.

### 5.10 Lock, bitácora y estado

- Lock `_log/ingesta.lock`: `{"dueno", "host", "pid", "proceso", "tomado", "refrescado"}`, creado con `O_EXCL`. Sin
  refrescar más de 6 h = viejo: se avisa y nunca se roba. `proceso: "sesion"` = tomado a mano, reentrante para el
  mismo dueño.
- Bitácora `<base>/ingesta/ingesta.sqlite`: `lotes(lote, casilla, tar, generado, n_eml, registrado)` y
  `mensajes(lote, archivo, casilla, carpeta, sha256_crudo, bytes, message_id, estado 'pendiente'|'ingerido', destino,
  regla, clave, sha256_store, meta, ingerido, purgado)`. `sha256_store` es la huella releída en el store: `purgar`
  exige que el store la siga dando.
- Estado `<base>/estado_ingesta.json`: `{"generado", "ok", "lotes_ingeridos", "mensajes", "guardados",
  "duplicados", "cuarentena", "malware", "sin_explicar", "pendientes_meta", "sin_metadatos_vencido",
  "identidades_sin_grupo", "direcciones_sin_identidad", "indices_publicados", "indice", "avisos", "omitida",
  "padron_hash", "duracion_s", "error"}`. Cuadre del día en `<base>/ingesta/cuadre_verificado.json`.

### 5.11 Plan de permisos y plan de grupos

- Plan de permisos: `{"sombra", "raiz": Bloque, "estructurales": [Bloque] (store, _indice, _vistas),
  "areas": [Bloque] (store\colectivo, _indice\colectivo), "buckets": [{"bucket", "area", "ruta", "aces"}],
  "vistas": [Bloque]?, "hash"}`. `hash` = SHA-256 del JSON canónico del plan sin `hash`. Se escribe con
  `ensure_ascii=False, indent=1`.
- Plan de grupos: `{"Schema": 1, "Sombra", "Groups": [{"Sam", "SID", "Create", "BeforeMembers", "DesiredUsers",
  "Description"}], "CreateTestUsers": [{"Sam", "Description"}]}`, y el diff `[{"grupo", "accion", "altas", "bajas",
  "sin_cuenta_en_ad"}]`.
- Huella de ensayo: `<plan>_ensayo.json` antes de aplicar; `aplicar` rehúsa sin ensayo, con otro plan o si ya existe
  `<plan>_aplicar.json`.
- Resultado del script, como se escribe en disco (`ensure_ascii=False, indent=1`), con `Error` como texto (`""` si no
  hubo error) y `Resultado` (JSON del script, código 0) o `Salida` (texto, otro código):
  - plan de grupos (`<plan>_ensayo.json`, `<plan>_aplicar.json`): `{"Plan", "ExitCode", "Error", "Resultado" | "Salida"}`.
    `aplicar` exige `huella["Plan"] == plan` y `huella["ExitCode"] == 0`;
  - plan de permisos (`ensayar`, `aplicar`, `verificar`): `{"Modo", "ExitCode", "Error", "Resultado" | "Salida"}`.

### 5.12 Lote copiado y permisos temporales

- `manifest_lote.json`: `{"lote", "origen", "archivo", "bytes", "sha256", "copiado", "duracion_s",
  "dueno_en_destino", "via_local", "transitoria", "gates_borrado"}` y, con foto, `pc`, `corte_utc`, `foto`.
- Permisos temporales: las salidas de `Estado`, `Agregar` y `Quitar` de cada perfil, con el respaldo
  `<carpeta_respaldos>\<sello>_<sufijo>.aclbackup`.

### 5.13 Árbol regenerado (`reconstruir arbol`)

`arbol/<niveles saneados>/<clave>.eml`, `manifiesto.json`, `carpetas.json`, `esperado.json` y `cuadre.json` (solo
por lote con su conciliación), con los campos de la herramienta en uso. El saneo de nombres es reversible (`%XX`
para `<>:"/\|?*`, controles, `%`, espacios y puntos del borde, y la primera letra de los nombres reservados de
Windows). `esperado.json` lleva por ítem la huella del `.eml`: `message_id`, `fecha_utc`, `de`, `para`,
`asunto_sha1` (del asunto como lo decodifica el cliente de `comparacion`), `n_adjuntos`, `adjuntos`, `cuerpo`,
`cuerpos_adjuntos` y, si hacen falta, `asunto_convocatoria_sha1`, `para_invalidas`, `organizadores_calendario`,
`cuerpos_alternativos`, `fecha_offset_abreviado`.

### 5.14 Registros de los destinos (`pst.json`, `thunderbird.json`)

El de la herramienta en uso: `ok`, `error`, `generado`, `arbol`, `pst {archivo, bytes, sha256, version}`,
`imap {host, puerto, raiz, loopback, servidor}`, `sanear_destinatarios`, `sanear_convocatorias`, `imap_vaciado`,
`subida`, `sync`, `acomodo`, `conteo`, `outlook {perfil, abierto_por_mi, perfil_previo, reabierto, dialogos_clave}`,
`tiempos`.

Del destino `thunderbird` (`thunderbird.json`, en la carpeta del árbol; si `mail importar` dejaría afuera un mail del árbol por tomarlo como repetido de otro, `ok` es falso y el motivo va a `importar.errores`): `ok`, `aplicar`, `generado`, `arbol`,
`cuenta`, `raiz` (los niveles bajo la raíz de la casilla) y `importar` (el informe de `mail importar --json`: por
carpeta, sus `niveles` del árbol, `especial` y `destino`). `huellas` lo lee para traducir las carpetas de Thunderbird
a las del árbol: `∕` vuelve a `/` y la carpeta especial a la que se fusionó una del árbol vuelve a su nombre.

### 5.15 Huellas, comparación, excepciones y aprobación

- Huellas del cliente: el formato de `mail huellas` (`store`, `archivo`, `raiz`, `carpetas` con `niveles`, `ruta`,
  `n`, `tipo`, `por_defecto`, `items` y `errores`).
- `comparacion.json`, `excepciones.json` y `aprobacion_regeneracion.json`: los de la herramienta en uso. `aprobar`
  exige `verde`, `huellas.origen == destino.origen_huellas`, que el archivo de excepciones no cambió y ata
  `esperado_sha256`, `cuadre_sha256`, `comparacion_sha256` y el SHA-256 del archivo de datos regenerado.

## 6. Qué es ensayo, OK, aplicar y relectura en cada escritura

**Ensayo** = corre todo y dice qué haría, sin escribir donde importa. **OK** = una persona lo mira y decide (el
componente no lo pide: lo pide el proceso de la instalación). **Aplicar** = `--aplicar`. **Relectura** = después de
escribir se vuelve a leer y se compara.

| Escritura | Ensayo (sin `--aplicar`) | Aplicar | Relectura |
|---|---|---|---|
| `ingerir` al store | Todo en `--trabajo` local: conciliación, buckets, filas, informe, registro | `.eml` al store, cuarentena, registro publicado sin pisar, con el lock | SHA-256 de cada `.eml` escrito y del registro publicado |
| `ingesta-viva correr` | Ingiere en memoria contra el registro publicado; no toma el lock ni escribe el store, la bitácora (salvo el alta de lotes) ni el estado | Carpeta del bucket, ACE, `.eml`, registro, índices, vistas, bitácora, estado | Hashes del store en paralelo (`hilos_relectura`), cuadre registro = índice |
| `vistas --publicar/--incremental` | Arma los shards en `--salida` | Copia versión nueva y reescribe `current.json` | Cuadre |
| `captura bajar` | — (solo lee la casilla) | — | Estado por UID y UIDVALIDITY |
| `captura purgar` | Lista lo que sacaría | `UID STORE \Deleted` y `UID EXPUNGE` solo de lo que el store sigue dando con la huella de la bitácora | La huella en el store, antes |
| `baja` | Lista los rastros | Borra `.eml`, filas, shards nuevos y deja `bajas.jsonl` | Busca rastros y cuadra |
| `reemplazar` | `reemplazo.json` | Reescribe el `.eml` en su lugar y anota en `reemplazos` | SHA-256 nuevo |
| `acl ensayar/aplicar` | `Ensayar` (huella del ensayo) | `Aplicar` con respaldo previo | `Verificar` y relectura en el script |
| `acl-smb` | Dice qué falta | Agrega lo que falta | Relee la DACL |
| `grupos` | `ensayo` (huella) | `aplicar` del mismo plan | Membresía al final |
| `permisos.temporal_lote` | `Estado` | `Agregar` / `Quitar` con foto y respaldo | Igualdad con lo esperado |
| `pst-copiar copiar` | Dice qué copiaría | Copia con hash en una pasada | Relee el destino; origen intacto |
| `pst-copiar borrar` | Valida cuadre, aprobación y cierre | Borra la copia cruda | Relectura del borrado |
| `foto-remota` | `ensayo` | `aplicar` / `preparar` / `terminar` | Hash y relectura |
| `reconstruir` (destino) | `pst --ensayo`; `thunderbird` sin `--aplicar` | Restaura al cliente | Conteo por carpeta; SHA-256 con el cliente cerrado (`pst`); el conteo releído de `mail importar` (`thunderbird`) |
| `reconstruir aprobar` | — | Escribe la aprobación | Rehúsa si cambió algo de lo atado |

Un lote se ingiere bajo el lock. Una corrida cortada se reanuda desde su diario. La ACE de una carpeta nueva se pone
antes de escribir su primer archivo.

## 7. Plugins incluidos

| Plugin | Puntos | Notas |
|---|---|---|
| `ad` | `directorio`, `permisos`, `fuente` | Grupos, cuenta de servicio, NTFS por PowerShell (transporte de §2.4) y por SMB, permisos temporales de lote, foto de otro equipo |
| `archivo_fijo` | `directorio` | Un padrón congelado y ningún grupo que administrar |
| `ninguno` | `permisos`, `captura`, `aviso` | No hace nada |
| `smb` | `almacen` | UNC en Windows, CIFS en Linux |
| `local` | `almacen` | Una carpeta local |
| `mailcow` | `captura` | Rspamd y el sobre de Postfix |
| `pst` | `fuente` | `readpst` en contenedor, cuerpo RTF |
| `outlook` | `fuente`, `destino`, `comparacion` | Censo y marcas por COM (con `mail`), regeneración por un IMAP efímero y un perfil aparte, reglas de comparación |
| `thunderbird` | `destino`, `comparacion` | Con `mail importar` y `mail huellas` |
| `eml` | `destino` | El árbol solo |
| `correo` | `aviso` | SMTP |

## 8. Compatibilidad con la herramienta en uso

Quien la usa hoy (personas, agentes, el servicio y sus pruebas) no tiene que notar el cambio.

**Se conserva:** los comandos, opciones, ayudas, salidas de texto, mensajes de error y códigos de salida; el store,
el registro, los índices, las vistas, la conciliación, la bitácora, el lote y los planes, byte a byte; los
diccionarios que devuelven las funciones; los nombres que otros programas importan, públicos y privados (también los
del paquete interno de la herramienta, `comun.<modulo>`); y que una prueba pueda sustituir uno de esos nombres
(`patch.object`) con el mismo efecto que antes.

**Cómo:**

- Cada módulo de la herramienta en uso tiene **un heredero** en el componente con el mismo nombre de archivo
  (`ingerir.py` → `archivo.ingerir`; `comun/modelo.py` → `archivo.nucleo.modelo`; un módulo que es todo de una pieza
  concreta pasa entero a su plugin, por ejemplo `comun/metadatos.py` → `archivo.plugins.mailcow.metadatos`). El
  heredero tiene todos los nombres de nivel superior del módulo viejo: los suyos, los de un plugin reexportados o, si
  son de la casa, los que suma la fachada.
- La instalación deja sus archivos de siempre como fachadas cortas, con su docstring de siempre:

  ```python
  """<el docstring de siempre>"""
  import politicas_archivo                        # ubica el componente y registra configuración, textos y plugins
  from archivo import compat, ingesta_viva
  compat.fachada(__name__ if __name__ != "__main__" else "ingesta_viva", ingesta_viva, politicas_archivo,
                 politicas_archivo.EXTRAS.get("ingesta_viva"), doc=__doc__)
  if __name__ == "__main__":
      ingesta_viva.como_script()
  ```

  `compat.fachada(nombre, impl, extras=None, nombres=None, doc=None, reemplaza=())` hace `sys.modules[nombre] =
  impl`, suma los `nombres` de `extras` al módulo y, con `doc`, pone ese docstring en el módulo (la ayuda de `--help`
  sale de él). Un extra con el nombre de algo que el heredero ya define es `ExtensionError`, salvo que ese nombre
  venga en `reemplaza`: así un extra de la casa nunca pisa sin aviso una función del motor. Un submódulo del paquete
  viejo es una fachada más: `comun/modelo.py` llama a `compat.fachada("comun.modelo", modelo, ...)` y `from comun
  import modelo` da el heredero.

  **`como_script()`.** Cada heredero que era un programa expone `como_script()`, que hace exactamente lo que hacía el
  bloque `if __name__ == "__main__":` del módulo viejo, y la fachada lo llama. En el heredero `__name__` nunca vale
  `"__main__"`, así que lo que vivía en ese bloque se perdería. Por ejemplo, `ingesta_viva.como_script()` instala el
  manejador de `SIGTERM` (salida 143, con el lock y la credencial temporal liberados) antes de `sys.exit(main())`; el
  de `baja` llama a `main()` sin usar lo que devuelve, como hoy.
- **Las funciones se buscan en su módulo al llamarlas.** Código que pasó a un plugin llama a los nombres de su
  heredero a través del heredero (`from archivo import reconstruir as _r` dentro de la función; `_r._bloqueado(...)`):
  así sustituir `reconstruir._bloqueado` en una prueba lo sustituye también para el plugin. Los módulos del motor se
  usan como atributo (`store_fs.sha256_archivo(...)`, `ingerir.os.replace`), nunca copiados con `from x import y`.
- **Los textos de la casa** (ayudas, avisos, partes de `informe.txt`) salen de `[textos]` (§3.2): la instalación
  registra los suyos.
- **Las rutas que la herramienta calculaba junto a su archivo** (el archivo de clasificación por defecto, la carpeta
  del parser, los `.ps1`, la configuración del IMAP efímero) salen de la configuración, o del componente si son suyas.

**Cambia:** una traza de Python muestra los archivos del componente; `__file__` de un módulo es el del componente.
Y `consultar buscar` (`consulta.buscar`) suma filtros por atributo, todos opcionales: `--asunto`, `--cc`, `--adjunto`
(nombre de un adjunto), `--con-adjuntos`, `--message-id` (exacto), `--casilla`, `--carpeta` y `--lote` (de las
fuentes del mail). Sin ninguno, la consulta, la respuesta y los códigos son los de siempre; la ayuda del verbo los
lista. Nada más a propósito.

> `[SUPUESTO — a confirmar por quien decide el componente]` Ante una falla inesperada, la traza que imprime un verbo
> (`traceback.print_exc`) apunta a los archivos del componente y no a los de la instalación. El comparador normaliza
> en stderr solo las líneas de marco de una traza (`  File "…", line N, in f` y la línea de fuente que le sigue); el
> encabezado y la línea final con el tipo y el mensaje de la excepción se comparan. Si no se confirma, cada verbo
> tendría que atrapar y mostrar la falla de otra manera, que sería otro cambio visible. Cualquier otra diferencia que encuentre el comparador se corrige en el componente, o se anota
acá y en el pedido de la entrega con su motivo antes de entregar.

**Se prueba:**

1. `python -m archivo.comparar correr --anterior <carpeta> --fachadas <carpeta> [--entorno <carpeta> ...]
   [--escenarios <json>] [--solo <id|módulo>]... [--cobertura <json>] [--tiempo-max <s>] [--base <json>]
   [--informe <json>]` corre cada escenario dos veces, una por lado, en un proceso nuevo y
   sobre el mismo mundo inventado (§9), y compara salida, errores, código de salida, retorno de las llamadas de
   librería, las llamadas a los dobles (SMB, IMAP, antivirus, transporte, SMTP, esperas de `time.sleep`) y el árbol
   entero del mundo, byte a byte. Los dos lados corren uno detrás del otro en el mismo camino absoluto, con los
   relojes, la identidad del equipo, los azares y `PYTHONHASHSEED` fijos en el hijo. Cada escenario declara qué
   espera del lado viejo (código de salida y un efecto mínimo); si no lo cumple, es `FALLÓ (expectativa)` y nunca
   cuenta como igual. Una línea por escenario: `igual`, `DISTINTO (<campos>)` o `FALLÓ`; sale 0 solo si todo es
   `igual`. **Se normalizan solo dos cosas:** las rutas del componente y de `mail`, y la huella de caché de
   `cuadre_verificado.json`, que el comparador recalcula con los datos de ese lado y acepta solo si coincide.
   Cualquier otra normalización es un cambio de este contrato.
   - `--solo` (repetible) filtra por id o por módulo; `--cobertura <json>` corre el lado viejo con `trace` y escribe
     la cobertura; `--tiempo-max <s>` (por defecto 300) corta un escenario; `--base <json>` usa otra base portada
     (por defecto la del componente).
   - `--escenarios <json>` corre **los de ese archivo en lugar de** los incluidos (no se suman).
   - El hijo se corre por ruta (`python -B <comparar>/hijo.py <trabajo.json>`), no como `-m`: el lado nuevo importa
     su propio paquete `archivo` y el de la instalación puede tener un `dobles.py`, y con `-m` chocarían con los del
     comparador.
   - `datetime.now()` lee el mismo reloj que `time.time()`: arranca en 2026-01-15T12:00:00Z y avanza solo con
     `sleep`, así una espera mueve los dos igual (el lock, `tomado`/`refrescado`).
   - **El lado como receta** (`lado.json`, docstring de `comparar/lados.py`): capas de `git archive` (repo, commit,
     rutas) y de carpetas, el doble del controlador de dominio donde se lo pida, `modulos`, `ruta`, `servidor` y `raices` (alias para
     las claves de la base: `"<alias>:<archivo>"`). Una carpeta sin `lado.json` es la herramienta entera. La receta
     de una instalación nombra sus repos: vive fuera de este componente.
   - **El escenario** (docstring de `comparar/__init__.py`): `id`, `modulo`, `clase`, `argv` con `{mundo}`/`{ws}`,
     `codigo`, `pasos`, `mundo`, `dobles`, `ganchos`, `preparar`, `entorno`, `entrada`, `servidor`, `solo_windows`,
     `tiempo_max`, `senal`, `cuadre` y `espera` (obligatoria: `salida` y al menos un `efecto`).
   - **Campos que se comparan:** a los de arriba se suman `esperas` y `dobles` (lo que quedó en el SMB y la casilla
     IMAP de juguete) como campos propios, y `cuadre` cuando la huella escrita no es la que da el store. En una
     cadena, cada campo lleva `paso<n>.` adelante.
   - `python -m archivo.comparar listar [--escenarios <json>] [--solo <id|módulo>]...`: una línea por escenario con
     `id`, `módulo`, `clase` y `solo Windows`, separados por tabulador.
2. `python -m archivo.comparar nombres [--anterior <carpeta>] --fachadas <carpeta> [--entorno <carpeta> ...]
   [--solo <id|módulo>]... [--base <json>]`: cada nombre de nivel superior de cada módulo viejo existe en su
   fachada. Con `--anterior`, verifica antes la base contra ese lado. Un archivo de la base sin fachada en el lado
   nuevo se lista como `sin fachada` y no cuenta como falla.
3. `python -m archivo.comparar base --verificar --anterior <carpeta>`: la herramienta de `--anterior` es la que se
   portó (`base_portada.json`). `python -m archivo.comparar base --generar --anterior <lado> --salida <json>
   [--archivo <clave>]...` la escribe; sin `--archivo`, toma las claves de la base que ya está en `--salida`. La
   huella de cada función sale de su texto fuente (`ast.get_source_segment`, fines de línea normalizados), no de
   `ast.dump`: da lo mismo en Python 3.11 y 3.12.
4. `python -m archivo.comparar ps1 --anterior <carpeta> [--fachadas <carpeta>] [--entorno <carpeta> ...]
   [--solo <id|módulo>]...`: con `--fachadas`, el lado nuevo usa la política de la instalación; sin él, este
   componente con `ARCHIVO_CONFIG`. Cada plantilla armada con la configuración de la casa da el
   mismo script que el viejo, salvo los comentarios (con el tokenizador de PowerShell; sin PowerShell, se saltea y lo
   dice). En `comparar correr`, el script que llega al transporte doble se compara igual, por tokens sin comentarios.
5. Del lado que recibe: sus pruebas con las fachadas, iguales prueba por prueba; y una ingesta real en ensayo con
   las dos versiones, en bases separadas, con el mismo resultado.

## 9. Pruebas

Solo correos, casillas, personas y dominios inventados (`@ejemplo.test` para la casa, otros `.test` para terceros).
Sin red. Ningún archivo binario en el repo: los `.tar`, `.sqlite` y `.eml` con adjuntos se arman en un temporal
durante la prueba.

- **Motor y plugins:** `archivo/scripts/test.sh`. El directorio, los permisos, el SMB, el servidor de correo, el
  antivirus, Outlook y Thunderbird van sobre dobles (`archivo/comparar/mundo.py` y `mail`).
- **Comparador:** sus propias pruebas contra una herramienta vieja de juguete (`tests/comparar_viejo/`): lados
  iguales dan igual; un cambio en una salida, en un archivo del mundo o en una llamada a un doble se ve.
- **De punta a punta, antes de cada entrega:** la restauración y la comparación en un Thunderbird real con un perfil
  aparte y datos inventados (README, «Cómo se comprueba»).

## 10. Fuera de este componente

- El armado del padrón desde los sistemas de una instalación.
- El servicio (temporizador, montaje, credenciales, empaquetado) y el canal de avisos de su vigía.
- Las herramientas de una sola vez y las de un piloto.
- El calendario, los contactos y las tareas.

## 11. Etapas

1. Contrato, extensiones, configuración, comparador y base portada.
2. Núcleo y motor portados con sus plugins `ad`, `smb`, `mailcow`, `pst`, `outlook`, `correo` y los `ninguno`.
3. `thunderbird`, `eml`, `local` y `archivo_fijo`.
4. `archivo-0.1.0-dev.1`: revisión independiente, tag y entrega con su pedido.
5. Del lado que recibe: fachadas y configuración, el comparador contra su herramienta, sus pruebas, una ingesta real
   en ensayo y recién entonces el cambio del servicio.
