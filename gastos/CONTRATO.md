# gastos/1 — contrato de extracción (E0)

Estado E3: varias empresas, destinos, políticas, catálogo y recibos implementados.
La verificación efectiva de cada entrega consta en su manifiesto. Base del motor: v0.5.4,
commit 171a045b490fef702d390f117c340fbad6b6ad3a. No declara compatibilidad con
el motor sin los cambios de esta extracción. Ejemplos exclusivamente sintéticos.

## 1. Responsabilidades y carga

El motor presta mecanismos públicos. El paquete gastos contiene el circuito,
los contratos de imputación y política, la validación y sus pruebas. La capa
final aporta empresas, destinos y proveedores de extensiones. El código se carga
desde PLUGINS_DIR de solo lectura, nunca desde el KB. Exporta PLUGIN sin efectos
de registro al importar. Conserva nombre/grupo/trámite/consumidor gastos y prefijo
gasto_. El motor libera esas reservas y deja de importar gastos.

## 2. Extensiones genéricas del motor

API prevista en bot.plugins:
PuntoExtension(id, version, validar): contrato declarado por su consumidor.
Extension(punto, version, nombre, proveedor): implementación declarada por otro plugin.
Plugin suma puntos_extension y extensiones (tuplas vacías por defecto).
resolver_extension(punto, version, nombre): resuelve solo proveedores habilitados.
El validador del consumidor valida la forma del proveedor, no ejecuta efectos.

La carga registra declaraciones atómicamente por módulo. Después de cargar todos
los módulos se enlazan los contratos; no depende del orden de nombres. Clave única
(punto, version, nombre). Duplicados, contratos incompatibles y proveedores
inválidos no quedan disponibles y generan diagnóstico al owner. Una extensión
huérfana no ejecuta nada. Los registros participan del rollback existente. La
resolución vuelve a comprobar el perfil; un proveedor deshabilitado no es utilizable.
Una referencia configurada inválida falla cerrado; vacío significa ausencia
intencional. No se importa código por un nombre obtenido de JSON.

El plugin declara gastos.imputador/1 y gastos.politica/1. Sus tipos pertenecen al
paquete gastos, no al motor. Un proveedor declara su propio grupo de perfil.
Son código de confianza; el contexto de solo lectura no es un sandbox.

Imputador: async proponer(ctx, marco, lineas) -> resultado y async
revalidar(ctx, marco, lineas) -> None | str; nota opcional. Se conserva la forma
vigente: pendiente/opciones o lineas por número con distribucion, grupo, rotulo,
detalle, texto, estado. Distribuciones positivas suman 100, con claves enteras o
combinadas de 2 a 5 IDs distintos (0.1.0-dev.10, CONTRATO 9); agrupaciones distintas
tienen rótulos distintos y una agrupación no vacía exige rótulo. Estado JSON hasta
2 KiB. Recibe copias de líneas y marco.odoo limitado a lectura, ligado al destino.

Política: async evaluar(ctx, marco, lineas) -> {observaciones: [str], bloqueos:
[str], estado: dict}; async revalidar(ctx, marco, lineas, resultado) -> None | str.
Una excepción bloquea. Observaciones se muestran enteras; bloqueos impiden cargar.
Resultados, versión y proveedor integran la propuesta y su huella. Nunca se permite
que una política afloje identidad, confirmación, checksum o estado borrador.

## 3. Odoo nominal con destino

API prevista en bot.odoo: async llamar(ctx, modelo, metodo, args, kw, *,
destino=None). args es lista y kw es dict. Retorna el valor XML-RPC o error
clasificado sin credenciales ni cuerpo remoto sensible.

Destino explícito: {url, db, link_url, secreto_login, secreto_api_key}.
TODAS las claves son obligatorias, incluso los dos nombres de secretos. No hay
fallback de credenciales hacia otro destino. Nombres de secretos distintos para
cada destino declarado; no se acepta compartir el par entre destinos. Los valores
se resuelven en la bóveda nominal al llamar, nunca se persisten ni se registran.
URLs http/https con host, sin credenciales, query ni fragmento; link_url solo para
mostrar enlaces. db no vacío. Ningún argumento del modelo puede introducir URL,
base o nombres de secreto: solo una clave de destino validada en configuración.
None conserva el destino y los nombres globales del motor para consumidores
anteriores y configuración plana heredada.

Mantiene compuertas de sesión y acceso al servicio, timeout y controles aplicables
del broker. Revalida sesión después de la llamada. No altera globals. No incorpora
un permiso general de escritura: el plugin solo escribe por su camino confirmado.
La identidad autenticada se coteja con el vínculo nominal del destino; nunca se
compara a ciegas un uid de un ERP distinto con el uid global. Se define el comando
genérico atar-erp para valores nominales positivos; nunca recibe credenciales.
Identidades nuevas: odoo_ids_extra.usuarios_erp[clave_destino] = uid. Sin vínculo
nominal para un destino nuevo no se prepara ni carga. El uid global queda como
compatibilidad exclusiva del destino heredado.

## 4. APIs públicas auxiliares

Se declaran públicas y se prueban: lotes.registrar_consumidor, lote_ver y store;
salas_personales.registrar_tramite y de_persona; engine.estructurado e
imagen.normalizar. No se copian sus implementaciones.

Turno de lote: función pública async entregar_lote_a_turno(lote, texto), con
resolución de persona/canal/sala de origen, serialización mediante turnos.turno,
selección de sala y restauración del contexto aun ante fallo/cancelación. No se
expone matrix_adapter._sala_respuesta. El consumidor recibe error explícito si no
puede entregar; no se redirige material privado a otra sala.

## 5. Empresas, destinos y selección

gastos.json: {empresas: {casa_prueba: {company_id, zona_horaria,
diario: {ids: {ensayo: ID, principal: ID}}, etiqueta, compania, comprobante,
workflow, imputador, politica, destinos: {ensayo: DESTINO, principal: DESTINO}}}}.
Cada destino explícito exige el objeto completo del apartado 3. Los ejemplos de
host usan erp.example.test. No hay país fijo. Configuración plana sigue siendo
una sola empresa con destino heredado. Los ids de empresa y destino son slugs
[a-z][a-z0-9_]{0,40}. Claves desconocidas se rechazan con diagnóstico.

Empleados: odoo_ids_extra.empleados_gastos[empresa] = id. empleado_gastos es alias
solo para la empresa única heredada. Como los IDs no son portables entre ERPs,
se admiten empleados_gastos_destinos[empresa][destino] como overrides; el id siempre
se valida en el ERP elegido contra usuario, compañía y actividad. Ningún fallback
habilita un empleado cuyo vínculo nominal no coincida.

Una empresa accesible se infiere; varias exigen empresa. Más de un destino exige
destino explícito, salvo destino_por_defecto (0.1.0-dev.10, CONTRATO 9). La propuesta tiene empresa y destino inmutables. El mismo lote admite propuestas
sucesivas para distintos destinos, una vigente por destino, sin reenviar fotos.
Cada propuesta exige su propio OK L2 y conserva recibos independientes. La purga
se retiene mientras haya destinos declarados pendientes, hasta un plazo configurable.
Cambiar destino requiere propuesta nueva, IDs resueltos otra vez y OK nuevo. La
compañía es propia del destino: el destino admite company_id como override
validado. El diario va en la empresa por ID, uno por destino declarado, como
cuentas: el nombre de un diario se traduce con el idioma de Odoo y no sirve para
buscarlo. Un diario por texto, incompleto o dentro del destino se rechaza como
error de configuración. Se lee por ID y se valida tipo compras, compañía y activo.
Los errores de validar la configuración empiezan por «Configuración del bot
(gastos.json)» y dicen que no es un problema de Odoo.

Se rechazan alias de destino con igual identidad canónica (url normalizada, db)
dentro de la configuración; nombres diferentes no crean dos ERPs. No se reenvía
una corrida ya aplicada al mismo ERP mediante otro alias.

## 6. Persistencia y contrato para el addon

Se conservan DATA_DIR/gastos, lote L seguido de seis dígitos, prefijo gasto_,
grupo/trámite/consumidor gastos y marcador exacto [<lote>/F<nn>], por ejemplo
[L000001/F01]. El número es el de la foto principal, con al menos dos dígitos.
Gasto: nombre '<comercio> <marcador>'.
Hoja: 'Rendición <persona> <fecha mínima YYYYMMDD>< rótulo opcional> [<lote>] · <pago>'.
Los valores exactos de pago y agrupación se fijan en FORMATOS.md, extraídos de la
base. No se cambia el marcador para separar destinos: la separación es el ERP,
la compañía y la bitácora. En el mismo ERP no se duplica una corrida.
Adjunto principal: 'Comprobante <marcador>.jpg'. Otro respaldo:
'Respaldo <marcador> foto <nn>.jpg'. SHA-256 verifica originales; el checksum Odoo
SHA-1 del JPEG normalizado verifica el adjunto contra el contenido enviado.

Propuesta nueva versionada: empresa, identidad canónica de destino, revisión de
configuración, usuario/empleado/compañía/diario resueltos, proveedores y contratos,
resultado de políticas, líneas y checksums. Secretos nunca entran en la huella.
Recibos separados por lote, empresa y ERP canónico; escribir propuesta nueva no
borra recibos anteriores. Los estados antiguos sin destino se interpretan solo
como destino heredado, conservando archivos y huellas pendientes. Si no se puede
establecer ese destino unívocamente se bloquea y se pide revisión, sin escritura.
Un OK existente nunca autoriza una propuesta nueva ni otro destino.

Preparar solo lee. Cargar exige L2 y la huella mostrada, revalida identidad,
configuración, imputación y política. Conserva reintentos idempotentes, varias fotos,
fotos excluidas, hojas por pago y agrupación, impuestos vacíos por defecto (salvo la
factura estándar con impuestos del apartado 9) y todo en borrador. Nunca envía, aprueba ni contabiliza. Los fallos parciales conservan
recibos suficientes para retomar sin duplicar gastos, hojas ni adjuntos.

## 7. Verificación y entregas siguientes

E1: APIs genéricas y pruebas de carga/rollback/orden/perfil, destino/secretos,
identidad, sesión, aislamiento concurrente y turno de lote.
E2: extracción equivalente, pruebas de gastos con cargador real contra git archive
de una ref exacta del motor modificado, núcleo sin imports ni reservas de gastos.
E3: varias empresas/destinos, aislamiento, compatibilidad e idempotencia.
E4: integración del addon y paquete reproducible. Validación externa real y corte
de versión quedan separados de las pruebas locales; no se declaran ejecutados.

Cada entrega incluye manifiesto, base, hashes y verificaciones. Sin push, nuevo
repositorio ni despliegue durante E0-E2. Los contratos se ajustan por observaciones
con revisión explícita y registro de diferencias; nunca mediante cambio silencioso.

## Revisión 1

El marco de imputador y política incluye empresa y destino (claves), además de
company_id, tz, uid y odoo de lectura ligado al destino. Los textos de identidad
gastos_requiere_acceso y gastos_credenciales pasan al plugin; textos en configuración
permite overrides. Prueba obligatoria: ensayo cargado, propuesta principal, OK nuevo,
carga principal; recibos de ensayo intactos y su OK incapaz de autorizar principal.

## Revisión 2 — categorías (alcance E3)

Cada empresa declara categorías como nombre visible -> {default_code, ids}.
default_code es opcional y, si se declara, es texto no vacío; ids es un mapa destino -> entero positivo
que reemplaza la referencia por código solo en ese destino. El modelo ofrece
exclusivamente nombres visibles del catálogo. La resolución admite productos
can_be_expensed de la compañía elegida o compartidos (company_id vacío), siempre
activos. Cero coincidencias o varias coincidencias fallan cerrado; nunca se elige
la primera. El ID resuelto y su referencia integran la propuesta y se revalidan
antes de aplicar. Los nombres visibles no se usan para resolver por nombre en ERP.

## Estado implementado en E2

El paquete carga desde plugin/gastos mediante el cargador real. Declara el contrato
gastos.imputador/1; el campo plano imputador selecciona un proveedor nombrado.
Vacío omite imputación; una referencia configurada que falta o está fuera del
perfil falla cerrado. Imputador vive en el paquete, no en bot.plugins.
Los registros de lotes y salas ocurren en Plugin.activar, dentro del rollback.
La forma plana, nombres de datos y huellas existentes se conservan. El comando
anterior se reemplaza por atar-erp <login> empleado_gastos <id>. El marco plano
expone empresa=principal y destino=heredado hasta implementar selección en E3.
La consulta de categorías plana mantiene temporalmente la lógica anterior;
el catálogo de esta revisión no se declaraba implementado ni validado en E2.

## Revisión 3 — estado E3

La forma plana conserva empresa principal y destino heredado cuando no declara
destinos. Su catálogo ahora es obligatorio para preparar nuevas propuestas: no
hay búsqueda por nombre en ningún esquema. Un catálogo vacío se acepta como
configuración inicial pero la empresa no puede rendir hasta tener categorías.
Cada entrada debe tener ID para todos sus destinos o default_code; ID prevalece
en el destino que lo declara. No existe fallback de un ID ausente a buscar por
nombre. Una categoría no declarada pide configurar o crear el producto.

gasto_catalogo informa empresas accesibles por vínculo de empleado y destinos;
elegidos ambos, verifica las referencias y devuelve solo nombres visibles.
gasto_preparar y gasto_cargar reciben empresa y destino. La empresa se infiere
solo si hay una accesible; el destino solo si hay uno declarado. Un lote queda
ligado a su empresa al persistir la primera propuesta válida. Toda propuesta
nueva tiene revision propia y exige OK nuevo, incluso con datos idénticos.

Las propuestas nuevas tienen version=2 y seleccion={empresa,destino,erp,firma}.
La firma cubre la configuración efectiva de esa corrida, incluyendo referencias
de categorías y nombres de secretos, nunca sus valores. Cambios exclusivos de
otro destino no invalidan una propuesta. Se releen identidad, empleado, categoría,
diario, imputación, política, configuración y huella antes de escribir.

Persistencia bajo DATA_DIR/gastos:
- <lote>.json: propuesta heredada; no se reescribe al cargar.
- <lote>/<empresa>/<hash-ERP>.json: propuesta por ERP explícito.
- <lote>/<empresa>/<hash-ERP>.recibo.json: huella aprobada, estado parcial/cargado,
  IDs de efectos reconciliados y resultado, sin credenciales ni contenido de fotos.
- <lote>.indice.json: persona, empresa, destinos pendientes y retener_hasta.
- <lote>.lecturas.json: lectura de cada foto al cerrar el lote, con su SHA-256. De
  ahí salen los números fiscales de la factura, no de lo que escribe el agente.

Una corrida con recibo ya iniciado se retoma, no se reemplaza. Los marcadores
permiten reconciliar una escritura cuyo recibo no alcanzó a persistirse.
Preparar o aplicar otro destino no modifica sus recibos. Los alias se comparan
por identidad canónica URL/base: un mismo alias no puede nombrar dos ERPs y dos
alias no pueden nombrar uno. El alias y sus credenciales pueden compartirse entre
empresas del mismo ERP; ERPs distintos requieren ambos nombres de secretos propios.

retencion_dias es entero entre 30 y 3650, default 90. El índice fija el plazo
desde la creación del lote al persistir su primera propuesta. Se conserva hasta
completar todos los destinos declarados o vencer ese plazo; no se prolonga al
preparar otro destino. Los destinos retirados de configuración siguen pendientes
en el índice hasta el plazo; nuevos destinos también impiden purgar. La purga del
motor sigue su mínimo habitual de 30 días. Durante una operación activa no borra
las fotos. No se inicia una corrida después de vencer el plazo.

lote.cierre_inactividad_min (0.1.0-dev.8) va en la raíz, no en una empresa: el
consumidor de lotes es uno solo. Es null, el default, para no cerrar por
inactividad: el lote queda abierto hasta que la persona contesta «¿Es lo último?».
Si no, es un entero >= 1 de minutos sin material nuevo tras los que el lote se
cierra solo. Se rechazan 0, los negativos y los que no son enteros. El plugin lo
lee al activarse y lo registra en el consumidor; sin cierre registra infinito,
porque el motor no acepta null. Un cambio rige al reiniciar el bot. No entra en
la firma de la corrida.

El proveedor de política implementa evaluar/revalidar async; observaciones y
bloqueos son listas de hasta 20 textos no vacíos de hasta 1000 caracteres; estado
es JSON finito de hasta 2 KiB. Se muestra todo sin recortar. Si la tarjeta supera
el límite del motor se rechaza, nunca se aprueba una vista truncada. Un bloqueo,
excepción, cambio del resultado o referencia configurada inválida impide escribir.

Las propuestas anteriores sin seleccion solo se retoman en forma plana y ERP
heredado inequívoco, conservando sus bytes y su huella. Una propuesta heredada
impide cambiar ese lote a esquema explícito automáticamente: se retoma con su
configuración anterior. Los catálogos deben configurarse para revalidar productos.
Los flujos requieren chat privado/sala personal y turno de la persona.

## Revisión 4 — paquete E4

odoo/ incorpora hr_expense_receipt_bill y hr_expense_receipt_bill_latam, con su
README y sus 27 pruebas sin Odoo. Los archivos recibidos se conservan byte por
byte, excluyendo únicamente cachés de Python; no cambia su comportamiento.
El puente base es neutro respecto del país; LATAM es una extensión separada.
Su dependencia OCA hr_expense_invoice y las de localización se instalan en Odoo,
no se incluyen ni se descargan automáticamente desde el paquete del bot.

La integración usa únicamente FORMATOS.md: marcador exacto del gasto y un solo
marcador de lote en la hoja; el pago sale de los gastos. Los addons quedan
deshabilitados hasta habilitar base, compañía y usuarios según odoo/README.md.
El plugin continúa creando borradores y no invoca revisión ni contabilización.

scripts/empaquetar.py genera un ZIP determinista con hashes por archivo, sin
rutas locales, fechas de trabajo, credenciales, cachés ni metadatos de autor.
scripts/verificar_paquete.py comprueba inventario y contenidos. VERSION del
paquete pasa a 0.1.0-dev.4; APIs y ref del motor se mantienen como en E3.
Las verificaciones locales y la sonda ORM comunicada por la integración se
registran por separado; esta incorporación no declara repetir esa sonda.

## Revisión 5 — factura independiente y rendición opcional

Una factura y la evaluación de la conducta de quien gastó son dos objetivos
independientes. La aprobación, rechazo o ausencia de rendición no condiciona
registrar el comprobante, su analítica ni su revisión fiscal. Registrar no
significa contabilizar: los permisos, datos fiscales, imputación y evidencia
deben estar verificados antes de los pasos contables correspondientes.

Cada empresa declara rendicion=true o false para seleccionar el nuevo circuito
de facturas. false no consulta empleados ni modelos HR y no requiere instalar
hr_expense ni OCA. true habilita una acción separada de rendición sobre facturas
ya registradas y contabilizadas por contabilidad, enlazadas por invoice_id;
nunca crea otra factura ni otro asiento de coste. La revisión de la rendición
se realiza posteriormente en Odoo y no cancela la factura si se rechaza.

La ausencia de rendicion conserva exclusivamente la compatibilidad E4; no se
convierte una propuesta ni un recibo existente. El despliegue nuevo debe elegir
explícitamente true o false y configurar cuentas contables por categoría/destino.
cuentas es nombre visible del catálogo -> {ids: {destino: account.account ID}}.
El catálogo sigue apuntando a productos por ID/código; en el circuito directo
no se exige can_be_expensed, que depende de HR. No se resuelve por nombre.
Imputación analítica explícita requerida por el nuevo puente; no se inventa.

gasto_preparar/gasto_cargar sólo registran facturas con fotos y analítica en
borrador. Su OK L2 confirma exactitud y autoriza escritura nominal: no aprueba
conducta ni reembolso. La política de rendición no se ejecuta ni bloquea estas
acciones. gasto_rendicion_preparar/gasto_rendir tienen propuesta, huella, OK L2
y recibo separados; se evalúa allí la política, sin modificar el recibo fiscal.
Los bloques de política afectan únicamente esta segunda acción. Un fallo del
proveedor de política tampoco impide registrar la factura.

receipt_bill depende sólo de account y aplica guardas de origen, idempotencia,
revisión fiscal y evidencia; receipt_bill_latam añade los documentos LATAM.
receipt_bill_expense es el adaptador opcional HR/OCA: exige factura canónica
contabilizada, vínculo inmutable y unicidad por factura para impedir duplicar
coste/analítica. No automatiza aprobación, contabilización ni pagos.
Los addons recibidos en E4 siguen íntegros; no se habilitan sus creadores junto
al nuevo. La nueva versión requiere repetir instalación y sonda ORM, incluyendo
un entorno sin HR y rechazo de rendición con factura conservada.

## Revisión 6 — capacidades explícitas por destino

Base probada: motor v0.6.0, commit 1efc814a569f661c62a3eef0181a27170f96aaf1.
El motor no cambia. Un destino admite capacidades={factura, rendicion,
control_sin_contabilizar_confirmado}. factura es addon o estandar; rendicion es
vinculada, revision_hr o ninguna. Se validan en el plugin y no se envían como
parámetros de conexión al motor. No hay autodetección ni fallback entre rutas.

La empresa mantiene rendicion=true/false: false exige ninguna en sus capacidades
explícitas. estandar no admite vinculada. Ausencia de capacidades conserva la
ruta E5 addon/vinculada (o ninguna si rendicion=false), sólo por compatibilidad.
La factura elegida integra su firma fiscal; política, modo HR y confirmación
administrativa no la integran. Cambios HR invalidan exclusivamente su propio OK.

estandar usa únicamente account.move, account.move.line e ir.attachment. Valida
metadatos, tipos y permisos nominales antes de escribir, y crea borrador con
proveedor/ref/documentos fiscales vacíos, auto_post=no, una línea sin producto,
cantidad uno, cuenta contable del catálogo y analítica explícita. invoice_origin
lleva exactamente el marcador [Lnnnnnn/Fnn]. Se revalidan cabecera, creador,
cuenta, analítica, total, compañía, moneda, fecha, estado y adjuntos/checksums.
Un default incompatible detiene el proceso sobre su ID conocido, no crea otro.

Los tipos de cada contrato se comparan con lo que devuelve fields_get. Un campo que
cambia de tipo entre versiones de Odoo lleva en el contrato los tipos que valen
(0.1.0-dev.8): ir.attachment.res_id acepta many2one_reference, que es el de Odoo 18,
o integer. Una sola definición (estandar.ADJUNTO) sirve a este contrato y al control
de RRHH (facturas.CONTRATO_CONTROL). Todos los tipos fijos se prueban contra un
fields_get de Odoo 18 (tests/datos/fields_get_odoo18.json, solo esquema). Hasta la
dev.16 era la copia de una base en producción; desde la 0.1.0-dev.17 es inventado, con
los tipos de Odoo 18 que piden los contratos. Si el destino no cumple, el error dice que es del plugin («Plugin de gastos
(versión del bot): … Lo arregla quien mantiene el bot…»). Dice además qué campo
falta o tiene otro tipo, y que cambiar de destino no lo resuelve.

La intención durable se persiste antes de cada create de factura o adjunto,
incluyendo huella y destino/compañía/lote/foto. ID recibido se guarda antes de
releer. Un timeout/cancelación/error deja resultado incierto: se busca coincidencia
exacta, se coteja todo y se recupera; cero o varias coincidencias requieren
conciliación, nunca un create ciego. Un marcador editado no reemplaza el ID conocido.
Los archivos se escriben atómicamente con fsync de archivo y directorios POSIX.
Candado de archivo por lote coordina procesos sobre el almacenamiento compartido,
protege también el índice entre destinos y la purga, y se libera al cancelar.
Se requiere un único escritor del origen con ese almacenamiento compartido.

La ruta estándar NO tiene restricción UNIQUE ni huella inmutable servidor ni
guarda de revisión fiscal del addon. No se promete exclusión frente a ingreso
manual u otro escritor ajeno al candado. El plugin nunca contabiliza ni paga;
la revisión/contabilización del destino son externas al plugin.

revision_hr requiere control_sin_contabilizar_confirmado=true, confirmado por el
responsable administrativo. Su default false bloquea únicamente la fase HR.
La propuesta, tarjeta y descripción del gasto cuando está disponible muestran:
«Hoja de control: no se aprueba ni se contabiliza. La factura ya llevó el coste.»
El aviso se funda en verificar la factura ya contabilizada, sin cambiarla.
Esta hoja no es un segundo circuito contable. La restricción de no aprobar ni
contabilizarla es un procedimiento confirmado, no una guarda servidor instalada.

Esta fase usa sólo campos estándar hr.expense/hr.expense.sheet y adjuntos,
con nombres persistidos E4, empleado y categoría de la compañía, fotos y estado
borrador. No usa invoice_id ni campos de addons. Conserva correlación local de
factura/gasto, propuesta/huella/OK/recibo propios e intenciones durables; no altera
factura, coste ni analítica por rechazo/política. Si faltan fotos originales o
metadatos/permisos HR, se detiene la rendición sin afectar el registro fiscal.
No aprueba, envía, contabiliza, reembolsa ni cancela hojas. Sin OCA, un operador
que contabilice la hoja nativa podría duplicar coste; por eso la confirmación y
el aviso son obligatorios. La ruta vinculada mantiene el adaptador/OCA de E5.

Las sondas reales de ambos destinos y la confirmación administrativa corresponden
a integración. Las pruebas locales no acreditan políticas del proveedor ni ORM.
El árbol final plugin/gastos se entrega con inventario y hashes para fijarlo;
no se modifica después de la entrega sin aviso.

## 9. Factura estándar con impuestos (0.1.0-dev.7)

Opcional por empresa con rendicion declarada: impuestos {iva: {"<alícuota>": {ids}},
no_gravado, exento, sin_credito: {ids}} y documentos {"<código impreso>": {ids,
iva: discriminado|incluido}}, con un ID por destino. Van juntos; un documento con
IVA incluido exige sin_credito. Solo se usa en la ruta estandar de un destino que
expone l10n_latam_document_type_id, l10n_latam_document_number y amount_tax.

El lector devuelve líneas y desglose fiscal: CUIT/RUT, código, letra y número de
documento, CAE, neto e IVA por alícuota, no gravado, exento, percepciones y otros
tributos. Es dato no confiable: textos cortos y listas acotadas. El agente ve las
líneas para elegir la categoría; una categoría e imputación por comprobante.

Con impuestos solo si cuadra al centavo: total leído igual al confirmado, tipo y
alícuotas configurados, neto por alícuota igual al IVA impreso (redondeo medio
hacia arriba), y netos + IVA + no gravado + exento + percepciones + otros = total.
Discriminado: una línea por alícuota con su IVA, otra para no gravado y otra para
exento con sus impuestos. Incluido: una línea con el total menos percepciones y
tributos, con sin_credito. Cada percepción va en su línea «<descripción>: pasar a
impuesto» y cada otro tributo en «<descripción>: revisar», sin impuesto. Todas
las líneas llevan cuenta e imputación del comprobante. Proveedor por CUIT/RUT
(empresa, no contacto, de la compañía o compartido); nunca se crea. Si el CUIT/RUT
se repite (0.1.0-dev.8), va el que tiene más facturas de proveedor publicadas en
la compañía (in_invoice posted por commercial_partner_id; a igual cantidad, el de
ID menor), y la propuesta, la tarjeta del OK y la nota de la factura lo dicen. Al
OK, el elegido sigue valiendo mientras siga entre los del CUIT/RUT. Documento y
número (PPPPP-NNNNNNNN cuando son punto de venta y número; si no, el texto leído).

0.1.0-dev.9. documentos."<código>" también puede ser {cargar_como: "<código>"}: el
comprobante se carga con el tipo, ids e iva de ese código de la misma empresa, que
no puede ser otro cargar_como (ConfigError). El plan lleva documento (el de carga,
con el que se valida el tipo y se busca el duplicado) y documento_leido; propuesta,
tarjeta y narration dicen los dos. Ninguna línea va sin IVA: cada otro tributo va
con no_gravado si el documento discrimina IVA (sin no_gravado configurado, sin
impuestos) y con sin_credito si lo incluye. impuestos.percepciones: {"<tipo>":
{ids}} o {"<tipo>": {"<jurisdicción>": {ids}}}, tipo en minúsculas y jurisdicción
en mayúsculas (ISO 3166-2:AR para iibb); sus IDs no pueden ser de IVA. El lector da
tipo (iva, iibb, ganancias u otra) y jurisdicción de cada percepción. Con impuesto
configurado, va en todas las líneas que no son de percepción; el impuesto es de
compra, activo, de la compañía, sin precio incluido y de monto fijo mayor que cero.
Dos percepciones con el mismo impuesto suman su importe. Después del create, la
carga escribe el importe leído en la línea de impuesto de cada percepción (write
de account.move con line_ids [(1, id, {amount_currency})], la única escritura que
admite la corrida, en borrador, con evidencia local «ajustadas»; el preflight
exige write sobre account.move solo si hay percepciones). Sin impuesto, la línea
aparte de antes. La verificación compara amount_tax con IVA más percepciones y
cada línea de impuesto (tax_line_id, amount_currency) con lo leído; una propuesta
de antes de la dev.9 se carga como entonces.

0.1.0-dev.10. distribucion: la clave es un entero > 0, una tupla o lista de 2 a 5
enteros > 0 distintos o su texto "a,b[,c…]" (dígitos sin ceros a la izquierda,
sin espacios). Se normaliza a "a,b" en el orden dado. Un ID solo sigue yendo como
entero. Si dos claves normalizan igual, es error. Cada comparación con lo leído del
ERP compara la forma normalizada: la combinación como conjunto y los porcentajes
como decimales. Pasa por la carga estándar y la del addon, por el gasto y su hoja
y por la rendición. Todas las líneas de la factura llevan la misma distribución.

El lector suma anotaciones (transcripción literal de lo agregado a mano o pegado
sobre el comprobante; tope 300) y fiscal.receptor_id_fiscal (dígitos; vacío si no
figura). Un salto de línea leído vale un espacio. Por empresa, opcionales:

- id_fiscal: dígitos, de 5 a 20.
- emisor_id_fiscal_patron: regex de hasta 200 caracteres, con re.fullmatch sobre
  los dígitos del emisor.
- destino_por_defecto: uno de sus destinos.

Las tres no entran en la firma. Al cerrar el lote, cada foto del material lleva
empresa_sugerida y empresa_motivo («receptor», «emisor» o vacío), calculados entre
las empresas accesibles. Si la configuración no es válida, no sugiere y el cierre
no falla. seleccionar sin destino toma destino_por_defecto si es accesible; si no,
pide elegir, como antes.

Barrera, al preparar y otra vez al cargar: si la empresa tiene id_fiscal y una foto
de un gasto trae un receptor distinto, es GastoError. Un lote sigue atado a una
empresa: las fotos de otra se excluyen y se mandan en otro lote.

pago_detalle es opcional por comprobante: una línea imprimible de hasta 80
caracteres, con los espacios normalizados. Va en la línea del plan (y por eso en
la huella) solo si viene, en la propuesta, en la tarjeta, en narration («Pago: …»,
también sin plan fiscal si el destino tiene narration) y en la description del
gasto (hoja heredada, y rendición si el campo se puede escribir). pago sigue siendo
obligatorio. No llega al imputador.

Si algo no cuadra, la factura es la de antes: una línea con el total, sin
impuestos, proveedor ni documento, y el desglose leído en narration. No hay un
tercer estado. Un impuesto o tipo configurado que en Odoo no es de compra, activo,
de la compañía, sin precio incluido y con la alícuota o el código configurados es
error de configuración, no cae a sin impuestos.

Antes de proponer y antes de crear se busca en la compañía una factura de
proveedor, no cancelada, con el mismo tipo y número del mismo emisor, incluidos
los borradores: Odoo recién frena el repetido al confirmar. Si existe no se crea.
Se verifican cabecera, proveedor, documento, número, IVA total, total y cada línea
en orden: cuenta, analítica, precio e impuestos. En la rendición puede haber menos
líneas (percepciones ya pasadas a impuesto); las que quedan conservan cuenta y
analítica. El bot nunca confirma la factura.

La misma foto (SHA-256) en la propuesta de otro lote de la persona, mismo destino:
si ese lote se cargó o empezó a cargarse, no se vuelve a cargar; si solo tenía
propuesta, esa queda reemplazado_por el lote nuevo, su huella cambia y su carga se
niega.

0.1.0-dev.11. documentos."<código>" con ids e iva admite sin_codigo: {letra, tipo}, letra de 1 o 2 mayúsculas y tipo una
expresión regular válida de hasta 200 caracteres (si no, ConfigError). Sin documento_codigo leído, armar usa el único
código cuyo sin_codigo tiene la letra leída y cuyo tipo encuentra el tipo leído en minúsculas y sin acentos; con ninguno o
con dos, sin impuestos («no leí el tipo de comprobante»). El plan con impuestos lleva entonces documento_por_letra: true, y
la nota de la factura lo dice. Un lote con extra.descartado (op lote-descartar o /nueva del motor 0.6.11) no se prepara ni
se carga (GastoError). Con el motor 0.6.11, gasto_preparar en el turno de cierre del lote ve el lote cerrado.

0.1.0-dev.12. fiscal.TOLERANCIA = 1.00: armar acepta el IVA de cada alícuota si |neto × alícuota − IVA impreso| <= 1 y la
suma de las partes si |total − suma| <= 1; la diferencia de la suma va al importe de la línea mayor, y el plan lleva
redondeo (texto para la nota). importe() redondea al centavo hasta cuatro decimales; con más, None. La carga estándar
escribe en su línea de impuesto el IVA impreso si difiere en hasta TOLERANCIA del que calculó Odoo; más lejos no se
escribe y la verificación frena. Cada gasto de gasto_preparar admite receptor_es_la_empresa (bool) y correccion
({emisor_id_fiscal, documento_numero}, textos de hasta 40; el emisor, de 5 a 20 dígitos; el número, con número
canónico). El receptor leído que difiere en un dígito del id_fiscal no es ajeno; uno ajeno confirmado tampoco. La línea
del plan lleva receptor_confirmado, receptor_aviso y correccion si vinieron, y entran en la huella. account.move lleva
ref = la imputación (hasta 80, vacía sin imputación) y date = fecha del comprobante si el destino expone date; la
verificación compara ref. gasto_cargar devuelve texto (una línea por factura o informe, con link), no JSON; la función
cargar() sigue devolviendo el resultado, con «texto». gasto_preparar de un lote con recibo cargado: GastoError «ya está
cargado en Odoo». estado.cargados(lotes) lista los lotes con algún recibo cargado.

0.1.0-dev.13. La carga estándar crea cada línea con product_id = el producto de la categoría del gasto (el que resolvió
la propuesta), en el mismo create que price_unit, tax_ids, account_id y analytic_distribution. La verificación exige ese
producto o ninguno (factura de antes de la dev.13).

0.1.0-dev.14. `padron_proveedores: AR|UY` declara que la empresa no carga facturas sin un proveedor validado
en el padrón: el circuito fiscal rechaza el proveedor ausente y un contacto con el prefijo de alta pendiente.
`seguimiento: <proveedor>` resuelve `gastos.seguimiento/1`, con `async seguimiento(ctx,marco,plan,resultado)`;
se ejecuta tras guardar el recibo fiscal y también al recuperar con `gasto_estado`. No concede escrituras ni
aprobaciones al proveedor. Su fallo conserva los efectos y devuelve seguimiento pendiente, sin repetir facturas.

0.1.0-dev.15. El alta del proveedor es de un toolbelt de la casa, no del plugin, y `gasto_proveedor_alta` se retira.
`alta_proveedor: {"repo": ..., "script": ...}`, por empresa y junto con `padron_proveedores`, declara ese toolbelt. Sin
declararlo, la propuesta frena y el proveedor se da de alta en el ERP. El contrato del toolbelt está en `proveedores.py`.
El plugin lo corre con `broker.ejecutar_toolbelt`, que usa siempre el ERP y la credencial globales del bot: el alta solo
se ofrece en el destino que es ese ERP (mismos nombres de secreto y misma base); en otro, la propuesta frena.

Si falta el proveedor, la propuesta ensaya el alta, sin escribir, y la deja pedida en `fiscal.alta_proveedor`. La tarjeta
de la carga la muestra: un solo OK aprueba el alta y las facturas. La razón social todavía no se conoce, porque sale del
padrón. Con el OK, las altas corren antes de abrir el recibo y antes de la primera factura. Si una falla, o si un alta
nueva vuelve con un aviso (lo leído no se parece al padrón, falta un dato fiscal), no se carga ninguna factura y se puede
preparar de nuevo: el proveedor ya existe y la propuesta muestra su razón social. Lo que resuelve el alta no cambia el
archivo aprobado: el proveedor vive en el plan en memoria, y `estandar._payload` firma el comprobante sin él.

0.1.0-dev.18. `gasto_anular {lote_id, empresa, destino}` deshace la carga completa de un lote. Lee el recibo cargado y
borra solo sus efectos (informes, adjuntos, gastos o facturas), en ese orden, si cada uno sigue en borrador y fue creado y
modificado por última vez con la misma identidad; los adjuntos tienen que colgar de esos registros. Si algo cambió, no
borra nada. No anula una carga con rendición, con `seguimiento` configurado ni a medias. El recibo queda como
`<erp>.anulado.<hora>.json`; el recibo, las intenciones y la propuesta se retiran, y el lote se puede preparar de nuevo.
Es la única vía por la que el plugin llama `unlink`, y solo sobre esos cuatro modelos mientras anula. Es una tool de
escritura con su tarjeta.

En un motor con `Tool.deshacer` (0.6.31), `gasto_cargar` declara `gasto_anular` como su inversa, con `idempotente`: la
carga retoma por identificadores verificables. Si la instancia lista `gasto_cargar` en `directo.json`, la carga va sin
tarjeta y la persona recibe el texto público de siempre; la anulación de una carga reciente también. Una carga con alta
de proveedor, o en un destino con `seguimiento`, sigue con tarjeta (`_previo_directo`). `gasto_rendir` no declara nada: es
un reintegro. En un motor anterior el plugin carga igual, sin la declaración, y `gasto_anular` pide su tarjeta.

0.1.0-dev.19. `ante_error: frenar|borrador`, por empresa; sin la clave, `frenar`, que es todo lo anterior. `borrador` pide
`rendicion` declarada y dos claves con un ID por destino: `proveedor_a_regularizar` (res.partner) y `responsable_revision`
(res.users); `emisores_observados` es opcional. Las tres van solo con `borrador` (ConfigError) y entran en la firma;
`ante_error: frenar` declarado no la cambia: es lo mismo que omitirlo. Rige en
un destino con factura `estandar` (`configuracion.ante_error_borrador`); en otro, la corrida es la de `frenar`.

Al preparar, un error de datos del comprobante no frena: la línea del plan lleva `fiscal.revision` (motivos en castellano
llano) y entra en la huella. Sin CUIT/RUT leído, sin alta en ese destino, un ensayo que falla o un número que ya está en Odoo
y no sirve como proveedor, o, sin `padron_proveedores`, un CUIT/RUT que no está en Odoo: el proveedor a regularizar
(`a_regularizar`). Con `padron_proveedores: AR`, un número que no queda como punto de venta y número va sin impuestos y
marcado: Odoo lo rechazaría al crear. La búsqueda del proveedor deja afuera la provisoria también sin padrón. Con una provisoria (prefijo PENDIENTE) del CUIT/RUT:
el alta, si el destino la ofrece, que la retoma con el OK; si no, la provisoria (`pendiente`). Una factura sin impuestos
queda marcada con su motivo, salvo que el destino no lleve documentos fiscales. Siguen frenando el receptor ajeno, el
comprobante ya cargado, la imputación y la configuración. Al OK se revalida que el proveedor a regularizar y la provisoria
sigan siendo los de la propuesta.

Con el OK, `proveedores.resolver_borrador` reemplaza a `resolver`: corre el alta con `--conservar-pendiente` una sola vez por
lote y CUIT/RUT. Lo resuelto queda en `<erp>.altas.json`, antes de correr (`en_curso`) y después (`validado`, `pendiente`
o `generico`, con el id y el motivo); un reintento lo reusa si el contacto sigue activo, de la compañía y con ese CUIT/RUT
(la provisoria, con su prefijo), y si no, busca por número sin repetir el alta; un `en_curso` no se repite. Antes de cada
alta se revalida la corrida. `disponible` compara además la URL del destino con la del ERP global. Alta válida: el proveedor; con un
aviso del padrón, además marcada, también si el alta retomó un contacto que ya estaba. Rechazo con `pendiente_id`: la provisoria, si su CUIT/RUT coincide. Timeout, relectura
distinta (rc 3), el toolbelt que no corre u otra salida: se busca por número la razón social válida o la provisoria, y si no
hay, el proveedor a regularizar; nunca un segundo contacto. Un texto del toolbelt que parece técnico (rutas, excepciones) no
llega al motivo: va al registro. El motivo va a `fiscal.revision_carga`, en memoria: como el
proveedor que resolvió el alta, no forma parte de lo firmado (`fiscal.sin_alta`). Con `emisores_observados`, el proveedor
de `gastos.emisores/1` (`async consultar(ctx, marco, id_fiscal) -> {"observado": bool, "texto": str}`) marca el comprobante
de un emisor observado, y la nota de cada marcado dice qué dio la consulta. Su falla no frena.

`estandar.cargar` carga cada comprobante por su cuenta. Un error de ese comprobante antes de escribirlo lo deja en
`no_cargados` con su motivo y la carga sigue. Si ya tenía intención en la evidencia local (puede haber algo en Odoo), va a
`por_conciliar`: la carga sigue, pero la corrida queda `parcial` y Administración lo concilia antes de repetirla. Sin
ninguno de los dos, la corrida se completa. Repetir el OK de una corrida completa devuelve el resultado registrado, sin volver
a verificar facturas que Administración pudo confirmar. `GastoFrena` (cambió la configuración o la propuesta, una escritura no permitida),
`GastoTecnico` (Odoo) y `EstadoError` cortan (una configuración que ya no selecciona la corrida es `GastoFrena`): lo cargado queda, el resto va a `no_cargados`, el resultado es `parcial`, el
recibo no se completa y un reintento retoma por identificadores. La factura marcada lleva el motivo al principio de la nota
interna (`narration`) y una actividad (`mail.activity`, «Revisar comprobante cargado por el bot») para el responsable, con el
motivo; una por factura y responsable: la intención queda en la evidencia local antes de crearla y se busca antes. La marca
con que se crea la factura queda en su intención y un reintento la reusa. Odoo avisa al responsable de su actividad, como a
cualquier otra, y lo suma como seguidor de la factura. Es la única escritura nueva: `create` de
`mail.activity`, solo con `borrador`; el preflight pide `create` sobre `mail.activity` y `write` sobre `account.move`. Si la
actividad falla, la factura queda con su nota y el resultado lo dice (`sin_actividad`). Nada se confirma ni se envía.

El resultado suma `revision` ({foto: {factura, motivos, actividad}}), `no_cargados` y `sin_actividad`. El texto para la persona
es «Cargué N en borrador; M quedaron marcados para que los revise Administración:», una línea por factura con su link (la
marcada, con su motivo) y una por comprobante sin cargar. El aviso a la sala de Administración, cuando exista, toma
`revision`; si las líneas no entran, van primero las marcadas y las que no se cargaron. El proveedor a regularizar lleva
facturas de emisores distintos: para `ya_cargado`, una factura suya con el mismo tipo y número es el mismo comprobante si su
nota dice el mismo CUIT/RUT del emisor, o si no se puede saber. `gasto_anular` sigue igual: la actividad se va con la factura. Una rendición de un lote con un comprobante sin
cargar no se prepara desde el bot, y el seguimiento recibe solo los comprobantes con factura.

0.1.0-dev.20. `presentacion: <proveedor>`, por empresa y opcional, nombra el proveedor de `gastos.presentacion/1`:
`async presentar(ctx, marco, datos) -> None | {"para": [mail], "cc": [mail], "asunto": str, "encabezado": str}`. Va solo con
el circuito de facturas (`rendicion` declarada) y no entra en la firma. Al terminar una carga (`cargado` o `parcial`, también
al repetir el OK) el plugin arma `datos` solo desde el resultado y la propuesta: empresa, destino, compañía, lote, estado,
persona ({login, nombre}), facturas ({foto, comercio, moneda, importe, link, marcada, motivos, avisos}), no_cargadas y
sin_verificar ({foto, comercio, moneda, importe, motivo}), totales por moneda y `texto`, el detalle del plugin. Cada dato va
en una línea y un motivo con texto técnico se reemplaza por uno genérico. `avisos` dice una factura sin IVA desglosado también
sin `ante_error: borrador`; `sin_verificar` son las de `por_conciliar`, que pueden haber quedado a medias en Odoo.

None es «no corresponde». `para` lleva de 1 a 20 direcciones; `cc` (sin repetir `para`), `asunto` (hasta 200, una línea) y
`encabezado` (hasta 600) son opcionales. El cuerpo es siempre el `texto` del plugin, con el encabezado adelante: la casa no
puede dejar afuera una factura, un motivo ni los totales. Si el detalle no entra en 4000 caracteres (el tope de
`mail_preparar`), las facturas sin nada que revisar se resumen en una línea; lo marcado, lo que no entró y los totales van
siempre. El plugin no conoce direcciones ni jerarquías. Sin la clave, el resultado es el de la 0.1.0-dev.19.

La presentación (`{"estado": "lista", para, cc, asunto, cuerpo}`, `no_corresponde` o `fallida` con su motivo) va en el
resultado y queda en `<erp>.presentacion.json`, junto al recibo, con la huella de sus datos: la misma carga da la misma
presentación y no se le vuelve a pedir a la casa (una fallida sí). Al proveedor se lo espera hasta 30 s; una falla, una espera
vencida o una respuesta inválida no tocan la carga: la persona ve «No pude armar el mail que presenta el lote». El plugin no
manda nada. El texto para la persona ofrece prepararlo; el modelo recibe el mail exacto para la tool de correo del motor,
`mail_preparar`, cuya tarjeta muestra el texto completo y lo despacha solo con el OK de la persona. El plugin no ve los envíos
del motor: anota la primera vez que ofreció el mail y, si se lo vuelven a pedir, el modelo pregunta si ya salió antes de
prepararlo otra vez, porque otro OK lo manda de nuevo. `gasto_presentacion {lote_id, empresa, destino}` (solo lectura, con
el candado del lote) lo devuelve después, sobre una carga completa. `gasto_anular` la borra con el recibo.

0.1.0-dev.21. Con el motor 0.6.33 (`bot.terminal`), el comando de terminal `gastos cargar` corre el mismo `preparar` →
OK → `gasto_cargar` fuera del chat: `python -m bot.terminal --entorno E --datos D --persona LOGIN --nombre N gastos cargar
--empresa E [--destino D] --carpeta FOTOS --lecturas L.json --propuesta P.json [--salida S] [--lote-nuevo]`. Solo en el
circuito de facturas y en un destino de factura `estandar`. `--nombre` es obligatorio: va en la propuesta, como en el chat.

Las fotos de `--carpeta` (jpg, jpeg, png o webp; un PDF frena: no se adjunta como foto) se numeran por orden de nombre. Las
lecturas son `{"<archivo>": lectura}` (esquema `fiscal.ESQUEMA`; null es «no se pudo leer»; una que no es un objeto ni
null, o la que falta de una foto que va en un comprobante, frena nombrando la foto) y la propuesta, `{"archivos",
"comprobantes", "excluir_fotos"}`: `archivos` es `[{"nombre", "sha256"}]` de la carpeta en orden, para que cada número de foto
sea los bytes que el agente leyó; las copias del lote se cotejan contra esa lista antes de guardar las lecturas. Antes de preparar se normalizan todas las fotos con
`vision_service`: si una no se puede adjuntar, o el servicio no está en esa máquina, no se escribe nada. Misma configuración,
custodia, firma, recibos y presentación que el chat; con las mismas lecturas la propuesta es la misma salvo el número de lote,
su `revision` (por eso la huella difiere) y lo que dependa del alta. El usuario del ERP sale de Odoo con las credenciales de la
persona (`t.vincular_erp`). El OK es el de la terminal: teclear la huella en `/dev/tty`.

El lote es de terminal (L900000 a L999999). Si su número ya tiene facturas en la compañía (`invoice_origin` con `[<lote>/`) y
el lote no se usó en ninguna empresa ni destino, se descarta y se toma otro; si ya se usó, frena y pide `--lote-nuevo`, que
descarta el lote local de ese material y empieza otro, salvo que el lote tenga una carga empezada o hecha en algún destino.
En un lote de terminal (`extra.terminal`), una factura con su marcador cuyo ID esa corrida no tiene en su evidencia no se
adopta, tampoco tras una respuesta perdida: pide conciliación. Repetir el OK de una carga completa desde la terminal devuelve
lo registrado, como con `ante_error: borrador`. Repetir con el mismo material retoma la misma corrida.
No hay alta de proveedor (`proveedores.disponible(c, ctx)` es None con un contexto de terminal): con `ante_error: borrador`
la factura va con el proveedor a regularizar, marcada; sin eso, frena como en un destino sin alta. La presentación, si la
empresa la declara, queda en `<salida>/<lote>.eml` sin enviar (sin remitente y con `X-Unsent: 1`), con las credenciales de
la terminal tapadas (si un destinatario coincide con una, no se escribe), completo antes de tomar su nombre (también en un
destino sin enlaces duros) y sin pisar uno que ya está. Una factura que quedó creada cuando la carga se cortó se dice así:
se completa al repetir.
Sale con 0 si la carga quedó completa y sin comprobantes afuera, 1 si no se cargó, quedó a medias o dejó alguno afuera, y 2
por uso. Los rechazos se muestran como en el chat, sin detalle técnico. En un motor anterior el plugin carga igual, sin el
comando.

También en la dev.21, en el chat: la tarjeta del OK dice el aviso del receptor de cada comprobante (`receptor_es_la_empresa` o
un dígito mal leído), un importe leído con más dígitos de los que entran al centavo (`1e30`) se toma como ilegible, una foto
que `vision_service` no puede normalizar al adjuntarla deja la carga a medias (se retoma) en vez de un error crudo, y si el
detalle del mail de presentación no entra aunque todas sus facturas pidan algo, se corta el listado, nunca lo que no entró
ni los totales.

0.1.0-dev.22. Un OK por acto: la tarjeta de `gasto_cargar` muestra el resumen exacto (comprobantes, desglose fiscal, aviso
del receptor y fotos excluidas) y es el único OK. La descripción de `gasto_preparar`, la nota del turno del lote y la de la
sala ya no piden mostrar la propuesta antes de cargar: si `gasto_preparar` no deja faltantes, el agente llama `gasto_cargar`
directamente. Preguntar lo que falta o es ilegible, y elegir entre candidatas, sigue igual. La prueba usa
`broker.ok_en_prosa` del motor 0.6.34; con un motor anterior se omite.
