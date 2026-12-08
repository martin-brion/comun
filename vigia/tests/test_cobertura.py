"""Lo que suma 0.6.0: plazos que el vigía pueda cumplir, más arreglos al alcance, hojas con escáner, vigilancia
continua y lo que corre fuera de los contenedores. Un caso por regla, que falla sin el cambio."""
from vigia import corrida

import datos
from datos import AHORA, H, H2, H3, tag
from test_unico import DIA, VIEJA, Unico


class Herencia(Unico):
    def test_una_pieza_actualizada_no_hereda_el_atraso_de_antes(self):
        """A.1: la candidata nueva solo hereda la fecha de una abierta que parte de la misma versión."""
        datos.kev(self.red)
        corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.16")["detectada"], AHORA)
        # Alguien la actualizó a la 16.16 y salió la 16.17: el atraso anterior terminó.
        self.s.servicios["db"] = f"postgres:16.16@{H2}"
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        corrida.correr(self.cfg, AHORA + 5 * DIA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA + 5 * DIA)

    def test_la_misma_version_atrasada_sigue_heredando(self):
        datos.kev(self.red)
        corrida.correr(self.cfg, AHORA, tomar=self.s.tomar, pedir=self.red)
        self.red.hub("library/postgres", [tag("16.17", VIEJA, H3), tag("16.16", VIEJA, H2), tag("16.15", VIEJA, H)])
        corrida.correr(self.cfg, AHORA + 5 * DIA, tomar=self.s.tomar, pedir=self.red)
        self.assertEqual(self.candidata("16.17")["detectada"], AHORA)
