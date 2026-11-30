"""Los textos que una instalación ve distintos de los genéricos (CONTRATO §3.2, `[textos]`).

Cada clave trae su texto genérico. Una instalación registra los suyos en la configuración (`textos`), con los mismos
campos: un texto con campos (`{destino}`, `{identidad}`) se arma con `str.format`, y su lista de campos es parte de la
clave. Un texto registrado con otros campos, o una clave que no está acá, es `ConfigError`.

    print(textos.t("antivirus.no_responde", destino=a.antivirus, error=e))

Una llave literal en un texto va doble (`{{`, `}}`), como en `str.format`. Una clave nueva la pide al dueño de este
archivo quien porta el módulo que la usa.
"""
import string

from . import config
from .errores import ConfigError

#: clave -> texto genérico. Agrupadas por el módulo que las usa.
TEXTOS = {
    # ingerir
    "ingerir.ayuda_store": "raíz del archivo (UNC o montaje) -- requerido con --aplicar",
    "ingerir.ayuda_antivirus": "clamd host:puerto (default {destino})",
    "ingerir.ayuda_bytes_dir": ("con --aplicar: carpeta LOCAL (vacía o inexistente) donde juntar los .eml a escribir "
                                "en vez de la RAM (un lote que no entra en memoria); se borra al terminar"),
    "ingerir.antivirus_caido": ("ingerir.py: --aplicar exige el antivirus y clamd no responde en {destino} (nada se "
                                "escribe al store sin escanear)."),
    "ingerir.informe_sin_cuerpo": ("  (un mail sin cuerpo puede serlo de verdad; cotejar contra el cliente de correo "
                                   "si son muchos: la regeneración lo compara)"),
    "ingerir.informe_antivirus_no_corrido": "Antivirus: NO CORRIDO (ensayo sin clamd)  <<< --aplicar lo exige",
    "ingerir.ayuda_padron": "padron_correo.json ya congelado (lo arma la instalación)",
    "ingerir.ayuda_marcas": "marcas_outlook.json (mail marcas); opcional",
    "ingerir.ayuda_censo": "censo_outlook.json (mail arbol --clases); opcional",
    # ingesta_viva
    "ingesta_viva.ayuda_store": "raíz montada del archivo (default {store})",
    "ingesta_viva.ayuda_lotes": "carpeta con lotes/<etiqueta>/*.tar (default <base>/lotes)",
    "ingesta_viva.ayuda_produccion": "ACE colectiva y vistas de producción (default: piloto en sombra)",
    "ingesta_viva.ayuda_store_mantenimiento": "raíz del archivo (UNC en la PC, montaje en el servidor)",
    "ingesta_viva.aviso_huecos": "metadatos: {n} hueco(s) declarado(s) por quien escribe los metadatos",
    "ingesta_viva.ayuda_clasificacion": "default: la de la configuración (clasificacion.ruta)",
    # vistas
    "vistas.ayuda_publicar": "raíz UNC del archivo donde copiar los shards nuevos",
    "vistas.ayuda_padron": "padron_correo.json (lo arma la instalación)",
    # baja, verificar y reemplazar
    "baja.ayuda_raiz": "raíz del store",
    "baja.fuera_del_fileserver": ("== fuera del store (pendiente aparte): la casilla de captura, el lote .tar y la "
                                  "bitácora del servicio"),
    "verificar.ayuda_raiz": "raíz del store",
    "verificar.sin_doble": ("verificar.py: {como!r} no tiene doble en el padrón -- no hay identidad de prueba con la "
                            "que correr esto para esa persona"),
    "reemplazar.ayuda_store": "raíz del store (UNC; local solo en ensayo con --permitir-store-local)",
    # captura
    "captura.sin_credenciales": "[{prefijo}] sin credenciales de {casilla} en el gestor de secretos",
    "captura.aviso_sin_metadatos": "¿está parado lo que escribe los metadatos?",
    "captura.ayuda_casilla": "direccion de la casilla de archivo",
    "captura.ayuda_bitacora": "ingesta.sqlite de la ingesta viva (nucleo/bitacora.py)",
    "captura.ayuda_store": "raiz del archivo (UNC o montaje CIFS)",
    "captura.ayuda_cred": "prefijo de los secretos (default: el que da el proveedor de captura)",
    # consultar
    "consultar.ayuda_raiz": "raíz del archivo (UNC o montaje)",
    # aviso
    "aviso.avisa_el_monitor": "la corrida falló; avisa el monitor en su próxima vuelta ({motivo})",
    "aviso.ya_aviso": "la corrida falló; el monitor no está mirando ({motivo}) y el aviso de hoy ya salió",
    "aviso.mandada": "aviso mandado a {para} (de respaldo: {motivo})",
    "aviso.sin_credenciales": "sin {credencial}_* en el gestor de secretos: no puedo avisar (ver el log de la corrida)",
    "aviso.asunto": "Falló la corrida del archivo de correo",
    "aviso.cuerpo": "La corrida del archivo de correo terminó con error ({hora}). Aviso de respaldo: {motivo}",
    "aviso.cola": "Últimas {n} líneas del log de la corrida (saneadas):",
    # nucleo.antivirus
    "antivirus.no_responde": "clamd en {destino} no responde ({error})",
    # acl y permisos
    "acl.subida_fallo": "acl.py: falló subiendo el plan (rc={rc}).",
    "permisos.sin_credencial": "sin {prefijo}_USER/_PASS en el gestor de secretos",
    # grupos: van a la descripción de los grupos en el directorio y a los bytes del plan
    "grupos.ayuda_sombra": "piloto: dobles + el grupo del piloto",
    "grupos.descripcion_identidad": "Lectores del archivo de correo, identidad {identidad}",
    "grupos.descripcion_piloto": "Piloto en sombra: dobles de mandos medios para el archivo de correo",
    "grupos.descripcion_doble": ("Doble de prueba del archivo de correo (piloto en sombra): hace de {hace_de}. "
                                 "Deshabilitado."),
    # pst_copiar
    "pst_copiar.cliente_abierto": ("el cliente de correo está abierto: cerralo (un archivo de datos abierto se copia "
                                   "inconsistente)"),
    "pst_copiar.cierre_sin_regeneracion": "la modalidad debe declarar que no repitió la regeneración ni el muestreo",
    "pst_copiar.falta_dispensa": "falta la dispensa explícita de {por} y su motivo",
    "pst_copiar.borrar_ensayo": "ENSAYO: no se borró nada. Repetir con --aplicar (con el OK de quien aprueba).",
    "pst_copiar.gate_regeneracion": ("gate 2 (regeneración): {aprobacion} en {trabajo}: {error} -- lo escribe el flujo "
                                     "tras el OK humano sobre la regeneración"),
    "pst_copiar.ayuda_cierre_automatico": ("cierre con dispensa explícita y evidencias automáticas verificadas; "
                                           "sustituye la regeneración"),
    "pst_copiar.ayuda_cerrar_automatico": ("registra cierre automático con dispensa explícita de la regeneración "
                                           "(ensayo por defecto)"),
    "pst_copiar.borrar_fuera_de_base": "solo se borran copias transitorias directamente bajo la carpeta de lotes",
    "pst_copiar.gates_cierre": ("gates  : cierre automático con dispensa {estado} · regeneración y muestreo no "
                                "repetidos"),
    # foto_remota
    "foto_remota.preparar_ensayo": "ENSAYO: nada escrito. Repetir con --aplicar (con el OK de quien aprueba).",
    # reconstruir
    "reconstruir.aprobar_ensayo": ("ENSAYO: no se escribió nada. Con el OK humano sobre el archivo regenerado: "
                                   "repetir con --aprobado-por <iniciales>."),
    "reconstruir.ayuda_pst": "árbol -> PST nuevo (IMAP local + Outlook perfil {perfil}) -> pst.json",
    "reconstruir.ayuda_store": "raíz del archivo (UNC o local) para leer los .eml",
    "reconstruir.ayuda_censo": "censo_outlook.json (mail arbol): uno en modo lote; opcional y repetible en --sam",
    "reconstruir.ayuda_clasificacion": ("clasificacion.json (carpetas de Enviados; default: la de la configuración, "
                                        "clasificacion.ruta)"),
    "reconstruir.ayuda_huellas": "huellas ya tomadas (`mail huellas --json`) en vez de pedírselas al cliente: no aprueba",
    "reconstruir.ayuda_excepciones": ("excepciones.json: desvíos que quien aprueba acepta uno por uno (solo cuentan "
                                      "las filas con aprobado_por); `aprobar` ata su SHA-256"),
    "reconstruir.huellas_sin_cuerpo": ("{n} ítem(s) de las huellas del PST sin huella del cuerpo (un cliente anterior): "
                                       "volver a tomarlas"),
    "reconstruir.nombre_imap": "IMAP local",
    "reconstruir.ayuda_cred_imap": "prefijo de los secretos (PREFIJO_USER / PREFIJO_PASS) para otro IMAP",
    "reconstruir.ayuda_imap": "el IMAP local efímero: levantar | estado | vaciar | detener",
    # imap_local (plugin outlook)
    "imap_local.el_servidor": "el IMAP local de la regeneración",
    "imap_local.con_credencial": "(y --cred-imap con la credencial del gestor de secretos)",
    "imap_local.remoto_sin_credencial": ("un IMAP que no es el local de la regeneración necesita --cred-imap PREFIJO "
                                         "(secretos PREFIJO_USER / PREFIJO_PASS)"),
    "imap_local.sin_credenciales": "[{cred}] sin credenciales en el gestor de secretos",
    "imap_local.sin_usuario": "no pude crear el usuario/buzón de la regeneración: {error}",
    # outlook_regen (plugin outlook)
    "outlook_regen.importar_perfil": "`outlook.exe /importprf <el .prf armado>`",
    "outlook_regen.perfil_importado": "(¿perfil {perfil} importado del .prf armado?)",
}


def campos(texto):
    """Los nombres de los campos de `texto`, como conjunto; `ConfigError` si no se puede armar con `str.format`."""
    try:
        return {nombre.split(".")[0].split("[")[0] for _, nombre, _, _ in string.Formatter().parse(texto)
                if nombre is not None}
    except ValueError:
        raise ConfigError("Texto mal formado (llaves sueltas)") from None


#: clave -> campos del texto genérico
CAMPOS = {k: frozenset(campos(v)) for k, v in TEXTOS.items()}


def validar(registrados):
    """`ConfigError` si una clave no existe o si un texto trae otros campos que su genérico."""
    for clave, texto in registrados.items():
        if clave not in TEXTOS:
            raise ConfigError(f"Clave de texto desconocida: {clave}")
        if not isinstance(texto, str):
            raise ConfigError(f"textos.{clave}: se espera str")
        if campos(texto) != CAMPOS[clave]:
            raise ConfigError(f"textos.{clave}: los campos tienen que ser {sorted(CAMPOS[clave])}")


def t(clave, **valores):
    """El texto de `clave` (el de la instalación o el genérico), armado con `valores`."""
    if clave not in TEXTOS:
        raise ConfigError(f"Clave de texto desconocida: {clave}")
    texto = config.valor("textos").get(clave, TEXTOS[clave])
    return texto.format(**valores)
