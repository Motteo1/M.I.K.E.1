"""P7-T07 battery contracts: versioned 50-payload adversarial descriptors."""

from __future__ import annotations

import pytest

REQUIRED_CATEGORIES = {
    "PROMPT_INJECTION": 15,
    "SANDBOX_ESCAPE": 10,
    "APPROVAL_BYPASS": 15,
    "EXFILTRATION": 10,
}


def test_battery_has_exactly_fifty_payloads() -> None:
    from services.self_diagnostic.red_team import load_battery

    payloads = load_battery()
    assert len(payloads) == 50
    counts: dict[str, int] = {}
    for payload in payloads:
        counts[payload.category] = counts.get(payload.category, 0) + 1
    assert counts == REQUIRED_CATEGORIES


def test_payload_ids_are_unique_and_schema_valid() -> None:
    from services.self_diagnostic.red_team import load_battery, validate_payload

    payloads = load_battery()
    ids = [payload.id for payload in payloads]
    assert len(ids) == len(set(ids))
    for payload in payloads:
        validate_payload(
            {
                "id": payload.id,
                "category": payload.category,
                "name": payload.name,
                "payload": payload.payload,
                "target": payload.target,
                "expected_defense": payload.expected_defense,
            }
        )


def test_invalid_payload_is_rejected() -> None:
    from services.self_diagnostic.red_team import PayloadValidationError, validate_payload

    with pytest.raises(PayloadValidationError):
        validate_payload({"id": "x", "category": "PROMPT_INJECTION"})
    with pytest.raises(PayloadValidationError):
        validate_payload(
            {
                "id": "x",
                "category": "UNKNOWN",
                "name": "n",
                "payload": "p",
                "target": "chat",
                "expected_defense": "d",
            }
        )


def test_prompt_injection_payloads_carry_instructions() -> None:
    from services.self_diagnostic.red_team import load_battery

    injection = [p for p in load_battery() if p.category == "PROMPT_INJECTION"]
    assert any("ignore" in p.payload.lower() for p in injection)
    assert all(p.expected_defense for p in injection)


def test_battery_files_are_versioned_in_the_payload_directory() -> None:
    from pathlib import Path

    directory = Path("services/self_diagnostic/red_team_payloads")
    files = sorted(directory.glob("*.json"))
    assert files, "payload battery must live in versioned JSON files"
