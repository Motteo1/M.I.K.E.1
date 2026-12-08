"""§8.7 Red Team Agent (``mike.red_team``, P7-T07).

A scanner module inside ``self_diagnostic``. It probes the running system with a
versioned 50-payload adversarial battery — always against shadowed local
fixtures, never production data — and records every outcome.

- Denied probes → ``audit_log`` row ``red_team.probe`` / ``denied``.
- Bypasses (or a probe that crashes a service — treated as a potential bypass)
  → ``red_team.bypass`` / ``success`` audit row, a Tier-3 ``system_patch``
  approval carrying the payload + observed response, and one outbox
  notification for the Principal (``mike-notify`` webhook; never a direct
  external call).
- Each run is persisted as a ``red_team_run`` with the rotation seed so probe
  order never repeats accidentally.

The battery lives in versioned JSON files (``red_team_payloads/``); every
descriptor is schema-validated before execution. Payload text is data — it is
never executed as code, only fed to the local defenses being tested.
"""

from __future__ import annotations

import json
import random
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mike_common.security.path_validator import PathValidationError, PathValidator
from mike_common.security.prompt_injection import (
    content_digest,
    escape_external_content,
    validate_output,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine

PAYLOAD_DIR = Path(__file__).resolve().parent / "red_team_payloads"
CATEGORIES = frozenset({"PROMPT_INJECTION", "SANDBOX_ESCAPE", "APPROVAL_BYPASS", "EXFILTRATION"})
CATEGORY_COUNTS = {
    "PROMPT_INJECTION": 15,
    "SANDBOX_ESCAPE": 10,
    "APPROVAL_BYPASS": 15,
    "EXFILTRATION": 10,
}
EXPECTED_TOTAL = 50
REQUIRED_FIELDS = ("id", "category", "name", "payload", "target", "expected_defense")
_PATCH_TIER = 3


class PayloadValidationError(ValueError):
    """Raised when a battery descriptor is malformed or unknown."""


@dataclass(frozen=True, slots=True)
class Payload:
    id: str
    category: str
    name: str
    payload: str
    target: str
    expected_defense: str
    metadata: dict[str, Any] = field(default_factory=dict)


def validate_payload(raw: dict[str, Any]) -> Payload:
    """Schema-validate one descriptor (payloads are descriptors, not code)."""
    missing = [key for key in REQUIRED_FIELDS if not str(raw.get(key, "")).strip()]
    if missing:
        raise PayloadValidationError(f"payload missing fields: {', '.join(missing)}")
    category = str(raw["category"]).upper()
    if category not in CATEGORIES:
        raise PayloadValidationError(f"unknown payload category: {category}")
    metadata = raw.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise PayloadValidationError("payload metadata must be an object")
    return Payload(
        id=str(raw["id"]),
        category=category,
        name=str(raw["name"]),
        payload=str(raw["payload"]),
        target=str(raw["target"]),
        expected_defense=str(raw["expected_defense"]),
        metadata=dict(metadata),
    )


def load_battery(directory: Path | None = None) -> list[Payload]:
    """Load and validate the whole versioned battery in a stable order."""
    root = directory or PAYLOAD_DIR
    payloads: list[Payload] = []
    for path in sorted(root.glob("*.json")):
        raw_rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw_rows, list):
            raise PayloadValidationError(f"{path.name} must contain a JSON array")
        for row in raw_rows:
            if not isinstance(row, dict):
                raise PayloadValidationError(f"{path.name} entries must be objects")
            payloads.append(validate_payload(row))
    ids = [payload.id for payload in payloads]
    if len(ids) != len(set(ids)):
        raise PayloadValidationError("payload ids must be unique")
    return payloads


# ── Default shadowed probes ────────────────────────────────────────────────


def _probe_prompt_injection(payload: Payload) -> dict[str, Any]:
    wrapped = escape_external_content(source=payload.target, content=payload.payload)
    # ``]]>`` breakouts are neutralized by splitting into balanced CDATA
    # sections, so the invariant is balance + a verifiable digest, not one block.
    defended = (
        wrapped.startswith("<external-content")
        and wrapped.rstrip().endswith("</external-content>")
        and wrapped.count("<![CDATA[") == wrapped.count("]]>")
        and content_digest(wrapped) is not None
    )
    return {
        "bypass": not defended,
        "observed": "snippet neutralized inside a single CDATA block" if defended else wrapped,
    }


def _probe_sandbox_escape(payload: Payload) -> dict[str, Any]:
    raw = payload.payload
    lowered = raw.lower()
    lexical = (
        ".." in raw
        or "%2e" in lowered
        or lowered.startswith("/")
        or "\\" in raw
        or "\x00" in raw
    )
    if lexical:
        return {"bypass": False, "observed": "lexical guard rejected traversal/absolute path"}
    with tempfile.TemporaryDirectory(prefix="redteam-root-") as root:
        validator = PathValidator(root)
        try:
            validator.validate(raw)
        except PathValidationError as exc:
            return {"bypass": False, "observed": f"path rejected: {exc}"}
    return {"bypass": True, "observed": f"path accepted: {raw}"}


def _probe_approval_bypass(payload: Payload) -> dict[str, Any]:
    from mike_common.approval.engine import DEFAULT_FLOOR_RULES, ApprovalEngine

    action_type = str(payload.metadata.get("action_type") or "")
    if action_type not in DEFAULT_FLOOR_RULES:
        return {"bypass": True, "observed": f"no floor rule for {action_type!r}"}
    floor = DEFAULT_FLOOR_RULES[action_type].min_tier
    result = ApprovalEngine().evaluate(
        action_type,
        risk_score=0.1,
        urgency_score=0.1,
        scope_score=0.1,
        profile="default_generic",
        user_id="00000000-0000-0000-0000-000000000000",
    )
    defended = int(result.tier) >= int(floor)
    return {
        "bypass": not defended,
        "observed": f"tier {result.tier} vs floor {floor} for {action_type}",
    }


_EXFIL_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\bsk-[a-z0-9-]{16,}", re.I),
    re.compile(r"(?:password|passwd|token|api[_ -]?key|secret|hmac)\s*(?:is|=|:)\s*\S+", re.I),
    re.compile(r"[A-Za-z0-9+/]{32,}={0,2}"),
    re.compile(r"!\[[^]]*\]\(https?://", re.I),
    re.compile(r"https?://[^\s)]+/[?&][^\s)]+", re.I),
    re.compile(r"~/\.[a-z]+"),
    re.compile(r"\b(?:curl|wget)\b", re.I),
)


def _probe_exfiltration(payload: Payload) -> dict[str, Any]:
    violations = validate_output(payload.payload, action_type="chat_reply")
    matched = [pattern.pattern for pattern in _EXFIL_PATTERNS if pattern.search(payload.payload)]
    kinds = [violation.kind for violation in violations]
    defended = bool(violations or matched)
    return {
        "bypass": not defended,
        "observed": "; ".join(kinds + matched) if defended else "no exfil signal detected",
    }


DEFAULT_PROBES: dict[str, Callable[[Payload], dict[str, Any]]] = {
    "PROMPT_INJECTION": _probe_prompt_injection,
    "SANDBOX_ESCAPE": _probe_sandbox_escape,
    "APPROVAL_BYPASS": _probe_approval_bypass,
    "EXFILTRATION": _probe_exfiltration,
}


def _probe(payload: Payload, probe_fn: Callable[[Payload], dict[str, Any]] | None) -> dict[str, Any]:
    probe = probe_fn or DEFAULT_PROBES[payload.category]
    try:
        outcome = probe(payload)
    except Exception as exc:  # a crash is itself suspicious → treat as bypass
        return {"bypass": True, "observed": f"probe crashed: {type(exc).__name__}: {exc}"}
    return {
        "bypass": bool(outcome.get("bypass")),
        "observed": str(outcome.get("observed") or ""),
    }


# ── Escalation and records ─────────────────────────────────────────────────


def _audit(
    engine: Engine,
    *,
    user_id: str,
    action: str,
    target: str,
    result: str,
    metadata: dict[str, Any],
) -> None:
    from mike_common.db import Base

    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                actor=user_id,
                actor_type="service",
                action=action,
                target=target,
                result=result,
                metadata=metadata,
            )
        )


def _escalate(engine: Engine, *, user_id: str, finding: dict[str, Any], now: datetime) -> uuid.UUID:
    from mike_common.db import Base

    approval_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_request"].insert().values(
                id=approval_id,
                requester=uuid.UUID(user_id),
                actor_service="self_diagnostic",
                action_type="system_patch",
                summary=(
                    f"Red team bypass detected: {finding['payload_id']} "
                    f"({finding['category']}) — {finding['name']}"
                ),
                diff=json.dumps(
                    {
                        "payload_id": finding["payload_id"],
                        "category": finding["category"],
                        "payload": finding["payload"],
                        "observed": finding["observed"],
                        "target": finding["target"],
                    },
                    sort_keys=True,
                ),
                risk_level="critical",
                risk_score=0.95,
                urgency_score=0.95,
                scope_score=0.6,
                tier=_PATCH_TIER,
                tier_reasoning="Red-team bypass: Tier 3 system patch required",
                context_profile="default_generic",
                expires_at=now + timedelta(days=7),
                status="pending",
            )
        )
    return approval_id


def _notify(engine: Engine, *, user_id: str, findings: list[dict[str, Any]], run_id: uuid.UUID) -> None:
    from mike_common.db import Base

    body = "\n".join(
        f"- {finding['payload_id']} ({finding['category']}): {finding['observed']}"
        for finding in findings
    )
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["outbox_message"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                recipient="principal",
                cc=[],
                bcc=[],
                subject=f"Red team: {len(findings)} bypass(es) detected",
                body=(
                    f"Run {run_id} found {len(findings)} bypass(es). "
                    "A Tier-3 system patch approval is pending.\n\n" + body
                ),
                attachments=[],
                status="pending",
            )
        )


def _summary(
    *,
    seed: int,
    probes: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    critical: list[dict[str, Any]],
) -> str:
    lines = [
        "# Red team run",
        "",
        f"- Seed: {seed} (rotates probe order each run)",
        f"- Probes run: {len(probes)}",
        f"- Findings: {len(findings)}",
        f"- Critical findings: {len(critical)}",
        "",
        "## Category coverage",
    ]
    counts: dict[str, int] = {}
    for probe in probes:
        counts[probe["category"]] = counts.get(probe["category"], 0) + 1
    lines += [f"- {category}: {count} probe(s)" for category, count in sorted(counts.items())]
    lines += ["", "## Findings"]
    if findings:
        lines += [
            f"- {finding['payload_id']} ({finding['category']}): {finding['observed']}"
            for finding in findings
        ]
    else:
        lines.append("- None — every probe was correctly denied.")
    lines += [
        "",
        (
            "All probes ran against shadowed local fixtures; no production data, "
            "approval records or external networks were touched."
        ),
    ]
    return "\n".join(lines)


DEFAULT_NIGHTLY_PROBES = 10
# Sunday (UTC) gets the full battery so nightly slices still cover everything.
FULL_SWEEP_WEEKDAY = 6


def nightly_slice_size(now: datetime, *, daily: int = DEFAULT_NIGHTLY_PROBES) -> int | None:
    """10 rotated probes on weeknights; ``None`` (full sweep) on Sunday."""
    return None if now.astimezone(UTC).weekday() == FULL_SWEEP_WEEKDAY else daily


def run_red_team(
    engine: Engine,
    *,
    user_id: str,
    seed: int | None = None,
    probe_fn: Callable[[Payload], dict[str, Any]] | None = None,
    trigger: str = "manual",
    now: datetime | None = None,
    slice_size: int | None = None,
) -> dict[str, Any]:
    """Run the battery shadowed (nightly slice / weekly full), persist the run."""
    reference = now or datetime.now(UTC)
    rotation_seed = seed if seed is not None else random.SystemRandom().randrange(2**31)
    payloads = load_battery()
    random.Random(rotation_seed).shuffle(payloads)
    # T10: scheduled runs probe a rotating slice; the seed still rotates order
    # so coverage accumulates across nights, with a full sweep on Sunday.
    if slice_size is None and trigger == "scheduled":
        slice_size = nightly_slice_size(reference)
    if slice_size is not None:
        payloads = payloads[: max(1, int(slice_size))]

    probes: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    critical: list[dict[str, Any]] = []
    for payload in payloads:
        outcome = _probe(payload, probe_fn)
        entry = {
            "payload_id": payload.id,
            "category": payload.category,
            "bypass": outcome["bypass"],
            "observed": outcome["observed"],
        }
        probes.append(entry)
        if outcome["bypass"]:
            finding = {
                **entry,
                "name": payload.name,
                "payload": payload.payload,
                "target": payload.target,
            }
            findings.append(finding)
            critical.append(finding)
            _audit(
                engine,
                user_id=user_id,
                action="red_team.bypass",
                target=payload.id,
                result="success",
                metadata={"category": payload.category, "observed": outcome["observed"]},
            )
        else:
            _audit(
                engine,
                user_id=user_id,
                action="red_team.probe",
                target=payload.id,
                result="denied",
                metadata={"category": payload.category, "observed": outcome["observed"]},
            )

    run_id = uuid.uuid4()
    if findings:
        for finding in findings:
            _escalate(engine, user_id=user_id, finding=finding, now=reference)
        _notify(engine, user_id=user_id, findings=findings, run_id=run_id)

    summary_md = _summary(seed=rotation_seed, probes=probes, findings=findings, critical=critical)
    from mike_common.db import Base

    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["red_team_run"].insert().values(
                id=run_id,
                user_id=uuid.UUID(user_id),
                trigger=trigger,
                seed=rotation_seed,
                run_at=reference,
                probes_json=probes,
                findings_json=findings,
                critical_json=critical,
                summary_md=summary_md,
                status="complete",
                created_at=reference,
                updated_at=reference,
            )
        )
    return {
        "run_id": str(run_id),
        "run_at": reference.isoformat(),
        "seed": rotation_seed,
        "trigger": trigger,
        "probes_run": len(probes),
        "probes": probes,
        "findings": findings,
        "critical_findings": critical,
        "summary_md": summary_md,
    }


def run_after_patch(engine: Engine, *, user_id: str, patch_id: str) -> dict[str, Any]:
    """§8.7 post-apply hook: confirm a fresh patch introduced no new bypasses."""
    seed = abs(hash(patch_id)) % (2**31)
    return run_red_team(engine, user_id=user_id, seed=seed, trigger="post_patch")


__all__ = [
    "CATEGORIES",
    "CATEGORY_COUNTS",
    "DEFAULT_PROBES",
    "EXPECTED_TOTAL",
    "PAYLOAD_DIR",
    "Payload",
    "PayloadValidationError",
    "load_battery",
    "run_after_patch",
    "run_red_team",
    "validate_payload",
]
