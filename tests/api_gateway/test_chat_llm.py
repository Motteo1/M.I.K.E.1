"""Chat -> local LLM wiring (previously a stub that echoed the message).

Contract:
- ``OllamaChatClient`` calls the in-network Ollama ``/api/chat`` (non-streaming)
  and raises ``ChatLLMError`` for every failure mode;
- ``build_chat_llm_from_env`` is env-driven and fails fast on bad tunables;
- ``build_messages`` always leads with the §4.4 L2 hardening prompt and keeps a
  bounded window of prior turns;
- ``POST /api/v1/chat`` answers with the model, persists the turn, keeps agent
  triggers ahead of the model, degrades honestly when the model is down, and
  never exposes or writes into another user's conversation.
"""
from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mike_common.db import Base
from mike_common.security.prompt_injection import SYSTEM_PROMPT_HARDENING
from services.api_gateway.llm import (
    ChatCompletion,
    ChatLLMError,
    OllamaChatClient,
    build_chat_llm_from_env,
    build_messages,
)
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


# ── OllamaChatClient ────────────────────────────────────────────────────────


def _client(handler: Any, **kw: Any) -> OllamaChatClient:
    return OllamaChatClient(
        base_url="http://ollama:11434",
        model=kw.pop("model", "llama3.1:8b"),
        timeout_s=5.0,
        transport=httpx.MockTransport(handler),
        **kw,
    )


def test_complete_posts_non_streaming_chat_and_returns_text_and_tokens() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "hello there"},
                "prompt_eval_count": 11,
                "eval_count": 4,
            },
        )

    out = _client(handler).complete([{"role": "user", "content": "hi"}])
    assert out == ChatCompletion(text="hello there", tokens=15)
    assert seen["url"] == "http://ollama:11434/api/chat"
    assert seen["body"]["model"] == "llama3.1:8b"
    assert seen["body"]["stream"] is False
    assert seen["body"]["messages"] == [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="boom"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"message": {"role": "assistant", "content": "  "}}),
        httpx.Response(200, json={"unexpected": True}),
    ],
)
def test_complete_raises_chat_llm_error_on_bad_responses(response: httpx.Response) -> None:
    with pytest.raises(ChatLLMError):
        _client(lambda _r: response).complete([{"role": "user", "content": "hi"}])


def test_complete_raises_chat_llm_error_when_unreachable() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    with pytest.raises(ChatLLMError):
        _client(handler).complete([{"role": "user", "content": "hi"}])


# ── env wiring ──────────────────────────────────────────────────────────────


def test_env_builder_is_disabled_without_an_ollama_url() -> None:
    assert build_chat_llm_from_env({}) is None
    assert build_chat_llm_from_env({"MIKE_OLLAMA_URL": "  "}) is None


def test_env_builder_defaults_and_overrides() -> None:
    default = build_chat_llm_from_env({"MIKE_OLLAMA_URL": "http://ollama:11434"})
    assert isinstance(default, OllamaChatClient)
    assert default.model == "llama3.1:8b"
    assert default.timeout_s == 120.0
    custom = build_chat_llm_from_env(
        {
            "MIKE_OLLAMA_URL": "http://o:1/",
            "MIKE_CHAT_LLM_MODEL": "qwen2.5:7b",
            "MIKE_CHAT_LLM_TIMEOUT_S": "30",
        }
    )
    assert custom is not None
    assert (custom.model, custom.timeout_s, custom.base_url) == ("qwen2.5:7b", 30.0, "http://o:1")


@pytest.mark.parametrize("bad", ["0", "-5", "abc", "nan"])
def test_env_builder_fails_fast_on_a_bad_timeout(bad: str) -> None:
    with pytest.raises(ValueError, match="MIKE_CHAT_LLM_TIMEOUT_S"):
        build_chat_llm_from_env(
            {"MIKE_OLLAMA_URL": "http://ollama:11434", "MIKE_CHAT_LLM_TIMEOUT_S": bad}
        )


# ── message construction ────────────────────────────────────────────────────


def test_messages_lead_with_the_hardening_prompt_and_end_with_the_user_turn() -> None:
    msgs = build_messages([], "what is on my plate?")
    assert msgs[0]["role"] == "system"
    assert SYSTEM_PROMPT_HARDENING in msgs[0]["content"]
    assert msgs[-1] == {"role": "user", "content": "what is on my plate?"}


def test_messages_keep_only_a_bounded_window_of_history_in_order() -> None:
    history = [("user" if i % 2 == 0 else "assistant", f"m{i}") for i in range(10)]
    msgs = build_messages(history, "now", max_turns=4)
    assert [m["content"] for m in msgs[1:-1]] == ["m6", "m7", "m8", "m9"]


def test_messages_drop_history_roles_other_than_user_and_assistant() -> None:
    msgs = build_messages([("system", "x"), ("tool", "y"), ("user", "a")], "b")
    assert [m["role"] for m in msgs] == ["system", "user", "user"]


# ── gateway behaviour ───────────────────────────────────────────────────────


class FakeLLM:
    def __init__(self, text: str = "model reply", tokens: int = 42) -> None:
        self.text, self.tokens = text, tokens
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages: list[dict[str, str]]) -> ChatCompletion:
        self.calls.append(messages)
        return ChatCompletion(text=self.text, tokens=self.tokens)


class DownLLM:
    def complete(self, messages: list[dict[str, str]]) -> ChatCompletion:
        raise ChatLLMError("ollama unreachable")


def _login(client: TestClient, db_session: Session, name: str = "testuser") -> dict[str, str]:
    create_user(db_session, username=name)
    return get_auth_header(client, username=name)


def _post(client: TestClient, headers: dict[str, str], **body: Any) -> Any:
    return client.post("/api/v1/chat", json=body, headers=headers)


def test_chat_answers_with_the_model_and_reports_usage(
    client: TestClient, db_session: Session
) -> None:
    llm = FakeLLM("Here is a plan.", tokens=77)
    client.app.state.chat_llm = llm  # type: ignore[attr-defined]
    resp = _post(client, _login(client, db_session), message="help me plan my week")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply"] == "Here is a plan."
    assert body["tokens_used"] == 77
    assert isinstance(body["latency_ms"], int) and body["latency_ms"] >= 0
    assert "[Stubbed" not in body["reply"]
    assert llm.calls[0][-1] == {"role": "user", "content": "help me plan my week"}


def test_chat_persists_the_model_reply_and_replays_it_as_history(
    client: TestClient, db_session: Session
) -> None:
    llm = FakeLLM("first answer")
    client.app.state.chat_llm = llm  # type: ignore[attr-defined]
    headers = _login(client, db_session)
    first = _post(client, headers, message="question one").json()
    llm.text = "second answer"
    _post(client, headers, message="question two", conversation_id=first["conversation_id"])
    roles_and_text = [(m["role"], m["content"]) for m in llm.calls[1]]
    assert ("user", "question one") in roles_and_text
    assert ("assistant", "first answer") in roles_and_text
    assert roles_and_text[-1] == ("user", "question two")
    msgs = Base.metadata.tables["conversation_message"]
    stored = [r.content for r in db_session.execute(msgs.select().order_by(msgs.c.created_at))]
    assert stored == ["question one", "first answer", "question two", "second answer"]


def test_chat_degrades_honestly_when_the_model_is_down(
    client: TestClient, db_session: Session
) -> None:
    client.app.state.chat_llm = DownLLM()  # type: ignore[attr-defined]
    resp = _post(client, _login(client, db_session), message="anyone there?")
    assert resp.status_code == 200
    body = resp.json()
    assert "unavailable" in body["reply"].lower()
    assert body["tokens_used"] == 0
    msgs = Base.metadata.tables["conversation_message"]
    assert db_session.execute(msgs.select()).fetchall(), "the turn must still be saved"


def test_chat_without_a_configured_model_degrades_the_same_way(
    client: TestClient, db_session: Session
) -> None:
    client.app.state.chat_llm = None  # type: ignore[attr-defined]
    body = _post(client, _login(client, db_session), message="hello").json()
    assert "unavailable" in body["reply"].lower()
    assert "[Stubbed" not in body["reply"]


def test_force_offline_still_uses_local_inference(
    client: TestClient, db_session: Session
) -> None:
    llm = FakeLLM("local answer")
    client.app.state.chat_llm = llm  # type: ignore[attr-defined]
    body = _post(client, _login(client, db_session), message="hi", force_offline=True).json()
    assert body["reply"] == "local answer"
    assert body["offline_mode"] is True


def test_agent_triggers_still_take_precedence_over_the_model(
    client: TestClient, db_session: Session
) -> None:
    llm = FakeLLM("should not be used")
    client.app.state.chat_llm = llm  # type: ignore[attr-defined]
    body = _post(
        client,
        _login(client, db_session),
        message="Help me decide between renting and buying a home",
    ).json()
    assert llm.calls == []
    assert body["reply"] != "should not be used"


def test_another_users_conversation_is_not_readable_or_writable(
    client: TestClient, db_session: Session
) -> None:
    llm = FakeLLM("a-reply")
    client.app.state.chat_llm = llm  # type: ignore[attr-defined]
    a = _login(client, db_session, "alice")
    convo = _post(client, a, message="alice private note").json()["conversation_id"]
    b = _login(client, db_session, "bobby")
    llm.calls.clear()
    resp = _post(client, b, message="hi", conversation_id=convo)
    assert resp.status_code == 404
    assert llm.calls == [], "a foreign conversation's history must never reach the model"
    msgs = Base.metadata.tables["conversation_message"]
    contents = [r.content for r in db_session.execute(msgs.select())]
    assert "hi" not in contents, "bob must not write into alice's conversation"


def test_unknown_conversation_id_starts_a_new_conversation(
    client: TestClient, db_session: Session
) -> None:
    client.app.state.chat_llm = FakeLLM()  # type: ignore[attr-defined]
    resp = _post(client, _login(client, db_session), message="hi", conversation_id=str(uuid.uuid4()))
    assert resp.status_code == 200


# ── app wiring ──────────────────────────────────────────────────────────────


def test_create_app_builds_the_model_from_env(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, jwt_mgr: Any
) -> None:
    from services.api_gateway.main import create_app

    monkeypatch.setenv("MIKE_OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setenv("MIKE_CHAT_LLM_MODEL", "llama3.1:8b")
    app = create_app(db_session_factory=lambda: db_session, jwt_manager=jwt_mgr)
    assert isinstance(app.state.chat_llm, OllamaChatClient)
    monkeypatch.delenv("MIKE_OLLAMA_URL")
    app2 = create_app(db_session_factory=lambda: db_session, jwt_manager=jwt_mgr)
    assert app2.state.chat_llm is None
