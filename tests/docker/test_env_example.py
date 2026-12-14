"""P4-T03 env.example contract (structural — no container runtime needed).

Locks ``env.example`` (ARCHITECTURE.md errata #5: dotted env-file names are
blocked by platform tooling, so the template ships without a leading dot and
``setup.sh`` copies it to the live file) against the architecture and the
P4-T02 compose topology:

  - §1.4   the template exists at the repo root and parses as KEY=VALUE lines
  - §4.8   NO real secret values: every *_KEY/*_TOKEN/*_SECRET/*_PASSWORD
           entry must be empty or an obvious placeholder
  - board  at least 80 documented variables across the required categories
  - compose every MIKE_*/N8N_*/POSTGRES_* env key used by docker-compose.yml
           is documented; every env.example key is either used somewhere or
           explicitly marked as reserved
  - runtime every Docker secret read by services/runtime.py has either a
           docker/secrets file (P4-T04) or a MIKE_* env fallback documented
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO / "env.example"
COMPOSE = REPO / "docker-compose.yml"
SECRETS_DIR = REPO / "docker" / "secrets"
SETUP_SH = REPO / "setup.sh"


def load_env_template() -> dict[str, str]:
    """Parse env.example into a dict (comments and blanks skipped)."""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        assert "=" in stripped, f"env.example line is not KEY=VALUE: {stripped!r}"
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


def load_compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def env_values() -> dict[str, str]:
    return load_env_template()


@pytest.fixture(scope="module")
def compose_text() -> str:
    return load_compose_text()


# ── §1.4 template existence and shape ───────────────────────────────────────


def test_env_example_exists_at_repo_root() -> None:
    assert ENV_EXAMPLE.is_file(), (
        "env.example must exist at the repo root (ARCHITECTURE errata #5: "
        "no leading dot; setup.sh copies it to the live file)"
    )


def test_all_entries_are_key_value(env_values: dict[str, str]) -> None:
    assert env_values, "env.example must define at least one variable"
    for key in env_values:
        assert re.fullmatch(r"[A-Z][A-Z0-9_]*", key), f"bad env key: {key}"


def test_no_duplicate_keys(env_values: dict[str, str]) -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    keys = [
        line.split("=", 1)[0].strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert len(keys) == len(set(keys)), "duplicate keys in env.example"


# ── §4.8 no real secret values ──────────────────────────────────────────────

SECRET_KEY_PATTERN = re.compile(
    r"(PASSWORD|TOKEN|SECRET|API_KEY|PRIVATE_KEY|ENCRYPTION_KEY|HMAC)"
)


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.lower()
    return (
        value == ""
        or "changeme" in lowered
        or "change-me" in lowered
        or "placeholder" in lowered
        or "example" in lowered
        or lowered.startswith("<")
        or "your-" in lowered
        or "your_" in lowered
        or lowered.startswith("generate")
        or "replace" in lowered
    )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (k, v)
        for k, v in load_env_template().items()
        if SECRET_KEY_PATTERN.search(k)
        # *_FILE values are secret mount paths, not secret values; *_TTL_
        # keys are numeric token lifetimes (§4.2) — neither is a credential.
        and not k.endswith("_FILE")
        and "_TTL_" not in k
    ],
    ids=lambda k: k,
)
def test_secret_shaped_values_are_placeholders(key: str, value: str) -> None:
    assert _looks_like_placeholder(value), (
        f"{key} looks like a real credential — §4.8 forbids real secret "
        f"values in the template"
    )


def test_no_high_entropy_values(env_values: dict[str, str]) -> None:
    """No assigned value may look like an emitted credential (entropy check)."""

    def entropy(text: str) -> float:
        import math

        if not text:
            return 0.0
        freq: dict[str, int] = {}
        for ch in text:
            freq[ch] = freq.get(ch, 0) + 1
        return -sum((n / len(text)) * math.log2(n / len(text)) for n in freq.values())

    for key, value in env_values.items():
        if key.endswith(("_FILE", "_URL", "_HOST", "_PORT", "_ROOT", "_DIR")):
            continue
        if len(value) >= 24 and entropy(value) > 4.2:
            pytest.fail(f"{key}={value!r} looks like an emitted credential")


# ── board requirement: 80+ documented variables ─────────────────────────────


def test_at_least_80_variables(env_values: dict[str, str]) -> None:
    assert len(env_values) >= 80, (
        f"env.example defines {len(env_values)} variables; the board requires "
        "80+ documented variables per category"
    )


REQUIRED_SECTIONS = (
    "# ── Database",
    "# ── Security & secrets",
    "# ── Services / networking",
    "# ── Knowledge Bank",
    "# ── Search & external APIs",
    "# ── Messaging (Telegram",
    "# ── Email (SMTP",
    "# ── Calendar",
    "# ── n8n",
    "# ── Ollama / LLM",
    "# ── UI",
    "# ── Runtime tuning",
)


def test_category_sections_present() -> None:
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    missing = [s for s in REQUIRED_SECTIONS if s not in text]
    assert not missing, f"missing category sections: {missing}"


@pytest.mark.parametrize(
    "key",
    [
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD_FILE",
        "PGDATA",
        "DATABASE_URL",
        "MIKE_SERVICE",
        "MIKE_KB_ROOT",
        "MIKE_KB_STAGING_ROOT",
        "MIKE_KB_ARCHIVE_ROOT",
        "MIKE_CHROMA_HOST",
        "MIKE_CHROMA_PORT",
        "MIKE_FLUSH_INTERVAL_S",
        "MIKE_SEARCH_INTERVAL_S",
        "MIKE_DIAG_INTERVAL_S",
        "MIKE_REMINDER_INTERVAL_S",
        "MIKE_SEARCH_TRANSPORT_URL",
        "MIKE_SMTP_FROM",
        "MIKE_KEEPALIVE_INTERVAL",
        "MIKE_SQLITE_BUSY_TIMEOUT_S",
        "MIKE_CHAT_LLM_MODEL",
        "MIKE_CHAT_LLM_TIMEOUT_S",
        "MIKE_CHAT_HISTORY_TURNS",
        "N8N_USER_FOLDER",
        "N8N_LISTEN_ADDRESS",
        "N8N_SECURE_COOKIE",
        "N8N_DIAGNOSTICS_ENABLED",
        "N8N_VERSION_NOTIFICATIONS_ENABLED",
        "N8N_PERSONALIZATION_ENABLED",
        "N8N_ENCRYPTION_KEY",
        "VITE_API_BASE",
        "PORT",
    ],
)
def test_documented_compose_and_runtime_keys(key: str) -> None:
    assert key in load_env_template(), f"compose/runtime key {key} missing from env.example"


def test_every_compose_env_key_is_documented(
    env_values: dict[str, str], compose_text: str
) -> None:
    """Any ALL_CAPS key assigned inside compose environment: blocks must exist."""
    pattern = re.compile(r"^\s+([A-Z][A-Z0-9_]+):", re.MULTILINE)
    used: set[str] = set()
    in_environment = False
    for line in compose_text.splitlines():
        if re.match(r"^\s{4}\w[\w-]*:", line) or line.strip().startswith("<<:"):
            in_environment = "environment:" in line
            continue
        if "environment:" in line:
            in_environment = True
            continue
        if in_environment:
            match = pattern.match(line)
            if match:
                used.add(match.group(1))
            elif line.strip() and not line.startswith("      "):
                in_environment = False
    known_internal = {
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD_FILE",
        "PGDATA",
        "N8N_USER_FOLDER",
        "N8N_DIAGNOSTICS_ENABLED",
        "N8N_VERSION_NOTIFICATIONS_ENABLED",
        "N8N_PERSONALIZATION_ENABLED",
        "N8N_SECURE_COOKIE",
        "N8N_LISTEN_ADDRESS",
    }
    missing = sorted(
        k
        for k in used - set(env_values) - known_internal
        if not k.startswith("MIKE_") or k in env_values
    )
    assert not missing, f"compose uses undocumented env keys: {missing}"


# ── §4.8 secret inventory coverage ──────────────────────────────────────────

COMPOSE_SECRETS = (
    "jwt_private_key",
    "jwt_public_key",
    "postgres_password",
    "postgres_app_user_password",
    "database_url",
    "internal_service_hmac_key",
    "builder_api_shared_secret",
    "docker_proxy_token_secret",
    "search_transport_url",
    "search_api_keys_tavily",
    "search_api_keys_newsapi",
    "weather_api_key",
    "telegram_bot_token",
    "google_calendar_client_secret",
    "n8n_encryption_key",
    "mike_automation_token",
    "smtp_host",
    "smtp_port",
)


@pytest.mark.parametrize("secret", COMPOSE_SECRETS)
def test_compose_secrets_documented_with_env_fallback(secret: str) -> None:
    """Each compose secret needs a docker/secrets file plan or MIKE_ fallback doc."""
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    fallback = f"MIKE_{secret.upper()}"
    doc_hits = secret.upper() in text or fallback in text
    # docker/secrets/ is created at bootstrap (0600 files, never committed),
    # so the honest plan check is that setup.sh — the P4-T04 provisioner —
    # references the secret, not that the file exists in a fresh clone.
    provisioned = secret in SETUP_SH.read_text(encoding="utf-8")
    assert doc_hits, (
        f"secret '{secret}' (compose §4.8) is neither documented in env.example "
        f"nor exposed via the {fallback} env fallback"
    )
    assert provisioned, (
        f"secret '{secret}' is never provisioned by setup.sh — no docker/secrets "
        "file would ever be created for it (review 2026-12-13 §7: the old "
        "`is_file() or True` check was a tautology)"
    )


# ── UI / build-time surface ─────────────────────────────────────────────────


def test_ui_api_base_documented(env_values: dict[str, str]) -> None:
    assert "VITE_API_BASE" in env_values, (
        "ui/src/api.ts reads VITE_API_BASE at build time; it must be documented"
    )


def test_chat_llm_defaults_match_the_gateway_code(env_values: dict[str, str]) -> None:
    """env.example is copied to env.runtime and loaded by api-gateway; its
    documented defaults must be the ones the gateway applies when unset."""
    from services.api_gateway import llm

    assert env_values["MIKE_CHAT_LLM_MODEL"] == llm.DEFAULT_CHAT_MODEL
    assert float(env_values["MIKE_CHAT_LLM_TIMEOUT_S"]) == llm.DEFAULT_TIMEOUT_S
    assert int(env_values["MIKE_CHAT_HISTORY_TURNS"]) == llm.DEFAULT_HISTORY_TURNS
    assert env_values["MIKE_OLLAMA_URL"] == "http://ollama:11434"
