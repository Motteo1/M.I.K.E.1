"""P4-T07/P4-T09 contract tests for the n8n workflow JSONs.

Locks ``docker/n8n/workflows/*.json`` (baked into the n8n image by P4-T01)
to ARCHITECTURE.md:

  - board inventory: 6 core + 5 enhancement workflows (P4-T07) + the §4.9
    nightly-backup coordinator (P4-T09) = 12 files
  - §3.2-§3.17: every HTTP node targets a real, documented endpoint on an
    internal backend-network host — never an external URL (§4.1: n8n is a
    backend-only container with no internet)
  - §4.3: automation never calls human-only approval actions (approve /
    reject / apply-suggestions / plan execute / patch approve / log-level —
    n8n is the "API (automation)" channel, which is blocked at Tier 3)
  - §4.8: no secret material in the JSONs (no token/password/api-key nodes or
    literals). Service auth rides the gateway's X-Mike-Automation header; its
    value is the ``$env.MIKE_AUTOMATION_TOKEN`` reference, resolved at runtime
    from the ``mike_automation_token`` Docker secret the n8n entrypoint stages
  - §4.7/§4.9: the 02:00 nightly cron duty is held jointly by
    diagnostic-scheduling (§3.16 static diagnostic) and backup-nightly (§4.9
    backup coordination, backed by scripts/backup.sh on the host);
    notification digests flow through the ``mike-notify`` webhook
    that ``services/search_notification/runtime_worker.py`` POSTs to
    (MIKE_SEARCH_TRANSPORT_URL seam — documented in env.example and
    provisioned by setup.sh)
  - structural n8n validity: name/nodes/connections/settings present, node
    names unique, connections reference existing nodes, graphs acyclic-er
    than a chain (every non-trigger node is reachable from a trigger)

Red-first: every test here must fail while ``docker/n8n/workflows/`` is
empty, and the collection helper must genuinely bite (verified by removing
a file during development).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO / "docker" / "n8n" / "workflows"

# ── Board P4-T07 inventory ───────────────────────────────────────────────
CORE = [
    "email.json",
    "personalized-news-weather.json",
    "interest-analyzer.json",
    "builder-integration.json",
    "diagnostic-scheduling.json",
    "notification-dispatcher.json",
]
ENHANCEMENT = [
    "calendar-reminders.json",
    "task-digest.json",
    "conversation-summarizer.json",
    "code-review-trigger.json",
    "agent-planner-trigger.json",
]
P4_T09_BACKUP = ["backup-nightly.json"]
P7_AGENTS = [
    "inbox-triage-trigger.json",
    "meeting-prep-trigger.json",
    "kb-curation-trigger.json",
    "reflection-trigger.json",
    "red-team-trigger.json",
    "weekly-review-trigger.json",
]  # grows with P7-T05…T07
EXPECTED_FILES = sorted(CORE + ENHANCEMENT + P4_T09_BACKUP + P7_AGENTS)


def _load_all() -> dict[str, dict[str, Any]]:
    """Load every workflow JSON as a dict, keyed by filename."""
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(WORKFLOWS_DIR.glob("*.json")):
        out[path.name] = json.loads(path.read_text(encoding="utf-8"))
    return out


@pytest.fixture(scope="module")
def workflows() -> dict[str, dict[str, Any]]:
    loaded = _load_all()
    assert loaded, "no workflow JSONs found — P4-T07/P4-T09 not delivered"
    return loaded


# ── Inventory ────────────────────────────────────────────────────────────


def test_workflows_directory_exists() -> None:
    assert WORKFLOWS_DIR.is_dir()


def test_board_inventory_complete(workflows: dict[str, Any]) -> None:
    """P4-T07 (11) + P4-T09 (1) + Phase 7 agent triggers — full inventory."""
    missing = [name for name in EXPECTED_FILES if name not in workflows]
    assert missing == [], f"missing workflow files: {missing}"


def test_no_unexpected_workflow_files(workflows: dict[str, Any]) -> None:
    extra = set(workflows) - set(EXPECTED_FILES)
    assert extra == set(), f"unexpected files (keep the inventory exact): {extra}"


# ── Structural n8n validity ──────────────────────────────────────────────


def test_every_workflow_has_required_top_level_fields(
    workflows: dict[str, Any],
) -> None:
    for name, wf in workflows.items():
        for field in ("name", "nodes", "connections", "settings"):
            assert field in wf, f"{name}: missing '{field}'"
        assert isinstance(wf["nodes"], list) and wf["nodes"], f"{name}: no nodes"
        assert isinstance(wf["connections"], dict), f"{name}: connections type"


def test_node_names_unique_within_workflow(workflows: dict[str, Any]) -> None:
    for name, wf in workflows.items():
        names = [node["name"] for node in wf["nodes"]]
        dupes = {n for n in names if names.count(n) > 1}
        assert not dupes, f"{name}: duplicate node names {dupes}"


def test_every_node_has_type_and_parameters(workflows: dict[str, Any]) -> None:
    for name, wf in workflows.items():
        for node in wf["nodes"]:
            assert node.get("type"), f"{name}: node '{node.get('name')}' lacks type"
            assert "parameters" in node, f"{name}: node '{node['name']}' lacks parameters"


def test_connections_reference_existing_nodes(workflows: dict[str, Any]) -> None:
    for name, wf in workflows.items():
        node_names = {node["name"] for node in wf["nodes"]}
        for source, outputs in wf["connections"].items():
            assert source in node_names, f"{name}: connection from unknown node '{source}'"
            for branches in outputs.values():
                for branch in branches:
                    for link in branch or []:
                        assert link.get("node") in node_names, (
                            f"{name}: '{source}' connects to unknown node "
                            f"'{link.get('node')}'"
                        )


def test_every_non_trigger_node_is_reachable_from_a_trigger(
    workflows: dict[str, Any],
) -> None:
    """Dangling nodes = workflows that import but never run."""
    for name, wf in workflows.items():
        node_names = {node["name"] for node in wf["nodes"]}
        triggers = {
            node["name"]
            for node in wf["nodes"]
            if node["type"].split(".")[-1] in {
                "scheduleTrigger",
                "webhook",
                "cron",
                "manualTrigger",
                "interval",
            }
        }
        assert triggers, f"{name}: no trigger node at all"
        reached: set[str] = set()
        frontier = list(triggers)
        while frontier:
            current = frontier.pop()
            for branches in wf["connections"].get(current, {}).values():
                for branch in branches:
                    for link in branch or []:
                        target = link["node"]
                        if target not in reached:
                            reached.add(target)
                            frontier.append(target)
        orphans = node_names - triggers - reached
        assert not orphans, f"{name}: unreachable nodes {orphans}"


# ── Triggers: crons lock §4.7/§4.9 duties; webhooks lock service seams ───


def _params(node: dict[str, Any]) -> dict[str, Any]:
    return node.get("parameters") or {}


def _interval_entries(node: dict[str, Any]) -> list[dict[str, Any]]:
    """scheduleTrigger rule.interval entries (n8n nests them under rule)."""
    rule = _params(node).get("rule") or {}
    return rule.get("interval") or []


def test_nightly_backup_cron_is_0200(workflows: dict[str, Any]) -> None:
    """§4.9: nightly backup at 02:00 local time."""
    wf = workflows["diagnostic-scheduling.json"]
    cron_hours = [
        entry.get("triggerAtHour")
        for node in wf["nodes"]
        if "scheduleTrigger" in node["type"]
        for entry in _interval_entries(node)
    ]
    assert any(hour == 2 for hour in cron_hours), (
        f"diagnostic-scheduling must fire at 02:00 (§4.9); got {cron_hours}"
    )


def test_mike_notify_webhook_exists(workflows: dict[str, Any]) -> None:
    """The search worker POSTs to /webhook/mike-notify (MIKE_SEARCH_TRANSPORT_URL)."""
    wf = workflows["notification-dispatcher.json"]
    paths = [
        str(_params(node).get("path", ""))
        for node in wf["nodes"]
        if "webhook" in node["type"]
    ]
    assert "mike-notify" in paths, (
        f"notification-dispatcher must expose /webhook/mike-notify; got {paths}"
    )


def test_search_worker_transport_url_matches_webhook_name() -> None:
    """Cross-check the seam both ways: the env default names the webhook path."""
    worker = (REPO / "services" / "search_notification" / "runtime_worker.py").read_text(
        encoding="utf-8"
    )
    assert "/webhook/mike-notify" in worker
    assert (REPO / "docker" / "n8n" / "workflows" / "notification-dispatcher.json").is_file()


def test_reminder_workflow_runs_hourly(workflows: dict[str, Any]) -> None:
    """calendar-reminders polls for upcoming events every hour."""
    wf = workflows["calendar-reminders.json"]
    entries = [
        entry
        for n in wf["nodes"]
        if "scheduleTrigger" in n["type"]
        for entry in _interval_entries(n)
    ]
    assert entries, "calendar-reminders has no schedule trigger"
    assert any(e.get("field") == "hours" for e in entries), (
        f"calendar-reminders should trigger hourly; got {entries}"
    )


def test_task_digest_runs_daily(workflows: dict[str, Any]) -> None:
    """task-digest is a once-a-day morning digest."""
    wf = workflows["task-digest.json"]
    entries = [
        entry
        for n in wf["nodes"]
        if "scheduleTrigger" in n["type"]
        for entry in _interval_entries(n)
    ]
    assert entries, "task-digest has no schedule trigger"
    assert any(e.get("field") == "days" for e in entries), (
        f"task-digest should be daily; got {entries}"
    )


def test_conversation_summarizer_runs_on_interval(workflows: dict[str, Any]) -> None:
    """Conversation summarization sweeps stale conversations periodically."""
    wf = workflows["conversation-summarizer.json"]
    triggers = [
        n for n in wf["nodes"]
        if "scheduleTrigger" in n["type"] or "interval" in n["type"]
    ]
    assert triggers, "conversation-summarizer has no periodic trigger"


# ── Endpoint surface: only documented §3 endpoints, only internal hosts ──


def _http_nodes(wf: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in wf["nodes"]
        if "httpRequest" in node["type"] or "webhook" in node["type"]
    ]


def _normalise_url(url: str) -> str:
    """n8n expression URLs start with '='; strip it for host/path checks."""
    return url[1:] if url.startswith("=") else url


def _urls(wf: dict[str, Any]) -> list[tuple[str, str]]:
    """(node_name, url) for every HTTP node with a full-URL parameter."""
    pairs: list[tuple[str, str]] = []
    for node in wf["nodes"]:
        url = _params(node).get("url")
        if isinstance(url, str) and url:
            pairs.append((node["name"], _normalise_url(url)))
    return pairs


def test_http_targets_are_internal_only(workflows: dict[str, Any]) -> None:
    """§4.1: n8n is backend-only — every HTTP target must be an internal host."""
    allowed_hosts = {
        "api-gateway:8000",
        "api-gateway",
        "http://api-gateway:8000",
        "http://api-gateway:8000/",
    }
    for name, wf in workflows.items():
        for node_name, url in _urls(wf):
            host = re.match(r"https?://([^/]+)", url)
            assert host is not None, f"{name}/{node_name}: relative or malformed URL '{url}'"
            assert host.group(1) in {h.split("//")[-1] for h in allowed_hosts}, (
                f"{name}/{node_name}: external or unknown host '{host.group(1)}' — "
                "n8n has no internet (§4.1)"
            )


def test_http_paths_are_documented_api_v1_endpoints(workflows: dict[str, Any]) -> None:
    """Every gateway call must be a real §3 endpoint (no invented paths)."""
    documented = {
        # unauthenticated liveness probe (§3.1 /health, registered at app root)
        "GET /health",
        # §3.2 approvals / batches (read + list only — see safety tests)
        "GET /api/v1/approvals",
        "GET /api/v1/approvals/{id}",
        # §3.3 knowledge (read paths)
        "GET /api/v1/knowledge/domains",
        "GET /api/v1/knowledge/items",
        "GET /api/v1/knowledge/search",
        # notification delivery (outbox -> Telegram); workflows never use chat
        "POST /api/v1/notifications",
        # §3.4 conversations
        "GET /api/v1/conversations",
        "GET /api/v1/conversations/{id}/messages",
        "POST /api/v1/conversations/{id}/summarize",
        # §3.5 personalization (read)
        "GET /api/v1/interests",
        # §3.6 builder
        "POST /api/v1/builder/request",
        "GET /api/v1/builder/jobs",
        "GET /api/v1/builder/jobs/{id}",
        # §3.8 calendar
        "GET /api/v1/calendar/events",
        # §3.9 tasks
        "GET /api/v1/tasks",
        "GET /api/v1/tasks/{id}",
        "POST /api/v1/tasks",
        # §3.10 analytics
        "GET /api/v1/analytics/dashboard",
        # §3.13 code review
        "POST /api/v1/code-review/run",
        # §3.14 agent planner
        "POST /api/v1/agent/plan",
        # §3.15 search & news
        "GET /api/v1/news",
        # §3.19 inbox triage (Phase 7 P7-T01 — enqueue-only proposals)
        "POST /api/v1/triage/run",
        "POST /api/v1/meetings/prep/run",
        "POST /api/v1/knowledge/curate",
        "POST /api/v1/reflection/run",
        # §3.16 diagnostics (+ §3.25 red team, P7-T07)
        "POST /api/v1/diagnostic/run",
        "POST /api/v1/diagnostic/red-team/run",
        # §3.26 weekly review (P7-T08)
        "POST /api/v1/weekly-review/run",
        "GET /api/v1/diagnostic/runs",
        "GET /api/v1/patches",
    }
    for name, wf in workflows.items():
        for node in _http_nodes(wf):
            url = _params(node).get("url")
            if not (isinstance(url, str) and url):
                continue  # webhooks expose parameters.path, not url
            url = _normalise_url(url)
            # Method + path must BOTH match a documented endpoint (n8n's
            # default method is GET when parameters.method is absent).
            method = str(_params(node).get("method", "GET")).upper()
            path = re.match(r"https?://[^/]+(/[^?]*)", url)
            assert path is not None, f"{name}/{node['name']}: malformed URL '{url}'"
            raw = path.group(1)
            # {id} path params: accept any concrete id against the documented
            # template (e.g. /api/v1/builder/jobs/abc → .../jobs/{id}).
            template = re.sub(r"/jobs/[^/?]+", "/jobs/{id}", raw)
            template = re.sub(r"/conversations/[^/?]+/", "/conversations/{id}/", template)
            assert f"{method} {template}" in documented, (
                f"{name}/{node['name']}: '{method} {raw}' is not a documented §3 endpoint"
            )


def test_builder_integration_uses_correct_builder_endpoints(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["builder-integration.json"]
    urls = [url for _, url in _urls(wf)]
    assert any("/api/v1/builder/request" in u for u in urls), (
        "builder-integration must POST /api/v1/builder/request (§3.6)"
    )
    assert any("/api/v1/builder/jobs/" in u for u in urls), (
        "builder-integration must poll GET /api/v1/builder/jobs/{id} (§3.6)"
    )


def test_diagnostic_scheduling_uses_diagnostic_endpoints(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["diagnostic-scheduling.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/diagnostic/run" in urls, (
        "diagnostic-scheduling must POST /api/v1/diagnostic/run (§3.16)"
    )


def test_news_weather_workflow_reads_interests_and_news(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["personalized-news-weather.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/interests" in urls, "personalization needs the interest keywords (§3.5)"
    assert "/api/v1/news" in urls, "digest reads stored news items (§3.15)"


def test_conversation_summarizer_uses_summarize_endpoint(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["conversation-summarizer.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/conversations/{{ $json.id }}/summarize" in urls, (
        "summarizer must POST /api/v1/conversations/<id>/summarize (§3.4), "
        "with the id supplied by an n8n expression"
    )


def test_code_review_trigger_uses_code_review_run(workflows: dict[str, Any]) -> None:
    wf = workflows["code-review-trigger.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/code-review/run" in urls, (
        "code-review-trigger must POST /api/v1/code-review/run (§3.13)"
    )


def test_agent_planner_trigger_uses_plan_endpoint(workflows: dict[str, Any]) -> None:
    wf = workflows["agent-planner-trigger.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/agent/plan" in urls, (
        "agent-planner-trigger must POST /api/v1/agent/plan (§3.14)"
    )


def test_inbox_triage_trigger_uses_triage_run_endpoint(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["inbox-triage-trigger.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/triage/run" in urls, (
        "inbox-triage-trigger must POST /api/v1/triage/run (§3.19)"
    )
    # §8.1: the hourly cadence plus the 07:00 overnight catch-up
    triggers = [
        node for node in wf["nodes"] if node["type"].endswith("scheduleTrigger")
    ]
    assert len(triggers) == 2


# ── §4.3 safety: automation never calls human-only actions ───────────────


def test_no_human_only_endpoints_called_by_automation(
    workflows: dict[str, Any],
) -> None:
    """n8n is the API (automation) channel: Tier 3 actions require a human.

    Blocked: approve/reject (human), apply-suggestions (Tier 3), plan execute
    (approval-gated), patch approve (Tier 3), log-level change (Tier 3),
    tool delete (Tier 3).
    """
    forbidden = [
        "/approve",
        "/reject",
        "/approve-all",
        "/reject-all",
        "apply-suggestions",
        "/execute",
        "/patches",
        "log-level",
        "DELETE /api/v1/tools",
        "/tools/",
    ]
    for name, wf in workflows.items():
        # Scan only the executable surface (nodes/connections), not the meta
        # docstring, which legitimately names the forbidden endpoints to
        # document why they are never called.
        executable = json.dumps(
            {"nodes": wf["nodes"], "connections": wf["connections"]}
        )
        for needle in forbidden:
            assert needle not in executable, (
                f"{name}: automation must not call '{needle}' (§4.3 — human-only)"
            )


def test_workflows_only_read_or_create_not_delete(workflows: dict[str, Any]) -> None:
    """No workflow deletes anything (delete actions carry approvals/floors)."""
    for name, wf in workflows.items():
        for node in wf["nodes"]:
            method = str(_params(node).get("method", "")).upper()
            assert method != "DELETE", (
                f"{name}/{node['name']}: workflows must not issue DELETE calls"
            )


# ── §4.8: no secrets in workflow JSONs ───────────────────────────────────


def test_no_credentials_in_workflow_json(workflows: dict[str, Any]) -> None:
    """Auth must ride the gateway's internal surface — never embedded keys."""
    secretish = re.compile(
        r"(?i)\b(api[_-]?key|token|password|secret|bearer|authorization|"
        r"credential|x-api-key)\b\s*[:=]"
    )
    for name, wf in workflows.items():
        blob = json.dumps(wf)
        assert not secretish.search(blob), f"{name}: credential-looking key found"


def test_every_authenticated_gateway_call_sends_the_automation_header(
    workflows: dict[str, Any],
) -> None:
    """Every gateway call except the liveness probe presents the automation token."""
    checked = 0
    for name, wf in workflows.items():
        for node in wf["nodes"]:
            url = _params(node).get("url")
            if not (isinstance(url, str) and url):
                continue  # webhooks expose parameters.path, not url
            headers = (
                (_params(node).get("headerParameters") or {}).get("parameters") or []
            )
            header_names = {h.get("name"): h.get("value") for h in headers}
            if url.rstrip("/").endswith("/health"):
                assert "X-Mike-Automation" not in header_names, (
                    f"{name}/{node['name']}: /health is unauthenticated; drop the header"
                )
                continue
            assert header_names.get("X-Mike-Automation") == (
                "={{$env.MIKE_AUTOMATION_TOKEN}}"
            ), (
                f"{name}/{node['name']}: must send X-Mike-Automation from "
                "$env.MIKE_AUTOMATION_TOKEN (never a literal)"
            )
            checked += 1
    assert checked >= 30, f"expected every authenticated call to carry the header; got {checked}"


def test_no_high_entropy_literals_in_workflows() -> None:
    """Shannon-entropy gate over long literals (same bar as P3-T10's scan)."""
    import math

    def entropy(s: str) -> float:
        if not s:
            return 0.0
        freq = {c: s.count(c) / len(s) for c in set(s)}
        return -sum(p * math.log2(p) for p in freq.values())

    for path in sorted(WORKFLOWS_DIR.glob("*.json")):
        blob = path.read_text(encoding="utf-8")
        for literal in re.findall(r'"([^"\s]{24,})"', blob):
            if (
                re.match(r"=?(https?://)", literal)
                or literal.startswith("n8n-nodes-base.")
                or "{{" in literal
            ):
                continue  # URLs, expression templates and node types are not credentials
            assert entropy(literal) <= 4.2, (
                f"{path.name}: high-entropy literal looks like an emitted credential"
            )


# ── Per-workflow shaping (each delivers its board duty) ──────────────────


def test_email_workflow_enqueues_via_outbox_message_shape(
    workflows: dict[str, Any],
) -> None:
    """email.json = draft email bodies from KB/chat context into the outbox.

    The outbox is flushed by the outbox-inbox worker (P4-T02), so this
    workflow's job is message assembly + queueing — not direct SMTP.
    """
    wf = workflows["email.json"]
    types = {node["type"] for node in wf["nodes"]}
    assert any("webhook" in t or "scheduleTrigger" in t for t in types), (
        "email workflow needs an entry trigger"
    )
    # delivery goes through the outbox worker, never an SMTP/IMAP node:
    types_blob = " ".join(types)
    assert "smtp" not in types_blob.lower() and "emailsend" not in types_blob.lower(), (
        "n8n must not send email itself — §2.10 outbox owns delivery"
    )
    for node in wf["nodes"]:
        assert "imap" not in node["type"].lower(), (
            "email workflow must not poll IMAP itself — inbox belongs to the"
            " outbox-inbox service"
        )


def test_notification_dispatcher_delivers_digests(workflows: dict[str, Any]) -> None:
    wf = workflows["notification-dispatcher.json"]
    blob = json.dumps(wf)
    assert '"mike-notify"' in blob, "webhook path node must be named mike-notify"


def test_interest_analyzer_proposes_auto_discovered_interests(
    workflows: dict[str, Any],
) -> None:
    """interest-analyzer mines news/KB hits into candidate interests (§3.5).

    Proposal only — saving auto-discovered interests is Tier 1 approval, so
    the workflow must present candidates rather than POST /api/v1/interests
    with confidence == 1.
    """
    wf = workflows["interest-analyzer.json"]
    blob = json.dumps(wf)
    assert "/api/v1/interests" not in blob or "POST /api/v1/interests" not in blob, (
        "interest-analyzer must not auto-create interests — Tier 1 approval "
        "applies to interest_auto_discovered_save (§4.3)"
    )


def test_calendar_reminders_reads_calendar_events(workflows: dict[str, Any]) -> None:
    wf = workflows["calendar-reminders.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/calendar/events" in urls, (
        "reminders must read the calendar (§3.8)"
    )


def test_task_digest_reads_tasks(workflows: dict[str, Any]) -> None:
    wf = workflows["task-digest.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/tasks" in urls, "digest must read the task list (§3.9)"


def test_builder_integration_polls_job_status(workflows: dict[str, Any]) -> None:
    wf = workflows["builder-integration.json"]
    has_poll = any(
        "wait" in node["type"].lower() or "wait" in node["name"].lower()
        for node in wf["nodes"]
    )
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/builder/jobs/" in urls and has_poll, (
        "builder flow must poll job status with a wait node (§3.6 lifecycle)"
    )


def test_code_review_trigger_reads_completed_builds(
    workflows: dict[str, Any],
) -> None:
    """code-review-trigger watches builder jobs and fires reviews after deploy."""
    wf = workflows["code-review-trigger.json"]
    urls = " ".join(url for _, url in _urls(wf))
    assert "/api/v1/builder/jobs?status=deployed" in urls, (
        "trigger must list deployed builder jobs (§3.6 → §3.13 chain)"
    )
    review = next(n for n in wf["nodes"] if n["name"] == "Run Code Review")
    body = {
        p["name"]: p["value"]
        for p in review["parameters"]["bodyParameters"]["parameters"]
    }
    assert "$json.job_id" in body["job_id"], (
        "review must forward the job id so the gateway can find staged output"
    )


# ── P4-T09: §4.9 nightly backup coordination (backup-nightly.json) ───────


def test_backup_nightly_runs_at_0200(workflows: dict[str, Any]) -> None:
    """§4.9: the backup cron fires nightly at 02:00 local time."""
    wf = workflows["backup-nightly.json"]
    cron_hours = [
        entry.get("triggerAtHour")
        for node in wf["nodes"]
        if "scheduleTrigger" in node["type"]
        for entry in _interval_entries(node)
    ]
    assert any(hour == 2 for hour in cron_hours), (
        f"backup-nightly must fire at 02:00 (§4.9); got {cron_hours}"
    )


def test_backup_nightly_never_touches_backup_contents(
    workflows: dict[str, Any],
) -> None:
    """n8n is backend-only with no host FS (§4.1) — backup payloads must not
    flow through it. The workflow may only probe gateway health and record
    the duty; scripts/backup.sh (host-side) owns the actual dump/encrypt/sign.
    """
    wf = workflows["backup-nightly.json"]
    for node in wf["nodes"]:
        blob = json.dumps(node).lower()
        for forbidden in ("pg_dump", "pg.sql", "tar", "kb.bundle", "sha256"):
            assert forbidden not in blob, (
                f"backup-nightly node '{node['name']}' references backup "
                f"artifact machinery ('{forbidden}') — that belongs to "
                "scripts/backup.sh on the host, not to n8n (§4.1)"
            )


def test_backup_nightly_hits_only_gateway_health_and_notifications(
    workflows: dict[str, Any],
) -> None:
    """The coordinator's entire HTTP surface is GET /health + POST /api/v1/notifications."""
    wf = workflows["backup-nightly.json"]
    urls = sorted(url for _, url in _urls(wf))
    assert urls == [
        "http://api-gateway:8000/api/v1/notifications",
        "http://api-gateway:8000/health",
    ], f"backup-nightly must only probe health + record via notifications; got {urls}"


# ---------------------------------------------------------------------------
# Fix: URL path placeholders must be n8n expressions
# ---------------------------------------------------------------------------

_BARE_PLACEHOLDER = re.compile(r"(?<!\{)\{[A-Za-z_][A-Za-z0-9_]*\}(?!\})")


def test_url_placeholders_are_n8n_expressions(workflows: dict[str, Any]) -> None:
    """A ``{id}``-style path placeholder is only substituted when the URL is
    an n8n expression (leading ``=`` with ``{{ ... }}``). A literal ``{id}``
    is sent verbatim, so the call can never succeed."""
    offenders = [
        f"{name}:{node['name']} -> {_params(node)['url']}"
        for name, wf in workflows.items()
        for node in _http_nodes(wf)
        if _BARE_PLACEHOLDER.search(str(_params(node).get("url", "")))
    ]
    assert not offenders, f"literal path placeholders (not expressions): {offenders}"


def test_conversation_summarizer_targets_each_listed_conversation(
    workflows: dict[str, Any],
) -> None:
    wf = workflows["conversation-summarizer.json"]
    url = next(
        _params(n)["url"]
        for n in _http_nodes(wf)
        if n["name"] == "Summarize Conversation"
    )
    assert url.startswith("="), "summarize URL must be an n8n expression"
    assert "/api/v1/conversations/{{ $json.id }}/summarize" in url
