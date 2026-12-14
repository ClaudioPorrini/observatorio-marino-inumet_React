#!/usr/bin/env python3
"""
descargar_modis_aqua.py — descarga operativa de MODIS Aqua (MYD09GA) vía AppEEARS para el frente.

Pensado para el cron: NUNCA espera. Cada corrida
  1. revisa los pedidos pendientes (estado guardado en disco) y baja los que ya terminaron;
  2. envía pedidos nuevos, uno por día, para los días de la ventana que todavía no tienen NC.
Lo que no terminó queda para la corrida siguiente (reanudación).

Un NC por día: <modis>/MYD09GA.061_aqua_YYYY-MM-DD.nc  (lo lee indice_fechas_modis tal cual)
Estado:        <modis>/estado_appeears_aqua.json

Credenciales (AppEEARS pide usuario y contraseña, no el token de PO.DAAC):
    EARTHDATA_USER / EARTHDATA_PASS, o ~/.earthdata (línea 1 usuario, línea 2 contraseña; chmod 600)

Uso:
    python pipeline/frente/descargar_modis_aqua.py                  # ventana por defecto (10 días)
    python pipeline/frente/descargar_modis_aqua.py --ventana 30     # rellenar hacia atrás
    python pipeline/frente/descargar_modis_aqua.py --estado         # solo mostrar el estado
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

PROYECTO = Path(__file__).resolve().parents[2]
APP_BASE = "https://appeears.earthdatacloud.nasa.gov/api"

PRODUCTO = "MYD09GA.061"
LAYERS = ["sur_refl_b01_1", "sur_refl_b02_1"]          # rojo y NIR: lo único que usa el frente
BBOX = {"west": -58.68, "south": -36.47, "east": -53.1, "north": -33.33}   # igual que download_modis.py

LATENCIA_DIAS = 2       # no pedir días más recientes: AppEEARS todavía no los tiene
MAX_INTENTOS = 4        # por día (cuenta pedidos vacíos o con error)
REINTENTO_H = 24        # espera mínima antes de volver a pedir un día vacío o con error
VENCE_H = 48            # un pedido sin terminar después de esto se da por perdido y se reenvía

ESTADOS_ERROR = {"error", "failed", "canceled", "cancelled", "expired", "deleted"}


# ──────────────────────────────────────────────────────────
# AppEEARS
# ──────────────────────────────────────────────────────────
def login() -> str | None:
    user, pwd = os.environ.get("EARTHDATA_USER"), os.environ.get("EARTHDATA_PASS")
    if not user or not pwd:
        cred = Path.home() / ".earthdata"
        if cred.exists():
            lineas = cred.read_text().strip().splitlines()
            if len(lineas) >= 2:
                user, pwd = lineas[0].strip(), lineas[1].strip()
    if not user or not pwd:
        print("ERROR: faltan credenciales (EARTHDATA_USER/PASS o ~/.earthdata)")
        return None
    try:
        r = requests.post(f"{APP_BASE}/login", auth=(user, pwd), timeout=30)
        r.raise_for_status()
        return r.json().get("token")
    except Exception as e:
        print(f"ERROR login AppEEARS: {e}")
        return None


def enviar(token: str, fecha: str) -> str | None:
    f = datetime.strptime(fecha, "%Y-%m-%d").strftime("%m-%d-%Y")
    w, s, e, n = BBOX["west"], BBOX["south"], BBOX["east"], BBOX["north"]
    payload = {
        "task_type": "area",
        "task_name": f"frente_aqua_{fecha}",
        "params": {
            "dates": [{"startDate": f, "endDate": f}],
            "layers": [{"product": PRODUCTO, "layer": l} for l in LAYERS],
            "output": {"format": {"type": "netcdf4"}, "projection": "geographic"},
            "geo": {"type": "FeatureCollection", "features": [{
                "type": "Feature", "properties": {},
                "geometry": {"type": "Polygon",
                             "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
            }]},
        },
    }
    try:
        r = requests.post(f"{APP_BASE}/task", json=payload,
                          headers={"Authorization": f"Bearer {token}"}, timeout=60)
        r.raise_for_status()
        return r.json()["task_id"]
    except Exception as e:
        print(f"   {fecha}: ERROR enviando pedido: {e}")
        return None


def consultar(token: str, task_id: str) -> str:
    try:
        r = requests.get(f"{APP_BASE}/task/{task_id}",
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code == 404:
            return "deleted"
        r.raise_for_status()
        return str(r.json().get("status", "desconocido"))
    except Exception as e:
        print(f"   AVISO consultando {task_id}: {e}")
        return "sin_respuesta"


def bajar_nc(token: str, task_id: str, destino: Path) -> bool:
    """Baja el NC del pedido a destino (escribe .tmp y renombra). False si el pedido no trae NC."""
    h = {"Authorization": f"Bearer {token}"}
    r = requests.get(f"{APP_BASE}/bundle/{task_id}", headers=h, timeout=30)
    r.raise_for_status()
    ncs = [f for f in r.json().get("files", []) if f.get("file_name", "").endswith(".nc")]
    if not ncs:
        return False
    nc = next((f for f in ncs if "aid0001" in f["file_name"]), ncs[0])
    tmp = destino.with_name(destino.name + ".tmp")
    with requests.get(f"{APP_BASE}/bundle/{task_id}/{nc['file_id']}", headers=h,
                      timeout=600, stream=True) as rr:
        rr.raise_for_status()
        with open(tmp, "wb") as fout:
            for chunk in rr.iter_content(chunk_size=65536):
                fout.write(chunk)
    tmp.replace(destino)
    return True


def nc_tiene_fecha(nc: Path, fecha: str) -> bool:
    import pandas as pd
    import xarray as xr
    try:
        with xr.open_dataset(nc) as ds:
            return fecha in {pd.to_datetime(str(t)).strftime("%Y-%m-%d") for t in ds.time.values}
    except Exception:
        return False


# ──────────────────────────────────────────────────────────
# ESTADO
# ──────────────────────────────────────────────────────────
def cargar_estado(p: Path) -> dict:
    return json.loads(p.read_text()) if p.exists() else {}


def guardar_estado(p: Path, est: dict) -> None:
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(dict(sorted(est.items())), indent=2, ensure_ascii=False))
    tmp.replace(p)


def horas_desde(iso: str | None) -> float:
    return 1e9 if not iso else (datetime.now() - datetime.fromisoformat(iso)).total_seconds() / 3600


# ──────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description="Descarga operativa MODIS Aqua (AppEEARS), sin esperas.")
    ap.add_argument("--modis", type=Path, default=PROYECTO / "data" / "modis",
                    help="carpeta de los NC diarios (y de la máscara de Gastón)")
    ap.add_argument("--ventana", type=int, default=10, help="días hacia atrás a mantener completos")
    ap.add_argument("--fechas", help="días puntuales YYYY-MM-DD separados por coma (reemplaza la ventana), "
                                     "p. ej. para comparar con GOES un episodio viejo")
    ap.add_argument("--estado", action="store_true", help="solo mostrar el estado guardado")
    a = ap.parse_args()

    a.modis.mkdir(parents=True, exist_ok=True)
    p_estado = a.modis / "estado_appeears_aqua.json"
    est = cargar_estado(p_estado)

    if a.estado:
        for f, d in sorted(est.items()):
            print(f"{f}  {d.get('estado'):10s} intentos={d.get('intentos', 0)}  task={d.get('task_id')}")
        return 0

    hoy = date.today()
    if a.fechas:
        try:
            fechas = sorted({date.fromisoformat(f.strip()).isoformat() for f in a.fechas.split(",") if f.strip()})
        except ValueError as e:
            print(f"ERROR en --fechas: {e}"); return 1
        print(f"Días puntuales: {', '.join(fechas)} | carpeta: {a.modis}")
    else:
        fechas = [(hoy - timedelta(days=k)).isoformat()
                  for k in range(LATENCIA_DIAS, LATENCIA_DIAS + a.ventana)]
        print(f"Ventana: {fechas[-1]} → {fechas[0]} | carpeta: {a.modis}")

    token = login()
    if not token:
        return 1

    nuevos = bajados = errores = 0
    for fecha in sorted(fechas):
        destino = a.modis / f"{PRODUCTO}_aqua_{fecha}.nc"
        d = est.setdefault(fecha, {"estado": "nuevo", "intentos": 0})
        if destino.exists():
            d["estado"] = "listo"
            continue

        # 1) Pedido en curso: ¿terminó?
        if d.get("estado") == "enviado" and d.get("task_id"):
            st = consultar(token, d["task_id"])
            if st == "done":
                try:
                    if bajar_nc(token, d["task_id"], destino) and nc_tiene_fecha(destino, fecha):
                        d["estado"] = "listo"; bajados += 1
                        print(f"   {fecha}: bajado {destino.name}")
                    else:
                        destino.unlink(missing_ok=True)
                        d["estado"] = "vacio"
                        print(f"   {fecha}: pedido terminado sin datos (se reintenta en {REINTENTO_H} h)")
                except Exception as e:
                    d["estado"] = "error"; errores += 1
                    print(f"   {fecha}: ERROR bajando: {e}")
            elif st in ESTADOS_ERROR:
                d["estado"] = "error"; errores += 1
                print(f"   {fecha}: pedido {st}")
            elif horas_desde(d.get("enviado")) > VENCE_H:
                d["estado"] = "error"
                print(f"   {fecha}: pedido sin terminar tras {VENCE_H} h ({st}), se reenvía")
            else:
                print(f"   {fecha}: pendiente ({st})")
            d["actualizado"] = datetime.now().isoformat(timespec="seconds")

        # 2) Sin pedido, o vacío/error con reintento permitido: enviar
        reintentable = d["estado"] in ("vacio", "error") and horas_desde(d.get("enviado")) >= REINTENTO_H
        if d["estado"] == "nuevo" or reintentable or (d["estado"] == "error" and not d.get("task_id")):
            if d.get("intentos", 0) >= MAX_INTENTOS:
                if d["estado"] != "abandonado":
                    print(f"   {fecha}: {MAX_INTENTOS} intentos sin datos, se abandona")
                d["estado"] = "abandonado"
                continue
            tid = enviar(token, fecha)
            if tid:
                d.update(task_id=tid, estado="enviado", intentos=d.get("intentos", 0) + 1,
                         enviado=datetime.now().isoformat(timespec="seconds"))
                nuevos += 1
                print(f"   {fecha}: pedido enviado ({tid}), intento {d['intentos']}")
            else:
                errores += 1
        guardar_estado(p_estado, est)       # después de cada día: si se corta, no se pierde nada

    guardar_estado(p_estado, est)
    print(f"Resumen: {nuevos} pedido(s) nuevo(s), {bajados} bajado(s), {errores} error(es)")
    return 0     # los errores de un día no son fallo del cron: se reintentan solos


if __name__ == "__main__":
    sys.exit(main())
