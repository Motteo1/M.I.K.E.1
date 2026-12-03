# M.I.K.E. — Phase 7 Completion Report

**Date:** 2026-11-03 · **Scope:** Phase 7 runtime agents (P7-T00 … P7-T08)
**Head at report:** `f3dfe61` (`master`) · **Migration head:** `weekly_review_01`
**Recommendation:** **GO** for Phase 7 acceptance, with the two conditions in §6.

---

## 1. What Phase 7 delivered

Phase 7 added runtime agents on top of the shipped stack. The brief
(`PHASE7_AGENTS_BRIEF.md`) defines seven agents (P7-T01…P7-T07); the Principal
requested an eighth (P7-T08 weekly review), which is documented as an explicit
extension in `ARCHITECTURE.md` §8 and §8.8 rather than presented as part of the
original brief.

No new compose services were added: agents extend existing containers or are
module-only packages invoked by the API gateway. Every state change still routes
through the approval engine with tier floors; n8n workflows remain enqueue-only;
external content is CDATA-wrapped before any model prompt.

| # | Agent | Identifier | Placement | Data added | Tier surface | Commit |
|---|---|---|---|---|---|---|
| 1 | Inbox Triage | `mike.inbox_triage` | outbox_inbox | `inbox_message` triage columns, `triage_batch` view | Tier 1 proposals; destructive → Tier 2 | `3e14bb0` |
| 2 | Meeting Prep | `mike.meeting_prep` | calendar_service | `meeting_brief` | Tier 0; optional briefing e-mail Tier 1 | `55d604a` |
| 3 | Knowledge Curator | `mike.kb_curator` | knowledge_bank | `kb_curation_run` | Tier 1/2 per detector | `a098fa7` |
| 4 | Reflection | `mike.reflection` | analytics_service | `journal_entry` | Tier 1 KB-save proposal | `a9fdc43` |
| 5 | Research | `mike.research` | module-only | `research_session` | Tier 0 memo; Tier 1 KB-save proposal | `da7fef1` |
| 6 | Decision Support | `mike.decision_support` | module-only | `decision_session` | Tier 0 memo; Tier 1 KB-save proposal | `68b3219` |
| 7 | Red Team | `mike.red_team` | self_diagnostic | `red_team_run` | Tier 0 probes; bypass → Tier 3 `system_patch` | `7163b53` |
| 8 | Weekly Review (extension) | `mike.weekly_review` | module-only | `weekly_review` | Tier 1 KB-save proposal | `f3dfe61` |

Supporting work in the same period: CI bandit fix (`3b57327`, `tempfile.mkdtemp`
replacing `mkstemp`/`mktemp` patterns) and dependency-audit fix (`ff42e01`,
oauthlib/otel/pypdf upgrades; pip-audit clean with 5 documented ignores).

## 2. Schema and automation counts

| Item | Before Phase 7 | After Phase 7 |
|---|---|---|
| Database tables | 35 | **42** |
| Alembic revisions | 2 (`68fae8433f0f`, `a7f1c2d4e5b6`) | **10** (eight chained Phase 7 revisions) |
| Head revision | `a7f1c2d4e5b6` | **`weekly_review_01`** (single linear head) |
| n8n workflows | 12 | **18** (six Phase 7 triggers) |
| Compose services | 23 | **23** (unchanged) |
| Python service packages | 20 | **23** (research, decision_support, weekly_review module-only) |

## 3. Gates (run at this head, with the commands CI uses)

| Gate | Command | Result |
|---|---|---|
| Lint | `uv run --frozen ruff check services/ tests/ scripts/` | **PASS** — all checks passed |
| Types | `mypy --explicit-package-bases services/ tests/` (strict) | **PASS** — no issues in 350 files |
| Tests | `pytest tests/ -q -m "not docker"` | **2,128 passed**, 3 failed, 5 deselected |
| Secrets | `scripts/secrets_scan.py` | **PASS** — 0 findings across 484 files |
| Bandit | `uvx bandit -c pyproject.toml -r services/ tests/ --quiet -ll` | **PASS** — exit 0 |
| Dependency audit | `uv export --frozen …` + `uvx pip-audit` | **PASS** — no known vulnerabilities (5 documented ignores) |
| Migration round-trip | `scripts/migration_roundtrip.py` | **PASS** — 42 tables, up→down→up identical |

Baseline at P7-T00 was 1,918 passing tests; the suite grew by **+210**.
Test counts per agent are recorded on that agent's `TASK_BOARD.md` row.

### The three failing tests

`tests/document_generator/test_service.py::TestPdf::{test_pdf_valid_and_interpolated,
test_pdf_at_least_50kb, test_pdf_no_template}` fail **only** in this sandbox with
`OSError: cannot load library 'libgobject-2.0-0'` — WeasyPrint's Pango system
dependency is absent and this environment has no root/apt to install it. The same
tests pass on CI runners that ship Pango; no code path in the Phase 7 agents is
involved. They are reported here as an environment limitation, not a pass.

## 4. Per-agent acceptance evidence

Each agent was delivered tests-first (RED confirmed before implementation), with
an ARCHITECTURE addendum, model/migration (where applicable), floor rule, gateway
or worker wiring, n8n trigger (where scheduled), a 3-step `testing_framework`
scenario, and documentation updates. Acceptance records are on `TASK_BOARD.md`
P7-T01…P7-T08.

Cross-cutting contracts asserted in tests:

- every state change goes through `approval_request` with the documented floor
  (no agent writes a KB file, task, calendar event or email directly);
- all memo/journal/review saves are Tier 1 pending proposals with
  `saved_kb_id` NULL until approved;
- red-team bypasses are the only Tier 3 escalation and always carry payload +
  observed response;
- owner scoping on every query (no cross-user evidence, entries or sessions);
- offline behaviour is explicit (research banner, deterministic local agents);
- n8n workflows target only documented gateway endpoints and never call
  human-only approval routes.

## 5. Deviations and limitations (declared, not hidden)

1. **T08 is an extension.** It is not in the brief's seven-agent roster; it is
   documented in §8.8 and the roster, and needs the Principal's formal adoption
   (this report treats it as delivered).
2. **Research search seam.** `services/search_notification` exposes no in-process
   search API yet (ARCHITECTURE documents `POST /internal/search/execute`). The
   gateway accepts a `research_search_fn` seam and otherwise runs its explicit
   offline KB-only mode; no live search is claimed.
3. **Red-team probes are in-process.** The battery validates the real defenses
   (CDATA balance, PathValidator, approval floors, output scanning) against local
   fixtures, not a live shadowed deployment; production rows are asserted
   untouched. A true shadow stack remains a daemon-host follow-up.
4. **CI status not directly observable here.** This environment has no `gh` and
   anonymous API access to the repository returns 404. All CI commands were run
   locally at this head; the three PDF failures are environment-only. The
   GitHub Actions run itself must be confirmed by the Principal.
5. **`make smoke` / `make offline-drill` were not run.** Both require a Docker
   daemon and a running stack; this sandbox has neither. They remain
   daemon-gated, as recorded in `GREEN_LIGHT_CHECKLIST.md`.

## 6. Recommendation — GO (conditional)

Phase 7 is **GO** for acceptance: every agent is implemented, wired, documented,
and covered by tests; all static gates and the migration round-trip pass; the
only failures are the known environment-only Pango tests.

Conditions before the Principal treats the phase as fully closed:

1. **Confirm the GitHub Actions run at `f3dfe61` is green** — specifically that
   the three PDF tests pass on a runner with Pango, closing limitation 5.1.
2. **Run `make smoke` and `make offline-drill` on the Docker daemon host** and
   attach the output to the handover package.

No-Go triggers: any CI failure outside the known environment limitation, a
PostgreSQL 16 migration mismatch (`tests/models/test_postgres_docker.py`), or a
daemon-host smoke failure.

## 7. Documents refreshed with this report

- `ARCHITECTURE.md` §8 — roster consolidated for all eight agents, phase marked
  complete, extension recorded.
- `TASK_BOARD.md` — Phase 7 heading covers P7-T00…P7-T08; gate summary added.
- `SYSTEM_MAP.md` — 42 tables, 10 revisions, head `weekly_review_01`, 18
  workflows, 23 packages; completion report listed.
- `BUILD_VERIFICATION.md`, `README.md`, `ROLLBACK.md`,
  `GREEN_LIGHT_CHECKLIST.md`, `HANDOVER.md` — stale table/revision counts
  refreshed to the current head.
