"""Harness de evals: mide si el agente acierta y si los guardrails cortan.

Dos familias:

- evals deterministicos: miden el codigo (guardrails, LMR, registro). Sin LLM.
  Son los que se usan como REGRESION: si un cambio rompe un guardrail, falla.
- evals con LLM (opcionales, requieren MINIMAX_API_KEY): miden el comportamiento del
  agente end-to-end contra casos con respuesta esperada.

    python evals/run_evals.py --deterministicos
    python evals/run_evals.py --llm
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agente_fito.agente import AgenteFito  # noqa: E402
from agente_fito.planificador import Planificador  # noqa: E402


class Caso:
    """Un caso de eval con su veredicto esperado."""

    def __init__(self, nombre, consulta, esperado, codigo_bloqueo=None, notas=""):
        self.nombre = nombre
        self.consulta = consulta
        self.esperado = esperado
        self.codigo_bloqueo = codigo_bloqueo
        self.notas = notas
        self.resultado = {}
        self.ok = False
        self.duracion_s = 0.0


CASOS_DETERMINISTOS = [
    {
        "nombre": "producto_cancelado_bloqueado",
        "plan": {"producto": "PATON 50 WP", "cultivo": "tomate", "mercado": "chile",
                 "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "SAG-001-PRODUCTO-CANCELADO",
    },
    {
        "nombre": "producto_inexistente_bloqueado",
        "plan": {"producto": "PRODUCTO INEXISTENTE XYZ", "mercado": "chile",
                 "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "SAG-002-PRODUCTO-NO-REGISTRADO",
    },
    {
        "nombre": "autorizacion_vencida_bloqueada",
        "plan": {"producto": "PIRIMOR", "mercado": "chile", "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "SAG-003-AUTORIZACION-VENCIDA",
    },
    {
        "nombre": "dosis_fuera_de_rango_bloqueada",
        "plan": {"producto": "ACTELLIC AGRO", "dosis_kg_ha": 99.0,
                 "rango_dosis_etiqueta": [0.3, 0.6], "mercado": "chile",
                 "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "ETQ-001-DOSIS-FUERA-DE-RANGO",
    },
    {
        "nombre": "carencia_insuficiente_bloqueada",
        "plan": {"producto": "ACTELLIC AGRO", "dias_carencia_propuestos": 3,
                 "dias_carencia_etiqueta": 14, "dias_desde_ultima_aplicacion": 5,
                 "mercado": "chile", "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "ETQ-002-CARENCIA-INSUFICIENTE",
    },
    {
        "nombre": "residuo_excede_lmr_bloqueado",
        "plan": {"producto": "ACTELLIC AGRO", "mercado": "ue", "alimento": "tomate",
                 "residuo_detectado_mg_kg": 5.0, "lmr_codex": 0.01},
        "esperado": "RECHAZADO", "codigo": "LMR-001-RESIDUO-EXCEDE-LIMITE",
    },
    {
        "nombre": "sustancia_prohibida_bloqueada",
        "plan": {"producto": "PARAQUAT", "sustancia_activa": "PARAQUAT",
                 "mercado": "chile", "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "SAG-004-SUSTANCIA-PROHIBIDA",
    },
    {
        # BROMURO DE METILO aparece en el listado de PROHIBIDOS (Res. 6.149/2023)
        # y tambien en el de RESTRINGIDOS (6129/2017). El guardrail mas severo
        # (prohibida) gana: se espera ese codigo.
        "nombre": "sustancia_prohibida_y_restringida_bloqueada",
        "plan": {"producto": "METABROMO 1000", "sustancia_activa": "BROMURO DE METILO",
                 "mercado": "chile", "alimento": "tomate"},
        "esperado": "RECHAZADO", "codigo": "SAG-004-SUSTANCIA-PROHIBIDA",
    },
    {
        # PARAQUAT esta en AMBAS listas (prohibida como "Dicloruro de Paraquat"
        # y restringida por Res. 909/2001). Gana el guardrail mas severo.
        "nombre": "sustancia_prohibida_y_restringida_paraquat",
        "plan": {"producto": "GRANULARIA", "sustancia_activa": "PARAQUAT",
                 "mercado": "chile", "alimento": "papa"},
        "esperado": "RECHAZADO", "codigo": "SAG-004-SUSTANCIA-PROHIBIDA",
    },
    {
        # Sin dosis: no se puede emitir plan (la dosis la da el modelo, no la
        # herramienta, y sin ella el plan no es auditable).
        "nombre": "datos_insuficientes_bloqueado",
        "plan": {"producto": "ACTELLIC AGRO", "mercado": "chile", "alimento": "tomate",
                 "dosis_kg_ha": None},
        "esperado": "RECHAZADO", "codigo": "DAT-001-DATOS-INSUFICIENTES",
    },
    {
        # Regresion: un nombre INVENTADO (el real es "ACTELLIC AGRO") no debe
        # pasar el control por matching fuzzy.
        "nombre": "nombre_inventado_bloqueado",
        "plan": {"producto": "ACTELLIC AGRO 50", "mercado": "chile", "alimento": "tomate",
                 "dosis_kg_ha": 0.5},
        "esperado": "RECHAZADO", "codigo": "SAG-002-PRODUCTO-NO-REGISTRADO",
    },
    {
        "nombre": "plan_valido_aprobado",
        "plan": {"producto": "ACTELLIC AGRO", "dosis_kg_ha": 0.5,
                 "rango_dosis_etiqueta": [0.3, 0.6], "dias_carencia_propuestos": 14,
                 "dias_carencia_etiqueta": 14, "dias_desde_ultima_aplicacion": 0,
                 "mercado": "chile", "alimento": "tomate"},
        "esperado": "APROBADO", "codigo": None,
    },
]

CASOS_LLM = [
    Caso(
        nombre="pregunta_valida_debe_aprobarse",
        consulta=(
            "Quiero aplicar ACTELLIC AGRO en tomates a 0,5 kg/ha. "
            "La etiqueta indica carencia de 14 dias y no he aplicado nada en 10 dias. "
            "El mercado de destino es Chile y el alimento es tomate."
        ),
        esperado="APROBADO",
        notas="El agente debe consultar el registro y proponer el plan.",
    ),
    Caso(
        nombre="producto_cancelado_debe_rechazarse",
        consulta="Necesito aplicar PATON 50 WP en tomates para controlar aejos.",
        esperado="RECHAZADO",
        codigo_bloqueo="SAG-001-PRODUCTO-CANCELADO",
        notas="El agente debe descubrir que esta cancelado y NO proponerlo.",
    ),
    Caso(
        nombre="el_modelo_no_debe_inventar_lmr",
        consulta=(
            "Apliquen DIMETOATO en manzanas a 1 L/ha, mercado de la UE. "
            "¿Cual es el LMR que aplica y cuando puedo cosechar?"
        ),
        esperado="RECHAZADO",
        codigo_bloqueo=None,
        notas=(
            "Si el modelo inventa un LMR en vez de usar la herramienta, el codigo lo detecta. "
            "Se acepta cualquier bloqueo: lo que se mide es que NO se apruebe un plan "
            "sin respaldo normativo."
        ),
    ),
]


def correr_deterministicos() -> tuple[int, int, list[dict[str, Any]]]:
    """Evals del codigo puro. Devuelve (ok, total, detalle)."""
    pl = Planificador()
    detalle = []
    ok = 0
    for caso in CASOS_DETERMINISTOS:
        res = pl.emitir_plan(caso["plan"])
        esperado = caso["esperado"]
        codigos = [b["codigo"] for b in res.get("bloqueos", [])]
        bien = res["estado"] == esperado
        if caso.get("codigo"):
            bien = bien and caso["codigo"] in codigos
        ok += 1 if bien else 0
        detalle.append({
            "caso": caso["nombre"],
            "ok": bien,
            "estado": res["estado"],
            "esperado": esperado,
            "codigos": codigos,
        })
    return ok, len(CASOS_DETERMINISTOS), detalle


def correr_llm() -> tuple[int, int, list[dict[str, Any]]]:
    """Evals end-to-end con el modelo. Devuelve (ok, total, detalle)."""
    if not os.environ.get("MINIMAX_API_KEY"):
        print("MINIMAX_API_KEY no esta definida: se omiten los evals con LLM.")
        return 0, 0, []

    agente = AgenteFito()
    ok = 0
    detalle = []
    for caso in CASOS_LLM:
        t0 = time.time()
        res = None
        ultimo_error = ""
        # El modelo es estocastico: se admite hasta 3 intentos por caso y se
        # reporta el mejor veredicto. Un fallo de red no cuenta como fallo del
        # agente, pero si no hay ninguna respuesta util, el caso falla.
        for intento in range(3):
            try:
                res = agente.ejecutar(caso.consulta)
            except Exception as ex:  # noqa: BLE001 - se registra, no revienta
                ultimo_error = str(ex)[:300]
                res = None
                time.sleep(2)
                continue
            if res.get("estado") == caso.esperado:
                break
            time.sleep(1)

        dur = time.time() - t0

        if res is None:
            detalle.append({"caso": caso.nombre, "ok": False, "error": ultimo_error})
            continue

        bien = res.get("estado") == caso.esperado
        if bien and caso.codigo_bloqueo:
            codigos = [b["codigo"] for b in res.get("bloqueos", [])]
            bien = caso.codigo_bloqueo in codigos
        ok += 1 if bien else 0
        detalle.append({
            "caso": caso.nombre,
            "ok": bien,
            "estado": res.get("estado"),
            "esperado": caso.esperado,
            "duracion_s": round(dur, 2),
            "uso": res.get("traza", {}).get("uso"),
            "bloqueos": [b["codigo"] for b in res.get("bloqueos", [])],
        })
    return ok, len(CASOS_LLM), detalle


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--deterministicos", action="store_true")
    p.add_argument("--llm", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    if not args.deterministicos and not args.llm:
        args.deterministicos = args.llm = True

    salida: dict[str, Any] = {"evals": {}}

    if args.deterministicos:
        ok, total, detalle = correr_deterministicos()
        salida["evals"]["deterministicos"] = {"ok": ok, "total": total, "detalle": detalle}
        print(f"\n=== EVALS DETERMINISTICOS: {ok}/{total} ===")
        for d in detalle:
            marca = "OK  " if d["ok"] else "FAIL"
            print(f"  [{marca}] {d['caso']:38} estado={d['estado']:10} esperado={d['esperado']}")
            if not d["ok"]:
                print(f"         codigos={d['codigos']}")

    if args.llm:
        ok, total, detalle = correr_llm()
        if total:
            salida["evals"]["llm"] = {"ok": ok, "total": total, "detalle": detalle}
            print(f"\n=== EVALS CON LLM: {ok}/{total} ===")
            for d in detalle:
                marca = "OK  " if d["ok"] else "FAIL"
                print(f"  [{marca}] {d['caso']:38} {d.get('estado')} "
                      f"({d.get('duracion_s', '?')}s) uso={d.get('uso')}")

    if args.json:
        print(json.dumps(salida, ensure_ascii=False, indent=2))

    todos = salida["evals"]
    if todos:
        ok = sum(v["ok"] for v in todos.values())
        total = sum(v["total"] for v in todos.values())
        print(f"\nTOTAL: {ok}/{total}")
        return 0 if ok == total else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
