"""
frente_nucleo.py — algoritmo del frente de turbidez, independiente del sensor.

Algoritmo: Gastón Manta (INUMET/Udelar). Separación del sensor: Claudio Porrini (INUMET).
Extraído de frente_turbidez_v1.py sin cambios en la lógica de detección: se quitó todo lo
que lee archivos, para poder alimentarlo con MODIS, OLCI o VIIRS.

Entrada (lo que tiene que entregar cada adaptador de sensor):
    red, nir    : 2D float, reflectancia en 0–1 (NaN = sin dato)
    lon2d, lat2d: 2D float, misma forma
    land_mask   : 2D bool, True = tierra, misma forma

Salida: dict con calidad, métricas y geometrías para graficar.

Sobre `cloud_reflect_thresh`:
    La v1 usa 20 con reflectancia en 0–1, y con eso el filtro de nubes nunca actúa.
    Se deja 20 por defecto para reproducir la v1 exactamente; la variante "pct" usa 0.20.
    A confirmar con Gastón.
"""
from __future__ import annotations

import warnings
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")

PARAMS_V1 = {
    "cloud_reflect_thresh": 20,
    "min_object_size":      4000,
    "se_disk_radius":       15,
    "median_ksize":         3,
    "nan_threshold":        0.10,
    "subregion_threshold":  0.80,
    "ancho_total_km":       15.0,
    "paso_km":              1.0,
    "lat_sub":              [-36.0, -34.5],
    "lon_sub":              [-57.0, -55.0],
    "lon_min_dom":          -58.5,
    "lon_max_dom":          -53.0,
    "lat_min_dom":          -36.5,
    "lat_max_dom":          -33.5,
    "lon_cut":              -58.4062,
    "lat_cut":              -33.9479,
    "lon_ref":              -56.22,
}

VARIANTES = {
    "v1":  {},                                  # idéntico a frente_turbidez_v1.py
    "pct": {"cloud_reflect_thresh": 0.20},      # umbral de nubes leído como 20 % de reflectancia
}


def params_variante(nombre: str) -> dict:
    p = dict(PARAMS_V1)
    p.update(VARIANTES[nombre])
    return p


def _haversine(lon1, lat1, lon2, lat2):
    r = 6371.0
    lon1, lat1, lon2, lat2 = map(radians, [lon1, lat1, lon2, lat2])
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * asin(sqrt(a)) * r


def _offset_curve_smooth(path, offset_distance_km, sigma=18):
    from scipy.ndimage import gaussian_filter1d
    offset_deg = offset_distance_km / 111.0
    dx = gaussian_filter1d(np.gradient(path[:, 0]), sigma=sigma)
    dy = gaussian_filter1d(np.gradient(path[:, 1]), sigma=sigma)
    mag = np.sqrt(dx ** 2 + dy ** 2) + 1e-10
    nx, ny = -dy / mag, dx / mag
    pp = path.copy()
    pp[:, 0] += nx * offset_deg
    pp[:, 1] += ny * offset_deg
    return pp


def detectar_frente(red, nir, lon2d, lat2d, land_mask, params: dict | None = None) -> dict:
    """Núcleo del algoritmo. Misma secuencia que procesar_frente() de la v1."""
    from scipy import ndimage as ndi
    from scipy.ndimage import median_filter, binary_fill_holes
    from skimage.filters import threshold_otsu, sobel
    from skimage.morphology import disk, closing, remove_small_objects
    from skimage import measure
    from shapely.geometry import Polygon, box
    from shapely.validation import make_valid
    from shapely.ops import transform, unary_union
    import pyproj

    p = params or PARAMS_V1
    lon_grid, lat_grid = lon2d, lat2d
    project = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:32721", always_xy=True).transform

    # Máscara tierra/mar
    ocean_mask = remove_small_objects(~land_mask, min_size=4000, connectivity=2)
    land_mask_final = (~ocean_mask).astype(bool)

    # Reflectancias y filtrado de nubes
    b1 = np.array(red, dtype=float, copy=True)
    b2 = np.array(nir, dtype=float, copy=True)
    b1[b1 > p["cloud_reflect_thresh"]] = np.nan
    ratio12 = b2 / np.where(b1 == 0, np.nan, b1)
    ee = b1.copy()
    ee[(ratio12 > 0.9) & (ratio12 < 1.1)] = np.nan
    ee[~ocean_mask] = np.nan

    # Control de calidad
    sub_mask = (
        (lat_grid >= p["lat_sub"][0]) & (lat_grid <= p["lat_sub"][1]) &
        (lon_grid >= p["lon_sub"][0]) & (lon_grid <= p["lon_sub"][1]) & ocean_mask
    )
    n_valid = int(np.count_nonzero(~np.isnan(ee[sub_mask])))
    n_total = int(np.count_nonzero(sub_mask))
    quality = "clear" if n_total > 0 and (n_valid / n_total) >= p["subregion_threshold"] else "cloudy"

    res = {
        "quality": quality, "n_valid": n_valid, "n_total": n_total,
        "area_km2": np.nan, "dist_km": np.nan, "lon_cut": np.nan,
        "flon": np.array([]), "flat": np.array([]),
        "est_poly": make_valid(Polygon()), "p_cross": None, "path_visual": None,
        "ee": ee, "land_mask_final": land_mask_final, "mensaje": "",
    }

    # Costa norte
    contours_c = measure.find_contours(ocean_mask.astype(float), 0.5)
    if not contours_c:
        res["mensaje"] = "No se pudo extraer contorno costero"
        return res

    coast_pix = max(contours_c, key=len)
    coast_all = np.column_stack((
        lon_grid[coast_pix[:, 0].astype(int), coast_pix[:, 1].astype(int)],
        lat_grid[coast_pix[:, 0].astype(int), coast_pix[:, 1].astype(int)],
    ))
    if np.argmax(coast_all[:, 1]) > np.argmin(coast_all[:, 1]):
        coast_all = coast_all[::-1]
    c_north = coast_all[
        np.argmax(coast_all[:, 1]):
        np.argmin((coast_all[:, 0] - p["lon_cut"]) ** 2 + (coast_all[:, 1] - p["lat_cut"]) ** 2) + 1
    ]

    if len(c_north) < 3:   # guarda agregada: la v1 se cae acá con un error de numpy
        res["mensaje"] = "Costa norte demasiado corta: revisar la máscara o lon_cut/lat_cut"
        return res

    offsets = np.arange(1.0, p["ancho_total_km"] + p["paso_km"], p["paso_km"])
    paths_fam = [_offset_curve_smooth(c_north, d) for d in offsets]
    res["path_visual"] = paths_fam[-1]
    path_middle = paths_fam[len(paths_fam) // 2]

    area_v, dist_v, lon_v = np.nan, np.nan, np.nan
    flon, flat = np.array([]), np.array([])
    est_poly = res["est_poly"]
    p_cross = None

    # Detección del frente
    if np.count_nonzero(~np.isnan(ee)) > 1000:
        ee_norm = ee / np.nanmax(ee)
        binary = median_filter(
            ee_norm > threshold_otsu(ee_norm[~np.isnan(ee_norm)]),
            size=p["median_ksize"],
        )
        binary = closing(
            remove_small_objects(binary.astype(bool), min_size=p["min_object_size"]),
            disk(p["se_disk_radius"]),
        )
        binary[~ocean_mask] = False

        edges = sobel(binary.astype(float)) > 0
        edges[ndi.uniform_filter(land_mask_final.astype(float), size=4) > 0] = False
        labeled = measure.label(edges)
        props = measure.regionprops(labeled)

        if props:
            largest = props[np.argmax([pr.area for pr in props])]
            c_idx = max(measure.find_contours((labeled == largest.label).astype(float), 0.5), key=len)
            flon = lon_grid[c_idx[:, 0].astype(int), c_idx[:, 1].astype(int)]
            flat = lat_grid[c_idx[:, 0].astype(int), c_idx[:, 1].astype(int)]

            nan_frac = np.mean([
                np.any(np.isnan(ee[int(rr) - 1:int(rr) + 2, int(cc) - 1:int(cc) + 2]))
                for rr, cc in c_idx
            ])
            if nan_frac > p["nan_threshold"]:
                quality = "cloudy"

            # Polígono del frente
            binary_filled = binary_fill_holes(binary)
            binary_final = closing(binary_filled, disk(p["se_disk_radius"] + 5))
            polys = []
            for cc in measure.find_contours(binary_final.astype(float), 0.5):
                if len(cc) > 30:
                    pg = Polygon(np.column_stack((
                        lon_grid[cc[:, 0].astype(int), cc[:, 1].astype(int)],
                        lat_grid[cc[:, 0].astype(int), cc[:, 1].astype(int)],
                    ))).buffer(0)
                    if pg.is_valid and not pg.is_empty:
                        polys.append(pg)

            if polys:
                west_poly = box(-58.5, -35, -57.5, -33.9)
                ocean_polys = []
                for oc in measure.find_contours(ocean_mask.astype(float), 0.5):
                    if len(oc) > 50:
                        pg = Polygon(np.column_stack((
                            lon_grid[oc[:, 0].astype(int), oc[:, 1].astype(int)],
                            lat_grid[oc[:, 0].astype(int), oc[:, 1].astype(int)],
                        ))).buffer(0)
                        if pg.is_valid and not pg.is_empty:
                            ocean_polys.append(pg)
                ocean_poly = unary_union(ocean_polys).buffer(0)
                west_poly_ocean = make_valid(west_poly).buffer(0).intersection(ocean_poly).buffer(0)
                est_poly_raw = make_valid(unary_union(polys))
                est_poly = make_valid(unary_union([est_poly_raw, west_poly_ocean])).buffer(0)
                area_v = transform(project, est_poly).area / 1e6

            # Métricas de posición
            lons_cut_list, dists_km_list = [], []
            frente_pts = np.column_stack((flon, flat))
            for pf in paths_fam:
                d_m = np.sqrt(np.sum((frente_pts[:, np.newaxis, :] - pf[np.newaxis, :, :]) ** 2, axis=2))
                idx_f, idx_p = np.unravel_index(np.argmin(d_m), d_m.shape)
                d_acum = np.zeros(len(pf))
                for i in range(1, len(pf)):
                    d_acum[i] = d_acum[i - 1] + _haversine(pf[i - 1, 0], pf[i - 1, 1], pf[i, 0], pf[i, 1])
                d_km = (d_acum[idx_p] - d_acum[np.argmin(np.abs(pf[:, 0] - p["lon_ref"]))]) * -1
                lons_cut_list.append(flon[idx_f])
                dists_km_list.append(d_km)

            if lons_cut_list:
                lon_v = np.median(lons_cut_list)
                dist_v = np.median(dists_km_list)
                p_cross = path_middle[np.argmin(np.abs(path_middle[:, 0] - lon_v))]

    res.update({
        "quality": quality, "area_km2": area_v, "dist_km": dist_v, "lon_cut": lon_v,
        "flon": flon, "flat": flat, "est_poly": est_poly, "p_cross": p_cross,
    })
    return res


def graficar_frente(res: dict, lon2d, lat2d, titulo_sensor: str, fecha: str,
                    png_path: Path, params: dict | None = None) -> None:
    """Misma figura de dos paneles que la v1. Escribe a .tmp y renombra."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    p = params or PARAMS_V1
    ee, land = res["ee"], res["land_mask_final"]
    area_v, dist_v, lon_v = res["area_km2"], res["dist_km"], res["lon_cut"]
    flon, flat, est_poly = res["flon"], res["flat"], res["est_poly"]
    land_cmap = ListedColormap(["#f5f5dc"])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(20, 9))
    for i, ax in enumerate([ax1, ax2]):
        ax.pcolormesh(lon2d, lat2d, np.where(land, 1, np.nan), cmap=land_cmap, zorder=2)
        if i == 0:
            if np.isfinite(ee).any():
                ax.pcolormesh(lon2d, lat2d, ee, vmin=np.nanpercentile(ee, 2),
                              vmax=np.nanpercentile(ee, 98), cmap="turbo", zorder=1)
            ax.set_title(f"{titulo_sensor} — {fecha}", fontsize=12)
        else:
            if not est_poly.is_empty:
                geoms = [est_poly] if est_poly.geom_type == "Polygon" else list(est_poly.geoms)
                for part in geoms:
                    if part.geom_type == "Polygon":
                        ax.fill(*part.exterior.xy, color="#ff9933", alpha=0.6, zorder=1)
            ax.set_title(f"Frente de turbidez — {fecha}", fontsize=12)

        if len(flon) > 0:
            ax.plot(flon, flat, "r-", lw=2.5, zorder=4, label="Frente")
        if res["path_visual"] is not None:
            pv = res["path_visual"]
            ax.plot(pv[:, 0], pv[:, 1], color="hotpink", linestyle="--", lw=1.5, zorder=5,
                    label="Franja ref. 15km")
        if res["p_cross"] is not None:
            ax.scatter(res["p_cross"][0], res["p_cross"][1], marker="+", color="magenta", s=250, lw=4, zorder=10)
        if not np.isnan(area_v):
            info = f"Fecha: {fecha}\nÁrea: {area_v:.0f} km²\nNCL: {lon_v:.2f}°\nDist: {dist_v:.1f} km"
            ax.text(0.47, 0.85, info, transform=ax.transAxes, va="top", ha="center", fontsize=11,
                    fontweight="bold", bbox=dict(facecolor="white", alpha=0.9, edgecolor="black"), zorder=11)

        ax.set_xlim(p["lon_min_dom"], p["lon_max_dom"])
        ax.set_ylim(p["lat_min_dom"], p["lat_max_dom"])
        ax.set_aspect(1.0 / np.cos(np.radians(-35)))
        ax.grid(True, linestyle=":", alpha=0.4)
        if ax.get_legend_handles_labels()[0]:
            ax.legend(loc="lower right", fontsize=9)

    plt.tight_layout()
    tmp = png_path.with_name(png_path.name + ".tmp")
    plt.savefig(tmp, dpi=120, bbox_inches="tight", format="png")
    plt.close(fig)
    tmp.replace(png_path)