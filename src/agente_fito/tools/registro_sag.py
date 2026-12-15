"""Consulta al registro de plaguicidas del SAG (datos abiertos).

Este modulo es DETERMINISTA: no usa LLM. El modelo propone un producto o una
sustancia activa; este codigo decide si existe, si esta vigente y que datos
normativos trae. Toda decision que bloquee una recomendacion pasa por aqui.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def _norm(texto: str) -> str:
    """Normaliza para comparar: sin acentos, sin puntuacion, minusculas."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(
        "".join(c if c.isalnum() or c.isspace() else " " for c in t).split()
    ).lower()


@dataclass(frozen=True)
class RegistroSAG:
    """Snapshot del registro oficial del SAG."""

    autorizados: list[dict[str, Any]] = field(default_factory=list)
    cancelados: list[dict[str, Any]] = field(default_factory=list)
    prohibidos: list[dict[str, Any]] = field(default_factory=list)
    restringidos: list[dict[str, Any]] = field(default_factory=list)
    hoy: date = field(default_factory=date.today)

    @classmethod
    def cargar(cls, data_dir: Path | None = None, hoy: date | None = None) -> "RegistroSAG":
        """Carga el snapshot. Acepta el formato {\"_meta\": ..., \"registros\": [...]}."""
        d = data_dir or DATA_DIR
        aut = cls._leer(d / "plaguicidas_autorizados.json")
        can = cls._leer(d / "plaguicidas_cancelados.json")

        prohibidos: list[dict[str, Any]] = []
        restringidos: list[dict[str, Any]] = []
        ruta_pr = d / "plaguicidas_prohibidos_restringidos.json"
        if ruta_pr.exists():
            crudo = json.loads(ruta_pr.read_text(encoding="utf-8"))
            if isinstance(crudo, dict):
                prohibidos = list(crudo.get("prohibidos") or [])
                restringidos = list(crudo.get("restringidos") or [])

        return cls(
            autorizados=aut,
            cancelados=can,
            prohibidos=prohibidos,
            restringidos=restringidos,
            hoy=hoy or date.today(),
        )

    @staticmethod
    def _leer(ruta: Path) -> list[dict[str, Any]]:
        if not ruta.exists():
            return []
        crudo = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(crudo, dict):
            if "registros" in crudo:
                return list(crudo["registros"])
            # formato {prohibidos: [...], restringidos: [...]}: se aplana
            plano: list[dict[str, Any]] = []
            for clave in ("prohibidos", "restringidos"):
                for item in crudo.get(clave) or []:
                    fila = dict(item)
                    fila.setdefault("tipo", clave[:-1].upper())
                    plano.append(fila)
            return plano
        return list(crudo or [])

    # ------------------------------------------------------------------
    # Busquedas
    # ------------------------------------------------------------------
    def buscar_por_nombre(self, nombre: str) -> list[dict[str, Any]]:
        """Coincidencias por nombre comercial (exacto o contenido)."""
        q = _norm(nombre)
        if not q:
            return []
        exactas, parciales = [], []
        for fila in self.autorizados:
            n = _norm(fila.get("NOMBRE COMERCIAL", ""))
            if n == q:
                exactas.append(fila)
            elif q in n or n in q:
                parciales.append(fila)
        return exactas + parciales

    def existe_nombre_exacto(self, nombre: str) -> bool:
        """True si el nombre comercial EXISTE tal cual (comparacion normalizada).

        Distingue "ACTELLIC AGRO" (existe) de "ACTELLIC AGRO 50" (NO existe:
        es un nombre inventado). El fuzzy matching NO sirve para decidir si un
        producto esta registrado: sirve solo para sugerir candidatos.
        """
        q = _norm(nombre)
        if not q:
            return False
        return any(
            _norm(f.get("NOMBRE COMERCIAL", "")) == q for f in self.autorizados
        )

    def candidatos_aproximados(self, nombre: str, limite: int = 5) -> list[dict[str, Any]]:
        """Nombres cercanos, para sugerir al usuario cuando el exacto no existe.

        La busqueda es BIDIRECCIONAL: el nombre buscado puede ser mas largo
        que el del registro ('ACTELLIC AGRO 50' -> 'ACTELLIC AGRO') o mas
        corto. El guard de longitud evita falsos positivos con fragmentos
        cortos: 13 nombres del registro tienen 4 caracteres o menos.
        """
        q = _norm(nombre)
        if not q:
            return []
        if len(q) < 4:
            return []

        candidatos: list[dict[str, Any]] = []
        for fila in self.autorizados:
            n = _norm(fila.get("NOMBRE COMERCIAL", ""))
            if not n:
                continue
            if q in n or n in q:
                # a mayor coincidencia, primero
                if n in q:
                    # el nombre del registro esta contenido en el buscado:
                    # prefijarlo para que el mas cercano salga primero
                    candidatos.insert(0, fila)
                else:
                    candidatos.append(fila)
        return candidatos[:limite]

    def buscar_por_sustancia(self, sustancia: str) -> list[dict[str, Any]]:
        q = _norm(sustancia)
        if not q:
            return []
        return [
            f for f in self.autorizados
            if q in _norm(f.get("SUSTANCIAS ACTIVAS", ""))
        ]

    def buscar_cancelado(self, nombre: str) -> dict[str, Any] | None:
        """Producto cancelado con nombre EXACTO (normalizado)."""
        q = _norm(nombre)
        if not q:
            return None
        for fila in self.cancelados:
            if q == _norm(fila.get("NOMBRE COMERCIAL", "")):
                return fila
        return None

    # ------------------------------------------------------------------
    # Estado normativo de una fila
    # ------------------------------------------------------------------
    def estado(self, fila: dict[str, Any]) -> dict[str, Any]:
        """Clasifica una fila de autorizados: vigente / por vencer / vencida."""
        venc = str(fila.get("VENCIMIENTO AUTORIZACION", "") or "")[:10]
        try:
            v = date.fromisoformat(venc)
        except ValueError:
            v = None

        if v is None:
            estado, dias = "VIGENCIA_DESCONOCIDA", None
        elif v < self.hoy:
            estado, dias = "VENCIDA", (v - self.hoy).days
        elif (v - self.hoy).days <= 90:
            estado, dias = "POR_VENCER", (v - self.hoy).days
        else:
            estado, dias = "VIGENTE", (v - self.hoy).days

        return {
            "no_sag": fila.get("No SAG", ""),
            "nombre_comercial": fila.get("NOMBRE COMERCIAL", ""),
            "sustancias_activas": fila.get("SUSTANCIAS ACTIVAS", ""),
            "aptitud": fila.get("APTITUD", ""),
            "concentracion": fila.get("CONCENTRACION", ""),
            "formulacion": fila.get("FORMULACION (CODIGO)", ""),
            "titular": fila.get("TITULAR AUTORIZACION", ""),
            "primera_autorizacion": fila.get("PRIMERA AUTORIZACION", ""),
            "vence": venc,
            "estado": estado,
            "dias_para_vencer": dias,
        }

    def buscar_prohibida(self, sustancia: str) -> dict[str, Any] | None:
        """Busca una sustancia activa en el listado de PROHIBIDOS en Chile."""
        q = _norm(sustancia)
        if not q:
            return None
        for fila in self.prohibidos:
            nombre = _norm(fila.get("sustancia_activa", ""))
            sinonimos = [_norm(s) for s in fila.get("sinonimos") or []]
            if q == nombre or (len(q) >= 5 and (q in nombre or nombre in q)):
                return fila
            for s in sinonimos:
                if q and (q in s or (len(q) >= 8 and s in q)):
                    return fila
        return None

    def buscar_restringida(self, sustancia: str) -> dict[str, Any] | None:
        """Busca una sustancia activa en el listado de USO RESTRINGIDO."""
        q = _norm(sustancia)
        if not q:
            return None
        for fila in self.restringidos:
            nombre = _norm(fila.get("sustancia_activa", ""))
            if q == nombre or (len(q) >= 5 and (q in nombre or nombre in q)):
                return fila
        return None

    def por_numero_sag(self, numero: str) -> dict[str, Any] | None:
        for fila in self.autorizados:
            if str(fila.get("No SAG", "")).strip() == str(numero).strip():
                return self.estado(fila)
        return None


@lru_cache(maxsize=1)
def registro() -> RegistroSAG:
    """Registro cacheado en el proceso."""
    return RegistroSAG.cargar()
