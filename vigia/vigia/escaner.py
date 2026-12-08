"""Vulnerabilidades de una imagen, con un escáner externo (Trivy) si la instancia lo declara. Sin escáner, con un escaneo
cortado o con una salida ilegible el resultado es «desconocido»: nunca «cero hallazgos»."""
import json
import subprocess
import time

ALTAS = ("HIGH", "CRITICAL")
MAX_VULNERABILIDADES = 50000      # más que eso no se recorta: se rechaza el informe entero


def _correr(argv, tope):
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=tope)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None, b""


def resumir(informe, cves_kev):
    """De la salida JSON del escáner a cuentas: total, altas o críticas, con arreglo publicado, y las que figuran en KEV."""
    # Un informe sin la lista de resultados no prueba nada: no es «cero vulnerabilidades».
    if not isinstance(informe, dict) or not isinstance(informe.get("Results"), list):
        raise ValueError("informe con otra forma")
    vistos = {}
    for r in informe["Results"]:
        # Cualquier parte ilegible invalida la evidencia entera: un resultado roto no es un resultado limpio.
        # Sin la clave o con null es «sin hallazgos» en ese objetivo, como lo escribe el escáner; cualquier otra cosa que
        # no sea una lista ({}, false, 0, "") no se interpreta.
        if not isinstance(r, dict) or not (r.get("Vulnerabilities") is None or isinstance(r["Vulnerabilities"], list)):
            raise ValueError("resultado con otra forma")
        for v in r.get("Vulnerabilities") or []:
            if not isinstance(v, dict) or not isinstance(v.get("VulnerabilityID"), str):
                raise ValueError("vulnerabilidad con otra forma")
            if len(vistos) >= MAX_VULNERABILIDADES:
                raise ValueError("demasiadas vulnerabilidades para decidir con ellas")
            previo = vistos.get(v["VulnerabilityID"], {})
            vistos[v["VulnerabilityID"]] = {
                "alta": previo.get("alta", False) or v.get("Severity") in ALTAS,
                "arreglo": previo.get("arreglo", False) or bool(v.get("FixedVersion"))}
    kev = sorted(i for i in vistos if i in cves_kev)
    # Un KEV que el escáner encuentra en esta imagen, con una versión que lo arregla: es lo que el vigía llama
    # «aplicabilidad verificada» (la falla está en lo que corre y hay arreglo). Sin arreglo, solo una persona mitiga.
    # Los identificadores dicen qué arregla una candidata: las fallas de lo que corre que ella ya no tiene.
    return {"estado": "ok", "motivo": "", "total": len(vistos), "altas": sum(1 for v in vistos.values() if v["alta"]),
            "altas_con_arreglo": sum(1 for v in vistos.values() if v["alta"] and v["arreglo"]), "kev": kev,
            "kev_con_arreglo": [i for i in kev if vistos[i]["arreglo"]],
            "kev_sin_arreglo": [i for i in kev if not vistos[i]["arreglo"]],
            "kev_aplicable": any(vistos[i]["arreglo"] for i in kev),
            "altas_ids": sorted(i for i, v in vistos.items() if v["alta"]), "ids": sorted(vistos)}


def escanear(comando, imagenes, cves_kev, tope_s, correr=_correr, reloj=time.monotonic):
    """{imagen_id: resumen}. `comando` es la lista de la configuración (por ejemplo, el escáner con su salida en JSON); se
    le agrega la imagen al final. El tope es de toda la pasada: lo que no entra queda «desconocido» y no se recupera."""
    salida = {}
    if not comando:
        return {i: {"estado": "desconocido", "motivo": "sin escáner configurado"} for i in imagenes}
    limite = reloj() + tope_s
    for imagen in imagenes:
        resto = limite - reloj()
        if resto <= 0:
            salida[imagen] = {"estado": "desconocido", "motivo": "se acabó el tiempo de la pasada"}
            continue
        rc, crudo = correr(list(comando) + [imagen], resto)
        if rc != 0:
            salida[imagen] = {"estado": "desconocido", "motivo": "el escáner no terminó"}
            continue
        try:
            salida[imagen] = resumir(json.loads(crudo.decode("utf-8")), cves_kev)
        except (ValueError, UnicodeDecodeError, AttributeError):
            salida[imagen] = {"estado": "desconocido", "motivo": "salida del escáner ilegible"}
    return salida
