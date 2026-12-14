#!/usr/bin/env python3
"""
frente_operativo.py — frente de turbidez operativo con MODIS Aqua (EXPERIMENTAL).

Procesa los NC diarios que dejó descargar_modis_aqua.py, sobre la grilla de Gastón
(recorte del NC, máscara sin relleno), y deja:
    <salida>/frente_aqua.csv                    una fila por día procesado (clear y cloudy)
    <salida>/png/frente_aqua_YYYYMMDD.png       solo días "clear" con frente (lo único que se publica)

Calidad: "clear", "cloudy" o "sin_frente" (subregión despejada pero el algoritmo no encontró frente).

Cada día se procesa una sola vez (salvo --reprocesar). Para publicar, filtrar calidad == "clear".

Uso:
    python pipeline/frente/frente_operativo.py
    python pipeline/frente/frente_operativo.py --reprocesar --desde 2026-05-01
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frente_nucleo import detectar_frente, graficar_frente, params_variante          # noqa: E402
from experimento_frente import indice_fechas_modis, leer_modis, mascara_gaston, recorte_gaston  # noqa: E402

PROYECTO = Path(__file__).resolve().parents[2]
VARIANTE = "pct"         # umbral de nubes 0,20: el "20" de la v1 leído como 20 % (a confirmar con Gastón)
PATRON = "MYD09GA.061_aqua_*.nc"


def main() -> int:
    ap = argparse.ArgumentParser(description="Frente de turbidez operativo (MODIS Aqua, experimental).")
    ap.add_argument("--modis", type=Path, default=PROYECTO / "data" / "modis",
                    help="carpeta con los NC diarios y land_mask_modis.mat / lat_modis.csv / lon_modis.csv")
    ap.add_argument("--salida", type=Path, default=PROYECTO / "data" / "frente_turbidez")
    ap.add_argument("--desde"); ap.add_argument("--hasta")
    ap.add_argument("--reprocesar", action="store_true", help="volver a procesar días ya en el CSV")
    a = ap.parse_args()

    for req in ("land_mask_modis.mat", "lat_modis.csv", "lon_modis.csv"):
        if not (a.modis / req).exists():
            print(f"ERROR: falta {a.modis / req} (copiar la máscara de Gastón a esa carpeta)"); return 1
    if a.salida.is_symlink():
        print(f"ERROR: {a.salida} es un link (a {a.salida.resolve()}). Borrar SOLO el link "
              f"(rm \"{a.salida}\", sin barra final) para no escribir en la carpeta vieja."); return 1
    (a.salida / "png").mkdir(parents=True, exist_ok=True)

    csv = a.salida / "frente_aqua.csv"
    tabla = pd.read_csv(csv, dtype={"fecha": str}) if csv.exists() else pd.DataFrame()
    hechas = set() if (a.reprocesar or tabla.empty) else set(tabla["fecha"])

    indice = indice_fechas_modis(a.modis, PATRON)
    fechas = sorted(f for f in indice
                    if f not in hechas and (not a.desde or f >= a.desde) and (not a.hasta or f <= a.hasta))
    print(f"MODIS Aqua: {len(indice)} día(s) en {a.modis.name}/, {len(fechas)} por procesar")
    if not fechas:
        return 0

    p = params_variante(VARIANTE)
    cache: dict[Path, tuple] = {}
    filas, errores = [], 0
    for fecha in fechas:
        nc = indice[fecha]
        try:
            red, nir, lon2d, lat2d, lat, lon = leer_modis(nc, fecha)
            rs, cs = recorte_gaston(a.modis, lat, lon)
            red, nir, lon2d, lat2d = red[rs, cs], nir[rs, cs], lon2d[rs, cs], lat2d[rs, cs]
            if nc not in cache:
                cache[nc] = mascara_gaston(a.modis, lat[rs], lon[cs], red.shape)
            res = detectar_frente(red, nir, lon2d, lat2d, cache[nc][0], p)
        except Exception as e:
            print(f"   {fecha} — ERROR: {e}"); errores += 1; continue

        calidad = res["quality"]
        if calidad == "clear" and np.isnan(res["area_km2"]):
            calidad = "sin_frente"     # despejado pero sin frente detectado: no se publica
        fila = {
            "fecha": fecha, "calidad": calidad,
            "validos_sub": round(res["n_valid"] / res["n_total"], 3) if res["n_total"] else np.nan,
            "area_km2": None if np.isnan(res["area_km2"]) else round(res["area_km2"], 1),
            "dist_km":  None if np.isnan(res["dist_km"])  else round(res["dist_km"], 1),
            "lon_cut":  None if np.isnan(res["lon_cut"])  else round(res["lon_cut"], 3),
            "variante": VARIANTE, "fuente": nc.name, "mensaje": res["mensaje"],
            "procesado": datetime.now().isoformat(timespec="seconds"),
        }
        filas.append(fila)
        png = a.salida / "png" / f"frente_aqua_{fecha.replace('-', '')}.png"
        if res["quality"] == "clear" and not np.isnan(res["area_km2"]):
            graficar_frente(res, lon2d, lat2d, "MODIS Aqua (experimental)", fecha, png, p)
        else:
            png.unlink(missing_ok=True)          # si al reprocesar dejó de ser "clear", que no quede publicado
        print(f"   {fecha} {fila['calidad']:6s} área={fila['area_km2']} dist={fila['dist_km']} NCL={fila['lon_cut']}")

    if filas:
        nuevo = pd.DataFrame(filas)
        if not tabla.empty:
            tabla = tabla[~tabla["fecha"].isin(nuevo["fecha"])]
            nuevo = pd.concat([tabla, nuevo], ignore_index=True)
        nuevo = nuevo.sort_values("fecha").reset_index(drop=True)
        tmp = csv.with_name(csv.name + ".tmp")
        nuevo.to_csv(tmp, index=False)
        tmp.replace(csv)
        n_clear = int((nuevo["calidad"] == "clear").sum())
        print(f"Tabla: {csv} ({len(nuevo)} días, {n_clear} clear)")
    print(f"Resumen: {len(filas)} procesado(s), {errores} error(es)")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
