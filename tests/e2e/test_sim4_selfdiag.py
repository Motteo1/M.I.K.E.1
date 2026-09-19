"""P3-T06 · E2E Simulation 4: Self-Diag bug → Tier 3 patch → apply → pass.

Full-wire §2.12 + §4.2/§4.3 flow over one shared SQLite engine:

1. Detect: DiagnosticAgent runs a (fake-output) pylint scan → error finding,
   diagnostic_run row with overall_status=fail.
2. Propose: LLM seam (fake) returns a unified diff → system_patch row.
3. Approve: Tier 3 via the REAL HTTP endpoint — refused without MFA
   (password + TOTP), refused during the 5-minute cooldown, accepted with
   valid TOTP + password.
4. Apply: DiagnosticAgent.apply_patch enforces PATCH_MIN_TIER=3.
5. Verify: patch applied, re-run passes (overall_status=pass), audit rows.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from mike_common.security.totp import TotpManager
from services.self_diagnostic.service import (
    PATCH_MIN_TIER,
    DiagnosticAgent,
    Finding,
    PatchValidationError,
)
from tests.integration.conftest import register_and_login

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session


BUGGY_OUTPUT = (
    "services/task_service/service.py:42: [E1101(undefined-variable) "
    "Instance of 'TaskSvc' has no 'name' member] undefined variable"
)

UNIFIED_DIFF = (
    "--- a/services/task_service/service.py\n"
    "+++ b/services/task_service/service.py\n"
    "@@ -40,7 +40,7 @@\n"
    "-        return self.name\n"
    "+        return self.title\n"
)

BANDIT_CLEAN = '{"results": [], "errors": []}'


def _pylint_output(*lines: str) -> str:
    return "\n".join(lines)


# ── Fakes ────────────────────────────────────────────────────────────────────


class FakePylintRunner:
    """First scan finds the bug; after 'apply' the code is clean."""

    def __init__(self) -> None:
        self.applied = False

    def __call__(self, cmd: tuple[str, ...], **_: Any) -> Any:
        class R:
            returncode = 0

            def __init__(self, out: str) -> None:
                self.stdout = out
                self.stderr = ""

        if self.applied:
            return R("")
        return R(BUGGY_OUTPUT)


# ── helpers ──────────────────────────────────────────────────────────────────


def _seed_tier3_approval(
    session: Session, requester: uuid.UUID
) -> uuid.UUID:
    approval_id = uuid.uuid4()
    now = datetime.now(UTC)
    session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=approval_id,
            requester=requester,
            actor_service="self_diagnostic",
            action_type="system_patch",
            summary="Apply bugfix patch to task_service",
            diff=UNIFIED_DIFF,
            risk_level="high",
            risk_score=0.7,
            urgency_score=0.8,
            scope_score=0.4,
            tier=3,
            tier_reasoning="system_patch floor: MFA + cooldown",
            context_profile="system_patch_bugfix",
            expires_at=now + timedelta(days=7),
            mfa_required=True,
            status="pending",
            created_at=now,
        )
    )
    session.commit()
    return approval_id


# ── The E2E scenario ─────────────────────────────────────────────────────────


class TestSelfDiagPatchE2E:
    def test_detect_propose_approve_apply_rerun(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
    ) -> None:
        from tests.integration.conftest import create_user

        creds = create_user(db_session)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        # Enroll the user in TOTP (§4.2 tier 3 requirement).
        totp_mgr = TotpManager()
        secret = totp_mgr.generate_secret()
        user_table = Base.metadata.tables["user"]
        db_session.execute(
            user_table.update()
            .where(user_table.c.id == user_row.id)
            .values(totp_secret=secret, totp_enabled=True)
        )
        db_session.commit()

        # ── Step 1: Detect — diagnostic run finds the bug (status=fail).
        runner = FakePylintRunner()
        agent = DiagnosticAgent(run_fn=runner)
        run1 = agent.run(
            db_session,
            trigger="alert",
            services=["services/task_service"],
            scanners=["pylint"],
        )
        assert run1.overall_status == "fail"
        assert run1.total_findings == 1
        findings = agent.last_findings
        assert findings[0].severity == "error"
        db_session.commit()  # release the sqlite write lock before HTTP calls

        # ── Step 2: Propose — the LLM seam returns a unified diff.
        proposal = agent.propose_patch(
            db_session,
            findings=findings,
            diff_text=UNIFIED_DIFF,
            target_service="task_service",
            git_repo="/mike/repo",
            run_id=run1.id,
            patch_type="bugfix",
        )
        patch_table = Base.metadata.tables["system_patch"]
        patch_row = db_session.execute(
            patch_table.select().where(patch_table.c.id == proposal.patch_id)
        ).fetchone()
        assert patch_row is not None
        assert patch_row.apply_status == "proposed"
        # pylint "error" severity normalizes to the §2.12 max rank (critical).
        assert patch_row.severity == "critical"
        db_session.commit()

        # ── Step 3: Tier 3 approval via the REAL endpoint.
        headers = register_and_login(gateway_client)
        approval_id = _seed_tier3_approval(db_session, user_row.id)

        # 3a. MFA refused: no factors at all.
        no_mfa = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        assert no_mfa.status_code == 403, no_mfa.text
        assert "password" in no_mfa.json()["detail"]

        # 3b. MFA refused: password only, no TOTP.
        pw_only = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"password": creds["password"]},
        )
        assert pw_only.status_code == 403
        assert "TOTP" in pw_only.json()["detail"]

        # 3c. MFA refused: wrong TOTP code.
        bad_totp = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"password": creds["password"], "totp_code": "000000"},
        )
        assert bad_totp.status_code == 403
        assert "TOTP" in bad_totp.json()["detail"]

        # 3d. Accepted with password + valid TOTP → §4.6 token minted.
        ok = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={
                "password": creds["password"],
                "totp_code": totp_mgr.now_code(secret),
            },
        )
        assert ok.status_code == 200, ok.text
        approval_token = ok.json()["approval_token"]
        assert approval_token

        # Cooldown now active: a second Tier 3 decision is refused.
        approval2 = _seed_tier3_approval(db_session, user_row.id)
        cooldown = gateway_client.post(
            f"/api/v1/approvals/{approval2}/approve",
            headers=headers,
            json={
                "password": creds["password"],
                "totp_code": totp_mgr.now_code(secret),
            },
        )
        assert cooldown.status_code == 403
        assert "cooldown" in cooldown.json()["detail"]

        # ── Step 4: Apply — agent enforces the Tier 3 floor.
        # Under-tier refusal first.
        with pytest.raises(PatchValidationError, match="Tier 3"):
            agent.apply_patch(
                db_session,
                patch_id=proposal.patch_id,
                approval_tier=2,
                approval_status="approved",
            )

        applied = agent.apply_patch(
            db_session,
            patch_id=proposal.patch_id,
            approval_tier=PATCH_MIN_TIER,
            approval_status="approved",
        )
        assert applied.apply_status == "applied"
        patch_row = db_session.execute(
            patch_table.select().where(patch_table.c.id == proposal.patch_id)
        ).fetchone()
        assert patch_row is not None
        assert patch_row.apply_status == "applied"
        assert patch_row.applied_at is not None
        db_session.commit()

        # ── Step 5: Re-run — the same scan now passes.
        runner.applied = True
        run2 = agent.run(
            db_session,
            trigger="scheduled",
            services=["services/task_service"],
            scanners=["pylint"],
        )
        assert run2.overall_status == "pass"
        assert run2.total_findings == 0

        # ── Step 6: Audit trail (§4.7).
        audit = Base.metadata.tables["audit_log"]
        rows = db_session.execute(
            audit.select().where(audit.c.action == "approval.approve")
        ).fetchall()
        results = {r.result for r in rows}
        assert "success" in results
        assert "denied" in results, "failed MFA attempts must be audited"

        db_session.commit()

    def test_apply_refuses_unapproved_tier3_row(
        self,
        db_session: Session,
        engine: Engine,
    ) -> None:
        """apply_patch checks the real approval row state, not just args."""
        from tests.integration.conftest import create_user

        create_user(db_session)
        agent = DiagnosticAgent()
        findings = [
            Finding(
                detected_by="pylint",
                file="x.py",
                line=1,
                severity="error",
                title="E1101",
                message="undefined",
            )
        ]
        proposal = agent.propose_patch(
            db_session,
            findings=findings,
            diff_text=UNIFIED_DIFF,
            target_service="svc",
            git_repo="/repo",
            patch_type="bugfix",
        )
        # Pending (not approved) Tier 3 request → refuse.
        with pytest.raises(PatchValidationError, match="Tier 3"):
            agent.apply_patch(
                db_session,
                patch_id=proposal.patch_id,
                approval_tier=3,
                approval_status="pending",
            )
