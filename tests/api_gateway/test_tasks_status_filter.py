"""``GET /api/v1/tasks?status=`` — filter contract.

The n8n task digest and agent-planner trigger call ``?status=open``. The
endpoint previously ignored the parameter (every task, including done and
cancelled ones, came back) and "open" is not a stored status. Contract:

- ``status=<stored status>`` returns only that status;
- ``status=open`` is a documented alias for every status that is not closed
  (the same definition as ``TaskService``: not ``done`` / ``cancelled``);
- anything else is a 400 listing the accepted values;
- the filter stays scoped to the caller's own tasks.
"""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

ALL_STATUSES = ("backlog", "todo", "in_progress", "blocked", "done", "cancelled")


def _seed(db_session: Session, user_id: str, title: str, status: str) -> None:
    db_session.execute(
        Base.metadata.tables["task"]
        .insert()
        .values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            title=title,
            priority=2,
            status=status,
            source="manual",
        )
    )
    db_session.commit()


def _setup(client: TestClient, db_session: Session) -> dict[str, str]:
    user = create_user(db_session)
    for status in ALL_STATUSES:
        _seed(db_session, user["user_id"], f"t-{status}", status)
    return get_auth_header(client)


def _titles(client: TestClient, headers: dict[str, str], query: str) -> list[str]:
    resp = client.get(f"/api/v1/tasks{query}", headers=headers)
    assert resp.status_code == 200, resp.text
    return sorted(item["title"] for item in resp.json()["items"])


def test_no_filter_returns_everything(client: TestClient, db_session: Session) -> None:
    headers = _setup(client, db_session)
    assert _titles(client, headers, "") == sorted(f"t-{s}" for s in ALL_STATUSES)


@pytest.mark.parametrize("status", ALL_STATUSES)
def test_exact_status_filters(
    client: TestClient, db_session: Session, status: str
) -> None:
    headers = _setup(client, db_session)
    assert _titles(client, headers, f"?status={status}") == [f"t-{status}"]


def test_open_alias_excludes_done_and_cancelled(
    client: TestClient, db_session: Session
) -> None:
    headers = _setup(client, db_session)
    assert _titles(client, headers, "?status=open") == [
        "t-backlog",
        "t-blocked",
        "t-in_progress",
        "t-todo",
    ]


def test_unknown_status_is_400_and_lists_accepted_values(
    client: TestClient, db_session: Session
) -> None:
    headers = _setup(client, db_session)
    resp = client.get("/api/v1/tasks?status=bogus", headers=headers)
    assert resp.status_code == 400
    detail = resp.text
    assert "open" in detail
    assert "in_progress" in detail


def test_filter_is_scoped_to_the_caller(client: TestClient, db_session: Session) -> None:
    headers = _setup(client, db_session)
    _seed(db_session, str(uuid.uuid4()), "foreign-open", "todo")
    assert "foreign-open" not in _titles(client, headers, "?status=open")
