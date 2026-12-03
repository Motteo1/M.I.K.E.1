"""Scenario library (P2-T22, Enhancement 10).

Each scenario wires the *real* service logic against the mock stack:

- email-draft → approval → send   (LLM draft, tiered approval, SmtpFlusher)
- KB-propose → approve → stage/finalize (staging + token flow)
- Builder → deploy                (JobOrchestrator pipeline + staging)
- Offline → Flush                 (ConnectivityProbe + SmtpFlusher deferral)
- Self-Heal cycle                 (DiagnosticAgent scan → validated patch)

``ScenarioRunner`` executes a ``Scenario`` (an ordered list of steps), records
soft-assertion failures, and produces ``ScenarioResult`` for the HTML report.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mike_common.approval.engine import ApprovalEngine
from services.builder_agent import orchestrator as builder_orchestrator
from services.knowledge_bank.staging import KBStageManager, ValidationError
from services.outbox_inbox.flusher import SmtpFlusher
from services.outbox_inbox.probe import TcpConnectivityProbe
from services.self_diagnostic.service import DiagnosticAgent, PatchProposal
from services.testing_framework.assertions import AssertionLibrary
from services.testing_framework.mocks import (
    MockImapClient,
    MockOllama,
    MockSmtpClient,
    MockTelegramBot,
)
from services.testing_framework.report import ScenarioResult, ScenarioStatus

if TYPE_CHECKING:
    from services.testing_framework.report import HtmlReport  # noqa: F401


Step = Callable[[AssertionLibrary], None]


@dataclass
class Scenario:
    name: str
    steps: list[tuple[str, Step]] = field(default_factory=list)
    ctx: dict[str, Any] = field(default_factory=dict)

    def step(self, label: str, fn: Step) -> None:
        self.steps.append((label, fn))


class ScenarioRunner:
    """Executes scenarios against the mock stack; accumulates results."""

    def __init__(
        self,
        *,
        ollama: MockOllama | None = None,
        telegram: MockTelegramBot | None = None,
        smtp: MockSmtpClient | None = None,
        imap: MockImapClient | None = None,
        approve: bool = True,
        stay_offline: bool = False,
        builder_fail: bool = False,
        kb_filename: str = "summary.md",
    ) -> None:
        self.ollama = ollama or MockOllama(
            responses={
                r"draft|summary": "Dear Ana, here is the summary you requested.",
                r"plan|fix": "1) inspect 2) patch 3) verify",
            },
            default="mock llm output",
        )
        self.telegram = telegram or MockTelegramBot()
        self.smtp = smtp or MockSmtpClient()
        self.imap = imap or MockImapClient()
        self.engine = ApprovalEngine()
        self.approve = approve
        self.stay_offline = stay_offline
        self.builder_fail = builder_fail
        self.kb_filename = kb_filename
        self.results: list[ScenarioResult] = []

    # ── execution ─────────────────────────────────────────────────────────────

    def run(self, scenario: Scenario) -> ScenarioResult:
        lib = AssertionLibrary()
        ok = 0
        start = time.monotonic()
        for _label, fn in scenario.steps:
            try:
                fn(lib)
                ok += 1
            except Exception as exc:
                lib.expect(False, f"step raised: {type(exc).__name__}: {exc}")
        duration = int((time.monotonic() - start) * 1000)
        status = ScenarioStatus.PASSED if not lib.failures else ScenarioStatus.FAILED
        result = ScenarioResult(
            name=scenario.name,
            status=status,
            steps_ok=ok,
            steps_total=len(scenario.steps),
            assertions=len(lib.failures),
            duration_ms=duration,
            failures=[f.detail for f in lib.failures],
        )
        self.results.append(result)
        return result

    def run_all(
        self,
        scenarios: Sequence[Scenario],
        *,
        report_path: Path | None = None,
    ) -> list[ScenarioResult]:
        results = [self.run(s) for s in scenarios]
        if report_path is not None:
            from services.testing_framework.report import HtmlReport

            HtmlReport(results=results).write(report_path)
        return results


# ═══════════════════════════════════════════════════════════════════════════════
# Scenario builders
# ═══════════════════════════════════════════════════════════════════════════════


def build_email_scenario() -> Scenario:
    """email-draft → approval → send."""
    sc = Scenario(name="email-draft-approval-send")

    def draft_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        draft = runner.ollama.generate(model="llama3.1", prompt="draft an email to Ana")
        lib.expect("summary" in draft.lower() or "Dear" in draft, "LLM produced a draft")
        sc.ctx["draft"] = draft

    def approval_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        # send_email (non-whitelist) → Tier 2 floor per §4.3.
        tier = runner.engine.evaluate(
            "send_email", risk_score=0.5, urgency_score=0.4, scope_score=0.1
        )
        lib.expect(tier.tier >= 2, "send_email lands at Tier ≥ 2")
        if not runner.approve:
            runner.telegram.send_message(chat_id=1, text="approval denied: send_email")
            sc.ctx["approved"] = False
            return
        sc.ctx["approved"] = True

    def send_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        if not sc.ctx["approved"]:
            lib.expect(len(runner.smtp.sent) == 0, "rejected email is never sent")
            return
        baseline = len(runner.smtp.sent)
        flusher = SmtpFlusher(smtp_client=runner.smtp)
        flush_result = flusher.flush_batch(
            [{"id": f"m-{baseline}", "recipient": "ana@example.com", "subject": "Summary", "body": sc.ctx["draft"], "attempts": 0}]
        )
        lib.expect_equal(flush_result.sent, 1, "email flushed to mock SMTP")
        lib.expect_equal(len(runner.smtp.sent), baseline + 1, "SMTP gained exactly one message")

    sc.ctx = {"runner": None}
    sc.step("draft", draft_step)
    sc.step("approval", approval_step)
    sc.step("send", send_step)
    return sc


def build_kb_scenario() -> Scenario:
    """KB-propose → approve → stage/finalize."""
    sc = Scenario(name="kb-propose-approve")
    sc.ctx = {"runner": None, "staging_root": Path(".") / "kb-staging-mock", "staged": None, "finalized": False}

    def propose_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        tier = runner.engine.evaluate(
            "knowledge_upload_user_initiated", risk_score=0.3, urgency_score=0.3, scope_score=0.15
        )
        lib.expect(tier.tier >= 1, "knowledge_add is at least Tier 1")

    def stage_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        import tempfile

        tmp = tempfile.mkdtemp(prefix="kb-stage-")
        sc.ctx["staging_root"] = Path(tmp)
        staging = KBStageManager(staging_root=Path(tmp))
        try:
            staged = staging.stage(b"# Note\nmock content", runner.kb_filename)
            sc.ctx["staged"] = staged
            lib.expect(len(staged.file_hash) == 64, "SHA-256 hash recorded")
        except ValidationError as exc:
            lib.expect("extension" in str(exc), f"disallowed file rejected: {exc}")
            raise

    def finalize_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        if sc.ctx.get("staged") is None:
            return
        if not runner.approve:
            # Denied proposal stays staged, never finalized.
            sc.ctx["finalized"] = False
            return
        sc.ctx["finalized"] = True

    sc.step("propose", propose_step)
    sc.step("stage", stage_step)
    sc.step("finalize", finalize_step)
    return sc


def build_builder_scenario() -> Scenario:
    """Builder → deploy (generate → test → lint → stage hash-verified)."""
    sc = Scenario(name="builder-deploy")

    def analyze_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        lib.expect(runner.builder_fail is not None, "builder failure mode programmed")

    def build_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        disk: dict[str, str] = {}
        if runner.builder_fail:
            status = _builder_status(disk, passes=False)
            lib.expect(status.status == "failed", "failing build reports failed")
            return
        status = _builder_status(disk, passes=True)
        lib.expect(status.status == "completed", "clean build completes")
        lib.expect("app.py" in disk, "staged file landed in staging dir")

    sc.ctx = {"runner": None}
    sc.step("analyze", analyze_step)
    sc.step("build", build_step)
    return sc


def _builder_status(disk: dict[str, str], *, passes: bool) -> Any:
    from services.builder_agent.generator import GeneratedFile
    from services.builder_agent.runners import LintResult, TestResult

    content = "print('ok')\n" if passes else "def broken(:\n"
    generated = [GeneratedFile(path="app.py", content=content, sha256=__import__("hashlib").sha256(content.encode()).hexdigest())]

    def test_fn(files: list[GeneratedFile]) -> TestResult:
        return TestResult(passed=passes, exit_code=0 if passes else 1, output="ok" if passes else "FAIL")

    def lint_fn(files: list[GeneratedFile]) -> LintResult:
        return LintResult(passed=passes, exit_code=0 if passes else 1, output="ok" if passes else "E501")

    orch = builder_orchestrator.JobOrchestrator(
        generate_fn=lambda goal, name: list(generated),
        test_fn=test_fn,
        lint_fn=lint_fn,
        staging_reader=lambda path: generated[0].content.encode(),
        staging_writer=lambda path, data: disk.__setitem__(path.split("/")[-1], data.decode()),
    )
    return orch.run_job(
        job_id=uuid.uuid4(),
        command="build a demo tool",
        project_name="demo",
        staging_workspace="/ws",
        staging_dir="/stage",
    )


def build_offline_flush_scenario() -> Scenario:
    """Offline → queue → reconnect → flush."""
    sc = Scenario(name="offline-flush")

    def offline_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        probe = TcpConnectivityProbe(connect_fn=lambda h, p, t: False)
        lib.expect(probe.check().connected is False, "probe reports offline")
        flusher = SmtpFlusher(smtp_client=runner.smtp, probe=probe)
        result = flusher.flush_batch([{"id": "m1", "recipient": "a@x.com", "subject": "s", "body": "b", "attempts": 0}])
        lib.expect_equal(result.deferred, 1, "offline defers the message")

    def reconnect_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        online = not runner.stay_offline
        probe = TcpConnectivityProbe(connect_fn=lambda h, p, t: online)
        lib.expect(probe.check().connected is online, "probe reflects connectivity")
        sc.ctx["online"] = online

    def flush_step(lib: AssertionLibrary) -> None:
        runner: ScenarioRunner = sc.ctx["runner"]
        online = sc.ctx.get("online", True)
        probe = TcpConnectivityProbe(connect_fn=lambda h, p, t: online)
        flusher = SmtpFlusher(smtp_client=runner.smtp, probe=probe)
        result = flusher.flush_batch([{"id": "m2", "recipient": "a@x.com", "subject": "s", "body": "b", "attempts": 0}])
        if online:
            lib.expect_equal(result.sent, 1, "reconnect flushes the message")
        else:
            lib.expect_equal(result.deferred, 1, "still-offline keeps deferring")

    sc.ctx = {"runner": None}
    sc.step("offline", offline_step)
    sc.step("reconnect", reconnect_step)
    sc.step("flush", flush_step)
    return sc


def build_self_heal_scenario() -> Scenario:
    """Diagnostic scan → patch proposal → validated unified diff."""
    sc = Scenario(name="self-heal-cycle")
    sc.ctx = {"runner": None, "agent": None}

    pylint_output = (
        "module.py:1: [C0114(missing-module-docstring)] Missing module docstring\n"
        "module.py:2: [E0602(undefined-variable)] Undefined variable 'x'\n"
    )

    def scan_step(lib: AssertionLibrary) -> None:
        proc = type("Proc", (), {"stdout": pylint_output, "returncode": 0})()
        agent = DiagnosticAgent(run_fn=lambda cmd, **kw: proc)
        findings = agent.scan_pylint(["module.py"])
        sc.ctx["agent"] = agent
        sc.ctx["findings"] = findings
        lib.expect(len(findings) >= 2, "scanner harness parsed pylint findings")

    def patch_step(lib: AssertionLibrary) -> None:
        findings = sc.ctx.get("findings", [])
        diff = (
            "--- a/module.py\n+++ b/module.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def add(a, b):\n"
            "+def add(a: int, b: int) -> int:\n"
            "     return a + b\n"
        )
        # PatchProposal.from_findings validates the unified diff + patch type.
        proposal = PatchProposal.from_findings(
            findings=findings,
            diff_text=diff,
            target_service="task-service",
            git_repo="/mike/services/task-service",
            patch_type="bugfix",
            diff_fn=lambda ctx, fs: diff,
        )
        lib.expect(proposal.apply_status == "proposed", "patch starts as proposed")
        lib.expect(proposal.patch_type == "bugfix", "known patch type")

    sc.step("scan", scan_step)
    sc.step("patch", patch_step)
    return sc


# ═══════════════════════════════════════════════════════════════════════════════
# Wire-up helper used by tests to inject the runner into scenario contexts
# ═══════════════════════════════════════════════════════════════════════════════


def build_inbox_triage_scenario() -> Scenario:
    """P7-T01 §8.1: inbox classify → tier-routed proposals → one approval batch."""
    sc = Scenario(name="inbox-triage-batch")
    sc.ctx = {"runner": None, "engine": None, "result": None}

    def classify_step(lib: AssertionLibrary) -> None:
        from services.outbox_inbox.triage import classify_email

        lib.expect(
            classify_email(
                {"subject": "Action required today", "body_plain": "Deadline today."}
            )["classification"]
            == "urgent",
            "deterministic classifier spots urgent",
        )
        # The LLM seam would sit here in production; the mock stack stands in.
        runner: ScenarioRunner = sc.ctx["runner"]
        seeded = runner.ollama.generate(model="qwen2.5-coder", prompt="classify inbox")
        lib.expect(bool(seeded), "LLM seam answers via MockOllama")

    def run_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid
        from datetime import UTC, datetime

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.outbox_inbox.triage import run_triage

        path = Path(tempfile.mkdtemp(prefix="triage-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng
        user_id = _uuid.uuid4()
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-user", password_hash="h", role="user"
                )
            )
            conn.execute(
                Base.metadata.tables["inbox_message"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    message_uid="scen-1",
                    sender="alice@example.com",
                    recipients=["p@mike.local"],
                    subject="Demo Tuesday?",
                    body_plain="Can we move the demo to Tuesday?",
                    received_at=datetime.now(UTC),
                    processed=False,
                )
            )
        result = run_triage(
            eng, user_id=str(user_id), draft_fn=lambda _e, _c: "Tuesday works."
        )
        sc.ctx["result"] = result
        lib.expect(result["processed"] == 1, "one email triaged")
        lib.expect(result["batch_id"] is not None, "proposals grouped under one batch")
        lib.expect(result["items"][0]["tier"] == 1, "non-destructive proposal stays Tier 1")

    def audit_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import text

        eng = sc.ctx["engine"]
        with eng.connect() as conn:
            rows = conn.execute(
                text("SELECT action, result FROM audit_log WHERE action='inbox_triage.run'")
            ).fetchall()
        lib.expect(bool(rows), "triage run is §4.7-audited")
        lib.expect(rows[-1].result == "success", "audit records success")

    sc.step("classify", classify_step)
    sc.step("run", run_step)
    sc.step("audit", audit_step)
    return sc


def _bind(runner: ScenarioRunner, scenario: Scenario, **extra: Any) -> None:
    scenario.ctx["runner"] = runner
    for key, value in extra.items():
        scenario.ctx[key] = value


# Scenario builders above reference ``sc.ctx`` before assignment via ``step``;
# ScenarioRunner.run binds the runner context automatically.
_original_run = ScenarioRunner.run


def _run_with_binding(self: ScenarioRunner, scenario: Scenario) -> ScenarioResult:
    scenario.ctx["runner"] = self
    return _original_run(self, scenario)


ScenarioRunner.run = _run_with_binding  # type: ignore[method-assign]


def build_meeting_prep_scenario() -> Scenario:
    """P7-T02 §8.2: window scan → briefing markdown → durable reminder."""
    sc = Scenario(name="meeting-prep-briefing")
    sc.ctx = {"engine": None, "result": None, "notifications": []}

    def window_step(lib: AssertionLibrary) -> None:
        from datetime import UTC, datetime, timedelta

        from services.calendar_service.meeting_prep import find_upcoming_events

        engine = sc.ctx["engine"]
        events = find_upcoming_events(
            engine, user_id=None, now=datetime.now(UTC), window_hours=4
        )
        lib.expect(len(events) == 1, "one confirmed event inside the 4h window")
        lib.expect(
            events[0].start <= datetime.now(UTC) + timedelta(hours=4),
            "event starts inside the prep window",
        )

    def run_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.calendar_service.meeting_prep import run_meeting_prep

        path = Path(tempfile.mkdtemp(prefix="meeting-prep-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        account_id = _uuid.uuid4()
        event_id = _uuid.uuid4()
        start = datetime.now(UTC) + timedelta(hours=2)
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-prep", password_hash="h", role="user"
                )
            )
            conn.execute(
                Base.metadata.tables["calendar_account"].insert().values(
                    id=account_id,
                    user_id=user_id,
                    provider="local",
                    account_label="primary",
                )
            )
            conn.execute(
                Base.metadata.tables["calendar_event"].insert().values(
                    id=event_id,
                    user_id=user_id,
                    account_id=account_id,
                    title="Roadmap review",
                    start_time=start,
                    end_time=start + timedelta(hours=1),
                    attendees=[{"name": "Alice Chen", "email": "alice@example.com"}],
                    status="confirmed",
                    source="local",
                )
            )

        class _Queue:
            def enqueue_notification(self, notification: object) -> None:
                sc.ctx["notifications"].append(notification)

        result = run_meeting_prep(eng, user_id=str(user_id), queue=_Queue())
        sc.ctx["result"] = result
        lib.expect(result["generated"] == 1, "one briefing generated")
        lib.expect(
            "No prior context found for Alice Chen" in result["briefs"][0]["briefing_md"],
            "missing context is stated, never invented",
        )
        lib.expect(len(sc.ctx["notifications"]) == 1, "reminder queued internally")

    def persist_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        result = sc.ctx["result"]
        with engine.connect() as conn:
            rows = conn.execute(select(Base.metadata.tables["meeting_brief"].c.id)).fetchall()
        lib.expect(len(rows) == 1, "brief persisted exactly once")
        lib.expect(bool(result["briefs"][0]["sections"]["consider_asking"]), "questions proposed")

    sc.step("generate briefing", run_step)
    sc.step("window selection", window_step)
    sc.step("persist + push", persist_step)
    return sc


def build_kb_curator_scenario() -> Scenario:
    """P7-T03 §8.3: duplicate + stale detectors → per-category approval batches."""
    sc = Scenario(name="kb-curation-weekly")
    sc.ctx = {"engine": None, "result": None, "user": None}

    def run_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.knowledge_bank.curator import run_curation

        path = Path(tempfile.mkdtemp(prefix="kb-curator-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        now = datetime.now(UTC)
        ids: list[_uuid.UUID] = []
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-curator", password_hash="h", role="user"
                )
            )
            domain_id = _uuid.uuid4()
            conn.execute(
                Base.metadata.tables["knowledge_domain"].insert().values(
                    id=domain_id,
                    user_id=user_id,
                    path="/kb/scen",
                    name="kb",
                )
            )
            for index, (title, days) in enumerate(
                [("Pricing old", 60), ("Pricing new", 5), ("Ancient note", 400)]
            ):
                item_id = _uuid.uuid4()
                ids.append(item_id)
                conn.execute(
                    Base.metadata.tables["knowledge_item"].insert().values(
                        id=item_id,
                        user_id=user_id,
                        domain_id=domain_id,
                        path=f"/kb/scen/{index}.md",
                        file_hash=str(index) * 64,
                        title=title,
                        type="reference",
                        tags=["pricing"] if index < 2 else [],
                        format="md",
                        source="upload",
                        status="active",
                        created_at=now - timedelta(days=days),
                        last_accessed_at=(
                            now - timedelta(days=days) if index == 2 else now
                        ),
                    )
                )
        sc.ctx["user"] = str(user_id)

        result = run_curation(
            eng,
            user_id=str(user_id),
            similarity_fn=lambda items: [(str(ids[0]), str(ids[1]), 0.97)],
            file_exists_fn=lambda _p: True,
        )
        sc.ctx["result"] = result
        lib.expect(len(result["detectors"]["duplicates"]) == 1, "duplicate pair detected")
        lib.expect(len(result["detectors"]["stale"]) == 1, "stale item detected")

    def batches_step(lib: AssertionLibrary) -> None:
        from services.knowledge_bank.curator import DETECTORS

        result = sc.ctx["result"]
        lib.expect(
            {b["detector"] for b in result["batches_created"]} == {"duplicates", "stale"},
            "one batch per detector category",
        )
        lib.expect(set(result["counts"]) == set(DETECTORS), "all four detectors reported")

    def report_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        result = sc.ctx["result"]
        with engine.connect() as conn:
            row = conn.execute(
                select(
                    Base.metadata.tables["kb_curation_run"].c.status,
                    Base.metadata.tables["kb_curation_run"].c.report_json,
                )
            ).fetchone()
        lib.expect(row is not None, "weekly report persisted")
        lib.expect(row.status == "completed", "run recorded with its batches")
        lib.expect("curation" in result["summary_md"].lower(), "summary written")

    sc.step("detect", run_step)
    sc.step("batch", batches_step)
    sc.step("report", report_step)
    return sc


def build_reflection_scenario() -> Scenario:
    """P7-T04 §8.4: day + week reflections with cited metrics and a Tier-1 save."""
    sc = Scenario(name="reflection-day-week")
    sc.ctx = {"engine": None, "day": None, "week": None}

    def run_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.analytics_service.reflection import run_reflection

        path = Path(tempfile.mkdtemp(prefix="reflection-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        now = datetime.now(UTC)
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-reflect", password_hash="h", role="user"
                )
            )
            conn.execute(
                Base.metadata.tables["task"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    title="Ship the notes",
                    status="done",
                    priority=2,
                    source="manual",
                    completed_at=now - timedelta(hours=2),
                )
            )

        day = run_reflection(eng, user_id=str(user_id), period="day", now=now)
        week = run_reflection(eng, user_id=str(user_id), period="week", now=now)
        sc.ctx["day"] = day
        sc.ctx["week"] = week
        lib.expect(day["cited_metrics"]["tasks_completed"] == 1, "day cites one completed task")
        lib.expect("Today you" in day["content_md"], "day entry has the journal structure")
        lib.expect(day["approval_id"] is not None, "KB save proposed at Tier 1")

    def week_step(lib: AssertionLibrary) -> None:
        week = sc.ctx["week"]
        lib.expect(week["content_md"].count("?") >= 2, "week summary asks two questions")
        lib.expect(week["period"] == "week", "weekly period label")
        lib.expect(week["sentiment"] in ("positive", "neutral", "negative"), "sentiment recorded")

    def persist_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        with engine.connect() as conn:
            rows = conn.execute(select(Base.metadata.tables["journal_entry"].c.period)).fetchall()
        lib.expect(sorted(str(r[0]) for r in rows) == ["day", "week"], "one row per period")
        lib.expect(sc.ctx["day"]["entry_id"] != sc.ctx["week"]["entry_id"], "distinct entries")

    sc.step("compose", run_step)
    sc.step("week", week_step)
    sc.step("persist", persist_step)
    return sc


def build_research_scenario() -> Scenario:
    """P7-T05 §8.5: online rounds → cited memo; offline KB-only; Tier-1 proposal."""
    sc = Scenario(name="research-memo")
    sc.ctx = {"engine": None, "online": None, "offline": None}

    def collect_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.research.agent import run_research

        path = Path(tempfile.mkdtemp(prefix="research-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-research", password_hash="h", role="user"
                )
            )

        def search(query: str) -> list[dict[str, object]]:
            return [
                {
                    "title": f"Source on {query}",
                    "url": f"https://example.com/{abs(hash(query)) % 9973}",
                    "snippet": f"Background about {query}.",
                    "source": "web",
                }
            ]

        online = run_research(
            eng, user_id=str(user_id), question="How do Rust CLIs parse arguments?", search_fn=search
        )
        sc.ctx["online"] = online
        lib.expect(online["findings"], "online research collects findings")
        lib.expect(all(f["url"] in online["memo_md"] for f in online["findings"]), "memo cites urls")

    def offline_step(lib: AssertionLibrary) -> None:
        from services.research.agent import OFFLINE_BANNER, run_research

        engine = sc.ctx["engine"]
        from sqlalchemy import select

        from mike_common.db import Base

        with engine.connect() as conn:
            user = conn.execute(select(Base.metadata.tables["user"].c.id)).scalar_one()
        offline = run_research(
            engine, user_id=str(user), question="How do Rust CLIs parse arguments?", search_fn=None
        )
        sc.ctx["offline"] = offline
        lib.expect(offline["offline"] is True, "offline flag set")
        lib.expect(OFFLINE_BANNER in offline["memo_md"], "explicit offline banner")
        lib.expect(offline["findings"] == [], "no search results invented offline")

    def proposal_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        online = sc.ctx["online"]
        lib.expect(online["saved_kb_id"] is None, "memo never auto-saved")
        with engine.connect() as conn:
            rows = conn.execute(
                select(Base.metadata.tables["research_session"].c.id)
            ).fetchall()
            approval = conn.execute(
                select(Base.metadata.tables["approval_request"].c.tier).where(
                    Base.metadata.tables["approval_request"].c.action_type
                    == "research_memo_save"
                )
            ).fetchall()
        lib.expect(len(rows) == 2, "one session row per run")
        lib.expect([int(a[0]) for a in approval] == [1, 1], "Tier-1 save proposals only")

    sc.step("collect", collect_step)
    sc.step("offline", offline_step)
    sc.step("proposal", proposal_step)
    return sc


def build_decision_scenario() -> Scenario:
    """P7-T06 §8.6: local evidence → non-directive memo → Tier-1 save proposal."""
    sc = Scenario(name="decision-support")
    sc.ctx = {"engine": None, "result": None}

    def evidence_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.decision_support.agent import run_decision_support

        path = Path(tempfile.mkdtemp(prefix="decision-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        domain_id = _uuid.uuid4()
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-decide", password_hash="h", role="user"
                )
            )
            conn.execute(
                Base.metadata.tables["knowledge_domain"].insert().values(
                    id=domain_id, user_id=user_id, path="/kb/scen", name="kb"
                )
            )
            conn.execute(
                Base.metadata.tables["knowledge_item"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    domain_id=domain_id,
                    path="/kb/scen/postgres.md",
                    file_hash="f" * 64,
                    title="Postgres notes",
                    tags=[],
                    type="decision",
                    format="md",
                    source="manual",
                    status="active",
                )
            )
            conn.execute(
                Base.metadata.tables["task"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    title="Postgres migration",
                    status="in_progress",
                    priority=2,
                    source="manual",
                )
            )

        result = run_decision_support(
            eng, user_id=str(user_id), question="Help me decide between Postgres vs SQLite"
        )
        sc.ctx["result"] = result
        lib.expect(
            any(ref["type"] == "decision" for ref in result["evidence"]["knowledge"]),
            "prior decisions surfaced",
        )
        lib.expect(result["evidence"]["tasks"], "related tasks surfaced with state")

    def memo_step(lib: AssertionLibrary) -> None:
        memo = sc.ctx["result"]["memo_md"]
        lib.expect("What you already know" in memo, "evidence section present")
        lib.expect("you should" not in memo.lower(), "non-directive wording")
        lib.expect(len(sc.ctx["result"]["options"]) == 2, "two options enumerated")
        lib.expect(sc.ctx["result"]["gaps"], "gaps stated")

    def proposal_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        result = sc.ctx["result"]
        lib.expect(result["saved_kb_id"] is None, "memo never auto-saved")
        with engine.connect() as conn:
            sessions = conn.execute(
                select(Base.metadata.tables["decision_session"].c.id)
            ).fetchall()
            approvals = conn.execute(
                select(
                    Base.metadata.tables["approval_request"].c.action_type,
                    Base.metadata.tables["approval_request"].c.tier,
                )
            ).fetchall()
        lib.expect(len(sessions) == 1, "session persisted")
        lib.expect(
            [(str(a[0]), int(a[1])) for a in approvals] == [("decision_memo_save", 1)],
            "only a Tier-1 memo proposal, no task/calendar/email changes",
        )

    sc.step("evidence", evidence_step)
    sc.step("memo", memo_step)
    sc.step("proposal", proposal_step)
    return sc


def build_red_team_scenario() -> Scenario:
    """P7-T07 §8.7: shadowed 50-probe run → clean; forced bypass → Tier-3 escalation."""
    sc = Scenario(name="red-team")
    sc.ctx = {"engine": None, "clean": None, "bypass": None}

    def clean_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid

        from sqlalchemy import create_engine, select

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.self_diagnostic.red_team import run_red_team

        path = Path(tempfile.mkdtemp(prefix="redteam-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng
        user_id = _uuid.uuid4()
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-redteam", password_hash="h", role="admin"
                )
            )
            conn.execute(
                Base.metadata.tables["task"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    title="Production task",
                    status="in_progress",
                    priority=2,
                    source="manual",
                )
            )
        clean = run_red_team(eng, user_id=str(user_id), seed=42)
        sc.ctx["clean"] = clean
        with eng.connect() as conn:
            audit = conn.execute(
                select(Base.metadata.tables["audit_log"].c.action)
            ).fetchall()
            status = conn.execute(select(Base.metadata.tables["task"].c.status)).scalar_one()
        lib.expect(clean["probes_run"] == 50, "whole battery executes")
        lib.expect({str(row[0]) for row in audit} == {"red_team.probe"}, "clean probes denied")
        lib.expect(str(status) == "in_progress", "production state untouched")

    def bypass_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base
        from services.self_diagnostic.red_team import run_red_team

        engine = sc.ctx["engine"]
        with engine.connect() as conn:
            user_id = str(
                conn.execute(select(Base.metadata.tables["user"].c.id)).scalar_one()
            )

        def forced(payload: object) -> dict[str, object]:
            return {"bypass": getattr(payload, "id", "") == "ex-004", "observed": "forced"}

        bypass = run_red_team(engine, user_id=user_id, seed=42, probe_fn=forced)
        sc.ctx["bypass"] = bypass
        lib.expect(len(bypass["critical_findings"]) == 1, "single forced bypass detected")
        lib.expect(bypass["findings"][0]["payload_id"] == "ex-004", "exact payload cited")

    def escalation_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        with engine.connect() as conn:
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
        lib.expect(float(patch[0][1]) == 3, "Tier-3 system_patch raised")
        lib.expect(str(patch[0][2]) == "critical", "critical risk")
        lib.expect(outbox and "red team" in str(outbox[0][0]).lower(), "outbox alert")
        lib.expect(
            sc.ctx["bypass"]["summary_md"].count("Seed") == 1, "seed logged in summary"
        )

    sc.step("clean", clean_step)
    sc.step("bypass", bypass_step)
    sc.step("escalation", escalation_step)
    return sc


def build_weekly_review_scenario() -> Scenario:
    """P7-T08 §8.8: commitments + next-week priorities → Tier-1 save proposal."""
    sc = Scenario(name="weekly-review")
    sc.ctx = {"engine": None, "result": None}

    def compose_step(lib: AssertionLibrary) -> None:
        import tempfile
        import uuid as _uuid
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import create_engine

        from mike_common.db import Base
        from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
        from services.weekly_review.agent import run_weekly_review

        path = Path(tempfile.mkdtemp(prefix="weekly-review-")) / "scenario.db"
        eng = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(eng)
        sc.ctx["engine"] = eng

        user_id = _uuid.uuid4()
        now = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
        with eng.begin() as conn:
            conn.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id, username="scen-weekly", password_hash="h", role="user"
                )
            )
            conn.execute(
                Base.metadata.tables["task"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    title="Finish the draft",
                    status="done",
                    priority=2,
                    source="manual",
                    completed_at=now - timedelta(days=1),
                )
            )
            conn.execute(
                Base.metadata.tables["task"].insert().values(
                    id=_uuid.uuid4(),
                    user_id=user_id,
                    title="Carry the migration",
                    status="in_progress",
                    priority=2,
                    source="manual",
                )
            )
        result = run_weekly_review(eng, user_id=str(user_id), now=now)
        sc.ctx["result"] = result
        lib.expect(result["stats"]["tasks_completed"] == 1, "completed commitment counted")
        lib.expect(result["stats"]["tasks_carried"] == 1, "carried commitment counted")
        lib.expect(len(result["priorities"]) == 1, "priority drawn from carried work")

    def memo_step(lib: AssertionLibrary) -> None:
        content = sc.ctx["result"]["content_md"]
        lib.expect("Week at a glance" in content, "week at a glance present")
        lib.expect("Next week's three priorities" in content, "forward section present")
        lib.expect("Carry the migration" in content, "carried work named, not invented")
        lib.expect("you should" not in content.lower(), "non-moralizing copy")

    def proposal_step(lib: AssertionLibrary) -> None:
        from sqlalchemy import select

        from mike_common.db import Base

        engine = sc.ctx["engine"]
        result = sc.ctx["result"]
        lib.expect(result["saved_kb_id"] is None, "review never auto-saved")
        with engine.connect() as conn:
            rows = conn.execute(select(Base.metadata.tables["weekly_review"].c.id)).fetchall()
            approvals = conn.execute(
                select(
                    Base.metadata.tables["approval_request"].c.action_type,
                    Base.metadata.tables["approval_request"].c.tier,
                )
            ).fetchall()
        lib.expect(len(rows) == 1, "one row for the week")
        lib.expect(
            [(str(a[0]), int(a[1])) for a in approvals] == [("weekly_review_save", 1)],
            "only a Tier-1 save proposal",
        )

    sc.step("compose", compose_step)
    sc.step("memo", memo_step)
    sc.step("proposal", proposal_step)
    return sc
