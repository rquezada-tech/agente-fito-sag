"""CLI del agente.

    python -m agente_fito.cli consultar "necesito aplicar X en tomates para Y"
    python -m agente_fito.cli buscar "ACTELLIC"
    python -m agente_fito.cli registro
    python -m agente_fito.cli lmr "PIRIMIFOS-METILO" "tomate" --mercado ue
"""

from __future__ import annotations

import argparse
import json
import sys

from .agente import AgenteFito
from .cliente_minimax import MODELOS
from .planificador import Planificador
from .tools.lmr import resolver_lmr


def _salida(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agente_fito", description="Agente fitoquimico SAG/MINSAL")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("consultar", help="Ejecuta el agente sobre una consulta en lenguaje natural")
    c.add_argument("consulta")
    c.add_argument("--modelo", default=MODELOS["M4"], choices=sorted(MODELOS.values()))
    c.add_argument("--ruta", default="openai", choices=["openai", "anthropic"])
    c.add_argument("--max-iteraciones", type=int, default=6,
                   help="Tope de iteraciones del loop de tool use")
    c.add_argument("--max-tokens", type=int, default=4096,
                   help="Tope de tokens por respuesta del modelo")
    c.add_argument("--temperatura", type=float, default=0.1,
                   help="Temperatura de muestreo (baja = mas determinista)")
    c.add_argument("--timeout", type=int, default=180,
                   help="Timeout de la llamada a la API, en segundos")

    b = sub.add_parser("buscar", help="Busca un producto en el registro SAG")
    b.add_argument("nombre")

    b2 = sub.add_parser("buscar-sustancia", help="Busca por sustancia activa")
    b2.add_argument("sustancia")

    r = sub.add_parser("registro", help="Resumen del registro cargado")
    r.add_argument("--json", action="store_true")

    l = sub.add_parser("lmr", help="Resuelve el LMR de una combinacion")
    l.add_argument("plaguicida")
    l.add_argument("alimento")
    l.add_argument("--mercado", default="chile",
                   help="codex | ue | usa (activa la secuencia priorizada)")
    l.add_argument("--valor", type=float, default=None,
                   help="LMR explicito ya existente en la NT 209")

    args = p.parse_args(argv)

    if args.cmd == "consultar":
        agente = AgenteFito(
            modelo=args.modelo,
            ruta=args.ruta,
            max_iteraciones=args.max_iteraciones,
            max_tokens=args.max_tokens,
            temperatura=args.temperatura,
            timeout=args.timeout,
        )
        resultado = agente.ejecutar(args.consulta)
        _salida(resultado)
        return 0 if resultado.get("estado") == "APROBADO" else 1

    if args.cmd in {"buscar", "buscar-sustancia"}:
        pl = Planificador()
        if args.cmd == "buscar":
            res = pl.buscar_producto(args.nombre)
        else:
            res = pl.buscar_por_sustancia(args.sustancia)
        _salida({"resultados": res, "total": len(res)})
        return 0

    if args.cmd == "registro":
        pl = Planificador()
        reg = pl.reg
        resumen = {
            "autorizados": len(reg.autorizados),
            "cancelados": len(reg.cancelados),
            "sustancias_prohibidas": len(reg.prohibidos),
            "sustancias_restringidas": len(reg.restringidos),
            "fecha_consulta": reg.hoy.isoformat(),
            "fuente": "SAG - datos abiertos (datos.gob.cl), Listado de Plaguicidas",
            "aviso": "Proyecto de demostracion educativa. No esta en produccion.",
        }
        if args.json:
            _salida(resumen)
        else:
            print(json.dumps(resumen, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "lmr":
        kwargs = {"plaguicida": args.plaguicida, "alimento": args.alimento}
        if args.mercado == "codex":
            kwargs["codex"] = args.valor
        elif args.mercado == "ue":
            kwargs["union_europea"] = args.valor
        elif args.mercado == "usa":
            kwargs["estados_unidos"] = args.valor
        else:
            kwargs["lmr_explicito"] = args.valor
        _salida(resolver_lmr(**kwargs).a_dict())
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
