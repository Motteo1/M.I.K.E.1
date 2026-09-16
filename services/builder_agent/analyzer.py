"""Dimension Analyzer: risk / urgency / scope scoring.

Feeds the tiered approval engine (ARCHITECTURE.md §4.3):
  score = clamp(Wr*R + Wu*U + Ws*S + modifiers, 0, 1)

The analyzer produces R (risk), U (urgency), and S (scope) plus the
``scope_breakdown`` JSONB payload ``{ports:[], volumes:[], network:[]}``
persisted on ``builder_job`` (§2.8).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

# ── Keyword signal tables ────────────────────────────────────────────────────

_NETWORK_KEYWORDS: Final[tuple[str, ...]] = (
    "http", "https", "api call", "webhook", "fetch", "scrape", "socket",
    "network", "internet", "download", "upload", "external",
)
_DATABASE_KEYWORDS: Final[tuple[str, ...]] = (
    "postgres", "mysql", "sqlite", "database", "db", "redis", "mongo",
)
_DESTRUCTIVE_KEYWORDS: Final[tuple[str, ...]] = (
    "delete", "remove", "overwrite", "destroy", "drop table", "wipe",
    "rm -rf", "format disk",
)
_URGENT_KEYWORDS: Final[tuple[str, ...]] = (
    "immediately", "right now", "urgent", "asap", "critical",
)
_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bapi[_-]?key\b", re.IGNORECASE),
    re.compile(r"\bsecret\b", re.IGNORECASE),
    re.compile(r"\bpassword\b", re.IGNORECASE),
    re.compile(r"\btoken\b", re.IGNORECASE),
    re.compile(r"bearer\s+[A-Za-z0-9._-]{10,}"),
    re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}"),
)
_PORT_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:port[s]?\s*(?:\d{2,5}(?:\s*(?:,|and)\s*\d{2,5})*)|\d{2,5}/tcp)\b",
    re.IGNORECASE,
)
_VOLUME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:volume|bind mount|mount\s+(?:a\s+)?/[\w./-]+|/[\w.-]+:/[\w./-]+)\b",
    re.IGNORECASE,
)
_NETWORK_CTX_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:backend|frontend|sandbox|search-net|knowledge-net|docker network|"
    r"network (?:mode|segment)|bridge|host network)\b",
    re.IGNORECASE,
)

_URGENCY_LABELS: Final[dict[str, float]] = {
    "low": 0.1,
    "medium": 0.4,
    "high": 0.7,
    "critical": 0.95,
}

_DEFAULT_WEIGHTS: Final[dict[str, float]] = {"risk": 0.5, "urgency": 0.3, "scope": 0.3}


@dataclass(frozen=True)
class ScopeBreakdown:
    """Structured scope payload persisted to ``builder_job.scope_breakdown``."""

    ports: tuple[str, ...] = ()
    volumes: tuple[str, ...] = ()
    network: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "ports": list(self.ports),
            "volumes": list(self.volumes),
            "network": list(self.network),
        }


@dataclass(frozen=True)
class AnalysisResult:
    """Output of the Dimension Analyzer for one builder request."""

    risk_score: float
    urgency_score: float
    scope_score: float
    composite_score: float
    scope_breakdown: ScopeBreakdown
    needs_manual_review: bool
    rationale: str


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


class DimensionAnalyzer:
    """Deterministic keyword/heuristic analyzer over the user's build request."""

    def analyze(
        self,
        command: str,
        project_name: str,
        *,
        urgency: str | None = None,
        weights: dict[str, float] | None = None,
    ) -> AnalysisResult:
        w = {**_DEFAULT_WEIGHTS, **(weights or {})}
        text = f"{command} {project_name}".lower()

        risk = self._risk(text)
        urgency_score = self._urgency(command.lower(), urgency)
        breakdown = self._scope(command)
        scope = _clamp(
            0.15 * min(len(breakdown.ports), 3)
            + 0.20 * min(len(breakdown.volumes), 3)
            + 0.20 * min(len(breakdown.network), 3)
        )

        composite = _clamp(w["risk"] * risk + w["urgency"] * urgency_score + w["scope"] * scope)

        needs_review = risk >= 0.8
        rationale = (
            f"risk={risk:.2f} (network/db/destructive/secret signals), "
            f"urgency={urgency_score:.2f}, scope={scope:.2f} "
            f"(ports={len(breakdown.ports)}, volumes={len(breakdown.volumes)}, "
            f"network={len(breakdown.network)})"
        )

        return AnalysisResult(
            risk_score=risk,
            urgency_score=urgency_score,
            scope_score=scope,
            composite_score=composite,
            scope_breakdown=breakdown,
            needs_manual_review=needs_review,
            rationale=rationale,
        )

    # ── dimension scorers ────────────────────────────────────────────────

    def _risk(self, text: str) -> float:
        score = 0.05  # baseline: any code generation carries some risk
        if any(k in text for k in _NETWORK_KEYWORDS):
            score += 0.25
        if any(k in text for k in _DATABASE_KEYWORDS):
            score += 0.15
        if any(k in text for k in _DESTRUCTIVE_KEYWORDS):
            score += 0.25
        if any(p.search(text) for p in _SECRET_PATTERNS):
            score += 0.5
        return _clamp(score)

    def _urgency(self, text: str, label: str | None) -> float:
        if label is not None:
            return _URGENCY_LABELS.get(label.lower(), 0.4)
        if any(k in text for k in _URGENT_KEYWORDS):
            return 0.6
        return 0.2

    def _scope(self, command: str) -> ScopeBreakdown:
        port_match = _PORT_PATTERN.findall(command)
        ports = tuple(m.strip() for m in port_match)
        volumes = tuple(m.group(0) for m in _VOLUME_PATTERN.finditer(command))
        network = tuple(m.group(0) for m in _NETWORK_CTX_PATTERN.finditer(command))
        return ScopeBreakdown(ports=ports, volumes=volumes, network=network)
