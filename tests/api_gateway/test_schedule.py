"""P6-T08 Phase A gateway surface: schedule timeline + conflicts (tests-first).

- ``GET /api/v1/schedule/timeline`` - unified view: confirmed calendar events
  in the from/to window + scheduled activities + due tasks, one poll for the UI.
- ``GET /api/v1/schedule/conflicts`` - fixed activities colliding with busy
  windows (the resolver's conflict report over persisted rows).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _seed_account(db_session: Session, user_id: str) -> uuid.UUID:
    account_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["calendar_account"]
        .insert()
        .values(
            id=account_id,
            user_id=uuid.UUID(user_id),
            provider="local",
            account_label="Local",
            calendar_id="primary",
            active=True,
            is_primary=True,
        )
    )
    db_session.commit()
    return account_id


def _seed_event(
    db_session: Session,
    user_id: str,
    account_id: uuid.UUID,
    *,
    start_minutes_ahead: int,
    title: str = "Standup",
) -> str:
    event_id = uuid.uuid4()
    start = datetime.now(UTC) + timedelta(minutes=start_minutes_ahead)
    db_session.execute(
        Base.metadata.tables["calendar_event"]
        .insert()
        .values(
            id=event_id,
            user_id=uuid.UUID(user_id),
            account_id=account_id,
            title=title,
            start_time=start,
            end_time=start + timedelta(minutes=30),
            reminder_minutes=[15, 60],
            status="confirmed",
            source="local",
        )
    )
    db_session.commit()
    return str(event_id)


def _seed_activity(
    db_session: Session,
    user_id: str,
    *,
    title: str,
    flexibility: str,
    minutes_ahead: int,
    duration_minutes: int = 30,
    resolution_status: str = "pending",
    priority: int = 2,
    linked_event_id: str | None = None,
    start: datetime | None = None,
) -> str:
    activity_id = uuid.uuid4()
    if start is None:
        start = datetime.now(UTC) + timedelta(minutes=minutes_ahead)
    db_session.execute(
        Base.metadata.tables["scheduled_activity"]
        .insert()
        .values(
            id=activity_id,
            user_id=uuid.UUID(user_id),
            title=title,
            desired_start=start,
            desired_end=start + timedelta(minutes=duration_minutes),
            flexibility=flexibility,
            resolution_status=resolution_status,
            priority=priority,
            respect_quiet_hours=False,
            linked_calendar_event_id=uuid.UUID(linked_event_id) if linked_event_id else None,
        )
    )
    db_session.commit()
    return str(activity_id)


# ── timeline ─────────────────────────────────────────────────────────────────


def test_timeline_endpoint_exists(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.get("/api/v1/schedule/timeline", headers=headers)
    assert resp.status_code != 404, "the schedule timeline endpoint must exist"


def test_timeline_merges_events_activities_tasks(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    account_id = _seed_account(db_session, user["user_id"])
    _seed_event(db_session, user["user_id"], account_id, start_minutes_ahead=120)
    _seed_activity(
        db_session, user["user_id"], title="Deep work", flexibility="flexible", minutes_ahead=240
    )
    client.post(
        "/api/v1/tasks",
        json={"title": "File taxes", "due_date": (datetime.now(UTC) + timedelta(hours=3)).isoformat()},
        headers=headers,
    )
    resp = client.get("/api/v1/schedule/timeline", headers=headers)
    assert resp.status_code == 200, resp.text
    items: list[dict[str, Any]] = resp.json()["items"]
    kinds = {i["kind"] for i in items}
    assert kinds == {"event", "activity", "task"}, f"timeline must merge all three: {kinds}"


def test_timeline_scoped_to_caller(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, username="owner")
    create_user(db_session, username="other")
    account_id = _seed_account(db_session, owner["user_id"])
    _seed_event(db_session, owner["user_id"], account_id, start_minutes_ahead=60)
    owner_headers = get_auth_header(client, username="owner")
    other_headers = get_auth_header(client, username="other")
    assert client.get("/api/v1/schedule/timeline", headers=owner_headers).json()["items"]
    assert client.get("/api/v1/schedule/timeline", headers=other_headers).json()["items"] == []


def test_timeline_requires_auth(client: TestClient) -> None:
    assert client.get("/api/v1/schedule/timeline").status_code == 401


def test_timeline_sorted_by_start(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    account_id = _seed_account(db_session, user["user_id"])
    _seed_event(db_session, user["user_id"], account_id, start_minutes_ahead=180)
    _seed_activity(
        db_session, user["user_id"], title="Early block", flexibility="fixed", minutes_ahead=60
    )
    resp = client.get("/api/v1/schedule/timeline", headers=headers)
    items = resp.json()["items"]
    starts = [i["start"] for i in items]
    assert starts == sorted(starts), "timeline must be sorted chronologically"


# ── conflicts ────────────────────────────────────────────────────────────────


def test_conflicts_endpoint_exists(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.get("/api/v1/schedule/conflicts", headers=headers)
    assert resp.status_code != 404, "the schedule conflicts endpoint must exist"


def test_conflicts_reports_fixed_inside_busy_window(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    account_id = _seed_account(db_session, user["user_id"])
    event_id = _seed_event(
        db_session, user["user_id"], account_id, start_minutes_ahead=120, title="Hard meeting"
    )
    # Fixed activity placed exactly inside the meeting: same clock value so
    # boundary comparison is exact (not subject to seed-time microseconds).
    start = datetime.now(UTC) + timedelta(minutes=120)
    # Re-write the event to start exactly at the shared start boundary.
    db_session.execute(
        Base.metadata.tables["calendar_event"]
        .update()
        .where(Base.metadata.tables["calendar_event"].c.id == uuid.UUID(event_id))
        .values(start_time=start, end_time=start + timedelta(minutes=30))
    )
    db_session.commit()
    _seed_activity(
        db_session,
        user["user_id"],
        title="Fixed call",
        flexibility="fixed",
        minutes_ahead=0,
        start=start,
        linked_event_id=event_id,
    )
    resp = client.get("/api/v1/schedule/conflicts", headers=headers)
    assert resp.status_code == 200, resp.text
    conflicts: list[dict[str, Any]] = resp.json()["items"]
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c["title"] == "Fixed call"
    assert c["severity"] == "hard"
    assert c["tier_required"] == 1  # local event source → Tier 1


def test_conflicts_clean_when_no_overlap(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    account_id = _seed_account(db_session, user["user_id"])
    event_id = _seed_event(db_session, user["user_id"], account_id, start_minutes_ahead=120)
    _seed_activity(
        db_session,
        user["user_id"],
        title="Later call",
        flexibility="fixed",
        minutes_ahead=600,  # well outside the meeting window
        linked_event_id=event_id,
    )
    resp = client.get("/api/v1/schedule/conflicts", headers=headers)
    assert resp.json()["items"] == []


def test_conflicts_google_linked_requires_tier2(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    db_session.execute(
        Base.metadata.tables["calendar_account"]
        .insert()
        .values(
            id=(gid := uuid.uuid4()),
            user_id=uuid.UUID(user["user_id"]),
            provider="google",
            account_label="Google",
            calendar_id="primary",
            active=True,
            is_primary=False,
        )
    )
    event_id = _seed_event(
        db_session, user["user_id"], gid, start_minutes_ahead=120, title="Synced meeting"
    )
    _seed_activity(
        db_session,
        user["user_id"],
        title="Move synced meeting",
        flexibility="fixed",
        minutes_ahead=120,
        linked_event_id=event_id,
    )
    resp = client.get("/api/v1/schedule/conflicts", headers=headers)
    conflicts = resp.json()["items"]
    assert conflicts, "google-linked conflict must be reported"
    # The linked event lives on the google account → Tier 2, regardless of
    # which other events may also be in scope.
    linked_conflict = next(
        c for c in conflicts if c["title"] == "Move synced meeting"
    )
    assert linked_conflict["tier_required"] == 2, "google-linked conflicts escalate to Tier 2"


def test_conflicts_requires_auth(client: TestClient) -> None:
    assert client.get("/api/v1/schedule/conflicts").status_code == 401
