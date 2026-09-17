"""RFC5545 ICS parsing (P2-T12).

Handles the subset of iCalendar the Calendar Service needs: VEVENT
blocks, folded continuation lines, ``VALUE=DATE`` all-day fields,
RRULE, DESCRIPTION/LOCATION/UID/SUMMARY.  Malformed input raises
``IcsParseError``; events without a UID are skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


class IcsParseError(Exception):
    """Raised when the ICS payload is not parseable iCalendar data."""


@dataclass(frozen=True)
class ParsedIcsEvent:
    uid: str
    summary: str
    start: datetime
    end: datetime
    description: str | None = None
    location: str | None = None
    recurrence_rule: str | None = None
    all_day: bool = False


_DT_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z?$")
_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")


def _unfold(raw: str) -> list[str]:
    """Unfold RFC5545 folded lines (continuation starts with space/tab)."""
    unfolded: list[str] = []
    for line in raw.splitlines():
        if line[:1] in (" ", "\t") and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    return unfolded


def _parse_dt(value: str, *, date_only: bool) -> datetime:
    if date_only:
        m = _DATE_RE.match(value)
        if m is None:
            raise IcsParseError(f"invalid DATE value: {value!r}")
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return datetime(y, mo, d, 0, 0, tzinfo=UTC)
    m = _DT_RE.match(value)
    if m is None:
        raise IcsParseError(f"invalid DATE-TIME value: {value!r}")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    h, mi, s = int(m.group(4)), int(m.group(5)), int(m.group(6))
    return datetime(y, mo, d, h, mi, s, tzinfo=UTC)


def _parse_prop(line: str) -> tuple[str, dict[str, str], str]:
    """Split ``NAME;PARAM=V;PARAM2=V2:value`` into (name, params, value)."""
    if ":" not in line:
        raise IcsParseError(f"malformed content line: {line!r}")
    head, _, value = line.partition(":")
    parts = head.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, _, v = p.partition("=")
            params[k.upper()] = v
    return name, params, value


class IcsParser:
    def parse(self, raw: str) -> list[ParsedIcsEvent]:
        if "BEGIN:VCALENDAR" not in raw.replace(" ", ""):
            raise IcsParseError("missing VCALENDAR wrapper")

        events: list[ParsedIcsEvent] = []
        current: dict[str, Any] | None = None
        for line in _unfold(raw):
            if not line.strip():
                continue
            name, params, value = _parse_prop(line)
            if name == "BEGIN" and value.upper() == "VEVENT":
                current = {}
                continue
            if name == "END" and value.upper() == "VEVENT":
                if current is not None and current.get("uid"):
                    date_only = bool(current.get("date_only"))
                    events.append(
                        ParsedIcsEvent(
                            uid=str(current["uid"]),
                            summary=str(current.get("summary", "")),
                            start=_parse_dt(str(current["dtstart"]), date_only=date_only),
                            end=_parse_dt(str(current["dtend"]), date_only=date_only),
                            description=current.get("description"),
                            location=current.get("location"),
                            recurrence_rule=current.get("rrule"),
                            all_day=date_only,
                        )
                    )
                current = None
                continue
            if current is not None:
                if name == "UID":
                    current["uid"] = value
                elif name == "SUMMARY":
                    current["summary"] = value
                elif name == "DESCRIPTION":
                    current["description"] = value or None
                elif name == "LOCATION":
                    current["location"] = value or None
                elif name == "RRULE":
                    current["rrule"] = value
                elif name in ("DTSTART", "DTEND"):
                    current[name.lower()] = value
                    if params.get("VALUE", "").upper() == "DATE":
                        current["date_only"] = True
        return events


__all__ = ["IcsParseError", "IcsParser", "ParsedIcsEvent"]
