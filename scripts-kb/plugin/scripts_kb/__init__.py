"""scripts_kb: las herramientas genéricas que un bot necesita para correr los workflows del KB sin un plugin por circuito.

Mecanismo, sin negocio: ni un nombre de cliente, de circuito o de modelo de Odoo. Lo particular vive en el toolbelt del
KB que lo usa, en su workflow y en el catálogo de operaciones que aprueba quien opera el bot (CONTRATO.md).

- `script_ensayar` / `script_aplicar`: correr un script del KB por contrato (`bot.json`), con la identidad de la
  persona (ejecutor.py). El efecto, tras la tarjeta.
- `script_lote`: llevar un lote de archivos del chat a una operación del catálogo (operaciones.py, lote.py).
- sala personal de lotes (sala.py): si `lote.sala` lo pide, el trámite y su consumidor de lotes; al cerrarse el lote,
  el turno del agente recibe su identidad y cuántos archivos trae, y el material lo procesa `script_lote`.
- `script_pdf`: entregar en el chat privado el PDF que arma una operación del catálogo.
- `script_mail`: el mail que arma una operación del catálogo, por el circuito de mail del motor (texto completo, OK de
  la persona a esa versión, despacho).
- `script_operacion`: aplicar una o varias operaciones del catálogo con UNA tarjeta y un solo OK; cada operación puede
  declarar cómo se corrige, y el aviso de «listo» lo dice en una línea.
- reloj de tareas (`Plugin.servicios`): correr por reloj los scripts aprobados y publicar lo que dejan (fondo.py).

Todo nace apagado en `scripts_kb.json`. Sin credenciales ni efectos al importar: el plugin de correo se registra en
`activar`, dentro del cargador transaccional del motor.
"""
import json
import logging
from pathlib import Path
import sys
from types import ModuleType

# Si se importa fuera del cargador del motor (pruebas), el paquete padre hace falta para las importaciones relativas.
_parent = __name__.rpartition('.')[0]
if _parent and _parent not in sys.modules:
    _namespace = ModuleType(_parent)
    _namespace.__path__ = [str(Path(__file__).resolve().parent.parent)]
    sys.modules[_parent] = _namespace

from bot import plugins
from . import catalogo, contrato, ejecutor, ensayos, fondo, lote, motor, operaciones, sala

log = logging.getLogger("scripts_kb")
FUNCION = 'scripts_kb'
GRUPO = 'scripts_kb'
TECHO = 11000          # broker._ok corta en 12.000: el JSON tiene que entrar entero, con margen
PLUGIN_CORREO = None


def _resultado(fn):
    async def ejecutar(ctx, args):
        try:
            valor = await fn(ctx, args)
        except (contrato.ContratoError, lote.LoteError, operaciones.OperacionError, catalogo.CatalogoError,
                motor.NoDisponible) as exc:
            publico = getattr(exc, "publico", None)
            return motor.resultado(motor.tapar(str(exc))[:1500], error=True,
                                   publico=motor.tapar(publico) if publico else None)
        publico = valor.pop("publico", None) if isinstance(valor, dict) else None
        return motor.resultado(motor.tapar(operaciones.serializar(valor, TECHO)), publico=publico)
    return ejecutar


def _adaptador():
    """El adaptador del circuito de mail del motor (correo_motor.documento.Adaptador), armado en `activar`."""
    from bot.correo_motor import casillas, documento

    class MailDeOperacion(documento.Adaptador):
        nombre, grupo_perfil, que = "scripts_kb", GRUPO, "el mail"

        async def armar(self, ctx, args, marco):
            return operaciones.armar_mail(ctx, args, marco, documento, casillas)

        def titulo(self, p):
            return f"mail de «{p['extra'].get('operacion', '')}»"

        def notas(self, p):
            return [casillas.describir_copia(p.get("login", ""), p["extra"].get("pais", ""))]

    return MailDeOperacion()


async def _mail(ctx, args):
    from bot.correo_motor import documento
    if PLUGIN_CORREO is None:
        raise operaciones.OperacionError("El mail de una operación no está disponible en este bot.")
    try:
        return await documento.preparar(ctx, _ADAPTADOR, PLUGIN_CORREO, args)
    except documento.DocumentoMailError as exc:
        raise operaciones.OperacionError(str(exc)) from None


_ADAPTADOR = None


def _activar():
    """Dentro del cargador del motor: registra el plugin de correo (vuelve a cargarse por nombre tras un reinicio), la sala
    personal de lotes si la configuración la pide, y avisa las operaciones del catálogo que estas herramientas rechazan."""
    global _ADAPTADOR, PLUGIN_CORREO
    from bot.correo_motor import documento
    _ADAPTADOR = _adaptador()
    PLUGIN_CORREO = documento.registrar(_ADAPTADOR, __name__)
    sala.activar()
    try:
        for nombre, motivo in catalogo.invalidas(motor.catalogo()):
            log.warning("scripts_kb: la operación %s del catálogo no corre por estas herramientas: %s", nombre, motivo)
    except Exception:      # noqa: BLE001 - el aviso no impide cargar
        log.exception("scripts_kb: no pude revisar el catálogo")


_ARGS = {'repo': str, 'script': str, 'args': list}
_OPERACION = {'operacion': str, 'args': list}
UNICO_OK = (' La tarjeta es el único OK: no le pidas a la persona que confirme en el chat antes de llamarla.')

PLUGINS = (
    plugins.Plugin(nombre='scripts_kb', grupo=GRUPO, prefijo='script_', funcion=FUNCION, activar=_activar,
        servicios=(fondo.servicio,),
        tools=(
        plugins.Tool('script_ensayar', 'Correr un script del KB (bajo apps/ de un repo tuyo) en modo ensayo o lectura, '
                     'con tu identidad. Qué script y con qué argumentos lo dice el workflow (el verbo primero, si el script '
                     'lo tiene). No aplica cambios ni pide OK. Lo que muestra el ensayo sale en la tarjeta de su aplicación.',
                     _ARGS, _resultado(ejecutor.ensayar), lee_privado=True),
        plugins.Tool('script_aplicar', 'El camino para escribir con un script ya ensayado: los MISMOS repo, script y '
                     'args del ensayo. El flag de aplicar y la huella del ensayo los agrega la herramienta: no los '
                     'escribas. La tarjeta muestra lo que mostró el ensayo y la persona la confirma ahí.' + UNICO_OK,
                     _ARGS, _resultado(ejecutor.aplicar), escribe=True, con_huella=True, lee_privado=True,
                     huella=ejecutor.huella, resumen=ejecutor.resumen),
        plugins.Tool('script_lote', 'Llevar un lote de archivos del chat (fotos o PDF) a una operación del catálogo que '
                     'recibe lotes, en ensayo (no pide OK). Qué operación corresponde lo dice el workflow; el efecto '
                     'lo aplica después la operación de escritura, con su única tarjeta.',
                     {'lote_id': str, 'operacion': str, 'args': list}, _resultado(operaciones.lote_a_script),
                     lee_privado=True),
        plugins.Tool('script_pdf', 'Adjuntar en este chat privado el PDF que arma una operación del catálogo que '
                     'entrega un PDF. Qué operación y con qué argumentos lo dice el workflow. No pide OK: el PDF '
                     'queda en el chat de la persona.',
                     _OPERACION, _resultado(operaciones.pdf), lee_privado=True),
        plugins.Tool('script_mail', 'Preparar el mail que arma una operación del catálogo que entrega un mail: el script '
                     'valida y arma; el texto completo y su huella le llegan a la persona y sale solo con su OK a ese '
                     'texto, que es el único: no pidas confirmación antes de llamarla. para y cc son listas de '
                     'direcciones; pais elige la casilla de salida.',
                     {'operacion': str, 'args': list, 'para': list, 'cc': list, 'asunto': str, 'cuerpo': str,
                      'pais': str}, _resultado(_mail), oculta_input=True),
        plugins.Tool('script_operacion', 'Aplicar una o varias operaciones de ESCRITURA del catálogo (las que declaran '
                     'con qué flag se aplican; una que solo ensaya no va acá). La corrida tiene que ser la MISMA que ensayaste '
                     '(sin repetir el verbo ni los fijos que ya pone la operación), sin el flag de aplicar ni la huella: '
                     'los pone la herramienta. pasos = lista de {operacion, args}: si el pedido lleva varios actos seguidos, van todos '
                     'en UNA llamada y una sola tarjeta los muestra, cada uno con su huella.' + UNICO_OK + ' El resultado '
                     'dice cómo se corrige cada paso. Una corrección es otra llamada: se muestra de nuevo en su '
                     'tarjeta y lleva su propio OK; un «ok» escrito en el pedido de corrección no la aprueba.',
                     {'pasos': list}, _resultado(operaciones.aplicar_operacion), escribe=True, con_huella=True,
                     lee_privado=True, huella=operaciones.huella_operacion, resumen=operaciones.resumen_operacion),
    )),
)
