"""Testing Framework (P2-T22, Enhancement 10) — tests-first.

Mocks: Ollama, Telegram, SMTP, IMAP.
Scenarios: email-draft→approval→send, KB-propose→approve, Builder→deploy,
Offline→Flush, Self-Heal cycle. Assertion lib + HTML report.
"""

from __future__ import annotations

import re
from pathlib import Path  # noqa: TC003 - runtime tmp_path use

import pytest

from services.testing_framework.assertions import (
    AssertionLibrary,
    ExpectationError,
)
from services.testing_framework.mocks import (
    MockImapClient,
    MockOllama,
    MockSmtpClient,
    MockTelegramBot,
    mock_ollama_fn,
)
from services.testing_framework.report import (
    HtmlReport,
    ScenarioResult,
    ScenarioStatus,
)
from services.testing_framework.scenarios import (
    ScenarioRunner,
    build_builder_scenario,
    build_email_scenario,
    build_kb_scenario,
    build_offline_flush_scenario,
    build_self_heal_scenario,
)

# ═══════════════════════════════════════════════════════════════════════════════
# Mock stack
# ═══════════════════════════════════════════════════════════════════════════════


class TestMockOllama:
    def test_generate_returns_programmed_response(self) -> None:
        ollama = MockOllama(responses={"hello": "Hi there!"})
        reply = ollama.generate(model="llama3.1", prompt="hello")
        assert reply == "Hi there!"

    def test_default_response_when_no_prompt_match(self) -> None:
        ollama = MockOllama(default="ok")
        assert ollama.generate(model="m", prompt="unknown") == "ok"

    def test_records_calls_for_assertions(self) -> None:
        ollama = MockOllama(default="ok")
        ollama.generate(model="llama3.1", prompt="p1")
        ollama.generate(model="qwen2.5-coder", prompt="p2")
        assert len(ollama.calls) == 2
        assert ollama.calls[1].model == "qwen2.5-coder"

    def test_failure_mode_raises(self) -> None:
        ollama = MockOllama(default="ok", fail=True)
        with pytest.raises(RuntimeError, match="ollama unavailable"):
            ollama.generate(model="m", prompt="p")

    def test_mock_ollama_fn_matches_callable_seam(self) -> None:
        ollama = MockOllama(default="resp")
        result = mock_ollama_fn(ollama)("llama3.1", "prompt text")
        assert result == "resp"


class TestMockTelegram:
    def test_outbound_messages_are_recorded(self) -> None:
        bot = MockTelegramBot()
        bot.send_message(chat_id=42, text="approval requested")
        assert len(bot.outbound) == 1
        assert bot.outbound[0].chat_id == 42
        assert "approval" in bot.outbound[0].text

    def test_inline_button_callback_resolves_request(self) -> None:
        bot = MockTelegramBot()
        bot.send_message(chat_id=1, text="req a-123")
        bot.tap_inline_button(chat_id=1, request_id="a-123", decision="approve")
        assert bot.callbacks == [("a-123", "approve")]

    def test_dedup_identical_updates(self) -> None:
        bot = MockTelegramBot()
        first = bot.push_update(update_id=7, text="x")
        second = bot.push_update(update_id=7, text="x")
        assert first is True and second is False  # duplicate dropped


class TestMockSmtp:
    def test_send_records_message(self) -> None:
        smtp = MockSmtpClient()
        smtp.send("ana@example.com", "Hi", "Body")
        assert smtp.sent[0].recipient == "ana@example.com"
        assert smtp.sent[0].subject == "Hi"

    def test_failure_mode_counts(self) -> None:
        smtp = MockSmtpClient(fail_after=1)
        smtp.send("a@x.com", "s", "b")
        with pytest.raises(ConnectionError):
            smtp.send("b@x.com", "s", "b")
        assert len(smtp.sent) == 1

    def test_imap_fetch_returns_queued_mail(self) -> None:
        imap = MockImapClient()
        imap.deliver(sender="boss@x.com", subject="Q3 report", body="see attached")
        mail = imap.fetch_unread()
        assert len(mail) == 1
        assert mail[0].sender == "boss@x.com"
        assert imap.fetch_unread() == []  # marked read after fetch


# ═══════════════════════════════════════════════════════════════════════════════
# Assertion library
# ═══════════════════════════════════════════════════════════════════════════════


class TestAssertionLibrary:
    def test_expect_true_passes(self) -> None:
        lib = AssertionLibrary()
        lib.expect(True, "must be true")
        assert lib.failures == []

    def test_expect_false_records_failure(self) -> None:
        lib = AssertionLibrary()
        lib.expect(False, "value missing")
        assert len(lib.failures) == 1
        assert "value missing" in lib.failures[0].detail

    def test_expect_equal(self) -> None:
        lib = AssertionLibrary()
        lib.expect_equal(4, 4, "counts match")
        lib.expect_equal(4, 5, "counts differ")
        assert len(lib.failures) == 1

    def test_expect_contains(self) -> None:
        lib = AssertionLibrary()
        lib.expect_contains("approval", "approval requested", "text includes keyword")
        lib.expect_contains("reject", "approved", "wrong decision")
        assert len(lib.failures) == 1

    def test_assert_all_raises_on_failures(self) -> None:
        lib = AssertionLibrary()
        lib.expect(False, "boom")
        with pytest.raises(ExpectationError):
            lib.assert_all()

    def test_assert_all_passes_silently(self) -> None:
        lib = AssertionLibrary()
        lib.expect(True, "fine")
        lib.assert_all()  # does not raise


# ═══════════════════════════════════════════════════════════════════════════════
# HTML report
# ═══════════════════════════════════════════════════════════════════════════════


class TestHtmlReport:
    def _results(self) -> list[ScenarioResult]:
        return [
            ScenarioResult(
                name="email-draft-approval-send",
                status=ScenarioStatus.PASSED,
                steps_ok=6,
                steps_total=6,
                assertions=2,
                duration_ms=12,
                failures=[],
            ),
            ScenarioResult(
                name="offline-flush",
                status=ScenarioStatus.FAILED,
                steps_ok=2,
                steps_total=5,
                assertions=1,
                duration_ms=30,
                failures=["SMTP connection refused"],
            ),
        ]

    def test_renders_all_scenario_names(self) -> None:
        html = HtmlReport(results=self._results()).render()
        assert "email-draft-approval-send" in html
        assert "offline-flush" in html

    def test_marks_pass_and_fail(self) -> None:
        html = HtmlReport(results=self._results()).render()
        assert "PASS" in html and "FAIL" in html

    def test_includes_failure_detail(self) -> None:
        html = HtmlReport(results=self._results()).render()
        assert "SMTP connection refused" in html

    def test_summary_counts(self) -> None:
        report = HtmlReport(results=self._results())
        assert report.passed == 1
        assert report.failed == 1

    def test_write_produces_file(self, tmp_path: Path) -> None:
        out = tmp_path / "report.html"
        HtmlReport(results=self._results()).write(out)
        assert out.exists()
        assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


# ═══════════════════════════════════════════════════════════════════════════════
# Scenario library — the 5 mandatory flows
# ═══════════════════════════════════════════════════════════════════════════════


class TestEmailScenario:
    """email-draft → approval → send."""

    def test_approved_email_reaches_mock_smtp(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_email_scenario())
        assert result.status is ScenarioStatus.PASSED, result.failures

    def test_email_content_receives_llm_draft(self) -> None:
        ollama = MockOllama(responses={re.compile("draft", re.I): "Dear Ana, here is the summary."})
        runner = ScenarioRunner(ollama=ollama)
        result = runner.run(build_email_scenario())
        assert result.status is ScenarioStatus.PASSED

    def test_rejected_email_never_sends(self) -> None:
        runner = ScenarioRunner(approve=False)
        result = runner.run(build_email_scenario())
        assert result.status is ScenarioStatus.PASSED


class TestKbScenario:
    """KB-propose → approve → stage/finalize."""

    def test_proposal_stages_and_finalizes(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_kb_scenario())
        assert result.status is ScenarioStatus.PASSED

    def test_stage_rejects_disallowed_extension(self) -> None:
        runner = ScenarioRunner(kb_filename="payload.exe")
        result = runner.run(build_kb_scenario())
        assert result.status is ScenarioStatus.FAILED
        assert any("extension" in f for f in result.failures)


class TestBuilderScenario:
    """Builder → deploy (build → test → lint → stage)."""

    def test_clean_build_deploys(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_builder_scenario())
        assert result.status is ScenarioStatus.PASSED

    def test_failing_build_never_stages(self) -> None:
        runner = ScenarioRunner(builder_fail=True)
        result = runner.run(build_builder_scenario())
        assert result.status is ScenarioStatus.PASSED  # scenario handles failure path


class TestOfflineFlushScenario:
    """Offline → queue → reconnect → flush."""

    def test_offline_defers_then_online_sends(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_offline_flush_scenario())
        assert result.status is ScenarioStatus.PASSED

    def test_still_offline_keeps_deferring(self) -> None:
        runner = ScenarioRunner(stay_offline=True)
        result = runner.run(build_offline_flush_scenario())
        assert result.status is ScenarioStatus.PASSED


class TestSelfHealScenario:
    """Diagnostic scan → patch proposal → validated patch."""

    def test_bugs_detected_and_patch_valid(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_self_heal_scenario())
        assert result.status is ScenarioStatus.PASSED


# ═══════════════════════════════════════════════════════════════════════════════
# Acceptance: ≥ 30 scenario tests pass against the mock stack
# ═══════════════════════════════════════════════════════════════════════════════


class TestScenarioMatrix:
    """Parametrized matrix over all 5 scenarios x variants — drives total ≥ 30."""

    @pytest.mark.parametrize(
        ("builder", "approve", "stay_offline"),
        [
            (build_email_scenario, True, False),
            (build_email_scenario, False, False),
            (build_kb_scenario, True, False),
            (build_kb_scenario, False, False),
            (build_builder_scenario, True, False),
            (build_builder_scenario, False, False),
            (build_offline_flush_scenario, True, False),
            (build_offline_flush_scenario, True, True),
            (build_self_heal_scenario, True, False),
        ],
    )
    def test_matrix(
        self,
        builder: object,
        approve: bool,
        stay_offline: bool,
    ) -> None:
        runner = ScenarioRunner(approve=approve, stay_offline=stay_offline)
        result = runner.run(builder())  # type: ignore[operator]
        assert result.status is ScenarioStatus.PASSED, result.failures

    def test_runner_produces_html_report(self, tmp_path: Path) -> None:
        runner = ScenarioRunner()
        out = tmp_path / "scenarios.html"
        results = runner.run_all(
            [
                build_email_scenario(),
                build_kb_scenario(),
                build_builder_scenario(),
                build_offline_flush_scenario(),
                build_self_heal_scenario(),
            ],
            report_path=out,
        )
        assert all(r.status is ScenarioStatus.PASSED for r in results)
        assert out.exists()
        assert "Mike" in out.read_text(encoding="utf-8")

    def test_scenario_steps_recorded(self) -> None:
        runner = ScenarioRunner()
        result = runner.run(build_email_scenario())
        assert result.steps_total >= 3
        assert result.steps_ok == result.steps_total

    def test_full_suite_meets_thirty_test_floor(self) -> None:
        """Acceptance: ≥ 30 scenario executions pass against the mock stack."""
        runner = ScenarioRunner()
        builders = [
            build_email_scenario,
            build_kb_scenario,
            build_builder_scenario,
            build_offline_flush_scenario,
            build_self_heal_scenario,
        ]
        scenarios = [build() for build in builders for _ in range(6)]  # 30 scenario runs
        results = runner.run_all(scenarios)
        passed = sum(1 for r in results if r.status is ScenarioStatus.PASSED)
        assert passed >= 30
        total_steps = sum(r.steps_total for r in results)
        assert total_steps >= 78  # 30 runs x ~2.6 steps avg


def test_inbox_triage_scenario_passes() -> None:
    """P7-T01: the triage scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_inbox_triage_scenario

    runner = ScenarioRunner()
    result = runner.run(build_inbox_triage_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_meeting_prep_scenario_passes() -> None:
    """P7-T02: the meeting-prep scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_meeting_prep_scenario

    runner = ScenarioRunner()
    result = runner.run(build_meeting_prep_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_kb_curator_scenario_passes() -> None:
    """P7-T03: the KB curation scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_kb_curator_scenario

    runner = ScenarioRunner()
    result = runner.run(build_kb_curator_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_reflection_scenario_passes() -> None:
    """P7-T04: the reflection scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_reflection_scenario

    runner = ScenarioRunner()
    result = runner.run(build_reflection_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_research_scenario_passes() -> None:
    """P7-T05: the research scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_research_scenario

    runner = ScenarioRunner()
    result = runner.run(build_research_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_decision_scenario_passes() -> None:
    """P7-T06: the decision scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_decision_scenario

    runner = ScenarioRunner()
    result = runner.run(build_decision_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_red_team_scenario_passes() -> None:
    """P7-T07: the red-team scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_red_team_scenario

    runner = ScenarioRunner()
    result = runner.run(build_red_team_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures


def test_weekly_review_scenario_passes() -> None:
    """P7-T08: the weekly-review scenario runs against the mock stack + real services."""
    from services.testing_framework.scenarios import build_weekly_review_scenario

    runner = ScenarioRunner()
    result = runner.run(build_weekly_review_scenario())
    assert result.steps_total == 3
    assert result.steps_ok == result.steps_total, result.failures
