"""§3.6/§3.13/§3.14/§3.16 gateway surfaces for the earlier agents.

These are the endpoints the baked n8n workflows call. Each test drives the
route through the automation token (so the allowlist is exercised too) and
checks the durable row it writes.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pygit2
import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from mike_common.security.passwords import hash_password
from services.api_gateway.dependencies import AUTOMATION_HEADER

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy.orm import Session

    from mike_common.security.jwt_manager import JWTManager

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


def _client(
    db_session: Session, jwt_mgr: JWTManager, **kwargs: Any
) -> TestClient:
    from services.api_gateway.main import create_app

    app = create_app(
        db_session_factory=lambda: db_session,
        jwt_manager=jwt_mgr,
        automation_token=AUTOMATION_TOKEN,
        **kwargs,
    )
    return TestClient(app)


@pytest.fixture()
def api_client(db_session: Session, jwt_mgr: JWTManager) -> Iterator[TestClient]:
    with _client(db_session, jwt_mgr) as c:
        yield c


def _jwt(client: TestClient) -> dict[str, str]:
    resp = client.post("/auth/login", json={"username": "owner", "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ── §3.14 agent planner ──────────────────────────────────────────────────────


def test_plan_is_persisted_and_readable(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.post(
        "/api/v1/agent/plan",
        headers=HEADER,
        json={"goal": "Plan a trip to Japan", "max_steps": 5},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "drafting"
    assert len(body["steps"]) == 5
    assert body["steps"][0]["min_approval_tier"] >= 0
    assert body["steps"][0]["step_id"]

    got = api_client.get(
        f"/api/v1/agent/plans/{body['plan_id']}", headers=_jwt(api_client)
    )
    assert got.status_code == 200, got.text
    assert got.json()["plan_id"] == body["plan_id"]
    assert got.json()["steps"] == body["steps"]


def test_unknown_plan_is_404(api_client: TestClient, db_session: Session) -> None:
    _seed_admin(db_session)
    resp = api_client.get(
        f"/api/v1/agent/plans/{uuid.uuid4()}", headers=_jwt(api_client)
    )
    assert resp.status_code == 404


def test_blank_goal_is_refused(api_client: TestClient, db_session: Session) -> None:
    _seed_admin(db_session)
    resp = api_client.post("/api/v1/agent/plan", headers=HEADER, json={"goal": "   "})
    assert resp.status_code == 422


# ── §3.6 builder ─────────────────────────────────────────────────────────────


def test_builder_request_creates_queued_job(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.post(
        "/api/v1/builder/request",
        headers=HEADER,
        json={"command": "build a todo app with a web form", "project_name": "todo"},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "queued"
    assert 0.0 <= body["risk_score"] <= 1.0
    assert set(body["scope_breakdown"]) == {"ports", "volumes", "network"}

    poll = api_client.get(f"/api/v1/builder/jobs/{body['job_id']}", headers=HEADER)
    assert poll.status_code == 200, poll.text
    assert poll.json()["job_id"] == body["job_id"]
    assert poll.json()["status"] == "queued"


def test_unknown_builder_job_is_404(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.get(f"/api/v1/builder/jobs/{uuid.uuid4()}", headers=HEADER)
    assert resp.status_code == 404


# ── §3.13 code review ────────────────────────────────────────────────────────


def _commit(repo_path: Path, files: dict[str, str], message: str) -> str:
    repo = pygit2.Repository(repo_path)
    index = repo.index
    for name, content in files.items():
        (repo_path / name).write_text(content, encoding="utf-8")
        index.add(name)
    index.write()
    tree = index.write_tree(repo)
    author = pygit2.Signature("Mike Test", "mike@example.com")
    try:
        parents = [repo.head.target]
    except (KeyError, pygit2.GitError):
        parents = []
    return str(repo.create_commit("HEAD", author, author, message, tree, parents))


def _init_repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    pygit2.init_repository(path, bare=False)
    _commit(path, {"app.py": "x = 1\n"}, "init")
    _commit(path, {"app.py": "x = 2\n"}, "change")
    return path


def _seed_tool(session: Session, user_id: uuid.UUID, repository_url: str) -> uuid.UUID:
    tool_id = uuid.uuid4()
    session.execute(
        Base.metadata.tables["registered_tool"].insert().values(
            id=tool_id,
            user_id=user_id,
            name=f"tool-{tool_id}",
            project_slug=f"tool-{tool_id.hex[:8]}",
            repository_url=repository_url,
            container_name="mike-tool",
            network="backend",
            status="deployed",
            risk_exposure={},
            volumes_mounted=[],
            ports_exposed=[],
            internet_required=False,
        )
    )
    session.commit()
    return tool_id


def test_code_review_runs_and_persists(
    api_client: TestClient, db_session: Session, tmp_path: Path
) -> None:
    user_id = _seed_admin(db_session)
    repo = _init_repo(tmp_path)
    tool_id = _seed_tool(db_session, user_id, str(repo))
    head = str(pygit2.Repository(str(repo)).head.target)

    resp = api_client.post(
        "/api/v1/code-review/run", headers=HEADER, json={"tool_id": str(tool_id)}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["commit_hash"] == head
    assert body["overall_score"] == 100
    assert body["findings"] == []
    assert "Offline structural review" in body["summary"]
    assert set(body["severity_distribution"]) == {"critical", "high", "medium", "low"}

    row = db_session.execute(
        Base.metadata.tables["code_review"]
        .select()
        .where(Base.metadata.tables["code_review"].c.id == uuid.UUID(body["review_id"]))
    ).fetchone()
    assert row is not None and row.commit_hash == head


def test_code_review_unknown_tool_is_404(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.post(
        "/api/v1/code-review/run", headers=HEADER, json={"tool_id": str(uuid.uuid4())}
    )
    assert resp.status_code == 404


def test_code_review_reviews_staged_builder_output(
    api_client: TestClient, db_session: Session, tmp_path: Path
) -> None:
    """A deployed job's staged files are reviewable without a git checkout."""
    user_id = _seed_admin(db_session)
    tool_id = _seed_tool(db_session, user_id, "http://localhost:5000/registry/tool")
    staging = tmp_path / "staged"
    staging.mkdir()
    (staging / "main.py").write_text("print('hello')\n", encoding="utf-8")
    job_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["builder_job"].insert().values(
            id=job_id,
            user_id=user_id,
            tool_id=tool_id,
            command_text="build it",
            project_name="demo",
            staging_dir=str(staging),
            risk_score=0.1,
            urgency_score=0.1,
            scope_score=0.1,
            scope_breakdown={},
            status="deployed",
            diff_manifest={"main.py": "0" * 64},
        )
    )
    db_session.commit()

    resp = api_client.post(
        "/api/v1/code-review/run",
        headers=HEADER,
        json={"tool_id": str(tool_id), "job_id": str(job_id)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["commit_hash"].startswith("staging-")
    assert "1 changed file" in body["summary"]

    again = api_client.post(
        "/api/v1/code-review/run",
        headers=HEADER,
        json={"tool_id": str(tool_id), "job_id": str(job_id)},
    )
    assert again.status_code == 200, again.text
    assert again.json()["review_id"] == body["review_id"]
    rows = db_session.execute(
        Base.metadata.tables["code_review"].select()
    ).fetchall()
    assert len(rows) == 1


def test_staged_review_digest_tracks_file_contents(
    api_client: TestClient, db_session: Session, tmp_path: Path
) -> None:
    """Editing a staged file must mint a new commit hash, not reuse a review."""
    user_id = _seed_admin(db_session)
    tool_id = _seed_tool(db_session, user_id, "http://localhost:5000/registry/tool")
    staging = tmp_path / "staged"
    staging.mkdir()
    source = staging / "main.py"
    source.write_text("print('one')\n", encoding="utf-8")
    job_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["builder_job"].insert().values(
            id=job_id,
            user_id=user_id,
            tool_id=tool_id,
            command_text="build it",
            project_name="demo",
            staging_dir=str(staging),
            risk_score=0.1,
            urgency_score=0.1,
            scope_score=0.1,
            scope_breakdown={},
            status="deployed",
        )
    )
    db_session.commit()
    payload = {"tool_id": str(tool_id), "job_id": str(job_id)}

    first = api_client.post("/api/v1/code-review/run", headers=HEADER, json=payload)
    assert first.status_code == 200, first.text

    source.write_text("print('two')\nprint('edited')\n", encoding="utf-8")
    second = api_client.post("/api/v1/code-review/run", headers=HEADER, json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["commit_hash"] != first.json()["commit_hash"]
    assert second.json()["review_id"] != first.json()["review_id"]


def test_code_review_without_a_checkout_is_409(
    api_client: TestClient, db_session: Session
) -> None:
    user_id = _seed_admin(db_session)
    tool_id = _seed_tool(db_session, user_id, "http://localhost:5000/missing")
    resp = api_client.post(
        "/api/v1/code-review/run", headers=HEADER, json={"tool_id": str(tool_id)}
    )
    assert resp.status_code == 409
    assert "MIKE_CODE_REVIEW_REPO_ROOT" in resp.json()["detail"]


# ── §3.16 diagnostics ────────────────────────────────────────────────────────


class _Finding:
    def __init__(self, severity: str) -> None:
        self.severity = severity


def test_diagnostic_run_records_and_finalises(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    _seed_admin(db_session)
    client = _client(
        db_session,
        jwt_mgr,
        diagnostic_scan_fn=lambda scanner, targets: [_Finding("low")],
    )
    with client:
        resp = client.post(
            "/api/v1/diagnostic/run",
            headers=HEADER,
            json={
                "trigger": "manual",
                "services": ["services/api_gateway"],
                "scanners": ["bandit"],
            },
        )
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["overall_status"] == "running"

        runs = client.get("/api/v1/diagnostic/runs", headers=_jwt(client))
        assert runs.status_code == 200, runs.text
        final = runs.json()[0]
        assert final["id"] == body["id"]
        assert final["total_findings"] == 1
        assert final["overall_status"] == "warn"
        assert final["scanners_run"] == ["bandit"]
        assert final["completed_at"] is not None


def test_diagnostic_missing_scanner_is_not_a_failure(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    """An absent scanner binary is an environment gap, not a nightly fail."""
    _seed_admin(db_session)

    def _missing(scanner: str, targets: list[str]) -> list[_Finding]:
        raise FileNotFoundError(f"{scanner} is not installed")

    client = _client(db_session, jwt_mgr, diagnostic_scan_fn=_missing)
    with client:
        resp = client.post(
            "/api/v1/diagnostic/run",
            headers=HEADER,
            json={"trigger": "scheduled", "scanners": ["bandit", "pylint"]},
        )
        assert resp.status_code == 202, resp.text
        runs = client.get("/api/v1/diagnostic/runs", headers=_jwt(client))
        final = runs.json()[0]
        assert final["overall_status"] == "warn"
        assert final["scanners_run"] == []
        assert final["total_findings"] == 0
        assert final["completed_at"] is not None


def test_diagnostic_rejects_unknown_scanner(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.post(
        "/api/v1/diagnostic/run",
        headers=HEADER,
        json={"scanners": ["not-a-scanner"]},
    )
    assert resp.status_code == 422


def test_builder_jobs_list_filters_by_status(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    for name in ("one", "two"):
        created = api_client.post(
            "/api/v1/builder/request",
            headers=HEADER,
            json={"command": f"build {name}", "project_name": name},
        )
        assert created.status_code == 202, created.text

    listed = api_client.get("/api/v1/builder/jobs?status=queued", headers=HEADER)
    assert listed.status_code == 200, listed.text
    jobs = listed.json()
    assert {job["project_name"] for job in jobs} >= {"one", "two"}
    assert all(job["status"] == "queued" for job in jobs)
    assert all(job["job_id"] and job["staging_dir"] for job in jobs)

    deployed = api_client.get("/api/v1/builder/jobs?status=deployed", headers=HEADER)
    assert deployed.status_code == 200, deployed.text
    assert deployed.json() == []


def test_unknown_diagnostic_run_is_404(
    api_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = api_client.get(
        f"/api/v1/diagnostic/runs/{uuid.uuid4()}", headers=_jwt(api_client)
    )
    assert resp.status_code == 404
