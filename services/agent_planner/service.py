"""Agent Planner Service (P2-T18, ARCHITECTURE.md §2.16, §4.3, Enhancement 9).

Pipeline: user goal → decomposition (injected ``decompose_fn``; production
wires an Ollama llama3.1 call, tests use the deterministic rule-based
decomposer) → ``agent_plan.plan_steps`` JSONB with a validated dependency
graph → checkpoint approval injection (§4.3: ``agent_plan_execute`` floor is
Tier 2 and destructive steps auto-escalate to Tier 3) → progress tracking
with pause/resume/abort lifecycle.

The service layer is persistence-agnostic: ``PlanRepository`` is the seam a
SQLAlchemy implementation plugs into (matching the ``agent_plan`` table
shape), while tests use the dict-backed store.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "ABORTED",
    "COMPLETED",
    "DRAFTING",
    "FAILED",
    "PAUSED",
    "READY",
    "RUNNING",
    "AgentPlannerError",
    "CheckpointError",
    "CircularDependencyError",
    "PlanNotFoundError",
    "PlanRecord",
    "PlanRepository",
    "PlanStep",
    "PlannerService",
    "StateTransitionError",
    "StepValidationError",
]

# ── Statuses ─────────────────────────────────────────────────────────────────

DRAFTING = "drafting"
READY = "ready"
RUNNING = "running"
PAUSED = "paused"
COMPLETED = "completed"
FAILED = "failed"
ABORTED = "aborted"

# Legal transitions of the plan lifecycle. ``mark_executable`` finalizes a
# DRAFTING plan into READY; only READY plans may start executing.
_TRANSITIONS: dict[str, frozenset[str]] = {
    DRAFTING: frozenset({READY, ABORTED}),
    READY: frozenset({RUNNING, ABORTED}),
    RUNNING: frozenset({PAUSED, COMPLETED, FAILED, ABORTED}),
    PAUSED: frozenset({RUNNING, ABORTED, FAILED}),
    COMPLETED: frozenset(),
    FAILED: frozenset(),
    ABORTED: frozenset(),
}

# ── Step fields / §4.3 floors ────────────────────────────────────────────────

STEP_PENDING = "pending"
STEP_AWAITING_APPROVAL = "awaiting_approval"
STEP_COMPLETED = "completed"
STEP_SKIPPED = "skipped"

#: Non-negotiable §4.3 action-type floors relevant to plan steps.
ACTION_TYPE_FLOORS: dict[str, int] = {
    "execute_command": 3,
    "run_migration": 3,
    "delete_tool": 3,
    "system_patch": 3,
    "code_review_suggestion_apply": 3,
    "deploy_tool": 2,
    "update_tool": 2,
    "send_email": 2,
    "calendar_event_delete": 2,
    "knowledge_delete": 2,
}

#: Destructive keywords: auto checkpoint + Tier 3 escalation (§5 Enhancement 9
#: "destructive steps auto escalate to 3").
DESTRUCTIVE_KEYWORDS = ("delete", "remove", "destroy", "overwrite", "purge", "drop")

#: Booking/purchasing style steps: checkpoint with the §4.3 ``agent_plan_execute``
#: Tier 2 floor (external, money-moving side effects).
BOOKING_KEYWORDS = ("book", "purchase", "buy", "reserve", "order", "pay")


class AgentPlannerError(ValueError):
    """A goal or plan payload violates the planner's constraints."""


class PlanNotFoundError(LookupError):
    """The plan does not exist (or belongs to another user)."""


class StepValidationError(AgentPlannerError):
    """A step payload or dependency reference is invalid."""


class CircularDependencyError(StepValidationError):
    """Adding a dependency would create a cycle in the step graph."""


class StateTransitionError(RuntimeError):
    """The requested lifecycle transition or mutation is illegal right now."""


class CheckpointError(StateTransitionError):
    """A checkpoint-gated step was touched without approval (or vice versa)."""


@dataclass(slots=True)
class PlanStep:
    """One entry of ``agent_plan.plan_steps`` (JSONB shape)."""

    index: int
    title: str
    description: str
    action_type: str
    status: str = STEP_PENDING
    depends_on: list[int] = field(default_factory=list)
    checkpoint: bool = False
    min_approval_tier: int = 0
    approval_id: str | None = None
    step_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    completed_at: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "index": self.index,
            "title": self.title,
            "description": self.description,
            "action_type": self.action_type,
            "status": self.status,
            "depends_on": list(self.depends_on),
            "checkpoint": self.checkpoint,
            "min_approval_tier": self.min_approval_tier,
            "approval_id": self.approval_id,
            "completed_at": self.completed_at,
        }


@dataclass(slots=True)
class PlanRecord:
    """In-memory mirror of the §2.16 ``agent_plan`` table."""

    id: uuid.UUID
    user_id: uuid.UUID
    user_goal: str
    title: str
    status: str = DRAFTING
    overall_progress: int = 0
    plan_steps: list[dict[str, Any]] = field(default_factory=list)
    current_step: int | None = None
    checkpoint_notes: list[dict[str, Any]] = field(default_factory=list)
    approval_id: uuid.UUID | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


#: LLM decomposition seam: goal → list of step dicts.
DecomposeFn = Callable[[str, int], list[dict[str, Any]]]


# ── Deterministic rule-based decomposer (LLM fallback / offline mode) ────────


def _classify(title: str, action_type: str) -> tuple[bool, int]:
    """Return ``(checkpoint, min_approval_tier)`` for a step title."""
    lowered = title.lower()
    if any(k in lowered for k in DESTRUCTIVE_KEYWORDS):
        return True, 3
    if action_type in ACTION_TYPE_FLOORS:
        return True, ACTION_TYPE_FLOORS[action_type]
    if any(k in lowered for k in BOOKING_KEYWORDS):
        return True, 2
    return False, 0


def rule_based_decompose(goal: str, max_steps: int) -> list[dict[str, Any]]:
    """Deterministic offline decomposer.

    Splits the goal into a sequential outline.  Domain keywords enrich the
    outline (e.g. a vacation goal gets research/booking steps; a deletion
    goal gets checkpointed cleanup steps) so "Plan Japan vacation" yields a
    rich, ordered, checkpointed plan without any model call.
    """
    lowered = goal.lower()
    outline: list[tuple[str, str, str]] = []  # (title, description, action_type)

    if any(k in lowered for k in ("trip", "vacation", "travel", "visit")):
        outline = [
            ("research destinations", "Collect candidate destinations and highlights", "custom"),
            ("set budget", "Estimate total budget and daily allowance", "custom"),
            ("draft itinerary", "Day-by-day draft schedule", "custom"),
            ("book flights", "Purchase air travel", "custom"),
            ("book accommodation", "Reserve lodging", "custom"),
            ("arrange transport", "Local transit and transfers", "custom"),
            ("prepare documents", "Passport, visa, insurance", "custom"),
            ("pack and confirm", "Final packing checklist and confirmations", "custom"),
        ]
    elif any(k in lowered for k in DESTRUCTIVE_KEYWORDS):
        outline = [
            ("list matching items", "Inventory items matching the goal", "custom"),
            ("review list", "Confirm the item list is correct", "custom"),
            ("delete items", "Remove the confirmed items (checkpointed)", "custom"),
            ("verify results", "Confirm the outcome", "custom"),
        ]
    elif "event" in lowered or "party" in lowered:
        outline = [
            ("define event scope", "Date, venue, headcount", "custom"),
            ("invite guests", "Send invitations", "send_email"),
            ("order supplies", "Purchase supplies", "custom"),
            ("prepare venue", "Set up the venue", "custom"),
            ("host event", "Run the event", "custom"),
        ]
    else:
        outline = [
            ("clarify goal", "Restate success criteria", "custom"),
            ("gather information", "Collect relevant knowledge and context", "custom"),
            ("draft plan outline", "Break the goal into concrete actions", "custom"),
            ("review outline", "Confirm the outline with the user", "custom"),
            ("execute steps", "Carry out the actions", "custom"),
            ("verify outcome", "Check results against success criteria", "custom"),
        ]

    return [
        {"title": t, "description": d, "action_type": a}
        for t, d, a in outline[:max_steps]
    ]


def _derive_title(goal: str) -> str:
    words = re.sub(r"[^\w\s-]", "", goal.strip()).split()
    kept = " ".join(words[:6]) if words else "plan"
    return f"Agent plan: {kept}"


# ── Repository seam ──────────────────────────────────────────────────────────


class PlanRepository:
    """Dict-backed store; swap for SQLAlchemy in production wiring."""

    def __init__(self) -> None:
        self._plans: dict[uuid.UUID, PlanRecord] = {}

    def add(self, plan: PlanRecord) -> PlanRecord:
        self._plans[plan.id] = plan
        return plan

    def get(self, plan_id: uuid.UUID, user_id: uuid.UUID) -> PlanRecord | None:
        plan = self._plans.get(plan_id)
        if plan is None or plan.user_id != user_id:
            return None
        return replace(plan)  # defensive copy

    def list_for_user(
        self, user_id: uuid.UUID, status: str | None = None
    ) -> list[PlanRecord]:
        plans = [p for p in self._plans.values() if p.user_id == user_id]
        if status is not None:
            plans = [p for p in plans if p.status == status]
        return [replace(p) for p in plans]

    def update(self, plan: PlanRecord) -> PlanRecord:
        if plan.id not in self._plans:
            raise PlanNotFoundError(str(plan.id))
        self._plans[plan.id] = replace(plan)
        return replace(plan)


# ── Service ──────────────────────────────────────────────────────────────────


class PlannerService:
    """Goal decomposition, dependency graph, checkpoints, and lifecycle."""

    def __init__(
        self,
        *,
        repo: PlanRepository | None = None,
        decompose_fn: DecomposeFn | None = None,
        max_steps: int = 12,
    ) -> None:
        self._repo = repo if repo is not None else PlanRepository()
        self._decompose = decompose_fn if decompose_fn is not None else rule_based_decompose
        if max_steps < 1:
            raise AgentPlannerError("max_steps must be >= 1")
        self._max_steps = max_steps

    # ── creation / reads ─────────────────────────────────────────────

    def create_plan(self, *, user_id: uuid.UUID, user_goal: str) -> PlanRecord:
        goal = user_goal.strip()
        if not goal:
            raise AgentPlannerError("user_goal must not be empty")
        if len(goal) > 4096:
            raise AgentPlannerError("user_goal exceeds 4096 characters")

        try:
            raw_steps = self._decompose(goal, self._max_steps)
        except Exception:  # offline degradation is the point here
            raw_steps = rule_based_decompose(goal, self._max_steps)
        steps: list[dict[str, Any]] = []
        for _raw_i, raw in enumerate(raw_steps[: self._max_steps]):
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title", "")).strip()
            if not title:
                continue
            description = str(raw.get("description", "")).strip()
            action_type = str(raw.get("action_type", "custom")).strip() or "custom"
            step = PlanStep(index=len(steps), title=title, description=description, action_type=action_type)
            checkpoint, floor = _classify(title, action_type)
            step.checkpoint = checkpoint
            step.min_approval_tier = floor
            steps.append(step.to_json())

        if not steps:
            raise AgentPlannerError("decomposition produced no usable steps")

        plan = PlanRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            user_goal=goal,
            title=_derive_title(goal),
            plan_steps=steps,
        )
        self._repo.add(plan)
        return self._repo.get(plan.id, user_id)  # type: ignore[return-value]

    def get_plan(self, *, plan_id: uuid.UUID, user_id: uuid.UUID) -> PlanRecord:
        plan = self._repo.get(plan_id, user_id)
        if plan is None:
            raise PlanNotFoundError(str(plan_id))
        return plan

    def list_plans(
        self, *, user_id: uuid.UUID, status: str | None = None
    ) -> list[PlanRecord]:
        return self._repo.list_for_user(user_id, status)

    # ── dependency graph ─────────────────────────────────────────────

    def add_dependency(
        self, plan: PlanRecord, *, step_index: int, depends_on: int
    ) -> PlanRecord:
        if plan.status not in (DRAFTING, READY):
            raise StateTransitionError(
                f"dependencies can only be edited before execution; "
                f"plan is {plan.status!r}"
            )
        steps = plan.plan_steps
        if not (0 <= step_index < len(steps)):
            raise StepValidationError(f"unknown step index: {step_index}")
        if not (0 <= depends_on < len(steps)):
            raise StepValidationError(f"unknown dependency index: {depends_on}")
        if step_index == depends_on:
            raise StepValidationError("a step cannot depend on itself")

        deps = list(steps[step_index]["depends_on"])
        if depends_on in deps:
            return plan  # idempotent
        deps.append(depends_on)

        if self._has_cycle(steps, step_index, deps):
            raise CircularDependencyError(
                f"dependency {step_index} -> {depends_on} creates a cycle"
            )
        steps[step_index]["depends_on"] = deps
        return self._repo.update(plan)

    @staticmethod
    def _has_cycle(steps: list[dict[str, Any]], changed: int, deps: list[int]) -> bool:
        """DFS cycle check over the graph with the candidate edge applied."""
        adj: dict[int, list[int]] = {i: list(s["depends_on"]) for i, s in enumerate(steps)}
        adj[changed] = deps
        # NOTE: depends_on edges point prerequisite -> dependent.
        white, grey, black = 0, 1, 2
        colour: dict[int, int] = {i: white for i in adj}

        def visit(node: int) -> bool:
            colour[node] = grey
            for nxt in adj[node]:
                if colour[nxt] == grey:
                    return True
                if colour[nxt] == white and visit(nxt):
                    return True
            colour[node] = black
            return False

        return any(colour[n] == white and visit(n) for n in adj)

    # ── checkpoints ──────────────────────────────────────────────────

    def mark_executable(self, plan: PlanRecord) -> PlanRecord:
        """Validate checkpoints and finalize the drafted plan (idempotent)."""
        if plan.status not in (DRAFTING, READY):
            raise StateTransitionError(
                f"only {DRAFTING!r} plans can be finalized; plan is {plan.status!r}"
            )
        for s in plan.plan_steps:
            expected_checkpoint, expected_floor = _classify(
                s["title"], s["action_type"]
            )
            if expected_checkpoint:
                if not s["checkpoint"] or s["min_approval_tier"] < expected_floor:
                    raise StepValidationError(
                        f"step {s['index']} ({s['title']!r}) requires a checkpoint "
                        f"with min_approval_tier >= {expected_floor}"
                    )
            elif s["checkpoint"] and s["min_approval_tier"] == 0:
                # A manually flagged non-destructive step stays a Tier 2 gate
                # so every checkpoint is meaningful.
                s["min_approval_tier"] = 2
        plan.plan_steps = [dict(s) for s in plan.plan_steps]
        plan.status = READY
        return self._repo.update(plan)

    def set_step_awaiting_approval(
        self, plan: PlanRecord, step_index: int
    ) -> PlanRecord:
        step = self._require_step(plan, step_index)
        if not step["checkpoint"]:
            raise CheckpointError(f"step {step_index} is not a checkpoint")
        if step["status"] != STEP_PENDING:
            raise CheckpointError(
                f"step {step_index} must be {STEP_PENDING!r} to await approval"
            )
        if plan.status not in (RUNNING, READY):
            raise StateTransitionError(f"plan must be {RUNNING!r} to hit checkpoints")
        step["status"] = STEP_AWAITING_APPROVAL
        plan.checkpoint_notes.append(
            {
                "step_index": step_index,
                "event": "awaiting_approval",
                "min_approval_tier": step["min_approval_tier"],
                "at": datetime.now(UTC).isoformat(),
            }
        )
        return self._repo.update(plan)

    def record_checkpoint_approval(
        self,
        plan: PlanRecord,
        step_index: int,
        approval_id: uuid.UUID,
    ) -> PlanRecord:
        step = self._require_step(plan, step_index)
        if step["status"] != STEP_AWAITING_APPROVAL:
            raise CheckpointError(
                f"step {step_index} is not awaiting approval; got {step['status']!r}"
            )
        step["status"] = STEP_PENDING
        step["approval_id"] = str(approval_id)
        plan.checkpoint_notes.append(
            {
                "step_index": step_index,
                "event": "approved",
                "approval_id": str(approval_id),
                "at": datetime.now(UTC).isoformat(),
            }
        )
        return self._repo.update(plan)

    @staticmethod
    def _require_step(plan: PlanRecord, step_index: int) -> dict[str, Any]:
        if not (0 <= step_index < len(plan.plan_steps)):
            raise StepValidationError(f"unknown step index: {step_index}")
        return plan.plan_steps[step_index]

    # ── lifecycle ────────────────────────────────────────────────────

    def start(self, plan: PlanRecord) -> PlanRecord:
        self._transition(plan, RUNNING)
        plan.status = RUNNING
        plan.started_at = datetime.now(UTC)
        plan.current_step = self._next_runnable_index(plan)
        return self._repo.update(plan)

    def pause(self, plan: PlanRecord) -> PlanRecord:
        self._transition(plan, PAUSED)
        plan.status = PAUSED
        return self._repo.update(plan)

    def resume(self, plan: PlanRecord) -> PlanRecord:
        self._transition(plan, RUNNING)
        plan.status = RUNNING
        plan.current_step = self._next_runnable_index(plan)
        return self._repo.update(plan)

    def complete(self, plan: PlanRecord) -> PlanRecord:
        self._transition(plan, COMPLETED)
        if any(s["status"] not in (STEP_COMPLETED, STEP_SKIPPED) for s in plan.plan_steps):
            raise StateTransitionError("all steps must be completed before the plan")
        plan.status = COMPLETED
        plan.completed_at = datetime.now(UTC)
        plan.overall_progress = 100
        return self._repo.update(plan)

    def fail(self, plan: PlanRecord, *, reason: str) -> PlanRecord:
        self._transition(plan, FAILED)
        plan.status = FAILED
        plan.checkpoint_notes.append(
            {"event": "failed", "reason": reason, "at": datetime.now(UTC).isoformat()}
        )
        return self._repo.update(plan)

    def abort(self, plan: PlanRecord) -> PlanRecord:
        self._transition(plan, ABORTED)
        plan.status = ABORTED
        plan.checkpoint_notes.append(
            {"event": "aborted", "at": datetime.now(UTC).isoformat()}
        )
        return self._repo.update(plan)

    def _transition(self, plan: PlanRecord, target: str) -> None:
        allowed = _TRANSITIONS.get(plan.status, frozenset())
        if target not in allowed:
            raise StateTransitionError(
                f"illegal transition {plan.status!r} -> {target!r}"
            )

    # ── progress ─────────────────────────────────────────────────────

    def complete_step(self, plan: PlanRecord, step_index: int) -> PlanRecord:
        if plan.status != RUNNING:
            raise StateTransitionError(
                f"steps can only complete while {RUNNING!r}; plan is {plan.status!r}"
            )
        step = self._require_step(plan, step_index)
        if step["status"] == STEP_COMPLETED:
            raise CheckpointError(f"step {step_index} is already completed")
        if step["status"] == STEP_AWAITING_APPROVAL:
            raise CheckpointError(
                f"step {step_index} is awaiting checkpoint approval"
            )
        for dep in step["depends_on"]:
            if plan.plan_steps[dep]["status"] != STEP_COMPLETED:
                raise CheckpointError(
                    f"step {step_index} depends on incomplete step {dep}"
                )
        step["status"] = STEP_COMPLETED
        step["completed_at"] = datetime.now(UTC).isoformat()
        plan.overall_progress = self._recompute_progress(plan)
        plan.current_step = self._next_runnable_index(plan)
        return self._repo.update(plan)

    @staticmethod
    def _recompute_progress(plan: PlanRecord) -> int:
        total = len(plan.plan_steps)
        if total == 0:
            return 0
        done = sum(
            1 for s in plan.plan_steps if s["status"] in (STEP_COMPLETED, STEP_SKIPPED)
        )
        return round(100 * done / total)

    @staticmethod
    def _next_runnable_index(plan: PlanRecord) -> int | None:
        """Lowest pending step whose dependencies are all complete."""
        for i, s in enumerate(plan.plan_steps):
            if s["status"] != STEP_PENDING:
                continue
            if all(
                plan.plan_steps[d]["status"] == STEP_COMPLETED
                for d in s["depends_on"]
            ):
                return i
        return None
