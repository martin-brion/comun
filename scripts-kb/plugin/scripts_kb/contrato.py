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

- **Lo no declarado no existe.** El `bot.json` dice también qué recibe el script en el ejecutor aislado del motor
  (0.6.36): sus credenciales, los repos hermanos de los que importa (de solo lectura), los destinos de red y las
  variables que apuntan a la carpeta del turno. Sin declararlas, no tiene ninguna; un destino o una variable mal escritos,
  o una credencial que el bot no entrega, y no corre.

No limita lo que hace el código de un script declarado dentro de lo que ve: eso lo limitan quién escribe `apps/` y el
ejecutor aislado del motor. Por eso el ejecutor nace apagado (CONTRATO.md §2).

Forma de `bot.json` (lo escriben los mantenedores del toolbelt, junto a los scripts):

    {"schema": 1,
     "scripts": {
       "seguimiento.py": {"aplicar": "--aplicar", "reservados": ["--enviar"],
                          "credenciales": ["ODOO_LOGIN", "ODOO_API_KEY"], "dependencias": ["repo-comun"],
                          "destinos": ["tablero.ejemplo.test:443"], "entorno": {"SALIDA_DIR": "salida"}},
       "consulta.py":    {"aplicar": null},
       "publicar.py":    {"aplicar": "siempre"}}}

`aplicar`: el flag con que el script escribe (`--aplicar` o `--apply`), `null` si no escribe nunca, o `"siempre"` si
escribe sin flag. `reservados`: otros flags con efecto o que eligen destino. `credenciales`: las claves que pide (hoy el
bot entrega `ODOO_LOGIN` y `ODOO_API_KEY` de la persona; `ODOO_URL`, `ODOO_DB` y `ODOO_LANG` son de la instancia y
llegan siempre). `dependencias`: repos hermanos de los que importa. `destinos`: «nombre:puerto» a los que sale por red,
dentro de lo que permite la instancia (con una credencial de Odoo, el Odoo de la instancia va solo). `entorno`:
`{NOMBRE: "" | "<subcarpeta>"}`, variables que apuntan a la carpeta del turno o a una subcarpeta suya.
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
# 0.1.0-dev.4: el único camino para escribir, dicho donde el agente se equivoca (escribe el flag de aplicar o la huella)
_DE_LA_APLICACION = FLAGS_APLICAR + ("--huella",)
_PISTA_RESERVADO = (" Para escribir: ensayá con script_ensayar y aplicá con script_aplicar con los MISMOS repo, script y "
                    "args del ensayo (o script_operacion con la operación de escritura del catálogo de ese script y esos "
                    "mismos args). El flag de aplicar y la huella del ensayo los pone la herramienta.")
# Lo que el bot entrega hoy a un script de una persona, y lo que es configuración pública de la instancia (llega siempre).
CREDENCIALES_DE_PERSONA = ("ODOO_LOGIN", "ODOO_API_KEY")
CONFIG_PUBLICA = ("ODOO_URL", "ODOO_DB", "ODOO_LANG")
DEPENDENCIAS_MAX, DESTINOS_MAX, ENTORNO_MAX = 10, 16, 16
# Las mismas formas que valida el motor 0.6.36 (config.destino_de_script_invalido, config.variable_de_script): acá se
# rechazan antes, con un texto para quien escribió el contrato; el motor vuelve a validar y mira la lista de la instancia.
DESTINO = re.compile(r"(?=.{1,253}:)[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?)*"
                     r":(\d{1,5})")
VARIABLE = re.compile(r"[A-Z][A-Z0-9_]{0,62}")
_VARIABLES_DEL_MOTOR = frozenset({"PATH", "HOME", "TMPDIR", "TMP", "TEMP", "TZ", "LANG", "SHELL", "USER", "LOGNAME", "PWD",
                                  "EJECUTOR_AISLADO", "ODOO_URL", "ODOO_DB", "ODOO_LANG", "ODOO_LOGIN", "ODOO_API_KEY",
                                  "MAIL_PREFIJOS", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                                  "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"})
_PREFIJOS_DEL_MOTOR = re.compile(r"^(LC_|PYTHON|LD_|GIT_|VAULT_|GITHUB_|FORGE_|MOTOR_|MATRIX_|ANTHROPIC|CLAUDE|KIMI|OPENAI)")
_NOMBRE_DE_SECRETO = re.compile(r"(?:^|_)(?:API_?KEY|KEY|TOKEN|PASS|PASSWORD|SECRET|CLAVE|CREDENCIAL|CREDENCIALES)$|_FILE$")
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
                raise ContratoError(f"{arg.split('=', 1)[0]} es un flag reservado: lo pone la herramienta, no el pedido."
                                    + (_PISTA_RESERVADO if _prefijo_de_reservado(nombre, _DE_LA_APLICACION) else ""))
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


def validar_credenciales(valor, donde):
    """Las credenciales que se le piden al bot (solo las que entrega a una persona), o ContratoError. `valor` es la lista
    declarada: los nombres de la configuración pública de la instancia se aceptan y se omiten (llegan siempre)."""
    if not isinstance(valor, list) or len(valor) > 20 or any(not isinstance(c, str) or not NOMBRE_CLAVE.fullmatch(c)
                                                             for c in valor):
        raise ContratoError(f"{donde}: `credenciales` es una lista de nombres de clave (MAYÚSCULAS).")
    faltan = sorted(set(valor) - set(CREDENCIALES_DE_PERSONA) - set(CONFIG_PUBLICA))
    if faltan:
        raise ContratoError(f"{donde} usa una clave que el bot todavía no entrega a un script ({', '.join(faltan)}): "
                            "no corre. Corrélo desde la PC.")
    return [c for c in dict.fromkeys(valor) if c in CREDENCIALES_DE_PERSONA]


def validar_dependencias(valor, donde, repo=""):
    """Los repos hermanos de los que importa el script (de solo lectura en el ejecutor), o ContratoError."""
    if not isinstance(valor, list) or len(valor) > DEPENDENCIAS_MAX or any(not repo_valido(r) for r in valor):
        raise ContratoError(f"{donde}: `dependencias` es una lista de hasta {DEPENDENCIAS_MAX} nombres de repo.")
    return [r for r in dict.fromkeys(valor) if r != repo]


def destino_invalido(texto):
    """"" si `texto` es un destino «nombre:puerto» bien formado (un nombre en minúsculas, no una IP; puerto 1 a 65535)."""
    m = DESTINO.fullmatch(texto) if isinstance(texto, str) else None
    if not m or not 1 <= int(m.group(1)) <= 65535:
        return f"«{str(texto)[:80]}» no es un destino nombre:puerto (en minúsculas)"
    if re.fullmatch(r"[0-9.]+", texto.rsplit(":", 1)[0]):
        return f"«{texto}»: un destino es un nombre, no una IP"
    return ""


def validar_destinos(valor, donde):
    """Los destinos de red «nombre:puerto» que pide el script, o ContratoError. Que estén entre los que permite la instancia
    lo mira el motor (SCRIPTS_DESTINOS)."""
    if not isinstance(valor, list) or len(valor) > DESTINOS_MAX:
        raise ContratoError(f"{donde}: `destinos` es una lista de hasta {DESTINOS_MAX} «nombre:puerto».")
    for d in valor:
        if (motivo := destino_invalido(d)):
            raise ContratoError(f"{donde}: destinos: {motivo}.")
    return list(dict.fromkeys(valor))


def variable_invalida(nombre):
    """"" si `nombre` es una variable que el script puede pedir por `entorno`; si no, el motivo."""
    if not isinstance(nombre, str) or not VARIABLE.fullmatch(nombre):
        return f"«{str(nombre)[:40]}» no es un nombre de variable (MAYÚSCULAS, dígitos y «_»)"
    if nombre in _VARIABLES_DEL_MOTOR or _PREFIJOS_DEL_MOTOR.match(nombre):
        return f"{nombre} la fija el motor o el ejecutor"
    if _NOMBRE_DE_SECRETO.search(nombre):
        return f"{nombre} tiene nombre de credencial: una credencial se declara en `credenciales` y llega por archivo"
    return ""


def validar_entorno(valor, donde):
    """{NOMBRE: subcarpeta} de las variables que apuntan a la carpeta del turno ("" = la carpeta misma), o ContratoError.
    Nunca un valor libre: una ruta relativa, sin «..», sin barra invertida ni caracteres de control."""
    if not isinstance(valor, dict) or len(valor) > ENTORNO_MAX:
        raise ContratoError(f"{donde}: `entorno` es un objeto {{NOMBRE: subcarpeta de la carpeta del turno}} "
                            f"(hasta {ENTORNO_MAX}).")
    salida = {}
    for nombre, sub in valor.items():
        if (motivo := variable_invalida(nombre)):
            raise ContratoError(f"{donde}: entorno: {motivo}.")
        if (not isinstance(sub, str) or len(sub) > 200 or "\\" in sub or sub.startswith("/")
                or any(p == ".." for p in sub.split("/"))
                or any(unicodedata.category(c) in _CATEGORIAS_PROHIBIDAS for c in sub)):
            raise ContratoError(f"{donde}: entorno: {nombre} apunta a la carpeta del turno o a una subcarpeta suya "
                                "(ruta relativa, sin «..»).")
        salida[nombre] = sub
    return salida


def leer_contrato(texto, nombre_script):
    """{'aplicar', 'reservados', 'credenciales', 'dependencias', 'destinos', 'entorno'} de ese script según el contrato;
    ContratoError si no lo habilita.

    Falla cerrado: JSON inválido, claves de más, un script no listado o un valor fuera de lo previsto, y no corre. Lo que
    no declara no existe: sin `credenciales`, ninguna; sin `destinos`, ninguno (salvo el Odoo de la instancia si pide su
    credencial); sin `entorno`, ninguna variable.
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
    if (not isinstance(entrada, dict) or "aplicar" not in entrada
            or set(entrada) - {"aplicar", "reservados", "credenciales", "dependencias", "destinos", "entorno"}):
        raise ContratoError(sin)
    aplicar = entrada["aplicar"]
    if aplicar is not None and aplicar not in FLAGS_APLICAR + (SIEMPRE,):
        raise ContratoError(sin)
    reservados = entrada.get("reservados", [])
    if (not isinstance(reservados, list) or len(reservados) > 40
            or any(not isinstance(r, str) or not FLAG.fullmatch(r) for r in reservados)):
        raise ContratoError(sin)
    donde = f"El bot.json de {nombre_script}"
    credenciales = entrada.get("credenciales", [])
    if (not isinstance(credenciales, list) or len(credenciales) > 20
            or any(not isinstance(c, str) or not NOMBRE_CLAVE.fullmatch(c) for c in credenciales)):
        raise ContratoError(sin)
    return {"aplicar": aplicar, "reservados": sorted(set(reservados)), "credenciales": sorted(set(credenciales)),
            "dependencias": validar_dependencias(entrada.get("dependencias", []), donde),
            "destinos": validar_destinos(entrada.get("destinos", []), donde),
            "entorno": validar_entorno(entrada.get("entorno", {}), donde)}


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


ENSAYO_TARJETA_MAX = 1800     # lo que mostró el ensayo, en la tarjeta (como mucho)
CUERPO_TARJETA_MAX = 3000     # el cuerpo entero: el motor muestra hasta 3500 por mensaje, con el título y su aviso
CARPETA_DEL_TURNO = "(carpeta del turno)"


def _legible(arg, turno):
    """El argumento como se muestra: la carpeta del turno con su nombre y no con su ruta del servidor (el resto, entero)."""
    texto = _visible(arg)
    if turno:
        base = str(turno).rstrip("/") + "/"
        texto = texto.replace(base, CARPETA_DEL_TURNO + "/")
    return texto


def resumen(repo, script, argv, flag, ensayo=None, turno=None):
    """Título y cuerpo de la tarjeta: exactamente lo que se va a correr, entero. Si no entra, se rehúsa.

    0.1.0-dev.4: si hay ensayo de esa corrida (`ensayo`, lo que imprimió), va PRIMERO: es lo que la persona entiende. La
    corrida va al final, entera, con la carpeta del turno nombrada así y no con su ruta (`turno`). Un ensayo más largo que
    ENSAYO_TARJETA_MAX no se recorta: la tarjeta dice que no entra y que el asistente lo muestra en el chat."""
    from . import ensayos
    linea = " ".join([f"{repo}/{script}"] + [_legible(a, turno) for a in argv] + ([flag] if flag else []))
    if len(linea) > TARJETA_MAX:
        raise ContratoError("La corrida no entra entera en la tarjeta de confirmación: pasá el contenido largo en un "
                            "archivo y repetí el pedido.")
    titulo = f"Correr {PurePosixPath(script).name} y aplicar"
    if ensayo is None:
        return titulo, linea
    texto = ensayos.texto_para_tarjeta(ensayo)
    if not texto.strip():
        cuerpo = "El ensayo de esta corrida no mostró nada."
    elif len(texto) > min(ENSAYO_TARJETA_MAX, CUERPO_TARJETA_MAX - len(linea) - 60):
        cuerpo = (f"Lo que mostró el ensayo es largo ({len(texto)} caracteres) y no entra en esta tarjeta: pedile al "
                  "asistente que te lo muestre entero antes de aprobar. Esta tarjeta aplica esa misma propuesta, sin cambios.")
    else:
        cuerpo = "Lo que mostró el ensayo:\n" + ensayos.bloque(texto)
    return titulo, f"{cuerpo}\n\nCorrida: {linea}"
