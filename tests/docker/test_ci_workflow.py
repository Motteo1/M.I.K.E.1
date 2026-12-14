"""P6-T04 · CI quality-gate workflow (RED first).

All static gates currently run only when someone remembers. This contract
locks ``.github/workflows/ci.yml``:

- Triggers on ``pull_request`` and ``push`` to master, with a concurrency
  group that cancels superseded runs.
- Jobs run the repo's OWN locked commands: ``ruff check services/ tests/``,
  the strict mypy invocation, ``pytest -m "not docker"``,
  ``scripts/secrets_scan.py``, bandit, and a dependency-vulnerability audit.
- The environment is installed the same way the repo installs it everywhere:
  ``uv sync --frozen`` (never a drifting ``pip install``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

yaml: Any = pytest.importorskip("yaml", reason="pyyaml not installed")

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8") if WORKFLOW.is_file() else ""


def _doc() -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load(TEXT)
    assert isinstance(doc, dict), "workflow must be a valid YAML mapping"
    return doc


def test_workflow_exists_and_parses() -> None:
    assert WORKFLOW.is_file(), ".github/workflows/ci.yml is the CI deliverable"
    assert "name:" in TEXT and "jobs:" in TEXT


def test_triggers_on_pr_and_push_to_master() -> None:
    doc = _doc()
    yaml_on_key: Any = True  # YAML 1.1 parses bare `on` as True
    on = doc.get("on") or doc.get(yaml_on_key) or {}
    assert "pull_request" in on, "PRs must be gated"
    push = on.get("push", {})
    branches = push.get("branches", []) if isinstance(push, dict) else []
    assert "master" in branches, "pushes to master must be gated"


def test_concurrency_cancels_superseded_runs() -> None:
    doc = _doc()
    concurrency = doc.get("concurrency", {})
    assert "group" in concurrency and concurrency.get("cancel-in-progress") is True


def test_environment_installed_with_frozen_uv() -> None:
    assert "uv sync --frozen" in TEXT, "the CI env must be the locked env"
    # The repo's own locked command (BUILD_VERIFICATION step 1 / bootstrap.sh):
    # without the docker extras, `import docker` resolves to the local docker/
    # artifacts directory and the SDK tests fail (CI run 37013785475).
    assert (
        "uv sync --frozen --extra dev --extra docker" in TEXT
    ), "CI must install the same extras as the documented environment"


def test_lint_job_runs_repo_ruff() -> None:
    assert "ruff check services/ tests/" in TEXT, "the exact repo lint command"


def test_typecheck_job_runs_strict_mypy() -> None:
    assert "--explicit-package-bases" in TEXT and "mypy" in TEXT


def test_test_job_runs_nondocker_suite() -> None:
    assert 'pytest' in TEXT and 'not docker' in TEXT
    # The coverage gate is the Makefile's (mike_common, >=95%) — enforced in
    # CI too, not only locally (2026-12-13).
    assert '--cov=services/shared/mike_common' in TEXT, 'the coverage scope'
    assert '--cov-fail-under=95' in TEXT, 'the 95% floor must gate CI'


def test_n8n_image_job_builds_and_exercises_the_entrypoint() -> None:
    """The new entrypoint is only proven by building and running the image."""
    assert "docker/services/n8n/Dockerfile" in TEXT, "n8n image build step missing"
    assert "docker build" in TEXT and "mike/n8n" in TEXT
    assert "mike_automation_token" in TEXT, "entrypoint smoke must mount the token secret"
    assert "n8n_encryption_key" in TEXT
    assert "su-exec" in TEXT or "entrypoint" in TEXT.lower()


def test_roster_job_runs_the_cross_check() -> None:
    """The agent roster gate must run in CI now that it exits 0."""
    assert "scripts/agent_roster_check.py" in TEXT, "the roster gate is missing"
    assert "agent roster" in TEXT
    assert "roster:" in TEXT, "a dedicated roster job must exist"


def test_secrets_scan_and_bandit_jobs() -> None:
    assert "scripts/secrets_scan.py" in TEXT, "the secrets gate"
    assert "bandit" in TEXT, "the bandit gate"
    # bandit is not a project dependency — the documented invocation is uvx
    # (BUILD_VERIFICATION step 2); `uv run bandit` fails to spawn in CI.
    assert "uvx bandit" in TEXT, "the repo's own bandit command (uvx, not uv run)"


def test_dependency_audit_job() -> None:
    assert "pip-audit" in TEXT or "osv-scanner" in TEXT, (
        "locked dependencies must be checked against advisories"
    )
    # The export must drop the project's own editable line (unhashable under
    # --require-hashes, which made pip-audit's internal pip fail in CI).
    assert "--no-emit-project" in TEXT, "the audit must not include the editable project"
    assert "--no-hashes" in TEXT, "pip-audit installs itself; hashes break that"
    # Advisories with no fixed release upstream (chromadb 1.5.9, checked
    # 2026-10-02) must be named one-by-one; swallowing the exit code is banned.
    assert "--ignore-vuln" in TEXT, "unfixed-upstream advisories must be listed explicitly"
    assert "|| true" not in TEXT, "the audit must never swallow its exit code"


# ---------------------------------------------------------------------------
# Advisory allowlist: unfixed-upstream advisories live in ONE audited file
# ---------------------------------------------------------------------------

ALLOWLIST = REPO / "docker" / "security" / "advisory-allowlist.txt"


def _allowlist_entries() -> list[tuple[list[str], str, str, str]]:
    """Parse ``ids | package | verified-date | reason`` rows (``#`` = comment)."""
    assert ALLOWLIST.is_file(), "docker/security/advisory-allowlist.txt must exist"
    rows: list[tuple[list[str], str, str, str]] = []
    for raw in ALLOWLIST.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        assert len(parts) == 4, f"expected 'ids | package | date | reason': {line!r}"
        ids = [i.strip() for i in parts[0].split(",") if i.strip()]
        rows.append((ids, parts[1], parts[2], parts[3]))
    return rows


def test_allowlist_entries_are_complete_and_dated() -> None:
    import datetime as dt

    rows = _allowlist_entries()
    assert rows, "the allowlist must not be empty while advisories are ignored"
    seen: set[str] = set()
    for ids, package, verified, reason in rows:
        assert ids, "every row needs at least one advisory id"
        assert package, f"{ids}: package name missing"
        assert reason, f"{ids}: a reason (no upstream fix, verified how) is required"
        dt.date.fromisoformat(verified)  # raises on anything but YYYY-MM-DD
        for advisory in ids:
            assert advisory not in seen, f"duplicate advisory id {advisory}"
            seen.add(advisory)


def test_allowlist_covers_the_known_unfixed_advisories() -> None:
    ids = {i for row in _allowlist_entries() for i in row[0]}
    chromadb = {"PYSEC-2026-311", "PYSEC-2026-3813", "PYSEC-2026-3814", "PYSEC-2026-3815"}
    orjson = {"PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"}
    assert chromadb <= ids, "chromadb advisories dropped from the allowlist"
    assert orjson <= ids, "orjson advisories (no upstream fix as of 2026-12-11) missing"


def test_audit_job_reads_the_allowlist_not_inline_ids() -> None:
    job_steps = _doc()["jobs"]["dependency-audit"]["steps"]
    text = "\n".join(str(s.get("run", "")) for s in job_steps)
    assert "advisory-allowlist.txt" in text, "the audit must load the allowlist file"
    assert "PYSEC-" not in text, "advisory ids belong in the allowlist, not in ci.yml"
    assert "|| true" not in text, "the audit must never swallow its exit code"
