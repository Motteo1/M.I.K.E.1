#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — Oracle Cloud preflight (ORACLE_DEPLOY.md)
# ============================================================================
#
# Read-only check that a host matches the Oracle runbook before the first
# build. It checks the host shape, the tools, the repository, `env.runtime`,
# the Docker secret files and the rendered Compose file.
#
#     sudo bash scripts/oci_preflight.sh
#     bash scripts/oci_preflight.sh --repo /opt/mike
#
# Run it after step 5 (secrets and database) and before step 6 (build).
#
# Exit codes: 0 = no FAIL (WARN is allowed); 1 = at least one FAIL;
# 2 = the repository path is wrong.
#
# This script changes nothing. Every line is a check or a report.
# ============================================================================
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

while [[ $# -gt 0 ]]; do
	case "$1" in
	--repo)
		REPO_ROOT="$2"
		shift
		;;
	-h | --help)
		sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
		exit 0
		;;
	*)
		echo "unknown flag: $1" >&2
		exit 2
		;;
	esac
	shift
done

cd "$REPO_ROOT" 2>/dev/null || {
	echo "repository not found: ${REPO_ROOT}" >&2
	exit 2
}

CHECKS=0
FAILS=0
WARNS=0

pass() {
	CHECKS=$((CHECKS + 1))
	printf 'PASS  %s\n' "$*"
}

warn() {
	CHECKS=$((CHECKS + 1))
	WARNS=$((WARNS + 1))
	printf 'WARN  %s\n' "$*"
}

bad() {
	CHECKS=$((CHECKS + 1))
	FAILS=$((FAILS + 1))
	printf 'FAIL  %s\n' "$*"
}

env_value() { # env_value KEY — read one key from env.runtime
	awk -F= -v k="$1" '$1 == k { sub(/^[^=]*=/, ""); print; exit }' env.runtime
}

echo "== Oracle preflight · ${REPO_ROOT} =="
echo

# ── 1. Host shape (ORACLE_DEPLOY.md 2) ──────────────────────────────────────

arch="$(uname -m)"
if [[ "$arch" == "x86_64" ]]; then
	pass "architecture is x86_64"
else
	bad "architecture is ${arch}; the runbook uses the x86 E5.Flex shape"
fi

cpus="$(nproc 2>/dev/null || echo 0)"
if ((cpus >= 4)); then
	pass "CPU cores: ${cpus}"
else
	bad "CPU cores: ${cpus}; the runbook needs at least 4"
fi

mem_mb="$(awk '/^MemTotal:/ { printf "%d", $2 / 1024 }' /proc/meminfo 2>/dev/null || echo 0)"
if ((mem_mb >= 23000)); then
	pass "RAM: ${mem_mb} MB"
else
	bad "RAM: ${mem_mb} MB; the runbook plan is 24 GB"
fi

disk_gb="$(df -Pk "$REPO_ROOT" 2>/dev/null | awk 'NR == 2 { printf "%d", $4 / 1048576 }')"
disk_gb="${disk_gb:-0}"
if ((disk_gb >= 80)); then
	pass "free disk on this volume: ${disk_gb} GB"
else
	bad "free disk on this volume: ${disk_gb} GB; keep about 80 GB for images and models"
fi

swap_mb="$(awk '/^SwapTotal:/ { printf "%d", $2 / 1024 }' /proc/meminfo 2>/dev/null || echo 0)"
if ((swap_mb > 0)); then
	pass "swap: ${swap_mb} MB"
else
	warn "no swap; the image build is the memory peak (runbook 2.3 adds 8 GB)"
fi

# ── 2. Tools (runbook 3) ────────────────────────────────────────────────────

for tool in docker git curl openssl make python3 tar awk sed; do
	if command -v "$tool" >/dev/null 2>&1; then
		pass "tool: ${tool}"
	else
		bad "tool: ${tool} is missing (runbook 3)"
	fi
done

if command -v uv >/dev/null 2>&1 || [[ -x "${HOME}/.local/bin/uv" ]]; then
	pass "tool: uv"
else
	warn "uv is not on PATH yet; scripts/bootstrap.sh installs it (runbook 4)"
fi

if command -v docker >/dev/null 2>&1; then
	if docker info >/dev/null 2>&1; then
		pass "docker daemon answers"
	else
		bad "docker daemon does not answer; add your user to the docker group and log in again (runbook 3.1)"
	fi
	if compose_version="$(docker compose version --short 2>/dev/null)"; then
		pass "docker compose plugin: ${compose_version}"
	else
		bad "docker compose plugin is missing (runbook 3.1)"
	fi
fi

# ── 3. Repository (runbook 4) ───────────────────────────────────────────────

for file in \
	docker-compose.yml \
	env.example \
	setup.sh \
	scripts/smoke.sh \
	scripts/bootstrap.sh \
	docker/services/ui-caddy/Caddyfile \
	docker/security/builder-sandbox-profile.json \
	uv.lock; do
	if [[ -f "$file" ]]; then
		pass "file: ${file}"
	else
		bad "file: ${file} is missing"
	fi
done

if python3 -c 'import json,sys; json.load(open(sys.argv[1]))' \
	docker/security/builder-sandbox-profile.json >/dev/null 2>&1; then
	pass "seccomp profile parses as JSON"
else
	bad "docker/security/builder-sandbox-profile.json does not parse (runbook 12.6)"
fi

dockerfiles="$(find docker/services -maxdepth 2 -name Dockerfile 2>/dev/null | wc -l)"
if ((dockerfiles >= 18)); then
	pass "service Dockerfiles: ${dockerfiles}"
else
	bad "service Dockerfiles: ${dockerfiles}; expected at least 18"
fi

# ── 4. Environment (runbook 5.3) ────────────────────────────────────────────

if [[ -f env.runtime ]]; then
	pass "env.runtime exists"

	if [[ "$(env_value MIKE_API_PUBLIC_PORT)" == "8443" ]]; then
		pass "MIKE_API_PUBLIC_PORT=8443"
	else
		warn "MIKE_API_PUBLIC_PORT is '$(env_value MIKE_API_PUBLIC_PORT)'; the runbook uses 8443"
	fi

	if [[ "$(env_value MIKE_ALLOW_REGISTRATION)" == "false" ]]; then
		pass "MIKE_ALLOW_REGISTRATION=false"
	else
		warn "MIKE_ALLOW_REGISTRATION is '$(env_value MIKE_ALLOW_REGISTRATION)'; keep it false on a public host"
	fi

	n8n_host="$(env_value N8N_HOST)"
	if [[ -z "$n8n_host" || "$n8n_host" == "mike.local" ]]; then
		warn "N8N_HOST is '${n8n_host:-unset}'; set your public hostname (runbook 5.3)"
	else
		pass "N8N_HOST=${n8n_host}"
	fi
else
	bad "env.runtime is missing; run sudo bash setup.sh (runbook 5.1)"
fi

# ── 5. Docker secrets (runbook 5.1, ARCHITECTURE 4.8) ───────────────────────
#
# The list comes from the top-level `secrets:` block of docker-compose.yml, so
# it cannot drift from what the stack asks for.

missing_secrets=0
empty_required=0
empty_optional=0
optional_secrets=" search_api_keys_tavily search_api_keys_newsapi weather_api_key telegram_bot_token google_calendar_client_secret "

while IFS= read -r name; do
	path="docker/secrets/${name}"
	if [[ ! -f "$path" ]]; then
		bad "secret ${name} is missing (run sudo bash setup.sh)"
		missing_secrets=$((missing_secrets + 1))
		continue
	fi
	mode="$(stat -c '%a' "$path" 2>/dev/null || echo '?')"
	if [[ "$mode" != "600" ]]; then
		bad "secret ${name} is mode ${mode}; must be 600"
	fi
	if [[ ! -s "$path" ]]; then
		if [[ "$optional_secrets" == *" ${name} "* ]]; then
			empty_optional=$((empty_optional + 1))
		else
			bad "secret ${name} is empty"
			empty_required=$((empty_required + 1))
		fi
	fi
done < <(awk '
	/^secrets:/ { inside = 1; next }
	inside && /^[^ ]/ { inside = 0 }
	inside && /^  [a-z_]+:/ { sub(/^  /, ""); sub(/:.*/, ""); print }
' docker-compose.yml)

if ((missing_secrets == 0 && empty_required == 0 && empty_optional == 0)); then
	pass "every Docker secret exists, is non-empty and is mode 600"
elif ((missing_secrets == 0 && empty_required == 0)); then
	warn "${empty_optional} optional secret(s) are empty: fill them before you use that channel (runbook 5.2)"
fi

if [[ -f docker/secrets/telegram_bot_token && ! -s docker/secrets/telegram_bot_token ]]; then
	warn "telegram_bot_token is empty; the bot stops, and 'up --wait' fails (runbook 12.4)"
fi

# ── 6. TLS pair (runbook 7) ─────────────────────────────────────────────────

if [[ -f docker/secrets/caddy/cert.pem ]]; then
	if openssl x509 -in docker/secrets/caddy/cert.pem -noout -text 2>/dev/null |
		grep -q "mike.local"; then
		pass "Caddy certificate covers mike.local"
	else
		warn "Caddy certificate does not list mike.local; setup.sh generates it"
	fi
else
	bad "docker/secrets/caddy/cert.pem is missing (runbook 5.1)"
fi

# ── 7. Compose renders end to end (runbook 6) ───────────────────────────────
#
# `compose config` reads env.runtime, every secret file and every service
# definition. A clean render is the cheapest proof that the stack definition
# matches this host before a long build.

if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
	if render_error="$(docker compose -f docker-compose.yml config -q 2>&1)"; then
		services="$(docker compose -f docker-compose.yml config --services 2>/dev/null | wc -l)"
		pass "compose config renders (${services} services)"
	else
		bad "compose config failed: $(printf '%s' "$render_error" | tail -1)"
	fi
fi

# ── 8. Port 8443 (runbook 2, 5) ─────────────────────────────────────────────

if command -v ss >/dev/null 2>&1; then
	if ss -ltn 2>/dev/null | awk 'NR > 1 { print $4 }' | grep -qE '[:.]8443$'; then
		warn "port 8443 is already in use; the stack may be running, or another process holds it"
	else
		pass "port 8443 is free"
	fi
else
	warn "ss is not installed; cannot check port 8443"
fi

# ── Summary ─────────────────────────────────────────────────────────────────

echo
echo "== ${CHECKS} checks · ${FAILS} failed · ${WARNS} warnings =="

if ((FAILS > 0)); then
	echo "NOT READY: fix the FAIL lines, then run this check again."
	exit 1
fi

echo "READY: no blocking problem found. Next step: bash scripts/smoke.sh (runbook 6)."
