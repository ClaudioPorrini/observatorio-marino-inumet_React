#!/usr/bin/env python3
"""
mur_podaac.py — Descarga MUR SST 1 km desde PO.DAAC (Earthdata)
Uso:
    export EARTHDATA_TOKEN=tu_token
    python3 mur_podaac.py --desde 2026-09-08 --hasta 2026-09-14
    python3 mur_podaac.py --dias 7

Salida: data/raw/nc4/MUR_YYYYMMDD.nc4
"""
from __future__ import annotations
import argparse, os, sys, time
from datetime import date, timedelta
from pathlib import Path

import requests

# ── Config ────────────────────────────────────────────────
COLLECTION = "C1996881146-POCLOUD"
TEMPLATE   = ("{fecha}090000-JPL-L4_GHRSST-SSTfnd-MUR-GLOB-v02.0-fv04.1.dap.nc4")
BASE_URL   = f"https://opendap.earthdata.nasa.gov/collections/{COLLECTION}/granules/"

# Región Uruguay (índices sobre la grilla global 0.01°, lat=-90+idx*0.01)
LAT_MIN_IDX, LAT_MAX_IDX = 4700, 6000     # -43° a -30°
LON_MIN_IDX, LON_MAX_IDX = 12100, 13100   # -59° a -49°

OUT = Path("data/raw/nc4")
OUT.mkdir(parents=True, exist_ok=True)

NC_MAGIC = (b"CDF", b"\x89HD")


def _dap4_ce() -> str:
    """Cadena dap4.ce para recortar la región uruguaya, incluyendo la anomalía."""
    return (
        f"/analysed_sst[0:1:0]"
        f"[{LAT_MIN_IDX}:1:{LAT_MAX_IDX}]"
        f"[{LON_MIN_IDX}:1:{LON_MAX_IDX}];"
        f"/sst_anomaly[0:1:0]"                      # <-- NUEVO
        f"[{LAT_MIN_IDX}:1:{LAT_MAX_IDX}]"          # <-- NUEVO
        f"[{LON_MIN_IDX}:1:{LON_MAX_IDX}];"         # <-- NUEVO
        f"/lat[{LAT_MIN_IDX}:1:{LAT_MAX_IDX}];"
        f"/lon[{LON_MIN_IDX}:1:{LON_MAX_IDX}];"
        f"/time[0:1:0]"
    )


def bajar_dia(fecha: date, token: str, timeout=(10, 120)) -> dict:
    out = OUT / f"MUR_{fecha.strftime('%Y%m%d')}.nc4"
    if out.exists() and out.stat().st_size > 1000:
        return {"status": "cache", "size_kb": out.stat().st_size // 1024}

    granule = TEMPLATE.format(fecha=fecha.isoformat().replace("-", ""))
    url = BASE_URL + granule
    params = {"dap4.ce": _dap4_ce()}
    headers = {"Authorization": f"Bearer {token}"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=timeout)
    except requests.RequestException as e:
        return {"status": "error", "msg": f"{type(e).__name__}: {e}"}

    if r.status_code == 200 and r.content.startswith(NC_MAGIC):
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_bytes(r.content)
        tmp.replace(out)
        return {"status": "ok", "size_kb": len(r.content) // 1024}

    cuerpo = r.content[:200].decode(errors="ignore").replace("\n", " ")
    if r.status_code in (400, 404):
        return {"status": "no_data", "msg": f"HTTP {r.status_code}: {cuerpo[:120]}"}
    if r.status_code == 401:
        return {"status": "error", "msg": "401 Unauthorized — token expirado o inválido"}
    return {"status": "error", "msg": f"HTTP {r.status_code}: {cuerpo[:150]}"}


def fechas(args) -> list[date]:
    if args.desde and args.hasta:
        d0, d1 = date.fromisoformat(args.desde), date.fromisoformat(args.hasta)
        return [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
    hoy = date.today()
    return [hoy - timedelta(days=i) for i in range(1, args.dias + 1)]


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dias", type=int, default=7)
    p.add_argument("--desde"); p.add_argument("--hasta")
    p.add_argument("--pausa", type=float, default=1.0)
    args = p.parse_args(argv)

    token = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not token:
        print("❌ Falta EARTHDATA_TOKEN")
        return 1

    fs = fechas(args)
    print(f"MUR SST 1 km (PO.DAAC) — {len(fs)} día(s) → {OUT.resolve()}\n")

    ok = cache = nodata = err = 0
    for d in fs:
        r = bajar_dia(d, token)
        if   r["status"] == "ok":      print(f"  {d} ✅ {r['size_kb']} KB");  ok += 1
        elif r["status"] == "cache":   print(f"  {d} 📁 cache");              cache += 1
        elif r["status"] == "no_data": print(f"  {d} · {r['msg'][:90]}");     nodata += 1
        else:                          print(f"  {d} ⚠️  {r['msg'][:120]}");  err += 1
        time.sleep(args.pausa)

    print(f"\nResumen: ok={ok} cache={cache} sin_dato={nodata} error={err}")
    if err:     return 1
    if ok + cache == 0: return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())