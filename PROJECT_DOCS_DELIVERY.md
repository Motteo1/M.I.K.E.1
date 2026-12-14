# M.I.K.E. — Delivery & Verification Bundle

> **Generated file — do not edit by hand.** Rebuild with `make docs-merge`;
> `make docs-merge-check` fails when it drifts from its sources.
>
> Getting the release out and proving it: the Phase 5 handover package, the
> sign-off request with the recorded GO, the go/no-go checklist, and the
> fresh-clone build and verification runbook.
>
> Other bundles: [Phase 7](PROJECT_DOCS_PHASE7.md) · [Operations](PROJECT_DOCS_OPERATIONS.md)
>
> Deliberately not merged anywhere: `ARCHITECTURE.md` (the specification)
> and `TASK_BOARD.md` (the pipeline record) — the two source-of-truth
> documents — plus `SYSTEM_MAP.md`. `README.md` is the entry point that
> links here.

---

## Contents

| # | Section | Source |
|---|---------|--------|
| 1 | Phase 5 handover release package (P5-T01 to P5-T05) | [`HANDOVER.md`](HANDOVER.md) |
| 2 | Phase 5 sign-off request and recorded Principal GO (P5-T06) | [`SIGNOFF_REQUEST.md`](SIGNOFF_REQUEST.md) |
| 3 | Release go/no-go checklist (P5-T04) | [`GREEN_LIGHT_CHECKLIST.md`](GREEN_LIGHT_CHECKLIST.md) |
| 4 | Fresh-clone build and verification runbook (P4-T08) | [`BUILD_VERIFICATION.md`](BUILD_VERIFICATION.md) |

---

## 1. Phase 5 handover release package (P5-T01 to P5-T05)

*Source: [`HANDOVER.md`](HANDOVER.md)*

### M.I.K.E. — Handover Release Package (P5-T05)

Release package assembled at commit **`dfe1e67`** (P5-T03+P5-T04 work; the
Phase 5 branch line merged through PR #48/#50 onto master `77b59c9`).

This document summarizes Phase 5 for the Principal (P5-T06 sign-off), over
the completed spec→implementation→validation→deployment-readiness phases
recorded in [TASK_BOARD.md](TASK_BOARD.md).

#### 1. What Phase 5 delivered (P5-T01 → P5-T04)

##### P5-T01 — Clean-build verification (sandbox portion)

Fresh `git clone --no-hardlinks` of HEAD re-verified end-to-end:
`uv sync --frozen --extra dev --extra docker` clean, ruff clean,
mypy --strict clean, bandit 0 HIGH / 0 MEDIUM, migration round-trip
ROUND-TRIP CLEAN, full suite **1,694 passed / 5 docker-deselected / 0 failed**
(pytest `--collect-only` diff vs the dev tree: identical IDs — corrected the
previously recorded 1,693). **Found & fixed:** the P4-RH1 Item-1 test file
shipped without its `# secrets-scan: ok` annotation — caught by the fresh
clone and fixed (scan now 0 findings). Daemon-only remainder (live smoke,
setup.sh, PG16 tests) re-recorded as blocked.

##### P5-T02 — Offline-mode full simulation

**Core-4 offline-session E2E** (`tests/e2e/test_p5t02_offline_drill.py` +
`_p5t02_evidence.py`): one unplugged session over the real API Gateway,
outbox pipeline, KB API, embedded Chroma, and the production SQL task repo —
chat (offline_mode persisted), email queue (defer ≠ fail, 0 attempts,
`email.defer` audited), KB retrieve (real HMAC headers), tasks
(create + list_due); reconnect delivery with `email.send=success` audited.
**Daemon-host drill** `scripts/offline_drill.sh` + `make offline-drill`:
EGRESS_CUT → CORE4 → RECONNECT (cleanup hooks always restore egress) →
VERDICT with honest exit codes 0/1/2. **Found & fixed a production defect:**
`services/knowledge_bank/api.py` called `minter.verify` with kwargs
incompatible with `ServiceTokenMinter.verify(token, expected_sender,
expected_audience)` — a TypeError swallowed into 401, so **every real
request to the live KB API would have failed auth**. Fixed positionally
(matching the docker_proxy convention); the E2E exercises the real minter.

##### P5-T03 — Rollback procedures (`ROLLBACK.md`)

Contract-locked by `tests/docker/test_rollback_doc.py` (14 tests): tool-deploy
rollback via the approval-gated audited proxy op `stop-container` (direct
docker/compose stop documented as out-of-band), `git revert` (never
force-push), soft registry status flip, honest alembic reality **as of P5-T03** (then the head `68fae8433f0f` *was*
the base schema; Phase 7 moved the head to `weekly_review_01` — see
PHASE7_COMPLETION_REPORT.md), localhost:5000-only
registry purge; KB rollback via `git log --grep="Approval:"`, git revert +
Chroma re-index, archive→live move for deletes with a **fresh approval**
(single-use tokens, replay refused); backup-first Rule 0 and the exact
`restore.sh` exit-code table (4 = verification failure/nothing mutated,
5 = needs Tier 3).

##### P5-T04 — Green-light checklist (`GREEN_LIGHT_CHECKLIST.md`)

Contract-locked by `tests/docker/test_green_light_checklist.py` (14 tests):
the 14-item go/no-go with Item/Pass criteria/Evidence/Timestamp/Status
columns; 7 items ✅ in-sandbox (dated), 7 ⏳ daemon-gated, item 14 (Principal
sign-off) un-markable by test contract. Go rule: items 1–6+12+13 green AND
7–11 green on the daemon host ⇒ sign-off may be requested.

#### 2. Package inventory

Everything the Principal receives is in this repository (pinned at the
commit above) — no side-channel artifacts:

| Component | Location |
|---|---|
| Source (17 runtime services + 6 non-runtime packages incl. 3 module-only agents + UI) | `services/`, `services/shared/mike_common/`, `ui/` |
| Hardened DB engine factory (P4-RH1 Item 5) | `services/shared/mike_common/db/engine.py` + `tests/db/test_engine_factory.py` |
| Deployment: 19-image compose stack | `docker-compose.yml`, `docker/`, `Makefile` (build-images/smoke) |
| Environment template (84 vars, zero real values) | `env.example` |
| One-time host provisioning (secrets, DB, admin+TOTP) | `setup.sh` |
| n8n automation (18 workflows: 12 P4-T07/T09 incl. §4.9 backup coordinator + 6 Phase 7 triggers (`inbox-triage-trigger.json`, `meeting-prep-trigger.json`, `kb-curation-trigger.json`, `reflection-trigger.json`, `red-team-trigger.json`, `weekly-review-trigger.json`)) | `docker/n8n/workflows/` |
| Operations scripts | `scripts/` (smoke.sh, offline_drill.sh, backup.sh, restore.sh, migration_roundtrip.py, secrets_scan.py) |
| Offline verification suite (P5-T02) | `tests/e2e/test_p5t02_offline_drill.py`, `_p5t02_evidence.py` |
| Documentation | README, ARCHITECTURE.md, TASK_BOARD.md, BUILD_VERIFICATION.md, ROLLBACK.md, GREEN_LIGHT_CHECKLIST.md, PHASE7_COMPLETION_REPORT.md, this file |

#### 3. Scope items not shipped (honest gaps)

Two files named in the original P5-T05 board scope do not exist and are not
claimed above:

- **SECURITY_POLICY** — the security content lives in ARCHITECTURE.md §4
  (approval engine, 5-layer injection defense, sandboxing, secrets, backup)
  and is enforced/tested there. A standalone policy document was never
  produced. *Recommend:* derive it from §4 during handover review, or
  accept §4 as the policy of record.
- **TELEGRAM_SETUP** — Telegram bot configuration is documented in
  `env.example` (Messaging section) + setup.sh secret provisioning; no
  standalone setup guide exists. *Recommend:* capture the operator flow
  (BotFather token → secret → first login) as an appendix during sign-off.

#### 4. Known issues found & fixed during Phase 5

1. Secrets-scan annotation regression (P5-T01) — fixed; scan 0 findings.
2. Live KB API auth defect (P5-T02) — kwargs-vs-positional `minter.verify`;
   fixed; regression-locked by the offline drill E2E.
3. Suite-count bookkeeping (P5-T01) — 1,693 → 1,694 corrected via
   `--collect-only` diff; current total 1,702 passed / 5 deselected / 0 failed.
4. Key-escrow requirement (carried from P4-T09/P5-T01) — backup generations
   decrypt only with the creating keypair; documented in BUILD_VERIFICATION
   step 8 and on the checklist (item 11).

Open (not defects): the daemon-gated verification items below.

#### 5. Verification status (defer to GREEN_LIGHT_CHECKLIST)

- **Green in-sandbox:** full suite 1,702 passed / 5 docker-deselected /
  0 failed; ruff; mypy --strict (259 files); bandit 0 HIGH/0 MEDIUM;
  secrets scan 0; migration round-trip; deployment-artifact contract suites
  (tests/docker 423 passing incl. the new P5-T03/P5-T04 contracts).
- **Pending on a Docker host** (`make smoke`, `make offline-drill`,
  `setup.sh` steps 4–6, `pytest -m docker` ×5 PG16, `make backup` /
  `make restore` rehearsal): none of these are claimed passed here — the
  live smoke in particular has never executed in this environment.
  Fill items 7–11 of GREEN_LIGHT_CHECKLIST.md on the daemon host, then item
  14 (P5-T06) becomes requestable.

#### 6. Handover steps for the Principal

1. Review this package + TASK_BOARD.md acceptance records (source of truth).
2. Run BUILD_VERIFICATION.md steps 1–8 on a daemon host; fill GREEN_LIGHT
   items 7–11 with observed timestamps.
3. Decide the two §3 recommendations (accept §4 as policy / appendix the
   Telegram flow) or request them as follow-up tasks.
4. Execute P5-T06: written go/no-go against GREEN_LIGHT_CHECKLIST item 14.

*Contract-locked by `tests/docker/test_handover_doc.py`.*

---

## 2. Phase 5 sign-off request and recorded Principal GO (P5-T06)

*Source: [`SIGNOFF_REQUEST.md`](SIGNOFF_REQUEST.md)*

### M.I.K.E. — Phase 5 Sign-Off Request (P5-T06)

**To:** The Principal
**Re:** Final Deployment Verification & Handover — written go/no-go requested
**Reviewed commit:** `ca515ca` (master; Phase 5 work landed through PRs #48,
#50, #51; the package was assembled at `f37883d`)
**Date of request:** 2026-09-27

Phase 5 is executed. All five delivery tasks (P5-T01…P5-T05) are complete and
recorded in [TASK_BOARD.md](TASK_BOARD.md) with acceptance evidence; the
handover release package is [HANDOVER.md](HANDOVER.md); the go/no-go gate is
[GREEN_LIGHT_CHECKLIST.md](GREEN_LIGHT_CHECKLIST.md). This document presents
the record and requests your written decision (block at the end — it ships
blank on purpose).

#### 1. What is being presented

| Task | Deliverable | Result |
|------|-------------|--------|
| P5-T01 | Fresh-clone clean-build verification | Sandbox portion green: 1,694 passed / 5 docker-deselected / 0 failed, all static gates, migration round-trip CLEAN; caught & fixed a secrets-scan annotation regression; daemon remainder re-recorded |
| P5-T02 | Offline-mode full simulation | Core-4 offline-session E2E green in-sandbox + `make offline-drill` daemon tooling; **found & fixed a live KB API auth defect** (kwargs-vs-positional `minter.verify` — every real request would have 401'd) |
| P5-T03 | Rollback procedures | `ROLLBACK.md` + 14 contract tests: approval-gated tool stop, git revert, single-revision alembic reality, KB archive-not-rm reversal (new approval per revert), exact restore.sh exit codes |
| P5-T04 | Green-light checklist | `GREEN_LIGHT_CHECKLIST.md` + 14 contract tests: 14-item go/no-go, 7 ✅ in-sandbox / 7 ⏳ daemon-gated, sign-off row un-markable by contract |
| P5-T05 | Handover release package | `HANDOVER.md` + 14 contract tests: inventory existence-asserted, honest unshipped-scope gaps (SECURITY_POLICY, TELEGRAM_SETUP), known-issues record |

#### 2. Verification status

**Green in-sandbox (no daemon):** full suite **1,702 passed / 5
docker-deselected / 0 failed**; ruff clean; mypy --strict clean (260 files);
bandit 0 HIGH / 0 MEDIUM; secrets scan 0 findings; migration round-trip
CLEAN; `tests/docker` contract band 465 passing (incl. the P5-T03/P5-T04/
P5-T05/P5-T06 doc contracts).

**Outstanding before item 14 can be ticked — daemon host required:**
GREEN_LIGHT_CHECKLIST items 7–11 (`make smoke`, `make offline-drill`,
`setup.sh` steps 4–6, `pytest -m docker` ×5 PG16 testcontainers, live
`make backup` / `make restore` rehearsal). None of these have ever executed
in this environment; the checklist's honesty contract forbids claiming them.

Per the checklist go rule: sandbox items 1–6+12+13 are green; when items
7–11 pass on a Docker host, item 14 becomes requestable and this document's
decision block applies.

#### 3. Decisions requested from the Principal

1. **Go/no-go** on Phase 5 completion (block below).
2. **Unshipped scope items** (HANDOVER.md §3): accept ARCHITECTURE.md §4 as
   the policy of record in lieu of a standalone SECURITY_POLICY, and accept
   env.example + setup.sh documentation in lieu of TELEGRAM_SETUP — or
   request them as follow-up tasks.
3. **Confirmation** that the daemon-host items 7–11 will be run (by the
   operator or a follow-up engagement) before production use.

---

#### 4. Principal decision

**Decision (recorded 2026-09-27):**

- [x] **GO** — Phase 5 accepted; project sign-off granted.
- [ ] **NO-GO** — conditions: ______________________________________

> **Recorded decision (Principal, 2026-09-27):** "I give the official go on
> the Signoff request." Recorded verbatim by the Delivery agent; the
> signature table below remains for the formal record.

**Signatures:**

| Role | Name | Signature | Date |
|------|------|-----------|------|
| Principal | ____________________ | ____________________ | 2026-09-27 (written GO, recorded verbatim above) |
| Delivery (P5 owner) | ____________________ | ____________________ | ________ |

**Post-GO note (recorded by Delivery):** the GO accepts the Phase 5 record
as presented — it does **not** fabricate the live rehearsals. The
daemon-gated GREEN_LIGHT_CHECKLIST items 7–11 (`make smoke`,
`make offline-drill`, `setup.sh` steps 4–6, `pytest -m docker` ×5 PG16,
live backup/restore) remain ⏳ pending execution on a Docker host before
production bring-up; `scripts/bootstrap.sh` (this record's companion
deliverable) is the one-command path to run them on a fresh Linux machine.

*Contract-locked by `tests/docker/test_signoff_request.py`.*

---

## 3. Release go/no-go checklist (P5-T04)

*Source: [`GREEN_LIGHT_CHECKLIST.md`](GREEN_LIGHT_CHECKLIST.md)*

### M.I.K.E. — GREEN_LIGHT_CHECKLIST (P5-T04)

Release **go/no-go** checklist. Every item names its pass criteria, the
evidence artifact, and the timestamp it was last verified. Items marked
⏳ require a **Docker daemon host** (the dev sandbox has none — see
[BUILD_VERIFICATION.md](BUILD_VERIFICATION.md) "Known environment caveats");
they are executed in order during the P5-T01 clean-VM pass and must all be
green before the Principal sign-off (item 14).

Contract-locked by `tests/docker/test_green_light_checklist.py` (item count,
column shape, verifiable claims, honest pending marks).

**Go rule:** items 1–6 + 12 + 13 green (sandbox-verifiable) **and** items
7–11 green on the daemon host ⇒ item 14 may be requested. Any red = no-go
until resolved.

| # | Item | Pass criteria | Evidence | Timestamp | Status |
|---|------|---------------|----------|-----------|--------|
| 1 | Repo & environment integrity | Fresh clone; `uv sync --frozen --extra dev --extra docker` resolves with zero drift; `import mike_common` OK | BUILD_VERIFICATION step 1; P5-T01 fresh-clone run at HEAD 14ffbb1 (TASK_BOARD P5-T01 addendum) | 2026-09-26 | ✅ |
| 2 | Static gates | `ruff check` clean; `mypy --strict` clean (258 files); bandit 0 HIGH / 0 MEDIUM; `scripts/secrets_scan.py` 0 findings | BUILD_VERIFICATION step 2; gate output recorded in TASK_BOARD P4-RH1 / P5-T01 / P5-T02 / P5-T03 entries | 2026-09-27 | ✅ |
| 3 | Full test suite (no daemon) | `pytest tests/ -m "not docker"` → 1,702 passed, 5 docker-deselected, 0 failed | TASK_BOARD P5-T02 entry (chunks 493+661+548); P5-T01 clone run 1,694 pre-P5-T02 | 2026-09-27 | ✅ |
| 4 | Coverage gate ≥ 95% | Line coverage ≥ 95% overall, every module ≥ 90% | `coverage_phase3.json` (P3-T12: TOTAL 96%, all 19 modules ≥ 90%); `make test-coverage` re-run at release | 2026-09-20 | ✅ |
| 5 | Migration integrity | `scripts/migration_roundtrip.py` → 42 tables up → pristine downgrade → identical re-upgrade; head revision `weekly_review_01` | `scripts/migration_roundtrip.py` output (P4-T06; re-verified 2026-11-03 at Phase 7 close, head `f3dfe61`) | 2026-11-03 | ✅ |
| 6 | Deployment artifacts complete | Dockerfiles/compose/env.example/setup.sh/n8n workflows contract-locked (tests/docker 409 passing) | `tests/docker/` suites; TASK_BOARD P4-T01–T09 | 2026-09-27 | ✅ |
| 7 | Full-stack smoke | `make smoke` exit 0: 19 images build, `up --wait` healthy, every `/startup` probe 200, registry round-trip | BUILD_VERIFICATION step 6; scripts/smoke.sh. **2026-10-25 live probe gate on the dockerd Windows host:** every service `/startup` probe 200 (incl. all juniors) + registry push/pull round-trip (localhost-only 5000 binding added — the internal-only registry never published a host port); builder-agent seccomp switched to the hardened denylist profile (`docker/security/builder-sandbox-profile.json`) after the allowlist variant broke init (`encodings` boot). **Recorded deviation:** full `up --wait` cannot reach healthy while telegram-bot holds a placeholder operator token (Telegram API rejects it) | 2026-10-25 (probe gate) | ⏳ awaiting `make smoke` exit 0 on the Docker daemon host — blocked on the operator enrolling the real Telegram bot token (placeholder rejected by the live Telegram API; full smoke re-run after enrollment) |
| 8 | Offline-mode drill (live) | `make offline-drill` exit 0: egress cut → core-4 (chat, email-queue defer, KB retrieve, tasks) → reconnect delivery; application-layer half already green in-sandbox | `tests/e2e/test_p5t02_offline_drill.py` (8/8, 2026-09-27); **live drill 2026-10-25: exit 0** (build/drill-run7.log; core-4 all true, email deferred offline with `email.defer` audit + 0 attempts, delivery to mail-relay after reconnect, `email.send=success` audited) — drill hardening recorded in the P5-T02 board addendum | 2026-10-25 | ✅ |
| 9 | Host provisioning + live DB | `sudo bash setup.sh` steps 4–6: db boot, live `alembic upgrade head` on PG16, admin user + TOTP enrolled; 17 secret files 0600 in `docker/secrets/`, none echoed | BUILD_VERIFICATION step 5; §4.8 inventory test-locked in tests/docker; **live run 2026-10-21 (historical: recorded head was `a7f1c2d4e5b6` / 36 tables then; current head is `weekly_review_01` / 42 tables): db healthy, `alembic upgrade head` on PG16 → head `a7f1c2d4e5b6` (36 tables incl. §4.7 audit_log), admin provisioned + TOTP enrolled,** 17 secret files present and never echoed; 0600 modes not enforceable on the NTFS working copy (Linux daemon-host step 1 remains for a Linux pass) | 2026-10-21 | ✅ (0600-mode check on NTFS host: recorded limitation) |
| 10 | PG16 native-dialect suite | `pytest -m docker` → 5 passed (testcontainers PG 16) | `tests/models/test_postgres_docker.py` (the only docker-marked file); **live 2026-10-21: 5/5 passed on PG 16 testcontainers** (harness drift fixed: psycopg v3 driver per pyproject, stale JSONB assertion updated to the deployed TEXT reality, rollback-safe session teardown) | 2026-10-21 | ✅ |
| 11 | Backup / restore rehearsal (live) | `make backup` → full generation, signature Verified; `make restore GEN=<ts> --dry-run` exit 0; tampered artifact refused exit 4 | BUILD_VERIFICATION step 8; **live rehearsal 2026-10-21 via backup.sh/restore.sh with live pg_dump→age stream:** generation `20261021T072652Z` (pg.sql.age, data.tar.age, kb.bundle, SHA256SUMS + Ed25519 `manifest.sig` Verified), restore `--dry-run` exit 0, a hexbyte-tampered artifact refused **exit 4** (chain: manifest self-hash → Ed25519 → SHA256SUMS all enforced); **key escrow: copy backup keys off-host still required (P5-T01 finding)** | 2026-10-21 | ✅ |
| 12 | Secrets hygiene (repo) | `scripts/secrets_scan.py` 0 findings over all tracked files; no secret values in env template (placeholder + entropy tests) | tests/docker/test_env_example.py; P3-T10 scan | 2026-09-27 | ✅ |
| 13 | Rollback readiness | ROLLBACK.md contract-locked (tool deploy, KB revert + single-use-approval rule, restore exit codes 4/5, backup-first rule) | `tests/docker/test_rollback_doc.py` (14/14, 2026-09-27) | 2026-09-27 | ✅ |
| 14 | Principal sign-off | Written go/no-go from the Principal after items 1–11 are green on the daemon host | TASK_BOARD P5-T06; this document attached to the P5-T05 handover package; **GO recorded 2026-09-27** (SIGNOFF_REQUEST.md §4, verbatim: "I give the official go on the Signoff request") — items 8–11 went green in the 2026-10-21/2026-10-25 live rehearsal; item 7 remains ⏳ pending the live smoke re-run on a Docker host (bootstrap: `make bootstrap`) | 2026-09-27 (GO) | ✅ GO granted — item 7 still pending live |

#### Evidence index

- [ARCHITECTURE.md](ARCHITECTURE.md) — signed spec (Phases 1 gate)
- [TASK_BOARD.md](TASK_BOARD.md) — per-task acceptance records (source of truth)
- [BUILD_VERIFICATION.md](BUILD_VERIFICATION.md) — the command-level runbook items 1–11 execute
- [ROLLBACK.md](ROLLBACK.md) — reversal procedures (item 13)
- [coverage_phase3.json](coverage_phase3.json) — coverage evidence (item 4)
- [scripts/migration_roundtrip.py](scripts/migration_roundtrip.py) — migration evidence (item 5)

#### Execution protocol

1. On the daemon host, run BUILD_VERIFICATION.md steps 1–8 top-to-bottom.
2. Fill the Timestamp column for items 7–11 with the live-run dates; flip
   ⏳ → ✅ only on observed pass criteria (exit codes, probe output).
3. Attach this completed checklist (and the P5-T05 handover package) to the
   item-14 sign-off request. Any deviation = no-go with a TASK_BOARD note.

---

## 4. Fresh-clone build and verification runbook (P4-T08)

*Source: [`BUILD_VERIFICATION.md`](BUILD_VERIFICATION.md)*

### M.I.K.E. — Build Verification (P4-T08)

Copy-pasteable verification for a **fresh clone on a Docker-capable Linux host**.
Every command below is real; no steps are elided. Follow top-to-bottom in one
shell from the repository root. Success criteria are stated per step; the
overall release gate is the checklist at the end.

> **Where we are in the pipeline:** Phases 1–5 complete (spec → tests-first
> implementation → full validation → deployment readiness → handover; Principal
> GO recorded 2026-09-27, daemon-host checklist items 7–11 still ⏳). Phase 6
> post-GO enhancements (P6-T01–T07) are merged, and Phase 7 (P7-T00–P7-T08,
> eight runtime agents) is complete — see `PHASE7_COMPLETION_REPORT.md` for its
> gate summary and GO/NO-GO. This runbook is re-run verbatim
> on every clean-VM rehearsal — the expected counts below track the current HEAD.

---

#### 0. Prerequisites

| Requirement | Check | Notes |
|---|---|---|
| Docker Engine + Compose v2 (`docker compose`) | `docker version && docker compose version` | Everything else fails with exit 2 without it |
| Python ≥ 3.12 | `python3 --version` | For the verification venv |
| [`uv`](https://docs.astral.sh/uv/) | `uv --version` | Locked dependency installs |
| `git`, `bash`, `openssl`, `curl` | `command -v git bash openssl curl` | Used by setup.sh |
| Root or sudo | `id -u` | setup.sh enforces EUID 0 |

Host resources matter for the build phase: allow **≥ 8 GB free disk** and
**≥ 4 CPU cores** (WeasyPrint base image + 23 compose containers).

```bash
# Fresh clone
git clone <repo-url> mike && cd mike
```

---

#### 1. Environment + dependency install (host venv)

```bash
uv sync --frozen --extra dev --extra docker
```

- **Expected:** resolves from `uv.lock` with zero drift, creates `.venv/`.
- **Time:** ~1–2 min warm cache; ~5 min cold.
- **Success:** `.venv/bin/python --version` → `3.12.x` and
  `.venv/bin/python -c "import mike_common"` exits 0.

---

#### 2. Static gates (no Docker needed)

```bash
.venv/bin/python -m ruff check services/ tests/
MYPYPATH="$PWD/services/shared" .venv/bin/python -m mypy --explicit-package-bases services/ tests/
.venv/bin/python scripts/secrets_scan.py
uvx bandit -q -c pyproject.toml -r services/ tests/
```

- **Expected:** all four pass; bandit reports **0 HIGH, 0 MEDIUM** (its exit
  code is 1 whenever any finding exists — the ~109 LOW findings are the
  P3-T10-triaged test-fixture subprocess/password-literal set; see the
  `[tool.bandit]` block in `pyproject.toml`).
- **Time:** ~2–4 min total (mypy dominates).
- **Success:** ruff `All checks passed!`; mypy `Success: no issues found in
  285 source files`; secrets scan exits 0; bandit severity table `High: 0,
  Medium: 0`.

#### 3. Unit / integration / E2E suite (no Docker needed)

```bash
.venv/bin/python -m pytest tests/ -q -m "not docker" --tb=short
```

- **Expected:** `2324 passed, 5 deselected` (2,329 collected; the 5 `docker`-
  marked tests deselect cleanly without a daemon; they run in step 6).
- **Time:** ~3 min on 4 cores.
- **Success:** exit 0, zero failures.

---

#### 4. Migration round-trip probe (SQLite fallback)

```bash
.venv/bin/python scripts/migration_roundtrip.py
```

- **Expected:** `upgrade head` → exactly 43 tables → `downgrade base` →
  `re-upgrade` → identical inventory.
- **Time:** < 30 s.
- **Success:** exit 0, "byte-identical" table inventory printed. (The PG 16
  native-dialect harness is `tests/models/test_postgres_docker.py` — the only
  docker-marked file — run with `-m docker` in step 6.)

---

#### 5. Provision secrets + DB + admin (one-time, host-level)

```bash
sudo bash setup.sh
```

Interactive prompts: admin password (≥ 12 chars) and TOTP enrollment (QR in
terminal + `admin-totp.png`). `setup.sh` provisions every Docker secret named
by `docker-compose.yml` (0600, umask 077), generates the RS4096 JWT pair and
the self-signed Caddy pair, boots `db` + `chroma`, runs
`alembic upgrade head` against the DSN secret, and creates the admin user.

- **Time:** ~5 min (dominated by the `pg_isready` wait + image pulls for
  postgres/chroma).
- **Success:** ends with the TOTP provisioning URI; `docker/secrets/` holds 17
  secret files, `0600`; no secret value was echoed to the terminal.

**Operator fill-in (manual, after the script):** the external API keys are
provisioned as empty stubs on purpose — open the named files under
`docker/secrets/` and paste your real Tavily / NewsAPI / weather /
Telegram-bot / Google-calendar credentials. `bash setup.sh rotate-secrets`
regenerates every CSPRNG credential later without touching these.

#### 6. Docker build + full-stack smoke

```bash
make build-images   # mike-base first, then the 18 service images
make smoke          # registry → up --wait → /startup probes → registry round-trip
```

or in one shot:

```bash
make smoke
```

- **Expected flow:** local registry answers `/v2/` → 19 images build
  (`mike-base` + 18 services) → `docker compose up -d --wait` → every
  `mike/*` container's `/startup` returns 200 on loopback → caddy `/health`,
  n8n `/healthz`, registry `/v2/` → probe that `localhost:5000` accepts a
  pushed image (§4.5 round-trip).
- **Time:** ~10–15 min first build (dependency layers dominate); ~3–4 min on
  rebuild with warm cache.
- **Success:** `[smoke] ALL PROBES PASSED` (exit 0). Exit 1 = probe/timeout
  failure (inspect the dumped container logs); exit 2 = docker missing.
- **Docker-marked tests** (run once the daemon is up):
  `python -m pytest tests/ -m docker -q` — 5 tests, all in
  `tests/models/test_postgres_docker.py` (PG 16 via testcontainers).

#### 6b. Offline-mode drill (P5-T02, daemon host)

```bash
make offline-drill   # egress cut → core-4 → reconnect → verdict
```

- **What it does:** makes the internet path unavailable (isolated drill
  netns, else `docker network disconnect` of the compose egress bridge from
  caddy, the §1.2 sole egress-holder), then verifies the four core features
  against the live stack — chat round-trip (`offline_mode=true` via
  `/api/v1/chat`), approved email queued + deferred by the outbox worker
  (`email.defer` audited, 0 attempts), KB retrieval via real HMAC service
  token (`/internal/kb/search`, local knowledge-net), tasks create +
  `list_due` over the SQL repo — then restores egress (RECONNECT) and
  requires the queued email to deliver with `email.send=success` audited
  (§4.7).
- **Time:** ~3–5 min (outbox flush waits dominate; 30s worker interval).
- **Success:** `[offline-drill] P5-T02 offline drill PASS` (exit 0).
  Exit 1 = a core-4 check failed (report printed; egress always restored
  via registered cleanup hooks). Exit 2 = docker/stack prerequisites
  missing (`make smoke` must have run first).
- **Sandbox note:** the application-layer half of this acceptance runs
  without a daemon — `tests/e2e/test_p5t02_offline_drill.py` pins the same
  raw-IP probe offline via injectables and passes all four core features
  through the real gateway, outbox pipeline, KB API (real HMAC minter), and
  TaskService. Its structural tests lock the drill script's phases and exit
  codes. **Defect fixed during P5-T02:** the KB service-token verify call
  used kwargs incompatible with `ServiceTokenMinter.verify`, so live KB API
  requests would always 401 — caught by the drill's real-minter check and
  fixed in `services/knowledge_bank/api.py`.

#### 7. Tear down

```bash
docker compose -f docker-compose.yml down   # keeps volumes for re-runs
```

The smoke script intentionally leaves the stack running for inspection.

#### 8. Backup / restore rehearsal (§4.9, P4-T09)

```bash
make backup                    # one full generation (needs the stack for pg_dump)
ls /mike/data/backups/         # → <YYYYMMDDTHHMMSSZ>/ with pg.sql.age, data.tar.age,
                               #    kb.bundle, SHA256SUMS, manifest.txt, manifest.sig
make restore GEN=<ts>          # pass --dry-run for a no-op rehearsal
```

- **Keys:** first backup run provisions `age_backup_private_key` (0600 — back
  it up OFF HOST) and `backup_ed25519_key` under `docker/secrets/`.
  **Key escrow (P5-T01 finding):** a generation can only be decrypted/verified
  with the keypair that created it — moving restores to another host requires
  copying the original `docker/secrets/` backup keys and pointing
  `MIKE_SECRETS_DIR` at them (restore is fail-closed otherwise, exit 4).
- **Time:** ~1–3 min per generation (payload-size dependent).
- **Success:** 3 artifacts + manifest verify with `sha256sum --check` and the
  Ed25519 signature verifies against `backup_ed25519_public`; `integrity.txt`
  shows `OK <ts>`. Restore `--dry-run` exits 0 and mutates nothing; a tampered
  artifact is refused with exit 4.
- **Note:** live restore rehearsal (actual container stop/import/restart) is
  part of the P5-T01 clean-VM pass.

---

#### 9. Recurring maintenance (P6-T06)

Security upkeep is part of the runbook, not an afterthought:

| Cadence | Action | Command |
|---|---|---|
| **Quarterly** | Rotate every CSPRNG credential. `setup.sh rotate-secrets` regenerates the Docker-secret files (JWT RS4096 pair, DB passwords, HMAC keys, Telegram token, …), then rebuild + re-probe the stack | `make rotate-secrets` |
| Nightly (already scheduled) | Age-encrypted, signed, pruned backup generation (§8) | `make backup` |
| After every backup | **Key escrow:** copy `docker/secrets/age_backup_private_key` and `backup_ed25519_key` OFF HOST — a generation is only restorable with the keypair that created it (P5-T01 finding; restore is fail-closed, exit 4, without them) | manual |
| Monthly (CI also runs it on every push/PR) | **Dependency audit:** the locked set vs. public advisories (P6-T04). The four chromadb 1.5.9 advisories have **no fixed release upstream** (checked 2026-10-02) and are listed explicitly with `--ignore-vuln` in `.github/workflows/ci.yml` — drop each flag the moment chromadb ships a patch; any *other* finding = upgrade before release (caps live in `pyproject.toml`, then `uv lock`) | `uv export --frozen --no-emit-project --no-hashes --format requirements-txt > /tmp/mike-audit.txt && uvx pip-audit -r /tmp/mike-audit.txt --ignore-vuln PYSEC-2026-311 --ignore-vuln PYSEC-2026-3813 --ignore-vuln PYSEC-2026-3814 --ignore-vuln PYSEC-2026-3815` (exit 0 expected) |

- `make rotate-secrets` intentionally does **not** touch the operator-provisioned
  external API-key stub files (Tavily / NewsAPI / weather / Telegram bot /
  Google-calendar credentials are pasted by hand and survive rotation).
- After a rotation, restart the stack (`docker compose up -d --wait`) so every
  container re-reads its secret files, then re-run the smoke + offline drill
  (`make smoke` && `make offline-drill`) before returning to service.

---

#### Success checklist (release gate)

- [ ] Steps 1–7 all exit 0 in order on the fresh clone
- [ ] Full suite: `2324 passed, 5 docker-deselected` (or `2329 passed` with the daemon present)
- [ ] Coverage gate ≥ 95% on the shared library: `python -m pytest tests/ -q -m "not docker" --cov=services/shared/mike_common --cov-fail-under=95` (98.43% at head; enforced in the CI pytest job)
- [ ] All 19 images built; all `/startup` + `/healthz` probes 200 (smoke exit 0)
- [ ] Offline drill: `make offline-drill` exit 0 — core 4 (chat, email-queue, KB-retrieve, tasks) verified with egress cut; queued email delivered after reconnect (P5-T02)
- [ ] `docker/secrets/` complete (18 files), none echoed, none committed
- [ ] Admin user exists with TOTP enrolled
- [ ] `make migrate` idempotent re-run: `alembic upgrade head` → "Running upgrade -> ...  (head)"
- [ ] No step required a network egress beyond image pulls and the operator's own API-key files

#### Known environment caveats

- **No Docker daemon in the dev sandbox:** steps 5–7 above were verified
  structurally (contract tests in `tests/docker/` lock every Dockerfile,
  compose, setup.sh and smoke-script property) and the smoke script's exit-2
  prereq gate was executed live. The live `make smoke` run is the remaining
  Phase 5 rehearsal item (P5-T01).
- **Timing estimates** assume a 4-core host with warm package caches; cold CI
  runners commonly see 1.5–2× on the build phase.

---

*Source of truth: ARCHITECTURE.md §1.4, §4.1–§4.9; TASK_BOARD.md P4-T01–T08.
Maintained by DevOps; update alongside any change to Dockerfiles, compose,
setup.sh, or the gate commands.*

#### 10. Phase 7 agent checks (in progress)

Each Phase 7 runtime agent ships with its own contract band; run them together
with the standard gates:

```bash
uv run --frozen pytest tests/inbox_triage tests/api_gateway/test_triage.py -q   # P7-T01
uv run --frozen pytest tests/meeting_prep tests/api_gateway/test_meetings.py -q  # P7-T02
uv run --frozen pytest tests/kb_curator tests/api_gateway/test_knowledge_curator.py -q  # P7-T03
uv run --frozen pytest tests/reflection tests/api_gateway/test_reflection.py -q  # P7-T04
uv run --frozen pytest tests/research tests/api_gateway/test_research.py -q  # P7-T05
uv run --frozen pytest tests/decision_support tests/api_gateway/test_decisions.py -q  # P7-T06
uv run --frozen pytest tests/red_team tests/api_gateway/test_red_team.py -q  # P7-T07
uv run --frozen pytest tests/weekly_review tests/api_gateway/test_weekly_review.py -q  # P7-T08
uv run --frozen pytest tests/testing_framework/test_scenarios.py -q            # scenario stack
```

P7-T01 verification notes: the migration chain now ends at `triage_inbox_01`
(linear; `scripts/migration_roundtrip.py` upgrades/downgrades cleanly), the
`triage_batch` view is created by raw SQL (views are not part of
`Base.metadata`, so table-parity contracts are unaffected), and n8n gained the
13th workflow (`inbox-triage-trigger.json`, enqueue-only by contract).
