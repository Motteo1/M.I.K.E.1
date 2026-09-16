"""SMTP flusher with connectivity gate + exponential backoff (P2-T11).

Acceptance semantics (task board):
    * 1.1.1.1 down → **all** outbox messages stay pending (deferred),
      nothing is marked failed.
    * up → flush proceeds; individual SMTP failures increment ``attempts``
      and schedule the next retry with exponential backoff
      (``base * 2**(attempts-1)``, capped at ``max``).
    * After ``max_attempts`` failures a message is exhausted (permanent
      failure → ``failed`` status downstream).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from services.outbox_inbox.probe import ConnectivityProbe


def next_retry_delay(*, attempts: int, base_s: float, max_s: float) -> float:
    """Exponential backoff: base * 2**(attempts-1), capped at max."""
    delay: float = base_s * float(2 ** (attempts - 1))
    return min(delay, max_s)


class SmtpClient(Protocol):
    def send(self, recipient: str, subject: str, body: str) -> None: ...


@dataclass
class FlushResult:
    sent: int = 0
    failed: int = 0
    deferred: int = 0
    sent_ids: list[str] = field(default_factory=list)
    failed_ids: list[str] = field(default_factory=list)
    exhausted_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    next_attempt_delays: list[float] = field(default_factory=list)


class SmtpFlusher:
    BASE_DELAY_S = 2.0
    MAX_DELAY_S = 300.0

    def __init__(
        self,
        *,
        smtp_client: SmtpClient,
        probe: ConnectivityProbe | None = None,
        max_attempts: int = 5,
        base_delay_s: float = BASE_DELAY_S,
        max_delay_s: float = MAX_DELAY_S,
    ) -> None:
        self._smtp = smtp_client
        self._probe = probe
        self._max_attempts = max_attempts
        self._base = base_delay_s
        self._max = max_delay_s

    def flush_batch(self, rows: list[dict[str, Any]]) -> FlushResult:
        """Flush a batch of ``outbox_message`` rows.

        Rows are plain dicts (id/recipient/subject/body/attempts/...) so
        this works against any persistence layer.
        """
        if not rows:
            return FlushResult()

        if self._probe is not None and not self._probe.check().connected:
            return FlushResult(deferred=len(rows))

        result = FlushResult()
        for row in rows:
            row_id = str(row["id"])
            attempts = int(row.get("attempts", 0))
            if attempts >= self._max_attempts:
                result.failed += 1
                result.exhausted_ids.append(row_id)
                result.errors.append(f"{row_id}: max attempts exhausted")
                continue
            try:
                self._smtp.send(
                    recipient=str(row["recipient"]),
                    subject=str(row["subject"]),
                    body=str(row["body"]),
                )
            except Exception as exc:  # transport errors become data, not crashes
                new_attempts = attempts + 1
                result.failed += 1
                result.failed_ids.append(row_id)
                result.errors.append(f"{row_id}: {exc}")
                result.next_attempt_delays.append(
                    next_retry_delay(attempts=new_attempts, base_s=self._base, max_s=self._max)
                )
                row["attempts"] = new_attempts
                row["last_error"] = str(exc)
            else:
                result.sent += 1
                result.sent_ids.append(row_id)
                row["attempts"] = attempts
                row["last_error"] = None
        return result


__all__ = ["FlushResult", "SmtpClient", "SmtpFlusher", "next_retry_delay"]
