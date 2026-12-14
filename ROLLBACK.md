# M.I.K.E. — Rollback Procedures (P5-T03)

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

## 1. Tool deploy rollback

Scope: a deployed user-built tool (Builder pipeline output) is misbehaving
or must be removed. Persistence seams: the `registered_tool` row
(`status="deployed"`, `deploy_approval_id` FK, `public_url_path`) and the
linked `builder_job` row (`status="deployed"`).

**Tier note (§4.3):** re-deploying a replacement tool afterwards is
`deploy_tool` → Tier 2; `delete_tool` is Tier 3. The rollback itself is a
host-level operation and does not consume approvals.

### 1.1 Stop the tool's container (approval-gated, audited)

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

### 1.2 Revert the deploy commit

The Builder's deploy is a host-side compose operation, not a schema change —
the "commit" to revert is whatever repo change introduced the tool (project
source under version control):

```bash
git log --oneline -- <tool-source-path>
git revert <deploy-commit>        # keeps history; never force-push
# re-deploy the fixed version only after a fresh Tier 2 deploy_tool approval
```

### 1.3 Database state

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

### 1.4 Images

Tool images only ever exist in the local registry (§4.5: the Docker Proxy
refuses anything but `localhost:5000`). Purge the rolled-back image so a
stale tag cannot be re-run:

```bash
curl -s http://localhost:5000/v2/_catalog
curl -s -X DELETE "http://localhost:5000/v2/<image_name>/manifests/<digest>"
```

`<image_tag>` on the `registered_tool` row names the image (always
`localhost:5000/…`).

### 1.5 Verify

```bash
make smoke          # full-stack health gate (exit 0 required)
```

Every stop/update above lands in `audit_log` (docker proxy operations and
approval lifecycle rows are §4.7-mandatory), which is the rollback's own
evidence trail.

---

## 2. Knowledge Bank change rollback

Scope: a KB write (add/update/delete) must be undone. Key facts from §4.6:

- Every KB write is a **git commit** in the KB repo with the message format
  `Approval: <approval_id> [add|update|delete] <path>`.
- **Deletes are archive moves, never `rm`** — the file still exists under
  the archive volume, which makes delete-reversal a move, not a restore.
- The approval token is **single-use** (hash cleared on consumption);
  replaying a consumed token is refused (`approval token mismatch or already
  consumed`). **There is no idempotent re-apply: reversing a KB change
  requires a NEW approval** with its own approval_id.

### 2.1 Identify the approval commit

```bash
git -C /mike/data/knowledge-base log --oneline --grep="Approval:"
# → <hash> Approval: <approval_id> [add] Finance/household-budget-playbook.md
```

### 2.2 Revert the commit (add/update)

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

### 2.3 Reverse a KB delete (archive → live)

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

### 2.4 Never do this

- `rm -rf` anywhere under the KB volumes — deletes are archive moves.
- `git push --force` / history rewrite on the KB repo — approval commits are
  the audit trail.
- Reusing a consumed approval token — it is single-use by design.

---

## 3. Restore-from-backup (disaster recovery)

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

### Verify after any rollback

```bash
make smoke        # 19 images healthy, all /startup probes 200
```

All rollback-adjacent actions (proxy ops, approval lifecycle, log-level,
patches) are already §4.7 `audit_log` rows — reconcile the audit trail
against the intended rollback as the final step.
