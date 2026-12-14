#!/bin/bash
# entrypoint.sh — una pasada del pipeline del Observatorio dentro del contenedor.
# Equivale a cron_observatorio.sh sin lo que es propio de la PC de desarrollo
# (miniconda, HOME fijo, espera al job viejo, archivos de log, push a GitHub).
#
# Uso:  entrypoint.sh [credenciales|satelite|goes|ema|exportar|todo]
# Salida: 0 ok · 2 falló alguna descarga/ingesta · 1 falló la exportación
# Logs: a stdout/stderr (los recoge `docker logs` o el planificador).

set -uo pipefail

APP="${APP_DIR:-/app}"
PY="${PYTHON:-python}"
SECRETS="${SECRETS_DIR:-/run/secrets}"
TOKEN_FILE="$SECRETS/earthdata_token"     # token PO.DAAC (MUR)
APPEEARS_LOGIN="$HOME/.earthdata"         # usuario/contraseña AppEEARS (frente)

ts() { date '+%F %T'; }
estado=0
aviso() { echo "$(ts) AVISO: $1"; (( estado == 0 )) && estado=2; return 0; }
error() { echo "$(ts) ERROR: $1"; estado=1; return 0; }

cd "$APP" || { echo "$(ts) ERROR: no existe $APP"; exit 1; }

# Evitar corridas superpuestas del MISMO grupo (el lock vive en el volumen de datos).
# Grupos: db (ema, exportar, todo: escriben la SQLite) · satelite · goes.
# Así la corrida horaria de GOES no bloquea a la de EMA ni al revés.
paso="${1:-todo}"
case "$paso" in
    ema|exportar|todo) grupo=db ;;
    satelite|goes)     grupo="$paso" ;;
    *)                 grupo="" ;;        # credenciales o paso inválido: sin lock
esac
if [[ -n "$grupo" ]]; then
    exec 9>"$APP/data/.lock_$grupo" || { echo "$(ts) ERROR: $APP/data no es escribible"; exit 1; }
    if ! flock -n 9; then
        echo "$(ts) otra corrida de '$grupo' en curso, salgo"
        exit 0
    fi
fi

# --- Pasos -----------------------------------------------------------------
verificar() {   # $1 = token | login | (vacío = ambos)
    "$PY" pipeline/verificar_credenciales.py --token "$TOKEN_FILE" --login "$APPEEARS_LOGIN" \
        --dias-aviso 10 ${1:+--solo "$1"}
}

paso_credenciales() {
    # Paso propio para programar una vez por día: el código de salida ES la alerta
    verificar; local c=$?
    case $c in
        0) ;;
        3) aviso "token Earthdata vence en menos de 10 días" ;;
        *) error "credenciales Earthdata inutilizables (código $c)" ;;
    esac
}

paso_satelite() {
    # Revisión previa, cada credencial por separado: 3 = vence pronto (se descarga igual)
    local cred_token=0 cred_login=0
    verificar token; case $? in 0) ;; 3) aviso "token Earthdata vence en menos de 10 días" ;; *) cred_token=1 ;; esac
    verificar login || cred_login=1

    # MUR 1 km (PO.DAAC). El token se pasa solo a este proceso, no queda exportado.
    if (( cred_token )); then
        aviso "token Earthdata vencido o ilegible, salteo MUR"
    elif [[ -r "$TOKEN_FILE" ]]; then
        echo "$(ts) descarga MUR (PO.DAAC)"
        EARTHDATA_TOKEN="$(<"$TOKEN_FILE")" "$PY" pipeline/mur_podaac.py --dias 7 \
            || aviso "falló la descarga MUR"
        "$PY" pipeline/extraer_anom_podaac.py || aviso "falló la extracción de anomalía"
    else
        aviso "no hay secreto earthdata_token en $SECRETS, salteo MUR"
    fi

    echo "$(ts) descarga MODIS/VIIRS (GIBS)"
    "$PY" pipeline/descargar_gibs.py || aviso "errores en la descarga GIBS"

    # Frente de turbidez (experimental): AppEEARS con usuario/contraseña
    if [[ -f pipeline/frente/descargar_modis_aqua.py && -f pipeline/frente/frente_operativo.py ]]; then
        if (( cred_login )); then
            aviso "login AppEEARS inutilizable, salteo la descarga del frente (se procesa lo que haya)"
        else
            echo "$(ts) frente de turbidez: descarga AppEEARS"
            "$PY" pipeline/frente/descargar_modis_aqua.py || aviso "falló la descarga del frente"
        fi
        echo "$(ts) frente de turbidez: proceso"
        "$PY" pipeline/frente/frente_operativo.py || aviso "errores en el frente"
    else
        aviso "faltan los scripts del frente, salteo"
    fi
}

paso_goes() {
    # Frente de turbidez GOES-East (bucket público NOAA, sin cuenta). Un escaneo por hora,
    # solo de día (canales visibles). Se pasan TODAS las horas del día hasta la última
    # disponible: el script saltea las que ya tienen línea guardada, así una corrida
    # perdida se recupera sola en la siguiente.
    # Retraso de 30 min: el escaneo tarda en aparecer en S3. Si "ahora − 30 min" cae en el
    # día anterior (corridas de madrugada UTC), se completa ese día.
    local ini="${GOES_HORA_INI:-12}" fin="${GOES_HORA_FIN:-20}" ref="${GOES_AHORA:-now}"
    local fecha ultima horas="" h
    fecha=$(date -u -d "$ref -30 min" +%F) || { error "GOES_AHORA inválido: $ref"; return; }
    ultima=$(( 10#$(date -u -d "$ref -30 min" +%H) ))
    (( ultima > fin )) && ultima=$fin
    for (( h = ini; h <= ultima; h++ )); do horas+="$(printf '%02d:00' "$h"),"; done
    if [[ -z "$horas" ]]; then
        echo "$(ts) GOES: todavía no hay escaneos diurnos para $fecha (desde ${ini}:00 UTC)"
        return
    fi
    echo "$(ts) frente de turbidez GOES: $fecha, horas UTC ${horas%,}"
    "$PY" pipeline/frente/experimento_goes.py --fecha "$fecha" --horas "${horas%,}" \
        || aviso "errores en el frente GOES"
}

paso_ema() {
    echo "$(ts) ingesta INUMET EMA"
    "$PY" pipeline/ingesta_inumet_ema.py || aviso "falló la ingesta EMA, se exporta con lo que haya"
}

exportar_obs() {
    echo "$(ts) exportación observaciones → public/"
    "$PY" pipeline/exportar_observaciones.py || error "falló exportar_observaciones"
}

exportar_sat() {
    # `satelite` (diario) y `goes` (horario) publican el mismo indice.json y limpian la
    # misma carpeta: si corrieran a la vez, uno podría borrar un archivo que el otro acaba
    # de escribir. Este lock los pone en fila (espera hasta 10 min, no se saltea).
    echo "$(ts) exportación satélite → public/"
    (
        flock -w 600 8 || { echo "$(ts) AVISO: otra exportación satelital no terminó en 10 min"; exit 3; }
        "$PY" pipeline/exportar_satelite.py
    ) 8>"$APP/data/.lock_exportar_satelite"
    # 1 = error o nada para publicar (no pisa el índice) · 3 = no consiguió el turno
    case $? in 0) ;; *) aviso "exportar_satelite no publicó (sin datos nuevos, error o sin turno)" ;; esac
}

# --- Despacho --------------------------------------------------------------
# Cada exportación va con su paso: la corrida horaria de EMA no toca satélite
# (si no, terminaría siempre en 2 por "nada nuevo que publicar").
echo "===== $(ts) inicio · paso=$paso ====="
case "$paso" in
    credenciales) paso_credenciales ;;
    satelite) paso_satelite; exportar_sat ;;
    goes)     paso_goes; exportar_sat ;;
    ema)      paso_ema; exportar_obs ;;
    exportar) exportar_obs; exportar_sat ;;
    todo)     paso_satelite; paso_goes; paso_ema; exportar_obs; exportar_sat ;;
    *) echo "Uso: $0 [credenciales|satelite|goes|ema|exportar|todo]"; exit 64 ;;
esac
echo "===== $(ts) fin · estado=$estado ====="
exit "$estado"
