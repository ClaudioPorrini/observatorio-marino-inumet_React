#!/usr/bin/env python3
"""
movimiento_frente.py — cómo se mueve el frente de turbidez a lo largo de un día (GOES).

Lee las líneas de frente que guarda experimento_goes.py (lineas/g16|g19_YYYYMMDD_HHMM.json)
y, entre cada par de escaneos consecutivos, calcula el desplazamiento del frente:

  * Para cada punto del frente en t2, la distancia al punto más cercano del frente en t1.
  * Signo: + si ese punto quedó FUERA de la pluma de t1 (el frente avanzó, la pluma creció),
           − si quedó DENTRO (el frente retrocedió).
  * Desplazamiento del par = mediana de esas distancias con signo (robusta a pedazos de
    frente que aparecen o desaparecen por nubes). Velocidad = desplazamiento / Δt.

Se calcula para todo el frente y solo para el lado uruguayo (lat > −35,5), que es el que
importa para la costa y donde está el NCL.

Ojo con la interpretación: Otsu recalcula el umbral en cada escaneo, así que parte del
"movimiento" entre dos imágenes es ruido del método (y la resolución de GOES es de ~1,5–2 km).
Por eso también se da la serie suavizada (media móvil de 3 escaneos) y se marcan los pares
con alguna imagen "cloudy".

Uso:
    python pipeline/frente/movimiento_frente.py --fecha 2024-10-26
    python pipeline/frente/movimiento_frente.py --fecha 2024-10-26 --solo-clear --gif

Salidas (en --salida, por defecto data/frente_experimental_goes/movimiento/):
    movimiento_YYYYMMDD.csv     una fila por escaneo, con el desplazamiento respecto del anterior
    abanico_YYYYMMDD.png        todas las líneas de frente del día, coloreadas por hora
    series_YYYYMMDD.png         área, extremo este, NCL y velocidad en el día
    animacion_YYYYMMDD.gif      (con --gif) las figuras de cada escaneo en secuencia
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

PROYECTO = Path(__file__).resolve().parents[2]
LAT_UY = -35.5
KX, KY = 111.0 * np.cos(np.radians(-35.0)), 111.0     # km por grado (plano local, válido en la región)


def cargar_lineas(carpeta: Path, fecha: str) -> list[dict]:
    compacta = fecha.replace("-", "")
    out = []
    for f in sorted(carpeta.glob(f"g1[69]_{compacta}_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        d["t"] = datetime.strptime(d["escaneo_utc"], "%Y-%m-%dT%H:%M:%SZ")
        d["flon"], d["flat"] = np.asarray(d["flon"], float), np.asarray(d["flat"], float)
        d["archivo"] = f.name
        out.append(d)
    return sorted(out, key=lambda d: d["t"])


def pluma(d: dict):
    from shapely import wkt
    return wkt.loads(d["pluma_wkt"]) if d.get("pluma_wkt") else None


def desplazamiento(d1: dict, d2: dict, solo_uy: bool) -> dict | None:
    """Mediana del desplazamiento con signo del frente de d2 respecto del de d1 (km)."""
    import shapely
    from scipy.spatial import cKDTree

    x1, y1, x2, y2 = d1["flon"], d1["flat"], d2["flon"], d2["flat"]
    if solo_uy:
        s1, s2 = y1 > LAT_UY, y2 > LAT_UY
        x1, y1, x2, y2 = x1[s1], y1[s1], x2[s2], y2[s2]
    p1 = pluma(d1)
    if x1.size < 10 or x2.size < 10 or p1 is None:
        return None
    dist, _ = cKDTree(np.column_stack((x1 * KX, y1 * KY))).query(np.column_stack((x2 * KX, y2 * KY)))
    dentro = shapely.contains_xy(p1, x2, y2)
    con_signo = np.where(dentro, -dist, dist)
    return {
        "desp_km": float(np.median(con_signo)),
        "desp_p25_km": float(np.percentile(con_signo, 25)),
        "desp_p75_km": float(np.percentile(con_signo, 75)),
        "frac_avance": float(np.mean(~dentro)),
    }


def extremo_este(d: dict) -> float | None:
    sel = d["flat"] > LAT_UY
    return float(d["flon"][sel].max()) if sel.any() else None


def graficar_abanico(lineas: list[dict], modis_dir: Path, png: Path, titulo: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import cm, colors

    fig, ax = plt.subplots(figsize=(13, 9))
    try:                                                  # costa (contorno de la máscara de Gastón)
        import h5py
        lat_g = pd.read_csv(modis_dir / "lat_modis.csv", header=None).values.ravel()
        lon_g = pd.read_csv(modis_dir / "lon_modis.csv", header=None).values.ravel()
        with h5py.File(modis_dir / "land_mask_modis.mat", "r") as f:
            mask = np.array(f[list(f.keys())[0]]).astype(float)
        ax.contourf(lon_g, lat_g, mask, levels=[0.5, 1.5], colors=["#f5f5dc"], zorder=1)
        ax.contour(lon_g, lat_g, mask, levels=[0.5], colors="gray", linewidths=0.6, zorder=2)
    except Exception as e:
        print(f"   (sin costa en el abanico: {e})")
    horas = [d["t"].hour + d["t"].minute / 60 for d in lineas]
    norma = colors.Normalize(min(horas), max(horas))
    for d, h in zip(lineas, horas):
        if d["flon"].size:
            ls = "-" if d["calidad"] == "clear" else ":"
            ax.plot(d["flon"], d["flat"], color=cm.viridis(norma(h)), lw=1.2, ls=ls, zorder=3)
    sm = cm.ScalarMappable(norm=norma, cmap="viridis")
    fig.colorbar(sm, ax=ax, shrink=0.7, label="hora UTC (línea punteada = escaneo cloudy)")
    ax.set_xlim(-58.5, -53.0); ax.set_ylim(-36.5, -33.5)
    ax.set_aspect(1.0 / np.cos(np.radians(-35)))
    ax.grid(True, linestyle=":", alpha=0.4)
    ax.set_title(titulo)
    fig.savefig(png, dpi=110, bbox_inches="tight")
    plt.close(fig)


def graficar_series(t: pd.DataFrame, png: Path, titulo: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axs = plt.subplots(4, 1, figsize=(11, 11), sharex=True)
    x = t["hora_utc"]
    clear = t["calidad"] == "clear"
    for ax, col, et in zip(axs, ["area_km2", "este_uy", "lon_cut", "vel_uy_kmh"],
                           ["área pluma (km²)", "extremo este, lado UY (°)", "NCL (°)", "velocidad lado UY (km/h)"]):
        ax.plot(x, t[col], color="lightgray", lw=1, zorder=1)
        ax.scatter(x[clear], t.loc[clear, col], s=14, color="tab:blue", label="clear", zorder=2)
        ax.scatter(x[~clear], t.loc[~clear, col], s=14, color="tab:orange", label="cloudy / otro", zorder=2)
        if col == "vel_uy_kmh":
            ax.plot(x, t["vel_uy_kmh_suav"], color="black", lw=1.5, label="media móvil (3)", zorder=3)
            ax.axhline(0, color="gray", lw=0.8)
        ax.set_ylabel(et)
        ax.grid(True, linestyle=":", alpha=0.5)
    axs[0].legend(fontsize=8, loc="best")
    axs[-1].legend(fontsize=8, loc="best")
    axs[-1].set_xlabel("hora UTC")
    fig.suptitle(titulo)
    fig.tight_layout()
    fig.savefig(png, dpi=110)
    plt.close(fig)


def armar_gif(carpeta_png: Path, fecha: str, destino: Path, escala: float = 0.5, ms: int = 450) -> int:
    from PIL import Image

    compacta = fecha.replace("-", "")
    pngs = sorted(p for p in carpeta_png.glob(f"g1[69]_{compacta}_*.png"))
    if not pngs:
        return 0
    cuadros = []
    for p in pngs:
        with Image.open(p) as im:
            im = im.convert("RGB")
            cuadros.append(im.resize((int(im.width * escala), int(im.height * escala))))
    cuadros[0].save(destino, save_all=True, append_images=cuadros[1:], duration=ms, loop=0, optimize=True)
    return len(cuadros)


def main() -> int:
    ap = argparse.ArgumentParser(description="Movimiento del frente de turbidez en el día (GOES).")
    ap.add_argument("--fecha", required=True, help="YYYY-MM-DD")
    ap.add_argument("--goes", type=Path, default=PROYECTO / "data" / "frente_experimental_goes",
                    help="carpeta de salida de experimento_goes.py (con lineas/ y los PNG)")
    ap.add_argument("--salida", type=Path, default=None, help="default: <goes>/movimiento")
    ap.add_argument("--modis", type=Path, default=PROYECTO / "data" / "modis", help="máscara de Gastón (costa)")
    ap.add_argument("--solo-clear", action="store_true", help="usar solo escaneos 'clear'")
    ap.add_argument("--max-dt", type=int, default=40, help="minutos máximos entre escaneos para calcular velocidad")
    ap.add_argument("--gif", action="store_true", help="armar la animación con los PNG de cada escaneo")
    a = ap.parse_args()

    salida = a.salida or (a.goes / "movimiento")
    salida.mkdir(parents=True, exist_ok=True)
    lineas = [d for d in cargar_lineas(a.goes / "lineas", a.fecha) if d["flon"].size]
    if a.solo_clear:
        lineas = [d for d in lineas if d["calidad"] == "clear"]
    if len(lineas) < 2:
        print(f"ERROR: hacen falta al menos 2 escaneos con frente para {a.fecha} "
              f"(hay {len(lineas)} en {a.goes / 'lineas'})")
        return 1
    print(f"{a.fecha}: {len(lineas)} escaneos con frente "
          f"({sum(d['calidad'] == 'clear' for d in lineas)} clear)")

    filas, previo = [], None
    for d in lineas:
        fila = {
            "escaneo_utc": d["escaneo_utc"], "hora_utc": d["t"].hour + d["t"].minute / 60,
            "satelite": d["satelite"], "calidad": d["calidad"], "validos_sub": d["validos_sub"],
            "area_km2": d["area_km2"], "dist_km": d["dist_km"], "lon_cut": d["lon_cut"],
            "este_uy": extremo_este(d),
        }
        if previo is not None:
            dt_h = (d["t"] - previo["t"]).total_seconds() / 3600
            fila["dt_min"] = round(dt_h * 60, 1)
            fila["par_con_cloudy"] = previo["calidad"] != "clear" or d["calidad"] != "clear"
            if dt_h * 60 <= a.max_dt:
                for zona, solo_uy in (("todo", False), ("uy", True)):
                    r = desplazamiento(previo, d, solo_uy)
                    if r:
                        fila[f"desp_{zona}_km"] = round(r["desp_km"], 2)
                        fila[f"desp_{zona}_iqr_km"] = round(r["desp_p75_km"] - r["desp_p25_km"], 2)
                        fila[f"frac_avance_{zona}"] = round(r["frac_avance"], 2)
                        fila[f"vel_{zona}_kmh"] = round(r["desp_km"] / dt_h, 2)
        filas.append(fila)
        previo = d

    t = pd.DataFrame(filas)
    for col in ("vel_uy_kmh", "vel_todo_kmh"):
        if col not in t:
            t[col] = np.nan
    t["vel_uy_kmh_suav"] = t["vel_uy_kmh"].rolling(3, center=True, min_periods=2).mean().round(2)
    compacta = a.fecha.replace("-", "")
    csv = salida / f"movimiento_{compacta}.csv"
    t.to_csv(csv, index=False)

    v = t["vel_uy_kmh"].dropna()
    if len(v):
        print(f"Velocidad lado UY: mediana {v.median():+.2f} km/h ({v.median() / 3.6:+.3f} m/s), "
              f"p10–p90 {v.quantile(0.1):+.2f} a {v.quantile(0.9):+.2f} km/h, {len(v)} pares")
    e = t["este_uy"].dropna()
    if len(e) > 1:
        print(f"Extremo este lado UY: de {e.iloc[0]:.3f}° a {e.iloc[-1]:.3f}° "
              f"({(e.iloc[-1] - e.iloc[0]) * KX:+.1f} km en el día)")

    sat = "/".join(sorted(t["satelite"].unique()))
    graficar_abanico(lineas, a.modis, salida / f"abanico_{compacta}.png",
                     f"Frente de turbidez {a.fecha} — {len(lineas)} escaneos GOES ({sat})")
    graficar_series(t, salida / f"series_{compacta}.png", f"Frente de turbidez {a.fecha} — GOES ({sat})")
    print(f"Tabla: {csv}")
    print(f"Figuras: {salida / f'abanico_{compacta}.png'} · {salida / f'series_{compacta}.png'}")
    if a.gif:
        n = armar_gif(a.goes, a.fecha, salida / f"animacion_{compacta}.gif")
        print(f"Animación: {n} cuadros → {salida / f'animacion_{compacta}.gif'}" if n else "Sin PNG para la animación")
    return 0


if __name__ == "__main__":
    sys.exit(main())