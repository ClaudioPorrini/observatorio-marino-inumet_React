#!/usr/bin/env python3
"""
experimento_goes.py — prototipo del frente de turbidez con GOES-East ABI (GOES-16 hasta abr-2025, GOES-19 desde entonces).

Mismo núcleo que MODIS (frente_nucleo.py), mismo método que dijo Gastón: filtrar nubes,
partir el agua en dos con Otsu, dibujar el frente. Lo nuevo es solo el adaptador:

    AWS s3://noaa-goes19/ABI-L2-CMIPF (disco completo, cada 10 min, sin cuenta)
      C02 rojo 0,64 µm (0,5 km)   C03 NIR 0,86 µm (1 km)
      → se lee SOLO el recorte del Río de la Plata (lectura parcial del NetCDF en S3)
      → se remuestrea (bilineal) a la grilla de Gastón (751×1336, 1/240°)
      → se divide por cos(ángulo cenital solar): el CMI de ABI es factor de reflectancia
        sin normalizar por el sol
      → máscara de Gastón tal cual, parámetros de la variante pct salvo el umbral de nubes.

Calibración (19/11/2026, 5 escaneos 16:30–17:50 UTC contra Aqua):
  rojo GOES (tope de atmósfera) = rojo Aqua (superficie) + 0,035 en mediana, estable
  → umbral de nubes 0,235 (equivale al 0,20 de MODIS).

Comparación con Aqua (--comparar-aqua), además de la radiometría:
  iou      superposición de las plumas (intersección / unión), todo el dominio
  iou_uy   ídem, solo el lado uruguayo (lon > −57,5, lat > −35,5): sin la caja oeste
           que el algoritmo agrega siempre y sin la costa argentina
  dist_frentes_km   mediana de la distancia entre las dos líneas de frente (lado uruguayo,
                    simétrica: de cada punto de una al más cercano de la otra, en los dos sentidos)
  este_goes/este_aqua  longitud del extremo este del frente (lado uruguayo)
  + una figura con los dos frentes superpuestos sobre el rojo de GOES.

Instalación (una vez):  pip install s3fs h5netcdf

Uso:
    python pipeline/frente/experimento_goes.py --fecha 2026-11-19 --comparar-aqua
    python pipeline/frente/experimento_goes.py --fecha 2026-11-19 --comparar-aqua --horas 16:30,17:10,17:50,18:30
    python pipeline/frente/experimento_goes.py --fecha 2026-11-19 --umbral-nubes 0.25
    python pipeline/frente/experimento_goes.py --fecha 2024-10-26 --dia-completo     # GOES-16, cada 10 min

Salidas (en --salida, por defecto data/frente_experimental_goes/):
    g16|g19_YYYYMMDD_HHMM_{clear|cloudy|sin_frente}.png
    lineas/g16|g19_YYYYMMDD_HHMM.json      línea de frente y pluma de cada escaneo (para movimiento_frente.py)
    superpuesto_YYYYMMDD_HHMM.png          (con --comparar-aqua)
    comparacion_goes.csv   una fila por fecha × hora de escaneo (se actualiza, no se duplica)
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frente_nucleo import detectar_frente, graficar_frente, params_variante              # noqa: E402
from experimento_frente import indice_fechas_modis, leer_modis, recorte_gaston          # noqa: E402

PROYECTO = Path(__file__).resolve().parents[2]
PRODUCTO = "ABI-L2-CMIPF"
# GOES-East: GOES-16 hasta el 7-abr-2025, GOES-19 desde entonces. Mismo instrumento (ABI), mismas bandas.
CAMBIO_G16_G19 = datetime(2025, 4, 7, 15, 10, tzinfo=timezone.utc)
RE_INICIO = re.compile(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})")
MARGEN_PX = 6               # píxeles de más alrededor del recorte, para el bilineal
TOLERANCIA_MIN = 30         # si no hay escaneo a menos de esto de la hora pedida, se saltea
COSZ_MIN = 0.20             # sol más bajo que ~78°: no se procesa
UMBRAL_NUBES_GOES = 0.235   # calibrado contra Aqua el 19/11 (ver docstring)

# Lado uruguayo para comparar: sin la caja oeste fija del algoritmo (−58,5…−57,5) ni la costa argentina
CAJA_UY = (-57.5, -35.5, -53.0, -33.5)        # oeste, sur, este, norte
LAT_FRENTE_UY = -35.5                          # puntos de frente al norte de esto = lado uruguayo


# ──────────────────────────────────────────────────────────
# GRILLA DE GASTÓN
# ──────────────────────────────────────────────────────────
def grilla_gaston(modis_dir: Path):
    import h5py
    lat_g = pd.read_csv(modis_dir / "lat_modis.csv", header=None).values.ravel()
    lon_g = pd.read_csv(modis_dir / "lon_modis.csv", header=None).values.ravel()
    with h5py.File(modis_dir / "land_mask_modis.mat", "r") as f:
        mask = np.array(f[list(f.keys())[0]]).astype(bool)
    if mask.shape != (lat_g.size, lon_g.size):
        raise ValueError(f"máscara {mask.shape} ≠ csv ({lat_g.size}, {lon_g.size})")
    lon2d, lat2d = np.meshgrid(lon_g, lat_g)
    return lon2d, lat2d, mask


# ──────────────────────────────────────────────────────────
# SOL
# ──────────────────────────────────────────────────────────
def coseno_cenital(lat2d, lon2d, t: datetime) -> np.ndarray:
    """Coseno del ángulo cenital solar (algoritmo NOAA, error < 0,5°). t en UTC."""
    doy = t.timetuple().tm_yday
    hora = t.hour + t.minute / 60 + t.second / 3600
    g = 2 * np.pi / 365 * (doy - 1 + (hora - 12) / 24)
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                    - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))        # minutos
    tst = hora * 60 + eqt + 4 * lon2d                                              # hora solar verdadera
    ha = np.radians(tst / 4 - 180)
    lat = np.radians(lat2d)
    return np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ha)


# ──────────────────────────────────────────────────────────
# GOES EN S3
# ──────────────────────────────────────────────────────────
def _s3():
    import s3fs
    return s3fs.S3FileSystem(anon=True)


def inicio_escaneo(nombre: str) -> datetime | None:
    m = RE_INICIO.search(nombre)
    if not m:
        return None
    y, doy, hh, mm, ss = (int(v) for v in m.groups())
    return datetime(y, 1, 1, hh, mm, ss, tzinfo=timezone.utc) + timedelta(days=doy - 1)


def satelite_para(t: datetime) -> tuple[str, str]:
    """(bucket, sigla) del GOES-East vigente en `t`."""
    return ("noaa-goes16", "G16") if t < CAMBIO_G16_G19 else ("noaa-goes19", "G19")


def buscar_archivo(fs, banda: str, objetivo: datetime) -> tuple[str, datetime] | None:
    """El escaneo de disco completo de `banda` más cercano a `objetivo` (±TOLERANCIA_MIN)."""
    bucket, sigla = satelite_para(objetivo)
    candidatos = []
    for dh in (-1, 0, 1):
        t = objetivo + timedelta(hours=dh)
        carpeta = f"{bucket}/{PRODUCTO}/{t:%Y}/{t.timetuple().tm_yday:03d}/{t:%H}/"
        try:
            nombres = fs.ls(carpeta)
        except FileNotFoundError:
            continue
        for n in nombres:
            if re.search(rf"-M\d{banda}_{sigla}_s", n):
                ts = inicio_escaneo(n)
                if ts:
                    candidatos.append((abs((ts - objetivo).total_seconds()), n, ts))
    if not candidatos:
        return None
    dif, nombre, ts = min(candidatos)
    return (nombre, ts) if dif <= TOLERANCIA_MIN * 60 else None


def leer_banda(fs, ruta: str, lon2d, lat2d) -> np.ndarray:
    """Lee solo el recorte de la región y lo remuestrea (bilineal) a la grilla de Gastón."""
    import pyproj
    import xarray as xr
    from scipy.interpolate import RegularGridInterpolator
    # Bloques de 2 MB que quedan guardados (hasta 128 = 256 MB de RAM). Con el default
    # de s3fs (50 MB, lectura anticipada), cada salto de h5py por los metadatos del HDF5
    # volvía a bajar 50 MB: abrir los 2 archivos de un escaneo tardaba ~9 min.
    with fs.open(ruta, "rb", block_size=2 * 2**20, cache_type="blockcache",
                 cache_options={"maxblocks": 128}) as f:
        ds = xr.open_dataset(f, engine="h5netcdf")
        pr = ds["goes_imager_projection"].attrs
        h = float(pr["perspective_point_height"])
        geos = pyproj.Proj(proj="geos", h=h, lon_0=float(pr["longitude_of_projection_origin"]),
                           sweep=str(pr["sweep_angle_axis"]), a=float(pr["semi_major_axis"]),
                           b=float(pr["semi_minor_axis"]))
        X, Y = geos(lon2d, lat2d)
        xs, ys = np.asarray(X) / h, np.asarray(Y) / h                 # ángulo de barrido (rad)
        if not (np.isfinite(xs).all() and np.isfinite(ys).all()):
            raise ValueError("parte de la grilla queda fuera del disco visible")

        x = ds["x"].values
        y = ds["y"].values
        ix = np.sort([int(np.argmin(np.abs(x - xs.min()))), int(np.argmin(np.abs(x - xs.max())))])
        iy = np.sort([int(np.argmin(np.abs(y - ys.min()))), int(np.argmin(np.abs(y - ys.max())))])
        sx = slice(max(ix[0] - MARGEN_PX, 0), min(ix[1] + MARGEN_PX + 1, x.size))
        sy = slice(max(iy[0] - MARGEN_PX, 0), min(iy[1] + MARGEN_PX + 1, y.size))
        cmi = ds["CMI"].isel(y=sy, x=sx).values.astype("float64")      # solo estos bloques viajan
        dqf = ds["DQF"].isel(y=sy, x=sx).values
        x_sub, y_sub = x[sx].astype("float64"), y[sy].astype("float64")
        ds.close()

    cmi[~(dqf == 0)] = np.nan                                        # solo calidad buena
    if x_sub[0] > x_sub[-1]:
        x_sub, cmi = x_sub[::-1], cmi[:, ::-1]
    if y_sub[0] > y_sub[-1]:                                         # ABI: y decrece hacia el sur
        y_sub, cmi = y_sub[::-1], cmi[::-1, :]
    interp = RegularGridInterpolator((y_sub, x_sub), cmi, method="linear",
                                     bounds_error=False, fill_value=np.nan)
    return interp(np.column_stack([ys.ravel(), xs.ravel()])).reshape(lon2d.shape)


# ──────────────────────────────────────────────────────────
# AQUA DEL MISMO DÍA
# ──────────────────────────────────────────────────────────
def cargar_aqua(modis_dir: Path, fecha: str, lon2d, lat2d, land) -> dict | None:
    """Rojo, NIR y frente (pct) de Aqua ese día, sobre la grilla de Gastón. None si no hay NC."""
    indice = indice_fechas_modis(modis_dir, "MYD09GA.061_aqua_*.nc")
    if fecha not in indice:
        print(f"   (no hay NC de Aqua para {fecha} en {modis_dir})")
        return None
    red_m, nir_m, _, _, lat, lon = leer_modis(indice[fecha], fecha)
    rs, cs = recorte_gaston(modis_dir, lat, lon)
    red_m, nir_m = red_m[rs, cs], nir_m[rs, cs]
    res = detectar_frente(red_m, nir_m, lon2d, lat2d, land, params_variante("pct"))
    calidad = res["quality"]
    if calidad == "clear" and np.isnan(res["area_km2"]):
        calidad = "sin_frente"
    return {"red": red_m, "nir": nir_m, "res": res, "calidad": calidad}


def comparar_radiometria(aqua: dict, red_g, land) -> dict | None:
    """Rojo de GOES vs rojo de Aqua (superficie) en agua homogénea despejada en los dos."""
    from scipy.ndimage import uniform_filter

    red_m, nir_m = aqua["red"], aqua["nir"]
    ratio = nir_m / np.where(red_m > 0, red_m, np.nan)
    ok = (~land & np.isfinite(red_m) & np.isfinite(red_g) & (red_m > 0) & (red_m < 0.20)
          & ~((ratio > 0.9) & (ratio < 1.1)) & (red_g < 0.40))
    # Solo agua homogénea: el 3×3 de Aqua completo y casi uniforme (fuera bordes de nubes y de costa)
    fin = np.isfinite(red_m)
    rm = np.where(fin, red_m, 0.0)
    completo = uniform_filter(fin.astype(float), 3) > 0.999
    m1, m2 = uniform_filter(rm, 3), uniform_filter(rm ** 2, 3)
    ok &= completo & (np.sqrt(np.clip(m2 - m1 ** 2, 0, None)) < 0.01)
    n = int(ok.sum())
    if n < 1000:
        print(f"   radiometría vs Aqua: solo {n} píxeles comunes, no alcanza")
        return None
    a, b = red_m[ok], red_g[ok]
    dif = float(np.median(b - a))
    return {
        "n_comunes": n, "r_rojo": round(float(np.corrcoef(a, b)[0, 1]), 3), "dif_mediana": round(dif, 4),
        "aqua_p50_p90": np.percentile(a, [50, 90]).round(3).tolist(),
        "goes_p50_p90": np.percentile(b, [50, 90]).round(3).tolist(),
        # sin recta de ajuste: con r bajo la pendiente sale achicada; la diferencia mediana es robusta
        "umbral_sugerido": round(0.20 + dif, 3),
    }


def _puntos_uy(res: dict) -> tuple[np.ndarray, np.ndarray]:
    flon, flat = np.asarray(res["flon"]), np.asarray(res["flat"])
    sel = flat > LAT_FRENTE_UY
    return flon[sel], flat[sel]


def comparar_frentes(res_g: dict, res_a: dict) -> dict:
    """Superposición de plumas, distancia entre frentes y extremo este (lado uruguayo)."""
    import pyproj
    from scipy.spatial import cKDTree
    from shapely.geometry import box
    from shapely.ops import transform

    out: dict = {}
    proj = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:32721", always_xy=True).transform
    pg, pa = res_g["est_poly"], res_a["est_poly"]
    if not pg.is_empty and not pa.is_empty:
        for nombre, caja in (("iou", None), ("iou_uy", box(*CAJA_UY))):
            try:
                g = pg if caja is None else pg.intersection(caja)
                a = pa if caja is None else pa.intersection(caja)
                union = transform(proj, g.union(a)).area
                inter = transform(proj, g.intersection(a)).area
                out[nombre] = round(inter / union, 3) if union > 0 else None
            except Exception as e:                                   # geometría rara: no frena
                print(f"   AVISO {nombre}: {type(e).__name__}: {e}")
                out[nombre] = None

    gx, gy = _puntos_uy(res_g)
    ax, ay = _puntos_uy(res_a)
    out["este_goes"] = round(float(gx.max()), 3) if gx.size else None
    out["este_aqua"] = round(float(ax.max()), 3) if ax.size else None
    if gx.size and ax.size:
        kx, ky = 111.0 * np.cos(np.radians(-35.0)), 111.0           # km por grado (plano local)
        G = np.column_stack((gx * kx, gy * ky))
        A = np.column_stack((ax * kx, ay * ky))
        d = np.concatenate([cKDTree(A).query(G)[0], cKDTree(G).query(A)[0]])
        out["dist_frentes_km"] = round(float(np.median(d)), 2)
        out["dist_frentes_p90_km"] = round(float(np.percentile(d, 90)), 2)
    return out


def graficar_superpuesto(red_g, lon2d, lat2d, land, res_g, res_a, png: Path, titulo: str, p: dict) -> None:
    """Rojo de GOES en grises + contorno de las dos plumas + las dos líneas de frente."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.lines import Line2D

    v = np.where(~land & np.isfinite(red_g), red_g, np.nan)
    fig, ax = plt.subplots(figsize=(13, 9))
    if np.isfinite(v).any():
        ax.pcolormesh(lon2d, lat2d, v, cmap="gray", vmin=np.nanpercentile(v, 2),
                      vmax=np.nanpercentile(v, 98), zorder=1)
    ax.pcolormesh(lon2d, lat2d, np.where(land, 1, np.nan), cmap=ListedColormap(["#f5f5dc"]), zorder=2)
    for res, color, ls in ((res_a, "cyan", "--"), (res_g, "red", "-")):
        poly = res["est_poly"]
        if not poly.is_empty:
            geoms = [poly] if poly.geom_type == "Polygon" else list(getattr(poly, "geoms", []))
            for part in geoms:
                if part.geom_type == "Polygon":
                    ax.plot(*part.exterior.xy, color=color, lw=0.8, ls=ls, alpha=0.7, zorder=3)
        if len(res["flon"]):
            ax.plot(res["flon"], res["flat"], color=color, lw=2.2, ls=ls, zorder=4)
    o, s, e, n = CAJA_UY
    ax.plot([o, e, e, o, o], [s, s, n, n, s], color="gold", lw=0.8, ls=":", zorder=5)
    ax.legend(handles=[Line2D([], [], color="red", lw=2.2, label="GOES-19"),
                       Line2D([], [], color="cyan", lw=2.2, ls="--", label="MODIS Aqua"),
                       Line2D([], [], color="gold", lw=0.8, ls=":", label="zona de comparación (iou_uy)")],
              loc="lower right", fontsize=9)
    ax.set_xlim(p["lon_min_dom"], p["lon_max_dom"])
    ax.set_ylim(p["lat_min_dom"], p["lat_max_dom"])
    ax.set_aspect(1.0 / np.cos(np.radians(-35)))
    ax.grid(True, linestyle=":", alpha=0.4)
    ax.set_title(titulo, fontsize=12)
    fig.savefig(png, dpi=110, bbox_inches="tight")
    plt.close(fig)


# ──────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────
def _r(v, n):
    return None if v is None or np.isnan(v) else round(float(v), n)


def horas_del_dia(fecha: str, cada_min: int) -> list[str]:
    """HH:MM cada `cada_min` minutos con sol suficiente en el centro del río (con margen)."""
    base = datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    out = []
    for m in range(0, 24 * 60, cada_min):
        t = base + timedelta(minutes=m)
        if float(coseno_cenital(np.array(-35.0), np.array(-56.0), t)) >= COSZ_MIN + 0.05:
            out.append(f"{t:%H:%M}")
    return out


def guardar_linea(carpeta: Path, sigla: str, t: datetime, res: dict, calidad: str) -> Path:
    """Línea de frente + polígono de pluma de un escaneo (para movimiento_frente.py)."""
    import json
    from shapely import wkt

    carpeta.mkdir(parents=True, exist_ok=True)
    poly = res["est_poly"]
    d = {
        "satelite": sigla, "escaneo_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "calidad": calidad,
        "validos_sub": round(res["n_valid"] / res["n_total"], 3) if res["n_total"] else None,
        "area_km2": _r(res["area_km2"], 1), "dist_km": _r(res["dist_km"], 1), "lon_cut": _r(res["lon_cut"], 3),
        "flon": np.round(np.asarray(res["flon"], dtype=float), 4).tolist(),
        "flat": np.round(np.asarray(res["flat"], dtype=float), 4).tolist(),
        "pluma_wkt": None if poly.is_empty else wkt.dumps(poly, rounding_precision=4),
    }
    destino = carpeta / f"{sigla.lower()}_{t:%Y%m%d_%H%M}.json"
    tmp = destino.with_name(destino.name + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(destino)
    return destino


def guardar_tabla(csv: Path, filas: list[dict]) -> None:
    nuevo = pd.DataFrame(filas)
    if csv.exists():
        viejo = pd.read_csv(csv, dtype={"fecha": str, "hora_escaneo": str})
        clave = ["fecha", "hora_escaneo"]
        viejo = viejo.merge(nuevo[clave], on=clave, how="left", indicator=True)
        viejo = viejo[viejo["_merge"] == "left_only"].drop(columns="_merge")
        nuevo = pd.concat([viejo, nuevo], ignore_index=True)
    tmp = csv.with_name(csv.name + ".tmp")
    nuevo.sort_values(["fecha", "hora_escaneo"]).to_csv(tmp, index=False)
    tmp.replace(csv)


def main() -> int:
    ap = argparse.ArgumentParser(description="Prototipo del frente de turbidez con GOES-East ABI (GOES-16/19).")
    ap.add_argument("--fecha", required=True, help="YYYY-MM-DD (UTC)")
    ap.add_argument("--horas", default="17:10", help="HH:MM UTC separadas por coma (default: pasada de Aqua)")
    ap.add_argument("--dia-completo", action="store_true",
                    help="todos los escaneos del día con sol (reemplaza --horas)")
    ap.add_argument("--cada", type=int, default=10, help="minutos entre escaneos con --dia-completo (default 10)")
    ap.add_argument("--umbral-nubes", type=float, default=UMBRAL_NUBES_GOES,
                    help=f"reflectancia TOA del rojo por encima de la cual es nube (default {UMBRAL_NUBES_GOES})")
    ap.add_argument("--modis", type=Path, default=PROYECTO / "data" / "modis",
                    help="carpeta con la máscara de Gastón (y los NC de Aqua para --comparar-aqua)")
    ap.add_argument("--salida", type=Path, default=PROYECTO / "data" / "frente_experimental_goes")
    ap.add_argument("--comparar-aqua", action="store_true",
                    help="comparar radiometría y frente con Aqua el mismo día")
    ap.add_argument("--forzar", action="store_true", help="reprocesar escaneos que ya tienen línea guardada")
    ap.add_argument("--sin-png", action="store_true")
    a = ap.parse_args()

    a.salida.mkdir(parents=True, exist_ok=True)
    lineas_dir = a.salida / "lineas"
    csv = a.salida / "comparacion_goes.csv"
    lon2d, lat2d, land = grilla_gaston(a.modis)
    p = params_variante("pct")
    p["cloud_reflect_thresh"] = a.umbral_nubes
    fs = _s3()

    horas = horas_del_dia(a.fecha, a.cada) if a.dia_completo else \
        [h.strip() for h in a.horas.split(",") if h.strip()]
    if a.dia_completo:
        print(f"Día completo {a.fecha}: {len(horas)} escaneos con sol ({horas[0]}–{horas[-1]} UTC)")

    aqua = None
    if a.comparar_aqua:
        aqua = cargar_aqua(a.modis, a.fecha, lon2d, lat2d, land)     # una vez, no por cada hora
        if aqua:
            ra = aqua["res"]
            print(f"Aqua {a.fecha} (pct): {aqua['calidad']} área={_r(ra['area_km2'], 1)} "
                  f"dist={_r(ra['dist_km'], 1)} NCL={_r(ra['lon_cut'], 3)}")

    filas, errores, hechos = [], 0, set()
    for hhmm in horas:
        objetivo = datetime.strptime(f"{a.fecha} {hhmm}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        _, sigla = satelite_para(objetivo)
        nombre_sat = f"GOES-{sigla[1:]}"
        print(f"\n== {nombre_sat} {a.fecha} {hhmm} UTC")
        try:
            c02 = buscar_archivo(fs, "C02", objetivo)
            c03 = buscar_archivo(fs, "C03", objetivo)
            if not c02 or not c03:
                print(f"   sin escaneo C02/C03 a menos de {TOLERANCIA_MIN} min, se saltea"); continue
            (r02, t02), (r03, t03) = c02, c03
            if abs((t02 - t03).total_seconds()) > 120:
                print(f"   C02 ({t02:%H:%M}) y C03 ({t03:%H:%M}) de escaneos distintos, se saltea"); continue
            if t02 in hechos:
                print(f"   el escaneo más cercano ({t02:%H:%M}) ya se procesó, se saltea"); continue
            hechos.add(t02)
            linea = lineas_dir / f"{sigla.lower()}_{t02:%Y%m%d_%H%M}.json"
            if linea.exists() and not a.forzar and not a.comparar_aqua:
                print(f"   ya procesado ({linea.name}), se saltea (--forzar para rehacer)"); continue
            print(f"   escaneo {t02:%H:%M:%S} UTC · {r02.split('/')[-1][:40]}…")

            cosz = coseno_cenital(lat2d, lon2d, t02)
            if np.nanmin(cosz) < COSZ_MIN:
                print(f"   sol bajo (cos z mín {np.nanmin(cosz):.2f}), se saltea"); continue
            red = leer_banda(fs, r02, lon2d, lat2d) / cosz
            nir = leer_banda(fs, r03, lon2d, lat2d) / cosz
        except Exception as e:
            print(f"   ERROR leyendo GOES: {type(e).__name__}: {e}"); errores += 1; continue

        agua = ~land & np.isfinite(red)
        q = np.nanpercentile(red[agua], [50, 90, 99, 99.9]).round(3) if agua.any() else []
        print(f"   rojo TOA en agua p50/p90/p99/p99.9: {q} | cos z medio {np.nanmean(cosz):.2f}")

        try:
            res = detectar_frente(red, nir, lon2d, lat2d, land, p)
        except Exception as e:
            print(f"   ERROR en el algoritmo: {e}"); errores += 1; continue
        calidad = res["quality"]
        if calidad == "clear" and np.isnan(res["area_km2"]):
            calidad = "sin_frente"
        print(f"   {calidad:10s} válidos={round(res['n_valid'] / res['n_total'], 3) if res['n_total'] else None} "
              f"área={_r(res['area_km2'], 1)} dist={_r(res['dist_km'], 1)} NCL={_r(res['lon_cut'], 3)}")
        guardar_linea(lineas_dir, sigla, t02, res, calidad)

        rad, fre = {}, {}
        if aqua:
            rad = comparar_radiometria(aqua, red, land) or {}
            if rad:
                print(f"   radiometría: n={rad['n_comunes']} r={rad['r_rojo']} dif mediana={rad['dif_mediana']:+.4f} "
                      f"| p50/p90 Aqua {rad['aqua_p50_p90']} GOES {rad['goes_p50_p90']} "
                      f"→ umbral sugerido {rad['umbral_sugerido']}")
            fre = comparar_frentes(res, aqua["res"])
            print(f"   frente vs Aqua: IoU={fre.get('iou')} IoU_uy={fre.get('iou_uy')} "
                  f"dist entre frentes mediana={fre.get('dist_frentes_km')} km (p90 {fre.get('dist_frentes_p90_km')}) "
                  f"| extremo este GOES {fre.get('este_goes')} · Aqua {fre.get('este_aqua')}")

        fila = {
            "fecha": a.fecha, "hora_escaneo": f"{t02:%H:%M}", "satelite": sigla, "calidad": calidad,
            "validos_sub": round(res["n_valid"] / res["n_total"], 3) if res["n_total"] else np.nan,
            "area_km2": _r(res["area_km2"], 1), "dist_km": _r(res["dist_km"], 1),
            "lon_cut": _r(res["lon_cut"], 3),
            "umbral_nubes": a.umbral_nubes, "cosz_medio": round(float(np.nanmean(cosz)), 3),
            **rad, **fre,
            "fuente": r02.split("/")[-1], "mensaje": res["mensaje"],
        }
        filas.append(fila)
        guardar_tabla(csv, [fila])                    # escanea a escanea: si se corta, no se pierde nada
        if not a.sin_png:
            base = f"{sigla.lower()}_{a.fecha.replace('-', '')}_{t02:%H%M}"
            for viejo in a.salida.glob(f"{base}_*.png"):
                viejo.unlink()
            graficar_frente(res, lon2d, lat2d, f"{nombre_sat} ABI {t02:%H:%M} UTC [umbral {a.umbral_nubes}]",
                            a.fecha, a.salida / f"{base}_{calidad}.png", p)
            if aqua:
                graficar_superpuesto(
                    red, lon2d, lat2d, land, res, aqua["res"],
                    a.salida / f"superpuesto_{a.fecha.replace('-', '')}_{t02:%H%M}.png",
                    f"{a.fecha} — {nombre_sat} {t02:%H:%M} UTC (rojo) vs MODIS Aqua (cian) · "
                    f"IoU_uy {fre.get('iou_uy')} · dist mediana {fre.get('dist_frentes_km')} km", p)

    if filas:
        print(f"\nTabla: {csv} · líneas: {lineas_dir}")
    print(f"Resumen: {len(filas)} escaneo(s), {errores} error(es)")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())