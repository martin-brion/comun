"""Escenarios de lo que el núcleo ofrece como biblioteca (diseño §4.4, «`modelo`, `headers`: `lib`»): cada función
pública sobre los vectores del mundo (el padrón común, mensajes inventados, un store armado en el momento).

Todo corre dentro del hijo con `codigo`: se llama a la función y se guarda lo que devuelve (en JSON, con un tipo que no
se puede guardar reducido a su nombre).
"""

SALIDA = '''
def S(x):
    """Lo que devuelve una función, en una forma que se guarda y se compara."""
    if isinstance(x, (str, int, float, bool, type(None))):
        return x
    if isinstance(x, (list, tuple)):
        return [S(i) for i in x]
    if isinstance(x, (set, frozenset)):
        return sorted(S(i) for i in x)
    if isinstance(x, dict):
        return {str(k): S(v) for k, v in x.items() if not str(k).startswith("_")}
    return "<" + type(x).__name__ + ">"

def intento(f, *a, **k):
    try:
        return S(f(*a, **k))
    except BaseException as e:
        return "!" + type(e).__name__ + ": " + str(e)[:200]
'''

MODELO = SALIDA + '''
import json, os
from comun import modelo
p = modelo.cargar_padron(os.path.join(mundo, "padron_correo.json"))
r = {}
r["roles"] = {rol: modelo.identidades_con_rol(rol, p) for rol in ("socio", "mm")}
r["identidad"] = {d: intento(modelo.identidad_de, d, p) for d in (
    "ana@ejemplo.test", "Beatriz <BEA@Ejemplo.Test>", "agente@ejemplo.test", "avisos@ejemplo.test", "todos@ejemplo.test",
    "sinmiembros@ejemplo.test", "nadie@ejemplo.test", "julio.antiguo@ejemplo.test", "x@cliente.test", "sin-arroba", "")}
r["cadena"] = {s: intento(modelo.cadena, s, p) for s in ("ANA", "BEA", "DAN", "GIO", "HUG", "JUL", "ZZZ", "DL-TODOS",
                                                           "DL-SINMIEMBROS", "DL-NO-EXISTE")}
casos = {
    "interno": dict(de="dan@ejemplo.test", para=["eva@ejemplo.test"], dueno="dan@ejemplo.test"),
    "externo": dict(de="dan@ejemplo.test", para=["x@cliente.test"], dueno="dan@ejemplo.test"),
    "gestion": dict(de="bea@ejemplo.test", para=["ana@ejemplo.test", "car@ejemplo.test"], dueno="ana@ejemplo.test"),
    "desconocido": dict(de="nuevo@ejemplo.test", para=["dan@ejemplo.test"], dueno="dan@ejemplo.test"),
    "sistema": dict(de="avisos@ejemplo.test", para=["dan@ejemplo.test"], dueno="dan@ejemplo.test"),
    "con_cc_y_marca": dict(de="ana@ejemplo.test", para=["x@cliente.test"], cc=["gio@ejemplo.test"], dueno="ana@ejemplo.test",
                           marcas=[{"para": ["otro@cliente.test"], "cco": ["fer@ejemplo.test"], "sensitivity": 2,
                                    "de": "ana@ejemplo.test"}]),
    "marca_externa": dict(de="x@cliente.test", para=["dan@ejemplo.test"], dueno="dan@ejemplo.test",
                          marcas=[{"sensitivity": 3, "de": "x@cliente.test"}]),
    "sensible": dict(de="bea@ejemplo.test", para=["asesor@contable.test"], dueno="bea@ejemplo.test"),
}
r["participantes"], r["valvula"], r["area"] = {}, {}, {}
for nombre, c in casos.items():
    part = modelo.participantes(padron=p, **c)
    es_v = modelo.valvula(padron=p, dominios_sensibles=["contable.test"], **c)
    r["participantes"][nombre], r["valvula"][nombre] = S(part), es_v
    r["area"][nombre] = modelo.area(part, es_v, p)
r["bucket"] = [modelo.bucket_id("colectivo", ["DAN", "EVA"]), modelo.bucket_id("colectivo", ["EVA", "DAN", "DAN"]),
               modelo.bucket_id("reservado", [])]
r["grupos"] = [modelo.grupos_de_bucket(i, p) for i in (["ANA", "BEA"], ["DAN", "DL-TODOS"], [])]
r["miembros"] = {f"{i}|{s}": modelo.miembros_grupo(i, s, p) for i in ("DAN", "GIO", "HUG", "DL-TODOS", "DL-SINMIEMBROS")
                 for s in (True, False)}
filas = {"ok": {"area": "colectivo", "bucket": "", "identidades": ["DAN"], "archivo": ""}}
b = modelo.bucket_id("colectivo", ["DAN"])
clave = "ab" + "c" * 62
buenas = {"area": "colectivo", "bucket": b, "identidades": ["DAN"], "archivo": "store\\\\colectivo\\\\%s\\\\ab\\\\%s.eml" % (b, clave)}
r["fila"] = {"buena": modelo.incoherencia_de_fila(clave, buenas),
             "fuera": modelo.incoherencia_de_fila(clave, dict(buenas, archivo="otro\\\\sitio.eml")),
             "reparto": modelo.incoherencia_de_fila("zz" + "c" * 62, buenas),
             "area": modelo.incoherencia_de_fila(clave, dict(buenas, area="reservado")),
             "bucket": modelo.incoherencia_de_fila(clave, dict(buenas, bucket="otro")),
             "carpeta": modelo.incoherencia_de_fila(clave, dict(buenas, identidades=["EVA"])),
             "ubicacion": [modelo.ubicacion_de_fila(buenas["archivo"]), modelo.ubicacion_de_fila(buenas["archivo"].replace("\\\\", "/")),
                           modelo.ubicacion_de_fila("a\\\\b"), modelo.ubicacion_de_fila(None)]}
crudo = json.load(open(os.path.join(mundo, "padron_correo.json"), encoding="utf-8"))
r["hash"] = modelo.hash_padron(crudo) == crudo["hash"]
r["verificar"] = [intento(modelo.verificar_padron, dict(crudo, hash="mal")),
                  intento(lambda: sorted(modelo.verificar_padron(crudo)["_personas"]))]
for nombre in ("sam_duplicado", "lista_duplicada", "casilla_compartida", "externa_propia", "sistema_propia"):
    r["roto_" + nombre] = intento(modelo.cargar_padron, os.path.join(mundo, "rotos", nombre + ".json"))
r["sin_indexar"] = intento(modelo.identidad_de, "ana@ejemplo.test", crudo)
resultado = r
'''

CORREOS = '''
SIMPLE = (b"From: Ana Ejemplo <ana@ejemplo.test>\\nTo: dan@ejemplo.test, Eva <EVA@ejemplo.test>\\nCc: gio@ejemplo.test\\n"
          b"Subject: =?utf-8?q?Reuni=C3=B3n_de_equipo?=\\nMessage-ID: < abc@ejemplo.test >\\nSensitivity: Private\\n"
          b"X-Spam-Status: Yes, score=7.5 required=5.0\\nX-Rspamd-Score: 3.25\\nMIME-Version: 1.0\\n"
          b"Content-Type: text/plain; charset=utf-8\\n\\ncuerpo del mensaje\\n")
HTML = (b"From: bea@ejemplo.test\\nTo: dan@ejemplo.test\\nSubject: html\\nList-Unsubscribe: <mailto:baja@ejemplo.test>\\n"
        b"X-Spamd-Result: default: False [1.50 / 15.00];\\nmsip_labels: etiqueta\\nMIME-Version: 1.0\\n"
        b"Content-Type: text/html; charset=utf-8\\n\\n<html><body><p>Hola <b>mundo</b></p><script>x</script>"
        b"<table><tr><td>uno</td><td>dos</td></tr></table><br>fin &amp; &nbsp;</body></html>\\n")
MIXTO = (b"From: eva@ejemplo.test\\nTo: dan@ejemplo.test\\nSubject: con adjuntos\\nPrecedence: bulk\\nMIME-Version: 1.0\\n"
         b"Content-Type: multipart/mixed; boundary=\\"=_m\\"\\n\\n--=_m\\nContent-Type: multipart/alternative; boundary=\\"=_a\\"\\n\\n"
         b"--=_a\\nContent-Type: text/plain; charset=utf-8\\n\\nversion plana\\n--=_a\\nContent-Type: text/html; charset=utf-8\\n\\n"
         b"<p>version html</p>\\n--=_a--\\n--=_m\\nContent-Type: application/pdf; name=\\"informe.pdf\\"\\n"
         b"Content-Transfer-Encoding: base64\\nContent-Disposition: attachment; filename=\\"informe.pdf\\"\\n\\nJVBERi0xLjQK\\n"
         b"--=_m\\nContent-Type: application/pkcs7-mime; name=\\"smime.p7m\\"\\n\\nAAAA\\n"
         b"--=_m\\nContent-Type: text/calendar; method=REQUEST\\n\\nBEGIN:VCALENDAR\\nBEGIN:VEVENT\\nSUMMARY:Reunion\\nDTSTAMP:20260115T100000Z\\n"
         b"END:VEVENT\\nEND:VCALENDAR\\n"
         b"--=_m\\nContent-Type: message/rfc822\\n\\n>From \\"x\\" Thu Jan 1 00:00:00 1970\\nFrom: gio@ejemplo.test\\nTo: fer@ejemplo.test\\n"
         b"Subject: reenviado\\nContent-Type: text/plain\\n\\ncuerpo reenviado\\n"
         b"--=_m--\\n")
ROTO = (b"From: <roto\\nTo: a@@b, , dan@ejemplo.test;eva@ejemplo.test\\nCc: 'x'@ejemplo.test\\nSubject: =?utf-8?q?mal=ZZ?=\\n"
        b"Date: no es una fecha\\n\\nsin tipo\\n")
'''

HEADERS = SALIDA + CORREOS + '''
import email, email.policy
from comun import headers
M = {n: email.message_from_bytes(d, policy=email.policy.compat32) for n, d in
     (("simple", SIMPLE), ("html", HTML), ("mixto", MIXTO), ("roto", ROTO))}
r = {}
for n, msg in M.items():
    r[n] = {
        "valores": [headers.valor_header(msg, c) for c in ("Subject", "From", "Message-ID", "Date", "No-Existe")],
        "decodificar": headers.decodificar(msg.get("Subject")),
        "como_cliente": intento(headers.decodificar_como_cliente, msg.get("Subject")),
        "invalidos": [intento(headers.segmentos_invalidos, msg, c) for c in ("To", "Cc", "From")],
        "direcciones": [intento(headers.direcciones, msg, c) for c in ("To", "Cc", "Bcc")],
        "remitente": headers.remitente(msg),
        "sensibilidad": headers.sensitivity_de_header(msg),
        "purview": headers.tiene_etiqueta_purview(msg),
        "boletin": [headers.es_boletin(msg), headers.es_boletin(msg, ("nada",))],
        "spam": [headers.puntaje_spamassassin(msg), headers.puntaje_rspamd(msg)],
        "cuerpo": headers.cuerpo_texto(msg), "cuerpo_corto": headers.cuerpo_texto(msg, 5),
        "propio": headers.texto_cuerpo_propio(msg),
        "partes": [p.get_content_type() for p in headers.partes_propias(msg)],
        "embebidos": len(headers.mensajes_adjuntos(msg)),
        "adjuntos": [headers.adjuntos(msg), headers.adjuntos(msg, con_sha256=True)],
        "calendario": [intento(headers.resumenes_calendario, msg), intento(headers.valores_evento_calendario, msg, "SUMMARY")],
    }
    r[n]["cifrado"] = headers.mensaje_cifrado(msg, headers.adjuntos(msg))
r["texto"] = {t: headers.direcciones_de_texto(t) for t in ("a@b.test, <c@d.test>", "Nombre <E@F.TEST>; g@h", "sin direcciones", "")}
r["normalizada"] = [headers.direccion_normalizada(v) for v in ("Ana <ANA@Ejemplo.Test>", "x", "", None, "<a@b.test>")]
r["message_id"] = [headers.normalizar_message_id(v) for v in ("< abc@x.test >", "abc@x.test", "<>", "", None, "<a\\n b@x>")]
r["html"] = [headers.html_a_texto(h) for h in ("<p>uno</p><p>dos</p>", "<b>sin cerrar", "&amp;&lt;&#233;", None, "<style>a{}</style>x")]
resultado = r
'''

NUCLEO = SALIDA + '''
import json, os, sqlite3
from comun import antivirus, bitacora, lock_store, metadatos, rutas, store_fs
r = {}
# --- store_fs y rutas
r["relativa"] = [store_fs.relativa("store", "colectivo", "x"), store_fs.relativa("\\\\a\\\\", "/b/", "")]
r["partes"] = [intento(store_fs.partes_de, x) for x in ("store\\\\a\\\\b", "store/a/b", "C:\\\\x", "a\\\\..\\\\b", "\\\\\\\\srv\\\\x", "")]
raiz = os.path.join(mundo, "store")
r["en_raiz"] = [os.path.relpath(str(store_fs.en_raiz(raiz, "store\\\\a\\\\b.eml")), mundo).replace(os.sep, "/"),
                intento(store_fs.en_raiz, raiz, "..\\\\x")]
mounts = ("srv:/c /mnt/correo cifs rw 0 0\\n//srv/c\\\\040d /mnt/correo\\\\040archivado smb3 rw 0 0\\ntmpfs /tmp tmpfs rw 0 0\\n"
          "corto\\n")
r["montaje"] = [store_fs.montaje_cifs("/mnt/correo/x", mounts), store_fs.montaje_cifs("/mnt/correo archivado", mounts),
                store_fs.montaje_cifs("/tmp/x", mounts), store_fs.montaje_cifs("/otro", mounts)]
r["unc"] = [store_fs.es_unc(x) for x in ("\\\\\\\\srv\\\\x", "//srv/x", "C:\\\\x", "x")]
r["validar"] = [store_fs.validar_raiz(x, False, mounts="") for x in ("\\\\\\\\srv\\\\x", "/mnt/x")] + [store_fs.validar_raiz("/x", True)]
r["validar_cifs"] = store_fs.validar_raiz("/mnt/correo/x", False, mounts=mounts) if os.name != "nt" else None
os.makedirs(raiz, exist_ok=True)
archivo = os.path.join(raiz, "dato.bin")
open(archivo, "wb").write(b"contenido" * 100000)
r["sha"] = store_fs.sha256_archivo(archivo)
r["remota"] = [rutas.es_remota(x) for x in ("\\\\\\\\srv\\\\share\\\\x", "//srv/share/x", raiz)]
r["larga"] = [rutas.ruta_larga("\\\\\\\\srv\\\\share\\\\x") if os.name == "nt" else "-", os.path.basename(rutas.ruta_larga(raiz))]
# --- antivirus
esc = antivirus.Escaner("127.0.0.1:3310")
r["av"] = {"disponible": esc.disponible(), "version": esc.version(), "limpio": esc.escanear(b"texto limpio"),
           "malware": esc.escanear(b"x FIRMA-DE-PRUEBA-DEL-DOBLE x"),
           "grande": esc.escanear(b"0" * (antivirus.MAX_BYTES + 1)) if False else "omitido",
           "mal_destino": [intento(antivirus.Escaner, d) for d in ("sin-puerto", "127.0.0.1:x", ":3310")]}
dobles.DOBLES["clamd"].caido = True
caido = antivirus.Escaner("127.0.0.1:3310")
r["av"]["caido"] = [caido.disponible(), intento(caido.version), intento(caido.escanear, b"x")]
# --- bitacora
con = bitacora.abrir(os.path.join(mundo, "bitacora.sqlite"))
filas = [{"archivo": "eml/INBOX/%05d.eml" % i, "carpeta": "INBOX", "bytes": 10 + i, "sha256": "%064x" % i,
          "message_id": "<m%d@ejemplo.test>" % i} for i in range(1, 4)] + [{"archivo": "eml/INBOX/00004.eml", "bytes": None}]
bitacora.registrar_lote(con, lote="L1", casilla="archivo@ejemplo.test", tar="x.tar", generado="2026-01-14T00:00:00+00:00",
                        mensajes_meta=filas, ahora="2026-01-15T12:00:00+00:00")
r["bitacora"] = {"registrado": [bitacora.lote_registrado(con, "L1"), bitacora.lote_registrado(con, "L2")],
                 "pendientes": sorted(bitacora.pendientes(con, "L1")),
                 "con_pendientes": S(bitacora.lotes_con_pendientes(con)),
                 "mids": sorted(bitacora.pendientes_message_id(con, "L1"))}
bitacora.cerrar_mensajes(con, [{"lote": "L1", "archivo": "eml/INBOX/00001.eml", "destino": "guardado", "clave": "k1",
                                "sha256_store": "s1", "meta": "completo"},
                               {"lote": "L1", "archivo": "eml/INBOX/00002.eml", "destino": "malware", "regla": "malware"}],
                         "2026-01-15T12:00:00+00:00")
r["bitacora"]["conteos"] = bitacora.conteos(con)
r["bitacora"]["elegibles"] = [e["archivo"] for e in bitacora.elegibles_purga(con, "archivo@ejemplo.test", "2026-01-16T00:00:00+00:00")]
bitacora.marcar_purgado(con, "archivo@ejemplo.test", ["%064x" % 1], "2026-01-15T13:00:00+00:00")
r["bitacora"]["elegibles_despues"] = [e["archivo"] for e in bitacora.elegibles_purga(con, "archivo@ejemplo.test", "2026-01-16T00:00:00+00:00")]
con.close()
# --- lock_store
os.makedirs(os.path.join(raiz, "_log"), exist_ok=True)
r["lock"] = {"sin": lock_store.leer(raiz)}
with lock_store.tomar(raiz, proceso="prueba") as lk:
    lk.refrescar()
    r["lock"]["tomado"] = S(lock_store.leer(raiz))
    r["lock"]["otro"] = intento(lambda: lock_store.tomar(raiz, dueno="otro:x", proceso="p").tomar())
r["lock"]["suelto"] = lock_store.leer(raiz)
lock_store.tomar_sesion(raiz)
r["lock"]["sesion_misma"] = S(lock_store.tomar(raiz, proceso="adentro").tomar() and "reentrante")
r["lock"]["refrescar_sesion"] = S(lock_store.refrescar_sesion(raiz))
r["lock"]["liberar_ajeno"] = intento(lock_store.liberar, raiz, dueno="otro:x")
r["lock"]["liberado"] = S(lock_store.liberar(raiz))
r["lock"]["liberar_nada"] = lock_store.liberar(raiz)
r["lock"]["sin_raiz"] = intento(lambda: lock_store.tomar(os.path.join(mundo, "no-existe")).tomar())
# --- metadatos
registros = [{"t": "rspamd", "message_id": "a@x.test", "score": 2.5}, {"t": "rspamd", "message_id": "<a@x.test>", "score": 9},
             {"t": "postfix", "message_id": "a@x.test", "bcc": False,
              "entregas": [{"to": "dan@ejemplo.test", "orig_to": "todos@ejemplo.test", "ses_id": "ses1"},
                           {"to": "archivo@ejemplo.test"}, {"to": "archivo+uy@ejemplo.test"}, {"to": "sin-arroba"}]},
             {"t": "postfix", "message_id": "b@x.test", "bcc": True, "entregas": [{"to": "eva@ejemplo.test"}]},
             {"t": "rspamd", "message_id": "c@x.test", "score": "no"}, {"t": "hueco", "desde": 1}, {"t": "otro"},
             {"t": "rspamd", "message_id": "a@x.test", "score": 2.5}]
meta = metadatos.Metadatos(registros)
r["meta"] = {"estados": {m: meta.estado(m) for m in ("a@x.test", "b@x.test", "c@x.test", "d@x.test", None)},
             "score": [meta.score("a@x.test"), meta.score("c@x.test"), meta.score("d@x.test")],
             "sobre": [meta.sobre("a@x.test"), meta.sobre("b@x.test")], "huecos": len(meta.huecos),
             "casilla": [metadatos.es_casilla_archivo(x) for x in ("archivo@x", "ARCHIVO+uy@x", "archivos@x", "", None)]}
os.makedirs(os.path.join(mundo, "meta"), exist_ok=True)
with open(os.path.join(mundo, "meta", "20260114.jsonl"), "w", encoding="utf-8") as fh:
    fh.write(json.dumps(registros[0]) + "\\n\\nno es json\\n" + json.dumps(registros[2]) + "\\n")
open(os.path.join(mundo, "meta", "20260101.jsonl"), "w", encoding="utf-8").write(json.dumps(registros[3]) + "\\n")
cargado = metadatos.Metadatos.cargar(os.path.join(mundo, "meta"))
desde = metadatos.Metadatos.cargar(os.path.join(mundo, "meta"), desde_dia="20260110")
r["meta"]["cargar"] = [cargado.lineas_invalidas, desde.lineas_invalidas, cargado.estado("b@x.test"), desde.estado("b@x.test")]
resultado = r
'''

ESCENARIOS = [
    {"id": "modelo.funciones", "modulo": "modelo", "clase": "codigo", "mundo": ["padron_solo", "padrones_rotos"],
     "codigo": MODELO, "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "headers.funciones", "modulo": "headers", "clase": "codigo", "mundo": "padron_solo", "codigo": HEADERS,
     "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "nucleo.store_fs lock_store bitacora antivirus metadatos rutas", "modulo": "store_fs", "clase": "codigo",
     "mundo": "padron_solo", "codigo": NUCLEO, "espera": {"salida": 0, "efecto": [{"resultado": True}, {"esperas": True}]},
     "solo_windows": False},
]
