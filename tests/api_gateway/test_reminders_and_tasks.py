"""P6-T02/P6-T03 gateway surface: due reminders for the UI, tasks router.

- ``GET /api/v1/reminders/due`` — reminders the signed-in user should see
  right now (calendar-event leads + task due-today), for UI pop-ups.
- Task endpoints: the TaskService domain has create/complete/list_due, but
  the gateway never exposed it — ``/api/v1/tasks`` CRUD + ``complete`` +
  ``due`` close that gap.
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
    reminder_minutes: list[int],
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
            title="Standup",
            start_time=start,
            end_time=start + timedelta(minutes=30),
            reminder_minutes=reminder_minutes,
            status="confirmed",
            source="local",
        )
    )
    db_session.commit()
    return str(event_id)


# ── reminders endpoint ───────────────────────────────────────────────────────


def test_reminders_due_endpoint_exists(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.get("/api/v1/reminders/due", headers=headers)
    assert resp.status_code != 404, "the reminders endpoint must exist"


def test_reminders_due_returns_calendar_leads(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    account_id = _seed_account(db_session, user["user_id"])
    # start = now + 40 min → the 60-min lead is due, the 15-min lead is not.
    _seed_event(
        db_session, user["user_id"], account_id, start_minutes_ahead=40, reminder_minutes=[15, 60]
    )
    resp = client.get("/api/v1/reminders/due", headers=headers)
    assert resp.status_code == 200, resp.text
    items: list[dict[str, Any]] = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["minutes_before"] == 60
    assert items[0]["kind"] == "calendar"
    assert items[0]["title"] == "Standup"


def test_reminders_due_scoped_to_caller(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, username="owner")
    create_user(db_session, username="other")
    account_id = _seed_account(db_session, owner["user_id"])
    _seed_event(
        db_session, owner["user_id"], account_id, start_minutes_ahead=10, reminder_minutes=[15]
    )
    owner_headers = get_auth_header(client, username="owner")
    other_headers = get_auth_header(client, username="other")
    assert client.get("/api/v1/reminders/due", headers=owner_headers).json()["items"]
    assert client.get("/api/v1/reminders/due", headers=other_headers).json()["items"] == []


def test_reminders_due_requires_auth(client: TestClient) -> None:
    assert client.get("/api/v1/reminders/due").status_code == 401


# ── tasks router ─────────────────────────────────────────────────────────────


def test_tasks_list_empty(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.get("/api/v1/tasks", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_task_create_and_complete_round_trip(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(
        "/api/v1/tasks",
        json={"title": "File taxes", "priority": 1},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    task: dict[str, Any] = resp.json()
    assert task["status"] == "todo"

    done = client.post(f"/api/v1/tasks/{task['id']}/complete", headers=headers)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "done"

    listed = client.get("/api/v1/tasks", headers=headers).json()["items"]
    assert listed[0]["status"] == "done"


def test_task_complete_unknown_id_404(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(f"/api/v1/tasks/{uuid.uuid4()}/complete", headers=headers)
    assert resp.status_code == 404


def test_task_complete_rejected_twice(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    task = client.post(
        "/api/v1/tasks", json={"title": "Once only"}, headers=headers
    ).json()
    assert client.post(f"/api/v1/tasks/{task['id']}/complete", headers=headers).status_code == 200
    second = client.post(f"/api/v1/tasks/{task['id']}/complete", headers=headers)
    assert second.status_code == 409, "completing a done task must be a 409"


def test_tasks_due_lists_due_today(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    # Late in the UTC day, now + 3h lands tomorrow and the task is no longer
    # "due today". Pin the due time to the end of today instead.
    due = datetime.now(UTC).replace(hour=23, minute=59, second=0, microsecond=0).isoformat()
    client.post("/api/v1/tasks", json={"title": "Due today", "due_date": due}, headers=headers)
    resp = client.get("/api/v1/tasks/due", headers=headers)
    assert resp.status_code == 200, resp.text
    titles = [t["title"] for t in resp.json()["items"]]
    assert "Due today" in titles


def test_task_scoped_to_owner(client: TestClient, db_session: Session) -> None:
    create_user(db_session, username="owner")
    create_user(db_session, username="intruder")
    owner_headers = get_auth_header(client, username="owner")
    intruder_headers = get_auth_header(client, username="intruder")

    task = client.post(
        "/api/v1/tasks", json={"title": "Private"}, headers=owner_headers
    ).json()
    resp = client.post(f"/api/v1/tasks/{task['id']}/complete", headers=intruder_headers)
    assert resp.status_code == 404, "foreign tasks must be invisible (ownership scope)"


def test_task_validation_rejects_bad_priority(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post(
        "/api/v1/tasks", json={"title": "x", "priority": 9}, headers=headers
    )
    assert resp.status_code == 422 or resp.status_code == 400
