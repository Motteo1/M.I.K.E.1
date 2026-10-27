#!/usr/bin/env bash
# ============================================================================
# M.I.K.E. — P5-T02 offline-mode drill (daemon host required)
# ============================================================================
#
# Task-board acceptance: "Offline mode full simulation — unplug NIC during
# test; core 4 features work."
#
# Run on a live stack (after `make smoke`, stack left running):
#
#     bash scripts/offline_drill.sh
#
# Phases:
#
#   EGRESS_CUT   make the host-level internet path unavailable (isolated
#                drill netns when available, else `docker network disconnect`
#                of the compose egress bridge from its sole egress-holder
#                container, caddy). The sandbox analogue of this drill is
#                tests/e2e/test_p5t02_offline_drill.py, which pins the same
#                raw-IP ConnectivityProbe offline via injectables.
#   CORE4        verify the four core features against the LIVE stack:
#                  chat                register+login → POST /api/v1/chat
#                                      (force_offline=true) → offline_mode
#                  email_queue         seed+approve draft → enqueue → outbox
#                                      worker defers (pending, attempts=0)
#                                      → email.defer audited
#                  knowledge_retrieve  POST /internal/kb/search with a real
#                                      HMAC service token minted inside the
#                                      knowledge-bank container (local
#                                      knowledge-net, no egress needed)
#                  tasks               TaskService create + list_due inside
#                                      the task-service container (SQL repo)
#   RECONNECT    RESTORE egress; wait one flush interval; require the queued
#                email to deliver (email.send=success audited, §4.7).
#   VERDICT      print the CORE4_PASS / core4_pass report. Exit 0 only if
#                all four core features passed AND delivery completed.
#
# Exit codes: 0 = core-4 + reconnect delivery all verified
#             1 = any check failed (report printed; egress RESTOREd)
#             2 = docker daemon or prerequisite missing (stack untouched)
#
# Application-layer half of this acceptance:
# tests/e2e/test_p5t02_offline_drill.py (runs green without a daemon).
# ============================================================================
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GATEWAY_SVC="api-gateway"
EGRESS_HOLDER="caddy"
EGRESS_NET_HINT="mike_egress"
PROBE_HOST="1.1.1.1"
DRILL_NS="mike-drill-offline"
DRILL_USER="p5t02-drill"
DRILL_PASSWORD="drill-offline-pass-123"  # secrets-scan: ok drill fixture credential, stack-local user
FLUSH_WAIT_S=60

COMPOSE=(docker compose -f "${REPO_ROOT}/docker-compose.yml")

# stderr: core4_* functions run inside command substitutions — stdout is
# captured, so logs must go to stderr or they silently vanish into variables.
log()  { printf '[offline-drill] %s\n' "$*" >&2; }
fail() { printf '[offline-drill] FAIL: %s\n' "$*" >&2; exit 1; }

declare -a CLEANUP_HOOKS=()
cleanup() {
	# RESTORE path: every mutation registers its inverse hook here so egress
	# is restored on success, failure, and interrupt alike.
	local hook
	for hook in "${CLEANUP_HOOKS[@]}"; do
		eval "${hook}" >/dev/null 2>&1 || true
	done
}
trap cleanup EXIT

# ── 0. prerequisites (exit 2; stack untouched) ──────────────────────────────

command -v docker >/dev/null 2>&1 || { echo "[offline-drill] docker CLI not found" >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "[offline-drill] docker daemon unreachable" >&2; exit 2; }

STACK_STATE="$("${COMPOSE[@]}" ps --services --filter "status=running" 2>/dev/null | sort)"
for svc in api-gateway knowledge-bank outbox-inbox task-service db caddy; do
	if ! grep -qx "${svc}" <<<"${STACK_STATE}"; then
		echo "[offline-drill] prerequisite: stack not running ('${svc}' down) — run make smoke first" >&2
		exit 2
	fi
done

# ── phase: EGRESS_CUT ───────────────────────────────────────────────────────

cut_egress() {
	# P5-T02 live fix (daemon-host rehearsal): cut egress at the container
	# level — detach every running stack container from its §1.2 NON-internal
	# network (frontend / search-net). With backend internal (compose fix),
	# that leaves only knowledge-net + sandbox (no NAT): the §2.3 raw-IP
	# probe is genuinely offline while the core-4 local flows keep working
	# by design. The earlier netns probe and the "egress-holder caddy"
	# fallback never blocked a stack container's egress path at all.
	local id net
	for id in $(docker ps --filter name=mike- --format '{{.ID}}'); do
		for net in $(docker inspect "${id}" --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}'); do
			case "${net}" in
				*frontend*|*search-net*)
					local cname netname
					cname="$(docker inspect "${id}" --format '{{.Name}}' | tr -d '/')"
					netname="$(docker inspect "${net}" --format '{{.Name}}')"
					# Tolerant: a container may have lost the network since the
					# last run (only containers still attached need a hook).
					if docker network disconnect "${netname}" "${cname}" 2>/dev/null; then
						CLEANUP_HOOKS+=("docker network connect ${netname} ${cname}")
						log "EGRESS_CUT detach ${cname} ⇠ ${netname}"
					fi
					;;
			esac
		done
	done
}

probe_must_be_offline() {
	local i
	for i in 1 2 3 4 5; do
		if ! docker exec -i "mike-${GATEWAY_SVC}" python -c \
			"import socket; socket.create_connection(('${PROBE_HOST}', 443), timeout=3)" \
			>/dev/null 2>&1; then
			log "probe ${PROBE_HOST}:443 unreachable while offline (attempt ${i})"
			return 0
		fi
		sleep 2
	done
	fail "probe ${PROBE_HOST}:443 still reachable — EGRESS_CUT ineffective"
}

# ── phase: CORE4 ────────────────────────────────────────────────────────────
# One authenticated session is created up front (register+login through the
# real gateway) and reused by the chat and email checks.

auth_headers() {
	# The drill session identity is passed in via argv — the account is real
	# stack state (register → login through the live gateway), not a template
	# string left to be substituted after the fact.
	docker exec -i "mike-${GATEWAY_SVC}" python - "$DRILL_USER" "$DRILL_PASSWORD" <<'PY'
import json, sys, urllib.request

base = "http://127.0.0.1:8000"
username, password = sys.argv[1], sys.argv[2]

def post(path, payload, token=None):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

try:
    post("/auth/register", {"username": username, "password": password})
except Exception:  # noqa: BLE001 - re-run tolerance: user may already exist
    pass
token = post("/auth/login", {"username": username, "password": password})["access_token"]
print(token)
PY
}

core4_chat() {
	local token
	token="$(auth_headers)" || return 1
	docker exec -i "mike-${GATEWAY_SVC}" python - "$token" <<'PY'
import json, sys, urllib.request

token = sys.argv[1]
req = urllib.request.Request(
    "http://127.0.0.1:8000/api/v1/chat",
    data=json.dumps({"message": "P5-T02 offline drill", "force_offline": True}).encode(),
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
)
with urllib.request.urlopen(req, timeout=10) as r:
    out = json.loads(r.read())
assert out.get("offline_mode") is True, "offline_mode must be flagged"
assert out.get("reply"), "chat must answer while offline"
print("chat OK (offline_mode=true)")
PY
}

core4_email_defer() {
	# Seed approval → approve over HTTP → enqueue via the real pipeline →
	# require the outbox worker to defer offline (pending, attempts=0) with
	# an email.defer audit row. All state lives in the stack's own DB.
	local token msg_id
	token="$(auth_headers)" || return 1
	msg_id="$(docker exec -i "mike-${GATEWAY_SVC}" python - "$token" "$DRILL_USER" <<'PY'
import json, sys, urllib.request, uuid
from datetime import UTC, datetime, timedelta

from mike_common.db import Base
from services.outbox_inbox.pipeline import enqueue_email
from services.runtime import _build_engine  # hardened engine from the stack DSN

token, username = sys.argv[1], sys.argv[2]
engine = _build_engine()

def api(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

approval_id = uuid.uuid4()
with engine.begin() as conn:
    # The approve endpoint only honors the ORIGINAL requester (§4.2), so
    # the approval must be seeded for the drill session's own user.
    user_table = Base.metadata.tables["user"]
    user_id = conn.execute(
        user_table.select()
        .with_only_columns(user_table.c.id)
        .where(user_table.c.username == username)
        .limit(1)
    ).fetchone()[0]
    conn.execute(
        Base.metadata.tables["approval_request"].insert().values(
            id=approval_id, requester=user_id, actor_service="api_gateway",
            action_type="send_email_whitelist", summary="P5-T02 drill draft",
            diff='{"to": "drill@example.com", "subject": "Drill"}',
            risk_level="low", risk_score=0.2, urgency_score=0.4, scope_score=0.1,
            tier=1, tier_reasoning="p5t02 drill", context_profile="email_send_trusted",
            expires_at=datetime.now(UTC) + timedelta(hours=24), mfa_required=False,
            status="pending", created_at=datetime.now(UTC),
        )
    )
api(f"/api/v1/approvals/{approval_id}/approve", {})
print(enqueue_email(
    engine, user_id=str(user_id), recipient="drill@example.com",
    subject="P5-T02 drill", body="queued offline", approval_id=str(approval_id),
))
PY
)" || return 1
	log "drill message enqueued (${msg_id}); waiting for the outbox worker to defer"

	local i defer_count pending
	for i in $(seq 1 12); do
		read -r defer_count pending attempts <<<"$(
			docker exec -i mike-db psql -U mike_app -d mike -t -A -F ' ' -c \
				"SELECT (SELECT count(*) FROM audit_log WHERE action='email.defer'), \
				        (SELECT count(*) FROM outbox_message WHERE id='${msg_id}' AND status='pending'), \
				        (SELECT coalesce(max(attempts),0) FROM outbox_message WHERE id='${msg_id}')" \
				2>/dev/null || echo "0 0 0"
		)"
		if [[ "${defer_count:-0}" -ge 1 && "${pending:-0}" -eq 1 && "${attempts:-0}" -eq 0 ]]; then
			log "email_queue OK (deferred, 0 attempts, email.defer audited)"
			echo "${msg_id}"
			return 0
		fi
		sleep 5
	done
	fail "outbox worker never deferred the drill message offline"
}

core4_kb_search() {
	# Mint a real HMAC service token inside the KB container from its mounted
	# §4.8 secret, then search the local Chroma (knowledge-net — no egress).
	docker exec -i mike-knowledge-bank python - <<'PY'
import json, urllib.request

from mike_common.security.service_tokens import ServiceTokenMinter

with open("/run/secrets/internal_service_hmac_key", encoding="utf-8") as f:
    minter = ServiceTokenMinter(secret=f.read().strip())
req = urllib.request.Request(
    "http://127.0.0.1:8000/internal/kb/search",
    data=json.dumps({"query": "offline drill retrieval", "k": 3}).encode(),
    headers={
        "Content-Type": "application/json",
        "X-Service-Token": minter.mint("offline_drill", "knowledge_bank"),
        "X-Service-Sender": "offline_drill",
        "X-Service-Audience": "knowledge_bank",
    },
)
with urllib.request.urlopen(req, timeout=15) as r:
    assert "hits" in json.loads(r.read())
print("knowledge_retrieve OK (local /internal/kb/search answered)")
PY
}

core4_tasks() {
	# TaskService keeps serving writes + reads over its local SQL repo while
	# the internet is down (Enhancement 2 — local-first tasks).
	docker exec -i mike-task-service python - <<'PY'
import uuid
from datetime import UTC, datetime, timedelta

from services.task_service.db_repo import SqlAlchemyTaskRepository
from services.task_service.service import TaskService
from services.runtime import _build_engine

svc = TaskService(repo=SqlAlchemyTaskRepository(_build_engine()))
user_id = uuid.uuid4()
task = svc.create(
    user_id=user_id, title="P5-T02 offline drill", priority=3,
    due_date=datetime.now(UTC) + timedelta(days=2),
)
surfaced = svc.list_due(user_id, now=datetime.now(UTC), within_days=3)
# Compare by id — SQL round-trips produce fresh dataclass instances.
assert task.id in {t.id for t in surfaced}, \
    "created task must surface in list_due while offline"
print("tasks OK (create + list_due over the SQL repo)")
PY
}

# ── phase: RECONNECT (+ observed flush) ─────────────────────────────────────

reconnect_and_flush() {
	local msg_id="$1"
	cleanup # runs registered RESTORE hooks (egress back)
	CLEANUP_HOOKS=()
	log "RECONNECT: egress RESTOREd"

	local i sent
	for i in $(seq 1 12); do
		sent="$(docker exec -i mike-db psql -U mike_app -d mike -t -A -c \
			"SELECT count(*) FROM outbox_message WHERE id='${msg_id}' AND status='sent'" \
			2>/dev/null || echo 0)"
		if [[ "${sent:-0}" -eq 1 ]]; then
			log "queued email delivered after reconnect (status=sent)"
			return 0
		fi
		sleep 5
	done
	fail "queued email did not deliver within ${FLUSH_WAIT_S}s of reconnect"
}

send_audit_must_be_success() {
	local rows
	rows="$(docker exec -i mike-db psql -U mike_app -d mike -t -A -c \
		"SELECT count(*) FROM audit_log WHERE action='email.send' AND result='success'" \
		2>/dev/null || echo 0)"
	[[ "${rows:-0}" -ge 1 ]] || fail "email.send=success never audited after delivery"
}

# ── phase: VERDICT ──────────────────────────────────────────────────────────

VERDICT_CORE4_PASS=false

core4_phase() {
	local chat_ok=false kb_ok=false tasks_ok=false msg_id=""

	# Capture-once: assigning inside the condition reads the function's rc
	# directly — never call core4_* twice (a second charge would double-enqueue).
	chat=$(core4_chat) && chat_ok=true || log "core4: chat FAILED"
	msg_id="$(core4_email_defer)" || log "core4: email_queue FAILED"
	# shellcheck disable=SC2181
	kb=$(core4_kb_search) && kb_ok=true || log "core4: knowledge_retrieve FAILED"
	tasks_out=$(core4_tasks) && tasks_ok=true || log "core4: tasks FAILED"

	local core4_pass=false
	if [[ "${chat_ok}" == true && -n "${msg_id}" && "${kb_ok}" == true && "${tasks_ok}" == true ]]; then
		core4_pass=true
	fi
	log "core4_pass status: chat=${chat_ok} email_queue=$([[ -n "${msg_id}" ]] && echo deferred || echo FAILED) knowledge_retrieve=${kb_ok} tasks=${tasks_ok}"
	# Single stdout line 'PASS|msg_id': the function runs in a command
	# substitution, so a variable cannot carry the verdict to the parent.
	printf '%s\n' "${core4_pass}|${msg_id}"
}

report() {
	log "CORE4_PASS=${VERDICT_CORE4_PASS}"
	if [[ "${VERDICT_CORE4_PASS}" != true ]]; then
		fail "core-4 acceptance not met (see core4_pass status above)"
	fi
	log "ALL CORE-4 FEATURES VERIFIED OFFLINE; delivery completed after reconnect"
	log "P5-T02 offline drill PASS"
}

# ── main ────────────────────────────────────────────────────────────────────

main() {
	log "phase EGRESS_CUT"
	cut_egress
	probe_must_be_offline

	log "phase CORE4"
	local core4_out msg_id
	core4_out="$(core4_phase)"
	VERDICT_CORE4_PASS="${core4_out%%|*}"
	msg_id="${core4_out#*|}"

	log "phase RECONNECT"
	if [[ -z "${msg_id}" ]]; then
		cleanup
		fail "no queued message to observe after reconnect — core-4 already failed"
	fi
	reconnect_and_flush "${msg_id}"
	send_audit_must_be_success

	log "phase VERDICT"
	report
}

main
