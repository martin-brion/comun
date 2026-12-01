"""El motivo de lo que ningún escenario toca (diseño §4.1: el informe de cobertura lista, por módulo, las funciones de
nivel superior de la base que ningún escenario alcanza, cada una con su motivo; sin motivo, se suma el escenario).

`MOTIVOS = {"<clave de la base>": {"<función>": "<motivo>"}}`. Lo lee `cobertura.informe`. Una función que un escenario
sí toca no necesita estar acá: aparece solo si queda sin tocar.
"""

_COM = ("necesita Outlook de verdad (COM y su ventana): no hay doble de Outlook para la regeneración del PST; lo prueba "
        "la regeneración real de la persona, con el cliente instalado")
_WSL = ("necesita el servidor IMAP local de la regeneración (Dovecot en WSL) o un proceso desprendido que lo mantiene vivo; "
        "las pruebas de la casa lo cubren con un servidor falso en memoria")

MOTIVOS = {
    "comun/imap_local.py": {n: _WSL for n in ("_detener_maestro", "conectar", "detener", "escucha", "keepalive_desprendido",
                                              "levantar", "servicio", "vaciar", "conf_local")},
    "comun/outlook_regen.py": {n: _COM for n in (
        "_buscar", "_dialogos_clave", "_enviar", "_lanzar", "_poner_texto", "_renombrar_subarbol", "_send_message_timeout",
        "_texto", "_ventana_principal", "abrir", "acomodar", "completar_dialogo_clave", "conectar", "contar_imap",
        "conteo_arbol", "esperar_borrado_imap", "esperar_cierre", "esperar_liberado", "esperar_sync", "hijo_por_nombre",
        "ids_por_defecto", "preparar", "reabrir", "regenerar_pst", "sincronizar", "store_de_cuenta")},
    "reconstruir.py": {
        "_cierre_pst": "cierra la regeneración del PST: vacía el IMAP local y cierra Outlook; solo corre dentro de `pst` completo",
        "_vaciar": "vacía el IMAP local de la regeneración; solo corre dentro de `pst` completo o `imap vaciar`"},
    "foto_remota.py": {
        "unc": "solo Windows: arma `\\\\PC\\C$` desde la letra de unidad; en Linux la herramienta no la resuelve y los "
               "escenarios que la usan están marcados «solo Windows» (sí la toca la corrida de Windows)",
        "_plan_listo": "parte de `esperar --subida`: la subida directa programa una tarea SYSTEM en la PC remota y la sigue por horas",
        "_subir": "`esperar --subida`: programa la tarea remota y la sigue hasta el resultado (horas); lo cubren el `preparar` y "
                  "el `terminar` de esta lista, que son sus dos extremos"},
    "pst_copiar.py": {
        "_quitar_solo_lectura": "solo Windows: se llama cuando `shutil.rmtree` choca con un archivo de solo lectura (en Linux "
                                "no falla); el escenario `varios.funciones sueltas` lo provoca en la corrida de Windows"},
}
