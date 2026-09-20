"""Production Docker execution layer (P4-T01, §3.13 / §4.5).

``RealDockerExecutor`` implements the ``DockerExecutor`` protocol over the
docker SDK, talking to the **host** daemon through the mounted socket
(`/var/run/docker.sock`). All policy (allowlist, registry lock, one-time
approval tokens) lives in the proxy routers — this class is a dumb,
policy-free executor, exactly like ``InMemoryExecutor``.

Import fails fast with an actionable message when the ``docker`` SDK extra
(``runtime-docker``) is not installed.
"""

from __future__ import annotations

import contextlib
import uuid
from typing import TYPE_CHECKING

from services.docker_proxy.executor import BuildOutcome, RunOutcome

try:  # pragma: no cover - exercised only when the extra is missing
    import docker
except ModuleNotFoundError as exc:  # pragma: no cover
    raise ModuleNotFoundError(
        "RealDockerExecutor requires the docker SDK. Install the project with "
        "the 'runtime-docker' extra (uv sync --extra runtime-docker) — the "
        "docker-proxy container image already includes it."
    ) from exc

if TYPE_CHECKING:
    from docker.models.containers import Container


class RealDockerExecutor:
    """docker-SDK-backed executor: build / run / stop / push, nothing else."""

    def __init__(self, *, socket_path: str = "/var/run/docker.sock") -> None:
        self._client = docker.DockerClient(base_url=f"unix://{socket_path}")

    # ── DockerExecutor protocol ──────────────────────────────────────────────

    def build(self, context_dir: str, image_tag: str) -> BuildOutcome:
        logs: list[str] = []
        success = True
        try:
            _image, build_logs = self._client.images.build(
                path=context_dir, tag=image_tag, rm=True
            )
            logs = [chunk.get("stream", "").rstrip("\n") for chunk in build_logs]
            logs = [line for line in logs if line]
        except docker.errors.BuildError as exc:
            success = False
            logs = [str(item).rstrip("\n") for item in exc.build_log] + [f"build failed: {exc}"]
        except docker.errors.DockerException as exc:
            success = False
            logs = [f"build failed: {exc}"]
        return BuildOutcome(image_tag=image_tag, logs=logs, success=success)

    def run(self, image: str, cmd: list[str], timeout_s: float) -> RunOutcome:
        container: Container | None = None
        try:
            container = self._client.containers.run(
                image,
                command=cmd,
                detach=True,
                network_disabled=True,  # §4.5: test containers never get a network
            )
            result = container.wait(timeout=timeout_s)
            logs = container.logs().decode("utf-8", errors="replace").splitlines()
            exit_code = int(result.get("StatusCode", -1))
            return RunOutcome(container_id=str(container.id), exit_code=exit_code, logs=logs)
        except docker.errors.DockerException as exc:
            return RunOutcome(
                container_id=str(container.id) if container else str(uuid.uuid4()),
                exit_code=-1,
                logs=[f"run failed: {exc}"],
            )
        finally:
            if container is not None:
                with contextlib.suppress(docker.errors.DockerException):  # pragma: no cover - best effort
                    container.remove(force=True)

    def stop(self, container_id: str) -> bool:
        try:
            container = self._client.containers.get(container_id)
            container.stop(timeout=10)
            return True
        except docker.errors.NotFound:
            return False
        except docker.errors.DockerException:
            return False

    def push(self, image_tag: str) -> bool:
        try:
            self._client.images.push(*image_tag.rsplit(":", 1))
            return True
        except docker.errors.DockerException:
            return False


__all__ = ["RealDockerExecutor"]
