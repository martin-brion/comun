# Reglas del componente marca-odoo

- **Simple a propósito.** Un script, solo biblioteca estándar, un módulo de Odoo sin Python propio. Lo que no se resuelve
  con variables SCSS de Odoo, `web_dark_mode` o `web_responsive` no entra acá: va al módulo de la casa que lo necesite.
- **Ningún color fijo de una marca.** Los colores salen de la ficha y de cuentas de contraste (4,5:1). Pruebas y ejemplo
  con marcas inventadas.
- **Mismas entradas, mismos bytes.** Nada de fechas, rutas absolutas ni orden variable en lo generado.
- **Ensayo por defecto;** `--aplicar` escribe y relee. Nunca instala ni toca una base.
- Si cambian las variables que se escriben, el claro y el oscuro definen siempre las mismas (una prueba lo exige).

Esta carpeta vive en el repo común: cada cambio sigue `proceso/desarrollo.md`.
