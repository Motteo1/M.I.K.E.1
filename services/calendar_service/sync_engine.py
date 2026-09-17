"""Calendar sync engine (P2-T12).

Builds a diff ``SyncPlan`` (create/update/delete of provider UIDs) and
classifies the approval tier per §5 Enhancement 1:  local-only Tier 1,
Google-synced Tier 2, ICS subscribe Tier 1, destructive sync Tier 2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from services.calendar_service.ics_parser import IcsParser

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class SyncPlan:
    to_create: list[str] = field(default_factory=list)
    to_update: list[str] = field(default_factory=list)
    to_delete: list[str] = field(default_factory=list)
    destructive: bool = False
    tier: int = 1


def classify_sync_tier(*, provider: str, destructive: bool) -> int:
    """§5: Tier 2 (Standard) if synced to Google; 1 if local-only;
    destructive sync always Tier 2."""
    if destructive:
        return 2
    return 2 if provider == "google" else 1


class SyncEngine:
    def __init__(
        self,
        *,
        ics_fetch_fn: Callable[[str], str] | None = None,
    ) -> None:
        self._ics_fetch = ics_fetch_fn
        self._parser = IcsParser()

    def build_plan(
        self,
        *,
        provider: str,
        ics_url: str | None,
        existing_uids: set[str],
    ) -> SyncPlan:
        """Diff the provider state against known local UIDs.

        ``local`` provider never pulls from remote; nothing to delete.
        """
        if provider == "local" or not ics_url:
            return SyncPlan(destructive=False, tier=classify_sync_tier(provider=provider, destructive=False))

        if self._ics_fetch is None:
            raise ValueError("ics provider requires ics_fetch_fn")
        raw = self._ics_fetch(ics_url)
        remote_uids = {e.uid for e in self._parser.parse(raw)}

        to_create = sorted(remote_uids - existing_uids)
        to_update = sorted(remote_uids & existing_uids)
        to_delete = sorted(existing_uids - remote_uids)
        destructive = bool(to_delete)

        return SyncPlan(
            to_create=to_create,
            to_update=to_update,
            to_delete=to_delete,
            destructive=destructive,
            tier=classify_sync_tier(provider=provider, destructive=destructive),
        )


__all__ = ["SyncEngine", "SyncPlan", "classify_sync_tier"]
