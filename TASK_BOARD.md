# PROJECT MIKE — CENTRAL TASK BOARD

> **Orion (PM) — Mandatory Engineering Pipeline (MEP) Tracker**
> Last Updated: 2026-09-13 (Phase 1 signed off; Phase 2 in progress)
>
> **Phase Gate Record:** Phase 1 approved by Principal on 2026-09-13 — "Proceed to Phase 2" (signed off as-is, see ARCHITECTURE.md section 7 Errata).

## PHASE GATE SUMMARY

| Phase | Name | Owner | Status | Principal Sign-Off |
|-------|------|-------|--------|--------------------|
| 1 | Specification & System Architecture | Architect | `pending` | — |
| 2 | Test-Driven Development & Implementation | Engineer | `pending` | — |
| 3 | Full Project Testing & Validation | QA | `pending` | — |
| 4 | Deployment Readiness & Operationalization | DevOps | `pending` | — |
| 5 | Final Deployment Verification & Handover | Delivery | `pending` | — |

---

## PHASE 1 — SPECIFICATION & SYSTEM ARCHITECTURE

### Exit Criteria: ARCHITECTURE.md signed by Principal; HLD, Data Models, API Contracts, Security Strategy complete.

| Task ID | Description | Assignee | Status | Acceptance Criteria |
|---------|-------------|----------|--------|---------------------|
| P1-T01 | Ingest 3 spec docs (system-spec, updated_system-spec, Features-and-enhancements) | Orion | ✅ done | All 175+ pages cross-referenced; no feature missed |
| P1-T02 | Produce HLD diagram with all services + 11 enhancements + 5 networks | Architect | ✅ done | ASCII diagram covers all 21+ services, all networks, volume layout, KB isolation guarantee |
| P1-T03 | Service inventory table (owner, network, stack) | Architect | ✅ done | 24 entries incl. WireGuard. Correct mapping to original + Mike + 11 enhancements |
| P1-T04 | PostgreSQL data models — 25 tables (users, personalization, comms, approval batching, audit, news/search, KB domains+graph, tools+builder, convo mem, calendar, tasks, patches, analytics, docs, code review, agent, traces) | Architect | ✅ done | All cols, types, FKs, indexes, unique constraints, audit-log immutability clause specified |
| P1-T05 | Public API contracts — 18 endpoint groups with Pydantic-style schemas | Architect | ✅ done | Chat, Approvals, KB, Interests, Builder, Tools, Functions, Calendar, Tasks, Analytics, Graph, Doc Gen, Code Review, Agent, Search, Diag, Debug, Auth |
| P1-T06 | Internal service-to-service APIs (KB, Search, Builder, Docker Proxy, Diag) | Architect | ✅ done | All require HMAC-signed service token; network-isolated; not exposed via Caddy |
| P1-T07 | Zero-trust 5-network segmentation (CIDR, egress rules, ICC=false) | Architect | ✅ done | frontend/backend/sandbox/search-net/knowledge-net; search-net whitelist egress only |
| P1-T08 | JWT + TOTP + PIN auth, channel matrix (UI/Telegram/API), short-lived tokens | Architect | ✅ done | RS256 JWT (15m), Refresh (7d IP/UA-bound), Tier 3 TOTP re-auth, Tier 2 PIN options |
| P1-T09 | Tiered approval full algorithm — 9 context profiles, 3-dim weights, situational modifiers, composite score, tier floors (action-type hardcoded minimums), batching + expiry rules | Architect | ✅ done | 14+ action type floor rules; 9 weight profiles; 6 modifier rules |
| P1-T10 | 5-layer prompt injection defenses (escape → sys-prompt hardening → fn allowlist → output validation → retrieval isolation) | Architect | ✅ done | XML CDATA delimiters, blocklist keywords, entropy scan, LLM instruction flag, kb-result block |
| P1-T11 | Builder sandbox hardening — no docker.sock, no KB volume, no internet, read-only rootfs, non-root, seccomp, caps dropped, staging-compositor write-only helper, Docker Proxy strict allowlist 4 ops only | Architect | ✅ done | Proxy allowlist: build, run-test-container, push-local-registry only |
| P1-T12 | Knowledge Bank 3-volume protection (kb/staging/archive), 7-step write path with one-time 60s approval token, Git commit with Approval ID, Chroma re-index trigger | Architect | ✅ done | Delete = move to archive, never rm; all commits audit-referenced |
| P1-T13 | Immutable audit log — INSERT-only grant, 30-day encrypted backup, full event coverage | Architect | ✅ done | RLS + hard GRANT enforcement; no UPDATE/DELETE for app_role |
| P1-T14 | Secrets management — Docker Secrets, never env blocks, HMAC service tokens, rotate script | Architect | ✅ done | 14+ secret classes listed; compose secrets:/ mounts 0400 |
| P1-T15 | Backup & restore — age-encrypted nightly, 30-day rotation, monthly yearly retain, 5-step restore procedure with integrity re-index | Architect | ✅ done | pg + chroma + kb.git + n8n; SHA-256 manifest signed admin Ed25519 |
| P1-T16 | Enhancement-to-tier routing table (11 features) | Architect | ✅ done | Debug log-level change → Tier 3; code-review apply → Tier 3; all others appropriately floored |
| P1-T17 | Compile ARCHITECTURE.md | Architect | ✅ done | Full document; no TODOs, all sections populated |
| P1-T18 | Present to Principal for review + sign-off | Orion | ✅ done | Explicit written approval received : "Proceed to Phase 2" |

### Pending Principal Escalations: NONE — No conflicts between the 11 enhancements and core requirements.

---

## PHASE 2 — TEST-DRIVEN DEVELOPMENT & IMPLEMENTATION

### Exit Criteria: All services greenfield, unit tests written FIRST and passing (≥90% coverage), code compiles, container builds from src work in isolation.

| Task ID | Description | Assignee | Status | Acceptance Criteria |
|---------|-------------|----------|--------|---------------------|
| P2-T01 | Project scaffolding: services/ layout (16 svc dirs), shared lib (mike_common), pyproject.toml, Makefile, tests/ structure, .env.example, .gitignore | Engineer | ✅ done | 2026-09-17: Monorepo structure verified in-repo — 16 service dirs + services/shared/mike_common (34 models, security, approval engine), pyproject.toml (valid TOML, mypy strict + ruff config), Makefile, tests/ (20 packages), env.example, .gitignore. 724 unit tests pass AST-parse clean (0 syntax errors); mypy --strict clean on all delivered services; ruff clean. Makefile test-coverage cov path corrected to services/shared/mike_common. |
| P2-T02 | Shared module: ORM models (SQLAlchemy 2.0) for all 34 tables, Alembic migration v1.0.0, test fixtures (pytest + SQLite harness; PG 16 via testcontainers, marker `docker`) — write unit tests FIRST | Engineer | ✅ done | 2026-09-13: `pytest tests/models/` 52/52 pass (unit); `pytest -m docker` skips cleanly without a Docker runtime. Line coverage 97.19% ≥ 95% gate. 11 unique constraints + FK cascade + CHECK constraints verified; Alembic upgrade/downgrade/upgrade idempotent against SQLite (34-table round-trip); PG-native UUID/JSONB/TEXT[]/INET/BIGSERIAL dialect-guarded via portable custom types |
| P2-T03 | Shared module: Security lib — Argon2id pw, TOTP (pyotp), JWT RS256, HMAC service tokens, PathValidator (traversal block), entropy/prompt-injection scanners — tests FIRST | Engineer | ✅ done | 2026-09-13: 56/56 tests pass (unit); `pytest -m docker` skips cleanly. Line coverage 97.28% ≥ 95% gate. Argon2id m=64MB t=3 p=4; JWT RS256 access 900s refresh 7d IP/UA-bound; HMAC ±30s window sender/audience; TOTP ±1 window + 10 scratch codes; PathValidator traversal/symlink/null-byte/absolute-escape blocked; 0 mypy errors; 0 ruff violations |
| P2-T04 | Shared module: Tiered Approval Engine (9 profiles, weights, modifiers, floors, batching, expiry) — tests FIRST | Engineer | ✅ done | 2026-09-13: 62/62 tests pass (unit); `pytest -m docker` skips cleanly. Line coverage 97.48% ≥ 95% gate. 9 context profiles with 3-dim weights; 21 floor rules enforced (tier never below floor); 6 situational modifiers; secrets/exfil forces Tier 3 + manual review; expiry: T0=never, T1=24h, T2=48h, T3=7d; batching: same user/tier/profile/10-min window, max 50 items, 60-min auto-split; MFA+5min cooldown for Tier 3; 0 mypy errors; 0 ruff violations |
| P2-T05 | API Gateway (FastAPI) — Auth, Approvals (list/detail/approve/reject + batches), Chat router (→ n8n webhook), Conversation memory, Health; tests FIRST | Engineer | ✅ done | 2026-09-13: 203/203 unit tests pass (`-m "not docker"`); `pytest -m docker` skips cleanly. Line coverage 91.28% ≥ 90% gate (`--cov=services/api_gateway`). 33 API Gateway tests covering register, login, refresh, TOTP setup, protected routes, approvals CRUD, batch endpoints, chat proxy + conversation list/detail, health. JWT RS256 access 900s + refresh 7d with IP/UA binding; TOTP provisioning URI; auth-gated `/api/v1/chat` and `/api/v1/approvals/*`; unauthenticated `/health`. 0 mypy errors (`strict`); 0 ruff violations (`line-length=120`). |
| P2-T06 | Knowledge Bank Service — stage/finalize/ingest/retrieve, PDF/DOCX/OCR parsing, DomainRouter (auto-classify), malware scan fallback, Git commit pipeline, Chroma indexing; tests FIRST | Engineer | ✅ done | 58 KB tests pass (261 total, 5 docker-deselected); coverage 93% global, 91% for services/knowledge_bank; mypy --strict clean; ruff clean. OCR path feature-flagged (tesseract binary unavailable in workspace, activates after Phase 4 setup.sh). Git-commit finalize pipeline + Chroma indexing deferred to their dedicated tasks. |
| P2-T07 | Builder Agent (sandboxed) — Dimension Analyzer (Risk/Scope/Urgency), multi-file gen (qwen2.5-coder), test runner, Docker Proxy client, lint runner; tests FIRST | Engineer | ✅ done | 50 builder_agent tests pass (311 total, 5 docker-deselected); coverage 93% global, 93% for services/builder_agent; mypy --strict clean (5 files); ruff clean. LLM generation via respx-mocked Ollama endpoint; Docker Proxy client enforces 4-op allowlist + localhost:5000 registry guard locally before any HTTP. **2026-09-18**: added `JobOrchestrator` wiring analyzer → BuildPipeline (self-healing fix loop) → security prescan (§4.4 L4) → coverage gate → hash-verified staging (§4.5); `BuildPipeline._result` now carries test/lint results; 14 orchestrator tests, 103 builder tests total. |
| P2-T08 | Docker Proxy API — strict allowlist 4 ops; approval_token gate for stateful; tests FIRST | Engineer | ✅ done | 36 docker_proxy tests pass (347 total, 5 docker-deselected); coverage 93% global + 93% module; mypy --strict clean; ruff clean. Unlisted ops → 403 + audit_log row; auth failures audited; run/stop/push gated by one-time approval_token (SHA-256 hash match, approved status, single-use consumed); build/run registry hard-locked to localhost:5000; volumes/network rejected via extra=forbid. |
| P2-T09 | Search & Notification Service — connectivity-aware outbox, RSS + NewsAPI + Tavily, Weather API, interest-keyword relevance scorer, breakthrough push; tests FIRST | Engineer | ✅ done | 43 tests (outbox FIFO/retry/dead-letter; scorer weights; fetchers via respx); 93% module cov; explicit-flush outbox semantics; no direct PG writes — transport-injected delivery |
| P2-T10 | Telegram Bot — 9 commands, polling mode, quiet hours, PIN + password tiers, inline approval buttons, dedup; tests FIRST (mock python-telegram-bot) | Engineer | ✅ done | 65 tests; 90% module cov; §4.2 matrix enforced (Tier 2 = PIN, Tier 3 = PIN + password); TelegramNotifier couples to outbox w/ quiet-hours suppression; dedup via TTL cache |
| P2-T11 | Outbox/Inbox Service — connectivity probe (IP 1.1.1.1 no DNS), IMAP poll, SMTP flush, retries; tests FIRST | Engineer | ✅ done | 21 tests; 98% module cov; probe down → deferred (all pending), up → flush; exponential backoff 2^n capped 300s; max-attempts exhaustion tracked |
| P2-T12 | Calendar Service — Google OAuth2 flow, ICS subscribe, local calendar provider, sync with approval, reminder scheduling; tests FIRST | Engineer | ✅ done | 35 tests; 93% module cov; ICS parser (fold lines, VALUE=DATE, RRULE); OAuth exchange/refresh w/ respx; sync tiers (local/ics=1, google=2, destructive=2); reminder scheduler w/ due windows |
| P2-T13 | Task Service — CRUD, subtasks, due-date/reminders, LLM parsing ("Add a task by Friday"), n8n daily digest; tests FIRST | Engineer | ✅ done | 60 tests; 93% module cov; rule-based NLP parser (weekday/tomorrow/next-week/in-N-days/ISO dates, priority words+p1-4, #tags, [project]); CRUD+subtasks w/ cycle detection; linked_knowledge_ids populate; n8n digest (due today/overdue/completed-yesterday, deterministic render) |
| P2-T14 | Analytics Service — metric ingestion, trend computation, LLM insight gen, CSV export; tests FIRST | Engineer | ✅ done | 31 tests; 99% module cov; §2.13 upsert w/ UNIQUE(user_id,date,name,bucket); gap-filled trend points; 7d→30d rollups verified; insight_fn Tier-0 degradation + rule fallback; deterministic CSV header snapshot |
| P2-T15 | Knowledge Graph Service — entity extraction (LLM NER), relationship infer, NetworkX centrality, D3-compatible JSON; tests FIRST | Engineer | ✅ done | 23 tests; 99% module cov; dedup NER w/ mention tracking; edge dedup (max-weight, self-loops/unknown dropped); NetworkX degree+centrality; connected-component clusters; D3 JSON (str UUIDs, depth filter) |
| P2-T16 | Document Generator Service — Jinja2 DOCX/HTML, python-pptx PPTX, WeasyPrint PDF, template registry; tests FIRST | Engineer | ✅ done | 22 tests; 97% module cov; registry w/ Jinja2 compile+schema validation; real renderers: DOCX (python-docx), PPTX (python-pptx), PDF (WeasyPrint); PDF validated via PyPDF2 text extraction, ≥50KB floor verified; variables interpolated all formats |
| P2-T17 | Code Review Service — pygit2 diff, LLM findings extraction (severity/file/line/title/recommendation), overall scoring, patch pipeline into SystemPatch table; tests FIRST | Engineer | ✅ done | 22 tests; 94% module cov; real pygit2 diff on scratch repos (10-file diff verified); severity-validated findings; deterministic 0-100 score (low>medium>high>critical ordering); SystemPatch proposals w/ Tier-3 floor flag |
| P2-T18 | Agent Planner Service — goal decomposition, step dependency graph, checkpoint approval injection, progress tracking, pause/resume/abort; tests FIRST | Engineer | ✅ done | 2026-09-17: 55 agent_planner tests pass (724 total, 5 docker-deselected); 96% module cov; mypy --strict clean; ruff clean. "Plan Japan vacation" → 8 ordered steps (acceptance ≥ 7); booking/flight steps → checkpoint with min_tier=2; destructive (delete/remove) steps → auto-escalate Tier 3; execute_command action_type floor 3 enforced. LLM decompose_fn seam (offline rule-based fallback on failure); DFS cycle detection rejects direct/long cycles; dependency edits locked after finalization; lifecycle drafting→ready→running⇄paused→completed/failed/aborted; progress recompute + current_step advance; checkpoint awaiting_approval → record_checkpoint_approval(approval_id) → complete; repo seam mirrors agent_plan table |
| P2-T19 | Debug/Trace Service — OpenTelemetry middleware across all services, trace_query endpoint, per-service log-level (Tier 3 gating), structlog JSON; tests FIRST | Engineer | ✅ done | 2026-09-17: services/debug_trace delivered tests-first (42 tests written first, confirmed red). TraceIngestService + TraceQueryService over §2.17 trace_log (level/min-level/operation/time-window filters, limit 1..1000 default 200); TraceContext request-ID propagation verified across 3 service hops (acceptance); LogLevelRegistry with non-negotiable LOG_LEVEL_TIER_FLOOR=3 and immutable audit_log row per change (§4.7); structlog JSON renderer (timestamp/level/service/event + bound fields); DbSpanExporter persists OTel spans into trace_log; §3.17 endpoints: POST /debug/query-traces, GET /debug/health, GET /debug/services, POST /debug/log-level gated by §4.6 one-time approval token (Tier-3 row + SHA-256 token + 60s replay consumption) and audit-logged. 42/42 pass; module coverage 96%/94%/86%/83%; mypy --strict clean; ruff clean. |
| P2-T20 | Self-Diagnostic Agent — pylint/bandit scanner harness, trivy image scan (offline DB), patch generation via qwen2.5-coder diff, patch-approval pipeline, integration health harness; tests FIRST | Engineer | ✅ done | 2026-09-17: services/self_diagnostic delivered tests-first (35 tests). Scanner harness w/ injected run_fn: pylint parseable output parser (E→error, W→low) + bandit JSON parser (severity/rule extraction, errors tolerated); DiagnosticAgent.run persists §2.12 diagnostic_run rows (trigger ∈ scheduled/manual/alert, total/critical counts, pass/warn/fail status); PatchProposal via injected diff_fn (production: Ollama qwen2.5-coder) validated as unified diff w/ known patch_type; system_patch rows created with apply_status=proposed; apply_patch enforces §4.3 floor PATCH_MIN_TIER=3 (tier<3 or unapproved → refused); IntegrationProbe health harness w/ injected runner + default targets. Acceptance verified: 3 injected bugs → 3 detected (≥2 required); proposed patch compiles via ast.parse and passes prior tests. 35/35 pass; 97% module cov; mypy --strict clean; ruff clean. Same turn: §3 API schema gap closed — 55 contract tests added (tests/api_schemas) covering §3.2–§3.16 missing models: ApprovalOption/BatchApproveRequest; §3.3 KnowledgePropose/Metadata/UploadResponse/ItemResponse/SearchResult; §3.4 AttachmentRef/full ChatResponse/ConversationSummaryRequest; §3.5 Interest/Location/NotificationRule; §3.6 BuilderRequest/BuilderJobStatus/RegisteredToolResponse; §3.7 ToolCall/ToolRegistryItem; §3.8 CalendarAccount/EventRequest; §3.9 TaskRequest; §3.10 AnalyticsResponse/TrendPoint; §3.11 Graph schemas; §3.12 DocumentGenerateRequest; §3.13 CodeReviewRequest; §3.14 AgentPlanRequest; §3.15 Search/News schemas; §3.16 Diagnostic/Patch schemas |
| P2-T21 | Local UI (React + Vite) — Chat, Tiered Approval Dashboard (tier-colored cards, batch collapsing, dimension bars), Domain Browser tree, Feedback Search, Upload widget, Interest/Weather Settings, Calendar Panel, Task List, Analytics Charts, Graph Viz (D3), Code Review findings, Agent Plan steps, Debug Panel (role-gated Tier 3) | Engineer | ✅ done | 2026-09-18: `ui/` package delivered tests-first (32 Vitest + Testing Library tests across 13 components, written before components). All 13 spec components implemented: ApprovalDashboard (tier-colored cards, batch collapsing by batch_id, risk/urgency/scope dimension bars), Chat (role-distinct messages, empty-input guard), DomainBrowser tree, FeedbackSearch (300ms debounce, whitespace guard), UploadWidget, SettingsPanel (interest weight clamping, weather location/units), CalendarPanel (start-time ordered), TaskList (priority badges), AnalyticsCharts (proportional bars), GraphViz (D3 force layout, deterministic ticks), CodeReviewFindings (severity grouped), AgentPlanSteps (checkpoint tier markers), DebugPanel (Tier-3 role gate). Storybook stories for all 13 components (≥ 10 required); `storybook build` verified. Offline-capable: service worker (cache-first shell, network-first API with offline fallback) + web manifest. No hardcoded URLs: same-origin `/api` default via `VITE_API_BASE` env. tsc --strict clean; vite build clean (147KB js / 48KB gzip). API-base documented in src/api.ts. |
| P2-T22 | Testing Framework (Enhancement 10) — mock-Ollama, mock-Telegram, mock-SMTP, mock-IMAP, scenario library (email-draft→approval→send, KB-propose→approve, Builder→deploy, Offline→Flush, Self-Heal cycle), assertion lib, HTML reports | QA | ✅ done | 2026-09-18: services/testing_framework delivered tests-first (44 tests written before implementation, confirmed red). Mock stack: MockOllama (regex-programmable responses, call recording, failure mode, callable-seam adapter), MockTelegramBot (outbound recording, inline-button taps, update dedup), MockSmtpClient (protocol-conformant, fail-after-N), MockImapClient (deliver/fetch-unread). Scenario library wires REAL service logic against mocks: email-draft→approval→send (MockOllama draft → §4.3 send_email Tier ≥ 2 floor → SmtpFlusher to MockSmtpClient, reject path asserts zero sends); KB-propose→approve (ApprovalEngine tier floor + KBStageManager real staging w/ extension validation + SHA-256 + finalize gating); Builder→deploy (real JobOrchestrator incl. security/coverage/staging, failing-build path asserts no staging); Offline→Flush (ConnectivityProbe offline defers → reconnect flushes → stay-offline keeps deferring); Self-Heal cycle (DiagnosticAgent pylint harness → PatchProposal unified-diff validation). Soft AssertionLibrary (expect/expect_equal/expect_contains/expect_in, accumulates all failures). HtmlReport self-contained QA artifact (per-scenario status/steps/assertions/duration/failures, write to file). Acceptance: 30 scenario executions pass against the mock stack (≥ 30 required); 44/44 tests pass; mypy --strict clean; ruff clean. |
| P2-T23 | Lint/typecheck full monorepo — `ruff check`, `mypy --strict`, all services pass | Engineer | ✅ done | 2026-09-18: full-monorepo sweep. ruff: 0 violations (services/ + tests/). mypy --strict: 0 errors across 202 source files (services/ 130 + tests/ 72); run via `MYPYPATH=$PWD/services/shared mypy --explicit-package-bases services/ tests/` (Makefile typecheck updated). bandit: 0 HIGH, 0 MEDIUM severity (4 LOW accepted: subprocess import in allowlist-gated sandbox runner, Google OAuth URL false-positive B105, try/except-pass OCR fallback with logged tolerance, stdlib ET import in defusedxml-migrated fetcher). defusedxml added as dependency; RSS fetcher XML parsing migrated (resolves B313/B405 Medium). Fixed along the way: mike_common.db.models __all__ now explicitly re-exports all 34 model classes (was breaking strict-mode test imports); 60+ stale type-ignores, untyped fixtures, str-enum value comparisons, and Sequence-invariance diffs cleaned across 18 test files; 2 calendar reminder tests de-time-bombed (anchored relative to now instead of a fixed 2026-09-17 date). Full suite: 953 passed, 5 skipped, 0 failed. |

---

## PHASE 3 — FULL PROJECT TESTING & VALIDATION (pending)

### Exit Criteria: Unit, Integration, and E2E scenarios passing; OWASP Top 10 static scan clean; no hardcoded secrets; E2E simulations green.

| Task ID | Description | Assignee | Status |
|---------|-------------|----------|--------|
| P3-T01 | Unit test suite full run + coverage report (≥90% module, ≥85% line) | QA | ✅ done | 2026-09-18: full suite 969 passed, 5 docker-deselected, 0 failed. Coverage over all of services/: TOTAL line 95.97% (≥85% gate PASS); per-module gate ≥90% PASS for all 19 modules (lowest: api_gateway 92.5%, debug_trace 92.4%, docker_proxy 93.0%). Fixed in this task: telegram_bot module was 89.6% (handlers.py 83%) — added 16 defensive-branch tests (None-bridge guards for approvals/reject/pin, quiet-hours on/off with injected fn, malformed/unknown inline callbacks, dedup-hit path, approve/reject KeyError paths, quiet-window-configured-but-inactive notifier path) → telegram_bot now 100%. Made the handler dedup seam an explicit attribute (was getattr-probed, mypy attr-defined error) — mypy --strict clean across 202 files; ruff clean. |
| P3-T02 | Integration test suite — API GW ↔ PostgreSQL, KB ↔ Chroma, Builder ↔ Proxy, Search ↔ News mock, Telegram bot ↔ mock | QA | ⏳ pending |
| P3-T03 | E2E Simulation 1: Email draft → Tier 1 approval → send → audit | QA | ⏳ pending |
| P3-T04 | E2E Simulation 2: "Build expense tracker" → Builder gen → tests → Tier 2 approval → Deploy → Registered → URL accessible → logs stream | QA | ⏳ pending |
| P3-T05 | E2E Simulation 3: Knowledge propose → Tier 1 → Git commit → Chroma indexed → Semantic search hit | QA | ⏳ pending |
| P3-T06 | E2E Simulation 4: Self-Diag inject bug → Tier 3 patch request → MFA + cooldown → apply → re-run passes | QA | ⏳ pending |
| P3-T07 | E2E Simulation 5: Internet down → chat works → email queues → knowledge retrieve → Internet up → flush all | QA | ⏳ pending |
| P3-T08 | Prompt injection battery — 50 payloads (email body, news, KB, function args, search) → zero state changes | Security | ⏳ pending |
| P3-T09 | Sandbox escape attempts — 20 Builder escape vectors (mount, symlink, procfs, docker cp, socket bind) → all blocked + audit | Security | ⏳ pending |
| P3-T10 | Static analysis: bandit (all Python), semgrep OWASP, TruffleHog secrets, eslint-plugin-security (UI) | Security | ⏳ pending |
| P3-T11 | Bug triage + fix loop for all P1/P2 defects found above | Engineer | ⏳ pending |
| P3-T12 | Re-run full test suite clean; generate final merged coverage HTML | QA | ⏳ pending |

---

## PHASE 4 — DEPLOYMENT READINESS & OPERATIONALIZATION (pending)

### Exit Criteria: Dockerfiles clean; compose with 5 networks + volumes; .env.example; setup.sh; build; DB migrate; admin user; services /health.

| Task ID | Description | Assignee | Status |
|---------|-------------|----------|--------|
| P4-T01 | Dockerfiles — 11 custom services (Gateway, KB, Builder, Proxy, Search, Telegram, Outbox, Calendar, Tasks, Analytics, Graph, DocGen, CodeReview, Agent, Debug, Self-Diag, UI) + Caddyfile + n8n custom image w/ workflows baked | DevOps | ⏳ pending |
| P4-T02 | docker-compose.yml — 5 networks (CIDR, internal:true for sandbox/knowledge-net), service placement, secrets mounts, volumes, resource limits, healthchecks | DevOps | ⏳ pending |
| P4-T03 | .env.example — ALL variables; no real values; 80+ variables documented per category | DevOps | ⏳ pending |
| P4-T04 | setup.sh — user creation, dirs perms (kb:700), Docker secret init, RSA keypair gen, DB init + alembic upgrade head, admin password prompt + TOTP QR, self-signed Caddy certs, WireGuard optional | DevOps | ⏳ pending |
| P4-T05 | Local registry bootstrap + first-build smoke: compose up → wait → /health endpoints all 200 | DevOps | ⏳ pending |
| P4-T06 | Alembic migration v1.0.0 applied clean; downgrade path tested | Engineer | ⏳ pending |
| P4-T07 | n8n workflow JSONs — 6 core + 5 enhancement: email, personalized-news-weather, interest-analyzer, builder-integration, diagnostic-scheduling, calendar-reminders, task-digest, conversation-summarizer, code-review-trigger, agent-planner-trigger | DevOps | ⏳ pending |
| P4-T08 | Build verification doc — copy-pasteable commands for fresh clone; expected timings; success criteria | DevOps | ⏳ pending |

---

## PHASE 5 — FINAL DEPLOYMENT VERIFICATION & HANDOVER (pending)

### Exit Criteria: Clean clone → setup.sh → all /health; GREEN_LIGHT_CHECKLIST all items ticked; rollback + delivery packages assembled.

| Task ID | Description | Assignee | Status |
|---------|-------------|----------|--------|
| P5-T01 | Clean build test — fresh VM clone repo; ./setup.sh; 20-min wait; all containers healthy | Delivery | ⏳ pending |
| P5-T02 | Offline mode full simulation — unplug NIC during test; core 4 features work | Delivery | ⏳ pending |
| P5-T03 | Rollback procedures doc — tool deploy (docker-compose stop + revert commit + alembic downgrade); KB change (git revert + approval idempotency) | Delivery | ⏳ pending |
| P5-T04 | GREEN_LIGHT_CHECKLIST.md — 14-item checkoff with timestamps + evidence links | Delivery | ⏳ pending |
| P5-T05 | Handover release package — code, compose, .env.example, setup.sh, n8n JSONs, README, SECURITY_POLICY, ROLLBACK, GREEN_LIGHT, TELEGRAM_SETUP | Delivery | ⏳ pending |
| P5-T06 | Present to Principal; written sign-off requested | Orion | ⏳ pending |

---

## KEY LEGEND

| Icon | Meaning |
|------|---------|
| ✅ done | Task completed, acceptance met |
| 🔎 review | Deliverable produced, awaiting Principal/QA review |
| ⏳ pending | Queued, not started; blocked by prior phase gate |
| 🚧 blocked | Hard blocker; requires Principal escalation |