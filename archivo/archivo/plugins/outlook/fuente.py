"""outlook.fuente: el proveedor de `archivo.fuente/1` para el cliente de escritorio con archivos de datos `.pst`
(CONTRATO §2.3).

Capacidades:

- `censo(origen=None, **opciones)` y `marcas(origen=None, **opciones)`: el censo de carpetas y las marcas (sensibilidad y
  Cco) del archivo de datos de este equipo, por COM, con `mail.outlook.lectura` (`arbol` y `marcas`). `origen` es la
  ruta de una copia del archivo de datos (se monta y se desmonta); sin `origen`, el perfil abierto. Las `opciones`
  son las de `lectura` (`cuenta`, `todas`, `clases`, `hasta`, `casilla`, `remitentes`). Solo lectura.
- `censo_remoto(equipo, segundos=900)`: el censo tomado dentro de la sesión de la persona en OTRO equipo (cliente
  abierto, solo lectura): corre `censo_carpetas_remoto` por el transporte (CONTRATO §2.4), que lanza
  `censo_carpetas_usuario` con una tarea interactiva, espera su JSON y retira la tarea. Una falla del equipo remoto es
  `RuntimeError` con el texto del transporte.
- `cliente_abierto()`: si el cliente está corriendo en ESTE equipo (`tasklist`, el proceso de `outlook.proceso`). Ante
  la duda (no hay `tasklist`), `True`.

Importarlo no tiene efectos: `mail` y el transporte se usan dentro de cada función.
"""
import contextlib
import json
import subprocess
import tempfile
from pathlib import Path

from ... import config, plantillas, transporte

capacidades = frozenset({"censo", "marcas", "censo_remoto", "cliente_abierto"})

CARPETA_PLANTILLAS = Path(__file__).resolve().parent / "ps1"


def _lectura():
    """`mail.outlook.lectura`, por el módulo (así sustituir `lectura.arbol` en una prueba hace efecto acá)."""
    from mail.outlook import lectura
    return lectura


@contextlib.contextmanager
def script_armado(nombre):
    """`with script_armado("censo_carpetas_remoto") as ruta:` da la ruta de un `<nombre>.ps1` armado desde su plantilla
    con la configuración vigente, en una carpeta temporal que se borra al salir. El archivo lleva el nombre de siempre
    del script: es lo que muestra el transporte."""
    armado = plantillas.leer(CARPETA_PLANTILLAS / (nombre + ".ps1.plantilla"))
    with tempfile.TemporaryDirectory(prefix="archivo_ps1_") as carpeta:
        ruta = Path(carpeta) / (nombre + ".ps1")
        ruta.write_bytes(armado.encode("utf-8"))
        yield ruta


def censo(origen=None, **opciones):
    """El censo completo de carpetas del archivo de datos (`lectura.arbol`): `[{"store", "smtp", "archivo", "bytes",
    "hasta_utc", "carpetas": [{"ruta", "n", "tipo"[, "clases"]}]}]`."""
    return _lectura().arbol(pst=origen, **opciones)


def marcas(origen=None, **opciones):
    """Las marcas (`lectura.marcas`): la sensibilidad mayor que cero y el Cco que el archivo de datos no conserva."""
    return _lectura().marcas(pst=origen, **opciones)


def censo_remoto(equipo, **opciones):
    """El censo de carpetas de los `.pst` del cliente ABIERTO de la persona en `equipo` (solo lectura, sin asuntos ni
    cuerpos). `opciones`: `segundos` (el tope de espera, 900 por defecto). Devuelve el JSON del script; si el script
    informó un error, ese dict trae `"error"` y quien llama decide."""
    segundos = int(opciones.pop("segundos", 900))
    if opciones:
        raise TypeError("censo_remoto: opción desconocida: " + ", ".join(sorted(opciones)))
    t = transporte.vigente()
    codigo = plantillas.leer(CARPETA_PLANTILLAS / "censo_carpetas_usuario.ps1.plantilla")
    with script_armado("censo_carpetas_remoto") as ruta:
        salida, error = t.equipo(equipo, ruta, codigo, str(segundos))
    if error is not None:
        raise RuntimeError(error)
    return json.loads(salida[salida.index("{"):])


def cliente_abierto():
    """¿Está corriendo el cliente que tiene abierto el archivo de datos en este equipo? Ante la duda, `True`."""
    proceso = config.valor("outlook.proceso")
    try:
        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {proceso}.EXE", "/NH"],
                           capture_output=True, text=True, errors="replace")
    except OSError:
        return True
    return f"{proceso}.exe".lower() in r.stdout.lower()
