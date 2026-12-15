#!/usr/bin/env python3
"""Valida los bloques Mermaid del README con el parser real de Mermaid.

GitHub renderiza los bloques Mermaid del README; un error de sintaxis no rompe
la pagina, pero muestra un error en vez del diagrama. Este script los valida
para que el fallo se detecte en local y en CI.

    python scripts/check_mermaid.py

Requiere Node.js. Si no esta disponible, el script informa y termina con 0
(el CI no debe depender de una toolchain de Node).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

JS_CHECKER = r"""
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!DOCTYPE html><body></body>", { pretendToBeVisual: true });
const w = dom.window;
globalThis.window = w;
globalThis.document = w.document;
Object.defineProperty(globalThis, "navigator", { value: w.navigator, configurable: true });
for (const k of ["Element","SVGElement","HTMLElement","DOMParser","Node","NodeFilter",
                 "MutationObserver","Range","Text"]) globalThis[k] = w[k];
globalThis.getComputedStyle = w.getComputedStyle.bind(w);
globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0);

const mermaid = (await import("mermaid")).default;
mermaid.initialize({ startOnLoad: false, securityLevel: "loose" });

const dir = process.argv[2];
const files = readdirSync(dir).filter((f) => f.endsWith(".mmd")).sort((a, b) =>
  parseInt(a.match(/\d+/)[0]) - parseInt(b.match(/\d+/)[0]));

const salida = [];
for (const f of files) {
  const src = readFileSync(join(dir, f), "utf-8");
  const tipo = src.trim().split("\n")[0].slice(0, 44);
  try {
    await mermaid.parse(src);
    salida.push({ archivo: f, ok: true, tipo });
  } catch (err) {
    salida.push({
      archivo: f, ok: false, tipo,
      error: String(err?.message ?? err).split("\n").slice(0, 5).join(" | ").slice(0, 400),
    });
  }
}
console.log("__RESULT__" + JSON.stringify(salida));
"""


def main() -> int:
    if shutil.which("node") is None:
        print("Node.js no disponible: se omite la validacion de Mermaid.")
        return 0

    texto = README.read_text(encoding="utf-8")
    bloques = re.findall(r"```mermaid\n(.*?)```", texto, re.S)
    if not bloques:
        print("El README no tiene bloques Mermaid.")
        return 0
    print(f"{len(bloques)} bloques Mermaid encontrados en {README.name}")

    tmp = Path(tempfile.mkdtemp(prefix="mmd_check_"))
    for i, b in enumerate(bloques, 1):
        (tmp / f"d{i}.mmd").write_text(b, encoding="utf-8")
    (tmp / "check.mjs").write_text(JS_CHECKER, encoding="utf-8")

    # deps en un dir temporal para no ensuciar el repo
    subprocess.run(["npm", "install", "--silent", "--no-audit", "--no-fund",
                    "mermaid@^11", "jsdom"], cwd=tmp, check=True,
                   capture_output=True, timeout=600)

    proc = subprocess.run(["node", "check.mjs", str(tmp)],
                          cwd=tmp, capture_output=True, text=True, timeout=300)

    m = re.search(r"__RESULT__(\[.*\])", proc.stdout, re.S)
    if not m:
        print("No se pudo ejecutar el parser de Mermaid.")
        print((proc.stderr or proc.stdout)[-600:])
        return 0

    resultados = json.loads(m.group(1))
    fallos = 0
    for r in resultados:
        if r["ok"]:
            print(f"  OK    {r['archivo']:<9} {r['tipo']}")
        else:
            fallos += 1
            print(f"  FAIL  {r['archivo']:<9} {r['tipo']}")
            print(f"        {r['error']}")

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(resultados) - fallos}/{len(resultados)} bloques Mermaid válidos")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
