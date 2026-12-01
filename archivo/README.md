# archivo

El archivo de correo de una organización: cada mail guardado una sola vez, en un servidor de archivos o una carpeta
local, con índices para buscarlo y la forma de devolverlo a un cliente de correo. Lo leen las personas que pueden
leerlo según el organigrama, y nadie más.

| Qué | Verbo | Qué hace |
|---|---|---|
| Guardar | `ingerir` | Un lote (de un PST o de la captura viva) al store: dedupe, clasificación, antivirus, conciliación |
| Guardar lo que llega | `captura`, `ingesta-viva` | Baja la casilla de archivo y la ingiere, de forma desatendida |
| Indexar | `vistas` | Índices por área y año, y la vista de cada persona; los publica sin pisar |
| Buscar | `consultar` | `buscar`, `leer`, `cobertura`, con la identidad de quien pregunta |
| Restaurar | `reconstruir` | El árbol de `.eml` de un lote o de una persona, y la restauración a Outlook o a Thunderbird, con la comparación de huellas y la aprobación |
| Permisos | `acl`, `acl-smb`, `grupos`, `verificar` | Los grupos de lectura y las ACL del store, y la prueba de acceso |
| Lotes | `pst-copiar`, `foto-remota`, `parsear` | Traer el PST de una PC y pasarlo a un lote |
| Mantener | `baja`, `reemplazar`, `aviso` | Sacar mails del store, reemplazar un `.eml` por uno mejor, avisar si la ingesta se atrasó |

Todo corre como `python -m archivo <verbo>`. Lo que escribe es ensayo por defecto; `--aplicar` escribe y relee.

- Verbos, configuración, puntos de extensión, formatos en disco: `CONTRATO.md`.
- Reglas para tocar el código: `AGENTS.md`.

## Una instalación

Cada instalación elige un proveedor por punto (`CONTRATO.md` §2.3) y registra su configuración: por código
(`archivo.config.registrar(dic)`) o con `ARCHIVO_CONFIG` apuntando a un `.toml` o un `.json` fuera del componente.

| Punto | Proveedores incluidos |
|---|---|
| `directorio` | `ad` (Active Directory, con grupos), `archivo_fijo` (solo el padrón) |
| `permisos` | `ad` (ACL de SMB), `ninguno` |
| `almacen` | `smb` (UNC o montaje CIFS), `local` (una carpeta) |
| `captura` | `mailcow`, `ninguno` |
| `fuente` | `pst`, `outlook`, `ad` |
| `destino` | `eml` (solo el árbol), `outlook` (PST e IMAP local), `thunderbird` (con `mail importar`) |
| `comparacion` | `outlook`, `thunderbird` |
| `aviso` | `correo`, `ninguno` |

La más chica está en `ejemplo/`: sin directorio que administrar, sin permisos, el store en una carpeta local y la
restauración a un árbol de `.eml`.

## Cómo se comprueba

Desde esta carpeta, con Python 3.11 o más nuevo (la configuración del ejemplo es TOML) y un clamd escuchando en
`127.0.0.1:3310`: `ingerir --aplicar` no escribe nada sin antivirus. Todo es inventado y queda en un temporal.

```sh
EJ="$(mktemp -d)/ejemplo"
python ejemplo/preparar.py "$EJ"
export ARCHIVO_CONFIG="$EJ/config.toml"
python -m archivo ingerir --tar "$EJ/lotes/L1.tar" --padron "$EJ/padron_correo.json" --casilla ana@ejemplo.test \
  --lote L1 --clasificacion "$EJ/clasificacion.json" --trabajo "$EJ/trabajo" --store "$EJ/store" --aplicar
python -m archivo vistas --filas "$EJ/trabajo/indice_filas.jsonl" --buckets "$EJ/trabajo/buckets.json" \
  --padron "$EJ/padron_correo.json" --salida "$EJ/vistas" --publicar "$EJ/store"
python -m archivo consultar --raiz "$EJ/store" buscar presupuesto
python -m archivo reconstruir arbol --registro "$EJ/store/_log/registro.sqlite" --store "$EJ/store" \
  --destino "$EJ/arbol" --lote L1 --censo "$EJ/censo_outlook.json" --conciliacion "$EJ/trabajo/conciliacion.json" \
  --clasificacion "$EJ/clasificacion.json"
```

Qué tiene que dar:

1. `ingerir`: `OK (aplicado)`, 6 mails en el lote y 5 guardados. El de «Correo no deseado» queda afuera por la
   clasificación, con su motivo en la conciliación; ninguno sin explicar.
2. `vistas`: las dos áreas del índice (`colectivo`, `reservado`) y las vistas de BEA y DAN, publicadas en el store.
3. `consultar`: `"estado": "ok"` y 2 mails (el pedido y su respuesta), con la cobertura del lote L1.
4. `reconstruir arbol`: 5 `.eml` en 4 carpetas y `Cuadre: VERDE` (lote − descartes = obtenido).

`tests/test_ejemplo.py` corre estos mismos comandos, leídos de este README, con un clamd de juguete. Las pruebas
completas: `bash scripts/test.sh` (también en Linux).

## Restaurar a un cliente de correo

Después de `reconstruir arbol`, el árbol va al cliente con el verbo del destino configurado, siempre ensayo primero:

- **Thunderbird:** `reconstruir thunderbird --arbol <árbol> [--cuenta <casilla>] [--raiz <carpeta>]`, después con
  `--aplicar`. Usa `mail importar` (componente `mail`, con su complemento instalado en el Thunderbird de quien lo
  corre) y deja `thunderbird.json` en el árbol.
- **Outlook:** `reconstruir pst` (un PST nuevo) o `reconstruir imap` (un perfil aparte con un IMAP local efímero).

Y se comprueba: `reconstruir comparar --arbol <árbol> --pst <registro>` toma las huellas del cliente y las compara con
`esperado.json`; `excepciones` anota lo que se acepta y `aprobar` deja la aprobación firmada con iniciales.

## Una instalación que ya usa la herramienta vieja

El componente es la herramienta de archivo de correo de una instalación, portada: mismos comandos, salidas, formatos
en disco y nombres (`CONTRATO.md` §8). La instalación deja sus archivos viejos como fachadas y pasa lo propio a su
configuración. `python -m archivo.comparar` corre los mismos escenarios contra las dos versiones, cada uno en un
proceso aparte, y tienen que dar iguales.
