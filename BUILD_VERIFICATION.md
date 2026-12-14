# M.I.K.E. — Build Verification (P4-T08)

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

## 0. Prerequisites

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

## 1. Environment + dependency install (host venv)

```bash
uv sync --frozen --extra dev --extra docker
```

- **Expected:** resolves from `uv.lock` with zero drift, creates `.venv/`.
- **Time:** ~1–2 min warm cache; ~5 min cold.
- **Success:** `.venv/bin/python --version` → `3.12.x` and
  `.venv/bin/python -c "import mike_common"` exits 0.

---

## 2. Static gates (no Docker needed)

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

## 3. Unit / integration / E2E suite (no Docker needed)

```bash
.venv/bin/python -m pytest tests/ -q -m "not docker" --tb=short
```

- **Expected:** `2324 passed, 5 deselected` (2,329 collected; the 5 `docker`-
  marked tests deselect cleanly without a daemon; they run in step 6).
- **Time:** ~3 min on 4 cores.
- **Success:** exit 0, zero failures.

---

## 4. Migration round-trip probe (SQLite fallback)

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

## 5. Provision secrets + DB + admin (one-time, host-level)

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

## 6. Docker build + full-stack smoke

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

## 6b. Offline-mode drill (P5-T02, daemon host)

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

## 7. Tear down

```bash
docker compose -f docker-compose.yml down   # keeps volumes for re-runs
```

The smoke script intentionally leaves the stack running for inspection.

## 8. Backup / restore rehearsal (§4.9, P4-T09)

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

## 9. Recurring maintenance (P6-T06)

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

## Success checklist (release gate)

- [ ] Steps 1–7 all exit 0 in order on the fresh clone
- [ ] Full suite: `2324 passed, 5 docker-deselected` (or `2329 passed` with the daemon present)
- [ ] Coverage gate ≥ 95% on the shared library: `python -m pytest tests/ -q -m "not docker" --cov=services/shared/mike_common --cov-fail-under=95` (98.43% at head; enforced in the CI pytest job)
- [ ] All 19 images built; all `/startup` + `/healthz` probes 200 (smoke exit 0)
- [ ] Offline drill: `make offline-drill` exit 0 — core 4 (chat, email-queue, KB-retrieve, tasks) verified with egress cut; queued email delivered after reconnect (P5-T02)
- [ ] `docker/secrets/` complete (18 files), none echoed, none committed
- [ ] Admin user exists with TOTP enrolled
- [ ] `make migrate` idempotent re-run: `alembic upgrade head` → "Running upgrade -> ...  (head)"
- [ ] No step required a network egress beyond image pulls and the operator's own API-key files

## Known environment caveats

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

## 10. Phase 7 agent checks (in progress)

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
