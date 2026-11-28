# -*- coding: utf-8 -*-
"""ventana.py - abrir la ventana de un item de Outlook SIN dejar el proceso colgado.

`Item.Display()` puede NO VOLVER NUNCA: si Outlook levanta un dialogo modal -el tipico "Descarga
automatica de imagenes" al responder un hilo con imagenes remotas, un aviso de seguridad, un
inspector que no termina de abrir- la llamada COM se queda esperando a que alguien lo cierre. El
proceso entonces queda vivo para siempre: sin ventana, sin CPU, invisible en la barra de tareas.

Y no le arruina el dia solo a quien lo lanzo: un proceso vivo mantiene abierto su DIRECTORIO DE
TRABAJO, que en las herramientas esta DENTRO del workspace. Dos de estos zombis bloquearon una
mudanza del workspace al perfil del usuario con un "Acceso denegado" que no se parecia en nada a
su causa: Windows no renombra un directorio que algun proceso tiene como CWD.

Regla de la casa: para cuando se muestra la ventana, el item YA se guardo (`Save()`/`Send()` ocurrio
antes: persistir ANTES de mostrar). La ventana es comodidad, no el resultado:
ningun proceso puede quedar rehen de ella.
"""
import os
import sys
import threading

# Generoso a proposito: un Outlook frio tarda en abrir el inspector, y matar una ventana que estaba
# por aparecer es peor UX que esperar unos segundos de mas.
TIMEOUT_DEFAULT = 25


def mostrar(item, aviso="El item ya esta guardado en Outlook: abrilo desde ahi.",
            timeout=TIMEOUT_DEFAULT, codigo=0):
    """`item.Display(False)` con watchdog. Devuelve True si la ventana abrio dentro del plazo.

    Si no abre, avisa por stderr y TERMINA EL PROCESO con `os._exit(codigo)`: no `sys.exit`, porque ese
    esperaria al hilo COM trabado, que es justo el que no vuelve. Nada se pierde -- lo que importaba
    ya esta guardado y lo que el caller iba a devolver se reemplaza por `aviso`. `codigo` es 0 para los
    comandos que ya guardaron (como siempre); `abrir`, que no guarda nada, pide 1: no abrir es su falla.
    """
    listo = threading.Event()

    def _watchdog():
        if not listo.wait(timeout):
            print(f"[handle] Outlook no respondio en {timeout}s (un dialogo modal abierto?). {aviso}",
                  file=sys.stderr)
            sys.stderr.flush()
            os._exit(codigo)

    threading.Thread(target=_watchdog, daemon=True).start()
    item.Display(False)
    listo.set()
    return True
