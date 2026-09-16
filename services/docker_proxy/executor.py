"""Docker execution layer for the Docker Proxy API.

``DockerExecutor`` is the boundary the proxy calls into; production
wires a ``RealDockerExecutor`` (docker SDK) in Phase 4, tests wire
``InMemoryExecutor``.  Neither implements its own security policy —
that lives exclusively in the allowlist (routers/deps).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class BuildOutcome:
    image_tag: str
    logs: list[str] = field(default_factory=list)
    success: bool = True


@dataclass
class RunOutcome:
    container_id: str
    exit_code: int
    logs: list[str] = field(default_factory=list)


class DockerExecutor(Protocol):
    """Structural interface implemented by real + stub executors."""

    def build(self, context_dir: str, image_tag: str) -> BuildOutcome: ...

    def run(
        self,
        image: str,
        cmd: list[str],
        timeout_s: float,
    ) -> RunOutcome: ...

    def stop(self, container_id: str) -> bool: ...

    def push(self, image_tag: str) -> bool: ...


class InMemoryExecutor:
    """Deterministic no-Docker executor used by the unit tests."""

    def __init__(self) -> None:
        self.builds: list[tuple[str, str]] = []
        self.runs: list[tuple[str, list[str]]] = []
        self.stopped: list[str] = []
        self.pushed: list[str] = []
        self.fail_build: bool = False
        self.fail_exit_code: int | None = None

    def build(self, context_dir: str, image_tag: str) -> BuildOutcome:
        _ = uuid.uuid4()  # exercise uuid import for parity with real impl
        self.builds.append((context_dir, image_tag))
        if self.fail_build:
            return BuildOutcome(image_tag=image_tag, logs=["build failed"], success=False)
        return BuildOutcome(
            image_tag=image_tag,
            logs=["Step 1/1 : FROM scratch", f"Successfully built {image_tag}"],
        )

    def run(self, image: str, cmd: list[str], timeout_s: float) -> RunOutcome:
        self.runs.append((image, cmd))
        exit_code = self.fail_exit_code if self.fail_exit_code is not None else 0
        return RunOutcome(
            container_id=f"ctr-{len(self.runs)}",
            exit_code=exit_code,
            logs=[f"ran {cmd} on {image} (timeout={timeout_s}s)"],
        )

    def stop(self, container_id: str) -> bool:
        self.stopped.append(container_id)
        return True

    def push(self, image_tag: str) -> bool:
        self.pushed.append(image_tag)
        return True

    def describe(self) -> dict[str, Any]:
        return {
            "builds": len(self.builds),
            "runs": len(self.runs),
            "stopped": len(self.stopped),
            "pushed": len(self.pushed),
        }
