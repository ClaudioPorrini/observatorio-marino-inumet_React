#!/bin/bash
# cron_docker.sh — corre UN paso del pipeline en Docker desde cron y deja log diario.
#
#   cron_docker.sh credenciales|satelite|goes|ema    → docker compose run pipeline <paso>
#   cron_docker.sh publicar                          → publicar_pages.sh --sin-exportar (gh-pages)
#
# Log: logs/docker_AAAA-MM-DD.log (se borran a los 30 días). Sale con el código del paso:
# 0 ok · 2 aviso · 1 error (los mismos del entrypoint).
# Las corridas superpuestas las resuelven los locks del entrypoint (por grupo de pasos).

set -uo pipefail

BASE="/home/adminlocal/Documents/Proyectos Inumet/observatorio"
export HOME="${HOME:-/home/adminlocal}"           # compose.yaml lo usa para los secretos
export PATH="/usr/local/bin:/usr/bin:/bin"        # cron arranca con PATH mínimo
export LANG="C.UTF-8"                             # ruta con espacio y tildes

LOG_DIR="$BASE/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/docker_$(date +%F).log"

paso="${1:-}"
case "$paso" in
    credenciales|satelite|goes|ema|publicar) ;;
    *) echo "uso: $0 credenciales|satelite|goes|ema|publicar" >&2; exit 64 ;;
esac

cd "$BASE" || { echo "$(date '+%F %T') ERROR: no existe $BASE" >>"$LOG"; exit 1; }

{
    echo "----- $(date '+%F %T') inicio $paso"
    if [[ "$paso" == publicar ]]; then
        # Compila la web en el host (npm de miniconda) y sube dist/ + public/ a gh-pages.
        PATH="$HOME/miniconda3/bin:$PATH" /bin/bash ./publicar_pages.sh --sin-exportar
    else
        # -T: sin terminal (cron no tiene). --rm: el contenedor se borra al terminar.
        docker compose run --rm -T pipeline "$paso"
    fi
    rc=$?
    echo "----- $(date '+%F %T') fin $paso · salida $rc"
} >>"$LOG" 2>&1

find "$LOG_DIR" -name 'docker_*.log' -mtime +30 -delete 2>/dev/null
exit "$rc"
