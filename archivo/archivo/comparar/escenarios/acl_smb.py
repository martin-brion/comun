"""Escenarios de `acl_smb` (diseño §4.4): `asegurar` sobre el SMB de juguete y las funciones puras del módulo."""
from .. import casos

ING = casos.paso_ingerir(aplicar=False)
SMB = ["--padron", "{mundo}/padron_correo.json", "--buckets", "{mundo}/trabajo/buckets.json",
       "--authfile", "{mundo}/auth.txt", "--sombra"]
MUNDO = ["ingesta", {"archivos": {"auth.txt": "username=svc\npassword=x\ndomain=DOMINIO\n"}}, "grupos_smb"]

CODIGO_NO_SE_VE = '''
import os, sys
import acl_smb
import ingerir
smb = dobles.DOBLES["smb"]
import json
b = [x for x in json.load(open(os.path.join(mundo, "trabajo", "buckets.json"))) if x["area"] == "colectivo"][0]
carpeta = "Correo Archivado/store/" + b["area"] + "/" + b["bucket"]
smb.no_se_ve.add(smb._norm(carpeta))
sys.argv = ["acl_smb.py", "--padron", os.path.join(mundo, "padron_correo.json"),
            "--buckets", os.path.join(mundo, "trabajo", "buckets.json"),
            "--authfile", os.path.join(mundo, "auth.txt"), "--sombra", "--aplicar"]
sys.exit(acl_smb.main())
'''

CODIGO_PURAS = '''
import acl
import acl_smb
dacl = acl_smb.parsear_dacl("\\n".join([
    "REVISION:1", "ACL:S-1-5-21-1-2-3-1101:ALLOWED/OI|CI/0x001200a9", "ACL:S-1-5-21-1-2-3-1102:0/0x3/0x001200a9",
    "ACL:S-1-5-21-1-2-3-1103:ALLOWED/OI|CI|I/FULL", "ACL:S-1-5-21-1-2-3-1104:DENIED/0/READ",
    "ACL:S-1-5-21-1-2-3-1105:ALLOWED/0/RWXDPO", "ACL:esto no es una ACE", "ACL:S-1-1-0:ALLOWED/OI/R"]))
resultado = {
    "dacl": dacl,
    "mascaras": [acl_smb.mascara_smb(m) for m in (acl.READ, acl.MODIFY, acl.FULL)],
    "flags": [acl_smb.flags_smb(acl.HEREDABLE), acl_smb.flags_smb(acl.SOLO_ESTA_CARPETA)],
    "tiene": [acl_smb.tiene_ace(dacl, "S-1-5-21-1-2-3-1101", acl.READ, acl.HEREDABLE),
              acl_smb.tiene_ace(dacl, "S-1-5-21-1-2-3-1102", acl.READ, acl.HEREDABLE),
              acl_smb.tiene_ace(dacl, "S-1-5-21-1-2-3-1102", acl.READ, acl.SOLO_ESTA_CARPETA),
              acl_smb.tiene_ace(dacl, "S-1-5-21-1-2-3-1104", acl.READ, acl.HEREDABLE),
              acl_smb.tiene_ace(dacl, "S-1-5-21-9", acl.READ, acl.HEREDABLE)],
    "identidades": [acl_smb.identidad_de_grupo("FS-Correo-DAN"), acl_smb.identidad_de_grupo("tst-bea")],
}
try:
    acl_smb.ClienteSMB("auth", ejecutar=lambda argv: (0, "", "")).resolver("nombre raro; rm")
except ValueError as e:
    resultado["rechazo"] = str(e)
try:
    acl_smb.ClienteSMB("auth", ejecutar=lambda argv: (0, "", "")).leer_dacl("..\\\\fuera")
except ValueError as e:
    resultado["fuera"] = str(e)
'''

ESCENARIOS = [
    {"id": "acl_smb.ensayo", "modulo": "acl_smb", "clase": "cadena", "mundo": MUNDO,
     "pasos": [ING, {"clase": "modulo", "argv": SMB}],
     "espera": {"salida": [0, 1], "efecto": [{"llamada": "smb.leer_dacl"}, {"llamada": "smb.resolver"}]}},
    {"id": "acl_smb.aplicar", "modulo": "acl_smb", "clase": "cadena", "mundo": MUNDO,
     "pasos": [ING, {"clase": "modulo", "argv": SMB + ["--aplicar"]}],
     "espera": {"salida": [0, 0], "efecto": [{"llamada": "smb.agregar"}]}},
    {"id": "acl_smb.aplicar dos veces", "modulo": "acl_smb", "clase": "cadena", "mundo": MUNDO,
     "pasos": [ING, {"clase": "modulo", "argv": SMB + ["--aplicar"]}, {"clase": "modulo", "argv": SMB + ["--aplicar"]}],
     "espera": {"salida": [0, 0, 0], "efecto": [{"llamada": "smb.agregar"}]}},
    {"id": "acl_smb.con vistas", "modulo": "acl_smb", "clase": "cadena", "mundo": MUNDO,
     "pasos": [ING, {"clase": "modulo", "script": "vistas",
                     "argv": ["--filas", "{mundo}/trabajo/indice_filas.jsonl", "--buckets", "{mundo}/trabajo/buckets.json",
                              "--padron", "{mundo}/padron_correo.json", "--salida", "{mundo}/vistas_local", "--sombra"]},
               {"clase": "modulo", "argv": SMB + ["--vistas", "{mundo}/vistas_local/vistas.json", "--aplicar"]}],
     "espera": {"salida": [0, 0, 0], "efecto": [{"llamada": "smb.agregar"}]}},
    {"id": "acl_smb.grupos desconocidos", "modulo": "acl_smb", "clase": "cadena",
     "mundo": ["ingesta", {"archivos": {"auth.txt": "username=svc\n"}}, {"dobles": {"smb": {"sids": {}}}}],
     "pasos": [ING, {"clase": "modulo", "argv": SMB + ["--aplicar"]}],
     "espera": {"salida": [0, 1], "efecto": [{"llamada": "smb.resolver"}, {"linea": "sin_grupo"}]}},
    {"id": "acl_smb.relectura que no ve la ACE", "modulo": "acl_smb", "clase": "cadena", "mundo": MUNDO,
     "pasos": [ING, {"clase": "codigo", "codigo": CODIGO_NO_SE_VE}],
     "espera": {"salida": [0, 1], "efecto": [{"error": "RuntimeError"}]}},
    {"id": "acl_smb.resolver con timeout", "modulo": "acl_smb", "clase": "cadena",
     "mundo": MUNDO + [{"dobles": {"smb": {"fallas": {"resolver": ["FS-Correo-DAN"]}}}}],
     "pasos": [ING, {"clase": "modulo", "argv": SMB + ["--aplicar"]}],
     "espera": {"salida": [0, 1], "efecto": [{"error": "RuntimeError"}]}},
    {"id": "acl_smb.funciones puras", "modulo": "acl_smb", "clase": "codigo", "mundo": "ingesta", "codigo": CODIGO_PURAS,
     "espera": {"salida": 0, "efecto": [{"resultado": True}]}},
    {"id": "acl_smb.ayuda", "modulo": "acl_smb", "clase": "ayuda"},
]
