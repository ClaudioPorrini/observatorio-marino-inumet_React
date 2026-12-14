"""
satellite_utils.py — v2.1
==========================
Descarga imágenes de color real via NASA GIBS WMS.
Región: costa uruguaya / Río de la Plata
  lon: -58.68° a -53.1°W
  lat: -36.47° a -33.33°S

Productos:
  MODIS   → MODIS Aqua CorrectedReflectance TrueColor (250m)
  VIIRS   → VIIRS NOAA-21 / NOAA-20 / SNPP CorrectedReflectance TrueColor

Uso desde app_v3.py:
    from satellite_utils import get_satellite_image, find_last_available
    img, msg = get_satellite_image("MODIS", "2026-05-18")
"""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

CACHE_DIR = Path("data/sat_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# ──────────────────────────────────────────────────────────
# REGIÓN — misma que download_modis.py
# ──────────────────────────────────────────────────────────
BBOX_W = -58.68
BBOX_S = -36.47
BBOX_E = -53.10
BBOX_N = -33.33

# Dimensiones de salida — proporción correcta para la región
IMG_W = 1200
IMG_H = int(IMG_W * (BBOX_N - BBOX_S) / (BBOX_E - BBOX_W))  # ~560px

# ──────────────────────────────────────────────────────────
# HEADERS
# ──────────────────────────────────────────────────────────
_HDR = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Referer": "https://worldview.earthdata.nasa.gov/",
    "Accept":  "image/jpeg,image/png,image/*,*/*",
}

# ──────────────────────────────────────────────────────────
# WMS NASA GIBS
# ──────────────────────────────────────────────────────────
GIBS_WMS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"

LAYERS = {
    "MODIS":  "MODIS_Aqua_CorrectedReflectance_TrueColor",
    "MODIS_TERRA": "MODIS_Terra_CorrectedReflectance_TrueColor",
    "VIIRS":  "VIIRS_SNPP_CorrectedReflectance_TrueColor",
    "VIIRS_NOAA20": "VIIRS_NOAA20_CorrectedReflectance_TrueColor",
    "VIIRS_NOAA21": "VIIRS_NOAA21_CorrectedReflectance_TrueColor",
}

COBERTURA_MIN = 0.90   # debajo de esto la imagen se considera parcial


def _wms_url(layer: str, date_str: str) -> str:
    # EPSG:4326: orden lat_min,lon_min,lat_max,lon_max
    bbox = f"{BBOX_S},{BBOX_W},{BBOX_N},{BBOX_E}"
    return (
        f"{GIBS_WMS}"
        f"?SERVICE=WMS&REQUEST=GetMap&VERSION=1.3.0"
        f"&LAYERS={layer}"
        f"&CRS=EPSG:4326"
        f"&BBOX={bbox}"
        f"&WIDTH={IMG_W}&HEIGHT={IMG_H}"
        f"&FORMAT=image/jpeg"
        f"&TIME={date_str}"
    )


def _fetch_wms(layer: str, date_str: str, timeout: int = 30) -> Image.Image | None:
    """Descarga imagen WMS. Retorna PIL Image o None."""
    url = _wms_url(layer, date_str)
    try:
        r = requests.get(url, headers=_HDR, timeout=timeout)
        r.raise_for_status()
        # Verificar que es una imagen real (no un XML de error)
        if b"ServiceException" in r.content[:200] or b"<?xml" in r.content[:10]:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
        # Sin datos = píxeles negros (no-data de GIBS). Se mide la cobertura.
        import numpy as np
        arr = np.asarray(img)
        cobertura = 1.0 - float((arr.max(axis=2) <= 8).mean())  # 8 absorbe ruido JPEG
        if cobertura < 0.05:
            return None
        img.info["cobertura"] = cobertura
        return img
    except Exception:
        return None


def _agregar_etiqueta(img: Image.Image, texto: str) -> Image.Image:
    """Agrega etiqueta con fecha y fuente en la esquina inferior izquierda."""
    img = img.copy()
    draw = ImageDraw.Draw(img)
    # Fondo semitransparente
    w, h = img.size
    draw.rectangle([0, h - 22, 300, h], fill=(0, 0, 0))
    draw.text((5, h - 18), texto, fill=(255, 255, 255))
    return img


def _cachear(img: Image.Image, path: Path, date_str: str) -> None:
    """Guarda en caché solo si la imagen es completa, o si ya es vieja (>= 3 días)."""
    vieja = (date.today() - date.fromisoformat(date_str)).days >= 3
    if img.info.get("cobertura", 1.0) >= COBERTURA_MIN or vieja:
        img.save(path, quality=88)


# ──────────────────────────────────────────────────────────
# MODIS AQUA
# ──────────────────────────────────────────────────────────
def fetch_modis_truecolor(date_str: str) -> Image.Image | None:
    cache_path = CACHE_DIR / f"modis_truecolor_{date_str}.jpg"
    if cache_path.exists():
        try:
            return Image.open(cache_path)
        except Exception:
            cache_path.unlink()

    img = _fetch_wms(LAYERS["MODIS"], date_str)
    if img:
        img_label = _agregar_etiqueta(img, f"MODIS Aqua · {date_str}")
        _cachear(img_label, cache_path, date_str)
        return img_label
    return None


# ──────────────────────────────────────────────────────────
# MODIS TERRA (fallback)
# ──────────────────────────────────────────────────────────
def fetch_modis_terra(date_str: str) -> Image.Image | None:
    cache_path = CACHE_DIR / f"modis_terra_{date_str}.jpg"
    if cache_path.exists():
        try:
            return Image.open(cache_path)
        except Exception:
            cache_path.unlink()

    img = _fetch_wms(LAYERS["MODIS_TERRA"], date_str)
    if img:
        img_label = _agregar_etiqueta(img, f"MODIS Terra · {date_str}")
        _cachear(img_label, cache_path, date_str)
        return img_label
    return None


# ──────────────────────────────────────────────────────────
# VIIRS SNPP
# ──────────────────────────────────────────────────────────
def fetch_viirs(date_str: str) -> Image.Image | None:
    cache_path = CACHE_DIR / f"viirs_{date_str}.jpg"
    if cache_path.exists():
        try:
            return Image.open(cache_path)
        except Exception:
            cache_path.unlink()

    # Orden: NOAA-21 (primario) → NOAA-20 → SNPP (solo fechas anteriores al 2/11/2026)
    for clave, nombre in [("VIIRS_NOAA21", "NOAA-21"),
                          ("VIIRS_NOAA20", "NOAA-20"),
                          ("VIIRS",        "SNPP")]:
        img = _fetch_wms(LAYERS[clave], date_str)
        if img:
            img_label = _agregar_etiqueta(img, f"VIIRS {nombre} · {date_str}")
            _cachear(img_label, cache_path, date_str)
            return img_label
    return None


# ──────────────────────────────────────────────────────────
# API PÚBLICA
# ──────────────────────────────────────────────────────────
def get_satellite_image(producto: str, date_str: str) -> tuple[Image.Image | None, str]:
    """
    Retorna (imagen PIL, mensaje).
    producto: "MODIS" o "VIIRS"
    """
    if producto == "MODIS":
        img = fetch_modis_truecolor(date_str)
        if img:
            return img, f"MODIS Aqua color real · {date_str} · 250m"
        img = fetch_modis_terra(date_str)
        if img:
            return img, f"MODIS Terra color real (fallback) · {date_str} · 250m"
        return None, (
            f"Sin imagen MODIS disponible para {date_str}. "
            "Puede haber cobertura de nubes o datos aún no disponibles."
        )

    elif producto == "VIIRS":
        img = fetch_viirs(date_str)
        if img:
            return img, f"VIIRS color real · {date_str} · 375m"
        return None, (
            f"Sin imagen VIIRS disponible para {date_str}."
        )

    return None, f"Producto '{producto}' no reconocido."


def find_last_available(producto: str, max_days: int = 10) -> str | None:
    """Busca la fecha más reciente con imagen disponible."""
    today = date.today()
    for i in range(1, max_days + 1):
        d = (today - timedelta(days=i)).isoformat()
        img, _ = get_satellite_image(producto, d)
        if img:
            return d
    return None


# ──────────────────────────────────────────────────────────
# CLI — para probar desde terminal
# ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Descarga imágenes satelitales de color real")
    parser.add_argument("--producto", choices=["MODIS", "VIIRS"], default="MODIS")
    parser.add_argument("--fecha", default=(date.today() - timedelta(days=2)).isoformat())
    args = parser.parse_args()

    print(f"\nDescargando {args.producto} — {args.fecha}")
    img, msg = get_satellite_image(args.producto, args.fecha)
    if img:
        out = CACHE_DIR / f"test_{args.producto}_{args.fecha}.jpg"
        img.save(out)
        print(f"✅ {msg}")
        print(f"   Guardado: {out}")
        print(f"   Tamaño: {img.size}")
    else:
        print(f"❌ {msg}")