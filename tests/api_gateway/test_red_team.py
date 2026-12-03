"""P7-T07 gateway surface: manual red-team run (human triggered only)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def test_red_team_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/v1/diagnostic/red-team/run")
    assert resp.status_code in (401, 403), resp.text


def test_red_team_run_returns_counts(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/diagnostic/red-team/run", headers=get_auth_header(client), json={"seed": 5}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"]
    assert body["probes_run"] == 50
    assert body["seed"] == 5
    assert "seed" in body["summary_md"].lower()
