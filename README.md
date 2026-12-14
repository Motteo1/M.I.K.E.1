# M.I.K.E. — My Internet-accessible Knowledge Engine

A self-hosted, **offline-capable personal AI assistant**. M.I.K.E. runs as a
private Docker stack of 16 Python services behind a reverse proxy, with a
React UI, Telegram bot, n8n automation, and a security model where every
state-changing action passes a **tiered human-approval engine** (Tier 0–3)
before it happens.

Everything in this repo is tests-first (2,324 tests, ≥95% coverage on the
shared library, mypy strict, ruff clean) and spec-driven — and every PR
re-proves it in CI (`.github/workflows/ci.yml`: ruff, mypy, pytest with the
coverage gate, secrets scan, bandit, dependency audit) — the two
source-of-truth documents:

| Document | Role |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | The specification: 43-table data model, §3 API contracts, §4 security (approval engine, 5-layer prompt-injection defense, sandboxing, secrets, backup) |
| [TASK_BOARD.md](TASK_BOARD.md) | The pipeline tracker: Phases 1–5 done (spec → TDD → validation → deployment readiness → handover, Principal GO recorded 2026-09-27), Phase 6 post-GO enhancements P6-T01–T08 (P6-T01–T07 merged via PRs #54–#58; P6-T08 schedule manager landed 2026-10-11) |

Docs: [ARCHITECTURE.md](ARCHITECTURE.md) · [TASK_BOARD.md](TASK_BOARD.md) · [BUILD_VERIFICATION.md](BUILD_VERIFICATION.md) · [PROJECT_DOCS_PHASE7.md](PROJECT_DOCS_PHASE7.md) · [PROJECT_DOCS_DELIVERY.md](PROJECT_DOCS_DELIVERY.md) · [PROJECT_DOCS_OPERATIONS.md](PROJECT_DOCS_OPERATIONS.md)

Reading straight through? The small-aspect documents are also bundled into
three **generated** files, grouped by aspect:

| Bundle | Covers |
|---|---|
| [PROJECT_DOCS_PHASE7.md](PROJECT_DOCS_PHASE7.md) | Phase 7 brief + completion report (acceptance evidence, GO/NO-GO) |
| [PROJECT_DOCS_DELIVERY.md](PROJECT_DOCS_DELIVERY.md) | Handover package, sign-off request, go/no-go checklist, fresh-clone runbook |
| [PROJECT_DOCS_OPERATIONS.md](PROJECT_DOCS_OPERATIONS.md) | Rollback procedures, n8n workflow inventory, agent skill |

Refresh them with `make docs-merge`; `make docs-merge-check` — and
`tests/docker/test_project_docs.py` — fail when they drift from their sources.
They are a convenience view only: the originals stay authoritative, and
`ARCHITECTURE.md`, `TASK_BOARD.md` and `SYSTEM_MAP.md` are never merged.

---

## What it does

- **Chat** with Mike over the web UI or Telegram; answers are grounded in your
  private **Knowledge Bank** (staged files → git-committed → vector-indexed in
  Chroma, retrievable fully offline).
- **Approvals with tiers.** Emails, tool deployments, code patches, knowledge
  writes, agent plans — each gets a composite risk score (9 context profiles ×
  risk/urgency/scope + modifiers), floored by a non-negotiable tier table.
  Tier 2 = password/PIN, Tier 3 = TOTP + password + cooldown. Batching and
  expiry included.
- **A sandboxed builder agent** ("build me an expense tracker") that generates,
  tests, and deploys tools — with **no** docker socket, no internet, no KB
  volume, seccomp-deny-by-default, and a Docker Proxy that allows exactly
  4 operations (build / run-test / push-to-local-registry / nothing else).
- **Tool recommendations.** Mike mines your own signals — saved interest
  keywords, search queries, task titles — and proposes evidence-backed,
  build-ready tools you can hand to the builder agent (`GET
  /api/v1/tool-recommendations`: read-only, every suggestion cites a real
  signal, deduped against your registered tools, heuristic engine keeps it
  working offline).
- **Scheduling.** Mike plans your time: flexible activities ("gym, 6–7pm,
  flexible") are placed into the free gaps around immovable calendar events,
  quiet hours, and deadlines — highest priority first; fixed activities are
  never moved, only reported as hard/soft conflicts with their approval tier
  (1 local, 2 when the linked event is Google-synced) — see `GET
  /api/v1/schedule/timeline` + `/conflicts` and the `SchedulePanel` in the UI.
  Background auto-placement is opt-in (`MIKE_SCHEDULE_AUTORESOLVE=1`,
  default off).
- **Daily life automation via n8n**: news/weather digests, task summaries,
  calendar reminders, interest mining, code-review triggers, agent kickoffs —
  all restricted to read-only + enqueue-only API calls (§4.3: automation never
  approves anything).
- **Offline degradation**: chat, KB retrieval, and queued email keep working
  with the NIC unplugged; the outbox flushes on reconnect. Locked in by an
  E2E suite, with a daemon-host drill (`make offline-drill`) for live
  verification (P5-T02).
- **Nightly backups (§4.9)**: age-encrypted pg dump + data tar + KB git bundle,
  Ed25519-signed manifest, 30-day rotation (first-of-month kept a year), and a
  restore path that verifies everything **before** touching the stack
  (`make backup` / `make restore GEN=<ts>`).
- **Audit everything**: an INSERT-only `audit_log` records every auth, approval,
  send, deploy, patch, and denial.

## Status (2026-12-13)

Per-phase snapshots (the test/service/table counts below are those recorded at
each phase's close, not the current head; current counts: 43 tables, 18 n8n
workflows, 23 packages — see SYSTEM_MAP.md and PHASE7_COMPLETION_REPORT.md).

| Phase | Scope | Status |
|---|---|---|
| 1 — Specification & architecture | ARCHITECTURE.md signed | ✅ |
| 2 — Tests-first implementation | 16 services + UI, 953 tests | ✅ |
| 3 — Validation | E2E sims, injection/escape batteries, static scans, 96% cov | ✅ |
| 4 — Deployment readiness | 19 Docker images, compose, setup.sh, smoke, migrations, n8n workflows, §4.9 backup/restore, build doc, P4-RH1 robustness sweep (proxy-only runners, ownership-scoped task repo, job persistence, task views, hardened DB engine factory) | ✅ |
| 5 — Final verification & handover | Clean-VM build, offline sim, rollback docs, GREEN_LIGHT checklist, handover package, sign-off request | ✅ **GO recorded 2026-09-27** — daemon-host items 7–11 remain before production bring-up |
| 7 — Runtime agents | Eight agents: inbox triage, meeting prep, KB curator, reflection, research, decision support, red team, weekly review (T08 extension); 42 tables, 10 revisions, 18 workflows | ✅ P7-T00–P7-T08 (P7-T01–T07 per brief; T08 extension) |
| 6 — Post-GO enhancements | Approval provenance (ui/telegram channel stamping + HMAC bridge), reminder delivery (UI pop-ups + Telegram push), tasks gateway surface (create/list/due/**complete**), security quick wins (CI quality gates, login brute-force lockout, maintenance cadence), tool recommendations (evidence-backed, offline heuristic), schedule manager (timeline/conflicts + flexible-activity auto-placement, tier-gated reschedule) | ✅ P6-T01–T08 (P6-T01–T07 merged via PRs #54–#58; P6-T08 landed 2026-10-11) |

**Dependency hygiene (2026-12-13).** A zero-reference audit of the declared
dependency set removed seven packages that nothing imports: `asyncpg` (no
async engine or asyncpg DSN exists — the session factories are psycopg),
`python-multipart` (no Form/File endpoints), `pydantic-settings` (no
BaseSettings), `python-dateutil` (was commented "# Weather"; weather runs in
the n8n workflows), `python-json-logger` (logging is structlog), `aiosmtplib`
and `aioimaplib` (reminder email is stdlib `smtplib`, §4.7). `pydantic-settings`
(chromadb) and `python-dateutil` (chromadb → kubernetes) still arrive
transitively, but the project no longer declares them directly. Gates at this
head: ruff clean, mypy --strict clean, 2,324 passed / 5 docker-deselected /
0 failed, coverage 98.43% on `mike_common` (gate ≥95%), secrets scan 0
findings, roster 12/12.

**Config hygiene (2026-12-13).** Dropped six stale mypy override entries
(`age.*`, `aioimaplib.*`, `n8n.*`, `python_pptx.*`, `mike_common.models.*`,
`mike_common.config`) for modules that are never imported or no longer exist —
mypy's "unused section(s)" note is gone, and the load-bearing docker-SDK skip
(`follow_imports = "skip"`) stays. Gates at this head: ruff clean, mypy
--strict clean, 2,324 passed / 5 docker-deselected / 0 failed, coverage
98.43% on `mike_common` (gate ≥95%), secrets scan 0 findings, roster 12/12.

**Gates and counts (2026-12-13).** The CI pytest job now enforces the same
coverage gate as `make test-coverage` (`--cov=services/shared/mike_common
--cov-fail-under=95`, contract-locked in `tests/docker/test_ci_workflow.py`),
and `scripts/migration_roundtrip.py` re-asserts the real schema — 43 tables,
head `telegram_link_code_01` — passing again after its 42-table assertions
went stale. The Makefile's test and docs targets now invoke the project venv
interpreter explicitly, matching lint/typecheck. Counts that the
telegram-link migration (2026-12-09) left behind are synced across the
source-of-truth documents: 43 tables / 11 revisions / head
`telegram_link_code_01` (README, ARCHITECTURE, TASK_BOARD, SYSTEM_MAP,
ROLLBACK, BUILD_VERIFICATION), 18 compose secrets and 112 documented
environment variables, and the §4.1 ICC amendment is stated correctly (ICC
enabled per the 2026-10-21 live-run finding; isolation via the separate
subnets). Gates at this head: ruff clean, mypy --strict clean (384 files),
2,324 passed / 5 docker-deselected / 0 failed, coverage 98.43% on
`mike_common` (gate ≥95%), secrets scan 0 findings across 568 tracked
files, roster 12/12, docs-merge-check clean.

**Security hardening (2026-12-07).** Registration is closed by default: an
empty database bootstraps its first account as `admin`, after which only an
admin token can create users (`MIKE_ALLOW_REGISTRATION=true` re-opens public
sign-up for development). Refresh re-reads the role from the database, deleted
accounts get 401, and `expires_in` is returned. Service tokens verify their
signature before their claims are trusted. Approvals enforce expiry
server-side — an expired request returns 410, the row flips to `expired`, the
refusal is audited, and decisions are a compare-and-set (409 on a second
decision). Conversations are scoped to the JWT subject (foreign IDs 404), and
the UI has a real login screen with 401-triggered refresh instead of a dev
bypass. The UI now calls the gateway's actual paths (`/api` base, `/auth/*`,
`/v1/*`), with the Vite dev server proxying them. At this head the suite is
**2,170 passed / 5 docker-deselected**, with only the three sandbox-only Pango
PDF tests failing (`libgobject-2.0-0` is not installable here); ruff and strict
mypy are clean and the secrets scan reports 0 findings.

**Docs bundles (2026-12-07).** The small-aspect documents are also generated
into three aspect bundles — Phase 7, delivery & verification, operations — by
`scripts/merge_docs.py` (`make docs-merge`), drift-locked by
`tests/docker/test_project_docs.py`. The originals remain authoritative.

**Agent roster check (2026-12-07).** `python scripts/agent_roster_check.py`
cross-checks all twelve runtime agents (four pre-Phase-7, eight Phase 7)
against identifiers, tables, tests, gateway routes, n8n triggers and approval
floors. All eight Phase 7 agents are in sync and there are no clashes. It
now resolves the earlier agents' surfaces too: `/api/v1/agent/plan` (plus
`/plans/{id}`), `/api/v1/builder/request` + `/builder/jobs[/{id}]`,
`/api/v1/code-review/run` and `/api/v1/diagnostic/run` (plus run reads). Code
review reads a job's staged files from the read-only builder-volume mount when
no git checkout exists, and missing diagnostic scanners downgrade the run to
`warn` rather than failing the nightly. Queued builder jobs now have a
consumer: the builder container claims them (`FOR UPDATE SKIP LOCKED`), runs
the orchestrator and records the outcome (a crashed job is requeued at
startup; each sandboxed test/lint run gets its own one-time Tier-1 approval
token, and staging is written through the builder's writable volume mount).
The read-only digest endpoints are mounted as well — `/api/v1/news`,
`/api/v1/interests`, `/api/v1/calendar/events`,
`/api/v1/conversations/{id}/summarize` — so the roster check is now fully
in sync: 12/12 agents, no clashes, no scheduler gaps. The automation
credential gap is closed: every n8n gateway call sends `X-Mike-Automation`,
resolved from the `mike_automation_token` Docker secret and accepted only on
the gateway's allowlisted routes. Details: SYSTEM_MAP.md §8.

Phase 5 so far: **P5-T01** sandbox portion re-verified green on a fresh clone
(1,694 tests / 5 docker-deselected / 0 failed, all static gates — this caught
and fixed a secrets-scan annotation regression); **P5-T02** delivered
(core-4 offline-session E2E green in-sandbox + the `make offline-drill`
daemon-host drill — it also caught and fixed a live KB API auth defect where
every real service-token request would have 401'd). The suite then stood
at **1,702 passed / 5 docker-deselected / 0 failed**, ruff + mypy strict
clean, secrets scan 0 findings (Phase 6 later lifted it to 1,854 — see below).

**P5-T03** delivered (`ROLLBACK.md` + 14 contract tests locking it to the real
machinery: approval-gated tool-container stop via the Docker Proxy, git
revert procedures, single-revision alembic reality, KB archive-not-rm
reversal with the new-approval-per-revert rule, and the exact restore.sh
exit-code table). **P5-T04** delivered (`GREEN_LIGHT_CHECKLIST.md` + 14
contract tests: the go/no-go checkoff with timestamps + evidence links,
honestly split into 7 sandbox-verified ✅ items and 7 ⏳ items that require
the Docker host, with the Principal sign-off row un-markable by design).**P5-T05** delivered (`HANDOVER.md` + 14
contract tests: the release package
summarizing P5-T01→T04 with evidence-only claims, an existence-asserted
inventory, honest flags for the two never-shipped scope files
(SECURITY_POLICY / TELEGRAM_SETUP), the known-issues record, and
verification status deferring to the checklist). **P5-T06 presented**
(`SIGNOFF_REQUEST.md` + 9 contract tests: the formal presentation to the
Principal with a **blank** GO/NO-GO decision block — the written decision
is the Principal's, gated on daemon-host checklist items 7–11).

**Post-GO (2026-09-27):** the Principal's written GO is recorded verbatim in
`SIGNOFF_REQUEST.md` §4 and on GREEN_LIGHT_CHECKLIST item 14 — the GO accepts
the Phase 5 record; it does not claim the live rehearsals ran. Two companion
deliverables landed: `scripts/bootstrap.sh` (contract: 14 tests in
`tests/docker/test_signoff_go_and_bootstrap.py`) — the one-command fresh-Linux
bring-up (`make bootstrap`): distro package install (apt/dnf/zypper) with
error checking, uv provisioning (system Python < 3.12 is fine — uv supplies
CPython 3.12), `uv sync --frozen --extra dev --extra docker -p 3.12`, first-run
validation (`import mike_common` + the full no-docker suite), and an optional
`make smoke` stack step with a documented Docker skip; `--check` mode mutates
nothing. And `SYSTEM_MAP.md` (contract: 8 tests in
`tests/docker/test_system_map.py`) — the whole-system map: 19 service
packages, the shared library internals, the test tree, and the real
file/directory dependency edges.

**Phase 6 (post-GO enhancements, 2026-09-27):** approval **provenance** —
every decision now records WHERE it was made: UI decisions stamp
`approver_channel="ui"`, and a new HMAC-verified `/internal/approvals/decide`
bridge stamps Telegram decisions with the chat-bound account (unknown chats
refused; Tier 2 re-enters the Telegram PIN and Tier 3 adds the account
password, both verified by the gateway); provenance is visible on approval
payloads and in the audit log. Linking uses a one-time code from Settings
(`telegram_link_code`, ten-minute expiry, single use). **Reminder delivery** — due calendar-event
reminders are computed (overdue catch-up included), persisted to the durable
outbox tagged `telegram:<chat_id>`, and flushed to Telegram by the bot worker
(defer ≠ fail offline); the UI ships a `ReminderBell` (polls
`/api/v1/reminders/due`, badge + list + Web Notification pop-ups). **Tasks**
finally have a gateway surface: create / list / due and **mark-as-done**
(`POST /api/v1/tasks/{id}/complete`, ownership-scoped 404s, 409 on repeat) —
wired to the UI task checkboxes.

**Security quick wins (P6-T04–T06, 2026-10-02):** a GitHub Actions **CI
quality-gate workflow** runs the repo's own locked commands on every PR and
to master (ruff, strict mypy, pytest, secrets scan, bandit, pip-audit —
`uv sync --frozen`, superseded runs cancelled); **login brute-force
protection** — a per-username sliding-window throttle (5 failures in 15 min
→ 15-min lock) that refuses a locked account with 429 + `Retry-After`
*before* password verification (correct password included) and audit-logs
every `auth.lockout`; and a **recurring-maintenance contract** —
`make rotate-secrets` (§4.8 quarterly credential rotation) plus
BUILD_VERIFICATION.md §9: nightly backup cadence and post-backup key escrow
off-host (exit 4 otherwise).

**CI is live.** `.github/workflows/ci.yml` runs the repo's own locked
commands on every PR and push to master (superseded runs cancelled):
`uv sync --frozen`, ruff, strict mypy, the full `not docker` pytest suite,
secrets scan, bandit, and a pip-audit/osv-scanner dependency audit with the
few no-fix-upstream chromadb advisories pinned by CVE in the workflow. The
first CI run caught (and the fixes contract-locked) six real issues, and it
surfaced 37 dependency advisories — since upgraded, including replacing the
EOL PyPDF2 with `pypdf`.

**Tool recommendations (P6-T07, 2026-10-02):** a read-only gateway surface —
`GET /api/v1/tool-recommendations` — mines the signed-in user's own signals
(weighted `interest_keyword`s, `search_query` text, task titles) and returns
evidence-backed, build-ready suggestions deduped against their
`registered_tool`s. 24 new contracts pin the discipline: §4.4 Layer 1 CDATA
prompt hardening, the evidence rule (every suggestion must cite a real
signal), slug-level dedupe of registered tools, deterministic capped ranking,
the read-only router (GET only), and a source-level guarantee that
`services/tool_recommender` never references any execution stack — the LLM
call is an injected seam, with a deterministic heuristic fallback that keeps
the surface working offline.

**Schedule manager (P6-T08, 2026-10-11):** time management finally has a
planner. A new `scheduled_activity` table (35th table at P6-T08, Alembic revision
`a7f1c2d4e5b6` — historical; the schema is now 43 tables at head
`telegram_link_code_01`) feeds a pure resolver
(`services/calendar_service/schedule_manager.py`) that treats calendar
events, quiet hours, and already-placed items as immovable busy windows and
drops `flexible` activities into the gaps — priority 4 first, DAILY/WEEKLY
RRULEs expanded over the horizon, 15-minute minimum slot. The gateway gains
`/api/v1/schedule`: a merged `timeline` (events + activities + due tasks), a
`conflicts` report (hard/soft severity + required tier), create/list
`activities`, and a tier-gated `reschedule` — local-only moves apply
immediately, Google-linked moves open a Tier-2 `approval_request` instead of
touching the synced event. An opt-in auto-resolver
(`MIKE_SCHEDULE_AUTORESOLVE=1`, default off, 168h lookahead) runs each cycle
inside the calendar worker and marks activities `scheduled` or `deferred`;
the task digest gained a deterministic conflict line (`conflict_digest()`);
and the UI ships a `SchedulePanel` (timeline + conflicts,
offline-tolerant). 47 new pytest contracts (18 gateway, 25 calendar, 4
digest) + 3 new UI vitest contracts are green.

Daemon-gated items (need a Docker host — now reachable via `make bootstrap`
on a fresh machine): `make smoke`, `make offline-drill`, setup.sh steps 4–6
(live alembic on PG16, admin+TOTP), `pytest -m docker` (5 PG16 testcontainers
tests), and the live reminder push E2E. The full suite now stands at
**2,324 passed / 5 docker-deselected / 0 failed**, ruff + mypy strict clean
(384 files), secrets scan 0 findings across 568 tracked files; UI vitest
92 across 31 files.

## Quick start

```bash
make bootstrap                                # fresh Linux machine: system deps → uv →
                                              #   locked env → validation → optional stack
sudo bash setup.sh                            # secrets, DB, admin+TOTP (one-time)
make smoke                                    # build all images, boot stack, health-probe everything
make offline-drill                            # P5-T02 offline simulation (after make smoke)
```

The full fresh-clone runbook — every command, expected output, timing, and
pass criteria — is [BUILD_VERIFICATION.md](BUILD_VERIFICATION.md). Dev gates:
`make lint`, `make typecheck`, `make test`, `make test-coverage`.

---

## Hardware requirements (recommendation)

The whole Compose stack is 16 Python services plus PostgreSQL 16, Ollama,
Chroma, n8n, Caddy and the local registry. Everything except Ollama is
lightweight — but Ollama is sized with `OLLAMA_KEEP_ALIVE=24h` and
`OLLAMA_MAX_LOADED_MODELS=1`, meaning `llama3.1:8b` (~4.7 GB at Q4) stays
**resident in RAM around the clock**, and the builder sandbox can claim up
to 6 CPUs / 8 GB / 1024 PIDs during a tool build. Those two facts drive the
numbers below.

| Tier | CPU | RAM | Disk | GPU | Good for |
|---|---|---|---|---|---|
| **Minimum** (eval / CI parity) | 4 cores | 16 GB | 50 GB SSD | none | Bringing the stack up, offline drills, CPU-only inference (usable, but slow — ~5–10 tok/s) |
| **Recommended** (daily driver) | 6–8 cores | 32 GB | 250 GB NVMe | optional | Full stack + resident 8B model + headroom for tool builds and nightly backups — **my default pick** |
| **Production / bigger models** | 12–16 cores | 64 GB | 500 GB+ NVMe | NVIDIA 16–24 GB VRAM | Concurrent chat sessions, 14B–32B models, heavy KB indexing and document generation |

**My opinion: 8 cores / 32 GB RAM / 250 GB NVMe is the sweet spot.** The
reasoning, in order of what actually binds:

- **RAM is the constraint, not CPU.** The base stack (Postgres, Chroma,
n8n, the Python services) settles around 6–8 GB; the resident 8B model adds
~6 GB; a builder-agent run can claim another 8 GB mid-build. 16 GB works
but you will be swapping exactly when Mike is building something; 32 GB
removes the trade-off entirely.
- **GPU is optional by design, valuable in practice.** The
offline-capable stack runs CPU inference fine, but a CUDA card improves
chat latency roughly 5–10×, and `OLLAMA_NUM_PARALLEL=2` means GPU also
serves a second concurrent session. If you chat daily, budget a 16 GB+ card
(RTX 3090/4090 ideal, RTX 4060 Ti 16 GB floor); if Mike is mostly digests,
approvals and n8n automation, skip the GPU and spend the money on RAM.
- **Disk grows steadily.** Model weights (~5 GB each you pull), Chroma
indexes, the KB volumes, and nightly age-encrypted backups with 30-day
rotation all accumulate — NVMe matters for Postgres and Chroma latency.
250 GB gives well over a year of headroom; off-host backup escrow
(BUILD_VERIFICATION.md §9) is the real safeguard, not local disk size.
- **Cores mainly serve builds.** The builder agent's test/lint loop, image
builds, and the 2,324-test suite all parallelize. BUILD_VERIFICATION.md's
fresh-clone baseline is ≥ 4 cores and ≥ 8 GB free disk — that is the floor
for `make bootstrap`, not a comfortable daily driver.

Dev/CI note: the full pytest suite and all static gates run on any 4-core /
16 GB box; the 5 docker-marked PG16 testcontainers tests additionally need a
Docker host (they stay deselected in CI, as does the daemon-gated live
rehearsal set — see GREEN_LIGHT_CHECKLIST items 7–11).

---

## Repository layout

```
mike/
├── ARCHITECTURE.md          # The spec (§1 inventory … §9 errata) — source of truth
├── TASK_BOARD.md            # Phase/task tracker w/ acceptance evidence — source of truth
├── BUILD_VERIFICATION.md    # Fresh-clone build & verification runbook (P4-T08)
├── ROLLBACK.md              # Rollback procedures: tool deploys, KB changes, restore interop (P5-T03)
├── GREEN_LIGHT_CHECKLIST.md # Release go/no-go: 14 items, timestamps + evidence (P5-T04)
├── HANDOVER.md              # Handover release package: P5-T01–T05 summary + inventory (P5-T05)
├── SIGNOFF_REQUEST.md       # Phase 5 sign-off request + recorded Principal GO (P5-T06)
├── SYSTEM_MAP.md            # Whole-system map: services, shared lib, tests, dep edges
├── PROJECT_DOCS_PHASE7.md    # GENERATED: Phase 7 brief + completion report (make docs-merge)
├── PROJECT_DOCS_DELIVERY.md  # GENERATED: handover, sign-off, go/no-go, build runbook
├── PROJECT_DOCS_OPERATIONS.md # GENERATED: rollback, n8n automation, agent skill
├── README.md                # This file
│
├── Makefile                 # lint / typecheck / test / test-coverage / build-images /
│                            #   smoke / offline-drill / migrate / migrate-down / clean
├── pyproject.toml           # Package + tooling config: deps, ruff, mypy strict,
│                            #   pytest markers (docker/slow), [tool.bandit] gate config
├── uv.lock                  # Locked dependency graph (uv sync --frozen is the contract)
├── .github/workflows/ci.yml # CI quality gates on every PR + push to master: ruff,
│                            #   mypy, pytest, secrets scan, bandit, dependency audit
├── alembic.ini              # Migration config (DSN via ALEMBIC_DATABASE_URL / secrets)
├── docker-compose.yml       # Whole stack: 5 isolated networks w/ exact CIDRs, 18 file
│                            #   secrets, healthcheck chains, hardened builder envelope
├── env.example              # All 112 runtime variables documented, zero real values
│                            #   (no leading dot per platform errata #5; setup.sh copies
│                            #   it to env.runtime which compose loads)
├── setup.sh                 # One-time host init: users/perms, every Docker secret,
│                            #   RS4096 JWT pair, Caddy certs, DB boot + alembic,
│                            #   admin user + TOTP QR; 'rotate-secrets' subcommand
├── .dockerignore            # Keeps secrets/env/caches/tests out of every build context
│
├── services/                # All Python services (import roots: services.*, mike_common)
│   ├── runtime.py           # Container entrypoint (`mike api|worker --service X`):
│   │                        #   §4.8 secret resolution, engine wiring, /startup health
│   ├── health_endpoint.py   # Loopback /startup+/healthz HTTP server for worker roles
│   ├── shared/mike_common/  # THE shared library:
│   │   ├── approval/        #   Tiered approval engine (9 profiles, floors, batching, expiry)
│   │   ├── db/              #   43 SQLAlchemy tables, portable PG/SQLite dialect types,
│   │                        #     hardened engine factory (create_hardened_engine, P4-RH1)
│   │   └── security/        #   Argon2id, TOTP, JWT RS256, HMAC service tokens,
│   │                        #     PathValidator, 5-layer prompt-injection primitives
│   ├── api_gateway/         # FastAPI front door: auth, approvals (+batches), chat,
│   │                        #   conversations, reminders, tool recommendations,
│   │                        #   health — the only internet-facing service
│   ├── knowledge_bank/      # KB 3-volume write path: stage → hash → one-time approval
│   │                        #   token → git commit → Chroma index → semantic search
│   ├── docker_proxy/        # docker.sock wrapper; strict 4-op allowlist, one-time
│   │                        #   approval tokens, denies-and-audits everything else
│   ├── builder_agent/       # Sandboxed builder: dimension analyzer, qwen2.5-coder
│   │                        #   multi-file gen, test/lint loop, security+coverage gates
│   ├── outbox_inbox/        # Connectivity-aware email outbox (SMTP flush w/ backoff) + IMAP
│   ├── search_notification/ # RSS/NewsAPI/Tavily/weather fetchers, interest scorer,
│   │                        #   notification outbox → n8n mike-notify webhook
│   ├── telegram_bot/        # 9 commands, tiered inline approvals, PIN/password factors,
│   │                        #   quiet hours, dedup
│   ├── calendar_service/    # Google OAuth2 / ICS / local providers, sync tiers, reminders
│   ├── task_service/        # Tasks + subtasks, NLP parser ("add a task by Friday"), digest
│   ├── analytics_service/   # Metric ingestion, trend rollups, LLM insights, CSV export
│   ├── knowledge_graph/     # NER → relationship edges → NetworkX → D3 JSON
│   ├── document_generator/  # DOCX/PPTX/PDF/HTML rendering (Jinja2, python-pptx, WeasyPrint)
│   ├── code_review/         # pygit2 diffs → LLM findings → SystemPatch proposals (Tier 3)
│   ├── agent_planner/       # Goal decomposition, dependency graph, checkpoint approvals
│   ├── debug_trace/         # OpenTelemetry ingest/query, Tier-3-gated log-level registry
│   ├── self_diagnostic/     # pylint/bandit scan harness → patch proposals → apply gate
│   ├── personalization/     # Interest weights, weather prefs, notification rules
│   ├── testing_framework/   # Enhancement 10: mock Ollama/Telegram/SMTP/IMAP + 30-scenario
│   │                        #   library (email→approval→send, KB-propose, builder deploy…)
│   │                        # + HTML reports
│   └── tool_recommender/    # P6-T07 module-only package: signal mining (interests,
│                            #   searches, tasks) + evidence-first suggestion engine
│
├── ui/                      # React 18 + Vite + TS (no framework, no hardcoded URLs)
│   ├── src/api.ts           #   Same-origin /api base (VITE_API_BASE override)
│   ├── src/App.tsx          #   Shell wiring chat + dashboard + panels
│   ├── src/components/      #   The 13 spec components (each with .test.tsx + .stories.tsx):
│   │                        #     ApprovalDashboard, Chat, DomainBrowser, FeedbackSearch,
│   │                        #     UploadWidget, SettingsPanel, CalendarPanel, TaskList,
│   │                        #     AnalyticsCharts, GraphViz, CodeReviewFindings,
│   │                        #     AgentPlanSteps, DebugPanel
│   │                        #   + test-only additions (no stories yet): ReminderBell
│   │                        #     (P6-T02) and SchedulePanel (P6-T08)
│   ├── src/sw.ts            #   Service worker: cache-first shell, network-first API (offline)
│   └── dist/                #   Build output (gitignored; built inside the ui-caddy image)
│
├── docker/                  # Build-time artifacts only (runtime secrets land in secrets/)
│   ├── base/Dockerfile      #   Hardened shared base: python:3.12-slim, uv sync --frozen,
│   │                        #     non-root 10001, tini, curl; every service image builds FROM this
│   ├── services/<name>/     #   18 per-service images (16 python + ui-caddy + n8n) with
│   │                        #     tini entrypoints wired to services/runtime.py allowlists
│   ├── n8n/workflows/       #   18 n8n workflow JSONs baked into the image (P4-T07/P4-T09 + Phase 7 agent triggers)
│   ├── security/            #   builder-sandbox-profile.json — deny-by-default seccomp
│   └── secrets/             #   RUNTIME-ONLY, gitignored, 0600 (created by setup.sh — never commit)
│
├── tests/                   # Mirrors services/ + cross-cutting suites (pytest, asyncio auto):
│   ├── models/              #   43-table model contracts + PG16 testcontainers (docker mark)
│   ├── db/                  #   Hardened DB engine factory contract (36 tests, P4-RH1)
│   ├── security/            #   50-payload prompt-injection battery, 20-vector sandbox-escape battery
│   ├── integration/         #   Real FastAPI apps over shared SQLite + embedded Chroma
│   ├── e2e/                 #   5 full-wire simulations (email, builder deploy, KB,
│   │                        #     self-heal, offline) + P5-T02 offline-drill suite
│   ├── api_schemas/         #   §3 contract schemas for all 18 endpoint groups
│   ├── docker/              #   Contract tests: Dockerfiles, compose spec, env.example, setup.sh,
│   │                        #     smoke tooling, n8n workflow JSONs
│   ├── runtime/             #   Entrypoint/worker/health wiring tests
│   └── framework/           #   testing_framework mock/scenario suite
│
├── alembic/                 # migrations/ v1.0.0 + Phase 7 chain — 43 tables; pristine downgrade
├── scripts/
│   ├── smoke.sh             # First-build smoke: registry → build → up --wait → probe everything
│   ├── bootstrap.sh         # One-command fresh-Linux bring-up: deps → uv → env → validate → stack
│   ├── offline_drill.sh     # P5-T02 offline drill: egress cut → core-4 → reconnect → verdict
│   ├── backup.sh            # §4.9 nightly backup: pg_dump + data tar + KB bundle →
│   │                        #   age-encrypted (pyage), Ed25519-signed manifest, 30d/1y rotation
│   ├── restore.sh           # §4.9 restore: verify-then-mutate, dry-run mode, Tier-3 gate
│   ├── migration_roundtrip.py  # Re-runnable evidence: 43 tables up→down→up
│   ├── merge_docs.py        # Generates the three PROJECT_DOCS_*.md aspect bundles
│   │                        #   (`make docs-merge`; `--check` is the drift lock)
│   ├── agent_roster_check.py   # Cross-checks the 12 runtime agents against the code:
│   │                        #   routes, tables, tests, n8n triggers, tier floors
│   └── secrets_scan.py      # TruffleHog-equivalent scan (9 formats + entropy) — CI gate
│
├── coverage_phase3.json     # Tracked P3-T12 coverage evidence (phase gate artifact)
├── htmlcov/, .coverage      # Local coverage output (gitignored; regenerable)
└── alembic/versions/        # (see alembic/ above)
```

### The 5 networks (why placement matters)

`frontend` (Caddy, internet) · `backend` (all services, no egress) ·
`knowledge-net` (internal: KB + Chroma only) · `sandbox` (internal: builder +
proxy only) · `egress` (Caddy alone). Per the §4.1 amendment (2026-10-21),
ICC is enabled on every bridge — the original disabled setting broke all
east-west traffic on the daemon host; isolation comes from the separate
subnets. Nothing in `backend` can reach the internet, which is what makes the
outbox/online-offline seam (P3-T07) enforceable rather than aspirational.

## Security model in one paragraph

Every state-changing action becomes an `approval_request` scored by the
approval engine and floored by the §4.3 tier table (patches, shell exec,
log-level, tool delete = Tier 3, always). External content is CDATA-wrapped,
system prompts hardened, function args blocklisted+validated, LLM output
scanned for leaks/entropy, and retrieval results wrapped in tamper-evident
`<kb-result>` blocks (§4.4 L1–L5). Secrets exist only as Docker file secrets
written by `setup.sh` (never env blocks, never compose, never this repo).
All sensitive actions land in an INSERT-only audit log.

## Next steps

Phase 5 is complete with the Principal's written GO (2026-09-27, recorded in
`SIGNOFF_REQUEST.md`). Production bring-up on a fresh Linux machine:
`make bootstrap` → `sudo bash setup.sh` → `make smoke` → the remaining
GREEN_LIGHT_CHECKLIST items 7–11 (`make offline-drill`, `pytest -m docker`,
live backup/restore rehearsal) — then fill their timestamps on the checklist.
The Status section above is updated with each task — keep it and the two
source-of-truth files current with any change you make.
