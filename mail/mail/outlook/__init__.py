"""Adaptador de Outlook (CONTRATO §7.1): la interfaz común sobre `lectura` y `redaccion`.

Cada método busca la función en su módulo en el momento de la llamada (`lectura.listar`, no una copia): así, quien
sustituye una función del módulo para una prueba la sustituye también acá.
"""
from ..adaptador import Adaptador as _Base
from . import lectura, redaccion


class Adaptador(_Base):
    nombre = "outlook"
    formato_mail = "msg"
    capacidades = {
        "lectura": True, "cambios": True, "borradores": True, "actualizar": True,
        "gal": "libreta global y contactos", "editar_en_el_lugar": True,
        "envio": "con la guarda: a externos, una persona tipea SI en la consola", "tablas": True,
        "guardar_mail": ".msg",
        "propio": "arbol, marcas, huellas, favorito y las verificaciones del logo de la firma",
    }

    def propio(self, que):
        return redaccion if "firma" in que else lectura

    def resolver_carpeta(self, carpeta, cuenta=None, entry_id=None):
        # en Outlook, `mover` sin --cuenta busca el destino en la casilla principal, venga de donde venga el mail
        return lectura._carpeta(lectura._ns(), carpeta, cuenta).Name

    def en_papelera(self, entry_id):
        ns = lectura._ns()
        it = lectura._por_id(entry_id)
        papeleras = {lectura._papelera_de(it, ns).EntryID}
        try:
            papeleras.add(ns.GetDefaultFolder(3).EntryID)
            return it.Parent.EntryID in papeleras
        except Exception:
            return None

    # lectura
    def cuentas(self):
        return lectura.cuentas()

    def carpetas(self, raiz="inbox", cuenta=None, profundidad=3):
        return lectura.carpetas(raiz, cuenta=cuenta, profundidad=profundidad)

    def listar(self, carpeta="inbox", n=20, no_leidos=False, cuenta=None, todas=False, actualizar=False):
        return lectura.listar(carpeta, n, no_leidos, cuenta=cuenta, todas=todas, actualizar=actualizar)

    def buscar(self, de=None, asunto=None, desde=None, hasta=None, no_leidos=None, con_adjuntos=None,
               flagueados=None, carpeta="inbox", n=50, cuenta=None, todas=False, recursivo=False, actualizar=None):
        return lectura.buscar(de, asunto, desde, hasta, no_leidos, con_adjuntos, flagueados=flagueados,
                              carpeta=carpeta, n=n, cuenta=cuenta, todas=todas, recursivo=recursivo,
                              actualizar=actualizar)

    def leer(self, entry_id, cuerpo=True, limite=None):
        return lectura.leer(entry_id, cuerpo=cuerpo, limite=limite)

    def tablas(self, entry_id, min_filas=2):
        return lectura.tablas(entry_id, min_filas)

    def guardar_adjuntos(self, entry_id, dest, solo=None):
        return lectura.guardar_adjuntos(entry_id, dest, solo=solo)

    def guardar_mail(self, entry_id, dest, nombre=None):
        return lectura.guardar_mail(entry_id, dest, nombre=nombre)

    def gal(self, nombre, n=10):
        return lectura.gal(nombre, n)

    # cambios
    def mover(self, entry_id, carpeta, cuenta=None):
        return lectura.mover(entry_id, carpeta, cuenta=cuenta)

    def crear_carpeta(self, ruta, cuenta=None):
        return lectura.crear_carpeta(ruta, cuenta=cuenta)

    def borrar(self, entry_id):
        return lectura.borrar(entry_id)

    def marcar_leido(self, entry_id, leido=True):
        return lectura.marcar_leido(entry_id, leido=leido)

    def marcar(self, entry_id):
        return lectura.marcar(entry_id)

    def desmarcar(self, entry_id):
        return lectura.desmarcar(entry_id)

    def actualizar(self):
        return lectura.actualizar_correo(forzar=True)

    # borradores
    def nuevo(self, to, subject, cuerpo, cc=None, bcc=None, attachments=None, cuenta=None, send=False, draft=False,
              diferir=None, **opciones):
        return redaccion.enviar(to, subject, cuerpo, cc=cc, bcc=bcc, attachments=attachments, cuenta=cuenta,
                                send=send, draft=draft, diferir=diferir, **opciones)

    def responder(self, entry_id, cuerpo, responder_a_todos=False, attachments=None, send=False, draft=False,
                  cc=None, desde_casilla=None, diferir=None, quitar=None, **opciones):
        return lectura.responder(entry_id, cuerpo, responder_a_todos=responder_a_todos, attachments=attachments,
                                 send=send, draft=draft, cc=cc, desde_casilla=desde_casilla, diferir=diferir,
                                 quitar=quitar, **opciones)

    def reenviar(self, entry_id, to, cuerpo="", attachments=None, send=False, draft=False, desde_casilla=None,
                 quitar=None, cc=None, **opciones):
        return lectura.reenviar(entry_id, to, cuerpo, attachments=attachments, send=send, draft=draft,
                                desde_casilla=desde_casilla, quitar=quitar, cc=cc, **opciones)

    def editar_borrador(self, entry_id, cuerpo=None, cuenta=None, nuevo_asunto=None, reemplazar=None, por=None):
        return lectura.editar_borrador(entry_id, cuerpo, cuenta=cuenta, nuevo_asunto=nuevo_asunto,
                                       reemplazar=reemplazar, por=por)

    def cambiar_destinatarios(self, entry_id, to=None, cc=None, cuenta=None):
        return lectura.cambiar_destinatarios(entry_id, to=to, cc=cc, cuenta=cuenta)

    def agregar_adjunto(self, entry_id, archivo):
        return lectura.agregar_adjunto(entry_id, archivo)

    def quitar_adjunto(self, entry_id, nombre):
        return lectura.quitar_adjunto(entry_id, nombre)

    def reemplazar_adjunto(self, entry_id, archivo, nombre=None):
        return lectura.reemplazar_adjunto(entry_id, archivo, nombre=nombre)

    def abrir(self, entry_id):
        return lectura.abrir(entry_id)

    def enviar_borrador(self, entry_id, cuenta=None):
        return lectura.enviar_borrador(entry_id, cuenta=cuenta)

    def prueba(self, send=True, draft=False):
        return redaccion.prueba_acceso(send=send, draft=draft)
