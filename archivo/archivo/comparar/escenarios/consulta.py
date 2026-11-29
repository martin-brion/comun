"""Escenarios de `consulta` y `consultar` (diseño §4.4): `buscar`, `leer` y `cobertura` sobre el store que dejó la cadena.

Quien consulta es la identidad en curso (`USERNAME`). Gerencia abre `_indice/reservado`; una persona abre `_indice/colectivo`
y su vista; con las fuentes que niegan (`dobles.denegar`) sale `access_denied`. Las funciones de `consulta` también se
llaman directo, con las fuentes que abren y las que niegan.
"""
from .. import casos
from .ingesta_viva import _paso

CODIGO = '''
import os, sys
import consultar
dobles.denegar(%(niega)r)
sys.argv = ["consultar.py", "--raiz", os.path.join(mundo, "store")] + %(argv)r
sys.exit(consultar.main())
'''
CODIGO_LEER = '''
import os, sqlite3, sys
import consultar
con = sqlite3.connect(os.path.join(mundo, "store", "_log", "registro.sqlite"))
clave = con.execute("SELECT clave FROM mensajes ORDER BY clave LIMIT 1").fetchone()[0]
con.close()
dobles.denegar(%(niega)r)
sys.argv = ["consultar.py", "--raiz", os.path.join(mundo, "store"), "leer", clave]
sys.exit(consultar.main())
'''
CODIGO_FUNCIONES = '''
import os
import consulta
raiz = os.path.join(mundo, "store")
r = {}
r["uri_unc"] = consulta._uri_sqlite_ro("\\\\\\\\servidor\\\\share\\\\a b\\\\x.sqlite")
r["fts"] = [consulta._consulta_fts(q) for q in ("", "reunion equipo", 'con "comillas" y -guion', "a*")]
r["tope"] = [consulta._tope_hasta(h) for h in (None, "2026-01-10", "2026-01-10T12:00:00")]
r["fuentes_gerencia"] = [e for e, _c, _cur in consulta.resolver_fuentes(raiz, "ANA")]
dobles.denegar(["store/_indice/reservado*"])
r["fuentes_persona"] = [e for e, _c, _cur in consulta.resolver_fuentes(raiz, "DAN")]
r["buscar_persona"] = consulta.huella(consulta.buscar("equipo", raiz=raiz, sam="DAN", recortar=False))
r["buscar_vacio"] = consulta.huella(consulta.buscar("", clase="boletin", limite=3, raiz=raiz, sam="DAN", recortar=False))
r["cobertura"] = consulta.cobertura(raiz=raiz, sam="DAN")
r["leer_inexistente"] = consulta.leer("f" * 64, raiz=raiz, sam="DAN")
dobles.denegar(["store/_indice/colectivo*", "store/_vistas*"])
r["sin_fuentes"] = consulta.buscar("equipo", raiz=raiz, sam="DAN")
r["mi_sam"] = consulta.mi_sam()
resultado = r
'''


def _c(*argv, niega=()):
    return _paso(CODIGO % {"niega": list(niega), "argv": list(argv)})


PERSONA = ("store/_indice/reservado*",)
NADIE = ("store/_indice/reservado*", "store/_indice/colectivo*", "store/_vistas*")

ESCENARIOS = [
    {"id": "consultar.buscar como gerencia", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("buscar", "equipo")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"estado\": \"ok\""}, {"linea": "indice_reservado"}]}},
    {"id": "consultar.buscar con filtros", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("buscar", "reunion", "--desde", "2026-01-01", "--hasta", "2026-01-31",
                                    "--de", "dan@ejemplo.test", "--para", "eva", "--clase", "negocio", "--limite", "5")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"estado\": \"ok\""}]}},
    {"id": "consultar.buscar solo con filtros", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("buscar", "--clase", "boletin")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"estado\": \"ok\""}]}},
    {"id": "consultar.buscar con huella", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("buscar", "equipo", "--huella")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "claves_sha256"}]}},
    {"id": "consultar.buscar como una persona", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "entorno": {"USERNAME": "DAN"},
     "pasos": casos.cadena_store(_c("buscar", "equipo", niega=PERSONA)),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "vista_propia"}]}},
    {"id": "consultar.buscar sin ninguna fuente", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "entorno": {"USERNAME": "DAN"},
     "pasos": casos.cadena_store(_c("buscar", "equipo", niega=NADIE)),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "access_denied"}]}},
    {"id": "consultar.leer", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_paso(CODIGO_LEER % {"niega": []})),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"estado\": \"ok\""}]}},
    {"id": "consultar.leer un mensaje que no esta", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("leer", "no-existe@ejemplo.test")),
     "espera": {"salida": [0, 0, 1], "efecto": [{"linea": "\"estado\""}]}},
    {"id": "consultar.cobertura", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": casos.cadena_store(_c("cobertura")),
     "espera": {"salida": [0, 0, 0], "efecto": [{"linea": "\"desde\""}]}},
    {"id": "consultar.sin store publicado", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta",
     "pasos": [_c("buscar", "equipo")],
     "espera": {"salida": [1], "efecto": [{"linea": "access_denied"}]}},
    {"id": "consulta.funciones", "modulo": "consulta", "clase": "cadena", "mundo": "ingesta", "entorno": {"USERNAME": "DAN"},
     "pasos": casos.cadena_store(_paso(CODIGO_FUNCIONES)),
     "espera": {"salida": [0, 0, 0], "efecto": [{"resultado": True}]}},
    {"id": "consultar.ayuda", "modulo": "consulta", "clase": "codigo", "mundo": "ingesta",
     "codigo": "import sys\nimport consultar\nsys.argv = ['consultar.py', '--help']\nresultado = consultar.main()\n",
     "espera": {"salida": 0, "efecto": [{"linea": "usage:"}]}},
]
