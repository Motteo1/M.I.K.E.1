"""PROJECT_DOCS_*.md contracts (RED first).

The repository's small-aspect documents are bundled by aspect into three
generated files (``scripts/merge_docs.py``, ``make docs-merge``):

- ``PROJECT_DOCS_PHASE7.md``     — Phase 7 brief + completion report
- ``PROJECT_DOCS_DELIVERY.md``   — handover, sign-off, go/no-go, build runbook
- ``PROJECT_DOCS_OPERATIONS.md`` — rollback, n8n automation, agent skill

This contract keeps the set honest against its sources:

- every bundle exists, its code fences are balanced, and its Contents table
  lists exactly the sections it carries;
- every small-aspect document is merged in exactly one bundle, with its
  headings demoted rather than mangled, and the originals stay on disk so their
  own contract tests keep reading the real files;
- the merge is reproducible: regenerating from the sources produces the
  checked-in bytes, so a source edit without a rebuild fails here;
- the two source-of-truth documents (``ARCHITECTURE.md``, ``TASK_BOARD.md``)
  and ``SYSTEM_MAP.md`` are never embedded as sections;
- the set stays small (2-3 files) and ``README.md`` routes readers to all three
  and names the rebuild command.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "merge_docs.py"
README = REPO / "README.md"
MAKEFILE = REPO / "Makefile"

# The grouping and its members, restated here on purpose: the script cannot
# silently move, drop or duplicate a document without this contract noticing.
BUNDLES: dict[str, tuple[str, ...]] = {
    "PROJECT_DOCS_PHASE7.md": (
        "PHASE7_AGENTS_BRIEF.md",
        "PHASE7_COMPLETION_REPORT.md",
    ),
    "PROJECT_DOCS_DELIVERY.md": (
        "HANDOVER.md",
        "SIGNOFF_REQUEST.md",
        "GREEN_LIGHT_CHECKLIST.md",
        "BUILD_VERIFICATION.md",
    ),
    "PROJECT_DOCS_OPERATIONS.md": (
        "ROLLBACK.md",
        "docker/n8n/workflows/README.md",
        ".claude/skills/agent/SKILL.md",
    ),
}

# Never merged: source of truth (+ the entry point that links to the bundles).
EXCLUDED = ("ARCHITECTURE.md", "TASK_BOARD.md", "SYSTEM_MAP.md", "README.md")


def _text(name: str) -> str:
    path = REPO / name
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _first_heading(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def _contents_block(text: str) -> str:
    """Just the Contents table — merged docs carry numbered tables of their own."""
    match = re.search(r"^## Contents\n(.*?)^---$", text, re.M | re.S)
    return match.group(1) if match is not None else ""


# ── existence / sanity ───────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_bundle_exists(name: str) -> None:
    assert (REPO / name).is_file(), f"{name} is a generated bundle deliverable"


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_code_fences_balanced(name: str) -> None:
    assert _text(name).count("```") % 2 == 0, f"unclosed code fence in {name}"


def test_script_exists() -> None:
    assert SCRIPT.is_file(), "the merge generator is scripts/merge_docs.py"


def test_bundle_set_stays_small() -> None:
    assert 2 <= len(BUNDLES) <= 3, f"{len(BUNDLES)} bundles — the set is meant to stay at 2-3 files"


# ── coverage of the merge set ────────────────────────────────────────────────


def test_every_document_is_merged_exactly_once() -> None:
    merged = [doc for docs in BUNDLES.values() for doc in docs]
    assert len(merged) == len(set(merged)), "a document is merged into more than one bundle"
    for rel in merged:
        assert (REPO / rel).is_file(), f"{rel} must exist to be merged"
    for rel in EXCLUDED:
        assert rel not in merged, f"{rel} must not be merged"


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_bundle_covers_its_sources(name: str) -> None:
    text = _text(name)
    for rel in BUNDLES[name]:
        assert f"*Source: [`{rel}`](" in text, f"{rel} must be merged into {name}"


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_source_headings_survive_demotion(name: str) -> None:
    """Each doc's own H1 becomes an H3 under its H2 section (comments in code
    fences are untouched, which is why this checks the heading text only)."""
    text = _text(name)
    for rel in BUNDLES[name]:
        title = _first_heading(REPO / rel)
        assert title, f"{rel} must open with an H1 heading"
        assert f"### {title}" in text, f"{rel}'s heading must be demoted to '### {title}'"


def test_originals_are_left_in_place() -> None:
    for rel in (doc for docs in BUNDLES.values() for doc in docs):
        assert (REPO / rel).is_file(), f"{rel} must remain on disk (a bundle is a view, not a move)"


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_contents_table_lists_every_section(name: str) -> None:
    text = _text(name)
    rows = re.findall(r"^\| \d+ \| ", _contents_block(text), re.M)
    sections = re.findall(r"^## \d+\. ", text, re.M)
    expected = len(BUNDLES[name])
    assert len(rows) == expected, f"{name}: Contents table has {len(rows)} rows for {expected} sources"
    assert len(sections) == expected, f"{name}: bundle has {len(sections)} sections for {expected} sources"


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_source_of_truth_not_embedded(name: str) -> None:
    headers = re.findall(r"^## \d+\. .*$", _text(name), re.M)
    for excluded in EXCLUDED:
        assert not any(excluded in header for header in headers), (
            f"{excluded} must not be a merged section in {name}"
        )


def test_source_of_truth_stays_in_place() -> None:
    for name in ("ARCHITECTURE.md", "TASK_BOARD.md", "SYSTEM_MAP.md"):
        assert (REPO / name).is_file(), f"{name} must stay in place"


# ── reproducibility (drift lock) ─────────────────────────────────────────────


def test_regeneration_matches_checked_in_bundles() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        "a generated bundle has drifted from its sources — run 'make docs-merge'\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )


# ── wiring ───────────────────────────────────────────────────────────────────


def test_make_targets_exist() -> None:
    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert re.search(r"^docs-merge:.*##", makefile, re.M), "make docs-merge must exist with a help comment"
    assert re.search(r"^docs-merge-check:.*##", makefile, re.M), "make docs-merge-check must exist"
    phony = re.search(r"^\.PHONY:(.*)$", makefile, re.M)
    assert phony is not None and "docs-merge" in phony.group(1)


def test_readme_points_at_every_bundle() -> None:
    readme = README.read_text(encoding="utf-8")
    for name in BUNDLES:
        assert name in readme, f"README must link {name}"
    assert "make docs-merge" in readme, "README must name the rebuild command"
    assert "source of truth" in readme, "README must keep stating which docs are authoritative"
