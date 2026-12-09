# marca-odoo

Viste el backend de Odoo 18 con el color de una marca. Un solo script, `marca_odoo.py`, lee `color_marca` de la ficha de
marca y escribe un módulo chico, sin Python propio, que se instala como cualquier otro:

| Qué cambia | Con qué |
|---|---|
| Botones y enlaces, modo claro | el color de la marca, oscurecido lo justo para que la letra blanca dé 4,5:1 |
| Barra superior, los dos modos | ese mismo color, o el de `--barra`, también con letra blanca a 4,5:1 |
| Enlaces, modo oscuro | el color de la marca, aclarado lo justo para dar 4,5:1 sobre el fondo oscuro |
| Grilla de aplicaciones (`web_responsive`) | un tinte claro de la marca en modo claro; grises neutros en el oscuro |
| Ícono de la pestaña | el PNG de `--icono`, si se da |

No toca el sitio web, los reportes, la tipografía ni el logo del acceso (es el logo de la compañía, un dato de Odoo). El
modo oscuro aplica si la base tiene `web_dark_mode` de OCA; sin él, esa parte no hace nada.

## Uso

```
python marca_odoo.py --marca <marca.json> --modulo <nombre_marca> --nombre "<Nombre>" \
    [--barra "#RRGGBB"] [--icono <icono.png>] [--salida <carpeta de addons>] [--aplicar]
```

- La ficha es un JSON con `color_marca` como `#RRGGBB`; el resto de sus claves no se lee. Se apunta a la ficha que ya
  tiene la casa: el color no se copia a otro lado.
- **Ensayo por defecto:** muestra los colores y los archivos. `--aplicar` escribe `<salida>/<modulo>/`. Si la carpeta ya
  existe, la reemplaza entera solo si la generó esta herramienta; una hecha a mano no se pisa.
- Mismas entradas, mismos bytes: regenerar sin cambios en la ficha no cambia el módulo. El módulo generado dice en su
  `README.md` el comando, los colores y sus contrastes.
- Nunca instala ni toca una base. Instalar y actualizar el módulo (`-i` / `-u`) es operación de cada casa.

Si cambia la marca: se cambia la ficha, se regenera con el mismo comando y se actualiza el módulo en la base.

## Probarlo

```
python marca_odoo.py --marca ejemplo/marca.json --modulo ejemplo_marca --nombre "Ejemplo"
bash scripts/test.sh
```

Solo biblioteca estándar de Python 3.8 o más nuevo. Las pruebas no levantan Odoo: comprueban colores, contrastes,
archivos, manifiesto, determinismo y que no se pise una carpeta ajena. Que el backend se vea bien se mira en una base de
prueba, en los dos modos, antes de llevarlo a producción.
