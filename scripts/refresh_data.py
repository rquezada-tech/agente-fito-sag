#!/usr/bin/env python3
"""Refresca los snapshots de datos oficiales del SAG.

    python scripts/refresh_data.py

Descarga:
  - plaguicidas autorizados   (SAG via datos.gob.cl, API CKAN datastore)
  - plaguicidas cancelados   (idem)
  - plaguicidas prohibidos   (PDF oficial -> pdftotext -> JSON)
  - plaguicidas restringidos (idem)

Requiere: python3.11+, `pdftotext` (poppler) en el PATH.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
CKAN = "https://datos.gob.cl/api/3/action"

# Resource ids del dataset "Listado de plaguicidas" (datos.gob.cl).
RESOURCE_IDS = {
    "autorizados": "4d59dbd7-79dc-42ad-87f9-d53205c773b0",
    "cancelados": "8d502072-71d1-4a8b-a4ab-110e5887662d",
}
PDF_URLS = {
    "prohibidos": (
        "https://datos.gob.cl/dataset/c0fb0c34-59a0-476f-bd19-afdd75197ad5/resource/"
        "e77cfb8f-d6d8-47e7-a99c-bd9c1a094034/download/listado_plaguicidas_prohibidos.pdf"
    ),
    "restringidos": (
        "https://datos.gob.cl/dataset/c0fb0c34-59a0-476f-bd19-afdd75197ad5/resource/"
        "01375316-775d-405a-bdb6-e7a70d35ea01/download/listado_plaguicidas_restringidos.pdf"
    ),
}


def _get(url: str, timeout: int = 240) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _datastore(resource_id: str) -> dict:
    url = f"{CKAN}/datastore_search?resource_id={resource_id}&limit=5000"
    return json.loads(_get(url).decode("utf-8"))["result"]


def refrescar_csv(nombre: str) -> None:
    res = _datastore(RESOURCE_IDS[nombre])
    salida = {
        "_meta": {
            "fuente": "SAG Chile via datos.gob.cl (CKAN datastore_search)",
            "resource_id": RESOURCE_IDS[nombre],
            "total_registros": res["total"],
            "columnas": [f["id"] for f in res["fields"]],
            "descargado": date.today().isoformat(),
        },
        "registros": res["records"],
    }
    ruta = DATA / f"plaguicidas_{nombre}.json"
    ruta.write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  {nombre:14} {res['total']:5} registros -> {ruta.name}")


def refrescar_pdf(nombre: str) -> None:
    ruta_pdf = DATA / f"plaguicidas_{nombre}.pdf"
    ruta_pdf.write_bytes(_get(PDF_URLS[nombre]))
    ruta_txt = DATA / f"plaguicidas_{nombre}.txt"
    subprocess.run(["pdftotext", "-layout", str(ruta_pdf), str(ruta_txt)], check=True)
    print(f"  {nombre:14} PDF -> {ruta_pdf.name} ({ruta_pdf.stat().st_size // 1024} KB)")


META = re.compile(
    r"^(Nombre comun|Sustancia activa|Registro CAS|Composici|Formulaciones|Sinonimo|"
    r"Sin[oó]nimo|Interrumpido|Continu|Uso:|Importaci|Fabricaci|Medio ambiente|Residuos|"
    r"Categoriza|Tabla|Nota|Seg[uú]n|N[oº] de Entrada|Resoluci|Vigencia|Fecha|P[aá]gina|"
    r"Servicio|LISTADO|de formulaci|UIQPA|CAS:|Nombre com[úu]n|componentes)",
    re.I,
)
INICIO_COL2 = re.compile(r"\s+(UIQPA y CAS:|UIQPA:|CAS:|Nombre Qu[ií]mico)")


def _sustancias_prohibidas() -> list[dict]:
    """Extrae la columna 'sustancia activa' del PDF de prohibidos."""
    lineas = (DATA / "plaguicidas_prohibidos.txt").read_text(encoding="utf-8").split("\n")
    salida, vistos = [], set()
    for i, ln in enumerate(lineas):
        m = INICIO_COL2.search(ln)
        if not m:
            continue
        sust = ln[: m.start()].strip().rstrip(".").strip()
        sust = re.sub(r"\s*\((?:[^()]|\([^()]*\))*\)\s*$", "", sust).strip()
        if not sust or len(sust) < 3 or not sust[0].isalpha() or META.match(sust):
            continue
        if sust.upper().startswith(("UIQPA", "CAS")) or sust.endswith(":"):
            continue
        clave = sust.upper()
        if clave in vistos:
            continue
        vistos.add(clave)
        col2 = ln[m.start():].strip()
        cas = re.search(r"CAS:\s*([\d\-]+)", col2)
        salida.append(
            {
                "sustancia_activa": sust,
                "nombre_quimico": re.split(r"CAS:", col2)[0]
                .replace("UIQPA y CAS:", "")
                .replace("UIQPA:", "")
                .strip()[:120],
                "cas": cas.group(1) if cas else "",
                "sinonimos": [
                    x.group(1).strip()
                    for x in re.finditer(r"Sin[oó]nimo:\s*([^\n]{0,100})", "\n".join(lineas[i : i + 10]))
                ],
            }
        )
    return salida


def main() -> int:
    DATA.mkdir(exist_ok=True)
    print("Descargando desde datos.gob.cl (CKAN):")
    for nombre in RESOURCE_IDS:
        refrescar_csv(nombre)
    print("Descargando PDFs del SAG:")
    for nombre in PDF_URLS:
        refrescar_pdf(nombre)

    print("Extrayendo sustancias prohibidas y restringidas:")
    prohibidas = _sustancias_prohibidas()
    # Restringidos: el PDF tiene una sola pagina con 2 sustancias y formato fijo.
    restringidas = [
        {
            "sustancia_activa": "PARAQUAT",
            "resolucion": "909/2001 y 3131/2001",
            "restriccion": (
                "Solo aplicaciones terrestres; aplicadores con equipo completo de proteccion "
                "personal. Formulaciones con emetico o vomitivo, colorante y agente de olor "
                "desagradable como factor de seguridad."
            ),
        },
        {
            "sustancia_activa": "BROMURO DE METILO",
            "resolucion": "6129/2017",
            "restriccion": (
                "Desde 2018 prohibida la distribucion, venta, tenencia y aplicacion de "
                "formulaciones con contenido inferior a 100% p/p. Solo cuarentena o "
                "preembarque con contenido igual o superior a 100% p/p."
            ),
        },
    ]
    salida = {
        "_meta": {
            "fuente": (
                "SAG Chile. Listado Sistematizado de Plaguicidas Prohibidos con Sustancias "
                "Activas (Res. N 6.149 de 2023) y Listado de Plaguicidas de Uso Agricola "
                "Restringidos en Chile (F-RIS-RAI-PA-012, act. 24-02-2020)."
            ),
            "descargado": date.today().isoformat(),
            "nota": (
                "Extraccion automatica del PDF oficial via pdftotext -layout. "
                "Verificar contra el PDF ante uso regulatorio."
            ),
        },
        "prohibidos": prohibidas,
        "restringidos": restringidas,
    }
    ruta = DATA / "plaguicidas_prohibidos_restringidos.json"
    ruta.write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  prohibidas: {len(prohibidas):4}  restringidas: {len(restringidas):3} -> {ruta.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
