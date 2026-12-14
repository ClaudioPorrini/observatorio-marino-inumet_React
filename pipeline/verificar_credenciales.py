"""
verificar_credenciales.py
=========================
Revisa las credenciales de NASA Earthdata sin mostrarlas:

  1. Token PO.DAAC (MUR): lee el vencimiento (campo `exp` del JWT) y la cuenta (`uid`).
  2. Login AppEEARS (~/.earthdata): que exista, tenga 2 líneas y no sea el texto de ejemplo.

Uso:
    python3 pipeline/verificar_credenciales.py
    python3 pipeline/verificar_credenciales.py --token /run/secrets/earthdata_token --login ~/.earthdata --dias-aviso 10

Salida:
    0 = todo bien
    3 = el token vence en menos de --dias-aviso días (sigue funcionando)
    4 = token vencido, ilegible o ausente → MUR va a fallar
    5 = login AppEEARS ausente o sin completar → el frente no descarga
    (si hay más de un problema, sale con el más grave: 4 > 5 > 3)
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

EJEMPLOS = {"TU_USUARIO", "TU_CONTRASEÑA", "TU_CLAVE", "USUARIO", "PASSWORD", ""}


def revisar_token(ruta: Path, dias_aviso: int) -> int:
    if not ruta.is_file():
        print(f"ERROR token: no existe {ruta}")
        return 4
    try:
        partes = ruta.read_text(encoding="utf-8").strip().split(".")
        payload = partes[1] + "=" * (-len(partes[1]) % 4)          # base64url sin relleno
        datos = json.loads(base64.urlsafe_b64decode(payload))
        vence = datetime.fromtimestamp(int(datos["exp"]), tz=timezone.utc)
    except Exception as e:
        print(f"ERROR token: no se pudo leer el vencimiento ({type(e).__name__})")
        return 4

    cuenta = datos.get("uid", "?")
    proveedor = datos.get("identity_provider", "edl")
    quedan = (vence - datetime.now(timezone.utc)).total_seconds() / 86400
    fecha = vence.strftime("%Y-%m-%d %H:%M UTC")

    if quedan <= 0:
        print(f"ERROR token: VENCIDO el {fecha} · cuenta {cuenta}")
        return 4
    if quedan < dias_aviso:
        print(f"ALERTA token: vence en {quedan:.1f} días ({fecha}) · cuenta {cuenta} · "
              f"renovar en https://urs.earthdata.nasa.gov → Generate Token")
        return 3
    print(f"OK token: vence en {quedan:.0f} días ({fecha}) · cuenta {cuenta} · login {proveedor}")
    return 0


def revisar_login(ruta: Path) -> int:
    if not ruta.is_file():
        print(f"ERROR login AppEEARS: no existe {ruta}")
        return 5
    try:
        lineas = [l.strip() for l in ruta.read_text(encoding="utf-8").splitlines()]
    except Exception as e:
        print(f"ERROR login AppEEARS: no se puede leer {ruta} ({type(e).__name__})")
        return 5
    usuario = lineas[0] if lineas else ""
    clave = lineas[1] if len(lineas) > 1 else ""
    if usuario.upper() in EJEMPLOS or clave.upper() in EJEMPLOS:
        print(f"ERROR login AppEEARS: {ruta} tiene texto de ejemplo o le falta una línea "
              f"(línea 1 usuario, línea 2 contraseña)")
        return 5
    print(f"OK login AppEEARS: usuario {usuario}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Revisa credenciales Earthdata sin mostrarlas.")
    ap.add_argument("--token", type=Path, default=Path("/run/secrets/earthdata_token"))
    ap.add_argument("--login", type=Path, default=Path.home() / ".earthdata")
    ap.add_argument("--dias-aviso", type=int, default=10)
    ap.add_argument("--solo", choices=["token", "login"], help="revisar una sola credencial")
    args = ap.parse_args()

    codigos = set()
    if args.solo in (None, "token"):
        codigos.add(revisar_token(args.token, args.dias_aviso))
    if args.solo in (None, "login"):
        codigos.add(revisar_login(args.login.expanduser()))
    for c in (4, 5, 3):
        if c in codigos:
            return c
    return 0


if __name__ == "__main__":
    sys.exit(main())
