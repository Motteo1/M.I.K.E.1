"""P2-T18: Agent Planner Service — tests FIRST.

Coverage targets (ARCHITECTURE.md §2.16, §4.3, Enhancement 9):
- goal decomposition ("Plan Japan vacation" → ≥ 7 ordered steps)
- step dependency graph validation (cycle / unknown-parent rejection)
- checkpoint approval injection (destructive → min_tier 2 per §4.3;
  delete/delete_tool/execute_command style steps auto-escalate to 3)
- progress tracking (overall_progress recompute, current_step)
- plan lifecycle: start → pause → resume → complete / abort / fail

Storage is a dict-backed repository mirroring the ``agent_plan`` table
(TEST_DB harness covers the SQLAlchemy side in tests/models).
"""

from __future__ import annotations

import uuid

import pytest

from services.agent_planner.service import (
    ABORTED,
    COMPLETED,
    DRAFTING,
    FAILED,
    PAUSED,
    RUNNING,
    AgentPlannerError,
    CheckpointError,
    CircularDependencyError,
    PlannerService,
    PlanNotFoundError,
    PlanRepository,
    StateTransitionError,
    StepValidationError,
)


def _uid() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def user() -> uuid.UUID:
    return _uid()


@pytest.fixture()
def repo() -> PlanRepository:
    return PlanRepository()


@pytest.fixture()
def svc(repo: PlanRepository) -> PlannerService:
    """Planner with the deterministic rule-based decomposer (no LLM needed)."""
    return PlannerService(repo=repo)


def _make_plan(svc: PlannerService, user: uuid.UUID) -> object:
    return svc.create_plan(user_id=user, user_goal="Plan Japan vacation")


# ═══════════════════════════════ Decomposition ═══════════════════════════════


class TestDecomposition:
    def test_japan_vacation_yields_at_least_7_steps(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        assert len(plan.plan_steps) >= 7  # acceptance criterion

    def test_steps_are_ordered_indices(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        indices = [s["index"] for s in plan.plan_steps]
        assert indices == sorted(indices)
        assert indices[0] == 0
        assert indices == list(range(len(plan.plan_steps)))

    def test_steps_have_required_keys(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        for s in plan.plan_steps:
            assert {"index", "title", "description", "action_type", "status"} <= set(s)

    def test_step_statuses_initialized_pending(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        assert all(s["status"] == "pending" for s in plan.plan_steps)

    def test_empty_goal_rejected(self, svc: PlannerService, user: uuid.UUID) -> None:
        with pytest.raises(AgentPlannerError):
            svc.create_plan(user_id=user, user_goal="   ")

    def test_goal_too_long_rejected(self, svc: PlannerService, user: uuid.UUID) -> None:
        with pytest.raises(AgentPlannerError):
            svc.create_plan(user_id=user, user_goal="x" * 4097)

    def test_llm_decomposer_used_when_provided(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            return [
                {"title": "book flights", "description": "d1", "action_type": "custom"},
                {"title": "book hotel", "description": "d2", "action_type": "custom"},
            ]

        svc = PlannerService(repo=repo, decompose_fn=llm)
        plan = svc.create_plan(user_id=user, user_goal="anything")
        assert [s["title"] for s in plan.plan_steps] == ["book flights", "book hotel"]

    def test_llm_failure_falls_back_to_rules(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def broken_llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            raise RuntimeError("ollama down")

        svc = PlannerService(repo=repo, decompose_fn=broken_llm)
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        assert len(plan.plan_steps) >= 7

    def test_max_steps_cap_enforced(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def spammy_llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            return [
                {"title": f"step {i}", "description": "d", "action_type": "custom"}
                for i in range(max_steps + 5)
            ]

        svc = PlannerService(repo=repo, decompose_fn=spammy_llm, max_steps=10)
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert len(plan.plan_steps) <= 10

    def test_llm_step_missing_title_is_skipped(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            return [
                {"description": "no title here", "action_type": "custom"},
                {"title": "real step", "description": "d", "action_type": "custom"},
            ]

        svc = PlannerService(repo=repo, decompose_fn=llm)
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert [s["title"] for s in plan.plan_steps] == ["real step"]


# ═══════════════════════ Dependency graph validation ═════════════════════════


class TestDependencyGraph:
    def test_depends_on_initially_empty(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        assert all(s["depends_on"] == [] for s in plan.plan_steps)

    def test_add_dependency(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        svc.add_dependency(plan, step_index=1, depends_on=0)
        assert plan.plan_steps[1]["depends_on"] == [0]

    def test_self_dependency_rejected(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        with pytest.raises(StepValidationError):
            svc.add_dependency(plan, step_index=0, depends_on=0)

    def test_unknown_dependency_rejected(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        with pytest.raises(StepValidationError):
            svc.add_dependency(plan, step_index=0, depends_on=99)

    def test_direct_cycle_rejected(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert len(plan.plan_steps) >= 2
        svc.add_dependency(plan, step_index=1, depends_on=0)
        with pytest.raises(CircularDependencyError):
            svc.add_dependency(plan, step_index=0, depends_on=1)

    def test_long_cycle_rejected(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert len(plan.plan_steps) >= 3
        svc.add_dependency(plan, step_index=1, depends_on=0)
        svc.add_dependency(plan, step_index=2, depends_on=1)
        with pytest.raises(CircularDependencyError):
            svc.add_dependency(plan, step_index=0, depends_on=2)

    def test_duplicate_dependency_ignored(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        svc.add_dependency(plan, step_index=1, depends_on=0)
        svc.add_dependency(plan, step_index=1, depends_on=0)
        assert plan.plan_steps[1]["depends_on"] == [0]

    def test_dependency_on_later_step_allowed(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        svc.add_dependency(plan, step_index=0, depends_on=1)
        assert plan.plan_steps[0]["depends_on"] == [1]


# ═══════════════════════ Checkpoints / approval injection ════════════════════


class TestCheckpoints:
    def test_flight_book_step_is_checkpoint_tier_2(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        """Acceptance criterion: destructive flight-book step → min_tier=2."""
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        plan = svc.mark_executable(plan)
        flight_steps = [
            s
            for s in plan.plan_steps
            if "flight" in s["title"].lower() or "book" in s["title"].lower()
        ]
        assert flight_steps, "expected a booking/flight step in the vacation plan"
        assert any(s["min_approval_tier"] >= 2 for s in flight_steps)
        assert any(s["checkpoint"] for s in flight_steps)

    def test_destructive_keywords_escalate_to_tier_3(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete old photos and files")
        plan = svc.mark_executable(plan)
        delete_steps = [s for s in plan.plan_steps if s["checkpoint"]]
        assert delete_steps
        assert all(s["min_approval_tier"] == 3 for s in delete_steps)

    def test_action_type_floor_for_execute_command(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            return [
                {"title": "run shell script", "description": "d", "action_type": "execute_command"},
                {"title": "write note", "description": "d", "action_type": "custom"},
            ]

        svc = PlannerService(repo=repo, decompose_fn=llm)
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        assert plan.plan_steps[0]["min_approval_tier"] == 3
        assert plan.plan_steps[1]["min_approval_tier"] == 0

    def test_custom_action_type_floor_zero(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            return [
                {"title": "think", "description": "d", "action_type": "custom"},
            ]

        svc = PlannerService(repo=repo, decompose_fn=llm)
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        assert plan.plan_steps[0]["min_approval_tier"] == 0

    def test_mark_executable_requires_checkpoints_on_risky_steps(
        self, repo: PlanRepository, user: uuid.UUID
    ) -> None:
        def llm(goal: str, max_steps: int) -> list[dict[str, object]]:
            _ = goal, max_steps
            return [
                {"title": "book flights now", "description": "d", "action_type": "custom"},
            ]

        svc = PlannerService(repo=repo, decompose_fn=llm)
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan.plan_steps[0]["checkpoint"] = False  # tamper: risky step w/o checkpoint
        plan.plan_steps[0]["min_approval_tier"] = 0
        with pytest.raises(StepValidationError):
            svc.mark_executable(plan)

    def test_destructive_step_is_checkpoint(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete old photos")
        plan = svc.mark_executable(plan)
        delete_steps = [s for s in plan.plan_steps if "delete" in s["title"].lower()]
        assert delete_steps
        assert all(s["checkpoint"] for s in delete_steps)


# ═══════════════════════════════ Lifecycle ═══════════════════════════════════


class TestLifecycle:
    def test_initial_status_drafting(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert plan.status == DRAFTING

    def test_start_sets_running_and_current_step(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        assert plan.status == RUNNING
        assert plan.current_step == 0
        assert plan.started_at is not None

    def test_start_blocked_while_checkpoints_missing(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete everything")
        with pytest.raises(StateTransitionError):
            svc.start(plan)

    def test_pause_and_resume(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.pause(plan)
        assert plan.status == PAUSED
        plan = svc.resume(plan)
        assert plan.status == RUNNING

    def test_pause_requires_running(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        with pytest.raises(StateTransitionError):
            svc.pause(plan)

    def test_resume_requires_paused(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        with pytest.raises(StateTransitionError):
            svc.resume(plan)

    def test_abort_from_running(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.abort(plan)
        assert plan.status == ABORTED

    def test_abort_from_drafting(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.abort(plan)
        assert plan.status == ABORTED

    def test_abort_terminal(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.abort(plan)
        with pytest.raises(StateTransitionError):
            svc.pause(plan)

    def test_complete_after_all_steps_done(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        for i in range(len(plan.plan_steps)):
            plan = svc.complete_step(plan, step_index=i)
        plan = svc.complete(plan)
        assert plan.status == COMPLETED
        assert plan.completed_at is not None
        assert plan.overall_progress == 100

    def test_complete_blocked_until_all_steps_done(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        with pytest.raises(StateTransitionError):
            svc.complete(plan)

    def test_fail_marks_plan(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.fail(plan, reason="LLM unavailable")
        assert plan.status == FAILED


# ═══════════════════════════════ Progress ════════════════════════════════════


class TestProgress:
    def test_progress_zero_before_start(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        assert plan.overall_progress == 0

    def test_complete_step_updates_progress(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.complete_step(plan, step_index=0)
        expected = round(100 / len(plan.plan_steps))
        assert plan.overall_progress == expected

    def test_complete_step_advances_current_step(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.complete_step(plan, step_index=0)
        assert plan.current_step == 1

    def test_complete_step_requires_running(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        with pytest.raises(StateTransitionError):
            svc.complete_step(plan, step_index=0)

    def test_complete_step_requires_pending_step(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        plan = svc.complete_step(plan, step_index=0)
        with pytest.raises(CheckpointError):
            svc.complete_step(plan, step_index=0)  # already completed

    def test_complete_step_blocked_by_pending_dependency(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        assert len(plan.plan_steps) >= 2
        svc.add_dependency(plan, step_index=1, depends_on=0)
        plan = svc.start(plan)
        with pytest.raises(CheckpointError):
            svc.complete_step(plan, step_index=1)  # dep 0 still pending

    def test_step_pending_approval_blocked(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete old files")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        cp = next(s for s in plan.plan_steps if s["checkpoint"])
        plan = svc.set_step_awaiting_approval(plan, cp["index"])
        with pytest.raises(CheckpointError):
            svc.complete_step(plan, cp["index"])

    def test_checkpoint_approval_clears_blocker(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete old files")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        cp = next(s for s in plan.plan_steps if s["checkpoint"])
        idx: int = cp["index"]
        plan = svc.set_step_awaiting_approval(plan, idx)
        plan = svc.record_checkpoint_approval(plan, idx, approval_id=_uid())
        plan = svc.complete_step(plan, idx)
        assert plan.plan_steps[idx]["status"] == "completed"

    def test_record_checkpoint_without_pending_state_rejected(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="delete old files")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        cp = next(s for s in plan.plan_steps if s["checkpoint"])
        with pytest.raises(CheckpointError):
            svc.record_checkpoint_approval(plan, cp["index"], approval_id=_uid())


# ═══════════════════════════════ Repository / access ═════════════════════════


class TestRepository:
    def test_plan_persisted_and_retrievable(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        fetched = svc.get_plan(plan_id=plan.id, user_id=user)
        assert fetched.id == plan.id

    def test_get_wrong_user_is_not_found(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        with pytest.raises(PlanNotFoundError):
            svc.get_plan(plan_id=plan.id, user_id=_uid())

    def test_unknown_plan_is_not_found(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        with pytest.raises(PlanNotFoundError):
            svc.get_plan(plan_id=_uid(), user_id=user)

    def test_list_plans_for_user_only(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        svc.create_plan(user_id=user, user_goal="a")
        svc.create_plan(user_id=user, user_goal="b")
        svc.create_plan(user_id=_uid(), user_goal="other user")
        plans = svc.list_plans(user_id=user)
        assert len(plans) == 2

    def test_list_plans_status_filter(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="a")
        svc.abort(plan)
        svc.create_plan(user_id=user, user_goal="b")
        plans = svc.list_plans(user_id=user, status=ABORTED)
        assert len(plans) == 1
        assert plans[0].status == ABORTED


# ═══════════════════════════════ Mutation guards ═════════════════════════════


class TestMutationGuards:
    def test_cannot_add_dependency_to_running_plan(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        plan = svc.mark_executable(plan)
        plan = svc.start(plan)
        with pytest.raises(StateTransitionError):
            svc.add_dependency(plan, step_index=1, depends_on=0)

    def test_cannot_create_plan_for_terminal_status_list(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        """Sanity: all status constants are distinct."""
        constants = {DRAFTING, RUNNING, PAUSED, COMPLETED, FAILED, ABORTED}
        assert len(constants) == 6

    def test_plan_record_mirrors_agent_plan_table(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        # §2.16 columns
        assert hasattr(plan, "user_id")
        assert hasattr(plan, "user_goal")
        assert hasattr(plan, "title")
        assert hasattr(plan, "status")
        assert hasattr(plan, "overall_progress")
        assert hasattr(plan, "plan_steps")
        assert hasattr(plan, "current_step")
        assert hasattr(plan, "checkpoint_notes")
        assert hasattr(plan, "approval_id")
        assert hasattr(plan, "started_at")
        assert hasattr(plan, "completed_at")
        assert hasattr(plan, "created_at")

    def test_title_generated_from_goal(
        self, svc: PlannerService, user: uuid.UUID
    ) -> None:
        plan = svc.create_plan(user_id=user, user_goal="Plan Japan vacation")
        assert plan.title
        assert plan.title != plan.user_goal  # derived, e.g. "Agent plan: …"
        assert "japan" in plan.title.lower()

    def test_step_ids_unique(self, svc: PlannerService, user: uuid.UUID) -> None:
        plan = svc.create_plan(user_id=user, user_goal="g")
        step_ids = [s.get("step_id") for s in plan.plan_steps]
        assert len(step_ids) == len(set(step_ids))
