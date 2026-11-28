"""Instalación del puente de Thunderbird para el usuario (CONTRATO §7.2): `python -m mail.thunderbird instalar`.

Deja en la carpeta de la instalación (`%LOCALAPPDATA%\\mail-thunderbird`, o `--carpeta`):

- `puente.py`: el host, copiado solo (no depende del resto del paquete ni de dónde esté este repo).
- `puente.bat`: el lanzador. El manifiesto de native messaging tiene que apuntar a un ejecutable y Thunderbird le pasa
  dos argumentos (la ruta del manifiesto y el id del complemento): el `.bat` corre `python -I -B puente.py`.
- `mail.thunderbird.puente.json`: el manifiesto del host, que solo deja arrancarlo al complemento de mail.
- `mail-puente.xpi`: el complemento, que la persona instala en Thunderbird y cuyos permisos acepta.

y registra el manifiesto en `HKCU\\Software\\Mozilla\\NativeMessagingHosts\\mail.thunderbird.puente`, que es donde lo
busca Thunderbird (`NativeManifests.sys.mjs`). Todo queda en el perfil de Windows de la persona: no hace falta ser
administrador. `desinstalar` revierte lo mismo; el complemento se quita desde Thunderbird.
"""
import json
import os
import shutil
import sys
import zipfile

from . import puente

CLAVE = "Software\\Mozilla\\NativeMessagingHosts\\" + puente.NOMBRE_HOST
XPI = "mail-puente.xpi"
LANZADOR = "puente.bat"
HOST = "puente.py"
MANIFIESTO = puente.NOMBRE_HOST + ".json"
COMPLEMENTO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "complemento")
ARCHIVOS_COMPLEMENTO = ("manifest.json", "ordenes.js", "fondo.js")


class RegistroWindows:
    """La clave del host en HKCU. Las pruebas pasan un registro simulado con la misma interfaz."""

    def leer(self, clave):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, clave) as k:
                return winreg.QueryValueEx(k, "")[0]
        except FileNotFoundError:
            return None

    def escribir(self, clave, valor):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, clave) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, valor)

    def borrar(self, clave):
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, clave)
        except FileNotFoundError:
            pass


def construir_xpi(destino):
    """El `.xpi` es un zip con los archivos del complemento en la raíz."""
    ruta = os.path.join(destino, XPI)
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
        for nombre in ARCHIVOS_COMPLEMENTO:
            z.write(os.path.join(COMPLEMENTO, nombre), nombre)
    return ruta


def _python_de_consola(python):
    """El host habla por stdin/stdout: con `pythonw.exe` no hay consola y puede no haber stdio."""
    carpeta, nombre = os.path.split(python)
    if nombre.lower() == "pythonw.exe" and os.path.isfile(os.path.join(carpeta, "python.exe")):
        return os.path.join(carpeta, "python.exe")
    return python


def _pagina_oem():
    try:
        import ctypes
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:
        return "cp850"


def _ruta_para_bat(ruta):
    """Una ruta que `cmd.exe` lee bien. El `.bat` se lee con la página de códigos OEM de la consola, no en UTF-8:
    si la ruta cuelga del perfil de Windows (lo común, y el perfil puede llevar tildes), se escribe con la variable
    (`%LOCALAPPDATA%\\...`), que cmd expande en Unicode. Los `%` literales se duplican."""
    ruta = os.path.abspath(ruta)
    for var in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"):
        base = os.environ.get(var)
        if base and os.path.normcase(ruta).startswith(os.path.normcase(base.rstrip("\\/")) + os.sep):
            return f"%{var}%" + ruta[len(base.rstrip("\\/")):].replace("%", "%%")
    return ruta.replace("%", "%%")


def texto_lanzador(python, host):
    return ("@echo off\r\n"
            "rem Lanzador del puente de mail para Thunderbird (native messaging). Lo escribe mail.thunderbird.\r\n"
            f'"{_ruta_para_bat(python)}" -I -B -X utf8 "{_ruta_para_bat(host)}" %*\r\n')


def escribir_lanzador(destino, python):
    texto = texto_lanzador(python, os.path.join(destino, HOST))
    pagina = _pagina_oem()
    try:
        datos = texto.encode(pagina)
    except UnicodeEncodeError:
        raise RuntimeError(f"la ruta de Python o de la instalación tiene caracteres que la consola ({pagina}) no "
                           f"puede leer: instalá con --carpeta en una ruta sin esos caracteres") from None
    ruta = os.path.join(destino, LANZADOR)
    with open(ruta, "wb") as fh:
        fh.write(datos)
    return ruta


def manifiesto_host(lanzador):
    return {
        "name": puente.NOMBRE_HOST,
        "description": "Puente entre el componente mail y su complemento de Thunderbird",
        "path": lanzador,
        "type": "stdio",
        "allowed_extensions": [puente.ID_COMPLEMENTO],
    }


def instalar(carpeta=None, python=None, registro=None):
    """Arma la instalación y registra el host. Devuelve las rutas."""
    carpeta = os.path.abspath(carpeta or puente.carpeta_predeterminada())
    python = _python_de_consola(os.path.abspath(python or sys.executable))
    registro = registro or RegistroWindows()
    os.makedirs(carpeta, exist_ok=True)
    host = os.path.join(carpeta, HOST)
    shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "puente.py"), host)
    lanzador = escribir_lanzador(carpeta, python)
    manifiesto = os.path.join(carpeta, MANIFIESTO)
    with open(manifiesto, "w", encoding="utf-8") as fh:
        json.dump(manifiesto_host(lanzador), fh, ensure_ascii=False, indent=2)
    xpi = construir_xpi(carpeta)
    anterior = registro.leer(CLAVE)
    registro.escribir(CLAVE, manifiesto)
    return {"carpeta": carpeta, "host": host, "lanzador": lanzador, "manifiesto": manifiesto, "xpi": xpi,
            "python": python, "clave": "HKCU\\" + CLAVE, "anterior": anterior}


def desinstalar(carpeta=None, registro=None):
    """Borra la clave (si apunta a esta instalación) y los archivos que dejó `instalar`. Devuelve qué hizo."""
    carpeta = os.path.abspath(carpeta or puente.carpeta_predeterminada())
    registro = registro or RegistroWindows()
    manifiesto = os.path.join(carpeta, MANIFIESTO)
    hecho = {"clave": None, "archivos": []}
    valor = registro.leer(CLAVE)
    if valor and os.path.normcase(os.path.abspath(valor)) == os.path.normcase(manifiesto):
        registro.borrar(CLAVE)
        hecho["clave"] = "borrada"
    elif valor:
        hecho["clave"] = f"no se tocó: apunta a otra instalación ({valor})"
    for nombre in (HOST, LANZADOR, MANIFIESTO, XPI, puente.ARCHIVO_SESION):
        ruta = os.path.join(carpeta, nombre)
        if os.path.exists(ruta):
            os.remove(ruta)
            hecho["archivos"].append(ruta)
    try:
        os.rmdir(carpeta)          # solo si quedó vacía
    except OSError:
        pass
    return hecho


def estado(carpeta=None, registro=None):
    """Lo instalado y si el puente contesta."""
    carpeta = os.path.abspath(carpeta or puente.carpeta_predeterminada())
    registro = registro or RegistroWindows()
    out = {"carpeta": carpeta, "clave": registro.leer(CLAVE),
           "archivos": {n: os.path.exists(os.path.join(carpeta, n)) for n in (HOST, LANZADOR, MANIFIESTO, XPI)},
           "sesion": bool(puente.leer_sesion(carpeta)), "puente": None}
    try:
        c = puente.Cliente(carpeta, espera=10)
        out["puente"] = c.llamar("estado")
        out["complemento"] = c.llamar("ping", espera=10)
        c.cerrar()
    except Exception as e:
        out["puente"] = f"no contesta: {e}"
    return out
