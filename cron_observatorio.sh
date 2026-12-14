#!/bin/bash
# cron_observatorio.sh — ingesta INUMET + publicación a GitHub Pages
# Pensado para cron: no depende de conda activado ni de la sesión.
# Uso manual:  /bin/bash "/home/adminlocal/Documents/Proyectos Inumet/observatorio/cron_observatorio.sh"

set -uo pipefail

# --- Entorno fijo (cron arranca con PATH mínimo) ---------------------------
export HOME="/home/adminlocal"
export PATH="/home/adminlocal/miniconda3/bin:/usr/local/bin:/usr/bin:/bin"
export LANG="C.UTF-8"          # rutas con tildes ("Estación marítima")

# --- Rutas (ajustar si algún script está en otra carpeta) ------------------
BASE="/home/adminlocal/Documents/Proyectos Inumet/observatorio"
PYTHON="/home/adminlocal/miniconda3/bin/python"
INGESTA="$BASE/pipeline/ingesta_inumet_ema.py"
PUBLICAR="$BASE/publicar_pages.sh"
LOG_DIR="$BASE/logs"
LOCK="/tmp/cron_observatorio.lock"
MUR_PODAAC="$BASE/pipeline/mur_podaac.py"
EXTRAER_ANOM="$BASE/pipeline/extraer_anom_podaac.py"
TOKEN_FILE="$HOME/.config/observatorio/earthdata_token"
GIBS="$BASE/pipeline/descargar_gibs.py"
# Frente de turbidez (experimental). AppEEARS usa usuario/contraseña de ~/.earthdata,
# no el token de PO.DAAC.
FRENTE_DESC="$BASE/pipeline/frente/descargar_modis_aqua.py"
FRENTE_OPER="$BASE/pipeline/frente/frente_operativo.py"

# Job viejo de las 18:00 al que hay que esperar
JOB_VIEJO="actualizar_observatorio.sh"
ESPERA_MAX_MIN=90

mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/cron_$(date +%F).log"
exec >>"$LOG" 2>&1

ts() { date '+%F %T'; }
echo "===== $(ts) inicio ====="

# --- Evitar corridas superpuestas -------------------------------------------
exec 9>"$LOCK"
if ! flock -n 9; then
    echo "$(ts) otra corrida en curso, salgo"
    exit 0
fi

# --- Chequeo de que existe lo que vamos a correr ----------------------------
# (el frente NO va acá: si faltara, abortaría todo el cron; se chequea en su bloque)
for f in "$INGESTA" "$PUBLICAR" "$MUR_PODAAC" "$EXTRAER_ANOM" "$GIBS"; do
    [[ -f "$f" ]] || { echo "$(ts) ERROR: no existe $f"; exit 1; }
done

# --- Esperar a que terminen las descargas viejas ----------------------------
esperado=0
while pgrep -f "$JOB_VIEJO" >/dev/null; do
    if (( esperado >= ESPERA_MAX_MIN )); then
        echo "$(ts) AVISO: $JOB_VIEJO sigue corriendo tras ${ESPERA_MAX_MIN} min, sigo igual"
        break
    fi
    (( esperado == 0 )) && echo "$(ts) esperando a $JOB_VIEJO..."
    sleep 60
    (( esperado++ ))
done

cd "$BASE" || exit 1
estado=0

# --- 0. MUR 1 km desde PO.DAAC --------------------------------------------
# mur_podaac.py escribe en data/raw/nc4 relativo al cwd → $BASE/data/raw/nc4
if [[ -r "$TOKEN_FILE" ]]; then
    export EARTHDATA_TOKEN="$(<"$TOKEN_FILE")"
    echo "$(ts) descarga MUR (PO.DAAC)"
    "$PYTHON" "$MUR_PODAAC" --dias 7 || { echo "$(ts) AVISO: falló la descarga MUR"; estado=2; }
    "$PYTHON" "$EXTRAER_ANOM" || { echo "$(ts) AVISO: falló la extracción de anomalía"; estado=2; }
else
    echo "$(ts) AVISO: no hay token en $TOKEN_FILE, salteo MUR"
    estado=2
fi

# --- 0b. MODIS/VIIRS color real desde NASA GIBS (sin token) ----------------
echo "$(ts) descarga MODIS/VIIRS (GIBS)"
"$PYTHON" "$GIBS" || { echo "$(ts) AVISO: errores en la descarga GIBS"; estado=2; }

# --- 0c. Frente de turbidez, MODIS Aqua (experimental) ---------------------
# La descarga no espera a AppEEARS: envía pedidos y baja los que ya terminaron;
# lo pendiente se completa en la corrida siguiente. Después se procesan los días nuevos.
if [[ -f "$FRENTE_DESC" && -f "$FRENTE_OPER" ]]; then
    echo "$(ts) frente de turbidez: descarga AppEEARS"
    "$PYTHON" "$FRENTE_DESC" || { echo "$(ts) AVISO: falló la descarga del frente"; estado=2; }
    echo "$(ts) frente de turbidez: proceso"
    "$PYTHON" "$FRENTE_OPER" || { echo "$(ts) AVISO: errores en el frente"; estado=2; }
else
    echo "$(ts) AVISO: faltan los scripts del frente, salteo"
fi

# --- 1. Ingesta (si falla, se publica igual con lo que haya) ----------------
echo "$(ts) ingesta INUMET"
if ! "$PYTHON" "$INGESTA"; then
    echo "$(ts) AVISO: falló la ingesta, publico con datos existentes"
    estado=2
fi

# --- 2. Publicación ---------------------------------------------------------
echo "$(ts) publicación"
if ! /bin/bash "$PUBLICAR"; then
    echo "$(ts) ERROR: falló la publicación"
    estado=1
fi

# --- Limpieza de logs viejos ------------------------------------------------
find "$LOG_DIR" -name 'cron_*.log' -mtime +30 -delete

echo "===== $(ts) fin (estado=$estado) ====="
exit $estado