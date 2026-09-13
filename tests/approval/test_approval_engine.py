"""P2-T04: Tiered Approval Engine — tests FIRST.

30+ unit scenarios covering all 14 floor rules, 9 context profiles,
situational modifiers, batching rules, expiry, and edge cases.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from mike_common.approval.engine import (
    ApprovalEngine,
    ApprovalRequest,
)

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def engine() -> ApprovalEngine:
    """Default engine with all profiles and floor rules."""
    return ApprovalEngine()


@pytest.fixture()
def base_request() -> ApprovalRequest:
    """Minimal valid approval request."""
    return ApprovalRequest(
        user_id="user-001",
        action_type="knowledge_add",
        actor_service="api-gateway",
        summary="Add note to knowledge bank",
        diff="{}",
    )


# ── Context Profiles (9 profiles) ────────────────────────────────────────────


class TestContextProfiles:
    def test_all_nine_profiles_registered(self, engine: ApprovalEngine) -> None:
        profiles = engine.list_profiles()
        assert len(profiles) == 9

    def test_profile_has_correct_weights(self, engine: ApprovalEngine) -> None:
        p = engine.get_profile("tool_deploy_complex")
        assert p.risk_weight == pytest.approx(0.85)
        assert p.urgency_weight == pytest.approx(0.3)
        assert p.scope_weight == pytest.approx(0.8)

    def test_profile_sum_weights_not_required_to_be_one(self, engine: ApprovalEngine) -> None:
        """Weights are NOT probabilities — they don't need to sum to 1."""
        for name in engine.list_profiles():
            p = engine.get_profile(name)
            total = p.risk_weight + p.urgency_weight + p.scope_weight
            assert 0.0 <= total <= 3.0  # each weight in [0,1], so max sum is 3.0

    def test_unknown_profile_falls_back_to_default(self, engine: ApprovalEngine) -> None:
        p = engine.get_profile("nonexistent_profile_xyz")
        assert p.name == "default_generic"

    def test_default_generic_weights(self, engine: ApprovalEngine) -> None:
        p = engine.get_profile("default_generic")
        assert p.risk_weight == pytest.approx(0.5)
        assert p.urgency_weight == pytest.approx(0.3)
        assert p.scope_weight == pytest.approx(0.3)


# ── Composite Score Calculation ──────────────────────────────────────────────


class TestCompositeScore:
    def test_zero_risk_zero_urgency_zero_scope(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.composite_score == pytest.approx(0.0)

    def test_max_scores_all_one(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=1.0,
            urgency_score=1.0,
            scope_score=1.0,
        )
        # default_generic: 0.5*1 + 0.3*1 + 0.3*1 = 1.1, clamped to 1.0
        assert result.composite_score == pytest.approx(1.0)

    def test_score_clamped_below_zero(self, engine: ApprovalEngine) -> None:
        """Negative modifiers should clamp at 0."""
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            recurrence_count=10,  # -0.15 modifier
            auto_allow_path_matched=True,  # -0.4 modifier
        )
        assert result.composite_score >= 0.0

    def test_score_clamped_above_one(self, engine: ApprovalEngine) -> None:
        """Score should never exceed 1.0."""
        result = engine.evaluate(
            action_type="system_patch_security",
            risk_score=1.0,
            urgency_score=1.0,
            scope_score=1.0,
            first_time_action=True,  # +0.2
            destructive_keyword_detected=True,  # +0.25
        )
        assert result.composite_score <= 1.0


# ── Floor Rules (14+ rules) ──────────────────────────────────────────────────


class TestFloorRules:
    @pytest.mark.parametrize(
        "action_type, min_tier",
        [
            ("system_patch", 3),
            ("settings_change_auth", 3),
            ("delete_tool", 3),
            ("execute_command", 3),
            ("run_migration", 3),
            ("tool_deploy_complex", 2),
            ("tool_update_minor", 2),
            ("deploy_tool", 2),
            ("calendar_sync_destructive", 2),
            ("code_review_suggestion_apply", 3),
            ("agent_plan_execute", 2),
            ("knowledge_delete", 2),
            ("search_query_delete", 2),
            ("send_email_non_whitelist", 2),
            ("conversation_summary_save", 1),
            ("interest_auto_discovered_save", 1),
            ("knowledge_upload_user_initiated", 1),
            ("knowledge_add", 1),
            ("search_query_create", 1),
            ("task_create_llm", 1),
            ("document_generate", 1),
        ],
    )
    def test_floor_rule_minimum_tier(
        self, engine: ApprovalEngine, action_type: str, min_tier: int
    ) -> None:
        """Floor rule must never be overridden by a low score."""
        result = engine.evaluate(
            action_type=action_type,
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier >= min_tier, (
            f"action_type={action_type} should have min tier {min_tier}, got {result.tier}"
        )

    def test_tier_never_below_floor_even_with_zero_score(
        self, engine: ApprovalEngine
    ) -> None:
        """Every floor-3 action stays tier 3 regardless of zero risk."""
        for action in [
            "system_patch",
            "settings_change_auth",
            "delete_tool",
            "execute_command",
            "run_migration",
            "code_review_suggestion_apply",
        ]:
            result = engine.evaluate(
                action_type=action,
                risk_score=0.0,
                urgency_score=0.0,
                scope_score=0.0,
            )
            assert result.tier == 3, f"{action} should be tier 3 even with 0 scores"

    def test_tier_0_only_when_floor_allows(self, engine: ApprovalEngine) -> None:
        """Tier 0 is only possible when the floor rule allows it (floor <= 0)."""
        # knowledge_add has floor 1, so tier 0 is impossible
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier >= 1


# ── Tier Bin Boundaries ──────────────────────────────────────────────────────


class TestTierBins:
    def test_tier_0_for_low_score_no_floor(self, engine: ApprovalEngine) -> None:
        """Score < 0.15 with no floor → Tier 0."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 0

    def test_tier_1_boundary_lower(self, engine: ApprovalEngine) -> None:
        """Score >= 0.15 and < 0.4 with floor <= 1 → Tier 1."""
        # Need to craft a score of exactly 0.15
        # default_generic: 0.5*R + 0.3*U + 0.3*S = 0.15
        # Use R=0.3, U=0.0, S=0.0 → 0.5*0.3 = 0.15
        result = engine.evaluate(
            action_type="knowledge_add",  # floor=1, allows tier 1
            risk_score=0.3,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 1

    def test_tier_2_boundary(self, engine: ApprovalEngine) -> None:
        """Score >= 0.4 and < 0.75 with floor <= 2 → Tier 2."""
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
            profile="default_generic",
        )
        # 0.5*0.8 = 0.4 → tier 2
        assert result.tier == 2

    def test_tier_3_for_high_score(self, engine: ApprovalEngine) -> None:
        """Score >= 0.75 → Tier 3."""
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=1.0,
            urgency_score=1.0,
            scope_score=1.0,
        )
        # default_generic: 0.5+0.3+0.3 = 1.1 → clamped 1.0 → tier 3
        assert result.tier == 3


# ── Situational Modifiers ────────────────────────────────────────────────────


class TestSituationalModifiers:
    def test_recurrence_modifier(self, engine: ApprovalEngine) -> None:
        """5+ recurrences → -0.15 modifier."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.6,
            urgency_score=0.0,
            scope_score=0.0,
            recurrence_count=5,
        )
        result_no_mod = engine.evaluate(
            action_type="default_generic",
            risk_score=0.6,
            urgency_score=0.0,
            scope_score=0.0,
            recurrence_count=0,
        )
        assert result.composite_score < result_no_mod.composite_score

    def test_auto_allow_path_modifier(self, engine: ApprovalEngine) -> None:
        """Auto-allow path → -0.4 modifier."""
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
            auto_allow_path_matched=True,
        )
        result_no_mod = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
            auto_allow_path_matched=False,
        )
        assert result.composite_score < result_no_mod.composite_score

    def test_auto_allow_email_modifier(self, engine: ApprovalEngine) -> None:
        """Auto-allow email domain → -0.3 modifier."""
        result = engine.evaluate(
            action_type="send_email_non_whitelist",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
            auto_allow_email_domain_matched=True,
        )
        result_no_mod = engine.evaluate(
            action_type="send_email_non_whitelist",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
            auto_allow_email_domain_matched=False,
        )
        assert result.composite_score < result_no_mod.composite_score

    def test_first_time_action_modifier(self, engine: ApprovalEngine) -> None:
        """First-time action → +0.2 modifier."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            first_time_action=True,
        )
        assert result.composite_score == pytest.approx(0.2)

    def test_destructive_keyword_modifier(self, engine: ApprovalEngine) -> None:
        """Destructive keyword → +0.25 modifier."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            destructive_keyword_detected=True,
        )
        assert result.composite_score == pytest.approx(0.25)

    def test_secrets_exfil_forces_tier_3(self, engine: ApprovalEngine) -> None:
        """Secrets/exfil regex → force Tier 3 + manual review."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            secrets_exfil_detected=True,
        )
        assert result.tier == 3
        assert result.manual_review_required is True

    def test_combined_modifiers(self, engine: ApprovalEngine) -> None:
        """Multiple modifiers stack."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.5,
            urgency_score=0.5,
            scope_score=0.5,
            recurrence_count=5,  # -0.15
            first_time_action=True,  # +0.2
        )
        # 0.5*0.5 + 0.3*0.5 + 0.3*0.5 + (-0.15) + 0.2 = 0.25+0.15+0.15-0.15+0.2 = 0.6
        assert result.composite_score == pytest.approx(0.6)


# ── Expiry Rules ─────────────────────────────────────────────────────────────


class TestExpiry:
    def test_tier_0_never_expires(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 0
        assert result.expires_at is None

    def test_tier_1_expires_24h(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.3,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 1
        assert result.expires_at is not None
        ttl = result.expires_at - result.created_at
        assert ttl == pytest.approx(timedelta(hours=24), abs=timedelta(seconds=1))

    def test_tier_2_expires_48h(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 2
        assert result.expires_at is not None
        ttl = result.expires_at - result.created_at
        assert ttl == pytest.approx(timedelta(hours=48), abs=timedelta(seconds=1))

    def test_tier_3_expires_7d(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="system_patch",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 3
        assert result.expires_at is not None
        ttl = result.expires_at - result.created_at
        assert ttl == pytest.approx(timedelta(days=7), abs=timedelta(seconds=1))


# ── Batching Rules ───────────────────────────────────────────────────────────


class TestBatching:
    def test_batch_eligible_same_user_tier_profile_window(
        self, engine: ApprovalEngine
    ) -> None:
        """Same user, tier 0, same profile, within 10 min → batchable."""
        r1 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        r2 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        policy = engine.check_batch_eligibility(r1, r2)
        assert policy.eligible is True

    def test_batch_ineligible_different_user(self, engine: ApprovalEngine) -> None:
        r1 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        r2 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u2",
        )
        policy = engine.check_batch_eligibility(r1, r2)
        assert policy.eligible is False
        assert "user" in policy.reason.lower()

    def test_batch_ineligible_different_tier(self, engine: ApprovalEngine) -> None:
        r1 = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        r2 = engine.evaluate(
            action_type="system_patch",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        policy = engine.check_batch_eligibility(r1, r2)
        assert policy.eligible is False

    def test_batch_ineligible_different_profile(self, engine: ApprovalEngine) -> None:
        r1 = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
            profile="knowledge_save_auto_discovered",
        )
        r2 = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
            profile="email_send_trusted",
        )
        policy = engine.check_batch_eligibility(r1, r2)
        assert policy.eligible is False

    def test_batch_max_size_50(self, engine: ApprovalEngine) -> None:
        """Batch cannot exceed 50 items."""
        assert engine.max_batch_size == 50

    def test_batch_max_age_60_minutes(self, engine: ApprovalEngine) -> None:
        """Batch auto-splits after 60 minutes."""
        assert engine.max_batch_age_minutes == 60

    def test_batch_window_10_minutes(self, engine: ApprovalEngine) -> None:
        """Batching window is 10 minutes."""
        assert engine.batch_window_minutes == 10


# ── Tier Result Model ────────────────────────────────────────────────────────


class TestTierResult:
    def test_result_has_all_fields(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.5,
            urgency_score=0.3,
            scope_score=0.2,
        )
        assert result.tier in (0, 1, 2, 3)
        assert result.composite_score >= 0.0
        assert result.composite_score <= 1.0
        assert isinstance(result.floor_rule_applied, str | None)
        assert isinstance(result.manual_review_required, bool)
        assert result.created_at is not None

    def test_mfa_required_for_tier_3(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="system_patch",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 3
        assert result.mfa_required is True

    def test_mfa_not_required_for_tier_2(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="knowledge_add",
            risk_score=0.8,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 2
        assert result.mfa_required is False

    def test_cooldown_for_tier_3(self, engine: ApprovalEngine) -> None:
        result = engine.evaluate(
            action_type="system_patch",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.cooldown_seconds == 300  # 5 minutes


# ── Edge Cases ───────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_unknown_action_type_uses_default_floor(self, engine: ApprovalEngine) -> None:
        """Unknown action types get floor 0 (no minimum)."""
        result = engine.evaluate(
            action_type="some_future_action_xyz",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        # With zero scores and floor 0, should be tier 0
        assert result.tier == 0

    def test_all_modifiers_cancel_out(self, engine: ApprovalEngine) -> None:
        """Extreme modifiers should still produce a valid result."""
        result = engine.evaluate(
            action_type="default_generic",
            risk_score=0.5,
            urgency_score=0.5,
            scope_score=0.5,
            recurrence_count=100,  # -0.15
            auto_allow_path_matched=True,  # -0.4
            first_time_action=True,  # +0.2
            destructive_keyword_detected=True,  # +0.25
        )
        assert 0.0 <= result.composite_score <= 1.0
        assert result.tier in (0, 1, 2, 3)

    def test_floor_overrides_high_score(self, engine: ApprovalEngine) -> None:
        """A floor-2 action with score that would give tier 0 still gets tier 2."""
        result = engine.evaluate(
            action_type="deploy_tool",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
        )
        assert result.tier == 2

    def test_batching_policy_model(self, engine: ApprovalEngine) -> None:
        """BatchingPolicy has the expected fields."""
        r1 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        r2 = engine.evaluate(
            action_type="default_generic",
            risk_score=0.0,
            urgency_score=0.0,
            scope_score=0.0,
            user_id="u1",
        )
        policy = engine.check_batch_eligibility(r1, r2)
        assert hasattr(policy, "eligible")
        assert hasattr(policy, "reason")
