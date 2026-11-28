"""Las políticas de la casa corren en sus puntos (CONTRATO §5) y una que falla frena."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ayuda import ConOutlook, correr, id_de, item  # noqa: E402

from mail import politicas  # noqa: E402

COT = "Cotización de tornillos M8"


def casa_que_anota():
    m = types.ModuleType("casa")
    m.llamadas = []

    def opciones(comando):
        return [(("--sello",), dict(help="un texto para el asunto"))] if comando in ("nuevo", "responder", "reenviar") else []

    def casilla(smtp):
        return ("general" if smtp.startswith("ventas@") else "personal"), "XX"

    def prioridad(tipo, pais):
        return 0 if tipo == "general" else 1

    def cuenta_por_defecto(op):
        m.llamadas.append(("cuenta_por_defecto", dict(op)))
        return "ventas@ejemplo.test" if op.get("sello") == "ventas" else None

    def antes_de_armar(operacion, datos, op):
        m.llamadas.append(("antes_de_armar", operacion))
        if op.get("sello") == "prohibido":
            raise ValueError("ese sello no va")

    def con_cuerpo(operacion, borrador, op):
        m.llamadas.append(("con_cuerpo", operacion, "_MailOriginal" in borrador.HTMLBody or operacion == "crear"))

    def despues_de_armar(operacion, borrador, op):
        m.llamadas.append(("despues_de_armar", operacion))
        if op.get("sello"):
            borrador.Subject += f" [{op['sello']}]"
            return [f"[sello {op['sello']}]"]
        return []

    def antes_de_despachar(borrador):
        m.llamadas.append(("antes_de_despachar", borrador.Subject))

    def cuerpo_html(texto, op):
        return f"<p>{texto}</p><p>-- pie de la casa</p>"

    def prueba(chiste=None):
        return "Prueba de la casa", "<p>hola</p>", " (de la casa)"

    for f in (opciones, casilla, prioridad, cuenta_por_defecto, antes_de_armar, con_cuerpo, despues_de_armar,
              antes_de_despachar, cuerpo_html, prueba):
        setattr(m, f.__name__, f)
    return m


class Puntos(ConOutlook, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.casa = casa_que_anota()
        politicas.registrar(self.casa)

    def test_casilla_y_prioridad_ordenan_cuentas(self):
        out, _, _ = correr(["cuentas"])
        self.assertLess(out.index("ventas@ejemplo.test"), out.index("ana@ejemplo.test"))
        self.assertIn("| general  XX |", out)

    def test_la_opcion_de_la_casa_llega_y_vuelve_en_la_linea_de_estado(self):
        out, _, _ = correr(["responder", id_de(self.app, COT), "--body", "Va.", "--sello", "urgente", "--draft"])
        self.assertTrue(out.rstrip().endswith("[sello urgente]"))
        self.assertTrue(item(self.app, "RE: " + COT + " [urgente]"))

    def test_orden_de_los_puntos_al_responder(self):
        correr(["responder", id_de(self.app, COT), "--body", "Va.", "--draft"])
        nombres = [c[0] for c in self.casa.llamadas]
        self.assertEqual(nombres, ["antes_de_armar", "con_cuerpo", "despues_de_armar"])
        self.assertTrue(self.casa.llamadas[1][2], "con_cuerpo ve el cuerpo ya armado con la cita")

    def test_nuevo_cuerpo_y_casilla_de_salida(self):
        correr(["nuevo", "--to", "pedro@proveedor.test", "--subject", "Desde ventas", "--body", "Hola", "--sello", "ventas",
                "--draft"])
        it = item(self.app, "Desde ventas")
        self.assertIn("-- pie de la casa", it.HTMLBody)
        self.assertEqual(it.SendUsingAccount.SmtpAddress, "ventas@ejemplo.test")

    def test_una_politica_que_falla_frena_antes_de_tocar_outlook(self):
        antes = len(self.app.ns.Stores._e[0].GetDefaultFolder(16)._items)
        with self.assertRaisesRegex(ValueError, "ese sello no va"):
            correr(["nuevo", "--to", "a@b.test", "--subject", "x", "--body", "y", "--sello", "prohibido", "--draft"])
        self.assertEqual(len(self.app.ns.Stores._e[0].GetDefaultFolder(16)._items), antes)

    def test_antes_de_despachar_corre_antes_de_la_guarda(self):
        with self.assertRaisesRegex(RuntimeError, "DESPACHO BLOQUEADO"):
            correr(["reenviar", id_de(self.app, COT), "--to", "pedro@proveedor.test", "--body", "x", "--send"])
        self.assertIn("antes_de_despachar", [c[0] for c in self.casa.llamadas])

    def test_prueba_con_el_texto_de_la_casa(self):
        out, _, _ = correr(["prueba", "--draft"])
        self.assertTrue(out.rstrip().endswith("(de la casa)"))
        self.assertTrue(item(self.app, "Prueba de la casa"))


class SinPolitica(ConOutlook, unittest.TestCase):
    def test_una_opcion_sin_politica_es_un_error(self):
        from mail.outlook import redaccion
        with self.assertRaisesRegex(TypeError, "sin una política"):
            redaccion.enviar("a@b.test", "x", "y", draft=True, algo="z")

    def test_las_opciones_de_la_configuracion_llegan_a_la_linea_de_comandos(self):
        import tempfile
        from unittest import mock
        from ayuda import RAIZ
        pol = os.path.join(RAIZ, "ejemplo", "fachadas", "politicas_de_la_casa.py")
        with tempfile.TemporaryDirectory() as d:
            conf = os.path.join(d, "mail.toml")
            with open(conf, "w", encoding="utf-8") as fh:
                fh.write(f"cliente = \"outlook\"\npoliticas = '{pol}'\n")
            with mock.patch.dict(os.environ, {"MAIL_CONFIG": conf}):
                out, _, _ = correr(["nuevo", "--to", "a@b.test", "--subject", "Caso", "--body", "x",
                                    "--referencia", "AB-1234", "--draft"], cliente=None)
        self.assertIn(">> guardado en BORRADORES", out)
        self.assertTrue(item(self.app, "Caso [AB-1234]"))

    def test_cargar_desde_archivo(self):
        ruta = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ejemplo", "fachadas",
                            "politicas_de_la_casa.py")
        m = politicas.cargar_archivo(ruta)
        self.assertIs(politicas.registrada(), m)
        self.assertEqual(politicas.casilla("ventas@ejemplo.test"), ("general", "TE"))


if __name__ == "__main__":
    unittest.main()
