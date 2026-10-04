"""Sandboxed Builder Agent (ARCHITECTURE.md §4.5, §3.6).

Hardened envelope: no internet, no host Docker socket, no KB volume.
Produces files to tmpfs ``/workspace_out``; talks to Docker through the
strict-allowlist Docker Proxy API only.
"""

from services.builder_agent.analyzer import DimensionAnalyzer, ScopeBreakdown
from services.builder_agent.docker_proxy import (
    DockerProxyClient,
    ProxyDeniedError,
    ProxyError,
)
from services.builder_agent.generator import (
    GeneratedFile,
    GenerationError,
    GenerationResult,
    LLMFixer,
    LLMSettings,
    ProjectGenerator,
)
from services.builder_agent.runners import LintResult, LintRunner, TestResult, TestRunner

__all__ = [
    "DimensionAnalyzer",
    "DockerProxyClient",
    "GeneratedFile",
    "GenerationError",
    "GenerationResult",
    "LLMFixer",
    "LLMSettings",
    "LintResult",
    "LintRunner",
    "ProjectGenerator",
    "ProxyDeniedError",
    "ProxyError",
    "ScopeBreakdown",
    "TestResult",
    "TestRunner",
]
