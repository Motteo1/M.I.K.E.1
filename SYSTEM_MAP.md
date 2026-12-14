# M.I.K.E. — System Map

Whole-system map: every service, the shared library, the test tree, and the
real dependency edges between files and directories, grounded in the
repository as it exists at HEAD (Phases 1–5 complete with GO; Phase 6
P6-T01–T08 delivered; Phase 7 complete with all eight agents; a December 2026
security-hardening pass on auth, registration, approvals and the UI; and the
2026-12-13/14 project-review pass — PRs #82–#87: CI coverage gate, doc count
syncs, uv.lock reconciliation, test-assertion fixes — with every count in
this document re-verified against disk on 2026-12-14).

- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2.0, PostgreSQL 16, uv-locked
  environment (`uv.lock`), containerized with Docker Compose behind Caddy.
- **Scale:** **23 python service packages** under `services/` (17 runtime
  services + the `shared` library + the `testing_framework` + the
  `tool_recommender` + the module-only `research`, `decision_support` and
  `weekly_review` packages), 43 database
  tables (single linear Alembic chain, head `telegram_link_code_01` after the
  Telegram channel wiring),
  23 compose services (16 python + 7 infrastructure: db, chroma, ollama,
  registry, mail-relay, caddy, n8n) carried by five CIDR-pinned bridge
  networks — frontend 172.20.0.0/24, backend 172.20.1.0/24, sandbox
  172.20.2.0/24, search-net 172.20.3.0/24, knowledge-net 172.20.4.0/24 —
  with backend, sandbox and knowledge-net internal (no internet egress) and
  inter-container communication enabled per the 2026-10-21 live-run finding.

## 1. Repository layout (top level)

```
├── services/                 all Python packages (see §2)
├── tests/                    test tree mirroring the services (see §4)
├── alembic/                  migrations (single linear head telegram_link_code_01; 43 tables + triage view)
├── docker/                   per-service Dockerfiles, secrets template dir,
│                             n8n/workflows (18 queue/ops JSON exports incl. the P7-T01–T08 agent triggers),
│                             docker/security (builder seccomp profile, pip-audit advisory allowlist)
├── ui/                       React + TypeScript SPA (Vite, bun.lock, vitest
│                             tests, PWA service worker) served by the caddy
│                             container — login, chat, approvals, tasks,
│                             calendar, analytics, graph, debug panels
├── .github/workflows/        CI pipeline (ci.yml — 8 jobs: ruff, mypy --strict,
│                             pytest with the mike_common coverage floor ≥95%,
│                             secrets scan, bandit, dependency audit, n8n image
│                             smoke, agent roster cross-check)
├── scripts/                  operational shell/python entrypoints (§5)
├── setup.sh                  host provisioning (users, §1.4 data tree, all 18
│                             compose-named secret files + Caddy TLS pair,
│                             db boot + live alembic, admin user + TOTP)
├── docker-compose.yml        23 services: 16 python + 7 infra (db, chroma,
│                             ollama, registry, mail-relay, caddy, n8n)
├── Makefile                  dev/ops targets (bootstrap, install, smoke, …)
├── ARCHITECTURE.md           signed spec (source of truth for scope)
├── BUILD_VERIFICATION.md     the command-level verification runbook
├── ORACLE_DEPLOY.md          Oracle Cloud deployment runbook (host shape →
│                             secrets → build → up; checked by
│                             scripts/oci_preflight.sh)
├── ROLLBACK.md               reversal procedures (P5-T03)
├── GREEN_LIGHT_CHECKLIST.md  release go/no-go (P5-T04)
├── HANDOVER.md               handover release package (P5-T05)
├── PHASE7_AGENTS_BRIEF.md    Phase 7 implementation input (seven agent prompts)
├── PHASE7_COMPLETION_REPORT.md  Phase 7 gates, acceptance evidence and GO/NO-GO
├── SIGNOFF_REQUEST.md        Principal sign-off record (P5-T06)
├── SYSTEM_MAP.md             this document
├── PROJECT_DOCS_PHASE7.md     GENERATED: Phase 7 brief + completion report
├── PROJECT_DOCS_DELIVERY.md   GENERATED: handover, sign-off, go/no-go, runbook
├── PROJECT_DOCS_OPERATIONS.md GENERATED: rollback, n8n automation, agent skill
├── TASK_BOARD.md             per-task acceptance records (source of truth)
├── README.md                 project overview + status
├── env.example               environment template (112 variables,
│                             contract-locked by tests/docker/test_env_example.py;
│                             secret names only — values live in file secrets)
└── pyproject.toml / uv.lock  packaging + locked dependency set
```

## 2. Service packages (`services/`)

Every service is a small FastAPI app sharing one hardened base
(`services/shared/`) and one DB engine factory. 17 runtime services plus six
non-runtime packages (shared, testing_framework, tool_recommender, and the
module-only research, decision_support and weekly_review agents):

| Package | Role (from the module docstring) | Compose service |
|---|---|---|
| `api_gateway` | Sole ingress: JWT auth (Telegram users), HMAC-scoped internal proxying, rate limits; also mounts the P6-T08 `/api/v1/schedule` router (`routers/schedule.py`: timeline, conflicts, create/list/reschedule activities) | `api-gateway` |
| `agent_planner` | Agent Planner (§2.16/§4.3): plans, approvals, tool orchestration | `agent-planner` |
| `analytics_service` | Metric ingestion, trend computation, dashboard rollups, CSV (§2.13); P7-T04 `reflection.py` (§8.4 Reflection Agent + `journal_entry`) | `analytics-service` |
| `research` | On-demand research agent (§8.5, P7-T05): sub-query rounds via search seam, cited memo, contradictions, Tier-1 `research_memo_save`; module-only (no container) | — |
| `self_diagnostic` red team | §8.7 adversarial battery (`red_team_payloads/`, 50 descriptors) run shadowed on cron/post-patch/manual; Tier-3 `system_patch` escalation + outbox alert; `red_team_run` | `self-diagnostic` |
| `weekly_review` | Weekly review agent (§8.8, P7-T08): commitments vs carried work, decisions, blockers, ≤3 evidence-backed next-week priorities, Tier-1 `weekly_review_save`; module-only (no container) | — |
| `decision_support` | On-demand decision structuring (§8.6, P7-T06): KB/tasks/conversations/audit evidence, gaps, non-directive memo, Tier-1 `decision_memo_save`; module-only (no container) | — |
| `builder_agent` | Tool-building agent (§4.5): sandboxed proxy-only runners, job persistence | `builder-agent` |
| `calendar_service` | Calendar domain (Google Calendar via client-secret file); P6-T08 `schedule_manager.py` (pure `ScheduleResolver`) + `auto_scheduler.py` (opt-in, `MIKE_SCHEDULE_AUTORESOLVE=1`, hooked into the reminder worker); P7-T02 `meeting_prep.py` (§8.2 Meeting Prep Agent + `meeting_brief`) | `calendar-service` |
| `code_review` | Code Review Service (§2.15) | `code-review` |
| `debug_trace` | Debug/trace domain (§2.17) | `debug-trace` |
| `document_generator` | Document Generation Service (§2.14) | `document-generator` |
| `knowledge_bank` | KB retrieval over the knowledge-net; FastAPI surface with HMAC-verified service tokens; Chroma client; P7-T03 `curator.py` (§8.3 Knowledge Curator + `kb_curation_run`) | `knowledge-bank` |
| `knowledge_graph` | Knowledge Graph Service (§3.11) | `knowledge-graph` |
| `outbox_inbox` | Transactional outbox → inbox pipeline; approved email delivery; P7-T01 `triage.py` (§8.1 Inbox Triage Agent: classification, tier-routed proposals, one batch per run) | `outbox-inbox` |
| `search_notification` | Web/news search + notifications (NewsAPI/Tavily via secret files) | `search-notification` |
| `self_diagnostic` | Self-Diagnostic Agent (§2.12/§3.16) | `self-diagnostic` |
| `task_service` | Task domain (§2.11): CRUD, views/pagination, SQL repo | `task-service` |
| `telegram_bot` | The Principal's chat surface; enqueues approved emails via the outbox | `telegram-bot` |
| `docker_proxy` | §4.5 tool-container proxy: allowlisted, approval-gated, audited docker ops | `docker-proxy` |
| `personalization` | Personalization domain (module-only in this tree; no compose entry) | — |
| `tool_recommender` | P6-T07 suggestion engine: signal mining (interests, searches, tasks) + evidence-first ranking behind the gateway's read-only `GET /api/v1/tool-recommendations` (module-only; no compose entry) | — |
| `shared` | `mike_common` — the shared library (§3 below); not a service | — |
| `testing_framework` | Contract/e2e toolkit + fake stack for tests; not a service | — |

## 3. Shared library (`services/shared/mike_common/`) — everything imports it

```
mike_common/
├── db/
│   ├── engine.py        create_hardened_engine: pool_pre_ping, pool_recycle
│   │                    1800, pool 5/0, psycopg connect_timeout=10, sqlite
│   │                    busy_timeout 30s + FK pragma, transient retry
│   ├── models/          43 SQLAlchemy tables across 21 model modules
│   │                    (agent, analytics, approval, audit, auth, calendar,
│   │                    codereview, comms, conversation, decision, diagnostics,
│   │                    docgen, knowledge, news_search, personalization,
│   │                    red_team, research, task, tools_builder, trace,
│   │                    weekly_review)
│   ├── db_repo.py       SqlAlchemyTaskRepository (ownership-scoped mutations)
│   ├── base.py          declarative base + mixins
│   └── __init__.py      re-exports (db, models, create_hardened_engine)
├── security/            jwt_manager (Telegram JWTs), service_tokens (HMAC
│                        minting/verification for internal calls), crypto,
│                        ratelimit, totp
├── approval/            approval objects + single-use approval tokens
├── config.py            env/config loading (secret files, not inline values)
├── audit.py             audit-log helpers (append-only audit_log table)
├── session.py           per-request session/user context
└── observability.py     structured logging helpers
```

## 4. Test tree (`tests/`) — mirrors the services

```
tests/
├── tests/db/                  engine-factory contract suite (Item 5 / P4-RH1)
├── tests/e2e/                 core-4 offline drill E2E + evidence (P5-T02)
├── tests/docker/              deployment-artifact + doc contract suites (540)
├── tests/integration/         cross-service API integration tests
├── tests/models/              model/migration parity + PG16 testcontainers suite
├── tests/task_service/        service-level + repo-level task suites
├── tests/builder_agent/       runner sandbox + job persistence suites
├── tests/knowledge_bank/      KB api/retrieval suites
├── tests/calendar_service/    P6-T08 schedule contracts: resolver (21) + auto-scheduler (4)
├── tests/api_gateway/ …       one band per service package (same name as services/),
│                               incl. P6-T08 schedule + reschedule suites (18 tests)
├── tests/tool_recommender/    P6-T07 recommender contracts (17 tests)
└── tests/testing_framework/   tests for the testing framework itself
```

Every `tests/<service>/` band imports its real service package — the mirror is
one-to-one with `services/`, so a new package gets a new band by convention.
Four cross-cutting bands sit outside the mirror: `tests/security` (JWT, TOTP,
passwords, path validator, prompt-injection + sandbox-escape batteries),
`tests/approval` (approval engine), `tests/runtime` (entrypoint, health
endpoint, worker wiring) and `tests/api_schemas` (request/response schemas).

## 5. Operational scripts (`scripts/`)

| Script | Purpose |
|---|---|
| `bootstrap.sh` | one-command fresh-Linux bring-up: system deps → uv → locked env → validation → optional stack (`make bootstrap`) |
| `smoke.sh` | full-stack smoke: registry → build → `up --wait` → `/startup` probes (targets of `make smoke`) |
| `offline_drill.sh` | P5-T02 live offline drill: egress cut → core-4 → reconnect |
| `backup.sh` / `restore.sh` | nightly backup + generation restore (exit codes 0–6) |
| `secrets_scan.py` | repo secret scanner (0-findings gate) |
| `migration_roundtrip.py` | 43-table up → downgrade → re-upgrade proof |
| `merge_docs.py` | generates the three `PROJECT_DOCS_*.md` aspect bundles from their sources (`make docs-merge`, `--check` drift lock) |
| `agent_roster_check.py` | cross-checks all twelve runtime agents against identifiers, tables, tests, gateway routes, n8n triggers and approval floors (see §8) |
| `oci_preflight.sh` | read-only Oracle Cloud host preflight (ORACLE_DEPLOY.md): host shape, tools, repo, env.runtime, secret files, rendered compose — run after secrets/db, before the first build |

## 6. Dependency edges (real import/runtime relationships)

```
                          ┌───────────────────────────┐
   Telegram ─────────────▶│  api_gateway (ingress)    │
   (chat, JWT users)      └────────────┬──────────────┘
                                          │ HMAC service-token calls
        ┌─────────────────────────────────┼──────────────────────────────┐
        ▼                    ▼            ▼            ▼                 ▼
  task_service        knowledge_bank  outbox_inbox  agent_planner   search_notification
  (tasks, due views)  (Chroma on      (email queue  (approvals,     (news/web search)
        │              knowledge-net)  → telegram)   tool gating)         │
        │                    │             ▲             ▼                │
        │                    │             │        docker_proxy ────────┘
        │                    │             │        (§4.5 tool containers,
        │                    │             │         approval-gated)
        ▼                    ▼             │
  ┌──────────────────────────────────────┐  │
  │ services/shared/mike_common (ALL)    │  │
  │  db/engine.py ◀── services/runtime.py│  │   builder_agent ─▶ docker_proxy
  │  (_build_engine → factory)           │◄─┘   client (sandboxed runners)
  │  security/* (JWT + HMAC verification)│
  │  approval/* (single-use tokens)      │
  └──────────────────┬───────────────────┘
                     ▼
        PostgreSQL 16 (43 tables, alembic head telegram_link_code_01)
        Chroma (knowledge-net, KB's own vector store)
```

Shared runtime infrastructure (imported by container roles, not a service):

- `services/runtime.py` — the container entrypoint shared by every python
  compose role: loads config, calls `_build_engine` (→ the hardened engine
  factory), then dispatches to the role's service loop.
- `services/health_endpoint.py` — the `/startup` + `/healthz` HTTP surface
  (P4-T05) that worker/keepalive roles serve so the compose healthchecks
  (P4-T02 contract) can probe every `mike/*` container; loopback-only by
  design (zero-trust networks never see it).

Key edges, verified against source:

- `services/runtime.py::_build_engine` → `mike_common.db.engine`
  (`create_hardened_engine`, adopted in the P4-RH1 sweep).
- `api_gateway` → `mike_common.security.jwt_manager` (user JWTs) and
  `mike_common.security.service_tokens` (HMAC-minted internal calls); it is
  the only ingress — no service is exposed past Caddy without it.
- `knowledge_bank` → Chroma over the `knowledge-net` network
  (`/internal/kb/search`, HMAC-verified — the P5-T02 positional-verify fix).
- `builder_agent` → `docker_proxy` client (`sandboxed_runners.py` — proxy-only
  runners; the orchestrator rejects local runners).
- `builder_agent` → Ollama (`generator.py` — offline codegen LLM over the
  sandbox-internal network; model pre-pulled into `ollama-models`, output
  path/size/hash-validated before staging).
- `telegram_bot` → `outbox_inbox` (approved email queue → delivery).
- `outbox_inbox` → PostgreSQL (transactional outbox table) and → the
  compose network for delivery.
- every service → `services/shared/mike_common` (models, config, audit,
  security) — the shared library has no outbound service dependencies.
- `api_gateway` → `/api/v1/schedule` router → `mike_common.db` tables
  (`calendar_event`, `calendar_account`, `scheduled_activity`, `task`) and the
  pure helpers in `calendar_service/schedule_manager.py` (P6-T08 — the router
  and the resolver share the same overlap/tier functions, no I/O in the
  resolver); `calendar_service` runtime worker → `auto_scheduler.run_cycle`
  (only when `MIKE_SCHEDULE_AUTORESOLVE=1`) persists placements back into
  `scheduled_activity`.

## 7. How to bring the system up

```
make bootstrap          # fresh Linux machine: deps → uv → env → validate → stack
sudo bash setup.sh      # host provisioning: secrets (0600), db boot,
                        # live alembic, admin user + TOTP
make smoke              # full-stack verification (GREEN_LIGHT item 7)
```

Runbook: BUILD_VERIFICATION.md; reversal: ROLLBACK.md; go/no-go:
GREEN_LIGHT_CHECKLIST.md.

## 8. Agent roster sync

Twelve runtime agents share this stack: four that shipped before Phase 7
(agent planner, builder, code review, self-diagnostic) and the eight Phase 7
agents (§8.1–§8.8 of ARCHITECTURE.md: inbox triage, meeting prep, KB curator,
reflection, research, decision support, red team, weekly review). All twelve
carry a `mike.*` identifier — the earlier four are `mike.agent_planner`,
`mike.builder`, `mike.code_review` and `mike.self_diagnostic`, exported as
`AGENT_IDENTIFIER` from each package and listed in the §8 roster table.

`python scripts/agent_roster_check.py` cross-checks them against the code:
identifier present in its package, tables modelled or migrated, a test package,
every documented gateway route mounted with the right method, the n8n trigger
calling the agent's own endpoint, and every `action_type` covered by a tier
floor. It also looks for clashes (two agents claiming one table or one route)
and for scheduler gaps (n8n calls that hit nothing, or hit a JWT-protected
route with no credential). It exits non-zero when anything is out of sync.

**Status at HEAD (2026-12-14):** all twelve agents are in sync — identifiers,
tables, tests, gateway routes, n8n triggers and floors all resolve. No clashes
exist: no two agents claim the same table or route, and no router declares the
same method + path twice. The check runs in CI (job `roster`) and must exit 0.

**Earlier agents' HTTP surfaces are mounted at this head.**
`POST /api/v1/agent/plan` (plus `GET /api/v1/agent/plans/{id}`),
`POST /api/v1/builder/request` with `GET /api/v1/builder/jobs[/{id}]`,
`POST /api/v1/code-review/run` and `POST /api/v1/diagnostic/run` (plus the
run reads) resolve for their n8n triggers, and the builder poll forwards the
created job id. Execution stays with each service — plan execution is Tier 2+,
deploys and patch applies are approval-gated — so these routes admit, record
and report rather than execute.

Queued builder jobs now have a consumer: the builder container runs `mike
worker --service builder_agent`, which claims the oldest `queued` row with one
atomic `FOR UPDATE SKIP LOCKED` statement, runs the orchestrator, and records
`completed`/`failed` (tests, lint, `build_log`, `diff_manifest`) through
`record_builder_outcome`. Crashed `running` rows are requeued at startup; a
job that raises is recorded as failed rather than left `running`.

Sandboxed test/lint runs get their §4.6 token from the worker: for each run it
inserts an approved Tier-1 `builder_sandbox_run` approval (network-disabled,
volume-less proxy container, 60s TTL, hashed at rest, single use) and hands
the raw token to the proxy, which consumes it. Deploy stays Tier 3. Staging
writes use the builder's writable mount of the shared volume
(`/workspace_stage`); the gateway's read-only view of the same volume is
`/workspace_in`, and the worker re-roots the job directory name between them.

Code review now has a reachable source in the deployed topology: the gateway
mounts the builder workspace read-only at `/workspace_in`, and a job's
`staging_dir` is reviewed as added files (`commit_hash` `staging-<digest>`)
when it is not a git checkout; reviews are idempotent per tool+commit so the
15-minute trigger cannot double-review. Diagnostics skip an unavailable
scanner instead of failing the run: with no scanner available the run
finalises `warn` (empty `scanners_run`), never `fail`.

The read-only digest endpoints are mounted too: `GET /api/v1/news` (window +
`min_score`, returns `items` plus the union of matched keywords),
`GET /api/v1/interests`, `GET /api/v1/calendar/events` (relative `from`/`to`
windows) and `POST /api/v1/conversations/{id}/summarize` (deterministic
offline digest; knowledge saving still needs `conversation_summary_save`).
All four are on the automation allowlist and user-scoped. With them the roster
check reports **12/12 agents in sync, no clashes, no scheduler gaps** (63
gateway routes, 33 n8n HTTP calls, 32 approval-tier floor rules).

1. **n8n automation credential — closed at this head.** The gateway accepts
   `X-Mike-Automation` on `dependencies.AUTOMATION_ALLOWLIST` (the nine
   gateway calls the baked workflows make) and authenticates it as the admin
   Principal. The value is the `mike_automation_token` Docker secret;
   `docker/services/n8n/entrypoint.sh` stages it into the n8n process env so
   expressions send `{{$env.MIKE_AUTOMATION_TOKEN}}` and the workflow JSONs
   never carry a literal credential. Human-only actions stay JWT-only.

The check, not this paragraph, is the source of truth: run it at HEAD for the
current list.
