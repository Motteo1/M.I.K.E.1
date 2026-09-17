"""Calendar Service (P2-T12).

Google OAuth2 flow, ICS subscription parsing, local provider, sync with
approval-tier classification, reminder scheduling — per
ARCHITECTURE.md §2.10, §3.8, §5 Enhancement 1.
"""

from services.calendar_service.ics_parser import (
    IcsParseError,
    IcsParser,
    ParsedIcsEvent,
)
from services.calendar_service.oauth import (
    OAuthError,
    OAuthManager,
    OAuthTokens,
)
from services.calendar_service.reminders import (
    ReminderJob,
    ReminderScheduler,
    compute_reminder_times,
)
from services.calendar_service.sync_engine import (
    SyncEngine,
    SyncPlan,
    classify_sync_tier,
)

__all__ = [
    "IcsParseError",
    "IcsParser",
    "OAuthError",
    "OAuthManager",
    "OAuthTokens",
    "ParsedIcsEvent",
    "ReminderJob",
    "ReminderScheduler",
    "SyncEngine",
    "SyncPlan",
    "classify_sync_tier",
    "compute_reminder_times",
]
