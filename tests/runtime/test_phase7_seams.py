"""P7 seam wiring: runtime hands the Phase 7 agents the chat model and Chroma.

Three contracts (the 2026-12-17 wiring-gap fix):

- ``_phase7_llm_seam`` — ``None`` without ``MIKE_OLLAMA_URL`` (offline
  fallbacks answer); prompts lead with the §4.4 Layer-2 hardening message;
  a ``ChatLLMError`` degrades to ``""`` so the agents' no-output handling
  applies instead of a 500.
- ``_curation_similarity_seam`` — opens the shared KB collection lazily on
  the first call and degrades to an empty candidate list when Chroma is
  unreachable (§8.3: the detector reports nothing rather than guessing).
- ``_api_gateway_app`` — every Phase 7 seam reaches ``app.state``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pytest


# ── _phase7_llm_seam ────────────────────────────────────────────────────────


def test_llm_seam_is_none_without_ollama_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.runtime import _phase7_llm_seam

    monkeypatch.delenv("MIKE_OLLAMA_URL", raising=False)
    assert _phase7_llm_seam() is None


def test_llm_seam_prompts_lead_with_layer2_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import services.api_gateway.llm as llm_mod
    from services.api_gateway.llm import ChatCompletion
    from services.runtime import _phase7_llm_seam

    class _FakeClient:
        def __init__(self) -> None:
            self.messages: list[dict[str, str]] = []

        def complete(self, messages: list[dict[str, str]]) -> ChatCompletion:
            self.messages = messages
            return ChatCompletion(text="a grounded draft", tokens=3)

    fake = _FakeClient()
    monkeypatch.setenv("MIKE_OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(llm_mod, "build_chat_llm_from_env", lambda env=None: fake)

    seam = _phase7_llm_seam()
    assert seam is not None
    assert seam("draft a reply") == "a grounded draft"
    assert fake.messages[0]["role"] == "system"
    assert "external-content" in fake.messages[0]["content"]  # §4.4 Layer 2
    assert fake.messages[1] == {"role": "user", "content": "draft a reply"}


def test_llm_seam_degrades_to_empty_string_on_model_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import services.api_gateway.llm as llm_mod
    from services.api_gateway.llm import ChatLLMError
    from services.runtime import _phase7_llm_seam

    class _BrokenClient:
        def complete(self, messages: list[dict[str, str]]) -> Any:
            raise ChatLLMError("ollama unreachable")

    monkeypatch.setenv("MIKE_OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr(llm_mod, "build_chat_llm_from_env", lambda env=None: _BrokenClient())

    seam = _phase7_llm_seam()
    assert seam is not None
    # "" is each agent's "no model output" signal: triage drafts fall back
    # to "insufficient context", research keeps deterministic sub-queries.
    assert seam("anything") == ""


# ── _curation_similarity_seam ───────────────────────────────────────────────


def test_similarity_seam_opens_the_shared_collection_and_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chromadb

    import services.runtime as runtime_mod
    from services.knowledge_bank.curator import CHROMA_COLLECTION_NAME

    opened: dict[str, str] = {}

    class _FakeCollection:
        def get(self, *, where: dict[str, Any], include: list[str]) -> dict[str, Any]:
            raise RuntimeError("collection blew up")

    class _FakeHttpClient:
        def __init__(self, *, host: str, port: int) -> None:
            opened["host"] = host

        def get_or_create_collection(self, name: str) -> Any:
            opened["name"] = name
            return _FakeCollection()

    monkeypatch.setattr(chromadb, "HttpClient", _FakeHttpClient)
    monkeypatch.setenv("MIKE_CHROMA_HOST", "chroma.test")
    monkeypatch.setenv("MIKE_CHROMA_PORT", "8000")

    seam = runtime_mod._curation_similarity_seam()
    assert seam is not None
    group = [{"id": str(1), "type": "reference"}, {"id": str(2), "type": "reference"}]
    # Collection failure inside the seam → empty candidates (§8.3 offline
    # contract), never an exception into the curation run.
    assert seam(group) == []
    assert opened == {"host": "chroma.test", "name": CHROMA_COLLECTION_NAME}


def test_similarity_seam_constructs_without_touching_chroma(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """chromadb >= 1.x validates the server inside HttpClient.__init__; the
    seam must defer ALL of that to the first call so gateway startup never
    gains a Chroma boot dependency (§4.1: chroma is a knowledge-net peer,
    not a gateway dependency)."""
    import chromadb

    import services.runtime as runtime_mod

    def _explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("HttpClient constructed at wiring time")

    monkeypatch.setattr(chromadb, "HttpClient", _explode)
    seam = runtime_mod._curation_similarity_seam()
    assert seam is not None  # built with zero I/O


def test_similarity_seam_survives_chroma_being_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import chromadb

    import services.runtime as runtime_mod

    class _Unreachable:
        def get_or_create_collection(self, name: str) -> Any:
            raise ConnectionError("chroma:8000 refused")

    monkeypatch.setattr(chromadb, "HttpClient", lambda **kwargs: _Unreachable())

    seam = runtime_mod._curation_similarity_seam()
    assert seam is not None
    assert seam([{"id": str(1), "type": "reference"}]) == []


# ── _api_gateway_app: every seam reaches app.state ─────────────────────────


def test_api_gateway_app_wires_all_phase7_seams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import services.api_gateway.main as gateway_main
    import services.runtime as runtime_mod

    def _llm(prompt: str) -> str:
        return "wired"

    def _sim(group: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        return []

    monkeypatch.setattr(runtime_mod, "_phase7_llm_seam", lambda: _llm)
    monkeypatch.setattr(runtime_mod, "_curation_similarity_seam", lambda: _sim)
    monkeypatch.setattr(runtime_mod, "_build_session_factory", lambda: object())
    monkeypatch.setattr(runtime_mod, "_build_jwt_manager", lambda: object())
    # Any ≥32-byte value satisfies ServiceTokenMinter's HMAC floor.
    monkeypatch.setattr(runtime_mod, "_secret", lambda name: "s" * 48)
    # Keep the module-global dependency stores untouched by this test.
    monkeypatch.setattr(gateway_main, "set_dependencies", lambda *a, **k: None)
    monkeypatch.setattr(gateway_main, "set_automation_token", lambda *a, **k: None)
    monkeypatch.setattr(gateway_main, "configure_internal", lambda *a, **k: None)

    app = runtime_mod._api_gateway_app()

    assert app.state.triage_llm_fn is _llm
    assert app.state.research_llm_fn is _llm
    assert app.state.decision_llm_fn is _llm
    assert app.state.curation_similarity_fn is _sim
