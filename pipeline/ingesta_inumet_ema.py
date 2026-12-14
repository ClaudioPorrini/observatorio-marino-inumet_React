"""
ingesta_inumet_ema.py
=====================
Ingesta de estaciones automáticas INUMET desde el endpoint público de estado actual:

    https://www.inumet.gub.uy/reportes/estadoActual/datos_inumet_ui_publica.mch

Reemplaza a ingesta_inumet_catalogo.py (catálogo CKAN: humedad con formato
cambiado, precipitación y presión con 404).

Formato del endpoint (JSON plano, sin compresión, ~370 KB):
    estaciones[j]          metadatos de la estación j (id, idStr, lat/lon, gerencia, ...)
    variables[i]           metadatos de la variable i (idStr, unidad, ...)
    fechas[k]              instantes ISO con offset (-03:00), últimas 72 h horarias
    observaciones[i]       bloque de la variable i (MISMO ORDEN que variables)
        .iFechas[t]        índice en `fechas` de la columna t
        .datos[j][t]       valor (string o null) de la estación j (MISMO ORDEN que estaciones)

La alineación es solo por posición (no hay ids dentro de observaciones), así que
se valida la forma completa antes de insertar: si no cierra, no se inserta nada.

Como el endpoint trae siempre 72 h, cada corrida se solapa con la anterior;
el UNIQUE(station_id, variable, sample_time, source) evita duplicados. Alcanza
con correrlo al menos una vez por día; horario es lo razonable.

Uso:
    python3 pipeline/ingesta_inumet_ema.py                    # baja del endpoint
    python3 pipeline/ingesta_inumet_ema.py --archivo datos.mch  # lee un JSON local
    python3 pipeline/ingesta_inumet_ema.py --solo-csv         # no toca la DB

Salida: 0 = ok · 2 = falló descarga, formato o inserción
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

# ──────────────────────────────────────────────────────────
# RUTAS (ancladas a la raíz del proyecto: pipeline/..)
# ──────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "inumet_ema"
RAW_ULTIMO = RAW_DIR / "estado_actual_ultimo.json"
CSV_SALIDA = RAW_DIR / "inumet_ema_observaciones.csv"   # solo con --solo-csv

URL = os.environ.get(
    "INUMET_EMA_URL",
    "https://www.inumet.gub.uy/reportes/estadoActual/datos_inumet_ui_publica.mch",
)

SOURCE = "INUMET EMA (estado actual)"
INSTITUTION = "InUMet"          # debe coincidir con institutions.authorized del esquema

# ──────────────────────────────────────────────────────────
# FILTRO DE ESTACIONES
# Solo automáticas operadas por INUMET dentro de Uruguay.
# Quedan fuera: SMN (AR), BR, INIA, CAISA, las convencionales (tipoAutomatica=False,
# que duplican sitio con su G3/G4) y Antártida (fuera de la caja).
# ──────────────────────────────────────────────────────────
GERENCIAS = {"INUMET"}
BBOX_UY = {"lat_min": -35.2, "lat_max": -29.9, "lon_min": -58.6, "lon_max": -53.0}

# ──────────────────────────────────────────────────────────
# VARIABLES: idStr INUMET → (nombre estándar, unidad)
# Unidades de la base. El viento llega en nudos y se convierte a km/h (ver NUDOS_A_KMH).
# Variables nuevas del endpoint que no estén acá se ignoran con aviso.
# ──────────────────────────────────────────────────────────
VARIABLES: dict[str, tuple[str, str]] = {
    "TempAire":        ("air_temperature",     "°C"),
    "TempPtoRocio":    ("dew_point",           "°C"),
    "HumRelativa":     ("relative_humidity",   "%"),
    "PresAtmMar":      ("pressure",            "hPa"),
    "precipHoraria":   ("precipitation",       "mm"),
    "R3":              ("precipitation_24h",   "mm"),
    "IntViento":       ("wind_speed",          "km/h"),
    "DirViento":       ("wind_direction",      "°"),
    "IntRafaga":       ("wind_gust",           "km/h"),
    "IntVientMaxHora": ("wind_speed_max_hour", "km/h"),
    "Visibilidad":     ("visibility",          "km"),
}

# INUMET publica el viento en nudos; se guarda en km/h (misma unidad que el catálogo
# anterior y que muestra la web). Factor exacto: 1 nudo = 1,852 km/h.
NUDOS_A_KMH = 1.852
EN_NUDOS = {"IntViento", "IntRafaga", "IntVientMaxHora"}
VARIABLES_VIENTO = {VARIABLES[k][0] for k in EN_NUDOS}

# Para registrar en la tabla `variables` las que todavía no estén (el exportador solo
# publica variables registradas, con su rango físico válido). (etiqueta, mín, máx)
META_NUEVAS: dict[str, tuple[str, float, float]] = {
    "dew_point":           ("Temperatura de punto de rocío",  -30.0,  40.0),
    "wind_speed_max_hour": ("Viento máximo horario",            0.0, 300.0),   # km/h
    "precipitation_24h":   ("Precipitación 24 h (R3)",          0.0, 500.0),
    "wind_gust":           ("Ráfaga",                           0.0, 300.0),   # km/h
    "visibility":          ("Visibilidad",                      0.0, 100.0),
}

# Valores no numéricos conocidos
TRAZA = "TRAZA"            # precipitación inapreciable → 0.0 con qc_flag TRAZA
DIR_VARIABLE = "variable"  # dirección de viento variable → se descarta

_HDR = {"User-Agent": "ObservatorioMarino-INUMET/4.0", "Accept": "application/json,*/*"}


# ──────────────────────────────────────────────────────────
def descargar(timeout: int = 60) -> dict:
    r = requests.get(URL, headers=_HDR, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    RAW_ULTIMO.write_text(r.text, encoding="utf-8")
    return data


def validar(d: dict) -> None:
    """Corta con ValueError si la forma no permite alinear por posición."""
    for k in ("estaciones", "variables", "fechas", "observaciones"):
        if not isinstance(d.get(k), list):
            raise ValueError(f"falta la lista '{k}'")
    n_est, n_var, n_fec = len(d["estaciones"]), len(d["variables"]), len(d["fechas"])
    if len(d["observaciones"]) != n_var:
        raise ValueError(f"observaciones={len(d['observaciones'])} ≠ variables={n_var}")
    for i, (var, blq) in enumerate(zip(d["variables"], d["observaciones"])):
        ifec, datos = blq.get("iFechas"), blq.get("datos")
        if not isinstance(ifec, list) or not isinstance(datos, list):
            raise ValueError(f"bloque {i} ({var.get('idStr')}) sin iFechas/datos")
        if len(datos) != n_est:
            raise ValueError(f"{var.get('idStr')}: {len(datos)} filas ≠ {n_est} estaciones")
        if any(not (0 <= t < n_fec) for t in ifec):
            raise ValueError(f"{var.get('idStr')}: iFechas fuera de rango")
        if any(fila is not None and len(fila) != len(ifec) for fila in datos):
            raise ValueError(f"{var.get('idStr')}: filas de largo ≠ iFechas")


def _slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto).strip().lower()).encode("ascii", "ignore").decode()
    return "_".join("".join(c if c.isalnum() else " " for c in t).split())


def _station_id(est: dict) -> str:
    return f"inumet_ema_{_slug(est['idStr'])}"


def _seleccionar(est: dict) -> bool:
    lat, lon = est.get("latitud"), est.get("longitud")
    return (
        est.get("gerencia") in GERENCIAS
        and est.get("tipoAutomatica") is True
        and lat is not None and lon is not None
        and BBOX_UY["lat_min"] <= lat <= BBOX_UY["lat_max"]
        and BBOX_UY["lon_min"] <= lon <= BBOX_UY["lon_max"]
    )


def normalizar(d: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    estaciones = d["estaciones"]
    fechas_utc = pd.to_datetime(pd.Series(d["fechas"]), utc=True, format="ISO8601")
    fechas_str = fechas_utc.dt.strftime("%Y-%m-%dT%H:%M:%SZ").tolist()
    recv = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    sel = [j for j, e in enumerate(estaciones) if _seleccionar(e)]

    sta_rows = []
    for j in sel:
        e = estaciones[j]
        meta = {k: e.get(k) for k in (
            "id", "idStr", "codigoOMM", "idOACI", "altitud", "estado", "gerencia",
            "tipoAeronautica",
        )}
        sta_rows.append({
            "station_id":    _station_id(e),
            "station_name":  e.get("displayNamePublic") or e.get("nombre"),
            "institution":   INSTITUTION,
            "source":        SOURCE,
            "site_type":     "EMA",
            "lat":           float(e["latitud"]),
            "lon":           float(e["longitud"]),
            "metadata_json": json.dumps(meta, ensure_ascii=False),
        })
    stations_df = pd.DataFrame(sta_rows)
    if not stations_df.empty and stations_df["station_id"].duplicated().any():
        dups = stations_df.loc[stations_df["station_id"].duplicated(), "station_id"].tolist()
        raise ValueError(f"station_id duplicados tras slug: {dups}")

    obs_rows = []
    ignoradas, descartes = [], {"no_numerico": 0, "dir_variable": 0}
    for var, blq in zip(d["variables"], d["observaciones"]):
        clave = var.get("idStr")
        if clave not in VARIABLES:
            ignoradas.append(clave)
            continue
        nombre, unidad = VARIABLES[clave]
        cols = [fechas_str[t] for t in blq["iFechas"]]
        for j in sel:
            fila = blq["datos"][j]
            if fila is None:
                continue
            sid = _station_id(estaciones[j])
            for t, crudo in enumerate(fila):
                if crudo is None or crudo == "":
                    continue
                qc = "RAW"
                s = str(crudo).strip()
                if s.upper() == TRAZA:
                    valor, qc = 0.0, "TRAZA"
                elif s.lower() == DIR_VARIABLE:
                    descartes["dir_variable"] += 1
                    continue
                else:
                    try:
                        valor = float(s.replace(",", "."))
                    except ValueError:
                        descartes["no_numerico"] += 1
                        continue
                    if clave in EN_NUDOS:
                        valor = round(valor * NUDOS_A_KMH, 1)
                obs_rows.append((sid, nombre, valor, unidad, cols[t], recv, qc, SOURCE, None))

    obs_df = pd.DataFrame(obs_rows, columns=[
        "station_id", "variable", "value", "unit", "sample_time",
        "recv_time", "qc_flag", "source", "raw_json",
    ])

    if ignoradas:
        print(f"  ⚠️  Variables del endpoint sin mapear (ignoradas): {ignoradas}")
    if any(descartes.values()):
        print(f"  Descartados: {descartes}")
    print(f"  Estaciones seleccionadas: {len(sel)} de {len(estaciones)}")
    if not obs_df.empty:
        print(f"  Ventana: {obs_df['sample_time'].min()} → {obs_df['sample_time'].max()} (UTC)")
    return stations_df, obs_df


def migrar_nudos(db_path) -> None:
    """Convierte a km/h el viento EMA que quedó guardado en nudos (corridas del 11-dic-2026,
    antes de pasar a km/h). Solo toca filas con unit = 'kt': correrla de nuevo no hace nada."""
    import sqlite3

    marcas = ",".join("?" * len(VARIABLES_VIENTO))
    con = sqlite3.connect(db_path, timeout=30)
    try:
        cur = con.execute(
            f"UPDATE observations SET value = ROUND(value * ?, 1), unit = 'km/h' "
            f"WHERE source = ? AND unit = 'kt' AND variable IN ({marcas})",
            (NUDOS_A_KMH, SOURCE, *sorted(VARIABLES_VIENTO)))
        con.commit()
        if cur.rowcount:
            print(f"  viento: {cur.rowcount:,} filas guardadas en nudos pasadas a km/h")
    except sqlite3.Error as e:
        print(f"  ⚠️  no se pudo convertir el viento viejo a km/h: {e}")
    finally:
        con.close()


def registrar_variables(db_path) -> None:
    """Pone en la tabla `variables` lo que esta ingesta necesita para publicarse:
      - variables nuevas (META_NUEVAS) que falten → se insertan con etiqueta y rango
      - variables existentes con otra unidad → se corrige la unidad (la web toma la unidad
        de esta tabla para los encabezados)
    Etiquetas y rangos de variables ya registradas no se tocan. Si la tabla no existe,
    o tiene columnas obligatorias que no conozco, avisa y sigue."""
    import sqlite3

    con = sqlite3.connect(db_path, timeout=30)
    try:
        info = con.execute("PRAGMA table_info(variables)").fetchall()
        if not info:
            print("  ⚠️  la base no tiene tabla `variables`: no se registran variables")
            return
        cols = {r[1] for r in info}
        existentes = dict(con.execute("SELECT variable, unit FROM variables").fetchall())
        for nombre, unidad in VARIABLES.values():
            if nombre in existentes:
                if existentes[nombre] != unidad:
                    con.execute("UPDATE variables SET unit = ? WHERE variable = ?", (unidad, nombre))
                    print(f"  variables: {nombre} unidad {existentes[nombre]!r} → {unidad!r}")
            elif nombre in META_NUEVAS:
                etiqueta, lo, hi = META_NUEVAS[nombre]
                campos = {"variable": nombre, "label": etiqueta, "unit": unidad,
                          "min_valid": lo, "max_valid": hi}
                campos = {k: v for k, v in campos.items() if k in cols}
                con.execute(f"INSERT INTO variables ({', '.join(campos)}) "
                            f"VALUES ({', '.join('?' * len(campos))})", tuple(campos.values()))
                print(f"  variables: registrada {nombre} ({etiqueta}, {unidad})")
            else:
                print(f"  ⚠️  variables: {nombre} no está registrada y no tengo su etiqueta/rango")
        con.commit()
    except sqlite3.Error as e:
        print(f"  ⚠️  no se pudo actualizar `variables`: {e}")
    finally:
        con.close()


# ──────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--archivo", type=Path, help="leer JSON local en vez de descargar")
    ap.add_argument("--solo-csv", action="store_true", help=f"no tocar la DB; escribe {CSV_SALIDA}")
    args = ap.parse_args()

    print(f"→ INUMET EMA · {args.archivo or URL}")
    try:
        d = json.loads(args.archivo.read_text(encoding="utf-8")) if args.archivo else descargar()
        validar(d)
        stations_df, obs_df = normalizar(d)
    except Exception as e:  # descarga, JSON o forma
        print(f"❌ {type(e).__name__}: {e}")
        return 2

    if obs_df.empty:
        print("❌ Sin observaciones para las estaciones seleccionadas.")
        return 2

    resumen = obs_df.groupby("variable").size().sort_index()
    print("  Observaciones por variable:")
    for v, n in resumen.items():
        print(f"    {v:22} {n:6,}")

    if args.solo_csv:
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        obs_df.to_csv(CSV_SALIDA, index=False)
        stations_df.to_csv(CSV_SALIDA.with_name("inumet_ema_estaciones.csv"), index=False)
        print(f"✅ CSV: {CSV_SALIDA}")
        return 0

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import db_utils
        db_utils.init_db()
        registrar_variables(db_utils.DB_PATH)
        migrar_nudos(db_utils.DB_PATH)
        db_utils.upsert_stations(stations_df)
        nuevas = db_utils.insert_observations(obs_df)
    except Exception as e:
        print(f"❌ DB: {type(e).__name__}: {e}")
        return 2

    print(f"✅ DB {getattr(db_utils, 'DB_PATH', '?')}")
    print(f"   Estaciones: {len(stations_df)} · observaciones nuevas: {nuevas:,} de {len(obs_df):,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
