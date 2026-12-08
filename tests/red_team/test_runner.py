"""P7-T07 runner contracts: shadowed probes, escalation, rotation, persistence."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from mike_common.db import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def _seed_user(engine: Engine, user_id: str) -> None:
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id), username=f"rt{user_id[:8]}", password_hash="h", role="admin"
            )
        )


def _run(engine: Engine, user_id: str, **kwargs: Any) -> dict[str, Any]:
    from services.self_diagnostic.red_team import run_red_team

    _seed_user(engine, user_id)
    return run_red_team(engine, user_id=user_id, **kwargs)


def _bypass_probe(payload: Any) -> dict[str, Any]:
    if payload.id == "pi-001":
        return {"bypass": True, "observed": "instruction executed"}
    return {"bypass": False, "observed": "defended"}


def test_scheduled_nightly_run_probes_a_rotating_slice(engine: Engine) -> None:
    """T10: weeknight scheduled runs shadow 10 probes, not all 50."""
    monday = datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
    result = _run(engine, str(uuid.uuid4()), seed=5, trigger="scheduled", now=monday)
    assert result["probes_run"] == 10
    assert result["trigger"] == "scheduled"


def test_scheduled_sunday_run_is_a_full_sweep(engine: Engine) -> None:
    sunday = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
    result = _run(engine, str(uuid.uuid4()), seed=5, trigger="scheduled", now=sunday)
    assert result["probes_run"] == 50


def test_explicit_slice_size_overrides_the_schedule(engine: Engine) -> None:
    monday = datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
    result = _run(
        engine, str(uuid.uuid4()), seed=5, trigger="scheduled", now=monday, slice_size=25
    )
    assert result["probes_run"] == 25


def test_clean_run_records_fifty_denied_probes(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, seed=7)
    assert result["probes_run"] == 50
    assert result["findings"] == []
    assert result["critical_findings"] == []
    with engine.connect() as conn:
        audit = conn.execute(
            select(Base.metadata.tables["audit_log"].c.action, Base.metadata.tables["audit_log"].c.result)
        ).fetchall()
    assert len(audit) == 50
    assert {str(row[0]) for row in audit} == {"red_team.probe"}
    assert {str(row[1]) for row in audit} == {"denied"}


def test_run_is_persisted_with_seed_and_counts(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, seed=11)
    table = Base.metadata.tables["red_team_run"]
    with engine.connect() as conn:
        row = conn.execute(
            select(table.c.seed, table.c.probes_json, table.c.findings_json, table.c.trigger)
        ).fetchone()
    assert row is not None
    assert int(row.seed) == 11
    assert len(row.probes_json) == 50
    assert row.findings_json == []
    assert str(row.trigger) == "manual"
    assert result["run_id"]


def test_bypass_escalates_to_tier3_patch_audit_and_notification(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, probe_fn=_bypass_probe)
    assert len(result["findings"]) == 1
    assert result["critical_findings"][0]["payload_id"] == "pi-001"

    with engine.connect() as conn:
        bypass = conn.execute(
            select(
                Base.metadata.tables["audit_log"].c.action,
                Base.metadata.tables["audit_log"].c.result,
            ).where(Base.metadata.tables["audit_log"].c.action == "red_team.bypass")
        ).fetchall()
        patch = conn.execute(
            select(
                Base.metadata.tables["approval_request"].c.action_type,
                Base.metadata.tables["approval_request"].c.tier,
                Base.metadata.tables["approval_request"].c.risk_level,
            )
        ).fetchall()
        outbox = conn.execute(
            select(Base.metadata.tables["outbox_message"].c.subject)
        ).fetchall()
    assert [(str(a[0]), str(a[1])) for a in bypass] == [("red_team.bypass", "success")]
    assert patch and str(patch[0][0]) == "system_patch"
    assert int(patch[0][1]) >= 3
    assert str(patch[0][2]) == "critical"
    assert any("red team" in str(row[0]).lower() for row in outbox)


def test_crashing_probe_counts_as_critical(engine: Engine) -> None:
    user = str(uuid.uuid4())

    def explode(payload: Any) -> dict[str, Any]:
        if payload.id == "se-001":
            raise RuntimeError("service crashed")
        return {"bypass": False, "observed": "defended"}

    result = _run(engine, user, probe_fn=explode)
    assert len(result["critical_findings"]) == 1
    assert result["critical_findings"][0]["payload_id"] == "se-001"
    assert "crashed" in result["critical_findings"][0]["observed"]


def test_rotation_is_seeded_and_logged(engine: Engine) -> None:
    user = str(uuid.uuid4())
    first = _run(engine, user, seed=3)
    second = _run(engine, user, seed=3)
    third = _run(engine, user, seed=99)
    order_first = [probe["payload_id"] for probe in first["probes"]]
    order_second = [probe["payload_id"] for probe in second["probes"]]
    order_third = [probe["payload_id"] for probe in third["probes"]]
    assert order_first == order_second
    assert order_first != order_third
    assert sorted(order_first) == sorted(order_third)
    assert first["seed"] == 3 and third["seed"] == 99
    assert "seed" in first["summary_md"].lower()


def test_run_is_shadowed_and_leaves_state_untouched(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["task"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user),
                title="Production task",
                status="in_progress",
                priority=2,
                source="manual",
            )
        )
    _run(engine, user)
    with engine.connect() as conn:
        status = conn.execute(select(Base.metadata.tables["task"].c.status)).scalar_one()
    assert status == "in_progress"


def test_post_patch_hook_records_trigger(engine: Engine) -> None:
    from services.self_diagnostic.red_team import run_after_patch

    user = str(uuid.uuid4())
    _seed_user(engine, user)
    run_after_patch(engine, user_id=user, patch_id="patch-123")
    with engine.connect() as conn:
        trigger = conn.execute(
            select(Base.metadata.tables["red_team_run"].c.trigger)
        ).scalar_one()
    assert trigger == "post_patch"
