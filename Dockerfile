# Observatorio Marino y Costero — pipeline de descarga y procesamiento (Python)
#
# Corre UNA pasada y termina. Cuándo y cada cuánto lo decide el planificador del servidor.
#   docker build -t observatorio-pipeline .
#   docker compose run --rm pipeline ema        # ver compose.yaml para volúmenes y secretos
#
# Pasos: satelite | ema | exportar | todo (por defecto)
# Salida: 0 ok · 2 falló alguna descarga (se publicó igual) · 1 falló la exportación
#
# Seguridad:
#   - sin credenciales en la imagen: se montan en tiempo de ejecución (/run/secrets)
#   - usuario sin privilegios; el código es de root y no se puede modificar en ejecución
#   - solo se escribe en los volúmenes /app/data y /app/public (+ /tmp como tmpfs)
#   - sin puertos expuestos: solo conexiones salientes

FROM python:3.12-slim

# UID/GID del usuario que corre el contenedor: deben coincidir con el dueño de
# las carpetas montadas (en la PC de desarrollo, el usuario actual: `id -u`).
ARG UID=1000
ARG GID=1000

ENV TZ=America/Montevideo \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/observatorio \
    APP_DIR=/app \
    OBSERVATORIO_DATOS=/app/data \
    MPLCONFIGDIR=/tmp/matplotlib

RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata ca-certificates libexpat1 \
 && ln -fs /usr/share/zoneinfo/$TZ /etc/localtime && echo "$TZ" > /etc/timezone \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd -g "$GID" observatorio \
 && useradd -u "$UID" -g "$GID" -m -d /home/observatorio -s /usr/sbin/nologin observatorio

WORKDIR /app

COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Código: propiedad de root, solo lectura para el usuario que ejecuta
COPY pipeline/ /app/pipeline/
COPY docker/entrypoint.sh /app/entrypoint.sh
RUN find /app/pipeline -name '__pycache__' -prune -exec rm -rf {} + \
 && chmod 0755 /app/entrypoint.sh \
 && mkdir -p /app/data /app/public \
 && chown observatorio:observatorio /app/data /app/public

USER observatorio
VOLUME ["/app/data", "/app/public"]

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["todo"]
