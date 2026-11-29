"""Escenarios de las funciones sueltas que ningún verbo alcanza con los datos del mundo común (diseño §4.4, cobertura): se
llaman directo, cada una con sus casos, y se compara lo que devuelven. Los que hablan con un servicio de verdad (el
IMAP local, Outlook) se prueban con un doble mínimo escrito acá.
"""
from .lib import SALIDA

RECONSTRUIR = SALIDA + '''
import reconstruir
r = {}
r["pct"] = [reconstruir._pct(x) for x in ("a", "ñ", "/", "€")]
r["nombre_fs"] = [reconstruir.nombre_fs(x) for x in ("Bandeja de entrada", "a/b", "CON", " borde ", "100%", "x:y|z?")]
r["ida_y_vuelta"] = [reconstruir.nombre_outlook(reconstruir.nombre_fs(x)) == x for x in ("a/b", "CON", " borde ", "ñandú")]
r["niveles"] = [reconstruir.niveles_por_texto(x) for x in ("a/b/c", "", None, "/solo/")]
r["resumen"] = [reconstruir.resumen_legible(x) for x in ("=?utf-8?B?UmV1bmnDs24=?=", "Reunion", "=?utf-8?q?a?= texto")]
r["conteo"] = reconstruir._conteo_json({("A", "B"): 3, ("A",): 1})
e = {"para_invalidas": ["<mailto:x@y.test>"]}
r["invalida"] = [reconstruir._direccion_invalida_original(e, {"a@b.test"}, {"a@b.test", "x@y.test"}),
                 reconstruir._direccion_invalida_original(e, {"a@b.test"}, {"a@b.test", "z@w.test"}),
                 reconstruir._direccion_invalida_original({}, set(), set())]
resultado = r
'''

IMAP_LOCAL = SALIDA + '''
from comun import imap_local
class Falso:
    def __init__(self, listas=None, estado=("OK", [b'"X" (MESSAGES 7)'])):
        self.listas, self.estado = listas or {}, estado
    def list(self, d, p):
        return self.listas.get("list", ("OK", [b'(\\\\HasNoChildren) "/" "Regenerado/uno"', None]))
    def lsub(self, d, p):
        return self.listas.get("lsub", ("OK", [b'(\\\\HasNoChildren) "/" "Regenerado"']))
    def status(self, n, i):
        return self.estado
r = {}
r["q"] = [imap_local._q(x) for x in ("simple", 'con "comillas"', "con\\\\barra")]
r["sin_comillas"] = [imap_local._sin_comillas(x) for x in ('"a\\\\"b"', "  x  ", '"', "")]
r["codificada"] = [imap_local.es_palabra_codificada(x) for x in ("=?utf-8?B?SG9sYQ==?=", "=?utf-8?q?a?= =?utf-8?q?b?=", "hola", "", None)]
r["ical"] = [imap_local._escape_ical("a;b,c\\\\d\\nsalto"), [imap_local._plegar_ical(("x" * 160).encode(), b"\\r\\n"),
             imap_local._plegar_ical(("é" * 80).encode("utf-8"), b"\\n")]]
r["cabecera"] = imap_local._cabecera_parte([b"Content-Type: text/calendar; charset=utf-8", b"Content-Transfer-Encoding: Base64"])
r["conf"] = [imap_local.conf_normalizada("# c\\r\\n  a  \\r\\n\\r\\nb\\n"), imap_local.conf_normalizada(None)]
r["desde_imap"] = [intento(imap_local.nombre_desde_imap, x) for x in ("a=2Fb", "plano", "a=zz", "=C3")]
r["raiz"] = [intento(imap_local._validar_raiz, x) for x in ("Regenerado", "INBOX", "a/b", "", "x*")]
r["contar"] = [intento(imap_local.contar, Falso(), "X"), intento(imap_local.contar, Falso(estado=("NO", [None])), "X")]
r["listar"] = [intento(imap_local.listar, Falso(), "Regenerado*"), intento(imap_local.listar, Falso(), "Regenerado", True),
               intento(imap_local.listar, Falso(listas={"list": ("NO", [])}), "x")]
r["separador"] = [intento(imap_local.separador, Falso(listas={"list": ("OK", [b'(\\\\Noselect) "/" ""'])})),
                  intento(imap_local.separador, Falso(listas={"list": ("NO", [])}))]
resultado = r
'''

OUTLOOK_REGEN = SALIDA + '''
import os
from comun import outlook_regen
def pst(nombre, version, magia=b"!BDN"):
    ruta = os.path.join(mundo, nombre)
    open(ruta, "wb").write(magia + b"\\0" * 6 + version.to_bytes(2, "little") + b"\\0" * 20)
    return ruta
r = {}
r["version"] = [intento(outlook_regen.version_pst, pst("a.pst", 23)), intento(outlook_regen.version_pst, pst("b.pst", 14)),
                intento(outlook_regen.version_pst, pst("c.pst", 23, b"XXXX")), intento(outlook_regen.version_pst, os.path.join(mundo, "no.pst"))]
r["unicode"] = [intento(outlook_regen.exigir_pst_unicode, pst("d.pst", 23)), intento(outlook_regen.exigir_pst_unicode, pst("e.pst", 15))]
esperado = {("Bandeja de entrada",): 3, ("Enviados",): 0, ("Falta",): 2}
obtenido = {("Bandeja de entrada",): {"n": 3, "por_defecto": False}, ("Enviados",): {"n": 0, "por_defecto": True},
            ("Sobra",): {"n": 1, "por_defecto": False}, ("Elementos eliminados",): {"n": 0, "por_defecto": True},
            ("Extra por defecto",): {"n": 0, "por_defecto": True}}
r["conteo"] = intento(outlook_regen.comparar_conteo, obtenido, esperado)
resultado = r
'''

VARIAS = SALIDA + '''
import email, email.policy, errno, os, sqlite3, stat, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__import__("ingerir").__file__)), "parser"))
import ingerir, pst_copiar, reemplazar, rtf_cuerpo, vistas, consulta
r = {}
r["err"] = [ingerir._err(OSError(errno.ENOENT, "x")), ingerir._err(OSError(9999, "y")), ingerir._err(PermissionError(errno.EACCES, "z"))]
msg = email.message_from_bytes(b"From: a@b.test\\nContent-Type: multipart/mixed; boundary=XX\\n\\n--XX\\nContent-Type: text/plain\\n\\nuno\\n--XX\\n"
                               b"Content-Type: text/calendar\\n\\nBEGIN:VCALENDAR\\n--XX\\nContent-Type: message/rfc822\\n\\nFrom: c@d.test\\n\\ndentro\\n--XX--\\n",
                               policy=email.policy.compat32)
r["hojas"] = reemplazar._hojas(msg)
con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE mensajes (" + ", ".join(vistas.COLUMNAS) + ")")
for i in (2, 1, 3):
    con.execute("INSERT INTO mensajes (" + ", ".join(vistas.COLUMNAS) + ") VALUES (" + ", ".join("?" * len(vistas.COLUMNAS)) + ")",
                ["k%d" % i] + ["v%d" % i] * (len(vistas.COLUMNAS) - 1))
r["huella_filas"] = vistas._huella_filas_sql(con)
con.close()
archivo = os.path.join(mundo, "dato.bin")
open(archivo, "wb").write(b"abc" * 1000)
r["sha"] = vistas._sha256_archivo(archivo)
carpeta = os.path.join(mundo, "solo_lectura")
os.makedirs(os.path.join(carpeta, "sub"))
interno = os.path.join(carpeta, "sub", "x.txt")
open(interno, "w").write("x")
os.chmod(interno, stat.S_IREAD)
pst_copiar._borrar_carpeta(carpeta)
r["borrada"] = not os.path.exists(carpeta)
r["conservado"] = rtf_cuerpo._rtf_conservado(rtf_cuerpo._TIPO_RTF + b"Content-Transfer-Encoding: base64\\n\\nAAAA\\n")
grande = {"desde": "2026-01-01", "hasta": "2026-01-15", "casillas_fuente": ["a@b.test"], "lotes": ["L%03d" % i for i in range(40)]}
r["compacta"] = [consulta._compactar_cobertura({"estado": "ok", "cobertura": dict(grande)}),
                 consulta._compactar_cobertura({"estado": "ok", "cobertura": None}), consulta._compactar_cobertura({"estado": "ok"})]
resultado = r
'''

ESCENARIOS = [
    {"id": "reconstruir.funciones sueltas", "modulo": "reconstruir", "clase": "codigo", "mundo": "padron_solo",
     "codigo": RECONSTRUIR, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "imap_local.funciones sueltas", "modulo": "imap_local", "clase": "codigo", "mundo": "padron_solo",
     "codigo": IMAP_LOCAL, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "outlook_regen.funciones sueltas", "modulo": "outlook_regen", "clase": "codigo", "mundo": "padron_solo",
     "codigo": OUTLOOK_REGEN, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "varios.funciones sueltas", "modulo": "ingerir", "clase": "codigo", "mundo": "padron_solo",
     "codigo": VARIAS, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
]
