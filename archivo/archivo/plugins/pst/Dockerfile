# Dockerfile - imagen para convertir un .pst en un <lote>.tar con el plugin `pst` (parsear.py, rtf_cuerpo.py).
#
# Nada de red en runtime: el aislamiento lo pone quien invoca `docker run --network none ...`; la imagen tampoco lo
# necesita, parsear.py es stdlib puro (sin sockets, sin llamadas afuera). Se construye con esta carpeta como contexto.
FROM ubuntu:24.04

# pst-utils trae el binario `readpst` (libpst), con la version fijada a la confirmada disponible. python3 de noble es
# 3.12.x, pero NO se fija el paquete exacto: el punto de version cambia con los parches de seguridad de Ubuntu y un
# pin viejo puede no estar ya en el repo el dia del build (rompe el build en vez de protegerlo).
# libfaketime congela el reloj de readpst en la semilla (parsear.py, LIBFAKETIME): readpst hace srand(time) y saca los
# boundaries MIME de rand(); sin esto, dos corridas del mismo .pst dan bytes distintos.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        pst-utils=0.6.76-1.1build1 \
        libfaketime=0.9.10-2.1 \
        python3 \
    && rm -rf /var/lib/apt/lists/*

# Usuario no-root: ubuntu:24.04 ya trae `ubuntu` con uid/gid 1000 (un `useradd --uid 1000` falla con codigo 4). El
# contenedor escribe /out con ese uid: la carpeta del host tiene que dejarselo escribir.
WORKDIR /app
COPY --chown=ubuntu:ubuntu parsear.py rtf_cuerpo.py /app/
USER ubuntu

# /in (el .pst, solo lectura) y /out (el <lote>.tar) se montan en el `docker run`: son bind mounts explicitos de quien
# lo corre, no hace falta VOLUME aca.
ENTRYPOINT ["python3", "/app/parsear.py"]
