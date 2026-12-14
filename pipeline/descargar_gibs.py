#!/usr/bin/env python3
"""
descargar_gibs.py — imágenes de color real MODIS y VIIRS desde NASA GIBS (WMS público, sin token).

Salida : <datos>/sat_cache/modis_truecolor_YYYY-MM-DD.jpg
         <datos>/sat_cache/viirs_YYYY-MM-DD.jpg
         (mismos nombres que dejaba satellite_utils.py, que es lo que lee exportar_satelite.py)

Por qué existe: en el sistema viejo, satellite_utils.py bajaba estas imágenes a demanda
cuando alguien abría la app Streamlit; ningún cron las bajaba. Por eso quedaron en junio.

Lógica por fecha (igual que satellite_utils.py):
  MODIS: Aqua → si no hay, Terra    (la etiqueta de la imagen dice cuál fue)
  VIIRS: SNPP → si no hay, NOAA-20
- Arranca en ayer: la imagen de hoy en GIBS puede estar incompleta y quedaría cacheada a medias.
- Respuesta de error XML o imagen gris uniforme = sin dato; no se guarda y se reintenta en la próxima corrida.
- No vuelve a bajar fechas que ya existen (salvo --forzar). Escribe a .tmp y renombra.

Uso:
    python pipeline/descargar_gibs.py
    python pipeline/descargar_gibs.py --dias 12 --datos /otra/ruta/data --forzar
"""
from __future__ import annotations

import argparse
import io
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw

PROYECTO = Path(__file__).resolve().parents[1]

GIBS_WMS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"
BBOX_W, BBOX_S, BBOX_E, BBOX_N = -58.68, -36.47, -53.10, -33.33   # Río de la Plata / costa uruguaya
IMG_W = 1200
IMG_H = int(IMG_W * (BBOX_N - BBOX_S) / (BBOX_E - BBOX_W))         # ~675 px

# producto → (prefijo de archivo, [(capa GIBS, etiqueta), ...] en orden de preferencia)
PRODUCTOS = {
    "modis": ("modis_truecolor", [
        ("MODIS_Aqua_CorrectedReflectance_TrueColor", "MODIS Aqua"),
        ("MODIS_Terra_CorrectedReflectance_TrueColor", "MODIS Terra"),
    ]),
    "viirs": ("viirs", [
        ("VIIRS_SNPP_CorrectedReflectance_TrueColor", "VIIRS SNPP"),
        ("VIIRS_NOAA20_CorrectedReflectance_TrueColor", "VIIRS NOAA-20"),
    ]),
}

_HDR = {"User-Agent": "ObservatorioMarinoINUMET/1.0", "Accept": "image/jpeg,image/*"}


def pedir(capa: str, fecha: str) -> Image.Image | None:
    params = {
        "SERVICE": "WMS", "REQUEST": "GetMap", "VERSION": "1.3.0",
        "LAYERS": capa, "CRS": "EPSG:4326",
        "BBOX": f"{BBOX_S},{BBOX_W},{BBOX_N},{BBOX_E}",      # WMS 1.3.0 + EPSG:4326: lat,lon
        "WIDTH": IMG_W, "HEIGHT": IMG_H, "FORMAT": "image/jpeg", "TIME": fecha,
    }
    r = requests.get(GIBS_WMS, params=params, headers=_HDR, timeout=60)
    r.raise_for_status()
    if r.content[:5] == b"<?xml" or b"ServiceException" in r.content[:300]:
        return None
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    if np.asarray(img).std() < 2.0:                          # gris uniforme = sin pasada
        return None
    return img


def etiquetar(img: Image.Image, texto: str) -> Image.Image:
    img = img.copy()
    d = ImageDraw.Draw(img)
    w, h = img.size
    d.rectangle([0, h - 22, 300, h], fill=(0, 0, 0))
    d.text((5, h - 18), texto, fill=(255, 255, 255))
    return img


def main() -> int:
    ap = argparse.ArgumentParser(description="Descarga MODIS/VIIRS color real desde NASA GIBS.")
    ap.add_argument("--datos", type=Path, default=PROYECTO / "data")
    ap.add_argument("--dias", type=int, default=12, help="fechas hacia atrás desde ayer")
    ap.add_argument("--forzar", action="store_true")
    a = ap.parse_args()

    salida = a.datos / "sat_cache"
    salida.mkdir(parents=True, exist_ok=True)
    fechas = [(date.today() - timedelta(days=i)).isoformat() for i in range(1, a.dias + 1)]
    print(f"GIBS MODIS/VIIRS — {len(fechas)} fecha(s) ({fechas[-1]} → {fechas[0]}) → {salida}")

    errores = 0
    for prod, (prefijo, capas) in PRODUCTOS.items():
        cuenta = {"ok": 0, "ya_estaba": 0, "sin_dato": 0, "error": 0}
        for fecha in fechas:
            dst = salida / f"{prefijo}_{fecha}.jpg"
            if dst.exists() and not a.forzar:
                cuenta["ya_estaba"] += 1
                continue
            resultado = "sin_dato"
            for capa, etiqueta in capas:
                try:
                    img = pedir(capa, fecha)
                except Exception as e:
                    print(f"  [{prod}] {fecha} {etiqueta} — ERROR: {e}")
                    resultado = "error"
                    continue
                if img is not None:
                    tmp = dst.with_name(dst.name + ".tmp")
                    etiquetar(img, f"{etiqueta} · {fecha}").save(tmp, format="JPEG", quality=88)
                    tmp.replace(dst)
                    print(f"  [{prod}] {fecha} — ok ({etiqueta})")
                    resultado = "ok"
                    break
            cuenta[resultado] += 1
        errores += cuenta["error"]
        print(f"  [{prod}] resumen: " + " ".join(f"{k}={v}" for k, v in cuenta.items()))

    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())