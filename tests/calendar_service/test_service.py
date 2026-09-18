"""Tests for the Calendar Service (P2-T12).

ARCHITECTURE.md §2.10 (calendar_account / calendar_event), §3.8 (API
schemas), §5 Enhancement-1 tier routing:  local-only creates are Tier 1,
Google-synced creates are Tier 2, destructive sync is Tier 2.

All provider interaction (Google OAuth/HTTP, ICS over HTTP) sits behind
injectable boundaries — tests never open real sockets.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from services.calendar_service.ics_parser import (
    IcsParseError,
    IcsParser,
)
from services.calendar_service.oauth import (
    OAuthError,
    OAuthManager,
    OAuthTokens,
)
from services.calendar_service.reminders import (
    ReminderScheduler,
    compute_reminder_times,
)
from services.calendar_service.sync_engine import (
    SyncEngine,
    SyncPlan,
    classify_sync_tier,
)

# ── ICS parser ───────────────────────────────────────────────────────────


MINIMAL_ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:evt-1@example.com
DTSTAMP:20260916T090000Z
SUMMARY:Team Standup
DTSTART:20260917T100000Z
DTEND:20260917T103000Z
END:VEVENT
END:VCALENDAR
"""


class TestIcsParser:
    def test_parse_minimal(self) -> None:
        events = IcsParser().parse(MINIMAL_ICS)
        assert len(events) == 1
        assert events[0].uid == "evt-1@example.com"
        assert events[0].summary == "Team Standup"

    def test_parse_start_end(self) -> None:
        events = IcsParser().parse(MINIMAL_ICS)
        assert events[0].start == datetime(2026, 9, 17, 10, 0, tzinfo=UTC)
        assert events[0].end == datetime(2026, 9, 17, 10, 30, tzinfo=UTC)

    def test_parse_multiple_events(self) -> None:
        ics = MINIMAL_ICS.replace(
            "END:VEVENT",
            "END:VEVENT\nBEGIN:VEVENT\nUID:evt-2\nDTSTAMP:20260916T090000Z\n"
            "SUMMARY:Lunch\nDTSTART:20260917T120000Z\nDTEND:20260917T130000Z\n"
            "END:VEVENT",
        )
        events = IcsParser().parse(ics)
        assert len(events) == 2
        assert {e.summary for e in events} == {"Team Standup", "Lunch"}

    def test_description_and_location(self) -> None:
        ics = MINIMAL_ICS.replace(
            "DTEND",
            "DESCRIPTION:Daily sync about things\nLOCATION:Room 4\nDTEND",
        )
        events = IcsParser().parse(ics)
        assert events[0].description == "Daily sync about things"
        assert events[0].location == "Room 4"

    def test_folded_lines(self) -> None:
        ics = MINIMAL_ICS.replace(
            "SUMMARY:Team Standup",
            "SUMMARY:Team Standup\n  (weekly)",
        )
        events = IcsParser().parse(ics)
        assert events[0].summary == "Team Standup (weekly)"

    def test_recurrence_rule(self) -> None:
        ics = MINIMAL_ICS.replace(
            "DTEND",
            "RRULE:FREQ=WEEKLY;BYDAY=TH\nDTEND",
        )
        events = IcsParser().parse(ics)
        assert events[0].recurrence_rule == "FREQ=WEEKLY;BYDAY=TH"

    def test_all_day_date_value(self) -> None:
        ics = MINIMAL_ICS.replace(
            "DTSTART:20260917T100000Z",
            "DTSTART;VALUE=DATE:20260917",
        ).replace(
            "DTEND:20260917T103000Z",
            "DTEND;VALUE=DATE:20260918",
        )
        events = IcsParser().parse(ics)
        assert events[0].all_day is True
        assert events[0].start == datetime(2026, 9, 17, 0, 0, tzinfo=UTC)

    def test_empty_calendar(self) -> None:
        assert IcsParser().parse("BEGIN:VCALENDAR\nEND:VCALENDAR\n") == []

    def test_malformed_raises(self) -> None:
        with pytest.raises(IcsParseError):
            IcsParser().parse("this is not ics at all")

    def test_event_missing_uid_skipped(self) -> None:
        ics = MINIMAL_ICS.replace("UID:evt-1@example.com\n", "")
        events = IcsParser().parse(ics)
        assert events == []


# ── OAuth ────────────────────────────────────────────────────────────────


class TestOAuthManager:
    def test_authorization_url_contains_params(self) -> None:
        mgr = OAuthManager(client_id="cid", client_secret="sec")
        url = mgr.authorization_url(state="xyz")
        assert "client_id=cid" in url
        assert "state=xyz" in url
        assert "response_type=code" in url
        assert "access_type=offline" in url

    def test_exchange_tokens(self) -> None:
        captured: dict[str, Any] = {}

        def _exchange(payload: dict[str, str]) -> dict[str, Any]:
            captured.update(payload)
            return {"access_token": "at", "refresh_token": "rt", "expires_in": 3600}

        mgr = OAuthManager(client_id="cid", client_secret="sec", exchange_fn=_exchange)
        tokens = mgr.exchange_code(code="abc", redirect_uri="urn:ietf:wg:oauth:2.0:oob")
        assert tokens.access_token == "at"
        assert tokens.refresh_token == "rt"
        assert captured["code"] == "abc"
        assert captured["grant_type"] == "authorization_code"

    def test_refresh_uses_refresh_token(self) -> None:
        captured: dict[str, Any] = {}

        def _refresh(payload: dict[str, str]) -> dict[str, Any]:
            captured.update(payload)
            return {"access_token": "at2", "expires_in": 3600}

        mgr = OAuthManager(client_id="cid", client_secret="sec", refresh_fn=_refresh)
        tokens = mgr.refresh(OAuthTokens(access_token="old", refresh_token="r1", expires_at=0))
        assert tokens.access_token == "at2"
        assert captured["refresh_token"] == "r1"
        assert captured["grant_type"] == "refresh_token"

    def test_expired_detection(self) -> None:
        soon = OAuthTokens(access_token="a", refresh_token="r",
                           expires_at=datetime.now(UTC).timestamp() + 3600)
        expired = OAuthTokens(access_token="a", refresh_token="r", expires_at=0)
        mgr = OAuthManager(client_id="c", client_secret="s")
        assert mgr.is_expired(soon) is False
        assert mgr.is_expired(expired) is True

    def test_exchange_http_error_raises(self) -> None:
        def _boom(payload: dict[str, str]) -> dict[str, Any]:
            raise OSError("connection failed")

        mgr = OAuthManager(client_id="c", client_secret="s", exchange_fn=_boom)
        with pytest.raises(OAuthError):
            mgr.exchange_code(code="abc", redirect_uri="x")

    def test_missing_refresh_token_raises(self) -> None:
        def _no_refresh(payload: dict[str, str]) -> dict[str, Any]:
            return {"access_token": "at", "expires_in": 3600}

        mgr = OAuthManager(client_id="c", client_secret="s", exchange_fn=_no_refresh)
        with pytest.raises(OAuthError):
            mgr.exchange_code(code="abc", redirect_uri="x")

    def test_refresh_without_refresh_token_raises(self) -> None:
        mgr = OAuthManager(client_id="c", client_secret="s")
        tokens = OAuthTokens(access_token="a", refresh_token=None, expires_at=0)
        with pytest.raises(OAuthError):
            mgr.refresh(tokens)

    def test_refresh_falls_back_to_existing_token(self) -> None:
        def _refresh(payload: dict[str, str]) -> dict[str, Any]:
            return {"access_token": "new", "expires_in": 60}

        mgr = OAuthManager(client_id="c", client_secret="s", refresh_fn=_refresh)
        tokens = OAuthTokens(access_token="old", refresh_token="r1", expires_at=0)
        refreshed = mgr.refresh(tokens)
        assert refreshed.access_token == "new"
        assert refreshed.refresh_token == "r1"  # preserved

    def test_http_error_status_raises(self) -> None:
        import httpx
        import respx

        with respx.mock:
            respx.post("https://oauth2.googleapis.com/token").mock(
                return_value=httpx.Response(400, json={"error": "bad_request"})
            )
            mgr = OAuthManager(client_id="c", client_secret="s")
            with pytest.raises(OAuthError):
                mgr.exchange_code(code="abc", redirect_uri="x")

    def test_http_success_roundtrip(self) -> None:
        import httpx
        import respx

        with respx.mock:
            respx.post("https://oauth2.googleapis.com/token").mock(
                return_value=httpx.Response(
                    200,
                    json={"access_token": "ok", "refresh_token": "r", "expires_in": 3600},
                )
            )
            mgr = OAuthManager(client_id="c", client_secret="s")
            tokens = mgr.exchange_code(code="abc", redirect_uri="x")
            assert tokens.access_token == "ok"

    def test_naive_datetimes_accepted(self) -> None:
        import time as _time

        scheduler = ReminderScheduler()
        naive_start = datetime.now() + timedelta(hours=3)
        jobs = scheduler.schedule(event_id="n1", start=naive_start, reminder_minutes=[30])
        assert len(jobs) == 1
        _ = _time


# ── sync tier classification ─────────────────────────────────────────────


class TestSyncTier:
    """§5 Enhancement 1: local-only Tier 1, Google-synced Tier 2,
    destructive sync Tier 2."""

    def test_local_create_tier1(self) -> None:
        assert classify_sync_tier(provider="local", destructive=False) == 1

    def test_google_create_tier2(self) -> None:
        assert classify_sync_tier(provider="google", destructive=False) == 2

    def test_ics_subscribe_tier1(self) -> None:
        assert classify_sync_tier(provider="ics", destructive=False) == 1

    def test_destructive_sync_tier2(self) -> None:
        assert classify_sync_tier(provider="google", destructive=True) == 2
        assert classify_sync_tier(provider="local", destructive=True) == 2


class TestSyncEngine:
    def test_plan_pull_from_ics(self) -> None:
        def _fetch_ics(url: str) -> str:
            return MINIMAL_ICS

        engine = SyncEngine(ics_fetch_fn=_fetch_ics)
        plan = engine.build_plan(
            provider="ics", ics_url="https://example.com/cal.ics", existing_uids=set()
        )
        assert isinstance(plan, SyncPlan)
        assert plan.to_create == ["evt-1@example.com"]
        assert plan.to_update == []
        assert plan.to_delete == []

    def test_plan_detects_updates_and_deletes(self) -> None:
        engine = SyncEngine(ics_fetch_fn=lambda url: MINIMAL_ICS)
        plan = engine.build_plan(
            provider="ics",
            ics_url="x",
            existing_uids={"evt-1@example.com", "gone@example.com"},
        )
        # evt-1 still present → update; gone → delete
        assert plan.to_update == ["evt-1@example.com"]
        assert plan.to_delete == ["gone@example.com"]

    def test_destructive_plan_requires_approval(self) -> None:
        engine = SyncEngine(ics_fetch_fn=lambda url: MINIMAL_ICS)
        plan = engine.build_plan(
            provider="ics",
            ics_url="x",
            existing_uids={"gone@example.com"},
        )
        assert plan.destructive is True
        assert plan.tier == 2

    def test_local_sync_never_pulls_remote(self) -> None:
        engine = SyncEngine(ics_fetch_fn=lambda url: (_ for _ in ()).throw(AssertionError("called")))
        plan = engine.build_plan(provider="local", ics_url=None, existing_uids=set())
        assert plan.to_create == []
        assert plan.destructive is False


# ── reminders ────────────────────────────────────────────────────────────


class TestReminders:
    def test_default_reminder_minutes(self) -> None:
        start = datetime(2026, 9, 17, 10, 0, tzinfo=UTC)
        times = compute_reminder_times(start, [15, 60])
        assert times == [
            datetime(2026, 9, 17, 9, 0, tzinfo=UTC),
            datetime(2026, 9, 17, 9, 45, tzinfo=UTC),
        ]

    def test_empty_reminders(self) -> None:
        start = datetime.now(UTC)
        assert compute_reminder_times(start, []) == []

    def test_scheduler_creates_jobs(self) -> None:
        # Anchored relative to ``now`` so the test cannot time-bomb: the
        # event is 2h in the future, reminder fires 15 min before start.
        now = datetime.now(UTC)
        start = now + timedelta(hours=2)
        scheduler = ReminderScheduler()
        jobs = scheduler.schedule(
            event_id="e1", start=start, reminder_minutes=[15], now=now
        )
        assert len(jobs) == 1
        assert jobs[0].event_id == "e1"
        assert jobs[0].fire_at == start - timedelta(minutes=15)

    def test_scheduler_cancels_reminders(self) -> None:
        scheduler = ReminderScheduler()
        scheduler.schedule(event_id="e1",
                           start=datetime.now(UTC) + timedelta(hours=5),
                           reminder_minutes=[15, 60])
        scheduler.cancel(event_id="e1")
        assert scheduler.due_jobs(now=datetime.now(UTC)) == []

    def test_scheduler_due_jobs_window(self) -> None:
        # Same relative-time anchoring: fire_at is 1h before the (future) start.
        now = datetime.now(UTC)
        start = now + timedelta(hours=10)
        fire_at = start - timedelta(hours=1)  # 9h from now
        scheduler = ReminderScheduler()
        scheduler.schedule(
            event_id="e1", start=start, reminder_minutes=[60], now=now
        )
        # 8h30m from now with a 15-min window: horizon 8h45m < fire time 9h — not due
        assert scheduler.due_jobs(
            now=now + timedelta(hours=8, minutes=30), window_s=15 * 60
        ) == []
        # 8h50m from now: horizon 9h05m >= fire time 9h — due
        due = scheduler.due_jobs(
            now=now + timedelta(hours=8, minutes=50), window_s=15 * 60
        )
        assert len(due) == 1
        assert due[0].event_id == "e1"
        # overdue jobs (fire_at in the past) are always due
        overdue = scheduler.due_jobs(now=fire_at + timedelta(minutes=5))
        assert len(overdue) == 1

    def test_past_event_no_reminder(self) -> None:
        scheduler = ReminderScheduler()
        start = datetime.now(UTC) - timedelta(hours=2)
        jobs = scheduler.schedule(event_id="past", start=start, reminder_minutes=[15, 60])
        assert jobs == []
