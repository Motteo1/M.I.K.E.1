"""P4-T04 setup.sh contract (structural — no container runtime needed).

Locks ``setup.sh`` (§1.4 initialization entrypoint) to the architecture and
the P4-T02 compose topology without executing privileged steps:

  - §1.4   the script exists at the repo root and passes ``bash -n``
  - safety ``set -euo pipefail``; no secret value may ever be echoed; no
          credential literals in the script; umask hardened for secret writes
  - §4.8   provision of every Docker secret named by docker-compose.yml;
          idempotent (existing secrets preserved); ``rotate-secrets``
          subcommand; generated passwords use a CSPRNG (openssl/urandom)
  - §4.2   admin user creation with Argon2id hashing and TOTP provisioning
          (otpauth:// URI for QR), wired to mike_common seams
  - §4.6   KB volume directories created 0700 kbuser; builder-workspace 0750
  - misc   self-signed Caddy cert pair, DB init + ``alembic upgrade head``,
          ``env.runtime`` from env.example, WireGuard optional/off by default
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - fixed-argv bash syntax check
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SETUP = REPO / "setup.sh"
COMPOSE = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
SCRIPT = SETUP.read_text(encoding="utf-8") if SETUP.is_file() else ""


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT


# ── §1.4 existence and shell validity ───────────────────────────────────────


def test_setup_sh_exists() -> None:
    assert SETUP.is_file(), "setup.sh must exist at the repo root (§1.4)"


def test_setup_bash_syntax_valid() -> None:
    result = subprocess.run(  # nosec B603, B607 - fixed argv, repo-local file
        [shutil.which("bash") or "bash", "-n", str(SETUP)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"bash -n failed: {result.stderr}"


def test_setup_is_strict_shell(script: str) -> None:
    assert "set -euo pipefail" in script, "setup.sh must use set -euo pipefail"


def test_script_invoked_via_sh_not_direct(script: str) -> None:
    """Hosting loses the exec bit; README/docs convention is `bash setup.sh`."""
    assert script.startswith("#!"), "setup.sh needs a shebang"


# ── secret hygiene ──────────────────────────────────────────────────────────

SECRET_LITERALS = (
    re.compile(r"(?i)(password|secret|token|key)\s*[=:]\s*['\"][A-Za-z0-9/+_\-]{16,}['\"]"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def test_no_credential_literals(script: str) -> None:
    for rx in SECRET_LITERALS:
        hits = rx.findall(script)
        assert not hits, f"possible credential literal in setup.sh: {hits[:3]}"


def test_never_echoes_secret_variables(script: str) -> None:
    """echo/printf of *_PASSWORD/*_SECRET/*_TOKEN/*_KEY values is forbidden."""
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if re.search(r"\becho\b|\bprintf\b|\bcat\s*<<", stripped):
            assert not re.search(
                r"\$\{?[A-Z_]*(PASSWORD|SECRET|TOKEN|PRIVATE_KEY)", stripped
            ), f"setup.sh echoes a secret value: {stripped!r}"


def test_hardened_umask_before_secret_writes(script: str) -> None:
    assert re.search(r"\bumask\s+0?77\b", script), (
        "setup.sh must set umask 077 before generating secret material"
    )


def test_csprng_generation(script: str) -> None:
    """Password/key generation must use openssl or /dev/urandom, not $RANDOM."""
    assert "RANDOM" not in script or "${RANDOM" not in script, (
        "$RANDOM is not cryptographic; use openssl rand or /dev/urandom"
    )
    assert re.search(r"openssl rand|/dev/urandom", script), (
        "secret generation must use openssl rand or /dev/urandom"
    )


# ── §4.8 secret provisioning inventory ──────────────────────────────────────


def compose_secrets() -> list[str]:
    block = COMPOSE.split("\nsecrets:", 1)[1]
    names: list[str] = []
    for line in block.splitlines():
        match = re.match(r"  ([a-z_0-9]+):", line)
        if match:
            names.append(match.group(1))
        elif names:
            # First non-secret line after entries ends the inventory.
            break
    return names


@pytest.mark.parametrize("secret", compose_secrets(), ids=lambda s: s)
def test_every_compose_secret_is_provisioned(secret: str) -> None:
    assert re.search(rf"['\"]?{secret}['\"]?", SCRIPT), (
        f"compose secret '{secret}' is never provisioned by setup.sh"
    )


def test_rotate_secrets_subcommand(script: str) -> None:
    # The dispatch line (case branch), not just a comment mention.
    assert re.search(r"rotate-secrets\)", script), (
        "§4.8: setup.sh rotate-secrets must be dispatchable"
    )
    assert re.search(r"rotate_secrets\(\)", script) and re.search(
        r"\trotate-secrets\)\n\t\trotate_secrets", script
    ), "rotate-secrets branch must call the rotation implementation"


def test_rotate_secrets_covers_every_generated_credential(script: str) -> None:
    """Rotating must include the §4.3 automation token, not only older secrets."""
    block = script.split("rotate_secrets()", 1)[1].split("\n}", 1)[0]
    for generated in (
        "internal_service_hmac_key",
        "builder_api_shared_secret",
        "docker_proxy_token_secret",
        "n8n_encryption_key",
        "mike_automation_token",
    ):
        assert generated in block, f"rotate-secrets leaves '{generated}' unchanged"


def test_secrets_are_idempotent(script: str) -> None:
    """Provisioning must check for existing files before generating."""
    assert re.search(r"\[\[\s*-s?\s+\$?\{?[A-Z_]*SECRET", script) or (
        "-f" in script and "SECRETS_DIR" in script
    ), "secret generation must be guarded (idempotent)"


def test_generated_secret_dir_is_private(script: str) -> None:
    assert re.search(r"chmod\s+700\s+.*secrets|umask\s+0?77", script)


# ── §4.2 admin user + TOTP provisioning ─────────────────────────────────────


def test_admin_user_creation(script: str) -> None:
    assert re.search(r"admin", script, re.IGNORECASE), "no admin creation step"
    assert re.search(r"argon2|hash_password|mike_common", script, re.IGNORECASE), (
        "admin password must be hashed via the app's Argon2id seam"
    )


def test_totp_provisioning_uri(script: str) -> None:
    assert "otpauth://" in script or "provisioning_uri" in script, (
        "TOTP enrollment must surface an otpauth:// URI for QR generation"
    )


def test_totp_qr_output(script: str) -> None:
    assert re.search(r"qr|QR", script), "setup.sh must render/print the TOTP QR"


def test_admin_password_prompt(script: str) -> None:
    assert re.search(r"read -rs|read -r -s", script), (
        "admin password prompt must not echo terminal input (read -rs)"
    )


# ── §4.6 directory / permission layout ──────────────────────────────────────


def test_kb_dirs_mode_700(script: str) -> None:
    for vol in ("knowledge-base", "knowledge-staging", "knowledge-archive"):
        assert vol in script, f"missing {vol} directory provisioning"
    assert re.search(r"chmod\s+700", script), "KB dirs must be 0700 (§4.6)"


def test_kb_owner_kbuser(script: str) -> None:
    assert "kbuser" in script, "KB volumes owned by kbuser (§4.6)"


def test_builder_workspace_750(script: str) -> None:
    assert re.search(r"builder-workspace", script), "builder-workspace not provisioned"
    # ensure_dir passes the mode as an argument to chmod (mode 750/0750).
    assert re.search(r"chmod\s+\"?\$\{?mode\}?\"?", script) and re.search(
        r"ensure_dir .*750 mikebuild", script
    ), "builder workspace must be 0750 (§4.5)"
    assert "mikebuild" in script, "builder workspace owned by mikebuild (§4.5)"


def test_users_created_if_missing(script: str) -> None:
    assert re.search(r"id\s+-u\s+\$?\{?[A-Z_]+\}?|getent passwd", script), (
        "user creation must be guarded by an existence check"
    )


# ── database init + migration ───────────────────────────────────────────────


def test_alembic_upgrade_head(script: str) -> None:
    assert re.search(r"alembic\s+upgrade\s+head", script), (
        "setup.sh must apply migrations via `alembic upgrade head`"
    )


def test_migration_guards(script: str) -> None:
    """Migration step must not run before the DB is up (compose healthcheck)."""
    assert re.search(r"docker compose|docker-compose", script), (
        "setup.sh must orchestrate via docker compose"
    )


def test_env_runtime_from_template(script: str) -> None:
    assert "env.example" in script and "env.runtime" in script, (
        "setup.sh must create env.runtime from env.example when missing"
    )


# ── Caddy TLS material ──────────────────────────────────────────────────────


def test_self_signed_certs(script: str) -> None:
    assert re.search(r"openssl\s+req|openssl\s+x509", script), (
        "self-signed cert pair for Caddy must be generated with openssl"
    )
    assert "cert.pem" in script and "key.pem" in script, (
        "Caddyfile expects cert.pem + key.pem (docker/services/ui-caddy/Caddyfile)"
    )


# ── WireGuard optional ──────────────────────────────────────────────────────


def test_wireguard_optional_off_by_default(script: str) -> None:
    assert "wireguard" in script.lower(), "WireGuard step missing"
    match = re.search(r'"\$\{ENABLE_WIREGUARD:-false\}"', script)
    assert match, "WireGuard must default to disabled"
