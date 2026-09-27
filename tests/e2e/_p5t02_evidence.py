"""P5-T02 structured evidence: the Core-4 offline verdict + drill evidence.

Shared by two consumers so the sandbox E2E and the daemon-host NIC-unplug
drill produce the same verdict shape:

- ``Core4Verdict`` — one row per core feature (``feature``, ``status``,
  ``detail``), with ``all_pass`` as the P5-T02 acceptance gate.
- ``DrillEvidence`` — the full drill report (probe transitions, core-4
  verdicts, flush deferral before, delivery after reconnect).

The record is intentionally plain dataclasses (JSON-serializable via
``asdict``) so ``scripts/offline_drill.sh`` can emit the same shape from a
daemon host without importing this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CORE4_FEATURES: tuple[str, ...] = ("chat", "email_queue", "knowledge_retrieve", "tasks")

PASS = "PASS"
FAIL = "FAIL"


@dataclass
class Core4Verdict:
    """One core feature's offline verdict (P5-T02 acceptance unit)."""

    feature: str
    status: str = PASS
    detail: str = ""

    def fail(self, detail: str) -> None:
        self.status = FAIL
        self.detail = detail


@dataclass
class DrillEvidence:
    """Full offline-drill report (same shape the host script prints)."""

    phase: str = "sandbox-e2e"
    probe_before: str = "offline"
    probe_after: str = "offline"
    core4: list[Core4Verdict] = field(default_factory=list)
    email_deferred_offline: int = 0
    email_sent_after_reconnect: int = 0
    attempts_consumed_offline: int = 0
    notes: list[str] = field(default_factory=list)

    def verdict(self, feature: str, detail: str = "") -> Core4Verdict:
        v = Core4Verdict(feature=feature, detail=detail)
        self.core4.append(v)
        return v

    @property
    def core4_pass(self) -> bool:
        return bool(self.core4) and all(c.status == PASS for c in self.core4)

    def summary(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "probe_before": self.probe_before,
            "probe_after": self.probe_after,
            "core4": {c.feature: f"{c.status}: {c.detail}".rstrip(": ") for c in self.core4},
            "core4_pass": self.core4_pass,
            "email_deferred_offline": self.email_deferred_offline,
            "email_sent_after_reconnect": self.email_sent_after_reconnect,
            "attempts_consumed_offline": self.attempts_consumed_offline,
            "notes": self.notes,
        }


__all__ = [
    "CORE4_FEATURES",
    "FAIL",
    "PASS",
    "DrillEvidence",
]
