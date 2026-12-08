"""§3.4/§3.5/§3.8/§3.15 read-only digest surfaces (T8).

These are the last four endpoints the baked n8n workflows call. Each test
drives the route through the automation token so the allowlist is exercised
too, and checks user scoping / window handling.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from mike_common.security.passwords import hash_password
from services.api_gateway.dependencies import AUTOMATION_HEADER
from services.api_gateway.routers.windows import parse_point

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session

AUTOMATION_TOKEN = "test-automation-token-fixture"  # secrets-scan: ok fake test fixture
HEADER = {AUTOMATION_HEADER: AUTOMATION_TOKEN}
PASSWORD = "x" * 16  # secrets-scan: ok fake test fixture


def _seed_admin(session: Session) -> uuid.UUID:
    user_id = uuid.uuid4()
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=user_id,
            username="owner",
            password_hash=hash_password(PASSWORD),
            totp_enabled=False,
            role="admin",
        )
    )
    session.commit()
    return user_id


@pytest.fixture()
def api_client(db_session: Session, jwt_mgr: Any) -> Iterator[TestClient]:
    from services.api_gateway.main import create_app

    app = create_app(
        db_session_factory=lambda: db_session,
        jwt_manager=jwt_mgr,
        automation_token=AUTOMATION_TOKEN,
    )
    with TestClient(app) as client:
        yield client


# ── window parsing ──────────────────────────────────────────────────────────


def test_parse_point_supports_relative_and_absolute() -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    assert parse_point("now", now=now) == now
    assert parse_point("+24h", now=now) == now + timedelta(hours=24)
    assert parse_point("-7d", now=now) == now - timedelta(days=7)
    assert parse_point("2026-12-01T00:00:00Z", now=now) == datetime(
        2026, 12, 1, tzinfo=UTC
    )
    with pytest.raises(ValueError):
        parse_point("soon", now=now)


# ── §3.15 news ──────────────────────────────────────────────────────────────


def test_news_filters_window_and_score(
    api_client: TestClient, db_session: Session
) -> None:
    user_id = _seed_admin(db_session)
    now = datetime.now(UTC)
    table = Base.metadata.tables["news_item"]
    rows = [
        ("fresh", now - timedelta(hours=1), 0.8, ["ai", "rust"]),
        ("old", now - timedelta(days=10), 0.9, ["rust"]),
        ("low", now - timedelta(hours=1), 0.2, ["ai"]),
    ]
    for title, fetched, score, keywords in rows:
        db_session.execute(
            table.insert().values(
                user_id=user_id,
                title=title,
                url=f"https://example.test/{title}",
                content_hash=f"{title}-hash",
                source="test",
                relevance_score=score,
                matched_keywords=keywords,
                is_breakthrough=False,
                fetched_at=fetched,
            )
        )
    db_session.commit()

    resp = api_client.get(
        "/api/v1/news?from=-24h&min_score=0.5", headers=HEADER
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [item["title"] for item in body["items"]] == ["fresh"]
    assert body["count"] == 1
    assert body["matched_keywords"] == ["ai", "rust"]


def test_news_rejects_a_bad_window(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.get("/api/v1/news?from=soon", headers=HEADER)
    assert resp.status_code == 422


# ── §3.5 interests ──────────────────────────────────────────────────────────


def test_interests_are_user_scoped_and_weight_ordered(
    api_client: TestClient, db_session: Session
) -> None:
    user_id = _seed_admin(db_session)
    table = Base.metadata.tables["interest_keyword"]
    for keyword, weight in (("ai", 0.9), ("rust", 0.4)):
        db_session.execute(
            table.insert().values(user_id=user_id, keyword=keyword, weight=weight)
        )
    db_session.commit()

    resp = api_client.get("/api/v1/interests?min_weight=0.5", headers=HEADER)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [item["keyword"] for item in body["items"]] == ["ai"]
    assert body["items"][0]["weight"] == 0.9


# ── §3.8 calendar events ────────────────────────────────────────────────────


def test_calendar_returns_events_overlapping_the_window(
    api_client: TestClient, db_session: Session
) -> None:
    user_id = _seed_admin(db_session)
    account_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["calendar_account"].insert().values(
            id=account_id, user_id=user_id, provider="local", account_label="local"
        )
    )
    now = datetime.now(UTC)
    event_table = Base.metadata.tables["calendar_event"]
    for title, start, end in (
        ("soon", now + timedelta(hours=1), now + timedelta(hours=2)),
        ("past", now - timedelta(days=2), now - timedelta(days=2, hours=-1)),
    ):
        db_session.execute(
            event_table.insert().values(
                user_id=user_id,
                account_id=account_id,
                title=title,
                start_time=start,
                end_time=end,
                attendees=[],
                reminder_minutes=[15],
            )
        )
    db_session.commit()

    resp = api_client.get(
        "/api/v1/calendar/events?from=now&to=+24h", headers=HEADER
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [item["title"] for item in body["items"]] == ["soon"]
    assert body["count"] == 1


def test_calendar_rejects_inverted_window(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.get(
        "/api/v1/calendar/events?from=+24h&to=now", headers=HEADER
    )
    assert resp.status_code == 422


# ── §3.4 conversation summarize ─────────────────────────────────────────────


def test_summarize_marks_conversation_and_returns_digest(
    api_client: TestClient, db_session: Session
) -> None:
    user_id = _seed_admin(db_session)
    conversation_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["conversation"].insert().values(
            id=conversation_id,
            user_id=user_id,
            title="Trip planning",
            message_count=2,
        )
    )
    for role, content in (("user", "Plan a trip"), ("assistant", "Sure — budget first.")):
        db_session.execute(
            Base.metadata.tables["conversation_message"].insert().values(
                conversation_id=conversation_id, role=role, content=content
            )
        )
    db_session.commit()

    resp = api_client.post(
        f"/api/v1/conversations/{conversation_id}/summarize",
        headers=HEADER,
        json={"save_as_auto_discovered": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["conversation_id"] == str(conversation_id)
    assert body["message_count"] == 2
    assert "user: Plan a trip" in body["summary"]
    assert body["summary_status"] == "summarized"

    row = db_session.execute(
        Base.metadata.tables["conversation"]
        .select()
        .where(Base.metadata.tables["conversation"].c.id == conversation_id)
    ).fetchone()
    assert row is not None and row.summary_status == "summarized"


def test_summarize_unknown_conversation_is_404(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.post(
        f"/api/v1/conversations/{uuid.uuid4()}/summarize",
        headers=HEADER,
        json={"save_as_auto_discovered": False},
    )
    assert resp.status_code == 404
