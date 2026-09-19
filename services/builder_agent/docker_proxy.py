"""Client for the Docker Proxy API (Builder side).

ARCHITECTURE.md §4.5 allowlist — exactly four operations, enforced
locally *before* any HTTP request leaves the Builder container:
  POST /internal/docker/build               (localhost:5000 registry only)
  POST /internal/docker/run-container       (no volumes, no network)
  POST /internal/docker/stop-container      (approval_token required)
  POST /internal/docker/push-local-registry (localhost:5000 only)
Everything else is denied without a network round-trip.

Authentication (§P1-T06): every request carries an HMAC-signed short-lived
service token (``X-Service-Token``) minted with sender ``builder-agent``
and audience ``docker-proxy`` — the exact contract the proxy's
``require_service_token`` dependency enforces.
"""

from __future__ import annotations

from typing import Any

import httpx

from mike_common.security.service_tokens import ServiceTokenMinter

_LOCAL_REGISTRY_PREFIX = "localhost:5000/"
_BUILDER_SENDER = "builder-agent"
_PROXY_AUDIENCE = "docker-proxy"


class ProxyError(Exception):
    """Transport- or server-side failure talking to the Docker Proxy."""


class ProxyDeniedError(ProxyError):
    """Operation is not on the allowlist or violates a hard guard."""


class DockerProxyClient:
    """HTTP client bound to the strict Docker Proxy allowlist."""

    def __init__(
        self,
        *,
        base_url: str,
        shared_secret: str,
        timeout_s: float = 60.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._secret = shared_secret
        self._timeout_s = timeout_s
        # Fail fast on a malformed HMAC secret (mirrors the proxy's minter).
        self._minter = ServiceTokenMinter(secret=shared_secret)

    # ── public allowlisted operations ────────────────────────────────────

    def build_image(self, *, context_dir: str, image_tag: str) -> dict[str, Any]:
        self._require_local_registry(image_tag)
        return self._post("/internal/docker/build", {
            "context_dir": context_dir,
            "image_tag": image_tag,
        })

    def run_test_container(
        self,
        *,
        image: str,
        cmd: list[str],
        timeout_s: float,
        volumes: list[dict[str, str]] | None = None,
        network: str | None = None,
        approval_token: str | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        if volumes:
            raise ProxyDeniedError("volumes are forbidden in the sandbox allowlist")
        if network:
            raise ProxyDeniedError("network modes are forbidden in the sandbox allowlist")
        if not approval_token:
            raise ProxyDeniedError("run-container requires a one-time approval_token")
        self._require_local_registry(image)
        return self._post("/internal/docker/run-container", {
            "image": image,
            "cmd": cmd,
            "timeout": timeout_s,
            "network_disabled": True,
            "approval_token": approval_token,
            "approval_id": approval_id,
        })

    def stop_container(self, container_id: str, *, approval_token: str) -> dict[str, Any]:
        if not approval_token:
            raise ProxyDeniedError("stop-container requires an approval_token")
        return self._post("/internal/docker/stop-container", {
            "container_id": container_id,
            "approval_token": approval_token,
        })

    def push_local_registry(self, image_tag: str, *, approval_token: str) -> dict[str, Any]:
        if not approval_token:
            raise ProxyDeniedError("push-local-registry requires a one-time approval_token")
        self._require_local_registry(image_tag)
        return self._post("/internal/docker/push-local-registry", {
            "image_tag": image_tag,
            "approval_token": approval_token,
        })

    # ── deliberately unsupported operations (fail locally) ───────────────

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        raise ProxyDeniedError(
            f"operation {name!r} is not on the Docker Proxy allowlist"
        )

    # ── internals ────────────────────────────────────────────────────────

    @staticmethod
    def _require_local_registry(image_tag: str) -> None:
        if not image_tag.startswith(_LOCAL_REGISTRY_PREFIX):
            raise ProxyDeniedError(
                f"registry must be localhost:5000, got {image_tag!r}"
            )

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = httpx.post(
                f"{self._base_url}{path}",
                json=payload,
                headers={
                    "X-Service-Token": self._minter.mint(
                        sender=_BUILDER_SENDER, audience=_PROXY_AUDIENCE
                    )
                },
                timeout=self._timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise ProxyError(f"proxy request timed out after {self._timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise ProxyError(f"proxy request failed: {exc}") from exc

        if response.status_code == 403:
            raise ProxyDeniedError("proxy rejected the operation (403)")
        if response.status_code >= 400:
            raise ProxyError(f"proxy returned {response.status_code}")

        try:
            return dict(response.json())
        except ValueError as exc:
            raise ProxyError("proxy returned non-JSON body") from exc
