#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — backup.sh (P4-T09, ARCHITECTURE.md §4.9 nightly backup)
# ============================================================================
#
# Creates one age-encrypted, signed, pruned backup generation:
#
#     bash scripts/backup.sh
#
# §4.9 steps implemented (numbering matches ARCHITECTURE.md):
#   1. pg_dump (FULL database incl. the §4.7 audit_log) → age-encrypted
#      `pg.sql.age` — encrypted to the admin age public key.
#   2. `data.tar.age` — chroma, knowledge-base/.git, ollama, n8n data dirs.
#   3. `kb.bundle` — `git bundle create --all` of the knowledge bank repo.
#   4. `SHA256SUMS` → `manifest.txt`, signed with the admin Ed25519 key
#      (`manifest.sig`; verify with scripts/restore.sh or openssl pkeyutl).
#   5. Prune: generations older than 30 days are removed, EXCEPT first-of-month
#      generations retained for 1 year (§4.9 rotation). A root `integrity.txt`
#      inventories every surviving generation and flags checksum failures.
#
# Encryption uses the age CLI that ships in the project venv (`pyage`, the
# `age` PyPI package pinned in pyproject.toml — no system age binary needed).
# Keys live in docker/secrets/ (provisioned on first run, never overwritten):
#   age_backup_private_key  0600  age keyfile — back it up OFF HOST
#   age_backup_public_key   0644  recipient for nightly encryption
#   backup_ed25519_key      0600  admin manifest-signing key
#   backup_ed25519_public   0644  verification key for restore.sh
#
# Environment knobs (used by tests / CI / offline hosts):
#   MIKE_DATA_ROOT       data root         (default /mike/data)
#   MIKE_BACKUP_ROOT     backup root       (default $MIKE_DATA_ROOT/backups)
#   MIKE_SECRETS_DIR     secrets dir       (default <repo>/docker/secrets)
#   MIKE_SKIP_PRUNE=1    disable prune     (short-retention test runs)
#   MIKE_NO_STACK=1      never touch docker (requires MIKE_PG_SNAPSHOT)
#   MIKE_PG_SNAPSHOT=<f> plain SQL file used instead of live pg_dump
#
# Exit codes: 0 ok · 1 usage · 2 missing tool · 3 missing key ·
#             4 backup step failed · 6 pg payload unavailable (no stack)
# ============================================================================
set -euo pipefail
umask 077
# SECURITY: no tracing mode — secret material must never be echoed to a terminal.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRETS_DIR="${MIKE_SECRETS_DIR:-${REPO_ROOT}/docker/secrets}"
DATA_ROOT="${MIKE_DATA_ROOT:-/mike/data}"
BACKUP_ROOT="${MIKE_BACKUP_ROOT:-${DATA_ROOT}/backups}"
PYAGE="${PYAGE:-${REPO_ROOT}/.venv/bin/pyage}"
# Windows checkouts keep the venv in .venv/Scripts/ (pyage.exe); fall back
# before failing so §4.9 runs on any host layout.
if ! [ -x "$PYAGE" ] && [ -x "${REPO_ROOT}/.venv/Scripts/pyage.exe" ]; then
    PYAGE="${REPO_ROOT}/.venv/Scripts/pyage.exe"
fi

TS="$(date -u +%Y%m%dT%H%M%SZ)"
GEN="${BACKUP_ROOT}/${TS}"

log()  { printf '[backup] %s\n' "$*"; }
# fail <message> <exit-code> — code is the LAST argument so callers read clearly.
fail() { local code="${!#}"; local msg; msg="$*"; msg="${msg% $code}"; printf '[backup] FAIL: %s\n' "$msg" >&2; exit "$code"; }
usage() { sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 1; }
[[ "${1:-}" == "-h" || "${1:-}" == "--help" ]] && usage

CLEANUP=()
cleanup() {
	local f
	for f in "${CLEANUP[@]:-}"; do
		if [[ -n "$f" ]]; then rm -f "$f"; fi
		done
	return 0  # a failing EXIT trap would override the real exit code
}
trap cleanup EXIT

# ── tool prerequisites (pyage ships in the project venv) ────────────────────
for tool in openssl tar git sha256sum date; do
	command -v "${tool}" >/dev/null 2>&1 || fail "missing required tool: ${tool}" 2
done
[[ -x "${PYAGE}" ]] || fail "age CLI not found at ${PYAGE} (run: uv sync --frozen --extra dev --extra docker)" 2

mkdir -p "${SECRETS_DIR}" "${BACKUP_ROOT}"
chmod 700 "${SECRETS_DIR}" "${BACKUP_ROOT}"

# ── keypair provisioning (first run; never overwritten) ─────────────────────
KEY_FILE="${SECRETS_DIR}/age_backup_private_key"
PUB_FILE="${SECRETS_DIR}/age_backup_public_key"
SIG_KEY="${SECRETS_DIR}/backup_ed25519_key"
SIG_PUB="${SECRETS_DIR}/backup_ed25519_public"

provision_age_keypair() {
	if [[ -s "${KEY_FILE}" && -s "${PUB_FILE}" ]]; then
		log "age backup keypair already provisioned"
		return 0
	fi
	"${PYAGE}" generate 2>/dev/null > "${KEY_FILE}"
	chmod 0600 "${KEY_FILE}"
	local pub
	pub="$(grep -o 'age1[a-z0-9]*' "${KEY_FILE}" | head -1)"
	[[ -n "${pub}" ]] || fail "could not extract age public key from ${KEY_FILE}" 3
	printf '%s\n' "${pub}" > "${PUB_FILE}"
	chmod 0644 "${PUB_FILE}"
	log "generated age backup keypair — back up ${KEY_FILE} OFF HOST"
}

provision_signing_keypair() {
	if [[ -s "${SIG_KEY}" && -s "${SIG_PUB}" ]]; then
		log "Ed25519 signing keypair already provisioned"
		return 0
	fi
	openssl genpkey -algorithm ed25519 -out "${SIG_KEY}" 2>/dev/null
	openssl pkey -in "${SIG_KEY}" -pubout -out "${SIG_PUB}" 2>/dev/null
	chmod 0600 "${SIG_KEY}"
	chmod 0644 "${SIG_PUB}"
	log "generated Ed25519 manifest-signing keypair"
}

provision_age_keypair
provision_signing_keypair

RECIPIENT="$(tr -d '[:space:]' < "${PUB_FILE}")"
[[ -n "${RECIPIENT}" ]] || fail "empty age public key in ${PUB_FILE}" 3

mkdir -p "${GEN}"
chmod 700 "${GEN}"

# ── §4.9 step 1: full pg_dump (incl. §4.7 audit_log) → pg.sql.age ───────────
PG_OUT="${GEN}/pg.sql.age"
if [[ -n "${MIKE_PG_SNAPSHOT:-}" ]]; then
	[[ -s "${MIKE_PG_SNAPSHOT}" ]] || fail "MIKE_PG_SNAPSHOT=${MIKE_PG_SNAPSHOT} missing or empty" 4
	"${PYAGE}" encrypt "${RECIPIENT}" -i "${MIKE_PG_SNAPSHOT}" -o "${PG_OUT}"
	log "step 1: pg snapshot encrypted from ${MIKE_PG_SNAPSHOT}"
elif [[ "${MIKE_NO_STACK:-0}" == "1" ]]; then
	fail "MIKE_NO_STACK=1 but no MIKE_PG_SNAPSHOT provided — cannot produce pg.sql.age" 6
	# (fail takes the exit code as its second argument — see fail() above)
else
	COMPOSE=(docker compose -f "${REPO_ROOT}/docker-compose.yml")
	command -v docker >/dev/null 2>&1 || fail "docker CLI not found (stack mode)" 2
	log "step 1: pg_dump (full db incl. audit_log) streamed into age"
	# Plaintext never touches the disk: pg_dump pipes straight into age.
	"${COMPOSE[@]}" exec -T db pg_dump --username=mike_app --dbname=mike --format=plain \
		| "${PYAGE}" encrypt "${RECIPIENT}" -o "${PG_OUT}"
fi
[[ -s "${PG_OUT}" ]] || fail "pg.sql.age was not produced" 4

# ── §4.9 step 2: data dirs → data.tar.age ───────────────────────────────────
log "step 2: tar chroma/kb.git/ollama/n8n → age"
TAR_ARGS=()
for rel in data/chroma data/knowledge-base/.git data/ollama/.ollama data/n8n; do
	if [[ -e "${DATA_ROOT}/${rel}" ]]; then
		TAR_ARGS+=("${rel}")
	else
		log "  (absent, skipping: ${rel})"
	fi
done
if [[ ${#TAR_ARGS[@]} -eq 0 ]]; then
	fail "no §4.9 data dirs exist under ${DATA_ROOT} — refusing an empty backup" 4
fi
# Relative, space-free-by-construction paths; word splitting is the mechanism.
# shellcheck disable=SC2046
tar -C "${DATA_ROOT}" -czf - $(printf '%s ' "${TAR_ARGS[@]}") \
	| "${PYAGE}" encrypt "${RECIPIENT}" -o "${GEN}/data.tar.age"
[[ -s "${GEN}/data.tar.age" ]] || fail "data.tar.age was not produced" 4

# ── §4.9 step 3: knowledge bank git bundle ──────────────────────────────────
KB_REPO="${DATA_ROOT}/data/knowledge-base"
if [[ -d "${KB_REPO}" && -e "${KB_REPO}/HEAD" ]]; then
	log "step 3: git bundle of the knowledge bank"
	git -C "${KB_REPO}" bundle create "${GEN}/kb.bundle" --all --quiet
else
	log "step 3: KB repo absent — creating empty placeholder bundle"
	git init -q "${GEN}/kb-staging"
	GIT_AUTHOR_NAME=backup GIT_AUTHOR_EMAIL=backup@mike.local \
	GIT_COMMITTER_NAME=backup GIT_COMMITTER_EMAIL=backup@mike.local \
		git -C "${GEN}/kb-staging" commit -q --allow-empty -m "empty KB backup ${TS}" || true
	git -C "${GEN}/kb-staging" bundle create "${GEN}/kb.bundle" --all --quiet
	rm -rf "${GEN}/kb-staging"
fi
[[ -s "${GEN}/kb.bundle" ]] || fail "kb.bundle was not produced" 4

# ── §4.9 step 4: SHA-256 manifest + Ed25519 signature ───────────────────────
log "step 4: SHA-256 manifest + Ed25519 signature"
# Normalize to text-mode names: coreutils on some hosts (MSYS/Git Bash)
# emits binary-mode "<hash> *name" lines while Linux emits "<hash>  name".
# The manifest must be byte-identical in shape on every host so restore
# greps and cross-hosts compare cleanly.
(cd "${GEN}" && sha256sum pg.sql.age data.tar.age kb.bundle \
	| sed -E 's/^(\S+) \*(\S+)\s*$/\1  \2/' > SHA256SUMS)
lines="$(wc -l < "${GEN}/SHA256SUMS")"
[[ "${lines}" -eq 3 ]] || fail "SHA256SUMS must cover exactly 3 artifacts, got ${lines}" 4
{
	printf '# M.I.K.E. backup manifest\n'
	printf '# generated: %s\n' "${TS}"
	printf '# host: %s\n' "$(hostname 2>/dev/null || echo unknown)"
	printf '# crypto: age (%s) + openssl ed25519 (raw signatures)\n' \
		"$("${PYAGE}" --version 2>/dev/null | tail -1)"
	cat "${GEN}/SHA256SUMS"
} > "${GEN}/manifest.txt"
openssl pkeyutl -sign -inkey "${SIG_KEY}" -rawin -in "${GEN}/manifest.txt" -out "${GEN}/manifest.sig"
chmod 0600 "${GEN}/manifest.sig"
sha256sum "${GEN}/manifest.txt" > "${GEN}/manifest.sha256"

# ── §4.9 step 5: rotation prune (30d; 1st-of-month kept 1y) + inventory ─────
if [[ "${MIKE_SKIP_PRUNE:-0}" != "1" ]]; then
	log "step 5: pruning (30 days; first-of-month kept 1 year)"
	now_epoch="$(date -u +%s)"
	for dir in "${BACKUP_ROOT}"/*/; do
		[[ -d "${dir}" ]] || continue
		name="$(basename "${dir}")"
		[[ "${name}" == "${TS}" ]] && continue
		# Generation dirs are named YYYYMMDDTHHMMSSZ (UTC).
		stamp="$(date -u -d "${name:0:8} ${name:9:2}:${name:11:2}:${name:13:2}" +%s 2>/dev/null || echo 0)"
		if [[ "${stamp}" -eq 0 ]]; then
			log "  (unparseable generation name, skipping: ${name})"
			continue
		fi
		age_days=$(( (now_epoch - stamp) / 86400 ))
		day="${name:6:2}"
		if [[ "${day}" == "01" ]]; then
			if [[ "${age_days}" -gt 365 ]]; then
				log "  removing year-old monthly generation ${name}"
				rm -rf "${dir}"
			fi
		elif [[ "${age_days}" -gt 30 ]]; then
			log "  removing stale generation ${name} (${age_days}d)"
			rm -rf "${dir}"
		fi
	done
else
	log "step 5: prune skipped (MIKE_SKIP_PRUNE=1)"
fi

# Root inventory: every surviving generation gets an integrity verdict.
inv="$(mktemp)"; CLEANUP+=("${inv}")
printf '# M.I.K.E. backup inventory (regenerated by backup.sh)\n' > "${inv}"
for dir in "${BACKUP_ROOT}"/*/; do
	[[ -d "${dir}" ]] || continue
	name="$(basename "${dir}")"
	if [[ -f "${dir}/SHA256SUMS" ]]; then
		if (cd "${dir}" && sha256sum --check --quiet SHA256SUMS 2>/dev/null); then
			printf 'OK   %s\n' "${name}" >> "${inv}"
		else
			log "  WARNING: generation ${name} failed integrity check — flagged BAD"
			printf 'BAD  %s\n' "${name}" >> "${inv}"
		fi
	fi
done
mv "${inv}" "${BACKUP_ROOT}/integrity.txt"

log "backup generation complete: ${GEN}"
log "artifacts: pg.sql.age data.tar.age kb.bundle SHA256SUMS manifest.txt manifest.sig"
exit 0
