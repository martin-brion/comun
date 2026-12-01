"""Escenarios de `aviso` (diseño §4.4): `decidir`, `sanear`, `cola`, `armar`, `vigia_sano` y `main` con el envío doble.

Corre el script del servidor (`bin/alerta.py`): `servidor` va primero en `sys.path`, como en la VM. El correo sale por el
SMTP de juguete (anota remitente, destinatarios, asunto y cuerpo) y la credencial sale del entorno.
"""

ENV = {"MAIL_ARCHIVO_AR_USER": "archivo@ejemplo.test", "MAIL_ARCHIVO_AR_PASS": "clave-smtp-de-prueba"}
SERVIDOR = {"servidor": True, "entorno": ENV}

LOG = ("2026-01-15 03:00:01 inicio de la corrida\n"
       "2026-01-15 03:00:09 FALLO clamd no responde en 127.0.0.1:3310 tras esperar 180 s\n"
       "\n"
       "traza para ana@ejemplo.test con caracteres raros: ✓ é <b>marca</b> {llaves}\n"
       + "linea larga " * 40 + "\n"
       "2026-01-15 03:00:15 FALLO la captura de archivo@ejemplo.test\n")

CODIGO_PURAS = '''
import json, os, time
import alerta
r = {}
r["sanear"] = [alerta.sanear(x) for x in ("de ana@ejemplo.test a otra@x.test", "caracteres <b>{raros}</b>\\n\\ty", "x" * 500)]
r["sanear_corto"] = alerta.sanear("abcdefghij" * 5, largo=12)
r["decidir"] = [alerta.decidir(1000, True, None), alerta.decidir(1000, False, None),
                alerta.decidir(1000, False, {"ultimo_aviso": 900}), alerta.decidir(100000, False, {"ultimo_aviso": 900}),
                alerta.decidir(1000, False, {"ultimo_aviso": "ayer"})]
os.makedirs(os.path.join(mundo, "logs"), exist_ok=True)
log = os.path.join(mundo, "logs", "correr.log")
open(log, "w", encoding="utf-8").write(%(log)r)
r["cola"] = [alerta.cola(log, 3), len(alerta.cola(log)), alerta.cola(os.path.join(mundo, "no-existe.log"))]
vigia = os.path.join(mundo, "vigia")
r["vigia_no_instalado"] = alerta.vigia_sano(1000, base=vigia)
os.makedirs(os.path.join(vigia, "bin"))
open(os.path.join(vigia, "bin", "vigia.py"), "w").write("# vigia\\n")
r["vigia_timer_apagado"] = alerta.vigia_sano(1000, base=vigia, timer_activo=lambda: False)
r["vigia_sin_estado"] = alerta.vigia_sano(1000, base=vigia, timer_activo=lambda: True)
json.dump({"ultima_corrida": 900}, open(os.path.join(vigia, "estado.json"), "w"))
r["vigia_sano"] = alerta.vigia_sano(1000, base=vigia, timer_activo=lambda: True)
r["vigia_viejo"] = alerta.vigia_sano(900 + 3 * 3600, base=vigia, timer_activo=lambda: True)
r["armar"] = [alerta.armar("el vigía no está instalado", ["linea uno", "linea dos"], 1768478400),
              alerta.armar("otro motivo", [], 1768478400)]
r["timer"] = alerta._timer_activo()
resultado = r
''' % {"log": LOG}

CODIGO_MAIN = '''
import json, os
import alerta
vigia = os.path.join(mundo, "vigia")
os.makedirs(os.path.join(vigia, "bin"), exist_ok=True)
open(os.path.join(vigia, "bin", "vigia.py"), "w").write("# vigia\\n")
estado = os.path.join(mundo, "alerta_estado.json")
%(antes)s
enviados = []
def enviar(asunto, cuerpo, u, p):
    enviados.append([asunto, cuerpo.count(chr(10)), u, bool(p)])
def sano(ahora):
    return alerta.vigia_sano(ahora, base=vigia, timer_activo=lambda: %(timer)s)
codigo = alerta.main(ahora=1768478400, enviar=enviar, sano_fn=sano, estado=estado)
resultado = {"codigo": codigo, "enviados": enviados,
             "estado": json.load(open(estado)) if os.path.exists(estado) else None}
'''


def _main(antes="pass", timer=False):
    return CODIGO_MAIN % {"antes": antes, "timer": timer}


ESCENARIOS = [
    {"id": "aviso.funciones", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "dobles": {"programas": {"systemctl": [{"rc": 0, "salida": "active\n"}]}},
     "codigo": CODIGO_PURAS, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "aviso.main avisa", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "codigo": _main(),
     "espera": {"salida": 0, "efecto": [{"resultado": True}, {"archivo": "alerta_estado.json"}, {"linea": "mandada a"}]}},
    {"id": "aviso.main con el vigia sano", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "codigo": _main(antes="import time\njson.dump({'ultima_corrida': 1768478400 - 600}, open(os.path.join(vigia, 'estado.json'), 'w'))",
                     timer=True),
     "espera": {"salida": 0, "efecto": [{"linea": "avisa el vigía"}]}},
    {"id": "aviso.main ya aviso hoy", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "codigo": _main(antes="json.dump({'ultimo_aviso': 1768478400 - 3600}, open(estado, 'w'))"),
     "espera": {"salida": 0, "efecto": [{"linea": "el aviso de hoy ya salió"}]}},
    {"id": "aviso.main sin credenciales", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]},
     "servidor": True, "codigo": _main(),
     "espera": {"salida": 1, "efecto": [{"linea": "sin MAIL_ARCHIVO_AR_*"}]}},
    {"id": "aviso.mandar por SMTP", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "codigo": "import alerta\nalerta.mandar('asunto de prueba', 'cuerpo de prueba\\n', 'archivo@ejemplo.test', 'clave')\n",
     "espera": {"salida": 0, "efecto": [{"llamada": "smtp.enviar"}]}},
    {"id": "aviso.mandar con el SMTP caido", "modulo": "aviso", "clase": "codigo", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "dobles": {"smtp": {"falla": True}},
     "codigo": "import alerta\nalerta.mandar('asunto de prueba', 'cuerpo de prueba\\n', 'archivo@ejemplo.test', 'clave')\n",
     "espera": {"salida": 1, "efecto": [{"error": "ConnectionRefusedError"}]}},
    {"id": "aviso.script", "modulo": "aviso", "mundo": {"carpetas": ["logs"]}, **SERVIDOR,
     "script": "../../server/correo-archivo/bin/alerta", "argv": [],
     "dobles": {"programas": {"systemctl": [{"rc": 3, "salida": "inactive\n"}]}},
     "espera": {"salida": 0, "efecto": [{"llamada": "smtp.enviar"}, {"linea": "alerta: mandada a"}]}},
]
