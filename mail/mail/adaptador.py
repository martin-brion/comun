"""La interfaz que cumple cada adaptador (CONTRATO §2 y §3).

Cada método recibe y devuelve lo mismo en todos los clientes: diccionarios con las claves de §3 y textos de estado
para los comandos que dejan un borrador. Lo que un cliente no puede hacer levanta `NoSoportado`, que la línea de
comandos convierte en el código de salida 3. Nunca se devuelve un resultado vacío en lugar de un error.

Los nombres de los parámetros son los de la herramienta de Outlook en uso: `carpeta`, `n`, `cuenta`, `todas`,
`entry_id` (el id opaco del adaptador), `attachments`, `responder_a_todos`, `desde_casilla`. Las opciones propias de
la casa llegan en `**opciones` y van a las políticas (§5).
"""
import os
import re


class NoSoportado(Exception):
    """El cliente no puede hacer esto. El mensaje dice qué falta y por qué."""


class ClienteAusente(RuntimeError):
    """El cliente de correo no está abierto o no se lo alcanza. La línea de comandos sale con código 4."""


CAPACIDADES = ("lectura", "cambios", "borradores", "actualizar", "gal", "editar_en_el_lugar", "envio", "tablas",
               "guardar_mail", "importar")

SIN_IMPORTAR = "no: el archivo restaura a Outlook por su propio camino"

_SANEO = re.compile(r"%([0-9A-Fa-f]{2})")


def nombre_de_carpeta(saneado):
    """El nombre exacto de una carpeta a partir del nombre de su directorio en el árbol del archivo de correo.

    El saneo de nombres es reversible: `%XX` reemplaza a `< > : " / | ? *` y a la barra invertida, a los controles, a `%`, a los espacios y puntos
    del borde y a la primera letra de un nombre reservado de Windows. Todo eso es ASCII: un `%XX` de 0x80 o más no lo
    escribió el saneo y queda como está."""
    return _SANEO.sub(lambda m: chr(int(m.group(1), 16)) if int(m.group(1), 16) < 0x80 else m.group(0), saneado)


def leer_arbol_eml(origen):
    """El árbol de `.eml` de `origen` (`<niveles saneados>/<clave>.eml`), sin leer ningún mensaje.

    `{"carpetas": [{"niveles": [nombre exacto, ...], "archivos": [ruta, ...]}], "sueltos": [ruta, ...],
    "ignorados": n}`. Las carpetas van con el padre antes que sus hijas y sin tope de profundidad; también las que no
    tienen mensajes (una carpeta vacía del árbol es una carpeta). `sueltos` son los `.eml` que cuelgan directo de
    `origen`, sin carpeta; `ignorados`, los demás archivos (el manifiesto, los censos…); `errores`, cada carpeta
    que no se pudo recorrer (sin permiso, por ejemplo), con la ruta relativa al origen: lo que tiene adentro no está
    en `carpetas`. Levanta `NotADirectoryError` si `origen` no es un directorio."""
    if not os.path.isdir(origen):
        raise NotADirectoryError(f"el origen no es un directorio: {origen}")
    carpetas, sueltos, ignorados, errores = [], [], 0, []

    def al_fallar(e):
        rel = os.path.relpath(e.filename, origen) if getattr(e, "filename", None) else origen
        errores.append(f"no se pudo recorrer «{rel}»: {e.__class__.__name__}")

    for ruta, dirs, archivos in os.walk(origen, onerror=al_fallar):
        dirs.sort(key=lambda d: (nombre_de_carpeta(d).casefold(), d))
        emls = [os.path.join(ruta, f) for f in sorted(archivos) if f.lower().endswith(".eml")]
        ignorados += len(archivos) - len(emls)
        if ruta == origen:
            sueltos = emls
            continue
        rel = os.path.relpath(ruta, origen).split(os.sep)
        carpetas.append({"niveles": [nombre_de_carpeta(t) for t in rel], "archivos": emls})
    return {"carpetas": carpetas, "sueltos": sueltos, "ignorados": ignorados, "errores": errores}


class Adaptador:
    """Base: cada método no implementado dice que el cliente no lo soporta."""

    nombre = "base"
    capacidades = {}            # {capacidad: True | "texto que explica el límite"}
    formato_mail = "eml"        # el archivo de guardar-mail

    def _no(self, que, por=""):
        raise NoSoportado(f"{self.nombre}: {que} no está disponible" + (f" ({por})" if por else ""))

    def resolver_carpeta(self, carpeta, cuenta=None, entry_id=None):
        """El nombre de la carpeta `carpeta` si existe (para `--ensayo`), sin tocar nada. Levanta si no existe. None =
        este cliente no lo puede comprobar sin mover. `entry_id` es el mail que se movería: sin `cuenta`, un cliente
        que mueve dentro de la casilla del mail busca ahí."""
        return None

    def en_papelera(self, entry_id):
        """True si el mail ya está en la Papelera de su casilla; None si no se puede saber sin tocarlo."""
        return None

    def propio(self, que):
        """El módulo con lo propio de este cliente (en Outlook: censo, huellas, favoritos, verificación del logo)."""
        self._no(que, "es propio de Outlook")

    # --- lectura -------------------------------------------------------------------------------------------------
    def cuentas(self):
        """[{smtp, store, tipo, pais}], en orden de prioridad de lectura."""
        self._no("cuentas")

    def carpetas(self, raiz="inbox", cuenta=None, profundidad=3):
        """[{ruta, n}]: subcarpetas de `raiz` con su conteo; `ruta` relativa a la raíz, lista para `mover`."""
        self._no("carpetas")

    def listar(self, carpeta="inbox", n=20, no_leidos=False, cuenta=None, todas=False, actualizar=False):
        """Hasta `n` mails, más nuevos primero: [{fecha, no_leido, flagueado, de, asunto, adjuntos, entry_id}]."""
        self._no("listar")

    def buscar(self, de=None, asunto=None, desde=None, hasta=None, no_leidos=None, con_adjuntos=None,
               flagueados=None, carpeta="inbox", n=50, cuenta=None, todas=False, recursivo=False, actualizar=None):
        """Como `listar`, filtrado. `desde`/`hasta` son fechas AAAA-MM-DD. Avisos en `_avisos` de la primera fila."""
        self._no("buscar")

    def leer(self, entry_id, cuerpo=True, limite=None):
        """Las claves de `listar` más para, cc, remitente_email, para_emails, cc_emails, adjuntos_nombres y, con
        `cuerpo`, cuerpo y truncado."""
        self._no("leer")

    def tablas(self, entry_id, min_filas=2):
        """[[[celda, ...], ...], ...]: las tablas del cuerpo HTML."""
        self._no("tablas")

    def guardar_adjuntos(self, entry_id, dest, solo=None):
        """Rutas guardadas; los nombres repetidos llevan sufijo `_2`, `_3`…"""
        self._no("adjuntos")

    def guardar_mail(self, entry_id, dest, nombre=None):
        """Ruta del archivo con el mail entero."""
        self._no("guardar-mail")

    def gal(self, nombre, n=10):
        """[{nombre, email, libreta}]: entradas de la libreta que contienen todos los términos de `nombre`."""
        self._no("gal")

    # --- cambios -------------------------------------------------------------------------------------------------
    def mover(self, entry_id, carpeta, cuenta=None):
        """{asunto, carpeta, entry_id}: el id nuevo, o None si el cliente no lo da."""
        self._no("mover")

    def crear_carpeta(self, ruta, cuenta=None):
        """{carpeta, ruta, creada}. El padre tiene que existir; si la carpeta ya está, `creada` es False."""
        self._no("crear-carpeta")

    def borrar(self, entry_id):
        """{asunto, carpeta, entry_id}: el mail pasa a la Papelera de su casilla. Nunca borra para siempre."""
        self._no("borrar")

    def marcar_leido(self, entry_id, leido=True):
        """{asunto, no_leido}, releído."""
        self._no("marcar-leido")

    def marcar(self, entry_id):
        """{asunto, flagueado}, releído."""
        self._no("marcar")

    def desmarcar(self, entry_id):
        """{asunto, flagueado}, releído."""
        self._no("desmarcar")

    def actualizar(self):
        """{corrio, segundos, errores}."""
        self._no("actualizar")

    # --- borradores ----------------------------------------------------------------------------------------------
    def nuevo(self, to, subject, cuerpo, cc=None, bcc=None, attachments=None, cuenta=None, send=False, draft=False,
              diferir=None, **opciones):
        """Texto de estado. Por defecto guarda el borrador y lo abre; `draft` solo lo guarda; `send` envía con guarda."""
        self._no("nuevo")

    def responder(self, entry_id, cuerpo, responder_a_todos=False, attachments=None, send=False, draft=False,
                  cc=None, desde_casilla=None, diferir=None, quitar=None, **opciones):
        """Texto de estado. Responde dentro del hilo, con la cita."""
        self._no("responder")

    def reenviar(self, entry_id, to, cuerpo="", attachments=None, send=False, draft=False, desde_casilla=None,
                 quitar=None, cc=None, **opciones):
        """Texto de estado."""
        self._no("reenviar")

    def editar_borrador(self, entry_id, cuerpo=None, cuenta=None, nuevo_asunto=None, reemplazar=None, por=None):
        """{asunto, para, cc, cco, adjuntos, entry_id}."""
        self._no("editar-borrador")

    def cambiar_destinatarios(self, entry_id, to=None, cc=None, cuenta=None):
        """{asunto, para: [..], cc: [..], adjuntos, entry_id}."""
        self._no("destinatarios-borrador")

    def agregar_adjunto(self, entry_id, archivo):
        """{asunto, nuevo, adjuntos}."""
        self._no("agregar-adjunto")

    def quitar_adjunto(self, entry_id, nombre):
        """{asunto, quitado, adjuntos}."""
        self._no("quitar-adjunto")

    def reemplazar_adjunto(self, entry_id, archivo, nombre=None):
        """{asunto, reemplazado, nuevo, adjuntos}."""
        self._no("reemplazar-adjunto")

    def abrir(self, entry_id):
        """Texto de estado: el mail abierto en una ventana del cliente."""
        self._no("abrir")

    def enviar_borrador(self, entry_id, cuenta=None):
        """{asunto, para}. Pasa por la guarda de envío."""
        self._no("enviar-borrador", "este cliente no envía")

    def prueba(self, send=True, draft=False):
        """Texto de estado del mail de prueba a la casilla propia."""
        self._no("prueba")

    def importar(self, origen, cuenta=None, raiz=None, aplicar=False, progreso=None):
        """Un árbol de `.eml` (`origen`) a las carpetas de la casilla, bajo `raiz` (la raíz de la casilla si no se
        pasa), sin duplicar lo que ya está. Sin `aplicar` es un ensayo: no toca nada. Devuelve el informe (CONTRATO
        §2.6): `ok` dice si el conteo da. Un cliente que no puede importar levanta `NoSoportado`, antes de mirar el
        árbol."""
        self._no("importar", SIN_IMPORTAR[4:])
