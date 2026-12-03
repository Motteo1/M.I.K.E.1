# M.I.K.E. — Handover Release Package (P5-T05)

Release package assembled at commit **`dfe1e67`** (P5-T03+P5-T04 work; the
Phase 5 branch line merged through PR #48/#50 onto master `77b59c9`).

This document summarizes Phase 5 for the Principal (P5-T06 sign-off), over
the completed spec→implementation→validation→deployment-readiness phases
recorded in [TASK_BOARD.md](TASK_BOARD.md).

## 1. What Phase 5 delivered (P5-T01 → P5-T04)

### P5-T01 — Clean-build verification (sandbox portion)

Fresh `git clone --no-hardlinks` of HEAD re-verified end-to-end:
`uv sync --frozen --extra dev --extra docker` clean, ruff clean,
mypy --strict clean, bandit 0 HIGH / 0 MEDIUM, migration round-trip
ROUND-TRIP CLEAN, full suite **1,694 passed / 5 docker-deselected / 0 failed**
(pytest `--collect-only` diff vs the dev tree: identical IDs — corrected the
previously recorded 1,693). **Found & fixed:** the P4-RH1 Item-1 test file
shipped without its `# secrets-scan: ok` annotation — caught by the fresh
clone and fixed (scan now 0 findings). Daemon-only remainder (live smoke,
setup.sh, PG16 tests) re-recorded as blocked.

### P5-T02 — Offline-mode full simulation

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

### P5-T03 — Rollback procedures (`ROLLBACK.md`)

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

### P5-T04 — Green-light checklist (`GREEN_LIGHT_CHECKLIST.md`)

Contract-locked by `tests/docker/test_green_light_checklist.py` (14 tests):
the 14-item go/no-go with Item/Pass criteria/Evidence/Timestamp/Status
columns; 7 items ✅ in-sandbox (dated), 7 ⏳ daemon-gated, item 14 (Principal
sign-off) un-markable by test contract. Go rule: items 1–6+12+13 green AND
7–11 green on the daemon host ⇒ sign-off may be requested.

## 2. Package inventory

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

## 3. Scope items not shipped (honest gaps)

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

## 4. Known issues found & fixed during Phase 5

1. Secrets-scan annotation regression (P5-T01) — fixed; scan 0 findings.
2. Live KB API auth defect (P5-T02) — kwargs-vs-positional `minter.verify`;
   fixed; regression-locked by the offline drill E2E.
3. Suite-count bookkeeping (P5-T01) — 1,693 → 1,694 corrected via
   `--collect-only` diff; current total 1,702 passed / 5 deselected / 0 failed.
4. Key-escrow requirement (carried from P4-T09/P5-T01) — backup generations
   decrypt only with the creating keypair; documented in BUILD_VERIFICATION
   step 8 and on the checklist (item 11).

Open (not defects): the daemon-gated verification items below.

## 5. Verification status (defer to GREEN_LIGHT_CHECKLIST)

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

## 6. Handover steps for the Principal

1. Review this package + TASK_BOARD.md acceptance records (source of truth).
2. Run BUILD_VERIFICATION.md steps 1–8 on a daemon host; fill GREEN_LIGHT
   items 7–11 with observed timestamps.
3. Decide the two §3 recommendations (accept §4 as policy / appendix the
   Telegram flow) or request them as follow-up tasks.
4. Execute P5-T06: written go/no-go against GREEN_LIGHT_CHECKLIST item 14.

*Contract-locked by `tests/docker/test_handover_doc.py`.*
