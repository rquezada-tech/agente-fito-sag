"""Agente Fito SAG: planificacion fitoquimica validada contra fuentes oficiales.

PROYECTO DE DEMOSTRACION CON FINES EDUCATIVOS. No esta en produccion y no debe
usarse para tomar decisiones agronómicas reales.

Un agente LLM (MiniMax) que redacta planes de aplicacion de plaguicidas para
cultivos en Chile y los valida contra:

- el registro de plaguicidas autorizados del SAG (datos abiertos), y
- la Norma Tecnica N 209/2020 del MINSAL (LMR), modificada por el Decreto N 47
  Exento de 2024.

Principio de diseno: el modelo PROPONE, el codigo DECIDE. Ninguna regla
normativa depende de que el modelo "se acuerde".
"""

__version__ = "0.1.0"

from .agente import AgenteFito
from .cliente_minimax import MODELOS, ErrorMinimax, chat
from .planificador import Planificador, ResultadoValidacion, parsear_plan

__all__ = [
    "AgenteFito",
    "Planificador",
    "ResultadoValidacion",
    "parsear_plan",
    "chat",
    "MODELOS",
    "ErrorMinimax",
]
