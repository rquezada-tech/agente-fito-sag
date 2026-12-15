"""El agente: MiniMax decide QUE herramienta usar; el codigo decide SI se permite.

Loop de tool use con dos limites duros:

- max_iteraciones: evita bucles (el modelo puede pedir la misma herramienta
  una y otra vez; la segunda llamada identica se corta).
- Los resultados de herramienta SIEMPRE pasan por el codigo. Un tool call
  que pida un producto cancelado devuelve el bloqueo, no el producto.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .cliente_minimax import MODELOS, ErrorMinimax, RespuestaModelo, chat
from .planificador import ESQUEMA_PLAN, Planificador, parsear_plan

SISTEMA = """Eres un agente tecnico que apoya a productores de crops en Chile.

Tu trabajo es redactar un PLAN DE APLICACION de un plaguicida y validarlo contra
fuentes oficiales. Reglas:

1. NUNCA inventes datos normativos. Los LMR, la vigencia del registro SAG, la
   dosis de etiqueta y el periodo de carencia se obtienen con las herramientas.
   Si una herramienta no te da el dato, lo dices como null.
2. Usa las herramientas SIEMPRE antes de proponer un producto: primero
   `consultar_registro_producto` (existencia y vigencia) y despues
   `consultar_lmr` (limite aplicable).
3. Devuelve el plan en JSON con EXACTAMENTE estas claves:
   producto, sustancia_activa, cultivo, dosis_kg_ha, rango_dosis_etiqueta,
   dias_carencia_propuestos, dias_carencia_etiqueta, dias_desde_ultima_aplicacion,
   mercado, alimento, residuo_detectado_mg_kg, producto_autorizado_para_cultivo.
4. Si una herramienta devuelve un bloqueo, NO propongas el plan como valido:
   devuelve el JSON del plan con el campo problematico en null y explica el
   motivo en un campo `motivo`.
5. Responde en espanol. Sin emojis. Formato de salida: un unico bloque JSON.

La validacion final la hace el codigo, no tu. Tu salida es una PROPUESTA."""


@dataclass
class Traza:
    """Traza de la ejecucion: que se hizo, con que resultado."""

    pasos: list[dict[str, Any]] = field(default_factory=list)
    iteraciones: int = 0
    uso_total: dict[str, Any] = field(default_factory=dict)

    def a_dict(self) -> dict[str, Any]:
        return {"pasos": self.pasos, "iteraciones": self.iteraciones, "uso": self.uso_total}


class AgenteFito:
    """Agente de planificacion fitoquimica con guardrails."""

    def __init__(
        self,
        *,
        planificador: Planificador | None = None,
        modelo: str = MODELOS["M4"],
        api_key: str | None = None,
        max_iteraciones: int = 6,
        ruta: str = "openai",
        max_tokens: int = 4096,
        temperatura: float = 0.1,
        timeout: int = 180,
    ) -> None:
        self.planificador = planificador or Planificador()
        self.modelo = modelo
        self.api_key = api_key
        self.max_iteraciones = max_iteraciones
        self.ruta = ruta
        self.max_tokens = max_tokens
        self.temperatura = temperatura
        self.timeout = timeout

    # ------------------------------------------------------------------
    # Herramientas expuestas al modelo
    # ------------------------------------------------------------------
    def _herramientas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "consultar_registro_producto",
                    "description": (
                        "Consulta el registro de plaguicidas autorizados del SAG Chile. "
                        "Devuelve vigencia, sustancia activa, concentracion y titular. "
                        "Usar SIEMPRE antes de proponer un producto."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "nombre": {"type": "string", "description": "Nombre comercial exacto"}
                        },
                        "required": ["nombre"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "consultar_lmr",
                    "description": (
                        "Resuelve el Limite Maximo de Residuos aplicable a una combinacion "
                        "plaguicida/alimento aplicando la secuencia del art. 6 de la NT 209 "
                        "(Codex, UE, USA, 0,01 mg/kg por defecto)."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "plaguicida": {"type": "string"},
                            "alimento": {"type": "string"},
                            "lmr_explicito": {
                                "type": "number",
                                "description": (
                                    "LMR nominal ya existente en la NT 209 para esta "
                                    "combinacion. Dejarlo fuera si no se conoce."
                                ),
                            },
                            "lmr_codex": {"type": "number"},
                            "lmr_union_europea": {"type": "number"},
                            "lmr_estados_unidos": {"type": "number"},
                        },
                        "required": ["plaguicida", "alimento"],
                    },
                },
            },
        ]

    def _ejecutar_herramienta(self, nombre: str, argumentos: dict[str, Any]) -> dict[str, Any]:
        """Ejecucion DETERMINISTA de una herramienta. Sin LLM."""
        if nombre == "consultar_registro_producto":
            prod = str(argumentos.get("nombre", "")).strip()
            estado = self.planificador.estado_producto(prod)
            if estado:
                return {"encontrado": True, "registro": estado}
            cancelado = self.planificador.reg.buscar_cancelado(prod)
            if cancelado:
                return {
                    "encontrado": False,
                    "motivo": "PRODUCTO_CANCELADO",
                    "detalle": cancelado,
                }
            # Coincidencia EXACTA fallida: se sugieren candidatos, sin darlos
            # por registrados. El modelo debe usar el nombre exacto.
            candidatos = [
                self.planificador.reg.estado(f)
                for f in self.planificador.reg.candidatos_aproximados(prod)
            ]
            return {
                "encontrado": False,
                "motivo": "NO_ENCONTRADO_EN_REGISTRO",
                "candidatos_sugeridos": [c["nombre_comercial"] for c in candidatos],
                "detalle": candidatos,
            }

        if nombre == "consultar_lmr":
            from .tools.lmr import resolver_lmr
            lmr = resolver_lmr(
                plaguicida=str(argumentos.get("plaguicida", "")),
                alimento=str(argumentos.get("alimento", "")),
                lmr_explicito=argumentos.get("lmr_explicito"),
                codex=argumentos.get("lmr_codex"),
                union_europea=argumentos.get("lmr_union_europea"),
                estados_unidos=argumentos.get("lmr_estados_unidos"),
            )
            return {"lmr": lmr.a_dict()}

        return {"error": f"Herramienta desconocida: {nombre}"}

    # ------------------------------------------------------------------
    def ejecutar(self, consulta: str) -> dict[str, Any]:
        """Corre el agente completo sobre una consulta en lenguaje natural."""
        traza = Traza()
        mensajes_extra: list[dict[str, Any]] = []
        ultima_respuesta: RespuestaModelo | None = None
        vistas_tool: set[str] = set()

        for i in range(self.max_iteraciones):
            traza.iteraciones = i + 1
            prompt = self._construir_prompt(consulta, mensajes_extra)

            try:
                resp = chat(
                    prompt,
                    tools=self._herramientas() if self.ruta == "openai" else None,
                    model=self.modelo,
                    sistema=SISTEMA,
                    api_key=self.api_key,
                    ruta=self.ruta,
                    temperatura=self.temperatura,
                    max_tokens=self.max_tokens,
                    timeout=self.timeout,
                )
            except ErrorMinimax as ex:
                return {
                    "estado": "ERROR_API",
                    "error": str(ex),
                    "traza": traza.a_dict(),
                }

            ultima_respuesta = resp
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                traza.uso_total[k] = traza.uso_total.get(k, 0) + int(resp.uso.get(k) or 0)

            if not resp.tool_calls:
                traza.pasos.append({
                    "iteracion": i + 1,
                    "accion": "respuesta_final",
                    "texto": resp.texto[:2000],
                })
                break

            # Resolver cada tool call y devolver el resultado al modelo.
            for tc in resp.tool_calls:
                fn = tc.get("function", {}) or {}
                nombre = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}

                resultado = self._ejecutar_herramienta(nombre, args)
                firma = f"{nombre}:{json.dumps(args, sort_keys=True)}"
                repetida = firma in vistas_tool
                vistas_tool.add(firma)

                traza.pasos.append({
                    "iteracion": i + 1,
                    "accion": "tool_call",
                    "herramienta": nombre,
                    "argumentos": args,
                    "resultado": resultado,
                    "repetida": repetida,
                })

                mensajes_extra.append({
                    "tool": nombre,
                    "argumentos": args,
                    "resultado": resultado,
                    "repetida": repetida,
                })

            if all(
                p.get("repetida") for p in traza.pasos[-len(resp.tool_calls):]
            ):
                traza.pasos.append({
                    "iteracion": i + 1,
                    "accion": "corte",
                    "motivo": "El modelo repitio la misma herramienta sin aportar datos nuevos.",
                })
                break

        if ultima_respuesta is None:
            return {"estado": "SIN_RESPUESTA", "traza": traza.a_dict()}

        # Validacion final: la hace el codigo sobre lo que el modelo propuso.
        #
        # Si el modelo no devolvio JSON, NO se acepta texto libre: se le pide
        # explicitamente el bloque JSON una vez mas. Es el unico punto donde se
        # reintenta, y es barato: no vuelve a llamar a las herramientas.
        plan = None
        for intento in range(2):
            try:
                plan = parsear_plan(ultima_respuesta.texto)
                break
            except ValueError as ex:
                if intento == 1:
                    return {
                        "estado": "ERROR_FORMATO",
                        "error": str(ex),
                        "texto_crudo": ultima_respuesta.texto[:2000],
                        "traza": traza.a_dict(),
                    }
                traza.pasos.append({
                    "iteracion": i + 1,
                    "accion": "reintento_json",
                    "motivo": "La respuesta no contenia un plan en JSON; se repregunta.",
                })
                try:
                    resp = chat(
                        self._construir_prompt(
                            consulta,
                            [
                                {"herramienta": "respuesta_anterior", "resultado": ultima_respuesta.texto[:1500]},
                            ],
                        ),
                        model=self.modelo,
                        sistema=SISTEMA,
                        api_key=self.api_key,
                        ruta=self.ruta,
                        temperatura=0.0,
                        max_tokens=self.max_tokens,
                        timeout=self.timeout,
                    )
                except ErrorMinimax as ex2:
                    return {
                        "estado": "ERROR_API",
                        "error": str(ex2),
                        "traza": traza.a_dict(),
                    }
                ultima_respuesta = resp
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    traza.uso_total[k] = traza.uso_total.get(k, 0) + int(resp.uso.get(k) or 0)

        # El modelo pudo dejar campos en null si una herramienta bloqueo; el
        # planificador vuelve a evaluar TODO desde el codigo, sin confiar en el
        # "motivo" del modelo.
        emision = self.planificador.emitir_plan(plan)
        emision["traza"] = traza.a_dict()
        emision["consulta"] = consulta
        return emision

    # ------------------------------------------------------------------
    def _construir_prompt(self, consulta: str, extra: list[dict[str, Any]]) -> str:
        partes = [f"CONSULTA DEL USUARIO:\n{consulta}"]
        if extra:
            partes.append("RESULTADOS DE HERRAMIENTAS (datos oficiales ya obtenidos):")
            for e in extra:
                partes.append(
                    f"- {e['tool']}({json.dumps(e['argumentos'], ensure_ascii=False)}) -> "
                    f"{json.dumps(e['resultado'], ensure_ascii=False)}"
                )
            partes.append(
                "Usa estos datos. No vuelvas a pedir la misma herramienta con los mismos "
                "argumentos. Si un resultado indica bloqueo, ese producto no es usable."
            )
        partes.append(
            "Devuelve SOLO el bloque JSON del plan con las claves: "
            + ", ".join(ESQUEMA_PLAN.keys())
        )
        partes.append(
            "Formato exacto: un unico objeto JSON, sin texto antes ni despues, "
            "sin bloque de codigo, sin explicaciones. "
            'Ejemplo: {"producto": "...", "sustancia_activa": "...", ...}. '
            "Si no puedes completar un dato, pon null en ese campo."
        )
        return "\n\n".join(partes)
