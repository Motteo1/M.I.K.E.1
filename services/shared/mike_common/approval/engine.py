"""Tiered Approval Engine — ARCHITECTURE.md §4.3.

9 context profiles, 3-dimensional scoring (Risk/Urgency/Scope),
situational modifiers, non-negotiable floor rules, batching, and expiry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

# ── Data Models ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ContextProfile:
    """A named weight profile for the three scoring dimensions."""

    name: str
    risk_weight: float
    urgency_weight: float
    scope_weight: float


@dataclass(frozen=True)
class FloorRule:
    """Non-negotiable minimum tier for an action type."""

    action_type: str
    min_tier: int
    notes: str = ""


@dataclass(frozen=True)
class TierResult:
    """Result of the approval engine evaluation."""

    tier: int
    composite_score: float
    floor_rule_applied: str | None
    manual_review_required: bool
    mfa_required: bool
    cooldown_seconds: int
    expires_at: datetime | None
    created_at: datetime
    context_profile: str
    reasoning: str
    user_id: str = "anonymous"


@dataclass(frozen=True)
class BatchingPolicy:
    """Result of a batch eligibility check."""

    eligible: bool
    reason: str


@dataclass(frozen=True)
class ApprovalRequest:
    """Input request for the approval engine."""

    user_id: str
    action_type: str
    actor_service: str
    summary: str
    diff: str


# ── Default Context Profiles ─────────────────────────────────────────────────

DEFAULT_PROFILES: dict[str, ContextProfile] = {
    "knowledge_save_auto_discovered": ContextProfile(
        name="knowledge_save_auto_discovered",
        risk_weight=0.2,
        urgency_weight=0.6,
        scope_weight=0.1,
    ),
    "knowledge_upload_user_initiated": ContextProfile(
        name="knowledge_upload_user_initiated",
        risk_weight=0.35,
        urgency_weight=0.3,
        scope_weight=0.15,
    ),
    "email_send_trusted": ContextProfile(
        name="email_send_trusted",
        risk_weight=0.25,
        urgency_weight=0.5,
        scope_weight=0.05,
    ),
    "email_send_new_contact": ContextProfile(
        name="email_send_new_contact",
        risk_weight=0.5,
        urgency_weight=0.4,
        scope_weight=0.1,
    ),
    "tool_deploy_complex": ContextProfile(
        name="tool_deploy_complex",
        risk_weight=0.85,
        urgency_weight=0.3,
        scope_weight=0.8,
    ),
    "tool_update_minor": ContextProfile(
        name="tool_update_minor",
        risk_weight=0.55,
        urgency_weight=0.3,
        scope_weight=0.4,
    ),
    "system_patch_bugfix": ContextProfile(
        name="system_patch_bugfix",
        risk_weight=0.7,
        urgency_weight=0.8,
        scope_weight=0.4,
    ),
    "system_patch_security": ContextProfile(
        name="system_patch_security",
        risk_weight=0.95,
        urgency_weight=0.95,
        scope_weight=0.5,
    ),
    "default_generic": ContextProfile(
        name="default_generic",
        risk_weight=0.5,
        urgency_weight=0.3,
        scope_weight=0.3,
    ),
}

# Default profile name when the caller doesn't specify one
DEFAULT_PROFILE_NAME = "default_generic"


# ── Default Floor Rules ──────────────────────────────────────────────────────
# action_type → min_tier (non-negotiable)

DEFAULT_FLOOR_RULES: dict[str, FloorRule] = {
    # Tier 3 rules
    "system_patch": FloorRule("system_patch", 3, "MFA required; cooldown 5 min"),
    "settings_change_auth": FloorRule("settings_change_auth", 3, "Auth/security settings"),
    "delete_tool": FloorRule("delete_tool", 3, ""),
    "execute_command": FloorRule("execute_command", 3, "Shell command, any"),
    "run_migration": FloorRule("run_migration", 3, ""),
    "code_review_suggestion_apply": FloorRule("code_review_suggestion_apply", 3, ""),
    # Tier 2 rules
    "tool_deploy_complex": FloorRule("tool_deploy_complex", 2, ""),
    "tool_update_minor": FloorRule("tool_update_minor", 2, ""),
    "deploy_tool": FloorRule("deploy_tool", 2, ""),
    "calendar_sync_destructive": FloorRule("calendar_sync_destructive", 2, ""),
    "agent_plan_execute": FloorRule("agent_plan_execute", 2, "Checkpoints may elevate"),
    "knowledge_delete": FloorRule("knowledge_delete", 2, "Archive not delete"),
    "search_query_delete": FloorRule("search_query_delete", 2, ""),
    "send_email_non_whitelist": FloorRule("send_email_non_whitelist", 2, ""),
    "settings_change_non_auth": FloorRule("settings_change_non_auth", 2, ""),
    # Phase 7 (§8.1): inbox triage — Tier 1 proposals; destructive labels 2.
    "inbox_triage": FloorRule("inbox_triage", 1, "Inbox triage proposals batch"),
    "inbox_triage_destructive": FloorRule(
        "inbox_triage_destructive", 2, "Spam/delete labels escalate"
    ),
    # Phase 7 (§8.8): weekly review — propose saving the review to the KB.
    "weekly_review_save": FloorRule("weekly_review_save", 1, "Weekly review KB save proposal"),
    # Phase 7 (§8.6): decision support — propose saving the memo to the KB.
    "decision_memo_save": FloorRule("decision_memo_save", 1, "Decision memo KB save proposal"),
    # Phase 7 (§8.5): research — propose saving the memo to the KB.
    "research_memo_save": FloorRule("research_memo_save", 1, "Research memo KB save proposal"),
    # Phase 7 (§8.4): reflection — save the journal entry to the KB.
    "journal_save": FloorRule("journal_save", 1, "Reflection KB save proposal"),
    # Phase 7 (§8.3): knowledge curation — merge/archive/gap-note proposals.
    "kb_duplicate_merge": FloorRule("kb_duplicate_merge", 1, "Merge duplicates"),
    "kb_archive": FloorRule("kb_archive", 1, "Archive, never delete"),
    "kb_gap_note": FloorRule("kb_gap_note", 1, "Propose a missing note"),
    # Phase 7 (§8.2): optional pre-meeting briefing e-mail — a proposal only.
    "meeting_brief_email": FloorRule("meeting_brief_email", 1, "Briefing e-mail proposal"),
    # Tier 1 rules
    "conversation_summary_save": FloorRule("conversation_summary_save", 1, ""),
    "interest_auto_discovered_save": FloorRule("interest_auto_discovered_save", 1, ""),
    "knowledge_upload_user_initiated": FloorRule("knowledge_upload_user_initiated", 1, ""),
    "knowledge_add": FloorRule("knowledge_add", 1, "Unless auto-allow path = 0"),
    "search_query_create": FloorRule("search_query_create", 1, ""),
    "task_create_llm": FloorRule("task_create_llm", 1, ""),
    "document_generate": FloorRule("document_generate", 1, ""),
}


# ── Expiry Rules (seconds) ───────────────────────────────────────────────────

EXPIRY_SECONDS: dict[int, int | None] = {
    0: None,  # never expires
    1: 24 * 3600,  # 24 hours
    2: 48 * 3600,  # 48 hours
    3: 7 * 24 * 3600,  # 7 days
}

# Tier 3 constants
TIER_3_COOLDOWN_SECONDS = 300  # 5 minutes


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


# ── Engine ───────────────────────────────────────────────────────────────────


class ApprovalEngine:
    """Tiered approval engine implementing ARCHITECTURE.md §4.3."""

    # Batching constants
    max_batch_size: int = 50
    max_batch_age_minutes: int = 60
    batch_window_minutes: int = 10

    def __init__(
        self,
        profiles: dict[str, ContextProfile] | None = None,
        floor_rules: dict[str, FloorRule] | None = None,
    ) -> None:
        self._profiles = profiles or dict(DEFAULT_PROFILES)
        self._floor_rules = floor_rules or dict(DEFAULT_FLOOR_RULES)

    # ── Profile helpers ────────────────────────────────────────────────

    def list_profiles(self) -> list[str]:
        """Return the names of all registered context profiles."""
        return list(self._profiles.keys())

    def get_profile(self, name: str) -> ContextProfile:
        """Get a profile by name; falls back to default_generic."""
        return self._profiles.get(name, self._profiles[DEFAULT_PROFILE_NAME])

    # ── Core Evaluation ────────────────────────────────────────────────

    def evaluate(
        self,
        action_type: str,
        risk_score: float,
        urgency_score: float,
        scope_score: float,
        *,
        user_id: str = "anonymous",
        profile: str = DEFAULT_PROFILE_NAME,
        recurrence_count: int = 0,
        auto_allow_path_matched: bool = False,
        auto_allow_email_domain_matched: bool = False,
        first_time_action: bool = False,
        destructive_keyword_detected: bool = False,
        secrets_exfil_detected: bool = False,
    ) -> TierResult:
        """Evaluate an action and determine its approval tier.

        Returns a TierResult with the computed tier, score, and metadata.
        """
        now = datetime.now(UTC)
        ctx = self.get_profile(profile)

        # 1. Base weighted score
        base = ctx.risk_weight * risk_score + ctx.urgency_weight * urgency_score + ctx.scope_weight * scope_score

        # 2. Situational modifiers
        modifiers = 0.0
        if recurrence_count >= 5:
            modifiers -= 0.15
        if auto_allow_path_matched:
            modifiers -= 0.4
        if auto_allow_email_domain_matched:
            modifiers -= 0.3
        if first_time_action:
            modifiers += 0.2
        if destructive_keyword_detected:
            modifiers += 0.25

        # 3. Composite score (clamped)
        composite = _clamp(base + modifiers)

        # 4. Secrets/exfil → force tier 3
        manual_review = False
        if secrets_exfil_detected:
            manual_review = True

        # 5. Floor rule
        floor_rule = self._floor_rules.get(action_type)
        floor_tier = floor_rule.min_tier if floor_rule else 0
        floor_name = floor_rule.notes if floor_rule and floor_rule.notes else None

        # 6. Determine tier from score bins
        if composite < 0.15:
            score_tier = 0
        elif composite < 0.4:
            score_tier = 1
        elif composite < 0.75:
            score_tier = 2
        else:
            score_tier = 3

        # 7. Apply floor rule (tier never below floor)
        final_tier = max(score_tier, floor_tier)

        # 8. Secrets/exfil forces tier 3
        if secrets_exfil_detected:
            final_tier = 3

        # 9. Expiry
        ttl = EXPIRY_SECONDS.get(final_tier)
        expires_at = (now + timedelta(seconds=ttl)) if ttl is not None else None

        # 10. MFA and cooldown for tier 3
        mfa_required = final_tier == 3
        cooldown = TIER_3_COOLDOWN_SECONDS if final_tier == 3 else 0

        # 11. Build reasoning
        reasoning_parts = [f"profile={ctx.name}"]
        if floor_name:
            reasoning_parts.append(f"floor_rule={floor_name}")
        if final_tier > score_tier:
            reasoning_parts.append(f"floor_bumped {score_tier}→{final_tier}")
        if manual_review:
            reasoning_parts.append("manual_review_forced")
        reasoning = "; ".join(reasoning_parts)

        return TierResult(
            tier=final_tier,
            composite_score=composite,
            floor_rule_applied=floor_name,
            manual_review_required=manual_review,
            mfa_required=mfa_required,
            cooldown_seconds=cooldown,
            expires_at=expires_at,
            created_at=now,
            context_profile=ctx.name,
            reasoning=reasoning,
            user_id=user_id,
        )

    # ── Batching ───────────────────────────────────────────────────────

    def check_batch_eligibility(
        self, req1: TierResult, req2: TierResult
    ) -> BatchingPolicy:
        """Check if two approval results can be batched together.

        Rules (ARCHITECTURE.md §4.3):
        - Same user
        - Same tier (0 or 1 only — tier 2+ not batchable)
        - Same context profile
        - Created within 10-minute window
        """
        if req1.user_id != req2.user_id:
            return BatchingPolicy(eligible=False, reason="Different users")

        if req1.tier != req2.tier:
            return BatchingPolicy(eligible=False, reason="Different tiers")

        if req1.tier > 1:
            return BatchingPolicy(
                eligible=False, reason="Tier > 1 not batchable"
            )

        if req1.context_profile != req2.context_profile:
            return BatchingPolicy(eligible=False, reason="Different context profiles")

        # Check time window (10 minutes)
        if req1.created_at is None or req2.created_at is None:
            return BatchingPolicy(eligible=False, reason="Missing timestamps")

        delta = abs((req1.created_at - req2.created_at).total_seconds())
        if delta > self.batch_window_minutes * 60:
            return BatchingPolicy(eligible=False, reason="Outside batch time window")

        return BatchingPolicy(eligible=True, reason="Eligible for batching")
