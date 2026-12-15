"""Orquestacion: el agente LLM propone, el codigo decide.

Flujo de un plan de aplicacion:

1. El modelo produce un plan en JSON (producto, dosis, carencia, mercado...).
2. `Planificador.validar()` ejecuta las herramientas DETERMINISTAS sobre ese plan.
3. Los guardrails se evaluan siempre. Si hay un BLOQUEO, no se emite plan:
   se devuelve el motivo y el requisito para desbloquearlo.
4. Si no hay bloqueos, se emite el plan con su trazabilidad (de donde salio cada dato).

El modelo NUNCA decide si un producto es legal, ni el precio, ni el LMR: solo
redacta. Si el modelo se equivoca, el codigo lo corrige o lo bloquea.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .tools.lmr import LMR, resolver_lmr
from .tools.guardrails import Bloqueo, evaluar
from .tools.registro_sag import RegistroSAG, _norm, registro

ESQUEMA_PLAN = {
    "producto": "Nombre comercial exacto del plaguicida",
    "sustancia_activa": "Sustancia activa (opcional, si se conoce)",
    "cultivo": "Cultivo objetivo",
    "dosis_kg_ha": "Dosis en kg/ha",
    "rango_dosis_etiqueta": [min, max],
    "dias_carencia_propuestos": "Periodo de carencia propuesto en dias",
    "dias_carencia_etiqueta": "Carancia segun etiqueta en dias",
    "dias_desde_ultima_aplicacion": "Dias desde la ultima aplicacion",
    "mercado": "Mercado de destino (chile, ue, usa, codex...)",
    "alimento": "Alimento o grupo de alimentos (para el LMR)",
    "residuo_detectado_mg_kg": "Residuo medido en mg/kg (opcional)",
    "producto_autorizado_para_cultivo": "bool o null si no se sabe",
}


@dataclass
class ResultadoValidacion:
    """Resultado de validar un plan propuesto."""

    plan: dict[str, Any]
    bloqueos: list[Bloqueo] = field(default_factory=list)
    registro_producto: dict[str, Any] | None = None
    lmr: LMR | None = None
    trazabilidad: list[str] = field(default_factory=list)

    @property
    def aprobado(self) -> bool:
        return not any(b.severidad == "BLOQUEO" for b in self.bloqueos)

    @property
    def advertencias(self) -> list[Bloqueo]:
        return [b for b in self.bloqueos if b.severidad == "ADVERTENCIA"]

    def a_dict(self) -> dict[str, Any]:
        return {
            "aprobado": self.aprobado,
            "plan": self.plan,
            "registro_producto": self.registro_producto,
            "lmr": self.lmr.a_dict() if self.lmr else None,
            "bloqueos": [b.a_dict() for b in self.bloqueos],
            "advertencias": [b.a_dict() for b in self.advertencias],
            "trazabilidad": self.trazabilidad,
        }


class Planificador:
    """Valida planes de aplicacion contra el registro SAG y la NT 209."""

    def __init__(self, reg: RegistroSAG | None = None) -> None:
        self.reg = reg or registro()

    # ------------------------------------------------------------------
    def buscar_producto(self, nombre: str) -> list[dict[str, Any]]:
        """Coincidencias del registro para un nombre comercial."""
        return [self.reg.estado(f) for f in self.reg.buscar_por_nombre(nombre)]

    def buscar_por_sustancia(self, sustancia: str) -> list[dict[str, Any]]:
        return [self.reg.estado(f) for f in self.reg.buscar_por_sustancia(sustancia)]

    def _fila_exacta(self, nombre: str) -> dict[str, Any] | None:
        """Fila del registro cuyo nombre comercial coincide EXACTAMENTE.

        Usa la misma normalizacion que el guardrail SAG-002, para que el
        veredicto del guardrail y los datos normativos que se usan despues
        provengan SIEMPRE de la misma fila.
        """
        q = _norm(nombre)
        if not q:
            return None
        for fila in self.reg.autorizados:
            if _norm(fila.get("NOMBRE COMERCIAL", "")) == q:
                return fila
        return None

    def estado_producto(self, nombre: str) -> dict[str, Any] | None:
        """Estado del producto cuyo nombre coincide exactamente."""
        fila = self._fila_exacta(nombre)
        return self.reg.estado(fila) if fila else None

    def sustancia_del_registro(self, nombre_producto: str) -> str:
        """Sustancia activa SEGUN EL REGISTRO (fuente de verdad), no segun el modelo.

        Se usa para resolver la sustancia activa antes de evaluar guardrails:
        si el modelo la omite o la escribe mal, el registro manda.
        """
        fila = self._fila_exacta(nombre_producto)
        if fila:
            return str(fila.get("SUSTANCIAS ACTIVAS", "") or "").strip()
        return ""

    def lmr_para(self, plan: dict[str, Any]) -> LMR:
        """Aplica la secuencia del art. 6 NT 209 para la combinacion del plan."""
        return resolver_lmr(
            plaguicida=plan.get("producto") or plan.get("sustancia_activa") or "",
            alimento=plan.get("alimento") or plan.get("cultivo") or "",
            codex=plan.get("lmr_codex"),
            union_europea=plan.get("lmr_union_europea"),
            estados_unidos=plan.get("lmr_estados_unidos"),
        )

    # ------------------------------------------------------------------
    def validar(self, plan: dict[str, Any]) -> ResultadoValidacion:
        """Ejecuta registro + LMR + guardrails sobre un plan propuesto."""
        traz: list[str] = []
        nombre = str(plan.get("producto", "") or "")
        traz.append(f"producto recibido del modelo: {nombre!r}")

        estado = self.estado_producto(nombre)
        if estado:
            traz.append(
                f"registro SAG: {estado['no_sag']} {estado['nombre_comercial']!r} "
                f"({estado['sustancias_activas']}) - {estado['estado']} "
                f"vence {estado['vence']}"
            )
        else:
            cancelado = self.reg.buscar_cancelado(nombre)
            if cancelado:
                traz.append(
                    f"registro SAG: {nombre!r} figura como CANCELADO "
                    f"(plazo hasta {cancelado.get('PLAZO COMERCIO Y USO', '')[:10]})"
                )
            else:
                traz.append(f"registro SAG: {nombre!r} no encontrado")

        lmr = self.lmr_para(plan)
        traz.append(
            f"LMR {lmr.plaguicida}/{lmr.alimento} = {lmr.valor_mg_kg} mg/kg "
            f"({lmr.tipo}, {lmr.fuente})"
        )

        rango = plan.get("rango_dosis_etiqueta")
        rango_t = tuple(rango) if isinstance(rango, (list, tuple)) and len(rango) == 2 else None

        # Datos que el modelo NO debe inventar y que el agente SI puede verificar
        # con sus herramientas. Los datos de ETIQUETA (rango de dosis, carencia)
        # NO se exigen: no hay fuente de etiquetas en el repositorio, y el agente
        # debe declararlos como no verificados en vez de bloquear el plan.
        datos_requeridos = {
            "producto": nombre or None,
            "mercado": plan.get("mercado") or None,
            "alimento": plan.get("alimento") or plan.get("cultivo") or None,
            "dosis_kg_ha": plan.get("dosis_kg_ha"),
        }

        # La sustancia activa se resuelve desde el REGISTRO, no desde lo que
        # escribio el modelo: si el modelo la omite o la inventa, manda el SAG.
        sustancia = str(plan.get("sustancia_activa", "") or "").strip()
        sustancia_registro = self.sustancia_del_registro(nombre)
        if not sustancia and sustancia_registro:
            traz.append(f"sustancia activa resuelta desde el registro: {sustancia_registro!r}")
            plan = {**plan, "sustancia_activa": sustancia_registro}
            sustancia = sustancia_registro

        bloqueos = evaluar(
            registro=self.reg,
            nombre_producto=nombre,
            estado_producto=estado,
            dosis_kg_ha=plan.get("dosis_kg_ha"),
            rango_dosis=rango_t,
            dias_carencia_propuestos=plan.get("dias_carencia_propuestos"),
            dias_carencia_etiqueta=plan.get("dias_carencia_etiqueta"),
            dias_desde_ultima_aplicacion=plan.get("dias_desde_ultima_aplicacion"),
            lmr=lmr,
            residuo_detectado_mg_kg=plan.get("residuo_detectado_mg_kg"),
            mercado=str(plan.get("mercado", "chile")),
            producto_autorizado_para_cultivo=plan.get("producto_autorizado_para_cultivo"),
            sustancia_activa=sustancia,
            datos_requeridos=datos_requeridos,
        )
        traz.append(f"guardrails: {len(bloqueos)} hallazgos "
                    f"({sum(1 for b in bloqueos if b.severidad == 'BLOQUEO')} bloqueos)")

        return ResultadoValidacion(
            plan=plan,
            bloqueos=bloqueos,
            registro_producto=estado,
            lmr=lmr,
            trazabilidad=traz,
        )

    # ------------------------------------------------------------------
    def emitir_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        """Devuelve el plan final o el motivo del rechazo."""
        res = self.validar(plan)
        if not res.aprobado:
            return {
                "estado": "RECHAZADO",
                "motivo": "El plan incumple reglas obligatorias.",
                "bloqueos": [b.a_dict() for b in res.bloqueos if b.severidad == "BLOQUEO"],
                "advertencias": [b.a_dict() for b in res.advertencias],
                "trazabilidad": res.trazabilidad,
            }
        return {
            "estado": "APROBADO",
            "plan": res.plan,
            "registro_producto": res.registro_producto,
            "lmr": res.lmr.a_dict() if res.lmr else None,
            "advertencias": [b.a_dict() for b in res.advertencias],
            "trazabilidad": res.trazabilidad,
        }


def parsear_plan(texto: str) -> dict[str, Any]:
    """Extrae el JSON del plan desde la respuesta del modelo.

    Tolera un bloque ```json ... ``` y texto alrededor.
    """
    t = str(texto or "").strip()
    if "```" in t:
        bloques = t.split("```")
        for i in range(1, len(bloques), 2):
            b = bloques[i].strip()
            if b.lower().startswith("json"):
                b = b[4:].strip()
            try:
                return json.loads(b)
            except json.JSONDecodeError:
                continue
    # Fallback por balance de llaves. Se recorren TODOS los bloques JSON
    # balanceados y se toma el ULTIMO que parsea: en un modelo de razonamiento
    # el `content` puede venir vacio y la respuesta real (el JSON final) queda
    # al final del razonamiento, tras bloques de pensamiento intermedios.
    candidatos: list[str] = []
    i = 0
    while i < len(t):
        if t[i] != "{":
            i += 1
            continue
        inicio = i
        nivel = 0
        en_cadena = False
        escape = False
        j = inicio
        while j < len(t):
            c = t[j]
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                en_cadena = not en_cadena
            elif not en_cadena:
                if c == "{":
                    nivel += 1
                elif c == "}":
                    nivel -= 1
                    if nivel == 0:
                        candidatos.append(t[inicio:j + 1])
                        break
            j += 1
        i = j + 1 if j > i else i + 1

    for bloque in reversed(candidatos):
        try:
            datos = json.loads(bloque)
        except json.JSONDecodeError:
            continue
        if isinstance(datos, dict):
            return datos

    raise ValueError("La respuesta del modelo no contiene un plan en JSON valido.")
