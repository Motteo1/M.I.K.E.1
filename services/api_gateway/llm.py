"""Chat -> local LLM (Ollama) for the API gateway.

The gateway and Ollama share the internal ``backend`` / ``knowledge-net``
networks (docker-compose.yml), so the call is in-network: no internet egress,
no credential, no external LLM API (ARCHITECTURE §1.1, §4.1).

Design:
- ``OllamaChatClient.complete`` is the only thing that talks to the model and
  raises ``ChatLLMError`` for every failure, so the chat endpoint has exactly
  one thing to handle and degrades honestly instead of failing the turn.
- ``build_chat_llm_from_env`` is the production seam: no ``MIKE_OLLAMA_URL``
  means "no model configured" (``None``); a malformed tunable fails fast at
  startup rather than at the first chat.
- ``build_messages`` always leads with the §4.4 Layer-2 hardening prompt.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol

import httpx

from mike_common.security.prompt_injection import SYSTEM_PROMPT_HARDENING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

DEFAULT_CHAT_MODEL: Final[str] = "llama3.1:8b"  # env.example OLLAMA_MODEL
DEFAULT_TIMEOUT_S: Final[float] = 120.0  # CPU-hosted 8B models are slow
DEFAULT_HISTORY_TURNS: Final[int] = 10

_PERSONA: Final[str] = (
    "You are M.I.K.E., the user's private, self-hosted personal assistant. "
    "Answer concisely and accurately. If you do not know, say so."
)


class ChatLLMError(Exception):
    """The local model could not produce a reply (unreachable, bad response, empty)."""


@dataclass(frozen=True)
class ChatCompletion:
    text: str
    tokens: int


class ChatLLM(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> ChatCompletion: ...


class OllamaChatClient:
    """Non-streaming client for Ollama's ``/api/chat``."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str = DEFAULT_CHAT_MODEL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._transport = transport

    def complete(self, messages: list[dict[str, str]]) -> ChatCompletion:
        payload = {"model": self.model, "messages": messages, "stream": False}
        try:
            with httpx.Client(transport=self._transport, timeout=self.timeout_s) as http:
                response = http.post(f"{self.base_url}/api/chat", json=payload)
            response.raise_for_status()
            data: Any = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ChatLLMError(f"ollama chat request failed: {type(exc).__name__}") from exc
        message = data.get("message") if isinstance(data, dict) else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise ChatLLMError("ollama returned no message content")
        tokens = sum(
            int(data.get(key) or 0) for key in ("prompt_eval_count", "eval_count")
        )
        return ChatCompletion(text=text.strip(), tokens=tokens)


def _positive_float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be a positive number, got {raw!r}") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be a positive number, got {raw!r}")
    return value


def build_chat_llm_from_env(env: Mapping[str, str] | None = None) -> OllamaChatClient | None:
    """The production chat model, or ``None`` when ``MIKE_OLLAMA_URL`` is unset."""
    source = os.environ if env is None else env
    url = (source.get("MIKE_OLLAMA_URL") or "").strip()
    if not url:
        return None
    model = (source.get("MIKE_CHAT_LLM_MODEL") or "").strip() or DEFAULT_CHAT_MODEL
    return OllamaChatClient(
        base_url=url,
        model=model,
        timeout_s=_positive_float(source, "MIKE_CHAT_LLM_TIMEOUT_S", DEFAULT_TIMEOUT_S),
    )


def history_turns_from_env(env: Mapping[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    raw = source.get("MIKE_CHAT_HISTORY_TURNS")
    if raw is None or not raw.strip():
        return DEFAULT_HISTORY_TURNS
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"MIKE_CHAT_HISTORY_TURNS must be a non-negative integer, got {raw!r}") from exc
    if value < 0:
        raise ValueError(f"MIKE_CHAT_HISTORY_TURNS must be a non-negative integer, got {raw!r}")
    return value


def build_messages(
    history: Sequence[tuple[str, str]],
    user_message: str,
    *,
    max_turns: int = DEFAULT_HISTORY_TURNS,
) -> list[dict[str, str]]:
    """System prompt + a bounded window of prior user/assistant turns + this turn."""
    turns = [(role, text) for role, text in history if role in ("user", "assistant")]
    window = turns[-max_turns:] if max_turns > 0 else []
    messages = [{"role": "system", "content": f"{_PERSONA}\n\n{SYSTEM_PROMPT_HARDENING}"}]
    messages.extend({"role": role, "content": text} for role, text in window)
    messages.append({"role": "user", "content": user_message})
    return messages
