"""LMR (Limites Maximos de Residuos) y sequencia normativa chilena.

Fuente: Norma Tecnica N 209/2020 del MINSAL (Res. 892 Exenta, 22-10-2020),
modificada por el Decreto N 47 Exento de 2024 (vigente desde mayo 2025).

Articulo 6 (secuencia priorizada de criterios) es la parte que el agente
implementa: Codex -> Union Europea -> Estados Unidos -> limite por defecto
0,01 mg/kg. Este modulo es deterministico: solo aplica la secuencia, no
interpreta ni inventa valores.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

LIMITE_POR_DEFECTO_MG_KG = 0.01

# Secuencia priorizada del art. 6 de la NT 209.
SECUENCIA_NORMATIVA = ("codex", "union_europea", "estados_unidos")

# Plaguicidas sin residuo admisible: LMR = limite de deteccion del metodo
# analitico o, en su defecto, el limite por defecto.
RODENTICIDAS_LAGORMIFICIDAS = frozenset({
    "brodifacum", "bromadiolona", "flocoumafen",
})


@dataclass(frozen=True)
class LMR:
    """Limite maximo de residuos para una combinacion plaguicida/alimento."""

    plaguicida: str
    alimento: str
    valor_mg_kg: float
    fuente: str
    tipo: str = "LMR"  # LMR | LMRE | LD | POR_DEFECTO

    def a_dict(self) -> dict[str, Any]:
        return {
            "plaguicida": self.plaguicida,
            "alimento": self.alimento,
            "valor_mg_kg": self.valor_mg_kg,
            "fuente": self.fuente,
            "tipo": self.tipo,
        }


def resolver_lmr(
    *,
    plaguicida: str,
    alimento: str,
    lmr_explicito: float | None = None,
    fuente_explicita: str = "NT 209/2020 (MINSAL)",
    codex: float | None = None,
    union_europea: float | None = None,
    estados_unidos: float | None = None,
) -> LMR:
    """Aplica la secuencia del art. 6 y devuelve el LMR vigente.

    Prioridad: valor explicito (ya en la NT 209) > Codex > UE > USA > 0,01.
    Los rodenticidas y lagorrmificidas quedan en limite de deteccion.
    """
    p = str(plaguicida or "").strip()
    a = str(alimento or "").strip()

    if p.lower() in RODENTICIDAS_LAGORMIFICIDAS:
        return LMR(p, a, LIMITE_POR_DEFECTO_MG_KG, f"{fuente_explicita} - art. 5 (LD)", "LD")

    if lmr_explicito is not None:
        return LMR(p, a, float(lmr_explicito), f"{fuente_explicita} (valor explicito)", "LMR")

    for valor, nombre in (
        (codex, "Codex Alimentarius"),
        (union_europea, "Reglamento (CE) 396/2005 (UE)"),
        (estados_unidos, "EPA/EEUU"),
    ):
        if valor is not None:
            return LMR(p, a, float(valor), f"{nombre} - art. 6 NT 209", "LMR")

    return LMR(p, a, LIMITE_POR_DEFECTO_MG_KG, "Limite por defecto - art. 6 NT 209", "POR_DEFECTO")


def cumple_residuo(*, lmr: LMR, residuo_detectado_mg_kg: float) -> dict[str, Any]:
    """Compara un residuo medido contra el LMR aplicable."""
    residuo = float(residuo_detectado_mg_kg)
    limite = float(lmr.valor_mg_kg)
    pct = (residuo / limite * 100.0) if limite > 0 else float("inf")
    return {
        "limite_mg_kg": limite,
        "residuo_mg_kg": residuo,
        "porcentaje_del_limite": round(pct, 2),
        "cumple": residuo <= limite,
        # "marginal" = dentro del limite pero cerca de el (>80% del LMR).
        # Un residuo que EXCEDE el limite no es marginal: es exceso.
        "marginal": limite > 0 and limite * 0.8 < residuo <= limite,
        "fuente": lmr.fuente,
    }


def es_combinacion_sin_autorizacion(lmr: LMR) -> bool:
    """Art. 4 NT 209: sin autorizacion SAG, el LMR es LD o el limite por defecto."""
    return lmr.tipo in {"LD", "POR_DEFECTO"}
