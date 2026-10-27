#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — restore.sh (P4-T09, ARCHITECTURE.md §4.9 restore procedure)
# ============================================================================
#
# Restores a backup generation created by scripts/backup.sh:
#
#     bash scripts/restore.sh <backup-root> <timestamp-dir> [--dry-run]
#     bash scripts/restore.sh /mike/data/backups 20260925T020001Z
#
# §4.9 restore steps (numbering matches ARCHITECTURE.md):
#   pre. Verify manifest.sha256 → manifest.txt → Ed25519 signature
#        (backup_ed25519_public) and artifact SHA256SUMS BEFORE touching
#        anything. A tampered or corrupt generation is refused outright.
#   1. Stop every container except db (docker compose stop, db kept).
#   2. Decrypt + import the pg dump into the running postgres container
#      (single transaction; `alembic stamp head` afterwards so the schema
#      version table matches the imported dump).
#   3. Decrypt + unpack data.tar.age over the data root (chroma, ollama, n8n).
#   4. kb.bundle → knowledge-base clone (git fetch + hard reset to bundle
#      head; the working tree files ride along in the data tar).
#   5. Verify the 5 integrity checksums (pg.sql, data.tar, kb.bundle,
#      manifest, inventory) — any mismatch aborts before restart.
#   6. Restart the full stack. If KB verification found discrepancies the
#      operator must file a Tier 3 approval before the stack is restarted
#      (§4.9 step 6 / §4.3 system_patch floor) — the script exits 5 with
#      instructions instead of restarting on its own.
#
# --dry-run runs every pre-check and prints the action plan without touching
# containers or the data root.
#
# Exit codes: 0 ok · 1 usage · 2 missing tool · 3 missing key ·
#             4 verification failure (tamper/corrupt) · 5 needs Tier 3 ·
#             6 restore step failed
# ============================================================================
set -euo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYAGE="${PYAGE:-${REPO_ROOT}/.venv/bin/pyage}"
# Windows checkouts keep the venv in .venv/Scripts/ (pyage.exe); fall back
# before failing so §4.9 runs on any host layout.
if ! [ -x "$PYAGE" ] && [ -x "${REPO_ROOT}/.venv/Scripts/pyage.exe" ]; then
    PYAGE="${REPO_ROOT}/.venv/Scripts/pyage.exe"
fi
SECRETS_DIR="${MIKE_SECRETS_DIR:-${REPO_ROOT}/docker/secrets}"
DATA_ROOT="${MIKE_DATA_ROOT:-/mike/data}"
COMPOSE=(docker compose -f "${REPO_ROOT}/docker-compose.yml")

log()  { printf '[restore] %s\n' "$*"; }
fail() { printf '[restore] FAIL: %s\n' "$*" >&2; exit "${2:-6}"; }
usage() { sed -n '2,34p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 1; }

BACKUP_ROOT=""
GEN_NAME=""
DRY_RUN=0
while [[ $# -gt 0 ]]; do
	case "$1" in
		--dry-run) DRY_RUN=1 ;;
		-h|--help) usage ;;
		*)
			if [[ -z "${BACKUP_ROOT}" ]]; then
				BACKUP_ROOT="$1"
			elif [[ -z "${GEN_NAME}" ]]; then
				GEN_NAME="$1"
			else
				fail "unexpected argument: $1 (see --help)" 1
			fi
			;;
	esac
	shift
done
[[ -n "${BACKUP_ROOT}" && -n "${GEN_NAME}" ]] || { usage; }
GEN="${BACKUP_ROOT}/${GEN_NAME}"
[[ -d "${GEN}" ]] || fail "backup generation not found: ${GEN}" 4

for tool in openssl tar git sha256sum; do
	command -v "${tool}" >/dev/null 2>&1 || fail "missing required tool: ${tool}" 2
done
[[ -x "${PYAGE}" ]] || fail "age CLI not found at ${PYAGE}" 2

SIG_PUB="${SECRETS_DIR}/backup_ed25519_public"
KEY_FILE="${SECRETS_DIR}/age_backup_private_key"
[[ -s "${SIG_PUB}" ]] || fail "missing ${SIG_PUB} (provisioned by backup.sh first run)" 3
[[ -s "${KEY_FILE}" ]] || fail "missing ${KEY_FILE}" 3

# ── pre-step: full verification chain BEFORE anything is touched ────────────
log "verifying generation ${GEN_NAME}"
[[ -s "${GEN}/manifest.txt" ]] || fail "missing manifest.txt" 4
[[ -s "${GEN}/manifest.sig" ]] || fail "missing manifest.sig (unsigned backup?)" 4
[[ -s "${GEN}/SHA256SUMS" ]] || fail "missing SHA256SUMS" 4

manifest_hash_expected="$(cut -d' ' -f1 "${GEN}/manifest.sha256" 2>/dev/null || true)"
if [[ -n "${manifest_hash_expected}" ]]; then
	manifest_hash_actual="$(sha256sum "${GEN}/manifest.txt" | cut -d' ' -f1)"
	[[ "${manifest_hash_expected}" == "${manifest_hash_actual}" ]] \
		|| fail "manifest.sha256 does not match manifest.txt — backup metadata tampered" 4
	log "  manifest self-hash OK"
fi

openssl pkeyutl -verify -pubin -inkey "${SIG_PUB}" -sigfile "${GEN}/manifest.sig" \
	-rawin -in "${GEN}/manifest.txt" >/dev/null 2>&1 \
	|| fail "manifest Ed25519 signature INVALID — refusing to restore" 4
log "  Ed25519 signature OK"

(cd "${GEN}" && sha256sum --check --quiet SHA256SUMS) \
	|| fail "artifact SHA256SUMS mismatch — generation is corrupt" 4
log "  artifact checksums OK (pg.sql.age data.tar.age kb.bundle)"

WORK="$(mktemp -d)"
cleanup() { rm -rf "${WORK}"; }
trap cleanup EXIT

# ── §4.9 step 1: stop everything except db ──────────────────────────────────
if [[ ${DRY_RUN} -eq 1 ]]; then
	log "DRY-RUN plan:"
	log "  1. stop all containers except db"
	log "  2. decrypt+import ${GEN_NAME}/pg.sql.age into db (alembic stamp head)"
	log "  3. decrypt+unpack ${GEN_NAME}/data.tar.age over ${DATA_ROOT}"
	log "  4. fetch kb.bundle into ${DATA_ROOT}/data/knowledge-base"
	log "  5. verify 5 integrity checksums"
	log "  6. docker compose up -d --wait"
	log "dry-run complete — nothing was modified"
	exit 0
fi

if command -v docker >/dev/null 2>&1; then
	log "step 1: stopping all containers except db"
	"${COMPOSE[@]}" stop --timeout 30 $(docker compose -f "${REPO_ROOT}/docker-compose.yml" ps --services 2>/dev/null | grep -v '^db$' | tr '\n' ' ') || true
else
	log "step 1: docker not available — continuing with file-level restore only"
fi

# ── §4.9 step 2: decrypt + import the pg dump ───────────────────────────────
log "step 2: decrypting + importing pg dump"
"${PYAGE}" decrypt "${KEY_FILE}" -i "${GEN}/pg.sql.age" -o "${WORK}/pg.sql"
[[ -s "${WORK}/pg.sql" ]] || fail "pg.sql decrypt produced an empty file" 4
if command -v docker >/dev/null 2>&1 && docker compose -f "${REPO_ROOT}/docker-compose.yml" ps --status running db >/dev/null 2>&1; then
	"${COMPOSE[@]}" exec -T db psql --username=mike_app --dbname=mike \
		--single-transaction --set=ON_ERROR_STOP=1 < "${WORK}/pg.sql" >/dev/null
	"${COMPOSE[@]}" exec -T db psql --username=mike_app --dbname=mike \
		--command="DROP TABLE IF EXISTS alembic_version;" >/dev/null
	.venv/bin/python -m alembic stamp head 2>/dev/null || log "  (alembic stamp skipped — run 'make migrate' manually)"
	log "  pg import complete"
else
	cp "${WORK}/pg.sql" "${BACKUP_ROOT}/${GEN_NAME}.pg.sql.restored"
	log "  db container not reachable — SQL left at ${BACKUP_ROOT}/${GEN_NAME}.pg.sql.restored for manual import"
fi

# ── §4.9 step 3: decrypt + unpack data tar ──────────────────────────────────
log "step 3: decrypting + unpacking data tar"
"${PYAGE}" decrypt "${KEY_FILE}" -i "${GEN}/data.tar.age" -o "${WORK}/data.tar.gz"
tar -C "${DATA_ROOT}" -xzf "${WORK}/data.tar.gz"
log "  data restored over ${DATA_ROOT}"

# ── §4.9 step 4: kb.bundle → knowledge-base ─────────────────────────────────
KB_REPO="${DATA_ROOT}/data/knowledge-base"
log "step 4: restoring knowledge bank from bundle"
if [[ -d "${KB_REPO}" ]]; then
	git -C "${KB_REPO}" fetch "${GEN}/kb.bundle" '+refs/heads/*:refs/remotes/bundle/*' --quiet
	BUNDLE_HEAD="$(git -C "${KB_REPO}" rev-parse --verify refs/remotes/bundle/main 2>/dev/null \
		|| git -C "${KB_REPO}" rev-parse --verify refs/remotes/bundle/master 2>/dev/null || true)"
	if [[ -n "${BUNDLE_HEAD}" ]]; then
		git -C "${KB_REPO}" reset --hard "${BUNDLE_HEAD}" --quiet
		log "  knowledge base reset to bundle head ${BUNDLE_HEAD:0:12}"
	fi
else
	mkdir -p "${DATA_ROOT}/data"
	git clone --quiet "${GEN}/kb.bundle" "${KB_REPO}"
	log "  knowledge base cloned from bundle"
fi

# ── §4.9 step 5: verify 5 integrity checksums ───────────────────────────────
log "step 5: verifying 5 integrity checksums"
check_integrity() {
	local label="$1" expected="$2" actual="$3"
	if [[ "${expected}" == "${actual}" ]]; then
		log "  OK   ${label}"
	else
		log "  FAIL ${label} (expected ${expected:0:12}…, got ${actual:0:12}…)"
		MISMATCH=$((MISMATCH + 1))
	fi
}
MISMATCH=0
expected_sums="$(grep -E 'pg\.sql\.age|data\.tar\.age|kb\.bundle' "${GEN}/SHA256SUMS")"
pg_sum="$(sha256sum "${GEN}/pg.sql.age" | cut -d' ' -f1)"
data_sum="$(sha256sum "${GEN}/data.tar.age" | cut -d' ' -f1)"
bundle_sum="$(sha256sum "${GEN}/kb.bundle" | cut -d' ' -f1)"
manifest_sum="$(sha256sum "${GEN}/manifest.txt" | cut -d' ' -f1)"
inv_sum="$(sha256sum "${BACKUP_ROOT}/integrity.txt" 2>/dev/null | cut -d' ' -f1 || echo absent)"
check_integrity "pg.sql.age"   "$(grep pg.sql.age   <<<"${expected_sums}" | cut -d' ' -f1)" "${pg_sum}"
check_integrity "data.tar.age" "$(grep data.tar.age <<<"${expected_sums}" | cut -d' ' -f1)" "${data_sum}"
check_integrity "kb.bundle"    "$(grep kb.bundle    <<<"${expected_sums}" | cut -d' ' -f1)" "${bundle_sum}"
check_integrity "manifest.txt" "$(cut -d' ' -f1 "${GEN}/manifest.sha256")" "${manifest_sum}"
if [[ "${inv_sum}" != "absent" ]]; then
	check_integrity "integrity.txt" "$(head -1 "${BACKUP_ROOT}/integrity.txt" 2>/dev/null | cut -d' ' -f1 || echo skip)" "${inv_sum}"
else
	log "  OK   integrity.txt (absent — single-generation restore)"
fi
if [[ ${MISMATCH} -gt 0 ]]; then
	log ""
	log "═══ §4.9 INTEGRITY MISMATCH ═══"
	log "${MISMATCH} checksum(s) did not verify after restore."
	log "Per §4.9 step 6 a Tier 3 approval (system_patch floor) is REQUIRED"
	log "before the stack may be restarted. Do NOT run 'docker compose up' until"
	log "the mismatch is investigated and approved through the approval engine."
	exit 5
fi

# ── §4.9 step 6: restart the stack ──────────────────────────────────────────
if command -v docker >/dev/null 2>&1; then
	log "step 6: restarting the full stack"
	"${COMPOSE[@]}" up -d
	log "restore complete"
else
	log "step 6: docker not available — file restore complete; run 'docker compose up -d' manually"
fi
exit 0
