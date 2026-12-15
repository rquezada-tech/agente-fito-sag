#!/usr/bin/env python3
"""Verifica que los snapshots de datos oficiales esten completos y versionados."""

from __future__ import annotations

import json
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"

MIN_ESPERADOS = {
    "plaguicidas_autorizados.json": ("_meta.total_registros", 1000),
    "plaguicidas_cancelados.json": ("_meta.total_registros", 200),
}


def main() -> int:
    errores: list[str] = []

    for nombre, (ruta_valor, minimo) in MIN_ESPERADOS.items():
        archivo = DATA / nombre
        if not archivo.exists():
            errores.append(f"falta {nombre}")
            continue
        datos = json.loads(archivo.read_text(encoding="utf-8"))
        valor = datos
        for parte in ruta_valor.split("."):
            valor = valor.get(parte, 0) if isinstance(valor, dict) else 0
        if valor < minimo:
            errores.append(f"{nombre}: {ruta_valor}={valor} (minimo {minimo})")
        else:
            print(f"  {nombre}: {valor} registros")

    arch = DATA / "plaguicidas_prohibidos_restringidos.json"
    if not arch.exists():
        errores.append("falta plaguicidas_prohibidos_restringidos.json")
    else:
        datos = json.loads(arch.read_text(encoding="utf-8"))
        prohibidas = len(datos.get("prohibidos") or [])
        restringidas = len(datos.get("restringidos") or [])
        if prohibidas < 100:
            errores.append(f"prohibidas: {prohibidas} (minimo 100)")
        else:
            print(f"  prohibidas: {prohibidas} sustancias")
        if restringidas < 1:
            errores.append(f"restringidas: {restringidas} (minimo 1)")
        else:
            print(f"  restringidas: {restringidas} sustancias")

    if errores:
        print("\nDATOS INCOMPLETOS:")
        for e in errores:
            print(f"  - {e}")
        return 1
    print("datos ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
