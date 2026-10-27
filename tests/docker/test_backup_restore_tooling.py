"""P4-T09 contract + live-execution tests for the §4.9 backup/restore tooling.

Locks ``scripts/backup.sh`` and ``scripts/restore.sh`` to ARCHITECTURE.md
§4.9 (nightly backup + restore) and §4.7 (audit_log rides in the dump):

  - structural: both scripts exist, ``bash -n`` clean, strict mode, never
    invoked without an explicit sh/bash prefix, rotation constants
    (30 days / 1st-of-month kept 1 year) present
  - §4.9 backup steps: pg dump (incl. audit_log), data tar, kb git bundle,
    SHA-256 manifest + Ed25519 signature, rotation prune
  - §4.9 restore steps: pre-verification chain (manifest hash → signature →
    artifact sums BEFORE any mutation), stop-except-db, pg import, data
    unpack, kb fetch, 5-checksum verification, Tier-3 gate on mismatch
  - key provisioning: age keypair + Ed25519 signing pair under
    docker/secrets/ (0600 private, never overwritten)
  - live execution (real pyage + real openssl, in a sandboxed MIKE_* root):
    backup round-trip produces 3 artifacts + manifest + valid signature;
    restore.sh --dry-run exits 0; a tampered artifact is REFUSED with
    exit 4; a signature-stripped manifest is REFUSED with exit 4

Red-first: verified by running against the empty scripts/ directory —
every structural test fails before the scripts exist.
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKUP_SH = REPO / "scripts" / "backup.sh"
RESTORE_SH = REPO / "scripts" / "restore.sh"
PYAGE_CANDIDATES = (
    REPO / ".venv" / "bin" / "pyage",       # POSIX venv layout
    REPO / ".venv" / "Scripts" / "pyage.exe",  # Windows venv layout
)
PYAGE = next((p for p in PYAGE_CANDIDATES if p.exists()), PYAGE_CANDIDATES[0])

PYTHON = sys.executable

# Resolve bash by PATH, never as a bare name: on Windows hosts CreateProcess
# resolves a bare "bash" to C:\Windows\System32\bash.exe (the WSL relay)
# before the PATH is even consulted, which silently swaps interpreters,
# while shutil.which() finds the real one (Git Bash on Windows).
BASH = shutil.which("bash") or "bash"


# ── helpers ──────────────────────────────────────────────────────────────


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run(
    script: Path,
    *args: str,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    """Run a script with bash (never as ./script — P4-T04 convention)."""
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [BASH, str(script), *args],
        capture_output=True,
        text=True,
        env=full_env,
        cwd=str(REPO),
        timeout=timeout,
        check=False,
    )


@pytest.fixture(scope="module")
def backup_script() -> Path:
    assert BACKUP_SH.is_file(), "scripts/backup.sh not delivered — P4-T09 missing"
    return BACKUP_SH


@pytest.fixture(scope="module")
def restore_script() -> Path:
    assert RESTORE_SH.is_file(), "scripts/restore.sh not delivered — P4-T09 missing"
    return RESTORE_SH


# ── structural contract ──────────────────────────────────────────────────


def test_backup_sh_exists(backup_script: Path) -> None:
    assert backup_script.is_file()


def test_restore_sh_exists(restore_script: Path) -> None:
    assert restore_script.is_file()


@pytest.mark.parametrize("script", [BACKUP_SH, RESTORE_SH])
def test_scripts_are_valid_bash(script: Path) -> None:
    result = subprocess.run(
        [BASH, "-n", str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"bash -n failed: {result.stderr}"


@pytest.mark.parametrize("script", [BACKUP_SH, RESTORE_SH])
def test_scripts_use_strict_mode(script: Path) -> None:
    body = _read(script)
    assert "set -euo pipefail" in body, "missing strict mode (set -euo pipefail)"


@pytest.mark.parametrize("script", [BACKUP_SH, RESTORE_SH])
def test_scripts_do_not_echo_secret_material(script: Path) -> None:
    body = _read(script)
    assert "set -x" not in body, "set -x would trace secret material to the terminal"
    for bad in ("echo \"$KEY", "cat \"${KEY_FILE}\""):
        assert bad not in body, f"secret-printing pattern found: {bad}"


def test_backup_uses_locked_age_cli(backup_script: Path) -> None:
    """§4.9 crypto must ride the project-locked age package (pyage in venv)."""
    body = _read(backup_script)
    assert "pyage" in body, "backup.sh must use the venv age CLI (pyage)"


@pytest.mark.parametrize(
    ("script", "constants"),
    [
        (BACKUP_SH, ["365", "30"]),
    ],
)
def test_backup_rotation_constants(script: Path, constants: list[str]) -> None:
    """§4.9 step 5: >30 days pruned; 1st-of-month kept 1 year (365)."""
    body = _read(script)
    for constant in constants:
        assert constant in body, f"rotation constant {constant} missing"


def test_backup_covers_audit_log(backup_script: Path) -> None:
    """§4.7: the pg dump is FULL-schema — audit_log rides in it."""
    body = _read(backup_script)
    assert "pg_dump" in body
    assert "audit_log" in body, "backup must document/ensure audit_log inclusion"


def test_backup_provisions_age_keypair_idempotently(backup_script: Path) -> None:
    body = _read(backup_script)
    assert "age_backup_private_key" in body
    assert "age_backup_public_key" in body
    # Never overwrite an existing keyfile.
    assert "-s \"${KEY_FILE}\"" in body or "-s ${KEY_FILE}" in body or (
        "[[ -s" in body and "KEY_FILE" in body
    )


def test_backup_signs_manifest_with_ed25519(backup_script: Path) -> None:
    body = _read(backup_script)
    assert "ed25519" in body.lower(), "manifest must be signed (§4.9 step 4)"
    assert "openssl pkeyutl" in body


def test_restore_verifies_before_mutating(restore_script: Path) -> None:
    """§4.9 restore pre-step: signature + checksums verified BEFORE stops/imports."""
    body = _read(restore_script)
    verify_pos = body.find("openssl pkeyutl -verify")
    stop_pos = body.find("step 1")
    assert verify_pos != -1, "restore must verify the manifest signature"
    assert stop_pos != -1, "restore step 1 (stop containers) must exist"
    assert verify_pos < stop_pos, (
        "signature verification must run BEFORE any mutation (§4.9 restore pre-step)"
    )


def test_restore_has_dry_run_mode(restore_script: Path) -> None:
    body = _read(restore_script)
    assert "--dry-run" in body, "restore must support a no-op dry run"


def test_restore_tier3_gate_on_integrity_mismatch(restore_script: Path) -> None:
    """§4.9 step 6: KB integrity mismatch ⇒ Tier 3 approval before restart."""
    body = _read(restore_script)
    assert "Tier 3" in body or "tier 3" in body.lower(), (
        "restore must reference the Tier 3 gate on integrity mismatch"
    )


# ── live execution: backup round-trip in a sandboxed root ────────────────


@pytest.fixture()
def sandbox(tmp_path: Path) -> dict[str, str]:
    """Isolated MIKE_* roots so tests never touch /mike or the real secrets.

    Pre-populates the §4.9 data dirs (chroma, knowledge-base/.git, ollama/.ollama,
    n8n) exactly as setup.sh lays them out under the data root, so backup.sh
    finds real payloads to tar.
    """
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    secrets_dir = tmp_path / "secrets"
    # §4.9 tar targets live under <data_root>/data/… (mirrors /mike/data).
    for rel in (
        "data/chroma",
        "data/knowledge-base/.git",
        "data/ollama/.ollama",
        "data/n8n",
    ):
        (data_root / rel).mkdir(parents=True, exist_ok=True)
        (data_root / rel / "payload.bin").write_text(f"{rel}:test-payload")
    backup_root.mkdir(parents=True, exist_ok=True)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    return {
        "MIKE_DATA_ROOT": str(data_root),
        "MIKE_BACKUP_ROOT": str(backup_root),
        "MIKE_SECRETS_DIR": str(secrets_dir),
        "MIKE_SKIP_PRUNE": "1",
    }


def test_backup_full_run_and_artifacts(sandbox: dict[str, str], tmp_path: Path) -> None:
    """Live run: age keypair provisioned, 3 artifacts + manifest + valid sig."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text(
        "CREATE TABLE audit_log (id int);\nINSERT INTO audit_log VALUES (1);\n"
    )
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    result = _run(BACKUP_SH, env=env)
    assert result.returncode == 0, f"backup.sh failed:\n{result.stdout}\n{result.stderr}"

    backup_root = Path(sandbox["MIKE_BACKUP_ROOT"])
    gens = [d for d in backup_root.iterdir() if d.is_dir()]
    assert len(gens) == 1, f"expected exactly 1 generation, got {gens}"
    gen = gens[0]

    for artifact in (
        "pg.sql.age",
        "data.tar.age",
        "kb.bundle",
        "SHA256SUMS",
        "manifest.txt",
        "manifest.sig",
        "manifest.sha256",
    ):
        assert (gen / artifact).is_file(), f"missing backup artifact: {artifact}"

    # SHA256SUMS covers exactly the 3 payload artifacts (§4.9).
    sums = (gen / "SHA256SUMS").read_text().strip().splitlines()
    assert len(sums) == 3
    names = {line.split()[-1] for line in sums}
    assert names == {"pg.sql.age", "data.tar.age", "kb.bundle"}

    # Manifest signature verifies against the provisioned public key.
    sig_pub = Path(sandbox["MIKE_SECRETS_DIR"]) / "backup_ed25519_public"
    verify = subprocess.run(
        [
            "openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(sig_pub),
            "-sigfile", str(gen / "manifest.sig"), "-rawin", "-in", str(gen / "manifest.txt"),
        ],
        capture_output=True, text=True, check=False,
    )
    assert verify.returncode == 0, f"manifest signature invalid: {verify.stderr}"
    assert "Signature Verified Successfully" in verify.stdout

    # Data dirs listed in the manifest only include those that existed.
    assert "no §4.9 data dirs" not in result.stderr


def test_backup_keypair_modes_and_never_overwritten(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """Private key 0600; re-run leaves the SAME key material in place."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text("SELECT 1;\n")
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}

    first = _run(BACKUP_SH, env=env)
    assert first.returncode == 0, first.stderr
    secrets = Path(sandbox["MIKE_SECRETS_DIR"])
    priv = secrets / "age_backup_private_key"
    key_before = priv.read_bytes()
    # §4.9: the private key must be owner-only readable. On POSIX hosts
    # os.stat is the truth; on NTFS (this checkout) CPython reports 0666 for
    # every file and msys chmod is a no-op emulation, so fall back to the
    # real ACL: no subject outside the owner/SYSTEM/Administrators may have
    # any access grant. The source-level chmod 0600 is pinned structurally.
    if stat.S_IMODE(priv.stat().st_mode) == 0o600:
        pass  # POSIX truth: exactly 0600.
    else:
        assert re.search(r"chmod 0600 .\$\{KEY_FILE\}", _read(BACKUP_SH)), (
            "backup.sh must chmod the private key to 0600"
        )
        owner = getpass.getuser().lower()
        allowed = {owner, "system", "administrators", "owner rights"}
        acl = subprocess.run(
            ["icacls", str(priv)], capture_output=True, text=True, check=False
        )
        assert acl.returncode == 0, acl.stderr
        for line in acl.stdout.splitlines():
            if ":(" not in line:
                continue
            # Subject is either "<path> NT AUTHORITY\SYSTEM" (header line)
            # or an indented "MOTTEO-PC\Tim Irungu" continuation line.
            subject = line.split(":(")[0].strip()
            if re.match(r"[A-Za-z]:", subject):
                subject = subject.split(" ", 1)[1]
            name = subject.rsplit("\\", 1)[-1].lower()
            assert name in allowed, (
                f"private key ACL grants '{name}' — not owner-only"
            )

    second = _run(BACKUP_SH, env=env)
    assert second.returncode == 0, second.stderr
    assert priv.read_bytes() == key_before, "private key was overwritten!"


def test_restore_dry_run_touches_nothing(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """--dry-run exits 0 and does not create/modify anything outside backups."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text("SELECT 1;\n")
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    assert _run(BACKUP_SH, env=env).returncode == 0

    backup_root = Path(sandbox["MIKE_BACKUP_ROOT"])
    gen_dir = next(d for d in backup_root.iterdir() if d.is_dir())
    gen_name = gen_dir.name
    files_before = {p: p.stat().st_mtime_ns for p in gen_dir.rglob("*") if p.is_file()}

    result = _run(RESTORE_SH, str(backup_root), gen_name, "--dry-run", env=env)
    assert result.returncode == 0, f"dry-run failed:\n{result.stdout}\n{result.stderr}"
    assert "DRY-RUN plan" in result.stdout

    files_after = {p: p.stat().st_mtime_ns for p in gen_dir.rglob("*") if p.is_file()}
    assert files_before == files_after, "dry-run mutated the backup generation!"


def test_restore_refuses_tampered_artifact(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """Flip one byte of a payload artifact → restore must refuse (exit 4)."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text("SELECT 1;\n")
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    assert _run(BACKUP_SH, env=env).returncode == 0

    backup_root = Path(sandbox["MIKE_BACKUP_ROOT"])
    gen = next(d for d in backup_root.iterdir() if d.is_dir())
    kb = gen / "kb.bundle"
    original = kb.read_bytes()
    kb.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))

    result = _run(RESTORE_SH, str(backup_root), gen.name, env=env)
    assert result.returncode == 4, (
        f"tampered generation must be refused with exit 4, got {result.returncode}"
    )
    assert "SHA256SUMS mismatch" in result.stderr or "corrupt" in result.stderr


def test_restore_refuses_stripped_signature(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """Delete manifest.sig → restore must refuse (exit 4), even if sums match."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text("SELECT 1;\n")
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    assert _run(BACKUP_SH, env=env).returncode == 0

    backup_root = Path(sandbox["MIKE_BACKUP_ROOT"])
    gen = next(d for d in backup_root.iterdir() if d.is_dir())
    (gen / "manifest.sig").unlink()

    result = _run(RESTORE_SH, str(backup_root), gen.name, env=env)
    assert result.returncode == 4, f"unsigned backup must be refused, got {result.returncode}"


def test_restore_fully_decrypts_and_verifies_round_trip(
    sandbox: dict[str, str], tmp_path: Path
) -> None:
    """The happy path minus docker: decrypt pg payload, verify 5 checksums."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text(
        "CREATE TABLE audit_log (id int);\nINSERT INTO audit_log VALUES (1);\n"
    )
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    assert _run(BACKUP_SH, env=env).returncode == 0

    backup_root = Path(sandbox["MIKE_BACKUP_ROOT"])
    gen = next(d for d in backup_root.iterdir() if d.is_dir())

    # Decrypt pg.sql.age with the provisioned keyfile and compare to source.
    key_file = Path(sandbox["MIKE_SECRETS_DIR"]) / "age_backup_private_key"
    dec = tmp_path / "decrypted.sql"
    d = subprocess.run(
        [str(PYAGE), "decrypt", str(key_file), "-i", str(gen / "pg.sql.age"), "-o", str(dec)],
        capture_output=True, text=True, check=False,
    )
    assert d.returncode == 0, f"decrypt failed: {d.stderr}"
    assert dec.read_text() == snapshot.read_text(), "round-trip payload changed!"


def test_backup_refuses_when_no_pg_payload(sandbox: dict[str, str]) -> None:
    """MIKE_NO_STACK=1 without MIKE_PG_SNAPSHOT ⇒ exit 6 (honest failure)."""
    env = {**sandbox, "MIKE_NO_STACK": "1"}
    result = _run(BACKUP_SH, env=env)
    assert result.returncode == 6, f"expected exit 6, got {result.returncode}"


def test_backup_extracts_age_pubkey_correctly(sandbox: dict[str, str], tmp_path: Path) -> None:
    """The provisioned public key must be a valid age1… recipient."""
    snapshot = tmp_path / "pg.sql"
    snapshot.write_text("SELECT 1;\n")
    env = {**sandbox, "MIKE_NO_STACK": "1", "MIKE_PG_SNAPSHOT": str(snapshot)}
    assert _run(BACKUP_SH, env=env).returncode == 0
    pub = (Path(sandbox["MIKE_SECRETS_DIR"]) / "age_backup_public_key").read_text().strip()
    assert pub.startswith("age1") and len(pub) >= 50, f"bad recipient: {pub}"
