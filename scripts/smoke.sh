#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — first-build smoke (P4-T05)
# ============================================================================
#
# Local registry bootstrap + full-stack build/up + health verification:
#
#     bash scripts/smoke.sh                # build → up → wait → probe all
#     bash scripts/smoke.sh --skip-build   # images already built
#     bash scripts/smoke.sh --timeout 900  # per-phase timeout (seconds)
#
# Exit codes: 0 = every /startup (and third-party /healthz) returned 200
# within the timeout; 1 = any probe failed or a phase timed out; 2 = docker
# daemon or prerequisite missing.
#
# On success the script leaves the stack running (P4-T08 documents how to
# stop it: docker compose down).
# ============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKIP_BUILD=false
TIMEOUT=600
SECONDS_BETWEEN=5

while [[ $# -gt 0 ]]; do
	case "$1" in
	--skip-build) SKIP_BUILD=true ;;
	--timeout) TIMEOUT="$2"; shift ;;
	*) echo "unknown flag: $1" >&2; exit 2 ;;
	esac
	shift
done

COMPOSE=(docker compose -f "${REPO_ROOT}/docker-compose.yml")

log()  { printf '[smoke] %s\n' "$*"; }
fail() { printf '[smoke] FAIL: %s\n' "$*" >&2; exit 1; }

# ── 0. prerequisites (exit 2 when the daemon is unavailable) ────────────────

command -v docker >/dev/null 2>&1 || { echo "[smoke] docker CLI not found" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "[smoke] docker daemon unreachable" >&2; exit 2; }

# ── 1. local registry bootstrap (§4.5: localhost:5000 only) ────────────────
#
# The compose registry service serves the Builder pipeline; before the first
# build we verify it comes up and answers the /v2/ API, then pre-pull it via
# compose itself.  Nothing external is involved.

registry_ready() {
	local i
	for i in $(seq 1 30); do
		if "${COMPOSE[@]}" exec -T registry wget -q -O /dev/null http://127.0.0.1:5000/v2/ 2>/dev/null; then
			return 0
		fi
		sleep 2
	done
	return 1
}

bootstrap_registry() {
	log "starting local registry (registry:2, backend+sandbox networks)"
	"${COMPOSE[@]}" up -d registry
	if registry_ready; then
		log "registry answering on localhost:5000 (/v2/ 200)"
	else
		"${COMPOSE[@]}" logs registry | tail -20 >&2 || true
		fail "registry did not become ready"
	fi
}

# ── 2. build images ─────────────────────────────────────────────────────────

build_images() {
	log "building mike-base:local + all service images (first build takes a while)"
	make -C "${REPO_ROOT}" build-images
	log "images built"
}

# ── 3. full stack up ────────────────────────────────────────────────────────

stack_up() {
	log "starting full stack (compose up -d --build)"
	# --wait blocks until every service is healthy or fails; the explicit
	# probe loop below then verifies each /startup individually.
	if ! "${COMPOSE[@]}" up -d --wait --wait-timeout "${TIMEOUT}"; then
		"${COMPOSE[@]}" ps -a || true
		"${COMPOSE[@]}" logs --tail 30 || true
		fail "stack did not reach healthy state within ${TIMEOUT}s"
	fi
}

# ── 4. per-container /startup probes (the P4-T05 acceptance gate) ──────────
#
# Mike API containers: GET /startup on loopback must return 200 JSON.
# Third-party containers have their own health endpoints (compose already
# enforced them via --wait); we still probe the ones that expose HTTP.
# Worker/keepalive containers serve /startup via the P4-T05 HealthEndpoint.

probes_pass() {
	local svc probe
	local -a python_svcs=(
		api-gateway docker-proxy debug-trace knowledge-bank document-generator
		builder-agent outbox-inbox search-notification telegram-bot
		self-diagnostic calendar-service task-service analytics-service
		knowledge-graph code-review agent-planner
	)
	for svc in "${python_svcs[@]}"; do
		probe="${COMPOSE[@]} exec -T ${svc} curl -fsS http://127.0.0.1:8000/startup"
		if ! ${probe} >/dev/null 2>&1; then
			fail "service '${svc}' failed GET /startup"
		fi
	done
	log "all 16 mike/* python services answered /startup with 200"

	# Third-party liveness endpoints (caddy /health, n8n /healthz, registry).
	"${COMPOSE[@]}" exec -T caddy wget -q --no-check-certificate -O /dev/null https://127.0.0.1:8443/health || fail "caddy /health failed"
	"${COMPOSE[@]}" exec -T n8n wget -q -O /dev/null http://127.0.0.1:5678/healthz || fail "n8n /healthz failed"
	"${COMPOSE[@]}" exec -T registry wget -q -O /dev/null http://127.0.0.1:5000/v2/ || fail "registry /v2/ failed"
	log "caddy /health, n8n /healthz, registry /v2/ all answered"
}

# ── 5. registry smoke write (push a tag through the local registry) ────────
#
# §4.5's Docker Proxy allowlist pushes only to localhost:5000; verify the
# registry actually accepts a blob by pushing the base image tag to it.

registry_push_smoke() {
	log "registry push smoke (tag + push mike-base:local → localhost:5000/smoke)"
	docker tag mike-base:local localhost:5000/smoke:p4t05
	docker push localhost:5000/smoke:p4t05 >/dev/null
	docker rmi localhost:5000/smoke:p4t05 >/dev/null
	# The catalog must now contain the pushed repo.
	if "${COMPOSE[@]}" exec -T registry wget -q -O - http://127.0.0.1:5000/v2/_catalog 2>/dev/null | grep -q smoke; then
		log "registry round-trip verified (catalog contains 'smoke')"
	else
		fail "registry push succeeded but catalog does not list the repo"
	fi
}

# ── main ────────────────────────────────────────────────────────────────────

main() {
	bootstrap_registry
	if [[ "${SKIP_BUILD}" == "false" ]]; then
		build_images
	fi
	stack_up
	probes_pass
	registry_push_smoke
	log "SMOKE PASS — every container healthy; registry round-trip OK"
}

main
