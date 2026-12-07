"""Window parsing shared by the read-only digest endpoints.

The n8n workflows pass relative points such as ``-7d``, ``-24h``, ``now`` and
``+24h``. Absolute ISO-8601 timestamps are accepted too, so a caller can pin an
exact window.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

__all__ = ["parse_point"]

_UNITS = {"h": "hours", "d": "days", "m": "minutes", "w": "weeks"}


def parse_point(raw: str, *, now: datetime | None = None) -> datetime:
    """``now``/``±<n><h|d|m|w>``/ISO timestamp → aware datetime."""
    reference = now or datetime.now(UTC)
    value = raw.strip()
    if value == "now":
        return reference
    # ``+`` arrives as a space in an unencoded query string (n8n sends
    # ``to=+24h`` literally), so a missing sign after strip() means "ahead".
    if len(value) > 1 and value[-1] in _UNITS and value[0] not in "+-":
        value = "+" + value
    if len(value) > 1 and value[0] in "+-" and value[-1] in _UNITS:
        try:
            amount = int(value[1:-1])
        except ValueError as exc:
            raise ValueError(f"invalid relative time: {raw!r}") from exc
        delta = timedelta(**{_UNITS[value[-1]]: amount})
        return reference + delta if value[0] == "+" else reference - delta
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid time: {raw!r}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
