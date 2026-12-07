#!/usr/bin/env python3
"""Merge the repository's small-aspect documents into three aspect bundles.

Instead of one wall of text, related documents are grouped by what they are for:

- ``PROJECT_DOCS_PHASE7.md``    — Phase 7 brief + completion report (acceptance)
- ``PROJECT_DOCS_DELIVERY.md``  — handover, sign-off, go/no-go, build runbook
- ``PROJECT_DOCS_OPERATIONS.md``— rollback, n8n automation, agent skill

Each bundle concatenates its sources into a readable whole, with a Contents
table and demoted headings so every source nests under one title. They are
*views*: the originals stay in place, so the per-document contract tests under
``tests/docker/`` keep reading the real files and nothing links to a moved
document.

Deliberately **never** merged:

- ``ARCHITECTURE.md`` — the specification, source of truth
- ``TASK_BOARD.md`` — the pipeline record, source of truth
- ``SYSTEM_MAP.md`` — the standalone whole-system map
- ``README.md`` — the entry point; it links to the bundles instead of being
  embedded in the pages it routes readers to

The output is deterministic (no timestamps), which is what lets ``--check`` and
``tests/docker/test_project_docs.py`` catch drift.

Usage:
    python scripts/merge_docs.py            # (re)write the three bundles
    python scripts/merge_docs.py --check    # exit 1 if any bundle is stale
    python scripts/merge_docs.py --stdout   # print them, write nothing
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^(#{1,6})(\s+)(.*)$")


@dataclass(frozen=True)
class Bundle:
    """One generated file: its name, framing, and the sources it merges."""

    output: str
    title: str
    label: str
    intro: str
    sources: tuple[tuple[str, str], ...]


BUNDLES: tuple[Bundle, ...] = (
    Bundle(
        output="PROJECT_DOCS_PHASE7.md",
        title="M.I.K.E. — Phase 7 Bundle",
        label="Phase 7",
        intro=(
            "Phase 7 acceptance record: the implementation brief the agents were built\n"
            "from, followed by the completion report with its gate evidence and GO/NO-GO."
        ),
        sources=(
            ("PHASE7_AGENTS_BRIEF.md", "Phase 7 brief — seven runtime agents (implementation input)"),
            ("PHASE7_COMPLETION_REPORT.md", "Phase 7 completion report — gate evidence and GO/NO-GO"),
        ),
    ),
    Bundle(
        output="PROJECT_DOCS_DELIVERY.md",
        title="M.I.K.E. — Delivery & Verification Bundle",
        label="Delivery & verification",
        intro=(
            "Getting the release out and proving it: the Phase 5 handover package, the\n"
            "sign-off request with the recorded GO, the go/no-go checklist, and the\n"
            "fresh-clone build and verification runbook."
        ),
        sources=(
            ("HANDOVER.md", "Phase 5 handover release package (P5-T01 to P5-T05)"),
            ("SIGNOFF_REQUEST.md", "Phase 5 sign-off request and recorded Principal GO (P5-T06)"),
            ("GREEN_LIGHT_CHECKLIST.md", "Release go/no-go checklist (P5-T04)"),
            ("BUILD_VERIFICATION.md", "Fresh-clone build and verification runbook (P4-T08)"),
        ),
    ),
    Bundle(
        output="PROJECT_DOCS_OPERATIONS.md",
        title="M.I.K.E. — Operations Bundle",
        label="Operations",
        intro=(
            "Running the stack day to day and undoing changes safely: rollback\n"
            "procedures, the n8n workflow inventory and its automation constraints, and\n"
            "the agent skill used to parallelise work."
        ),
        sources=(
            ("ROLLBACK.md", "Rollback procedures — tool deploys, KB changes, restore interop (P5-T03)"),
            ("docker/n8n/workflows/README.md", "n8n workflow inventory and automation constraints"),
            (".claude/skills/agent/SKILL.md", "Agent skill — parallel subagents"),
        ),
    ),
)


def _header(bundle: Bundle) -> str:
    companions = " · ".join(
        f"[{other.label}]({other.output})" for other in BUNDLES if other.output != bundle.output
    )
    return (
        f"# {bundle.title}\n\n"
        "> **Generated file — do not edit by hand.** Rebuild with `make docs-merge`;\n"
        "> `make docs-merge-check` fails when it drifts from its sources.\n"
        ">\n"
        + "".join(f"> {line}\n" for line in bundle.intro.splitlines())
        + f">\n> Other bundles: {companions}\n"
        ">\n"
        "> Deliberately not merged anywhere: `ARCHITECTURE.md` (the specification)\n"
        "> and `TASK_BOARD.md` (the pipeline record) — the two source-of-truth\n"
        "> documents — plus `SYSTEM_MAP.md`. `README.md` is the entry point that\n"
        "> links here.\n"
    )


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _split_front_matter(text: str) -> tuple[list[str], str]:
    """Split a leading YAML front-matter block off (SKILL.md has one)."""
    if not text.startswith("---\n"):
        return [], text
    end = text.find("\n---\n", 4)
    if end == -1:
        return [], text
    block = [line for line in text[4:end].split("\n") if line.strip()]
    return block, text[end + 5 :]


def _demote(markdown: str, levels: int = 2) -> str:
    """Push every heading down ``levels`` so it nests under a ``##`` section.

    Lines inside fenced code blocks are left alone (a ``#`` there is a shell
    comment or a language directive, never a heading).
    """
    out: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in markdown.split("\n"):
        match = _FENCE.match(line)
        if match:
            marker, rest = match.group(1), match.group(2)
            if fence_char is None:
                fence_char, fence_len = marker[0], len(marker)
                out.append(line)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not rest.strip():
                fence_char = None
                out.append(line)
                continue
        if fence_char is not None:
            out.append(line)
            continue
        heading = _HEADING.match(line)
        if heading is not None:
            level = min(len(heading.group(1)) + levels, 6)
            out.append("#" * level + heading.group(2) + heading.group(3))
        else:
            out.append(line)
    return "\n".join(out)


def build(bundle: Bundle) -> str:
    """Build one bundle from its checked-in sources."""
    rows = [
        f"| {i} | {title} | [`{rel}`]({rel}) |"
        for i, (rel, title) in enumerate(bundle.sources, start=1)
    ]
    parts = [
        _header(bundle),
        "## Contents\n\n| # | Section | Source |\n|---|---------|--------|\n" + "\n".join(rows),
    ]
    for index, (rel, title) in enumerate(bundle.sources, start=1):
        path = REPO / rel
        if not path.is_file():
            raise FileNotFoundError(f"merge source missing: {rel}")
        front_matter, body = _split_front_matter(_read(path))
        section = [f"## {index}. {title}", f"*Source: [`{rel}`]({rel})*"]
        if front_matter:
            metadata = "\n".join(["> **Skill metadata**"] + [f"> - {line}" for line in front_matter])
            section.append(metadata)
        section.append(_demote(body).strip())
        parts.append("\n\n".join(section))
    return "\n\n---\n\n".join(part.strip() for part in parts) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when any bundle is missing or stale instead of writing them",
    )
    parser.add_argument("--stdout", action="store_true", help="print the bundles and write nothing")
    args = parser.parse_args(argv)

    rendered = {bundle.output: build(bundle) for bundle in BUNDLES}

    if args.stdout:
        for text in rendered.values():
            sys.stdout.write(text)
        return 0

    if args.check:
        stale = [
            name
            for name, text in rendered.items()
            if not (REPO / name).is_file() or _read(REPO / name) != text
        ]
        if stale:
            print(
                f"stale bundle(s): {', '.join(stale)} — run 'make docs-merge' to regenerate",
                file=sys.stderr,
            )
            return 1
        total = sum(text.count("\n") for text in rendered.values())
        print(f"{len(BUNDLES)} bundles up to date ({total} lines across {len(BUNDLES)} files)")
        return 0

    for name, text in rendered.items():
        (REPO / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {name} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
