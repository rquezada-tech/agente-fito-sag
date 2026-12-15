"""Cliente MiniMax con tool use (function calling).

Dos rutas soportadas, ambas probadas contra la API real:

- `api.minimax.io/v1/chat/completions`  -> ruta OpenAI-compatible
- `api.minimax.io/anthropic/v1/messages` -> ruta Anthropic-compatible

La ruta OpenAI-compatible es la que se usa por defecto porque expone
`tools` (function calling) de forma nativa y es la que exige el puesto.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

OPENAI_BASE = "https://api.minimax.io/v1"
ANTHROPIC_BASE = "https://api.minimax.io/anthropic"

MODELOS = {
    "M4": "MiniMax-M4",
    "M3": "MiniMax-M3",
    "FLASH": "MiniMax-M3.1-Flash",
}


class ErrorMinimax(Exception):
    """Error de la API de MiniMax con detalle del servidor."""


@dataclass
class RespuestaModelo:
    """Respuesta normalizada entre las dos rutas."""

    texto: str
    tool_calls: list[dict[str, Any]]
    uso: dict[str, Any]
    crudo: dict[str, Any]


def _api_key(explicita: str | None = None) -> str:
    key = explicita or os.environ.get("MINIMAX_API_KEY", "")
    if not key:
        raise ErrorMinimax(
            "Falta MINIMAX_API_KEY. Exportarla en el entorno o pasarla como argumento."
        )
    return key.strip()


def _reintentar(fn, intentos: int = 3, espera_base: float = 1.5):
    """Reintenta con backoff exponencial ante 429/5xx."""
    ultimo: Exception | None = None
    for i in range(intentos):
        try:
            return fn()
        except urllib.error.HTTPError as ex:
            ultimo = ex
            if ex.code not in (429, 500, 502, 503, 504) or i == intentos - 1:
                detalle = ""
                try:
                    detalle = ex.read().decode()[:400]
                except Exception:
                    pass
                raise ErrorMinimax(
                    f"MiniMax HTTP {ex.code}: {detalle or ex.reason}"
                ) from ex
        except (urllib.error.URLError, TimeoutError) as ex:
            ultimo = ex
            if i == intentos - 1:
                raise ErrorMinimax(f"MiniMax: error de red ({ex})") from ex
        time.sleep(espera_base * (2 ** i))
    raise ErrorMinimax(f"MiniMax: fallo tras {intentos} intentos: {ultimo}")


def chat(
    prompt: str,
    *,
    tools: list[dict[str, Any]] | None = None,
    model: str = MODELOS["M4"],
    sistema: str | None = None,
    api_key: str | None = None,
    ruta: str = "openai",
    max_tokens: int = 4096,
    temperatura: float = 0.1,
    timeout: int = 180,
) -> RespuestaModelo:
    """Llama a MiniMax y normaliza la respuesta.

    ruta="openai" -> api.minimax.io/v1/chat/completions (tool calling nativo)
    ruta="anthropic" -> api.minimax.io/anthropic/v1/messages
    """
    key = _api_key(api_key)
    if ruta == "anthropic":
        return _chat_anthropic(
            prompt, model=model, sistema=sistema, api_key=key,
            max_tokens=max_tokens, temperatura=temperatura, timeout=timeout,
        )
    return _chat_openai(
        prompt, tools=tools, model=model, sistema=sistema, api_key=key,
        max_tokens=max_tokens, temperatura=temperatura, timeout=timeout,
    )


def _chat_openai(
    prompt: str, *, tools, model, sistema, api_key, max_tokens, temperatura, timeout
) -> RespuestaModelo:
    mensajes: list[dict[str, Any]] = []
    if sistema:
        mensajes.append({"role": "system", "content": sistema})
    mensajes.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": model,
        "messages": mensajes,
        "max_tokens": max_tokens,
        "temperature": temperatura,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    def _call():
        req = urllib.request.Request(
            f"{OPENAI_BASE}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as f:
            return json.loads(f.read())

    crudo = _reintentar(_call)
    choices = crudo.get("choices") or [{}]
    choice = choices[0]
    msg = choice.get("message", {}) or {}

    # MiniMax M3/M4 son modelos de razonamiento: con prompts largos + tools, el
    # `content` puede llegar VACIO y la respuesta completa quedar en
    # `reasoning_content`. Se usa como fallback (mismo patron que la skill
    # retail-price-quoting).
    texto = str(msg.get("content") or "")
    if not texto.strip():
        razon = str(msg.get("reasoning_content") or "")
        # el razonamiento suele terminar con el JSON pedido
        texto = razon

    return RespuestaModelo(
        texto=texto,
        tool_calls=list(msg.get("tool_calls") or []),
        uso=crudo.get("usage", {}) or {},
        crudo=crudo,
    )


def _chat_anthropic(
    prompt: str, *, model, sistema, api_key, max_tokens, temperatura, timeout
) -> RespuestaModelo:
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperatura,
        "messages": [{"role": "user", "content": prompt}],
    }
    if sistema:
        payload["system"] = sistema

    def _call():
        req = urllib.request.Request(
            f"{ANTHROPIC_BASE}/v1/messages",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as f:
            return json.loads(f.read())

    crudo = _reintentar(_call)
    partes = crudo.get("content") or []
    texto = "".join(p.get("text", "") for p in partes if p.get("type") == "text")
    return RespuestaModelo(
        texto=texto,
        tool_calls=[p for p in partes if p.get("type") == "tool_use"],
        uso=crudo.get("usage", {}) or {},
        crudo=crudo,
    )
