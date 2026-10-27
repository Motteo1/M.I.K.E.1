"""Release-readiness gate for the provisioning fixes (structural, RED first).

Locks the three invariants whose absence let a non-startable stack and
committable credential material sit behind a fully green test run:

  - **every subscribed secret is defined**: a service may only reference a
    ``secrets:`` entry the top-level ``secrets:`` block actually declares. A
    dangling reference invalidates the entire project — ``docker compose
    config`` exits 1 and no container can be created. That is how
    ``outbox-inbox`` came to reference ``smtp_host`` / ``smtp_port``: setup.sh
    provisions both files, but the compose file never declared them.
  - **generated artefacts are never committable**: ``env.runtime`` (real API
    keys) and ``docker/secrets/`` (private keys, passwords) are materialised
    into the working tree by setup.sh, so git must ignore them *before* any
    provisioning run. Without this a broad ``git add`` stages live credentials.
  - **the builder envelope stays host-tunable**: the §4.5 defaults stay 8g /
    6.0, but a daemon exposing fewer CPUs must be able to lower them — the
    runtime refuses to create the container at all otherwise.

Runs without a Docker daemon (structural); the daemon-level proof is
``make smoke`` on the target host (GREEN_LIGHT_CHECKLIST item 7).
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - fixed argv, read-only git probes
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
GITIGNORE = REPO / ".gitignore"

#: Artefacts setup.sh materialises in the working tree; none may be committable.
GENERATED_ARTEFACTS = (
    "env.runtime",
    "docker/secrets/jwt_private_key.pem",
)

#: The §4.5 envelope: (compose key, override variable, shipped default).
BUILDER_ENVELOPE = (
    ("mem_limit", "MIKE_BUILDER_MEM", "8g"),
    ("cpus", "MIKE_BUILDER_CPUS", "6.0"),
)


def load_compose() -> dict[str, Any]:
    spec = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    assert isinstance(spec, dict) and "services" in spec, "compose must parse"
    out: dict[str, Any] = spec
    return out


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return load_compose()


def services(compose: dict[str, Any]) -> dict[str, Any]:
    raw = compose["services"]
    assert isinstance(raw, dict), "compose services must be a mapping"
    out: dict[str, Any] = raw
    return out


def subscribed_secrets(compose: dict[str, Any]) -> dict[str, set[str]]:
    """service → secret names it subscribes to (both compose syntaxes)."""
    out: dict[str, set[str]] = {}
    for svc, spec in services(compose).items():
        names = {
            str(entry) if isinstance(entry, str) else str(entry.get("source"))
            for entry in (spec.get("secrets") or [])
        }
        if names:
            out[svc] = names
    return out


def default_of(value: Any, var: str) -> str:
    """The effective default of a host-tunable value (literal or ``${VAR:-x}``)."""
    match = re.fullmatch(rf"\$\{{{var}:-([^}}]+)\}}", str(value))
    return match.group(1) if match else str(value)


def gitignore_rules() -> set[str]:
    text = GITIGNORE.read_text(encoding="utf-8")
    return {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # nosec B603, B607 - fixed argv, read-only git probes
        ["git", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )


# ── 1. secret references must resolve (§4.8) ─────────────────────────────────


def test_every_subscribed_secret_is_defined(compose: dict[str, Any]) -> None:
    """A dangling ``secrets:`` reference makes the whole project invalid."""
    declared = set(compose["secrets"])
    dangling = {
        svc: sorted(names - declared)
        for svc, names in subscribed_secrets(compose).items()
        if names - declared
    }
    assert not dangling, (
        f"compose subscribes to undefined secrets {dangling} — "
        "`docker compose config` exits 1 and no container can start"
    )


def test_smtp_credentials_declared_where_setup_sh_provisions_them(
    compose: dict[str, Any],
) -> None:
    """setup.sh write_secret's smtp_host/smtp_port, so compose must declare both."""
    declared = set(compose["secrets"])
    for name in ("smtp_host", "smtp_port"):
        assert name in declared, (
            f"{name} is provisioned by setup.sh (outbox-inbox subscribes to it) "
            "but the compose secrets block does not declare it"
        )


def test_every_declared_secret_is_file_backed(compose: dict[str, Any]) -> None:
    for name, spec in compose["secrets"].items():
        assert str(spec.get("file", "")).startswith("./docker/secrets/"), (
            f"secret {name} must be a file under docker/secrets/"
        )


# ── 2. generated credentials must not be committable ─────────────────────────


def test_generated_artefacts_are_ignored_by_rule() -> None:
    rules = gitignore_rules()
    assert "env.runtime" in rules, (
        "setup.sh writes env.runtime with real API keys — it must be gitignored"
    )
    assert "docker/secrets/" in rules, (
        "setup.sh writes private keys and passwords into docker/secrets/"
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_generated_artefacts_are_ignored_in_practice() -> None:
    """Behavioural check: git itself must report every generated path ignored."""
    if _git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not inside a git work tree")
    for path in GENERATED_ARTEFACTS:
        assert _git("check-ignore", "-q", "--", path).returncode == 0, (
            f"{path} is not ignored — `git add -A` would stage live credentials"
        )


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_generated_artefacts_are_not_tracked() -> None:
    tracked = _git("ls-files", "--", *GENERATED_ARTEFACTS).stdout.strip()
    assert not tracked, f"generated credential artefacts must never be tracked: {tracked}"


# ── 3. the builder envelope must stay host-tunable (§4.5) ────────────────────


@pytest.mark.parametrize(("key", "var", "default"), BUILDER_ENVELOPE)
def test_builder_envelope_is_host_tunable(
    compose: dict[str, Any], key: str, var: str, default: str
) -> None:
    value = str(services(compose)["builder-agent"][key])
    assert re.fullmatch(rf"\$\{{{var}:-[^}}]+\}}", value), (
        f"builder-agent {key} must be overridable via {var} — a daemon exposing "
        f"fewer CPUs than the default cannot create the container at all"
    )
    assert default_of(value, var) == default, (
        f"{var} must default to {default} so hosts that do not override it are unaffected"
    )
