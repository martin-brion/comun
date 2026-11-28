"""Política del ejecutor de scripts del KB. Pura: sin motor, sin red, sin efectos; se prueba sola.

Qué garantiza (cada punto tiene su prueba negativa en tests/test_politica.py):

- **No es una shell.** Corre un único archivo `.py` que vive bajo `apps/` de un repo del KB que la persona tiene
  clonado, y solo si ese script figura **por su nombre** en el contrato de su carpeta (`bot.json`). Los argumentos son
  una lista, nunca una línea que alguien interpreta. Los intérpretes y lanzadores que viven bajo `apps/` (un script
  que recibe código o la ruta de otro script) no se pueden habilitar ni por contrato.
- **El efecto no lo decide el modelo.** El contrato dice, por script, con qué flag aplica y qué otros flags tienen
  efecto: todos quedan reservados, con sus abreviaturas. El flag de aplicar lo agrega la herramienta después de la
  tarjeta de OK. Un script que escribe sin flag se declara `"siempre"` y entonces no tiene ensayo: va con tarjeta.
- **Por contrato, no por herencia.** El contrato es el `bot.json` de la **misma carpeta** del script. Un script no
  listado no corre; una subcarpeta no hereda el contrato de su padre.
- **Lo aprobado es lo que corre, y se ve entero.** La tarjeta muestra la corrida completa (si no entra, se rehúsa) y
  su huella ata persona, repo, script, argumentos, el contenido del script y de su contrato, el commit de los repos de
  los que depende y el contenido de cada archivo que se pasa por argumento.

No limita lo que hace el código de un script declarado: eso lo limitan quién escribe `apps/` y el aislamiento del
proceso. Por eso el ejecutor nace apagado (CONTRATO.md §2).

Forma de `bot.json` (lo escriben los mantenedores del toolbelt, junto a los scripts):

    {"schema": 1,
     "scripts": {
       "seguimiento.py": {"aplicar": "--aplicar", "reservados": ["--enviar"], "credenciales": ["SERVICIO_CLAVE"]},
       "consulta.py":    {"aplicar": null},
       "publicar.py":    {"aplicar": "siempre"}}}

`aplicar`: el flag con que el script escribe (`--aplicar` o `--apply`), `null` si no escribe nunca, o `"siempre"` si
escribe sin flag. `reservados`: otros flags con efecto o que eligen destino. `credenciales`: nombres de clave que pide.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import unicodedata

# Un repo es una carpeta del workspace de la persona: un solo tramo, sin «..». El prefijo no importa: cada instalación
# nombra sus repos como quiere.
REPO = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}")
PARTE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}")
NOMBRE_CLAVE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
FLAG = re.compile(r"--[a-z0-9][a-z0-9-]{0,39}")
SEGURO = re.compile(r"[A-Za-z0-9_@%+=:,./-]+")
NUMERO = re.compile(r"-\d+(?:[.,]\d+)?")
SCRIPT_MAX, PROFUNDIDAD_MAX = 240, 12
ARGS_MAX, ARG_MAX = 40, 1000
TARJETA_MAX = 1400            # la tarjeta muestra la corrida ENTERA; lo que no entra, no corre
CONTRATO = "bot.json"
CONTRATO_MAX = 65536

# Aplican, eligen destino o son del canal: nunca los escribe el modelo.
RESERVADOS_BASE = ("--apply", "--aplicar", "--target", "--yes-prod", "--resultado-bot", "--estado-bot", "--huella")
FLAGS_APLICAR = ("--apply", "--aplicar")
SIEMPRE = "siempre"
# Carpetas cuyos scripts no corren por contrato: descartes y pruebas.
CARPETAS_EXCLUIDAS = re.compile(r"(_archivo|_archive|archivo|tests?|__pycache__)", re.I)
# Scripts que corren código o lanzan otro script: no se habilitan ni listándolos.
SCRIPTS_EXCLUIDOS = re.compile(r"(.*shell.*|.*_run|run_.*|exec.*|.*console.*|conftest|setup|__.*__|test_.*|.*_test)\.py", re.I)
_CATEGORIAS_PROHIBIDAS = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


class ContratoError(ValueError):
    """Rechazo de la política; el texto es para la persona y no lleva rutas del servidor."""


def repo_valido(repo):
    return isinstance(repo, str) and bool(REPO.fullmatch(repo)) and ".." not in repo


def validar_ref(repo, script, repos_permitidos):
    """(repo, script) normalizados, o ContratoError. No toca el disco."""
    if not repo_valido(repo):
        raise ContratoError("El repo es el nombre de un repo del KB que tenés clonado.")
    if repo not in set(repos_permitidos or ()):
        raise ContratoError(f"{repo} no está entre los repos del KB habilitados para vos.")
    if not isinstance(script, str) or not script or len(script) > SCRIPT_MAX:
        raise ContratoError("El script es una ruta relativa al repo, bajo apps/.")
    if "\\" in script or "\0" in script or ":" in script or script.startswith(("/", "~")):
        raise ContratoError("El script es una ruta relativa al repo, con barras «/» y sin unidad.")
    partes = script.split("/")
    if len(partes) < 2 or len(partes) > PROFUNDIDAD_MAX or partes[0] != "apps":
        raise ContratoError("Solo corren scripts que viven bajo apps/ de un repo del KB.")
    for parte in partes:
        if parte in ("", ".", "..") or not PARTE.fullmatch(parte) or (parte.endswith((" ", ".")) and parte != partes[-1]):
            raise ContratoError("La ruta del script tiene un tramo inválido.")
    if not partes[-1].endswith(".py") or partes[-1].startswith("."):
        raise ContratoError("Solo corre un script de Python (.py).")
    if any(CARPETAS_EXCLUIDAS.fullmatch(p) for p in partes[1:-1]):
        raise ContratoError("Los scripts de carpetas de archivo o de pruebas no corren desde el chat.")
    if SCRIPTS_EXCLUIDOS.fullmatch(partes[-1]):
        raise ContratoError("Ese script corre código o lanza otros scripts: no corre desde el chat.")
    return repo, str(PurePosixPath(*partes))


def resolver(raiz_clon, repo, script):
    """El archivo real dentro del clon de la persona. Rehúsa enlaces simbólicos y cualquier salida de apps/."""
    base = Path(raiz_clon) / repo
    apps = base / "apps"
    actual = base
    for parte in PurePosixPath(script).parts:
        actual = actual / parte
        if actual.is_symlink():
            raise ContratoError("La ruta del script pasa por un enlace simbólico.")
    try:
        real, real_apps = actual.resolve(strict=True), apps.resolve(strict=True)
    except OSError:
        raise ContratoError("Ese script no existe en tu copia del repo.") from None
    if real_apps not in real.parents or not real.is_file():
        raise ContratoError("Ese script no existe en tu copia del repo.")
    return real


def _prefijo_de_reservado(nombre, reservados):
    # argparse acepta cualquier prefijo único de una opción larga: «--appl» es «--apply».
    return any(r == nombre or (len(nombre) > 2 and r.startswith(nombre)) for r in reservados)


def validar_argv(args, reservados=()):
    """Lista de argumentos lista para pasar tal cual al proceso, o ContratoError."""
    if args is None:
        return []
    if not isinstance(args, (list, tuple)) or len(args) > ARGS_MAX:
        raise ContratoError(f"Los argumentos van como lista de hasta {ARGS_MAX} textos.")
    reservados = tuple(dict.fromkeys(tuple(RESERVADOS_BASE) + tuple(reservados or ())))
    for arg in args:
        if not isinstance(arg, str) or len(arg) > ARG_MAX:
            raise ContratoError(f"Cada argumento es un texto de hasta {ARG_MAX} caracteres; lo largo va en un archivo.")
        if any(unicodedata.category(c) in _CATEGORIAS_PROHIBIDAS for c in arg):
            raise ContratoError("Un argumento no lleva saltos de línea, caracteres de control ni invisibles; "
                                "el texto largo va en un archivo.")
        if arg.startswith("@"):
            raise ContratoError("Un argumento no puede empezar con «@».")
        if arg == "--":
            raise ContratoError("El separador «--» no se admite: cambia cómo el script lee lo que sigue.")
        if arg.startswith("--"):
            nombre = arg.split("=", 1)[0].lower()
            if _prefijo_de_reservado(nombre, reservados) or _prefijo_de_reservado(nombre.replace("_", "-"), reservados):
                raise ContratoError(f"{arg.split('=', 1)[0]} es un flag reservado: lo pone la herramienta, no el pedido.")
        elif arg.startswith("-") and len(arg) > 1 and not NUMERO.fullmatch(arg):
            raise ContratoError(f"Usá la forma larga del flag en lugar de «{arg.split('=', 1)[0]}».")
    return list(args)


def _parece_ruta(valor):
    return any(s in valor for s in ("/", "\\", ":"))


def _dentro(real, raices):
    return any(real == r or r in real.parents for r in raices)


def _valor(arg):
    return arg.split("=", 1)[1] if arg.startswith("-") and "=" in arg else arg


def confinar_rutas(argv, cwd, raices):
    """ContratoError si un argumento que el script puede abrir como archivo cae fuera de `raices`.

    Se mide todo argumento con forma de ruta («/», «\\» o «:») y todo nombre suelto que exista en la carpeta del script
    (un enlace sin barras también saca afuera). Una ruta relativa se mide desde la carpeta del script, que es donde corre;
    de las dos maneras en que el script la puede abrir (siguiendo enlaces y normalizando el texto), y las dos tienen que
    caer adentro. /proc y /dev se niegan sin medir. Es la regla del runner del catálogo, más el nombre suelto."""
    raices = [Path(r).resolve() for r in raices]
    for arg in argv:
        valor = _valor(arg)
        if not valor or len(valor) > 4096:
            continue
        p = Path(valor) if Path(valor).is_absolute() else Path(cwd) / valor
        if not _parece_ruta(valor) and not os.path.lexists(p):
            continue
        texto = os.path.normpath(str(p)).replace("\\", "/")
        if texto == "/proc" or texto.startswith(("/proc/", "/dev/")) or texto == "/dev":
            raise ContratoError(f"Ruta no permitida: {valor}.")
        try:
            medidas = (p.resolve(), Path(texto).resolve())
        except (OSError, RuntimeError, ValueError):
            raise ContratoError(f"Ruta no permitida: {valor}.") from None
        if not all(_dentro(m, raices) for m in medidas):
            raise ContratoError(f"Ruta fuera de tu workspace: {valor}. El script solo lee y escribe en tu workspace o en "
                                "la carpeta de trabajo del turno.")
    return list(argv)


def contrato_de(archivo_script):
    """El `bot.json` de la MISMA carpeta del script (no hereda de la carpeta padre). None si no hay."""
    contrato = Path(archivo_script).parent / CONTRATO
    if contrato.is_symlink() or not contrato.is_file():
        return None
    return contrato


def leer_contrato(texto, nombre_script):
    """{'aplicar', 'reservados', 'credenciales'} de ese script según el contrato; ContratoError si no lo habilita.

    Falla cerrado: JSON inválido, claves de más, un script no listado o un valor fuera de lo previsto, y no corre.
    """
    sin = "El toolbelt de ese script no declara que corra desde el chat (falta o no vale su bot.json)."
    if not isinstance(texto, str) or not texto.strip() or len(texto) > CONTRATO_MAX:
        raise ContratoError(sin)
    try:
        data = json.loads(texto)
    except ValueError:
        raise ContratoError(sin) from None
    if (not isinstance(data, dict) or set(data) - {"schema", "scripts"} or data.get("schema") != 1
            or not isinstance(data.get("scripts"), dict)):
        raise ContratoError(sin)
    entrada = data["scripts"].get(nombre_script)
    if entrada is None:
        raise ContratoError("Ese script no figura en el contrato de su toolbelt: no corre desde el chat.")
    if not isinstance(entrada, dict) or set(entrada) - {"aplicar", "reservados", "credenciales"} or "aplicar" not in entrada:
        raise ContratoError(sin)
    aplicar = entrada["aplicar"]
    if aplicar is not None and aplicar not in FLAGS_APLICAR + (SIEMPRE,):
        raise ContratoError(sin)
    reservados = entrada.get("reservados", [])
    if (not isinstance(reservados, list) or len(reservados) > 40
            or any(not isinstance(r, str) or not FLAG.fullmatch(r) for r in reservados)):
        raise ContratoError(sin)
    credenciales = entrada.get("credenciales", [])
    if (not isinstance(credenciales, list) or len(credenciales) > 20
            or any(not isinstance(c, str) or not NOMBRE_CLAVE.fullmatch(c) for c in credenciales)):
        raise ContratoError(sin)
    return {"aplicar": aplicar, "reservados": sorted(set(reservados)), "credenciales": sorted(set(credenciales))}


def credenciales_faltantes(declaradas, concedidas):
    """Nombres que el script declara y esta corrida no puede entregar (el script no corre si la lista no es vacía)."""
    return sorted(set(declaradas) - set(concedidas))


def sha_archivo(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(65536), b""):
            h.update(bloque)
    return h.hexdigest()


def commit_de(repo_dir):
    """El commit en que está parado un clon, leyendo `.git` (sin correr git). Vacío si no se puede saber."""
    git = Path(repo_dir) / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head if re.fullmatch(r"[0-9a-f]{40,64}", head) else ""
        ref = head[4:].strip()
        if ".." in ref.split("/") or ref.startswith("/"):
            return ""
        suelto = git / ref
        if suelto.is_file():
            valor = suelto.read_text(encoding="utf-8").strip()
            return valor if re.fullmatch(r"[0-9a-f]{40,64}", valor) else ""
        for linea in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
            partes = linea.split(" ", 1)
            if len(partes) == 2 and partes[1].strip() == ref and re.fullmatch(r"[0-9a-f]{40,64}", partes[0]):
                return partes[0]
    except OSError:
        pass
    return ""


ARCHIVO_HUELLA_MAX = 20 * 1024 * 1024


def archivos_de_argv(cwd, argv, raices):
    """{argumento: sha256} de cada argumento que nombra un archivo existente, medido desde `cwd` (la carpeta del script,
    donde corre) y dentro de `raices` (los clones de la persona y la carpeta del turno).

    Así un spec o un JSON que se pasa por argumento queda atado a la tarjeta: si cambia después del OK, no se aplica. No
    se omite nada en silencio: un enlace, algo que no es un archivo común o uno de más de 20 MiB rehúsan la corrida
    (la tarjeta no puede atar lo que no mide). Lo que cae fuera de `raices` lo rechaza confinar_rutas."""
    raices = [Path(r).resolve() for r in raices]
    hallados = {}
    for arg in argv:
        valor = _valor(arg)
        if not valor or len(valor) > 4096:
            continue
        candidato = Path(valor) if Path(valor).is_absolute() else Path(cwd) / valor
        try:
            if not os.path.lexists(candidato):
                continue
            if candidato.is_symlink():
                raise ContratoError(f"El argumento {valor} es un enlace: pasá el archivo real.")
            if candidato.is_dir():
                continue
            real = candidato.resolve(strict=True)
            if not _dentro(real, raices):
                continue
            if not real.is_file():
                raise ContratoError(f"El argumento {valor} no es un archivo común.")
            if real.stat().st_size > ARCHIVO_HUELLA_MAX:
                raise ContratoError(f"El archivo {valor} pesa más de 20 MiB: no se puede atar a la tarjeta.")
            hallados[arg] = sha_archivo(real)
        except OSError:
            raise ContratoError(f"No pude leer el archivo {valor} para atarlo a la tarjeta.") from None
    return hallados


def huella(login, repo, script, argv, sha_script, sha_contrato, commits=None, archivos=None):
    """Lo que la tarjeta aprueba. Cambia si cambia la persona, el script, su contrato, un argumento, el commit de un
    repo del que depende o el contenido de un archivo que se pasa por argumento."""
    cuerpo = json.dumps(["script_kb/2", login, repo, script, list(argv), sha_script, sha_contrato,
                         sorted((commits or {}).items()), sorted((archivos or {}).items())],
                        ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(cuerpo.encode()).hexdigest()


def _visible(arg):
    return arg if SEGURO.fullmatch(arg) else json.dumps(arg, ensure_ascii=False)


def resumen(repo, script, argv, flag):
    """Título y cuerpo de la tarjeta: exactamente lo que se va a correr, entero. Si no entra, se rehúsa."""
    linea = " ".join([f"{repo}/{script}"] + [_visible(a) for a in argv] + ([flag] if flag else []))
    if len(linea) > TARJETA_MAX:
        raise ContratoError("La corrida no entra entera en la tarjeta de confirmación: pasá el contenido largo en un "
                            "archivo y repetí el pedido.")
    return f"Correr {PurePosixPath(script).name} y aplicar", linea
