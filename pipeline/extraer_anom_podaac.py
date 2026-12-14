#!/usr/bin/env python3
"""
extraer_anom_podaac.py — separa la anomalía MUR que trae el NC4 de PO.DAAC.

Entrada : <datos>/raw/nc4/MUR_YYYYMMDD.nc4           (de mur_podaac.py: analysed_sst + sst_anomaly)
Salida  : <datos>/raw/nc4_anom/MUR_anom_YYYYMMDD.nc  (variable sstAnom, en °C, mismo formato que ERDDAP)

Por qué existe: exportar_satelite.py lee la anomalía de nc4_anom/, en un archivo aparte,
y mur_podaac.py la trae dentro del archivo de SST.

- No pisa archivos existentes, salvo con --forzar.
- Escribe a .tmp y renombra: si se corta a mitad, no queda un NC roto.
- Un NC4 sin sst_anomaly (por ejemplo, uno viejo de ERDDAP) se saltea con aviso.

Uso:
    python pipeline/extraer_anom_podaac.py
    python pipeline/extraer_anom_podaac.py --datos /otra/ruta/data --dias 12 --forzar
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import xarray as xr

PROYECTO = Path(__file__).resolve().parents[1]


def extraer(src: Path, dst: Path) -> str:
    with xr.open_dataset(src) as ds:
        if "sst_anomaly" not in ds.data_vars:
            return "sin_anom"
        da = ds["sst_anomaly"].load()
        atributos = dict(ds.attrs)   # el título "Daily MUR SST..." es lo que exportar_satelite usa para reconocer MUR

    renombres = {k: v for k, v in (("lat", "latitude"), ("lon", "longitude")) if k in da.dims}
    da = da.rename(renombres).rename("sstAnom")
    # Diferencia de temperaturas: el valor es el mismo en K que en °C.
    da.attrs = {
        "units": "degree_C",
        "long_name": "SST anomaly (MUR v4.1, variable sst_anomaly de PO.DAAC)",
        "source_file": src.name,
    }
    out = da.to_dataset()
    out.attrs = atributos
    for nombre in out.variables:          # sacar codificación heredada (scale_factor, chunks)
        out[nombre].encoding = {}

    tmp = dst.with_name(dst.name + ".tmp")
    out.to_netcdf(tmp, encoding={"sstAnom": {"zlib": True, "complevel": 4, "dtype": "float32",
                                             "_FillValue": float("nan")}})
    tmp.replace(dst)
    return "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description="Extrae sst_anomaly de los NC4 de PO.DAAC a nc4_anom/.")
    ap.add_argument("--datos", type=Path, default=PROYECTO / "data", help="carpeta data/ (default: la del proyecto)")
    ap.add_argument("--dias", type=int, default=12, help="revisar los últimos N archivos de SST")
    ap.add_argument("--forzar", action="store_true", help="regenerar aunque ya exista")
    a = ap.parse_args()

    nc4_dir = a.datos / "raw" / "nc4"
    anom_dir = a.datos / "raw" / "nc4_anom"
    if not nc4_dir.is_dir():
        print(f"ERROR: no existe {nc4_dir}")
        return 1
    anom_dir.mkdir(parents=True, exist_ok=True)

    fuentes = sorted(nc4_dir.glob("MUR_????????.nc4"))[-a.dias:]
    print(f"Anomalía MUR — {len(fuentes)} archivo(s) en {nc4_dir} → {anom_dir}")

    cuenta = {"ok": 0, "ya_estaba": 0, "sin_anom": 0, "error": 0}
    for src in fuentes:
        fecha = src.stem[4:]
        dst = anom_dir / f"MUR_anom_{fecha}.nc"
        if dst.exists() and not a.forzar:
            cuenta["ya_estaba"] += 1
            continue
        try:
            res = extraer(src, dst)
        except Exception as e:  # un archivo roto no frena al resto
            print(f"  {fecha} — ERROR: {e}")
            cuenta["error"] += 1
            continue
        cuenta[res] += 1
        print(f"  {fecha} — {'ok' if res == 'ok' else 'sin sst_anomaly, salteo'}")

    print("Resumen: " + " ".join(f"{k}={v}" for k, v in cuenta.items()))
    return 1 if cuenta["error"] else 0


if __name__ == "__main__":
    sys.exit(main())