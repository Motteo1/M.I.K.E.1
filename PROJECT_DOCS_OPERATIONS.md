# M.I.K.E. — Operations Bundle

> **Generated file — do not edit by hand.** Rebuild with `make docs-merge`;
> `make docs-merge-check` fails when it drifts from its sources.
>
> Running the stack day to day and undoing changes safely: rollback
> procedures, the n8n workflow inventory and its automation constraints, and
> the agent skill used to parallelise work.
>
> Other bundles: [Phase 7](PROJECT_DOCS_PHASE7.md) · [Delivery & verification](PROJECT_DOCS_DELIVERY.md)
>
> Deliberately not merged anywhere: `ARCHITECTURE.md` (the specification)
> and `TASK_BOARD.md` (the pipeline record) — the two source-of-truth
> documents — plus `SYSTEM_MAP.md`. `README.md` is the entry point that
> links here.

---

## Contents

| # | Section | Source |
|---|---------|--------|
| 1 | Rollback procedures — tool deploys, KB changes, restore interop (P5-T03) | [`ROLLBACK.md`](ROLLBACK.md) |
| 2 | n8n workflow inventory and automation constraints | [`docker/n8n/workflows/README.md`](docker/n8n/workflows/README.md) |
| 3 | Agent skill — parallel subagents | [`.claude/skills/agent/SKILL.md`](.claude/skills/agent/SKILL.md) |

---

## 1. Rollback procedures — tool deploys, KB changes, restore interop (P5-T03)

*Source: [`ROLLBACK.md`](ROLLBACK.md)*

### M.I.K.E. — Rollback Procedures (P5-T03)

Reversal procedures for the two change classes the system accepts from
users/automation: **tool deployments** (Builder pipeline) and **Knowledge Bank
changes** (approval-gated writes). Plus the disaster-recovery seam
(backup/restore) every rollback starts from.

> **Rule 0 — backup first.** Run `make backup` before any rollback so the
> pre-change state is captured (age-encrypted, Ed25519-signed, verified
> restorable). If the stack is already unhealthy, skip to
> [Restore-from-backup](#restore-from-backup-disaster-recovery).

Sources of truth: [ARCHITECTURE.md](ARCHITECTURE.md) (§4.3 tier floors,
§4.5 registry allowlist, §4.6 KB write path, §4.9 backup/restore),
[TASK_BOARD.md](TASK_BOARD.md) P5-T03,
[BUILD_VERIFICATION.md](BUILD_VERIFICATION.md) (gate commands).

---

#### 1. Tool deploy rollback

Scope: a deployed user-built tool (Builder pipeline output) is misbehaving
or must be removed. Persistence seams: the `registered_tool` row
(`status="deployed"`, `deploy_approval_id` FK, `public_url_path`) and the
linked `builder_job` row (`status="deployed"`).

**Tier note (§4.3):** re-deploying a replacement tool afterwards is
`deploy_tool` → Tier 2; `delete_tool` is Tier 3. The rollback itself is a
host-level operation and does not consume approvals.

##### 1.1 Stop the tool's container (approval-gated, audited)

```bash
# Identify the tool and its container (DB is authoritative):
docker compose exec -T db psql -U mike -d mike_db -c \
  "SELECT name, container_name, image_tag, public_url_path,
          deploy_approval_id, status
     FROM registered_tool WHERE status = 'deployed';"

# Stopping a running tool container is a §4.5-allowlisted proxy op and
# consumes a one-time approval token (delete_tool → Tier 3 §4.3):
#   POST /internal/docker/stop-container
#        {"container_id": "<registered_tool.container_name>",
#         "approval_token": "<one-time token from the Tier 3 approval>"}
#   → audited as docker.stop-container (§4.7)
#
# Any direct `docker stop`/`compose stop` on tool containers is out-of-band:
# it bypasses the audit + approval trail and must be reconciled manually.
```

Exposure: `public_url_path` is registered metadata (default
`/tools/<project_slug>`); routing to the stopped container fails closed —
there is no static Caddy route to unwind.

##### 1.2 Revert the deploy commit

The Builder's deploy is a host-side compose operation, not a schema change —
the "commit" to revert is whatever repo change introduced the tool (project
source under version control):

```bash
git log --oneline -- <tool-source-path>
git revert <deploy-commit>        # keeps history; never force-push
# re-deploy the fixed version only after a fresh Tier 2 deploy_tool approval
```

##### 1.3 Database state

Tool registrations live in `registered_tool`/`builder_job`. Two options:

- **Soft (preferred):** flip status, keep the audit trail and the
  `deploy_approval_id` linkage intact for the post-mortem:

  ```bash
  docker compose exec -T db psql -U mike -d mike_db -c \
    "UPDATE registered_tool SET status = 'rolled_back' WHERE name = '<tool>';"
  ```

  (`UPDATE` is fine here: the INSERT-only immutability applies to
  `audit_log`, not the tool registry.)

- **Schema rollback (only if the rollback includes reverting a migration):**

  ```bash
  alembic downgrade red_team_run_01   # undo only P7-T08 (weekly_review)
  alembic downgrade base              # full revert — drops all 43 tables
  ```

  Phase 7 added eight chained revisions after the base schema, and the
  Telegram channel wiring added one more after those; the single head is
  `telegram_link_code_01`. Downgrade one revision to drop only the latest
  table, or to `base` to drop everything — **never run the full revert
  without the §4.9 backup from Rule 0** and a follow-up `alembic upgrade head`
  after the revert. Routine tool rollbacks never touch alembic.

##### 1.4 Images

Tool images only ever exist in the local registry (§4.5: the Docker Proxy
refuses anything but `localhost:5000`). Purge the rolled-back image so a
stale tag cannot be re-run:

```bash
curl -s http://localhost:5000/v2/_catalog
curl -s -X DELETE "http://localhost:5000/v2/<image_name>/manifests/<digest>"
```

`<image_tag>` on the `registered_tool` row names the image (always
`localhost:5000/…`).

##### 1.5 Verify

```bash
make smoke          # full-stack health gate (exit 0 required)
```

Every stop/update above lands in `audit_log` (docker proxy operations and
approval lifecycle rows are §4.7-mandatory), which is the rollback's own
evidence trail.

---

#### 2. Knowledge Bank change rollback

Scope: a KB write (add/update/delete) must be undone. Key facts from §4.6:

- Every KB write is a **git commit** in the KB repo with the message format
  `Approval: <approval_id> [add|update|delete] <path>`.
- **Deletes are archive moves, never `rm`** — the file still exists under
  the archive volume, which makes delete-reversal a move, not a restore.
- The approval token is **single-use** (hash cleared on consumption);
  replaying a consumed token is refused (`approval token mismatch or already
  consumed`). **There is no idempotent re-apply: reversing a KB change
  requires a NEW approval** with its own approval_id.

##### 2.1 Identify the approval commit

```bash
git -C /mike/data/knowledge-base log --oneline --grep="Approval:"
# → <hash> Approval: <approval_id> [add] Finance/household-budget-playbook.md
```

##### 2.2 Revert the commit (add/update)

```bash
git -C /mike/data/knowledge-base revert --no-edit <commit-hash>
# commit message will reference the original approval_id via "Revert"
```

Then re-index Chroma (the revert changed the live tree; the vector store
must follow):

```bash
# via the internal KB API (HMAC service token), or re-run ingest:
curl -fsS -X POST http://knowledge-bank:8000/internal/kb/stage ...   # if re-adding
# semantic_search verifies the hit set after re-index:
curl -fsS -X POST http://knowledge-bank:8000/internal/kb/search \
  -H "X-Service-Token: <minted>" -H "X-Service-Sender: api_gateway" \
  -H "X-Service-Audience: knowledge_bank" \
  -d '{"query": "<sanity query>", "k": 3}'
```

##### 2.3 Reverse a KB delete (archive → live)

Because §4.6 step 7 archives instead of removing:

```bash
mv /mike/data/knowledge-archive/<path>/<file>.md \
   /mike/data/knowledge-base/<path>/<file>.md
git -C /mike/data/knowledge-base add -A
git -C /mike/data/knowledge-base commit -m \
  "Approval: <new-approval-id> [add] <path>/<file>.md"
```

The `[add]` re-commit needs a **fresh approval** — the original delete's
approval/token is spent (single-use). Then re-index Chroma as in 2.2
(delete-by-hash ran when the item was archived; `knowledge_item.status`
returns to `active` only through the normal finalize path).

##### 2.4 Never do this

- `rm -rf` anywhere under the KB volumes — deletes are archive moves.
- `git push --force` / history rewrite on the KB repo — approval commits are
  the audit trail.
- Reusing a consumed approval token — it is single-use by design.

---

#### 3. Restore-from-backup (disaster recovery)

Full procedure: `scripts/restore.sh` (§4.9), invoked as:

```bash
make backup               # Rule 0 — capture pre-rollback state
make restore GEN=<ts>     # verify-then-mutate; --dry-run for a no-op rehearsal
```

Exit codes (authoritative — scripts/restore.sh header):

| Code | Meaning |
|------|---------|
| 0 | restore completed and verified |
| 1 | usage error |
| 2 | missing required tool |
| 3 | missing key (backup keys must be escrowed — see BUILD_VERIFICATION step 8) |
| **4** | **verification failure (tamper/corrupt) — nothing was mutated** |
| **5** | **needs Tier 3 — integrity mismatch requires a Tier-3 human decision before restart** |
| 6 | a restore step failed |

Key-escrow warning: restores only work with the keypair that created the
generation (fail-closed exit 4 otherwise). Copy `docker/secrets/` backup keys
off-host and point `MIKE_SECRETS_DIR` at them.

##### Verify after any rollback

```bash
make smoke        # 19 images healthy, all /startup probes 200
```

All rollback-adjacent actions (proxy ops, approval lifecycle, log-level,
patches) are already §4.7 `audit_log` rows — reconcile the audit trail
against the intended rollback as the final step.

---

## 2. n8n workflow inventory and automation constraints

*Source: [`docker/n8n/workflows/README.md`](docker/n8n/workflows/README.md)*

### M.I.K.E. n8n workflow JSONs

Populated in P4-T07 + P4-T09 (TASK_BOARD): **6 core + 5 enhancement + 1 backup
coordinator workflows**, baked into the n8n image at build time by
`docker/services/n8n` (P4-T01).

| File | Duty | Trigger |
|------|------|---------|
| `email.json` | Assemble email drafts and enqueue them for the approval-gated outbox (§2.10) — delivery stays with the outbox-inbox worker; n8n never SMTPs | webhook `mike-email-draft` |
| `personalized-news-weather.json` | Daily digest from stored news + interest keywords (§3.5/§3.15) | schedule |
| `interest-analyzer.json` | Mine news/KB hits into candidate interests — proposal only (Tier 1 approval guards the save) | schedule |
| `builder-integration.json` | POST `/api/v1/builder/request`, poll job status with a wait node (§3.6) | webhook |
| `diagnostic-scheduling.json` | Nightly 02:00 static diagnostic (§3.16, §4.9 cron duty); notifies the owner from the run result | schedule 02:00 |
| `notification-dispatcher.json` | Serves `POST /webhook/mike-notify` — the exact `MIKE_SEARCH_TRANSPORT_URL` seam the search worker flushes the outbox to | webhook `mike-notify` |
| `backup-nightly.json` | §4.9 cron holder: records the 02:00 backup kick-off via the gateway; the actual dump/encrypt/sign runs host-side in `scripts/backup.sh` (n8n is backend-only, no host FS — §4.1) | schedule 02:00 |
| `calendar-reminders.json` | Hourly sweep of upcoming events (§3.8) | schedule (hours) |
| `task-digest.json` | Once-a-day task digest (§3.9) | schedule (days) |
| `conversation-summarizer.json` | Periodic sweep of stale conversations (§3.4 summarize endpoint) | schedule |
| `code-review-trigger.json` | Polls `GET /api/v1/builder/jobs?status=deployed`, fires `/api/v1/code-review/run` with the job id (§3.13) | webhook + poll | | `agent-planner-trigger.json` | Daily 07:00 kickoff POSTing `/api/v1/agent/plan` with `allow_online_tools=false`, stops before execution (§3.14) | schedule 07:00 |
 | `inbox-triage-trigger.json` | Phase 7 §8.1 triage kickoff POSTing `/api/v1/triage/run` — proposals only, enqueue-only (never approves/sends) | schedule 15m + 07:00 |
| `meeting-prep-trigger.json` | Phase 7 §8.2 meeting-prep sweep POSTing `/api/v1/meetings/prep/run` — read-only briefings; the optional briefing e-mail is a Tier 1 proposal, never a send | schedule 15m |
| `kb-curation-trigger.json` | Phase 7 §8.3 weekly curation POSTing `/api/v1/knowledge/curate` with `auto=true` — merge/archive/gap-note proposals only (Tier 1), never a KB file move | schedule Sun 02:00 |
| `weekly-review-trigger.json` | Phase 7 §8.8 Sunday 19:00 (`MIKE_WEEKLY_REVIEW_CRON`) weekly review via `/api/v1/weekly-review/run` — commitments, decisions, blockers and up to three next-week priorities; Tier-1 `weekly_review_save` proposal only | schedule Sun 19:00 |
| `red-team-trigger.json` | Phase 7 §8.7 nightly 03:00 (`MIKE_RED_TEAM_CRON`) shadowed red-team battery via `/api/v1/diagnostic/red-team/run` — bypasses raise a Tier-3 `system_patch` + outbox alert; probes never touch production data | schedule daily 03:00 |
| `reflection-trigger.json` | Phase 7 §8.4 daily (21:00) day entry + weekly (Sun 18:00) summary via `/api/v1/reflection/run` — read-only Tier 0 entry, optional Tier 1 `journal_save` proposal | schedule daily 21:00 + Sun 18:00 |

P6-T08 note: `services/task_service/digest.py` gained a deterministic
schedule-conflict renderer (`conflict_digest()` — hard/soft counts + tier-2
flag) that a digest delivery *could* append; **no workflow appends it yet**,
so `task-digest.json` remains task-only until that seam is wired.

Constraints enforced by `tests/docker/test_n8n_workflows.py` (36 tests):

- Every HTTP node targets only documented §3 endpoints on `api-gateway:8000`
  (§4.1: n8n is backend-only, no internet), method + path validated together.
- §4.3: automation never calls human-only endpoints (approve/reject/batch
  actions/apply-suggestions/execute/patches/log-level) and never issues DELETEs.
- §4.8: no credential material; long literals pass a Shannon-entropy gate.
- Every authenticated gateway call sends `X-Mike-Automation` with the value
  `={{$env.MIKE_AUTOMATION_TOKEN}}` — never a literal. The n8n entrypoint
  stages the `mike_automation_token` Docker secret into the process env, and
  the gateway accepts it only on its `AUTOMATION_ALLOWLIST` (the calls above),
  as the admin Principal. Human-only actions stay JWT-only.
- Structural validity: unique node names, resolvable connections, every
  non-trigger node reachable from a trigger.

Changes here must keep that suite green.

---

## 3. Agent skill — parallel subagents

*Source: [`.claude/skills/agent/SKILL.md`](.claude/skills/agent/SKILL.md)*

> **Skill metadata**
> - name: agent
> - description: "Call up sub agents when the task at hand has aspects that can be run in parallel."

### agent

The goal is to complete the task quicker. If the task has parts that can be run in parallel, the agent calls up up to 5 subagents to run the tasks and complete them. 

#### Steps

1. ...
2. ...
