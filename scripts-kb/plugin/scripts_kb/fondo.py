"""Tareas de fondo: el reloj genérico que corre scripts del KB aprobados y publica lo que dejan. Política en tareas.py.

Es una tarea de fondo del plugin (`Plugin.servicios`, API del motor): cada `intervalo_s` mira el perfil y la
configuración y, si corresponde, hace una vuelta de `Sondeo.consultar`. No conoce ninguna tarea: las lee de
`apps/bot/tareas.json` de cada repo (del baseline, la vista del bot) y de la aprobación del owner. Nace apagado. Corre
con la identidad de servicio del motor (`bot.servicio`, desde la 0.6.36); con un motor sin ella, `motor.tareas_declaradas`
y `motor.correr_como_servicio` rehúsan y el reloj lo deja en el log una vez. Un `commit` en el resultado no se aplica
ni se publica: queda en el log.

Cuándo corrió cada tarea y qué avisos ya salieron se guardan en disco: un reinicio del bot no adelanta una corrida
(el intervalo mínimo cuida un cupo ajeno) ni repite un aviso.
"""
import hashlib
import inspect
import json
import logging
from pathlib import Path
import sqlite3
import tempfile
import time

from . import motor, tareas

log = logging.getLogger("scripts_kb.fondo")
FUNCION = "scripts_kb"
GRUPO = "scripts_kb"
INTERVALO_S = 60
RESULTADO_MAX = 256 * 1024
RETENCION_S = 90 * 86400


class Estado:
    """Última corrida por tarea y avisos ya publicados. Con `ruta=None` vive en memoria (solo para pruebas)."""

    def __init__(self, ruta=None):
        self.ruta = str(ruta) if ruta else ":memory:"
        if ruta:
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(self.ruta, timeout=10)
        with self._con:
            self._con.execute("CREATE TABLE IF NOT EXISTS corridas (clave TEXT PRIMARY KEY, ts REAL)")
            self._con.execute("CREATE TABLE IF NOT EXISTS avisos (unica TEXT PRIMARY KEY, tarea TEXT, ts REAL)")
            self._con.execute("CREATE TABLE IF NOT EXISTS rechazos_notificados (huella TEXT PRIMARY KEY)")

    def rechazos_vigentes(self, actuales):
        anteriores = {fila[0] for fila in self._con.execute("SELECT huella FROM rechazos_notificados")}
        with self._con:
            self._con.executemany("DELETE FROM rechazos_notificados WHERE huella=?", ((h,) for h in anteriores - actuales))
        return anteriores & actuales

    def marcar_rechazo(self, huella):
        with self._con:
            self._con.execute("INSERT OR IGNORE INTO rechazos_notificados VALUES (?)", (huella,))

    def ultimas(self):
        return dict(self._con.execute("SELECT clave, ts FROM corridas").fetchall())

    def marcar_corrida(self, clave, ahora):
        with self._con:
            self._con.execute("INSERT OR REPLACE INTO corridas VALUES (?, ?)", (clave, ahora))

    def publicadas(self, tarea):
        return {fila[0] for fila in self._con.execute("SELECT unica FROM avisos WHERE tarea=?", (tarea,))}

    def publicados_desde(self, tarea, desde):
        return self._con.execute("SELECT COUNT(*) FROM avisos WHERE tarea=? AND ts>=?", (tarea, desde)).fetchone()[0]

    def marcar_aviso(self, unica, tarea, ahora):
        with self._con:
            self._con.execute("INSERT OR REPLACE INTO avisos VALUES (?, ?, ?)", (unica, tarea, ahora))

    def podar(self, ahora):
        with self._con:
            self._con.execute("DELETE FROM avisos WHERE ts < ?", (ahora - RETENCION_S,))


class Sondeo:
    """Una vuelta del reloj de tareas. Las dependencias se inyectan para poder probarlo sin motor."""
    nombre = "tareas"
    intervalo_s = 60

    def __init__(self, *, leer_cfg=None, leer_declaradas=None, salas=None, correr=None, publicar=None, reloj=None,
                 avisar_owner=None, estado=None):
        self._cfg = leer_cfg or (lambda: motor.config_funcion(FUNCION).get("tareas") or {})
        self._declaradas = leer_declaradas or motor.tareas_declaradas
        self._salas = salas or motor.salas_de_flujo
        self._correr = correr or motor.correr_como_servicio
        self._publicar = publicar or motor.publicar
        self._reloj = reloj or time.time
        self._avisar_owner = avisar_owner or (lambda texto: log.warning("scripts_kb.fondo: %s", texto))
        self._avisar_rechazo = avisar_owner or motor.avisar_rechazo_owner
        self._estado = estado
        self._avisado = set()
        self._rechazos_en_log = set()

    def estado(self):
        if self._estado is None:
            self._estado = Estado(motor.ruta_estado("tareas.sqlite3"))
        return self._estado

    def _owner_una_vez(self, marca, texto):
        if marca not in self._avisado:
            self._avisado.add(marca)
            self._avisar_owner(texto)

    async def consultar(self):
        cfg = self._cfg()
        if cfg.get("habilitado") is not True:
            return []
        aprobadas = cfg.get("aprobadas") or {}
        repos = sorted({clave.split("/", 1)[0] for clave in aprobadas})
        if not repos:
            self.estado().rechazos_vigentes(set())
            self._rechazos_en_log.clear()
            return []
        try:
            declaradas = await self._declaradas(repos)
        except motor.NoDisponible as exc:
            if "declaradas" not in self._avisado:
                self._avisado.add("declaradas")
                log.warning("scripts_kb.fondo: no corre ninguna tarea: %s", exc)
            return []
        # Las claves de `declaradas` son repos del baseline: el motor no devuelve otros (bot.servicio.tareas_declaradas, PÚBLICA).
        corren, rechazadas = tareas.planificar(declaradas, aprobadas, self._salas(), baseline=set(declaradas))
        estado = self.estado()
        avisos = {}
        for clave, motivo in rechazadas:
            texto = tareas.aviso_de_rechazo(clave, motivo)
            huella = hashlib.sha256(texto.encode("utf-8")).hexdigest()
            avisos[huella] = texto
        entregados = estado.rechazos_vigentes(set(avisos))
        for huella in set(avisos) - self._rechazos_en_log - entregados:
            log.warning("scripts_kb.fondo: %s", avisos[huella])
        self._rechazos_en_log = set(avisos)
        for huella, texto in avisos.items():
            if huella in entregados:
                continue
            try:
                recibido = self._avisar_rechazo(texto)
                if inspect.isawaitable(recibido):
                    recibido = await recibido
            except Exception as exc:
                log.warning("scripts_kb.fondo: no se pudo entregar el rechazo al owner (%s)", type(exc).__name__)
                continue
            if recibido is not False:  # los observadores síncronos también pueden devolver None
                estado.marcar_rechazo(huella)
        for tarea in tareas.vencidas(corren, estado.ultimas(), self._reloj()):
            estado.marcar_corrida(tarea["clave"], self._reloj())   # antes de correr: una falla no la relanza en bucle
            try:
                await self._una(tarea, estado)
            except Exception as exc:   # una tarea rota no frena a las demás ni al reloj
                log.exception("scripts_kb.fondo: %s falló", tarea["clave"])
                self._owner_una_vez((tarea["clave"], type(exc).__name__),
                                    f"Tarea {tarea['clave']}: falló ({type(exc).__name__}); el resto sigue.")
        return []   # no emite eventos: publica directo lo que el script dejó, una vez por clave

    async def _una(self, tarea, estado):
        with tempfile.TemporaryDirectory(prefix="scripts-kb-tarea-") as tmp:
            archivo = Path(tmp) / "resultado.json"
            try:
                rc, salida, cambios = await self._correr(tarea, archivo)
            except motor.NoDisponible as exc:
                if tarea["clave"] not in self._avisado:
                    self._avisado.add(tarea["clave"])
                    log.warning("scripts_kb.fondo: %s no corre: %s", tarea["clave"], exc)
                return
            if cambios is None:
                # Corrió (puede haber escrito) pero el motor no pudo verificar qué cambió: no se publica nada de esta
                # corrida ni se reintenta. La próxima corre a su intervalo (la última corrida ya quedó marcada).
                self._avisar_owner(f"Tarea {tarea['clave']}: corrió, pero no se pudo verificar qué cambió; no se publica "
                                   "nada de esa corrida ni se reintenta.")
                return
            if not tareas.escrituras_permitidas(cambios, tarea["puede_escribir"]):
                self._avisar_owner(f"Tarea {tarea['clave']}: modificó algo fuera de lo aprobado; no se publica nada "
                                   "de esa corrida.")
                return
            if rc != 0 or not archivo.is_file():
                log.warning("scripts_kb.fondo: %s terminó con %s", tarea["clave"], rc)
                return
            if archivo.is_symlink() or archivo.stat().st_size > RESULTADO_MAX:
                self._avisar_owner(f"Tarea {tarea['clave']}: resultado desmedido; no se publica.")
                return
            try:
                datos = json.loads(archivo.read_text(encoding="utf-8"))
                salen = tareas.publicables(datos, tarea, estado.publicadas(tarea["clave"]))
            except (ValueError, RecursionError, tareas.TareaError) as exc:
                self._avisar_owner(f"Tarea {tarea['clave']}: resultado ilegible ({type(exc).__name__}).")
                return
            if tareas.mensaje_commit(datos):
                # La identidad de servicio no commitea ni sube nada. Queda en el log solo que se pidió, sin el mensaje:
                # el texto sale del script y podría traer un dato que no tiene que ir a un log.
                log.info("scripts_kb.fondo: %s pidió un commit: no se aplica ni se publica", tarea["clave"])
        ahora = self._reloj()
        cupo = tarea["avisos_dia_max"] - estado.publicados_desde(tarea["clave"], ahora - 86400)
        if len(salen) > max(cupo, 0):
            self._avisar_owner(f"Tarea {tarea['clave']}: {len(salen)} avisos superan el tope diario "
                               f"({tarea['avisos_dia_max']}); salen {max(cupo, 0)} y el resto queda para después.")
            salen = salen[:max(cupo, 0)]
        for unica, destino, texto in salen:
            try:
                await self._publicar(destino, texto, unica)
            except motor.NoDisponible as exc:
                log.warning("scripts_kb.fondo: no pude publicar %s: %s", unica, exc)
                continue
            except Exception:
                log.exception("scripts_kb.fondo: falló la publicación de %s; se reintenta en la próxima corrida", unica)
                continue
            estado.marcar_aviso(unica, tarea["clave"], ahora)
        estado.podar(ahora)


SONDEO = Sondeo()


async def servicio(stop):
    """La tarea de fondo del plugin (`Plugin.servicios`): una vuelta del sondeo cada `tareas.intervalo_s` segundos (60 por
    defecto, nunca menos de 30), solo si el perfil habilita el grupo. Una falla de una vuelta no corta el reloj."""
    import asyncio
    while not stop.is_set():
        intervalo = INTERVALO_S
        try:
            cfg = motor.config_funcion(FUNCION).get("tareas") or {}
            valor = cfg.get("intervalo_s", INTERVALO_S)
            intervalo = max(30, valor) if type(valor) is int else INTERVALO_S
            if cfg.get("habilitado") is True and motor.perfil_habilita(GRUPO):
                await SONDEO.consultar()
        except Exception:      # noqa: BLE001 - el reloj sigue; el motivo queda en el log
            log.exception("scripts_kb.fondo: la vuelta del reloj falló")
        try:
            await asyncio.wait_for(stop.wait(), timeout=intervalo)
        except asyncio.TimeoutError:
            pass
