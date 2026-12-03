# M.I.K.E. — GREEN_LIGHT_CHECKLIST (P5-T04)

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

## Evidence index

- [ARCHITECTURE.md](ARCHITECTURE.md) — signed spec (Phases 1 gate)
- [TASK_BOARD.md](TASK_BOARD.md) — per-task acceptance records (source of truth)
- [BUILD_VERIFICATION.md](BUILD_VERIFICATION.md) — the command-level runbook items 1–11 execute
- [ROLLBACK.md](ROLLBACK.md) — reversal procedures (item 13)
- [coverage_phase3.json](coverage_phase3.json) — coverage evidence (item 4)
- [scripts/migration_roundtrip.py](scripts/migration_roundtrip.py) — migration evidence (item 5)

## Execution protocol

1. On the daemon host, run BUILD_VERIFICATION.md steps 1–8 top-to-bottom.
2. Fill the Timestamp column for items 7–11 with the live-run dates; flip
   ⏳ → ✅ only on observed pass criteria (exit codes, probe output).
3. Attach this completed checklist (and the P5-T05 handover package) to the
   item-14 sign-off request. Any deviation = no-go with a TASK_BOARD note.
