#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — setup.sh (P4-T04, ARCHITECTURE.md §1.4 / §4.2 / §4.6 / §4.8)
# ============================================================================
#
# One-time initialization for a fresh deployment host. Run as root (or with
# sudo) from the repo root:
#
#     bash setup.sh                 # full first-run initialization
#     bash setup.sh rotate-secrets  # rotate every generated credential (§4.8)
#
# What it does (idempotent — every step is guarded and re-run safe):
#   1. Creates host users/groups (kbuser, mikebuild) and the §1.4 data tree
#      with the mandated modes (KB 0700, builder-workspace 0750)
#   2. Creates env.runtime from env.example when missing
#   3. Provisions every Docker secret named by docker-compose.yml under
#      docker/secrets/ (0600 files, 0700 dir; §4.8 — setup.sh is the ONLY
#      writer; secrets are never echoed, never committed)
#   4. Generates the RS4096 JWT keypair, self-signed Caddy TLS pair
#   5. Boots db/chroma via `docker compose up -d`, then `alembic upgrade head`
#   6. Creates the admin user (Argon2id hash via mike_common) and provisions
#      TOTP with an otpauth:// URI + QR (ASCII + PNG)
#   7. WireGuard: opt-in only (ENABLE_WIREGUARD=true), disabled by default
#
# SECURITY NOTES (§4.8):
#   - Secret material is generated with openssl rand (CSPRNG) under umask 077
#   - Values are written directly to 0600 files; they are never echoed
#   - Re-running never overwrites existing secrets (rotate-secrets does)
# ============================================================================
set -euo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SECRETS_DIR="${REPO_ROOT}/docker/secrets"
ENV_RUNTIME="${REPO_ROOT}/env.runtime"
ENV_TEMPLATE="${REPO_ROOT}/env.example"
DATA_ROOT="${MIKE_DATA_ROOT:-/mike/data}"
BUILDER_WS="${MIKE_BUILDER_WS:-/mike/builder-workspace}"
CADDY_CERT_DIR="${REPO_ROOT}/docker/secrets/caddy"
COMPOSE=(docker compose -f "${REPO_ROOT}/docker-compose.yml")

log()  { printf '[setup] %s\n' "$*"; }
warn() { printf '[setup] WARNING: %s\n' "$*" >&2; }
die()  { printf '[setup] ERROR: %s\n' "$*" >&2; exit 1; }

require_root() {
	[[ ${EUID} -eq 0 ]] || die "setup.sh must run as root (sudo bash setup.sh)"
}

require_tools() {
	local tool
	for tool in docker openssl python3 curl; do
		command -v "${tool}" >/dev/null 2>&1 || die "missing required tool: ${tool}"
	done
	[[ -x "${REPO_ROOT}/.venv/bin/python" ]] || die "missing ${REPO_ROOT}/.venv (run: uv sync --frozen --extra dev --extra docker)"
}

# ── helpers ─────────────────────────────────────────────────────────────────

# gen_secret <nbytes> — CSPRNG alphanumeric secret to stdout (never echoed
# by callers; consumed directly by a file-redirect).
gen_secret() {
	local bytes="${1:-48}"
	openssl rand -base64 "${bytes}" | tr -d '\n/+=' | cut -c1-"$((bytes * 2))"
}

# write_secret <name> <value-on-stdin> — 0600 file under docker/secrets/.
write_secret() {
	local name="$1"
	local target="${SECRETS_DIR}/${name}"
	if [[ -s "${target}" ]]; then
		log "secret '${name}' already exists — leaving untouched"
		return 0
	fi
	cat >"${target}"
	chmod 0600 "${target}"
	log "provisioned secret '${name}'"
}

secret_exists() { [[ -s "${SECRETS_DIR}/$1" ]]; }

ensure_dir() {
	local path="$1" mode="$2" owner="${3:-}"
	mkdir -p "${path}"
	chmod "${mode}" "${path}"
	[[ -z "${owner}" ]] || chown -R "${owner}" "${path}"
}

ensure_user() {
	local name="$1" uid="$2"
	if ! getent passwd "${name}" >/dev/null 2>&1; then
		useradd --system --uid "${uid}" --no-create-home --shell /usr/sbin/nologin "${name}"
		log "created system user ${name} (uid ${uid})"
	else
		log "user ${name} already exists"
	fi
}

# ── 1. host users + §1.4 data tree ─────────────────────────────────────────

provision_users_and_dirs() {
	require_root
	log "creating host users and §1.4 data tree"

	ensure_user kbuser 10002
	ensure_user mikebuild 10003

	ensure_dir "${DATA_ROOT}" 0755
	# §4.6: the three KB volumes are 0700 kbuser ONLY. They are mounted into
	# the knowledge-bank container exclusively — never into the sandbox.
	ensure_dir "${DATA_ROOT}/knowledge-base" 700 kbuser
	ensure_dir "${DATA_ROOT}/knowledge-staging" 700 kbuser
	ensure_dir "${DATA_ROOT}/knowledge-archive" 700 kbuser
	ensure_dir "${DATA_ROOT}/postgres" 700 999
	ensure_dir "${DATA_ROOT}/chroma" 755
	ensure_dir "${DATA_ROOT}/ollama" 755
	ensure_dir "${DATA_ROOT}/n8n" 755 1000
	ensure_dir "${DATA_ROOT}/registry" 755
	ensure_dir "${DATA_ROOT}/backups" 700
	ensure_dir "${DATA_ROOT}/outbox" 755
	ensure_dir "${DATA_ROOT}/caddy" 755
	# §4.5: builder handoff workspace 0750 mikebuild; read-only into sandbox.
	ensure_dir "${BUILDER_WS}" 750 mikebuild
}

# ── 2. env.runtime ──────────────────────────────────────────────────────────

provision_env_runtime() {
	if [[ -f "${ENV_RUNTIME}" ]]; then
		log "env.runtime already exists — leaving untouched"
	else
		cp "${ENV_TEMPLATE}" "${ENV_RUNTIME}"
		log "created env.runtime from env.example (edit to taste)"
	fi
}

# ── 3. §4.8 Docker secret provisioning ─────────────────────────────────────

provision_secrets() {
	mkdir -p "${SECRETS_DIR}"
	chmod 700 "${SECRETS_DIR}"
	log "provisioning Docker secrets under docker/secrets/ (0600, never echoed)"

	local db_password app_password

	# PostgreSQL superuser + application role passwords → database_url DSN.
	if secret_exists postgres_password && secret_exists postgres_app_user_password \
		&& secret_exists database_url; then
		log "database credentials already provisioned"
	else
		db_password="$(gen_secret 32)"
		app_password="$(gen_secret 32)"
		printf '%s' "${db_password}" | write_secret postgres_password
		printf '%s' "${app_password}" | write_secret postgres_app_user_password
		printf 'postgresql://mike_app:%s@db:5432/mike' "${app_password}" \
			| write_secret database_url
		# Compose's db container reads the superuser password at first boot.
		printf 'mike' > /dev/null # POSTGRES_DB/USER come from compose env
	fi

	# HMAC key minting internal service tokens (§4.1).
	secret_exists internal_service_hmac_key \
		|| gen_secret 48 | write_secret internal_service_hmac_key

	# §4.3 automation channel: the only credential n8n sends to the gateway
	# (X-Mike-Automation on the allowlisted routes).
	secret_exists mike_automation_token \
		|| gen_secret 48 | write_secret mike_automation_token

	# API GW ↔ builder staging handoff (§4.5).
	secret_exists builder_api_shared_secret \
		|| gen_secret 48 | write_secret builder_api_shared_secret

	# Docker Proxy approval-token HMAC (§4.5 allowlist).
	secret_exists docker_proxy_token_secret \
		|| gen_secret 48 | write_secret docker_proxy_token_secret

	# Search/weather API keys — operator-provided, create empty stubs once.
	for key_secret in search_api_keys_tavily search_api_keys_newsapi weather_api_key; do
		secret_exists "${key_secret}" || write_secret "${key_secret}" </dev/null
		[[ -s "${SECRETS_DIR}/${key_secret}" ]] || warn "secret '${key_secret}' is empty — add your API key"
	done

	# Notification channels / integrations — operator-provided.
	secret_exists telegram_bot_token || write_secret telegram_bot_token </dev/null
	[[ -s "${SECRETS_DIR}/telegram_bot_token" ]] || warn "secret 'telegram_bot_token' is empty — create a bot with @BotFather"

	secret_exists google_calendar_client_secret || write_secret google_calendar_client_secret </dev/null
	[[ -s "${SECRETS_DIR}/google_calendar_client_secret" ]] || warn "secret 'google_calendar_client_secret' is empty — add OAuth client JSON"

	secret_exists smtp_host || printf 'localhost' | write_secret smtp_host
	secret_exists smtp_port || printf '25' | write_secret smtp_port
	secret_exists search_transport_url \
		|| printf 'http://n8n:5678/webhook/mike-notify' | write_secret search_transport_url

	# n8n credential-store key (§4.8 AES-256-GCM).
	secret_exists n8n_encryption_key || gen_secret 32 | write_secret n8n_encryption_key

	provision_jwt_keypair
	provision_caddy_certs
}

# RS4096 JWT keypair (§4.2 access/refresh signing).
provision_jwt_keypair() {
	if secret_exists jwt_private_key && secret_exists jwt_public_key; then
		log "JWT keypair already provisioned"
		return 0
	fi
	local priv="${SECRETS_DIR}/jwt_private_key"
	local pub="${SECRETS_DIR}/jwt_public_key"
	openssl genrsa -out "${priv}" 4096 2>/dev/null
	openssl rsa -in "${priv}" -pubout -out "${pub}" 2>/dev/null
	chmod 0600 "${priv}" "${pub}"
	log "generated RS4096 JWT keypair"
}

# Self-signed TLS pair for Caddy (LAN deployment; replace for public hosting).
provision_caddy_certs() {
	mkdir -p "${CADDY_CERT_DIR}"
	chmod 700 "${CADDY_CERT_DIR}"
	if [[ -s "${CADDY_CERT_DIR}/cert.pem" && -s "${CADDY_CERT_DIR}/key.pem" ]]; then
		log "Caddy TLS pair already provisioned"
		return 0
	fi
	openssl req -x509 -newkey rsa:4096 -sha256 -days 825 -nodes \
		-keyout "${CADDY_CERT_DIR}/key.pem" -out "${CADDY_CERT_DIR}/cert.pem" \
		-subj "/CN=mike.local" \
		-addext "subjectAltName=DNS:mike.local,DNS:localhost,IP:127.0.0.1" \
		2>/dev/null
	chmod 0600 "${CADDY_CERT_DIR}/key.pem" "${CADDY_CERT_DIR}/cert.pem"
	log "generated self-signed Caddy certificate (CN=mike.local, SAN=localhost)"
}

# ── 4. database init + migration (§2 schema v1.0.0) ────────────────────────

run_migrations() {
	log "starting db + chroma (waiting for health)"
	"${COMPOSE[@]}" up -d db chroma

	log "waiting for postgres health"
	local i
	for i in $(seq 1 60); do
		if "${COMPOSE[@]}" exec -T db pg_isready -U mike_app -d mike >/dev/null 2>&1; then
			break
		fi
		[[ ${i} -eq 60 ]] && die "postgres did not become healthy in time"
		sleep 2
	done

	# Alembic reads DATABASE_URL (env.py); hand it the same DSN the
	# containers use, resolved from the database_url secret.
	local dsn
	dsn="$(cat "${SECRETS_DIR}/database_url")"
	log "applying migrations (alembic upgrade head)"
	(cd "${REPO_ROOT}" && DATABASE_URL="${dsn}" uv run --frozen alembic upgrade head)
	log "database schema at head"
}

# ── 5. §4.2 admin user + TOTP enrollment ───────────────────────────────────

provision_admin() {
	log "admin account provisioning (§4.2)"
	read -r -p "Admin username [admin]: " admin_username
	admin_username="${admin_username:-admin}"
	read -r -s -p "Admin password (input hidden): " admin_password
	printf '\n'
	read -r -s -p "Confirm admin password: " admin_password2
	printf '\n'
	[[ "${admin_password}" == "${admin_password2}" ]] || die "passwords do not match"
	[[ ${#admin_password} -ge 12 ]] || die "password must be at least 12 characters"

	# Hash + TOTP provisioning run through the app's own security seams so
	# the stored formats match runtime verification exactly.
	log "hashing password (Argon2id via mike_common)"
	local totp_json
	totp_json="$(.venv/bin/python - <<PYEOF
import json, os, uuid
from sqlalchemy import create_engine, text
from mike_common.security.passwords import hash_password
from mike_common.security.totp import TotpManager, generate_provisioning_uri

dsn = open(os.environ["MIKE_DSN_FILE"], encoding="utf-8").read().strip()
engine = create_engine(dsn.replace("postgresql://", "postgresql+psycopg://", 1))
username = os.environ["MIKE_ADMIN_USERNAME"]
pw_hash = hash_password(os.environ["MIKE_ADMIN_PASSWORD"])
mgr = TotpManager(account_name=username, issuer="Project Mike")
secret = mgr.generate_secret()
uri = generate_provisioning_uri(secret, username)
with engine.begin() as conn:
    row = conn.execute(text("SELECT id FROM \\\"user\\\" WHERE username = :u"), {"u": username}).fetchone()
    if row:
        conn.execute(
            text("UPDATE \\\"user\\\" SET password_hash = :h, totp_secret = :s, totp_enabled = true, role = 'admin' WHERE id = :i"),
            {"h": pw_hash, "s": secret, "i": row[0]},
        )
        print(json.dumps({"user_id": str(row[0]), "uri": uri, "created": False}))
    else:
        new_id = uuid.uuid4()
        conn.execute(
            text("INSERT INTO \\\"user\\\" (id, username, password_hash, totp_secret, totp_enabled, role, default_approval_tier, auto_allow_paths, auto_allow_email_domains) VALUES (:i, :u, :h, :s, true, 'admin', 2, '{}', '{}')"),
            {"i": new_id, "u": username, "h": pw_hash, "s": secret},
        )
        print(json.dumps({"user_id": str(new_id), "uri": uri, "created": True}))
PYEOF
)" || die "admin provisioning failed (is the database migrated?)"

	log "TOTP enrollment — scan this QR in your authenticator app:"
	local uri
	uri="$(printf '%s' "${totp_json}" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["uri"])')"
	printf '%s\n' "${uri}"
	# ASCII QR in-terminal + PNG at /mike/data/backups/totp-admin.png (0600).
	.venv/bin/python - "${uri}" <<'PYEOF' || warn "qrcode module unavailable — use the otpauth URI above"
import sys
try:
    import qrcode
except ImportError:
    sys.exit(1)
qr = qrcode.QRCode(border=1)
qr.add_data(sys.argv[1])
qr.print_ascii(invert=True)
img_path = "/mike/data/backups/totp-admin.png"
try:
    qr.make_image().save(img_path)
    import os
    os.chmod(img_path, 0o600)
    print(f"QR saved to {img_path}")
except OSError:
    pass
PYEOF
	log "admin user ready (role=admin, TOTP enabled)"
}

# ── 6. WireGuard (optional, OFF by default) ─────────────────────────────────

provision_wireguard() {
	if [[ "${ENABLE_WIREGUARD:-false}" != "true" ]]; then
		log "WireGuard disabled (set ENABLE_WIREGUARD=true to opt in)"
		return 0
	fi
	ensure_dir "${DATA_ROOT}/wireguard" 700
	if ! command -v wg >/dev/null 2>&1; then
		warn "wg tooling not installed; install wireguard-tools to finish setup"
		return 0
	fi
	local priv="${DATA_ROOT}/wireguard/server.key"
	[[ -s "${priv}" ]] || openssl rand -base64 32 | tr -d '\n' >"${priv}"
	log "WireGuard scaffolding created under ${DATA_ROOT}/wireguard (review before use)"
}

# ── rotate-secrets (§4.8 offline helper) ────────────────────────────────────

rotate_secrets() {
	require_root
	require_tools
	log "rotating all GENERATED credentials (operator-provided keys are kept)"
	# Only CSPRNG-generated material is rotated; API keys/tokens supplied by
	# the operator are preserved (rotation is their owner's responsibility).
	for generated in postgres_password postgres_app_user_password database_url \
		internal_service_hmac_key builder_api_shared_secret \
		docker_proxy_token_secret n8n_encryption_key mike_automation_token; do
		rm -f "${SECRETS_DIR}/${generated}"
	done
	rm -f "${SECRETS_DIR}/jwt_private_key" "${SECRETS_DIR}/jwt_public_key"
	rm -f "${CADDY_CERT_DIR}/cert.pem" "${CADDY_CERT_DIR}/key.pem"
	provision_secrets
	warn "rotated secrets require a full stack restart: docker compose down && docker compose up -d"
	warn "the admin password is unchanged; TOTP survives (secret lives in the database)"
}

# ── entrypoint ──────────────────────────────────────────────────────────────

main() {
	require_tools
	mkdir -p "${SECRETS_DIR}"

	case "${1:-init}" in
	rotate-secrets)
		rotate_secrets
		;;
	init|--init)
		require_root
		provision_users_and_dirs
		provision_env_runtime
		provision_secrets
		run_migrations
		provision_admin
		provision_wireguard
		log "setup complete — start the stack with: docker compose up -d"
		log "then verify: tests/docker + every /startup healthcheck (P4-T05)"
		;;
	*)
		die "usage: setup.sh [init|rotate-secrets]"
		;;
	esac
}

main "$@"
