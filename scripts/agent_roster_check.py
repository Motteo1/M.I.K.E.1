#!/usr/bin/env python3
"""Cross-check the runtime agent roster against the implemented stack.

Answers one question: are the earlier agents (Phases 1-6) and the Phase 7
agents (ARCHITECTURE.md §8.1-§8.8) in sync with the code — and are there
clashes or gaps between them?

What is checked for every agent:

- its ``mike.<id>`` identifier appears in the package that hosts it;
- every table the roster gives it exists as a model (or a documented view);
- a test package exists under ``tests/``;
- every gateway endpoint the roster/spec documents is mounted, with the same
  method and path;
- its n8n trigger file exists and posts to one of its own endpoints, or it is
  on-demand only by design.

Cross-agent checks:

- two routers declaring the same method + path (one silently shadows the
  other at runtime);
- two agents claiming the same table;
- n8n HTTP nodes that target a path no service implements;
- n8n HTTP nodes that call a JWT-protected endpoint with no credential at all
  (they can only ever get a 401);
- ``action_type`` values used by an agent but missing from
  ``DEFAULT_FLOOR_RULES`` (an unfenced action falls back to the engine default).

Usage:
    python scripts/agent_roster_check.py            # report, exit 1 on failure
    python scripts/agent_roster_check.py --quiet    # only failures
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATEWAY = REPO / "services" / "api_gateway"
ROUTERS = GATEWAY / "routers"
MODELS = REPO / "services" / "shared" / "mike_common" / "db" / "models"
WORKFLOWS = REPO / "docker" / "n8n" / "workflows"
ALEMBIC = REPO / "alembic" / "versions"
TESTS = REPO / "tests"


@dataclass(frozen=True)
class Agent:
    """One roster row: where it lives, what it owns, how it is reached."""

    name: str
    identifier: str
    package: str
    tables: tuple[str, ...]
    test_dir: str
    routes: tuple[tuple[str, str], ...] = ()
    workflow: str | None = None
    on_demand_only: bool = False
    phase: str = "7"


PHASE7: tuple[Agent, ...] = (
    Agent(
        name="inbox triage",
        identifier="mike.inbox_triage",
        package="outbox_inbox",
        tables=("triage_batch",),
        test_dir="inbox_triage",
        routes=(("POST", "/api/v1/triage/run"),),
        workflow="inbox-triage-trigger.json",
    ),
    Agent(
        name="meeting prep",
        identifier="mike.meeting_prep",
        package="calendar_service",
        tables=("meeting_brief",),
        test_dir="meeting_prep",
        routes=(
            ("POST", "/api/v1/meetings/{event_id}/brief"),
            ("POST", "/api/v1/meetings/prep/run"),
        ),
        workflow="meeting-prep-trigger.json",
    ),
    Agent(
        name="knowledge curator",
        identifier="mike.kb_curator",
        package="knowledge_bank",
        tables=("kb_curation_run",),
        test_dir="kb_curator",
        routes=(("POST", "/api/v1/knowledge/curate"),),
        workflow="kb-curation-trigger.json",
    ),
    Agent(
        name="reflection",
        identifier="mike.reflection",
        package="analytics_service",
        tables=("journal_entry",),
        test_dir="reflection",
        routes=(
            ("POST", "/api/v1/reflection/run"),
            ("GET", "/api/v1/reflection/entries"),
        ),
        workflow="reflection-trigger.json",
    ),
    Agent(
        name="research",
        identifier="mike.research",
        package="research",
        tables=("research_session",),
        test_dir="research",
        routes=(
            ("POST", "/api/v1/research"),
            ("GET", "/api/v1/research/sessions"),
        ),
        on_demand_only=True,
    ),
    Agent(
        name="decision support",
        identifier="mike.decision_support",
        package="decision_support",
        tables=("decision_session",),
        test_dir="decision_support",
        routes=(
            ("POST", "/api/v1/decisions"),
            ("GET", "/api/v1/decisions/sessions"),
        ),
        on_demand_only=True,
    ),
    Agent(
        name="red team",
        identifier="mike.red_team",
        package="self_diagnostic",
        tables=("red_team_run",),
        test_dir="red_team",
        routes=(("POST", "/api/v1/diagnostic/red-team/run"),),
        workflow="red-team-trigger.json",
    ),
    Agent(
        name="weekly review",
        identifier="mike.weekly_review",
        package="weekly_review",
        tables=("weekly_review",),
        test_dir="weekly_review",
        routes=(
            ("POST", "/api/v1/weekly-review/run"),
            ("GET", "/api/v1/weekly-review/reviews"),
        ),
        workflow="weekly-review-trigger.json",
    ),
)

# The agents that shipped before Phase 7. Their endpoints are documented in
# ARCHITECTURE.md §2/§3, so a missing route is a gap, not "not applicable".
EARLIER: tuple[Agent, ...] = (
    Agent(
        name="agent planner",
        identifier="",  # pre-Phase-7 agents never adopted the mike.* convention
        package="agent_planner",
        tables=("agent_plan",),
        test_dir="agent_planner",
        routes=(("POST", "/api/v1/agent/plan"),),
        workflow="agent-planner-trigger.json",
        phase="1-6",
    ),
    Agent(
        name="builder",
        identifier="",
        package="builder_agent",
        tables=("builder_job",),
        test_dir="builder_agent",
        routes=(
            ("POST", "/api/v1/builder/request"),
            ("GET", "/api/v1/builder/jobs/{id}"),
        ),
        workflow="builder-integration.json",
        phase="1-6",
    ),
    Agent(
        name="code review",
        identifier="",
        package="code_review",
        tables=("code_review",),
        test_dir="code_review",
        routes=(("POST", "/api/v1/code-review/run"),),
        workflow="code-review-trigger.json",
        phase="1-6",
    ),
    Agent(
        name="self diagnostic",
        identifier="",
        package="self_diagnostic",
        tables=("diagnostic_run",),
        test_dir="self_diagnostic",
        routes=(("POST", "/api/v1/diagnostic/run"),),
        workflow="diagnostic-scheduling.json",
        phase="1-6",
    ),
)


# ── static readers ───────────────────────────────────────────────────────────

_ROUTER_DECL = re.compile(r"(\w+)\s*=\s*APIRouter\((.*?)\n\)", re.S)
_PREFIX = re.compile(r'prefix\s*=\s*"([^"]*)"')
_DECORATOR = re.compile(r'@(\w+)\.(get|post|put|patch|delete)\(\s*"([^"]*)"')


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _canonical(path: str) -> str:
    """Normalise path parameters so ``{job_id}`` and ``{id}`` compare equal."""
    return re.sub(r"\{[^/}]+\}", "{id}", path)


def gateway_routes() -> dict[tuple[str, str], tuple[str, bool]]:
    """(METHOD, full path) -> (declaring router module, requires a credential)."""
    main_source = _read(GATEWAY / "main.py")
    mounted = set(re.findall(r"app\.include_router\((\w+)\)", main_source))
    # `from .routers.x import batch_router as batches_router` maps the mounted
    # alias back to the variable the file actually decorates.
    aliases = dict(re.findall(r"from \.routers\.\w+ import (\w+) as (\w+)", main_source))
    mounted_vars = set(mounted) | {orig for orig, alias in aliases.items() if alias in mounted}

    routes: dict[tuple[str, str], tuple[str, bool]] = {}
    for path in sorted(ROUTERS.glob("*.py")):
        source = _read(path)
        guarded = "get_current_user" in source or "require_token" in source
        prefixes: dict[str, str] = {}
        for decl in _ROUTER_DECL.finditer(source):
            prefix_match = _PREFIX.search(decl.group(2))
            prefixes[decl.group(1)] = prefix_match.group(1) if prefix_match else ""
        for var, _method, sub in _DECORATOR.findall(source):
            if var not in mounted_vars:
                continue
            full = (prefixes.get(var, "") + sub).replace("//", "/") or "/"
            routes[(_method.upper(), _canonical(full))] = (path.stem, guarded)
    return routes


def model_tables() -> set[str]:
    return set(re.findall(r'__tablename__\s*=\s*"([^"]+)"', "\n".join(_read(p) for p in MODELS.glob("*.py"))))


def model_columns() -> set[str]:
    names: set[str] = set()
    for path in MODELS.glob("*.py"):
        names |= set(re.findall(r"^\s{4}(\w+):\s*Mapped", _read(path), re.M))
    return names


def floor_rules() -> set[str]:
    source = _read(REPO / "services" / "shared" / "mike_common" / "approval" / "engine.py")
    block = source.split("DEFAULT_FLOOR_RULES", 1)[-1].split("\n}", 1)[0]
    return set(re.findall(r'^\s{4}"([a-z_]+)":\s*FloorRule', block, re.M))


def alembic_text() -> str:
    return "\n".join(_read(p) for p in ALEMBIC.glob("*.py"))


def package_text(package: str) -> str:
    root = REPO / "services" / package
    if not root.is_dir():
        return ""
    return "\n".join(_read(p) for p in root.rglob("*.py"))


def action_types(package: str) -> set[str]:
    text = package_text(package)
    return set(re.findall(r'action_type["\']?\s*[:=]\s*["\']([a-z_]+)["\']', text))


def output_validation_types(package: str) -> set[str]:
    """``validate_output(..., action_type="x")`` labels — not approval actions."""
    text = package_text(package)
    return set(re.findall(r'validate_output\([^)]*?action_type="([a-z_]+)"', text, re.S))


@dataclass
class WorkflowNode:
    workflow: str
    node: str
    method: str
    path: str
    authenticated: bool


def workflow_nodes() -> list[WorkflowNode]:
    nodes: list[WorkflowNode] = []
    for path in sorted(WORKFLOWS.glob("*.json")):
        try:
            doc = json.loads(_read(path))
        except json.JSONDecodeError:
            continue
        for node in doc.get("nodes", []):
            params = node.get("parameters", {})
            url = params.get("url")
            if not isinstance(url, str) or "api-gateway:8000" not in url:
                continue
            tail = url.split("api-gateway:8000", 1)[1].split("?", 1)[0]
            credentials = (
                bool(params.get("headerParameters", {}).get("parameters"))
                or bool(params.get("authentication"))
                or bool(params.get("genericAuthType"))
            )
            nodes.append(
                WorkflowNode(
                    workflow=path.name,
                    node=str(node.get("name", "?")),
                    method=str(params.get("method", "GET")).upper(),
                    path=tail,
                    authenticated=credentials,
                )
            )
    return nodes


def _same_route(pattern: str, concrete: str) -> bool:
    """True when ``pattern`` (/a/{event_id}/b) matches ``concrete``."""
    regex = "^" + re.sub(r"\\\{[^/]+\\\}", "[^/]+", re.escape(pattern)) + "$"
    return re.fullmatch(regex, concrete) is not None


# ── checks ───────────────────────────────────────────────────────────────────


@dataclass
class Report:
    ok: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    clashes: list[str] = field(default_factory=list)

    def fail(self) -> bool:
        return bool(self.gaps or self.clashes)


def check_agent(agent: Agent, routes: dict[tuple[str, str], str], tables: set[str],
                columns: set[str], alembic: str, rules: set[str],
                nodes: list[WorkflowNode], report: Report) -> None:
    issues: list[str] = []

    if agent.identifier and agent.identifier not in package_text(agent.package):
        issues.append(f"identifier {agent.identifier} not found in services/{agent.package}/")

    for table in agent.tables:
        if table not in tables and table not in alembic:
            issues.append(f"table/view {table} neither modelled nor migrated")

    if not (TESTS / agent.test_dir).is_dir():
        issues.append(f"tests/{agent.test_dir}/ is missing")

    for method, path in agent.routes:
        if (method, _canonical(path)) not in routes:
            near = [key for key in routes if key[1] == _canonical(path)]
            hint = f" (path exists as {near})" if near else ""
            issues.append(f"{method} {path} is not mounted on the gateway{hint}")

    if agent.workflow is not None:
        if not (WORKFLOWS / agent.workflow).is_file():
            issues.append(f"n8n workflow {agent.workflow} is missing")
        else:
            hits = [n for n in nodes if n.workflow == agent.workflow]
            if not hits:
                issues.append(f"n8n workflow {agent.workflow} makes no gateway call")
            elif not any(
                n.method == method and _same_route(path, n.path)
                for n in hits
                for method, path in agent.routes
            ):
                detail = ", ".join(sorted({f"{n.method} {n.path}" for n in hits}))
                issues.append(f"n8n workflow {agent.workflow} never calls its own endpoint ({detail})")
    elif not agent.on_demand_only:
        issues.append("no n8n workflow and not marked on-demand")

    # ``action_type`` literals also label output validation, which is not an
    # approval action and needs no floor rule.
    unknown = action_types(agent.package) - rules - output_validation_types(agent.package)
    if unknown:
        issues.append(f"action_type(s) without a floor rule: {', '.join(sorted(unknown))}")

    label = agent.identifier or "no mike.* identifier (pre-§8 convention)"
    head = f"[{agent.phase}] {agent.name} ({label})"
    if issues:
        report.gaps.extend(f"{head}: {issue}" for issue in issues)
    else:
        report.ok.append(head)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quiet", action="store_true", help="print only problems")
    args = parser.parse_args(argv)

    routes = gateway_routes()
    tables = model_tables()
    columns = model_columns()
    alembic = alembic_text()
    rules = floor_rules()
    nodes = workflow_nodes()
    report = Report()

    for agent in PHASE7 + EARLIER:
        check_agent(agent, routes, tables, columns, alembic, rules, nodes, report)

    # ── clashes between agents ───────────────────────────────────────────────
    by_table: dict[str, list[str]] = {}
    for agent in PHASE7 + EARLIER:
        for table in agent.tables:
            by_table.setdefault(table, []).append(agent.name)
    for table, owners in sorted(by_table.items()):
        if len(owners) > 1:
            report.clashes.append(f"table {table} claimed by {', '.join(owners)}")

    by_route: dict[tuple[str, str], list[str]] = {}
    for agent in PHASE7 + EARLIER:
        for route in agent.routes:
            by_route.setdefault(route, []).append(agent.name)
    for (method, path), owners in sorted(by_route.items()):
        if len(owners) > 1:
            report.clashes.append(f"{method} {path} claimed by {', '.join(owners)}")

    for (method, path), module in sorted(routes.items()):
        if method == "GET" and path.endswith(("/run", "/curate")):
            report.clashes.append(f"{method} {path} looks mutating but is declared in {module}")

    # ── scheduler gaps: unresolvable and unauthenticated calls ───────────────
    for node in nodes:
        matched = next(
            (meta for (method, path), meta in routes.items()
             if method == node.method and _same_route(path, node.path)),
            None,
        )
        if matched is None:
            report.gaps.append(
                f"[n8n] {node.workflow} / {node.node}: {node.method} {node.path} is not implemented"
            )
            continue
        if matched[1] and not node.authenticated:
            report.gaps.append(
                f"[n8n] {node.workflow} / {node.node}: {node.method} {node.path} sends no credential "
                "but the route requires a JWT"
            )

    # ── output ───────────────────────────────────────────────────────────────
    total = len(PHASE7) + len(EARLIER)
    print(f"agent roster check — {total} agents, {len(routes)} gateway routes, "
          f"{len(nodes)} n8n HTTP calls, {len(rules)} floor rules")
    if not args.quiet:
        for line in report.ok:
            print(f"  ok    {line}")
    if report.clashes:
        print(f"\nclashes ({len(report.clashes)}):")
        for line in report.clashes:
            print(f"  CLASH {line}")
    if report.gaps:
        print(f"\ngaps ({len(report.gaps)}):")
        for line in report.gaps:
            print(f"  GAP   {line}")
    if not report.fail():
        print(f"\nin sync: {len(report.ok)}/{total} agents clean, no clashes, no scheduler gaps")
        return 0
    print(f"\nNOT in sync: {len(report.gaps)} gap(s), {len(report.clashes)} clash(es)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
