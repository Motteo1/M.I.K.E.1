"""P6-T08 Phase B gateway tests: tier-gated reschedule of scheduled activities.

- ``POST /api/v1/schedule/activities`` creates an activity (Tier 1 local).
- ``POST /api/v1/schedule/activities/{id}/reschedule`` proposes a new window;
  Tier 1 local moves auto-apply; google-linked moves create an approval row.
- Tier floors follow the schedule manager's classification (local event -> 1,
  google-synced event -> 2).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _seed_activity(
    db_session: Session,
    user_id: str,
    *,
    title: str,
    minutes_ahead: int,
    duration_minutes: int = 30,
    flexibility: str = "flexible",
    linked_event_id: uuid.UUID | None = None,
) -> str:
    activity_id = uuid.uuid4()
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
            resolution_status="pending",
            priority=2,
            respect_quiet_hours=False,
            linked_calendar_event_id=linked_event_id,
        )
    )
    db_session.commit()
    return str(activity_id)


def _events_upcoming(db_session: Session) -> int:
    return sum(
        1
        for _ in db_session.execute(
            Base.metadata.tables["scheduled_activity"].select()
        ).fetchall()
    )


# ── create ───────────────────────────────────────────────────────────────────


def test_create_activity_requires_auth(client: TestClient) -> None:
    assert client.post("/api/v1/schedule/activities", json={}).status_code == 401


def test_create_activity_round_trip(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(
        "/api/v1/schedule/activities",
        json={
            "title": "Deep work",
            "desired_start": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
            "desired_end": (datetime.now(UTC) + timedelta(hours=2, minutes=30)).isoformat(),
            "flexibility": "flexible",
            "priority": 3,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "Deep work"
    assert body["resolution_status"] == "pending"
    assert body["priority"] == 3


def test_create_activity_validation_end_before_start(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(
        "/api/v1/schedule/activities",
        json={
            "title": "Bad",
            "desired_start": (datetime.now(UTC) + timedelta(hours=3)).isoformat(),
            "desired_end": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code in (400, 422)


def test_create_activity_scoped_to_caller_only_sees_own(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session, username="owner")
    create_user(db_session, username="other")
    owner_headers = get_auth_header(client, username="owner")
    other_headers = get_auth_header(client, username="other")
    client.post(
        "/api/v1/schedule/activities",
        json={
            "title": "Private block",
            "desired_start": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "desired_end": (datetime.now(UTC) + timedelta(hours=1, minutes=30)).isoformat(),
        },
        headers=owner_headers,
    )
    owner_items = client.get(
        "/api/v1/schedule/activities", headers=owner_headers
    ).json()["items"]
    other_items = client.get(
        "/api/v1/schedule/activities", headers=other_headers
    ).json()["items"]
    assert len(owner_items) == 1
    assert other_items == []


# ── reschedule ───────────────────────────────────────────────────────────────


def test_reschedule_unknown_activity_404(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(
        f"/api/v1/schedule/activities/{uuid.uuid4()}/reschedule",
        json={"new_start": (datetime.now(UTC) + timedelta(hours=5)).isoformat()},
        headers=headers,
    )
    assert resp.status_code == 404


def test_reschedule_tier1_local_auto_applies(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    aid = _seed_activity(db_session, user["user_id"], title="Local block", minutes_ahead=120)
    new_start = (datetime.now(UTC) + timedelta(hours=8)).isoformat()
    resp = client.post(
        f"/api/v1/schedule/activities/{aid}/reschedule",
        json={"new_start": new_start},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applied"] is True, "tier-1 local moves auto-apply without approval"
    assert body["resolution_status"] == "scheduled"

    listed = client.get("/api/v1/schedule/activities", headers=headers).json()["items"]
    target = next(i for i in listed if i["id"] == aid)
    assert target["scheduled_start"] is not None
    assert target["resolution_status"] == "scheduled"


def test_reschedule_tier2_google_creates_approval(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    # Seed a google account + linked event so the activity is google-tagged.
    account_id = uuid.uuid4()
    event_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["calendar_account"]
        .insert()
        .values(
            id=account_id,
            user_id=uuid.UUID(user["user_id"]),
            provider="google",
            account_label="Google",
            calendar_id="primary",
            active=True,
            is_primary=True,
        )
    )
    start = datetime.now(UTC) + timedelta(minutes=60)
    db_session.execute(
        Base.metadata.tables["calendar_event"]
        .insert()
        .values(
            id=event_id,
            user_id=uuid.UUID(user["user_id"]),
            account_id=account_id,
            title="Synced meeting",
            start_time=start,
            end_time=start + timedelta(minutes=30),
            reminder_minutes=[15, 60],
            status="confirmed",
            source="google",
        )
    )
    activity_id = uuid.uuid4()
    a_start = start + timedelta(minutes=120)
    db_session.execute(
        Base.metadata.tables["scheduled_activity"]
        .insert()
        .values(
            id=activity_id,
            user_id=uuid.UUID(user["user_id"]),
            title="Move synced meeting",
            desired_start=a_start,
            desired_end=a_start + timedelta(minutes=30),
            flexibility="fixed",
            resolution_status="pending",
            priority=2,
            respect_quiet_hours=False,
            linked_calendar_event_id=event_id,
        )
    )
    db_session.commit()

    new_start = (datetime.now(UTC) + timedelta(hours=6)).isoformat()
    resp = client.post(
        f"/api/v1/schedule/activities/{activity_id}/reschedule",
        json={"new_start": new_start},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applied"] is False, "tier-2 moves require approval, not auto-apply"
    assert body["tier_required"] == 2
    assert body["approval_id"], "an approval row must be created"

    # Approval row exists for this requester with calendar action type.
    approvals = client.get("/api/v1/approvals", headers=headers).json()
    assert any(
        a["id"] == body["approval_id"] and a["tier"] == 2
        for a in approvals["items"]
    ), "the approval must be listed and tier 2"

    # Activity is marked conflicted pending approval; NOT moved.
    listed = client.get("/api/v1/schedule/activities", headers=headers).json()["items"]
    target = next(i for i in listed if i["id"] == str(activity_id))
    assert target["resolution_status"] == "conflicted"


def test_reschedule_scoped_to_owner(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session, username="owner")
    create_user(db_session, username="intruder")
    aid = _seed_activity(db_session, user["user_id"], title="Private", minutes_ahead=90)
    intruder_headers = get_auth_header(client, username="intruder")
    resp = client.post(
        f"/api/v1/schedule/activities/{aid}/reschedule",
        json={"new_start": (datetime.now(UTC) + timedelta(hours=5)).isoformat()},
        headers=intruder_headers,
    )
    assert resp.status_code == 404, "foreign activities are invisible (ownership scope)"
