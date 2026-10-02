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


def test_lint_job_runs_repo_ruff() -> None:
    assert "ruff check services/ tests/" in TEXT, "the exact repo lint command"


def test_typecheck_job_runs_strict_mypy() -> None:
    assert "--explicit-package-bases" in TEXT and "mypy" in TEXT


def test_test_job_runs_nondocker_suite() -> None:
    assert 'pytest' in TEXT and 'not docker' in TEXT


def test_secrets_scan_and_bandit_jobs() -> None:
    assert "scripts/secrets_scan.py" in TEXT, "the secrets gate"
    assert "bandit" in TEXT, "the bandit gate"


def test_dependency_audit_job() -> None:
    assert "pip-audit" in TEXT or "osv-scanner" in TEXT, (
        "locked dependencies must be checked against advisories"
    )
