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
| 5 | Migration integrity | `scripts/migration_roundtrip.py` → 34 tables up → pristine downgrade → identical re-upgrade; head revision `68fae8433f0f` | `scripts/migration_roundtrip.py` output (P4-T06, re-verified in the P5-T01 clone 2026-09-26) | 2026-09-26 | ✅ |
| 6 | Deployment artifacts complete | Dockerfiles/compose/env.example/setup.sh/n8n workflows contract-locked (tests/docker 409 passing) | `tests/docker/` suites; TASK_BOARD P4-T01–T09 | 2026-09-27 | ✅ |
| 7 | Full-stack smoke | `make smoke` exit 0: 19 images build, `up --wait` healthy, every `/startup` probe 200, registry round-trip | BUILD_VERIFICATION step 6; scripts/smoke.sh | — | ⏳ daemon host |
| 8 | Offline-mode drill (live) | `make offline-drill` exit 0: egress cut → core-4 (chat, email-queue defer, KB retrieve, tasks) → reconnect delivery; application-layer half already green in-sandbox | `tests/e2e/test_p5t02_offline_drill.py` (8/8, 2026-09-27); scripts/offline_drill.sh | — | ⏳ daemon host |
| 9 | Host provisioning + live DB | `sudo bash setup.sh` steps 4–6: db boot, live `alembic upgrade head` on PG16, admin user + TOTP enrolled; 17 secret files 0600 in `docker/secrets/`, none echoed | BUILD_VERIFICATION step 5; §4.8 inventory test-locked in tests/docker | — | ⏳ daemon host |
| 10 | PG16 native-dialect suite | `pytest -m docker` → 5 passed (testcontainers PG 16) | `tests/models/test_postgres_docker.py` (the only docker-marked file) | — | ⏳ daemon host |
| 11 | Backup / restore rehearsal (live) | `make backup` → full generation, signature Verified; `make restore GEN=<ts> --dry-run` exit 0; tampered artifact refused exit 4 | BUILD_VERIFICATION step 8; P4-T09 in-sandbox rehearsal (2026-09-25) + **key escrow: copy backup keys off-host (P5-T01 finding)** | — | ⏳ daemon host |
| 12 | Secrets hygiene (repo) | `scripts/secrets_scan.py` 0 findings over all tracked files; no secret values in env template (placeholder + entropy tests) | tests/docker/test_env_example.py; P3-T10 scan | 2026-09-27 | ✅ |
| 13 | Rollback readiness | ROLLBACK.md contract-locked (tool deploy, KB revert + single-use-approval rule, restore exit codes 4/5, backup-first rule) | `tests/docker/test_rollback_doc.py` (14/14, 2026-09-27) | 2026-09-27 | ✅ |
| 14 | Principal sign-off | Written go/no-go from the Principal after items 1–11 are green on the daemon host | TASK_BOARD P5-T06; this document attached to the P5-T05 handover package; **GO recorded 2026-09-27** (SIGNOFF_REQUEST.md §4, verbatim: "I give the official go on the Signoff request") — items 7–11 remain ⏳ pending live execution on a Docker host (bootstrap: `make bootstrap`) | 2026-09-27 (GO) | ✅ GO granted — items 7–11 still pending live |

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
