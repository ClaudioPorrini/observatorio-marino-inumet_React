"""
descargar_color_real.py — v1.0
==============================
Descarga imágenes de color real (NASA GIBS, sin credenciales) para la región
del Observatorio y las deja en UNA carpeta de salida fija, lista para que IT
las suba a su plataforma.

Región: lon -58.68° a -53.10°  |  lat -36.47° a -33.33°  (definida en satellite_utils.py)

Productos (una subcarpeta cada uno):
  modis_aqua    MODIS Aqua   color real, 250 m
  modis_terra   MODIS Terra  color real, 250 m
  viirs         VIIRS: NOAA-21 (primario) → NOAA-20 (respaldo) → SNPP (solo fechas viejas)

Salida (por defecto):  data/entrega_it/color_real/
  modis_aqua/modis_aqua_YYYY-MM-DD.jpg
  modis_terra/modis_terra_YYYY-MM-DD.jpg
  viirs/viirs_YYYY-MM-DD.jpg
  manifest.json            ← contrato con IT: qué hay, de qué fecha, de qué satélite

Las fechas son días UTC. Pide desde AYER hacia atrás (el día en curso nunca está completo).

Uso:
  python3 descargar_color_real.py                      # últimos 12 días, 3 productos
  python3 descargar_color_real.py --dias 30
  python3 descargar_color_real.py --productos viirs modis_aqua
  python3 descargar_color_real.py --salida /ruta/absoluta/entrega
  python3 descargar_color_real.py --forzar             # re-descarga aunque exista

Códigos de salida:
  0  OK
  2  algún producto sin imagen en los últimos 3 días (para alertas de IT)

Requisitos: python3, requests, Pillow, numpy  +  satellite_utils.py en la misma carpeta.
Ejecutar desde la carpeta del proyecto (las rutas por defecto son relativas).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import satellite_utils as su

SALIDA_DEFECTO = Path("data/entrega_it/color_real")
DIAS_ALERTA = 3          # si lo más reciente tiene más de N días → alerta (exit 2)
DIAS_DEFINITIVA = 3      # desde esta antigüedad se acepta una imagen aunque sea parcial

# producto → [(clave en su.LAYERS, nombre en la etiqueta), ...] en orden de preferencia
PRODUCTOS: dict[str, list[tuple[str, str]]] = {
    "modis_aqua":  [("MODIS", "MODIS Aqua")],
    "modis_terra": [("MODIS_TERRA", "MODIS Terra")],
    "viirs":       [("VIIRS_NOAA21", "VIIRS NOAA-21"),
                    ("VIIRS_NOAA20", "VIIRS NOAA-20"),
                    ("VIIRS", "VIIRS SNPP")],
}


# ──────────────────────────────────────────────────────────
# Utilidades
# ──────────────────────────────────────────────────────────
def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(msg: str) -> None:
    print(f"[{_ts()}] {msg}", flush=True)


def _hoy_utc() -> date:
    return datetime.now(timezone.utc).date()


def _escribir_jpeg(img, dst: Path) -> None:
    """Escritura atómica: se escribe a .tmp y se renombra (IT nunca ve un archivo a medias)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        img.convert("RGB").save(tmp, format="JPEG", quality=88)
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()


def _escribir_json(data: dict, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()


def _fecha_de_archivo(p: Path, producto: str) -> date | None:
    try:
        return date.fromisoformat(p.stem.replace(f"{producto}_", "", 1))
    except ValueError:
        return None


# ──────────────────────────────────────────────────────────
# Descarga de un (producto, día)
# ──────────────────────────────────────────────────────────
def descargar_dia(producto: str, fecha: date, salida: Path, hoy: date, forzar: bool):
    """Retorna (estado, meta). estado ∈ {existe, nueva, parcial, sin_datos}."""
    dst = salida / producto / f"{producto}_{fecha.isoformat()}.jpg"
    if dst.exists() and not forzar:
        return "existe", None

    definitiva = (hoy - fecha).days >= DIAS_DEFINITIVA
    mejor_parcial = None
    for clave, nombre in PRODUCTOS[producto]:
        img = su._fetch_wms(su.LAYERS[clave], fecha.isoformat())
        if img is None:
            continue
        cob = float(img.info.get("cobertura", 1.0))
        if cob >= su.COBERTURA_MIN or definitiva:
            etiquetada = su._agregar_etiqueta(img, f"{nombre} · {fecha.isoformat()}")
            _escribir_jpeg(etiquetada, dst)
            return "nueva", {"fuente": nombre, "cobertura": round(cob, 3)}
        if mejor_parcial is None or cob > mejor_parcial["cobertura"]:
            mejor_parcial = {"fuente": nombre, "cobertura": round(cob, 3)}

    if mejor_parcial:
        return "parcial", mejor_parcial     # reciente e incompleta: NO se escribe, se reintenta
    return "sin_datos", None


# ──────────────────────────────────────────────────────────
# Manifest
# ──────────────────────────────────────────────────────────
def actualizar_manifest(salida: Path, nuevas: dict[str, dict]) -> dict:
    mpath = salida / "manifest.json"
    try:
        previo = json.loads(mpath.read_text(encoding="utf-8")).get("archivos", {})
    except (FileNotFoundError, json.JSONDecodeError):
        previo = {}

    archivos: dict[str, dict] = {}
    for producto in PRODUCTOS:
        carpeta = salida / producto
        if not carpeta.exists():
            continue
        for f in sorted(carpeta.glob(f"{producto}_*.jpg")):
            f_fecha = _fecha_de_archivo(f, producto)
            if f_fecha is None:
                continue
            rel = f"{producto}/{f.name}"
            meta = {"producto": producto, "fecha": f_fecha.isoformat(),
                    "fuente": None, "cobertura": None, "descargado": None}
            meta.update(previo.get(rel, {}))
            meta.update(nuevas.get(rel, {}))
            meta["bytes"] = f.stat().st_size
            archivos[rel] = meta

    manifest = {
        "generado": _ts(),
        "region": {"oeste": su.BBOX_W, "sur": su.BBOX_S, "este": su.BBOX_E, "norte": su.BBOX_N},
        "tamano_px": [su.IMG_W, su.IMG_H],
        "archivos": archivos,
    }
    _escribir_json(manifest, mpath)
    return manifest


# ──────────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────────
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Descarga color real MODIS/VIIRS (GIBS) a una carpeta fija")
    ap.add_argument("--dias", type=int, default=12, help="días hacia atrás desde ayer (default: 12)")
    ap.add_argument("--salida", type=Path, default=SALIDA_DEFECTO, help=f"carpeta de salida (default: {SALIDA_DEFECTO})")
    ap.add_argument("--productos", nargs="+", choices=list(PRODUCTOS), default=list(PRODUCTOS))
    ap.add_argument("--forzar", action="store_true", help="re-descargar aunque el archivo exista")
    args = ap.parse_args(argv)
    if args.dias < 1:
        ap.error("--dias debe ser >= 1")

    hoy = _hoy_utc()
    salida = args.salida
    _log(f"INICIO | hoy UTC {hoy} | {args.dias} días | productos: {', '.join(args.productos)} | salida: {salida.resolve()}")

    nuevas: dict[str, dict] = {}
    resumen = {p: {"existe": 0, "nueva": 0, "parcial": 0, "sin_datos": 0} for p in args.productos}

    for producto in args.productos:
        for i in range(1, args.dias + 1):
            fecha = hoy - timedelta(days=i)
            estado, meta = descargar_dia(producto, fecha, salida, hoy, args.forzar)
            resumen[producto][estado] += 1
            if estado == "nueva":
                rel = f"{producto}/{producto}_{fecha.isoformat()}.jpg"
                nuevas[rel] = {**meta, "descargado": _ts()}
                _log(f"{producto} {fecha} OK ({meta['fuente']}, cobertura {meta['cobertura']:.0%})")
            elif estado == "parcial":
                _log(f"{producto} {fecha} PARCIAL ({meta['fuente']}, {meta['cobertura']:.0%}) → se reintenta")
            elif estado == "sin_datos":
                _log(f"{producto} {fecha} sin datos")

    manifest = actualizar_manifest(salida, nuevas)

    alertas = []
    for producto in args.productos:
        fechas = [date.fromisoformat(m["fecha"]) for m in manifest["archivos"].values() if m["producto"] == producto]
        ultima = max(fechas) if fechas else None
        if ultima is None or (hoy - ultima).days > DIAS_ALERTA:
            alertas.append(f"{producto}: última imagen {ultima or 'ninguna'}")

    _log("RESUMEN " + " | ".join(
        f"{p}: {r['nueva']} nuevas, {r['existe']} ya estaban, {r['parcial']} parciales, {r['sin_datos']} sin datos"
        for p, r in resumen.items()))
    if alertas:
        _log("ALERTA sin imágenes recientes → " + "; ".join(alertas))
        return 2
    _log("FIN OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())