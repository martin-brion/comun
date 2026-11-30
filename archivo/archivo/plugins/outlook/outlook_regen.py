r"""outlook_regen - capa Outlook (COM + Win32) de la regeneración de un archivo de datos (plugin `outlook`, destino):
la usan SOLO `reconstruir pst|comparar`. Lo de LECTURA vive en `mail.outlook.lectura` (`huellas`,
`montar_pst`/`desmontar_pst`, `outlook_pids`, `store_por_archivo`); acá está lo que ESCRIBE un archivo de datos nuevo y
el manejo del proceso de Outlook con el perfil aislado (`outlook.perfil`: una cuenta IMAP contra el Dovecot local,
`imap_local/regenerado.prf.plantilla`).

Trampas medidas:
  - Nunca dejar que el COM arranque Outlook (se cuelga): si hay que abrirlo, `outlook.exe /profile <perfil>` por
    ShellExecute (= Start-Process) y esperar la ventana principal; recién ahí `Dispatch` (se engancha).
    `GetActiveObject` falla: Office no se registra en la ROT hasta perder foco.
  - Antes de escribir nada, `Session.CurrentProfileName == <perfil>`. Con otro perfil, rehúsa; con
    `cerrar_otro=True` lo cierra SOLO si no hay ventanas de mail abiertas (`Inspectors.Count == 0`) y al final
    se reabre ese perfil.
  - Primer arranque del perfil: puede pedir la clave en un diálogo `#32770` (`outlook.dialogos`: título, clase de la
    ventana principal e ids de los controles). `VigiaClave` lo completa por hwnd (WM_SETTEXT y BM_CLICK a cada
    control), nunca con teclas a ciegas, y solo si el usuario del diálogo es el del perfil.
  - Outlook solo muestra las carpetas IMAP suscritas: `SendAndReceive(False)` y esperar a que los conteos
    por carpeta coincidan con lo subido.
  - `Folder.CopyTo(raíz de un PST nuevo creado con AddStoreEx(ruta, 2))` (2 = Unicode; 3 es ANSI y corta en 2 GB);
    cada PST con nombre nuevo (una ruta ya montada envenena `AddStoreEx`). `RemoveStore` no libera el .pst hasta
    cerrar Outlook: el SHA-256 del PST final se toma con Outlook cerrado.
  - En la raíz de un PST nuevo ya hay carpetas por defecto ('Elementos eliminados'): una carpeta del árbol que
    choca se FUSIONA (se mueven los ítems y se baja), nunca se crea 'Nombre1'.

Lo que DECIDE (acomodar el árbol copiado, esperar la sincronización) es lógica pura sobre una interfaz chica
de carpeta -- `nombre`, `hijos()`, `n_items()`, `renombrar()`, `mover_a()`, `mover_items_a()`,
`borrar_vacia()` -- y sobre funciones inyectadas; se prueba con dobles. `CarpetaCOM` es el adaptador fino a
`Outlook.Folder`. Nada de contenido de correo: conteos y nombres de carpeta. Importar este módulo no importa nada de
Windows (`pywin32`, `ctypes.windll` se piden dentro de la función que los usa).
"""
import contextlib
import ctypes
import gc
import os
import subprocess
import threading
import time

from archivo import config, textos
from archivo.errores import ConfigError

from mail.outlook import lectura as olr  # noqa: E402  (lectura de Outlook por COM: montar/desmontar, pids)

_DIALOGOS = config.valor("outlook.dialogos", {"titulo": "Correo electrónico de Internet", "clase": "rctrl_renwnd32",
                                              "id_usuario": 355, "id_clave": 350, "id_guardar": 351,
                                              "id_aceptar": 1})
PERFIL_F8 = config.valor("outlook.perfil", "archivo-regenerado")
CUENTA_F8 = config.valor("outlook.cuenta", "regenerado@regenerado.test")   # EmailAddress de la cuenta del .prf
TITULO_CLAVE = _DIALOGOS["titulo"]
ID_USUARIO, ID_CLAVE, ID_GUARDAR, ID_ACEPTAR = (_DIALOGOS["id_usuario"], _DIALOGOS["id_clave"],
                                                _DIALOGOS["id_guardar"], _DIALOGOS["id_aceptar"])
CLASE_VENTANA_OUTLOOK = _DIALOGOS["clase"]
_OL_FOLDER_DELETED = 3
_OL_STORE_UNICODE = 2  # OlStoreType: 1 default · 2 Unicode · 3 ANSI (tope 2 GB: ver exigir_pst_unicode)
NOMBRES_SISTEMA = set(config.valor("outlook.carpetas_sistema", ["Carpetas de búsqueda", "Search Folders"]))


def _txt(clave, generico, **valores):
    """El texto de la instalación, o el genérico si la clave todavía no existe en `archivo.textos`."""
    try:
        return textos.t(clave, **valores)
    except ConfigError:
        return generico.format(**valores)


class ErrorOutlook(Exception):
    """Outlook no está en el estado que la regeneración necesita: se corta sin escribir."""


# =========================================================================================
# Lógica pura: acomodar el árbol copiado (nombres IMAP -> nombres de Outlook, fusión de choques)
# =========================================================================================

def _buscar(destino, nombre):
    """Hijo de `destino` con ese nombre (exacto; si no, sin distinguir mayúsculas, como Outlook)."""
    hijos = destino.hijos()
    for h in hijos:
        if h.nombre == nombre:
            return h
    for h in hijos:
        if h.nombre.casefold() == nombre.casefold():
            return h
    return None


def _renombrar_subarbol(carpeta, decodificar, registro):
    """Renombra EN EL LUGAR todo lo que cuelga de `carpeta` (hijos primero no hace falta: los nombres IMAP
    son canónicos, dos hermanos nunca terminan con el mismo nombre de Outlook)."""
    for h in carpeta.hijos():
        _renombrar_subarbol(h, decodificar, registro)
        nombre = decodificar(h.nombre)
        if nombre != h.nombre:
            h.renombrar(nombre)
            registro["renombradas"] += 1


def acomodar(destino, origen, decodificar, registro=None, _ruta=()):
    """Deja cada hijo de `origen` (con nombre IMAP) dentro de `destino` con su nombre de Outlook. Si en
    `destino` ya hay una carpeta con ese nombre (p. ej. 'Elementos eliminados' del PST nuevo) la FUSIONA:
    mueve los ítems, baja un nivel y borra la carpeta vacía que queda. Nunca crea 'Nombre1'. Se renombra
    antes de mover (la referencia a una carpeta movida no se vuelve a usar). Devuelve el registro."""
    if registro is None:
        registro = {"renombradas": 0, "movidas": 0, "items_fusionados": 0, "fusionadas": []}
    for hijo in list(origen.hijos()):
        nombre = decodificar(hijo.nombre)
        existente = _buscar(destino, nombre)
        if existente is None:
            _renombrar_subarbol(hijo, decodificar, registro)
            if hijo.nombre != nombre:
                hijo.renombrar(nombre)
                registro["renombradas"] += 1
            hijo.mover_a(destino)
            registro["movidas"] += 1
        else:
            n = hijo.n_items()
            if n is None:
                raise ErrorOutlook(f"no se pueden contar los ítems de {nombre!r} para fusionarla")
            if n:
                hijo.mover_items_a(existente)
                registro["items_fusionados"] += n
            acomodar(existente, hijo, decodificar, registro, _ruta + (existente.nombre,))
            hijo.borrar_vacia()
            registro["fusionadas"].append(list(_ruta + (existente.nombre,)))
    return registro


def conteo_arbol(raiz, _niveles=()):
    """{(niveles…): {"n", "por_defecto"}} de todo lo que cuelga de `raiz`."""
    out = {}
    for h in raiz.hijos():
        niv = _niveles + (h.nombre,)
        out[niv] = {"n": h.n_items(), "por_defecto": bool(getattr(h, "por_defecto", False))}
        out.update(conteo_arbol(h, niv))
    return out


def comparar_conteo(obtenido, esperado):
    """Conteo final del PST contra `carpetas.json`: {"ok", "carpetas": [{niveles, esperado, obtenido}],
    "faltantes", "sobrantes", "por_defecto"}. Una carpeta por defecto del PST (o de sistema), vacía y que el
    árbol no trae, no es sobrante."""
    filas, faltantes, sobrantes, por_defecto = [], [], [], []
    for niv in sorted(set(esperado) | set(obtenido)):
        e = esperado.get(niv)
        o = obtenido.get(niv)
        n_o = None if o is None else o["n"]
        if e is None:
            if o and not o["n"] and (o["por_defecto"] or (len(niv) == 1 and niv[0] in NOMBRES_SISTEMA)):
                por_defecto.append(list(niv))
                continue
            sobrantes.append(list(niv))
        elif o is None:
            faltantes.append(list(niv))
        filas.append({"niveles": list(niv), "esperado": e, "obtenido": n_o})
    distintas = [f for f in filas if f["esperado"] is not None and f["obtenido"] is not None
                 and f["esperado"] != f["obtenido"]]
    return {"ok": not faltantes and not sobrantes and not distintas, "carpetas": filas, "faltantes": faltantes,
            "sobrantes": sobrantes, "distintas": len(distintas), "por_defecto": por_defecto}


def esperar_sync(empujar, contar, esperado, timeout_s, intervalo_s=15, empujar_cada_s=60, progreso=None,
                 reloj=time.monotonic, dormir=time.sleep):
    """Empuja la sincronización (`empujar()` = SendAndReceive) y espera hasta que `contar()` -- {clave: n o
    None} -- sea igual a `esperado` en TODAS las carpetas. Timeout -> ErrorOutlook con cuántas faltan."""
    inicio = reloj()
    ultimo_empuje = None
    ultimo_avance = None
    while True:
        if ultimo_empuje is None or reloj() - ultimo_empuje >= empujar_cada_s:
            empujar()
            ultimo_empuje = reloj()
        obtenido = contar()
        pendientes = [k for k, n in esperado.items() if obtenido.get(k) != n]
        listos = sum(min(obtenido.get(k) or 0, n) for k, n in esperado.items())
        if progreso and (listos, len(pendientes)) != ultimo_avance:
            ultimo_avance = (listos, len(pendientes))
            progreso(f"  sync Outlook: {listos}/{sum(esperado.values())} ítems · "
                     f"{len(esperado) - len(pendientes)}/{len(esperado)} carpetas al día")
        if not pendientes:
            return {"segundos": round(reloj() - inicio, 1), "carpetas": len(esperado)}
        if reloj() - inicio >= timeout_s:
            k = sorted(pendientes)[0]
            raise ErrorOutlook(f"Outlook no terminó de sincronizar en {timeout_s // 60} min: {len(pendientes)} "
                               f"carpeta(s) sin el conteo subido (primera {'/'.join(k)!r}: {obtenido.get(k)} de "
                               f"{esperado[k]})")
        dormir(intervalo_s)


# =========================================================================================
# Adaptador COM de carpeta
# =========================================================================================

class CarpetaCOM:
    """Adaptador de `Outlook.Folder` a la interfaz de `acomodar`/`conteo_arbol`."""

    def __init__(self, folder, store=None, por_defecto_ids=frozenset()):
        self.f, self.store, self._pd = folder, store, por_defecto_ids

    @property
    def nombre(self):
        return self.f.Name

    @property
    def por_defecto(self):
        try:
            return self.f.EntryID in self._pd
        except Exception:
            return False

    def hijos(self):
        return [CarpetaCOM(s, self.store, self._pd) for s in self.f.Folders]

    def n_items(self):
        """Items.Count, o None si la carpeta no deja contarse (queda a la vista como conteo distinto)."""
        try:
            return self.f.Items.Count
        except Exception:
            return None

    def renombrar(self, nombre):
        """Se verifica releyendo por EntryID: el MISMO objeto `Folder` puede devolver el nombre viejo después del
        set (caché de OOM, medido con 'Ventas =2F Norte' -> 'Ventas / Norte'). Sigue con el objeto fresco."""
        self.f.Name = nombre
        fresco = self.f.Session.GetFolderFromID(self.f.EntryID, self.f.StoreID)
        if fresco.Name != nombre:
            raise ErrorOutlook(f"Outlook no aceptó el nombre de carpeta {nombre!r} (quedó {fresco.Name!r})")
        self.f = fresco

    def mover_a(self, destino):
        self.f.MoveTo(destino.f)

    def mover_items_a(self, destino):
        items = self.f.Items
        for i in range(items.Count, 0, -1):          # de atrás para adelante: mover achica la colección
            items.Item(i).Move(destino.f)
        if self.f.Items.Count:
            raise ErrorOutlook(f"quedaron {self.f.Items.Count} ítems en {self.f.Name!r} al fusionar")

    def borrar_vacia(self):
        """Borra una carpeta VACÍA. En un PST `Delete` la manda a 'Elementos eliminados': se la busca ahí por
        EntryID y se la borra de nuevo (definitivo). Si no aparece, queda a la vista en el conteo final."""
        if self.f.Items.Count or self.f.Folders.Count:
            raise ErrorOutlook(f"no se borra {self.f.Name!r}: no está vacía")
        eid = self.f.EntryID
        self.f.Delete()
        if self.store is None:
            return
        with contextlib.suppress(Exception):
            for s in self.store.GetDefaultFolder(_OL_FOLDER_DELETED).Folders:
                if s.EntryID == eid:
                    s.Delete()
                    return


def ids_por_defecto(store):
    ids = set()
    for k in olr._CARPETAS_POR_DEFECTO:
        with contextlib.suppress(Exception):
            ids.add(store.GetDefaultFolder(k).EntryID)
    return frozenset(ids)


def hijo_por_nombre(folder, nombre):
    for s in folder.Folders:
        if s.Name == nombre:
            return s
    return None


# =========================================================================================
# Proceso de Outlook y perfil
# =========================================================================================

def _ventana_principal(pids):
    """hwnd de la ventana principal visible de alguno de `pids` (clase de Outlook, sin dueño), o None."""
    import win32con
    import win32gui
    import win32process
    encontrada = []

    def cb(h, _):
        try:
            if (win32gui.IsWindowVisible(h) and not win32gui.GetWindow(h, win32con.GW_OWNER)
                    and win32gui.GetClassName(h) == CLASE_VENTANA_OUTLOOK
                    and win32process.GetWindowThreadProcessId(h)[1] in pids):
                encontrada.append(h)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return encontrada[0] if encontrada else None


def _lanzar(perfil):
    """`outlook.exe /profile <perfil>` por ShellExecute (App Paths), como Start-Process."""
    os.startfile("outlook.exe", "open", f'/profile "{perfil}"')


def abrir(perfil, timeout_s=180, dormir=time.sleep):
    """Abre Outlook con `perfil` y espera su ventana principal. Rehúsa si ya hay un Outlook corriendo."""
    if olr.outlook_pids():
        raise ErrorOutlook("ya hay un Outlook abierto: no se abre otro")
    _lanzar(perfil)
    for _ in range(int(timeout_s)):
        pids = set(olr.outlook_pids())
        if pids and _ventana_principal(pids):
            dormir(3)                    # la ventana aparece antes de que el modelo de objetos responda
            return
        dormir(1)
    raise ErrorOutlook(f"Outlook con el perfil {perfil!r} no mostró su ventana en {timeout_s} s")


def conectar():
    """Outlook.Application del Outlook QUE YA CORRE (uno solo). `Dispatch` se engancha; nunca lo arranca."""
    pids = olr.outlook_pids()
    if len(pids) != 1:
        raise ErrorOutlook(f"se esperaba UN proceso OUTLOOK.EXE y hay {len(pids)}")
    import win32com.client as win32
    return win32.Dispatch("Outlook.Application")


def esperar_cierre(timeout_s=120, forzar=False, dormir=time.sleep):
    for _ in range(int(timeout_s)):
        if not olr.outlook_pids():
            return True
        dormir(1)
    if forzar:
        for pid in olr.outlook_pids():
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        for _ in range(30):
            if not olr.outlook_pids():
                return True
            dormir(1)
    return False


class Sesion:
    """Outlook con el perfil verificado. `cerrar()` suelta las referencias COM, hace Quit y espera."""

    def __init__(self, app, perfil, abierto_por_mi, perfil_previo=None, vigia=None):
        self.app, self.perfil, self.abierto_por_mi = app, perfil, abierto_por_mi
        self.perfil_previo, self.vigia = perfil_previo, vigia
        self.ns = app.GetNamespace("MAPI") if app is not None else None

    def dialogos_completados(self):
        return self.vigia.completados if self.vigia else 0

    def cerrar(self, forzar=False, timeout_s=120):
        app, self.app, self.ns = self.app, None, None
        if app is not None:
            with contextlib.suppress(Exception):
                app.Quit()
        del app
        gc.collect()
        with contextlib.suppress(Exception):
            import pythoncom
            pythoncom.CoFreeUnusedLibraries()
        ok = esperar_cierre(timeout_s, forzar=forzar)
        if self.vigia:
            self.vigia.detener()
        if not ok:
            raise ErrorOutlook("Outlook no se cerró" + ("" if forzar else " (no se fuerza: cerralo a mano)"))


def preparar(perfil=PERFIL_F8, cerrar_otro=False, vigia=None, timeout_s=180):
    """Outlook corriendo con `perfil`, verificado por `Session.CurrentProfileName`. Si no corre, lo abre. Si
    corre con otro perfil: rehúsa, o con `cerrar_otro` lo cierra (solo sin ventanas de mail abiertas) y
    recuerda ese perfil para reabrirlo al final. `vigia`: VigiaClave para el diálogo de clave del primer
    arranque (se arranca antes de abrir Outlook)."""
    pids = olr.outlook_pids()
    if len(pids) > 1:
        raise ErrorOutlook(f"hay {len(pids)} procesos OUTLOOK.EXE: cerralos y dejá uno (o ninguno)")
    previo = None
    if pids:
        app = conectar()
        actual = app.Session.CurrentProfileName
        if actual == perfil:
            if vigia:
                vigia.start()
            return Sesion(app, perfil, False, None, vigia)
        if not cerrar_otro:
            raise ErrorOutlook(f"Outlook corre con el perfil {actual!r}, no con {perfil!r}: cerralo, o pasá "
                               f"--cerrar-outlook (se cierra solo sin ventanas de mail abiertas y al final se "
                               f"reabre {actual!r})")
        abiertas = app.Inspectors.Count
        if abiertas:
            raise ErrorOutlook(f"Outlook ({actual!r}) tiene {abiertas} ventana(s) de mail abiertas: no se cierra")
        otra = Sesion(app, actual, False)
        del app                                   # sin referencias COM vivas de este lado al cerrar
        otra.cerrar(forzar=False)
        previo = actual
    if vigia:
        vigia.start()
    abrir(perfil, timeout_s)
    app = conectar()
    actual = app.Session.CurrentProfileName
    if actual != perfil:
        otra = Sesion(app, actual, True, vigia=vigia)
        del app
        otra.cerrar(forzar=False)
        raise ErrorOutlook(f"Outlook abrió el perfil {actual!r} y no {perfil!r} (¿existe el perfil? "
                           + _txt("outlook_regen.importar_perfil", "`outlook.exe /importprf <el .prf armado>`") + ")")
    return Sesion(app, perfil, True, previo, vigia)


def reabrir(perfil):
    """Reabre Outlook con el perfil que estaba antes (sin esperar a que termine de cargar)."""
    if perfil and not olr.outlook_pids():
        _lanzar(perfil)


# =========================================================================================
# Diálogo de clave del primer arranque (Win32 por hwnd; nunca teclas a ciegas)
# =========================================================================================

_WM_SETTEXT, _WM_GETTEXT = 0x000C, 0x000D
_BM_GETCHECK, _BM_CLICK, _BST_CHECKED = 0x00F0, 0x00F5, 1
_SMTO_ABORTIFHUNG = 0x0002


def _send_message_timeout():
    from ctypes import wintypes
    f = ctypes.windll.user32.SendMessageTimeoutW
    f.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                  ctypes.POINTER(ctypes.c_size_t)]
    f.restype = wintypes.LPARAM
    return f


def _enviar(hwnd, msg, wparam=0, lparam=0):
    """SendMessageTimeoutW (5 s, abortando si la ventana está colgada): nunca queda rehén de un diálogo."""
    resultado = ctypes.c_size_t(0)
    _send_message_timeout()(hwnd, msg, wparam, lparam, _SMTO_ABORTIFHUNG, 5000, ctypes.byref(resultado))
    return resultado.value


def _texto(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    _enviar(hwnd, _WM_GETTEXT, 256, ctypes.addressof(buf))
    return buf.value


def _poner_texto(hwnd, texto):
    buf = ctypes.create_unicode_buffer(texto)      # referencia viva mientras dura la llamada
    _enviar(hwnd, _WM_SETTEXT, 0, ctypes.addressof(buf))


def completar_dialogo_clave(hwnd, usuario, clave):
    """Completa el diálogo `#32770` de clave de una cuenta de Internet. Solo si el usuario del diálogo está
    vacío o es `usuario` (el del perfil): con cualquier otro no toca nada. True si lo completó."""
    import win32gui
    campos = {i: win32gui.GetDlgItem(hwnd, i) for i in (ID_USUARIO, ID_CLAVE, ID_GUARDAR, ID_ACEPTAR)}
    if not campos[ID_CLAVE] or not campos[ID_ACEPTAR]:
        return False
    actual = _texto(campos[ID_USUARIO]).strip().lower() if campos[ID_USUARIO] else ""
    if actual and actual != usuario.lower():
        return False
    if campos[ID_USUARIO]:
        _poner_texto(campos[ID_USUARIO], usuario)
    _poner_texto(campos[ID_CLAVE], clave)
    if campos[ID_GUARDAR] and _enviar(campos[ID_GUARDAR], _BM_GETCHECK) != _BST_CHECKED:
        _enviar(campos[ID_GUARDAR], _BM_CLICK)
    _enviar(campos[ID_ACEPTAR], _BM_CLICK)
    return True


def _dialogos_clave(pids):
    import win32gui
    import win32process
    out = []

    def cb(h, _):
        try:
            if (win32gui.GetClassName(h) == "#32770" and win32gui.IsWindowVisible(h)
                    and win32gui.GetWindowText(h).startswith(TITULO_CLAVE)
                    and win32process.GetWindowThreadProcessId(h)[1] in pids):
                out.append(h)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return out


class VigiaClave(threading.Thread):
    """Hilo que, mientras corre la regeneración, completa el diálogo de clave de la cuenta del perfil si aparece."""

    def __init__(self, usuario, clave, intervalo_s=2.0):
        super().__init__(daemon=True, name="vigia-clave")
        self.usuario, self.clave, self.intervalo_s = usuario, clave, intervalo_s
        self._fin = threading.Event()
        self.completados, self.ignorados = 0, 0
        self._vistos = set()

    def run(self):
        while not self._fin.wait(self.intervalo_s):
            try:
                pids = set(olr.outlook_pids())
                for h in _dialogos_clave(pids) if pids else ():
                    if completar_dialogo_clave(h, self.usuario, self.clave):
                        self.completados += 1
                    elif h not in self._vistos:
                        self.ignorados += 1
                        self._vistos.add(h)
            except Exception:
                continue

    def detener(self):
        self._fin.set()


# =========================================================================================
# Pasos COM de `reconstruir.py pst`
# =========================================================================================

def store_de_cuenta(ns, smtp=CUENTA_F8):
    """DeliveryStore de la cuenta IMAP de la regeneración en el perfil."""
    for acc in ns.Accounts:
        with contextlib.suppress(Exception):
            if (acc.SmtpAddress or "").strip().lower() == smtp:
                return acc.DeliveryStore
    raise ErrorOutlook(f"el perfil no tiene la cuenta {smtp!r} "
                       + _txt("outlook_regen.perfil_importado", "(¿perfil {perfil} importado del .prf armado?)",
                                perfil=PERFIL_F8))


def contar_imap(store, raiz, claves):
    """{niveles IMAP (sin la raíz): Items.Count o None} de las carpetas de `raiz` en la cuenta IMAP."""
    base = hijo_por_nombre(store.GetRootFolder(), raiz)
    out, cache = {}, {(): base}
    for k in sorted(claves, key=lambda x: (len(x), x)):
        padre = cache.get(k[:-1])
        f = hijo_por_nombre(padre, k[-1]) if padre is not None else None
        cache[k] = f
        out[k] = f.Items.Count if f is not None else None
    return out


def sincronizar(ns, store, raiz, esperado, timeout_s, progreso=None):
    """Espera a que Outlook tenga en su vista de la cuenta IMAP exactamente lo subido (`esperado`: {niveles IMAP
    sin la raíz: n})."""
    return esperar_sync(lambda: ns.SendAndReceive(False), lambda: contar_imap(store, raiz, esperado.keys()),
                        esperado, timeout_s, progreso=progreso)


def version_pst(ruta_pst):
    """`wVer` de la cabecera del PST (offset 10, little-endian): 14/15 = ANSI (tope 2 GB), >= 23 = Unicode."""
    with open(ruta_pst, "rb") as fh:
        cabecera = fh.read(12)
    if len(cabecera) < 12 or cabecera[:4] != b"!BDN":
        raise ErrorOutlook(f"no es un PST (cabecera inválida): {ruta_pst}")
    return int.from_bytes(cabecera[10:12], "little")


def exigir_pst_unicode(ruta_pst):
    """Rehúsa un PST ANSI: se corta en ~1,93 GiB con 'Acceso denegado… disco lleno' (STG_E_MEDIUMFULL) en
    medio del CopyTo (medido con un lote de más de 2 GB, por `AddStoreEx(ruta, 3)`: 3 es olStoreANSI, no Unicode).
    Se llama con Outlook CERRADO: montado, Outlook tiene el .pst en exclusiva (PermissionError al leerlo)."""
    ver = version_pst(ruta_pst)
    if ver < 23:
        raise ErrorOutlook(f"el PST nuevo es ANSI (wVer={ver}, tope 2 GB), no Unicode: {ruta_pst}")
    return ver


def regenerar_pst(ns, store_imap, raiz, ruta_pst, decodificar, progreso=None):
    """PST nuevo en `ruta_pst` (no puede existir) <- CopyTo de la carpeta `raiz` de la cuenta IMAP; acomoda el
    árbol (nombres de Outlook, fusión con las carpetas por defecto), borra la carpeta auxiliar, cuenta y
    desmonta (RemoveStore: el lock sigue hasta cerrar Outlook). {"conteo", "acomodo", "copia_s", "acomodo_s"}."""
    if os.path.exists(ruta_pst):
        raise ErrorOutlook(f"el PST ya existe (cada regeneración va a un nombre nuevo): {ruta_pst}")
    origen = hijo_por_nombre(store_imap.GetRootFolder(), raiz)
    if origen is None:
        raise ErrorOutlook(f"la cuenta IMAP no muestra la carpeta {raiz!r}")
    ns.AddStoreEx(ruta_pst, _OL_STORE_UNICODE)
    st = olr.store_por_archivo(ns, ruta_pst)
    if st is None:
        raise ErrorOutlook(f"AddStoreEx no dejó montado {ruta_pst}")
    try:
        pd = ids_por_defecto(st)
        raiz_pst = CarpetaCOM(st.GetRootFolder(), st, pd)
        if _buscar(raiz_pst, raiz) is not None:
            raise ErrorOutlook(f"el PST nuevo ya trae una carpeta {raiz!r}")
        t = time.monotonic()
        if progreso:
            progreso("  CopyTo de la carpeta IMAP al PST nuevo…")
        origen.CopyTo(st.GetRootFolder())
        copia_s = time.monotonic() - t
        auxiliar = _buscar(raiz_pst, raiz)
        if auxiliar is None:
            raise ErrorOutlook("CopyTo no dejó la carpeta copiada en la raíz del PST")
        t = time.monotonic()
        acomodo = acomodar(raiz_pst, auxiliar, decodificar)
        auxiliar.borrar_vacia()
        acomodo_s = time.monotonic() - t
        conteo = conteo_arbol(raiz_pst)
    finally:
        with contextlib.suppress(Exception):
            olr.desmontar_pst(ns, st)
    return {"conteo": conteo, "acomodo": acomodo, "copia_s": round(copia_s, 1), "acomodo_s": round(acomodo_s, 1)}


def esperar_borrado_imap(ns, store, raiz, timeout_s=300, dormir=time.sleep):
    """Después de `vaciar` en el servidor: empuja la sincronización hasta que la cuenta IMAP de Outlook ya no
    muestre `raiz` (la copia local del perfil también queda sin el correo). True si desapareció."""
    for i in range(max(1, int(timeout_s // 10))):
        if i % 6 == 0:
            with contextlib.suppress(Exception):
                ns.SendAndReceive(False)
        with contextlib.suppress(Exception):
            if hijo_por_nombre(store.GetRootFolder(), raiz) is None:
                return True
        dormir(10)
    return False


def esperar_liberado(ruta, timeout_s=120, dormir=time.sleep):
    """True cuando el archivo se puede abrir para escritura (Outlook soltó el lock)."""
    for _ in range(int(timeout_s)):
        try:
            with open(ruta, "r+b"):
                return True
        except PermissionError:
            dormir(1)
    return False


def conteo_esperado(carpetas):
    """{niveles: n_arbol} de las carpetas que el árbol crea (`carpetas.json`)."""
    return {tuple(c["niveles"]): c["n_arbol"] for c in carpetas if c.get("creada")}
