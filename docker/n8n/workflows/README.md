# M.I.K.E. n8n workflow JSONs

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
