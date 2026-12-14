#!/usr/bin/env python3
"""
experimento_frente.py — banco de pruebas del frente de turbidez (fase experimental).

Corre el núcleo de Gastón (frente_nucleo.py) sobre distintos sensores y variantes de
parámetros, y deja todo en una tabla para comparar. No toca la carpeta vieja ni la web.

Sensores implementados:
    modis_aqua, modis_terra : NC de AppEEARS (MYD09GA / MOD09GA, 500 m) + máscara de Gastón
    (olci                   : próximo paso, por Sentinel Hub, sobre la misma grilla que MODIS)

Variantes (ver frente_nucleo.VARIANTES):
    v1  : parámetros idénticos a frente_turbidez_v1.py
    pct : umbral de nubes 0.20 (20 % de reflectancia)

Grilla (--grilla):
    gaston : (default) recorta el NC a la grilla de la máscara (lat_modis.csv / lon_modis.csv).
             La máscara cubre todo y no hay relleno: es como corría el original de Gastón.
    nc     : grilla completa del NC (754×1340) con la máscara agrandada y rellenada
             (experimento anterior; con --mascara-v1 reproduce la v1 = prueba de regresión).

Entradas : <modis>/M?D09GA.061_{aqua|terra}_*.nc, <modis>/land_mask_modis.mat, lat_modis.csv, lon_modis.csv
Salidas  : <salida>/{sensor}_{variante}_{YYYYMMDD}_{clear|cloudy}.png
           <salida>/comparacion.csv   (una fila por fecha × sensor × variante; se actualiza, no se duplica)
           Salida por defecto: data/frente_experimental_gaston (--grilla gaston)
                               data/frente_experimental        (--grilla nc)

Uso:
    python pipeline/frente/experimento_frente.py --modis "<ruta>/data/modis"
    python pipeline/frente/experimento_frente.py --modis "<ruta>/data/modis" --desde 2026-05-20 --hasta 2026-05-26 \
        --sensores modis_aqua --variantes v1,pct
    # regresión contra la v1:
    python pipeline/frente/experimento_frente.py --modis "<ruta>/data/modis" --grilla nc --mascara-v1 \
        --variantes v1 --sin-png --salida /tmp/regresion --referencia "<ruta vieja>/data/frente_turbidez"

--referencia: carpeta con results_{aqua|terra}_YYYY.csv de la v1. Si se da, compara la variante v1
              contra esos números (prueba de que el núcleo separado reproduce la v1).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frente_nucleo import VARIANTES, detectar_frente, graficar_frente, params_variante  # noqa: E402

PROYECTO = Path(__file__).resolve().parents[2]

SENSORES_MODIS = {
    "modis_aqua":  {"patron": "MYD09GA.061_aqua_*.nc",  "titulo": "MODIS Aqua",  "ref": "aqua"},
    "modis_terra": {"patron": "MOD09GA.061_terra_*.nc", "titulo": "MODIS Terra", "ref": "terra"},
}


# ──────────────────────────────────────────────────────────
# ADAPTADOR MODIS (AppEEARS)
# ──────────────────────────────────────────────────────────
def indice_fechas_modis(modis_dir: Path, patron: str) -> dict[str, Path]:
    """fecha → NC. Si una fecha está en varios NC, gana el más reciente (como la v1)."""
    import xarray as xr
    indice: dict[str, Path] = {}
    for nc in sorted(modis_dir.glob(patron), key=lambda x: x.stat().st_mtime):
        with xr.open_dataset(nc) as ds:
            for t in ds.time.values:
                indice[pd.to_datetime(str(t)).strftime("%Y-%m-%d")] = nc
    return indice


def leer_modis(nc: Path, fecha: str):
    import xarray as xr
    with xr.open_dataset(nc) as ds:
        fechas = [pd.to_datetime(str(t)).strftime("%Y-%m-%d") for t in ds.time.values]
        t = fechas.index(fecha)
        lon, lat = ds["lon"].values, ds["lat"].values
        red = ds["sur_refl_b01_1"].isel(time=t).values.astype(float)
        nir = ds["sur_refl_b02_1"].isel(time=t).values.astype(float)
    lon2d, lat2d = np.meshgrid(lon, lat) if lon.ndim == 1 else (lon, lat)
    return red, nir, lon2d, lat2d, lat, lon


def recorte_gaston(modis_dir: Path, lat_n: np.ndarray, lon_n: np.ndarray) -> tuple[slice, slice]:
    """
    Ventana del NC que coincide con la grilla de Gastón (lat_modis.csv / lon_modis.csv).
    Sin relleno: así corría el original. Corta con error si las grillas no calzan.
    """
    import h5py
    lat_g = pd.read_csv(modis_dir / "lat_modis.csv", header=None).values.ravel()
    lon_g = pd.read_csv(modis_dir / "lon_modis.csv", header=None).values.ravel()
    with h5py.File(modis_dir / "land_mask_modis.mat", "r") as f:
        forma_m = f[list(f.keys())[0]].shape
    if forma_m != (lat_g.size, lon_g.size):
        raise ValueError(f"máscara {forma_m} ≠ csv ({lat_g.size}, {lon_g.size})")
    if np.sign(lat_g[1] - lat_g[0]) != np.sign(lat_n[1] - lat_n[0]) or \
       np.sign(lon_g[1] - lon_g[0]) != np.sign(lon_n[1] - lon_n[0]):
        raise ValueError("la grilla de Gastón y la del NC corren en sentido opuesto")
    r0 = int(np.argmin(np.abs(lat_n - lat_g[0])))
    c0 = int(np.argmin(np.abs(lon_n - lon_g[0])))
    r1, c1 = r0 + lat_g.size, c0 + lon_g.size
    if r1 > lat_n.size or c1 > lon_n.size:
        raise ValueError("la grilla de Gastón no entra en el NC")
    err = max(np.abs(lat_n[r0:r1] - lat_g).max(), np.abs(lon_n[c0:c1] - lon_g).max())
    if err > abs(lat_n[1] - lat_n[0]) / 2:
        raise ValueError(f"grillas desalineadas (error máx {err:.5f}°)")
    return slice(r0, r1), slice(c0, c1)


def mascara_gaston(modis_dir: Path, lat_n: np.ndarray, lon_n: np.ndarray, forma: tuple,
                   como_v1: bool = False, relleno: str | None = None) -> tuple[np.ndarray, tuple]:
    """
    Coloca land_mask_modis.mat en la grilla del NC.
    A diferencia de la v1, el desfasaje se calcula con las coordenadas del NC que se procesa
    (la v1 usaba siempre las del NC de Aqua, aunque procesara Terra).
    Con --grilla gaston el NC ya viene recortado: desfasaje (0, 0), sin relleno.

    relleno: qué poner en las filas/columnas del NC que la máscara no cubre.
      "agua"  : como la v1 (False). Crea franjas de agua artificiales en los bordes de la grilla
                que se conectan con el río y pueden cambiar el contorno costero.
      "borde" : repite la fila/columna más cercana de la máscara (extensión natural). Default salvo como_v1.
    """
    if relleno is None:
        relleno = "agua" if como_v1 else "borde"
    import h5py
    with h5py.File(modis_dir / "land_mask_modis.mat", "r") as f:
        mask_orig = np.array(f[list(f.keys())[0]]).astype(bool)

    lat_g = pd.read_csv(modis_dir / "lat_modis.csv", header=None).values.ravel()
    lon_g = pd.read_csv(modis_dir / "lon_modis.csv", header=None).values.ravel()
    info = (f"lat máscara {lat_g[0]:.4f}→{lat_g[-1]:.4f} | lat NC {lat_n[0]:.4f}→{lat_n[-1]:.4f} | "
            f"lon máscara {lon_g[0]:.4f} | lon NC {lon_n[0]:.4f}")

    # Desfasaje como lo calcula la v1 (con abs(paso), sobre la máscara sin girar)
    paso = abs(lat_n[1] - lat_n[0])
    off_v1 = (round((lat_g[0] - lat_n[0]) / paso), round((lon_g[0] - lon_n[0]) / paso))

    if not como_v1:
        # Orientación: si la grilla de Gastón corre al revés que la del NC, se da vuelta la máscara.
        if np.sign(lat_g[1] - lat_g[0]) != np.sign(lat_n[1] - lat_n[0]):
            print("   AVISO: lat de la máscara y del NC en sentido opuesto → se invierten las filas")
            mask_orig, lat_g = mask_orig[::-1, :], lat_g[::-1]
        if np.sign(lon_g[1] - lon_g[0]) != np.sign(lon_n[1] - lon_n[0]):
            print("   AVISO: lon de la máscara y del NC en sentido opuesto → se invierten las columnas")
            mask_orig, lon_g = mask_orig[:, ::-1], lon_g[::-1]
        # Paso CON signo: con abs(paso) el desfasaje de filas sale con el signo invertido
        # cuando la latitud del NC es decreciente (norte→sur, como en AppEEARS).
        off_r = round((lat_g[0] - lat_n[0]) / (lat_n[1] - lat_n[0]))
        off_c = round((lon_g[0] - lon_n[0]) / (lon_n[1] - lon_n[0]))
        if off_v1 != (off_r, off_c):
            print(f"   AVISO: la v1 usa desfasaje {off_v1}; el cálculo con signo da {(off_r, off_c)}")
    else:
        off_r, off_c = off_v1
    print(f"   {info}")

    out = np.zeros(forma, dtype=bool)
    r0, c0 = max(off_r, 0), max(off_c, 0)
    mg_r0, mg_c0 = max(-off_r, 0), max(-off_c, 0)
    r1 = min(r0 + mask_orig.shape[0] - mg_r0, forma[0])
    c1 = min(c0 + mask_orig.shape[1] - mg_c0, forma[1])
    if r1 > r0 and c1 > c0:
        out[r0:r1, c0:c1] = mask_orig[mg_r0:mg_r0 + (r1 - r0), mg_c0:mg_c0 + (c1 - c0)]
        if relleno == "borde":
            out = np.pad(out[r0:r1, c0:c1], ((r0, forma[0] - r1), (c0, forma[1] - c1)), mode="edge")
    return out, (off_r, off_c)


ZOOMS = {   # ventanas costeras de ~30–40 km donde 1–2 píxeles de corrimiento se ven
    "Montevideo":     (-56.40, -55.95, -35.00, -34.80),
    "Punta del Este": (-55.15, -54.80, -35.05, -34.85),
    "Colonia":        (-57.95, -57.70, -34.55, -34.40),
}


def control_mascara(red, lon2d, lat2d, m_signo, m_v1, png: Path, titulo: str) -> None:
    """
    Borde de la máscara sobre la banda roja, con los dos corrimientos:
    rojo = calculado con signo, cian discontinuo = el de la v1. Vista completa + 3 zooms costeros.
    Conviene una fecha despejada (--fecha-control). Siempre sobre la grilla completa del NC.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    v = np.where(np.isfinite(red), red, np.nan)
    vmin, vmax = np.nanpercentile(v, 2), np.nanpercentile(v, 98)
    fig, axes = plt.subplots(1, 1 + len(ZOOMS), figsize=(26, 7),
                             gridspec_kw={"width_ratios": [2.2] + [1] * len(ZOOMS)})
    for ax, (nombre, caja) in zip(axes, [("Completo", None)] + list(ZOOMS.items())):
        ax.pcolormesh(lon2d, lat2d, v, vmin=vmin, vmax=vmax, cmap="gray")
        ax.contour(lon2d, lat2d, m_v1.astype(float), levels=[0.5], colors="cyan", linewidths=1.0, linestyles="--")
        ax.contour(lon2d, lat2d, m_signo.astype(float), levels=[0.5], colors="red", linewidths=1.0)
        if caja:
            ax.set_xlim(caja[0], caja[1]); ax.set_ylim(caja[2], caja[3])
        ax.set_aspect(1.0 / np.cos(np.radians(-35)))
        ax.set_title(nombre)
    axes[0].legend(handles=[Line2D([], [], color="red", label="con signo"),
                            Line2D([], [], color="cyan", ls="--", label="v1")], loc="lower right")
    fig.suptitle(titulo)
    fig.savefig(png, dpi=110, bbox_inches="tight")
    plt.close(fig)
    print(f"   control de máscara: {png.name}")


# ──────────────────────────────────────────────────────────
# TABLA DE RESULTADOS
# ──────────────────────────────────────────────────────────
CLAVE = ["fecha", "sensor", "variante"]


def guardar_filas(csv: Path, filas: list[dict]) -> pd.DataFrame:
    nuevo = pd.DataFrame(filas)
    if csv.exists() and not nuevo.empty:
        viejo = pd.read_csv(csv, dtype={"fecha": str})
        viejo = viejo.merge(nuevo[CLAVE], on=CLAVE, how="left", indicator=True)
        viejo = viejo[viejo["_merge"] == "left_only"].drop(columns="_merge")
        nuevo = pd.concat([viejo, nuevo], ignore_index=True)
    nuevo = nuevo.sort_values(CLAVE).reset_index(drop=True)
    tmp = csv.with_name(csv.name + ".tmp")
    nuevo.to_csv(tmp, index=False)
    tmp.replace(csv)
    return nuevo


def comparar_con_v1(filas: list[dict], ref_dir: Path) -> None:
    print("\n── Comparación con la v1 (variante v1 vs results_*.csv)")
    hubo = False
    for f in filas:
        if f["variante"] != "v1":
            continue
        sat = SENSORES_MODIS[f["sensor"]]["ref"]
        csv = ref_dir / f"results_{sat}_{f['fecha'][:4]}.csv"
        if not csv.exists():
            continue
        ref = pd.read_csv(csv)
        r = ref[ref["Date"] == f["fecha"]]
        if r.empty:
            continue
        r = r.iloc[0]
        hubo = True

        def dif(a, b):
            if pd.isna(a) and pd.isna(b):
                return "="
            if pd.isna(a) or pd.isna(b):
                return "≠ (uno vacío)"
            return "=" if abs(a - b) < 0.15 else f"≠ ({a} vs {b})"

        print(f"  {f['fecha']} {sat:5s} calidad {'=' if r['Status'] == f['calidad'] else '≠'} | "
              f"área {dif(f['area_km2'], r['Area'])} | dist {dif(f['dist_km'], r['Dist_km'])} | "
              f"NCL {dif(f['lon_cut'], r['Lon_cut'])}")
    if not hubo:
        print("  (no hay fechas en común con la referencia)")


# ──────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description="Banco de pruebas del frente de turbidez.")
    ap.add_argument("--modis", type=Path, default=PROYECTO / "data" / "modis",
                    help="carpeta con los NC de AppEEARS y la máscara de Gastón")
    ap.add_argument("--grilla", choices=["gaston", "nc"], default="gaston",
                    help="gaston: recorta el NC a la grilla de la máscara (como el original, sin relleno); "
                         "nc: grilla completa del NC + máscara agrandada y rellenada")
    ap.add_argument("--salida", type=Path, default=None,
                    help="default: data/frente_experimental_gaston (grilla gaston) o "
                         "data/frente_experimental (grilla nc)")
    ap.add_argument("--sensores", default="modis_aqua,modis_terra")
    ap.add_argument("--variantes", default="v1,pct")
    ap.add_argument("--desde"); ap.add_argument("--hasta")
    ap.add_argument("--sin-png", action="store_true", help="solo métricas (más rápido)")
    ap.add_argument("--referencia", type=Path, help="carpeta con results_*.csv de la v1")
    ap.add_argument("--fecha-control", help="fecha despejada para el PNG de control de la máscara (YYYY-MM-DD)")
    ap.add_argument("--mascara-v1", action="store_true",
                    help="colocar la máscara exactamente como la v1 (prueba de regresión; requiere --grilla nc)")
    a = ap.parse_args()

    if a.mascara_v1 and a.grilla != "nc":
        print("ERROR: --mascara-v1 solo tiene sentido con --grilla nc (la v1 trabajaba sobre la grilla completa)")
        return 1
    if a.salida is None:
        a.salida = PROYECTO / "data" / ("frente_experimental_gaston" if a.grilla == "gaston"
                                        else "frente_experimental")

    sensores = [s.strip() for s in a.sensores.split(",") if s.strip()]
    variantes = [v.strip() for v in a.variantes.split(",") if v.strip()]
    for s in sensores:
        if s not in SENSORES_MODIS:
            print(f"ERROR: sensor no implementado todavía: {s}"); return 1
    for v in variantes:
        if v not in VARIANTES:
            print(f"ERROR: variante desconocida: {v}"); return 1
    for req in ("land_mask_modis.mat", "lat_modis.csv", "lon_modis.csv"):
        if not (a.modis / req).exists():
            print(f"ERROR: falta {a.modis / req}"); return 1
    a.salida.mkdir(parents=True, exist_ok=True)
    print(f"Grilla: {a.grilla} | salida: {a.salida}")

    filas, errores = [], 0
    for sensor in sensores:
        cfg = SENSORES_MODIS[sensor]
        indice = indice_fechas_modis(a.modis, cfg["patron"])
        fechas = sorted(f for f in indice if (not a.desde or f >= a.desde) and (not a.hasta or f <= a.hasta))
        print(f"\n== {cfg['titulo']}: {len(fechas)} fecha(s)")
        mascara_cache: dict[Path, tuple] = {}

        fc = a.fecha_control
        if fc and fc in indice:
            try:
                rc, _, lon2c, lat2c, latc, lonc = leer_modis(indice[fc], fc)
                m_signo, _ = mascara_gaston(a.modis, latc, lonc, rc.shape, como_v1=False)
                m_v1, _ = mascara_gaston(a.modis, latc, lonc, rc.shape, como_v1=True)
                control_mascara(rc, lon2c, lat2c, m_signo, m_v1,
                                a.salida / f"control_mascara_{sensor}_{fc.replace('-', '')}.png",
                                f"{cfg['titulo']} {fc} — borde de la máscara (rojo: con signo · cian: v1)")
            except Exception as e:
                print(f"   control de máscara — ERROR: {e}")
        elif fc:
            print(f"   (la fecha de control {fc} no está en los NC de {cfg['titulo']})")

        for fecha in fechas:
            nc = indice[fecha]
            try:
                red, nir, lon2d, lat2d, lat, lon = leer_modis(nc, fecha)
                if a.grilla == "gaston":
                    rs, cs = recorte_gaston(a.modis, lat, lon)
                    red, nir = red[rs, cs], nir[rs, cs]
                    lon2d, lat2d = lon2d[rs, cs], lat2d[rs, cs]
                    lat, lon = lat[rs], lon[cs]
                if nc not in mascara_cache:
                    print(f"   máscara sobre {nc.name}:")
                    if a.grilla == "gaston":
                        print(f"   recorte del NC a la grilla de Gastón: filas {rs.start}:{rs.stop}, "
                              f"cols {cs.start}:{cs.stop} → {red.shape}")
                    mascara_cache[nc] = mascara_gaston(a.modis, lat, lon, red.shape, como_v1=a.mascara_v1)
                    print(f"   desfasaje usado filas/cols = {mascara_cache[nc][1]}")
                land = mascara_cache[nc][0]
            except Exception as e:
                print(f"   {fecha} — ERROR leyendo: {e}"); errores += 1; continue

            for var in variantes:
                p = params_variante(var)
                try:
                    res = detectar_frente(red, nir, lon2d, lat2d, land, p)
                except Exception as e:
                    print(f"   {fecha} {var} — ERROR en el algoritmo: {e}"); errores += 1; continue
                fila = {
                    "fecha": fecha, "sensor": sensor, "variante": var, "calidad": res["quality"],
                    "grilla": a.grilla,
                    "mascara": "v1+agua" if a.mascara_v1 else ("gaston" if a.grilla == "gaston" else "signo+borde"),
                    "validos_sub": round(res["n_valid"] / res["n_total"], 3) if res["n_total"] else np.nan,
                    "area_km2": None if np.isnan(res["area_km2"]) else round(res["area_km2"], 1),
                    "dist_km":  None if np.isnan(res["dist_km"])  else round(res["dist_km"], 1),
                    "lon_cut":  None if np.isnan(res["lon_cut"])  else round(res["lon_cut"], 3),
                    "fuente": nc.name, "mensaje": res["mensaje"],
                }
                filas.append(fila)
                print(f"   {fecha} {var:4s} {fila['calidad']:6s} válidos={fila['validos_sub']} "
                      f"área={fila['area_km2']} dist={fila['dist_km']} NCL={fila['lon_cut']}"
                      + (f"  [{res['mensaje']}]" if res["mensaje"] else ""))
                if not a.sin_png:
                    png = a.salida / f"{sensor}_{var}_{fecha.replace('-', '')}_{res['quality']}.png"
                    for viejo in a.salida.glob(f"{sensor}_{var}_{fecha.replace('-', '')}_*.png"):
                        viejo.unlink()                       # si cambió la calidad, no dejar dos PNG
                    graficar_frente(res, lon2d, lat2d, f"{cfg['titulo']} [{var}]", fecha, png, p)

    if filas:
        tabla = guardar_filas(a.salida / "comparacion.csv", filas)
        print(f"\nTabla: {a.salida / 'comparacion.csv'} ({len(tabla)} filas)")
    if a.referencia:
        comparar_con_v1(filas, a.referencia)
    print(f"\nResumen: {len(filas)} corrida(s), {errores} error(es)")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
