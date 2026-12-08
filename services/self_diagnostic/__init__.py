"""Self-Diagnostic Agent (P2-T20, ARCHITECTURE.md §2.12, §3.16).

Pipeline: scheduled/manual/alert ``diagnostic_run`` → scanner harness
(pylint / bandit parsing; executables injected via ``run_fn`` so the harness
is testable and trivy runs offline) → ``Finding`` records → patch proposal
via injected ``diff_fn`` (production wires an Ollama qwen2.5-coder diff
call; §2.12 ``system_patch``) → Tier-3-gated apply (§4.3 floor:
system_patch → 3, MFA + cooldown) → integration health harness.

Roster identity: ``mike.self_diagnostic`` (ARCHITECTURE.md §8).
"""

from services.self_diagnostic.service import (
    DiagnosticAgent,
    Finding,
    FindingError,
    IntegrationProbe,
    PatchProposal,
    PatchValidationError,
    RunRecord,
    ScannerNotFoundError,
)

AGENT_IDENTIFIER = "mike.self_diagnostic"

__all__ = [
    "AGENT_IDENTIFIER",
    "DiagnosticAgent",
    "Finding",
    "FindingError",
    "IntegrationProbe",
    "PatchProposal",
    "PatchValidationError",
    "RunRecord",
    "ScannerNotFoundError",
]
