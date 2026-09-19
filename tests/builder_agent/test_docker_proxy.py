"""Tests for the Docker Proxy client (Builder-side, allowlist only).

ARCHITECTURE.md §4.5: the Builder may only invoke the four allowlisted
proxy operations.  Everything else must be rejected *before* any HTTP
request is made.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from services.builder_agent.docker_proxy import (
    DockerProxyClient,
    ProxyDeniedError,
    ProxyError,
)

PROXY_BASE = "http://docker-proxy:9000"
# base64 of 32 bytes — the minimum the ServiceTokenMinter accepts.
SHARED_SECRET = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # secrets-scan: ok fake 32B test fixture


@pytest.fixture()
def client() -> DockerProxyClient:
    return DockerProxyClient(base_url=PROXY_BASE, shared_secret=SHARED_SECRET, timeout_s=5.0)


class TestAllowlist:
    @respx.mock
    def test_build_image_allowed(self, client: DockerProxyClient) -> None:
        route = respx.post(f"{PROXY_BASE}/internal/docker/build").mock(
            return_value=httpx.Response(200, json={"image_tag": "localhost:5000/u/n:abc"})
        )
        resp = client.build_image(
            context_dir="/workspace_out", image_tag="localhost:5000/u/n:abc"
        )
        assert resp["image_tag"] == "localhost:5000/u/n:abc"
        assert route.called

    @respx.mock
    def test_run_test_container_allowed(self, client: DockerProxyClient) -> None:
        route = respx.post(f"{PROXY_BASE}/internal/docker/run-container").mock(
            return_value=httpx.Response(200, json={"container_id": "c1", "exit_code": 0})
        )
        resp = client.run_test_container(
            image="localhost:5000/u/n:abc",
            cmd=["pytest"],
            timeout_s=60,
            approval_token="tok",
        )
        assert resp["exit_code"] == 0
        assert route.called

    @respx.mock
    def test_push_local_registry_allowed(self, client: DockerProxyClient) -> None:
        route = respx.post(f"{PROXY_BASE}/internal/docker/push-local-registry").mock(
            return_value=httpx.Response(200, json={"pushed": True})
        )
        assert client.push_local_registry(
            "localhost:5000/u/n:abc", approval_token="tok"
        )["pushed"] is True
        assert route.called

    @respx.mock
    def test_stop_container_allowed(self, client: DockerProxyClient) -> None:
        respx.post(f"{PROXY_BASE}/internal/docker/stop-container").mock(
            return_value=httpx.Response(200, json={"stopped": True})
        )
        assert client.stop_container("c1", approval_token="tok")["stopped"] is True

    def test_exec_is_denied_locally(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError):
            client.exec_in_container("c1", ["sh"])

    def test_volume_ops_denied_locally(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError):
            client.create_volume("v")


class TestGuards:
    def test_non_local_registry_rejected_before_http(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError, match="localhost:5000"):
            client.build_image(context_dir="/w", image_tag="docker.io/u/n:latest")

    def test_push_non_local_rejected(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError, match="localhost:5000"):
            client.push_local_registry("ghcr.io/u/n:1", approval_token="tok")

    def test_run_with_volumes_rejected(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError, match="volume"):
            client.run_test_container(
                image="localhost:5000/u/n:abc",
                cmd=["pytest"],
                timeout_s=60,
                volumes=[{"/host": "/ctr"}],
            )

    def test_run_with_network_rejected(self, client: DockerProxyClient) -> None:
        with pytest.raises(ProxyDeniedError, match="network"):
            client.run_test_container(
                image="localhost:5000/u/n:abc",
                cmd=["pytest"],
                timeout_s=60,
                network="bridge",
            )


class TestAuthAndErrors:
    @respx.mock
    def test_service_token_sent_as_header(self, client: DockerProxyClient) -> None:
        """§P1-T06: builder authenticates with an HMAC service token."""
        from mike_common.security.service_tokens import ServiceTokenMinter

        route = respx.post(f"{PROXY_BASE}/internal/docker/build").mock(
            return_value=httpx.Response(200, json={})
        )
        client.build_image(context_dir="/w", image_tag="localhost:5000/u/n:abc")
        request = route.calls.last.request
        token = request.headers["x-service-token"]
        minter = ServiceTokenMinter(secret=SHARED_SECRET)
        claims = minter.verify(token, "builder-agent", "docker-proxy")
        assert claims.sender == "builder-agent"

    @respx.mock
    def test_403_raises_denied(self, client: DockerProxyClient) -> None:
        respx.post(f"{PROXY_BASE}/internal/docker/build").mock(
            return_value=httpx.Response(403, json={"detail": "not allowed"})
        )
        with pytest.raises(ProxyDeniedError):
            client.build_image(context_dir="/w", image_tag="localhost:5000/u/n:abc")

    @respx.mock
    def test_500_raises_proxy_error(self, client: DockerProxyClient) -> None:
        respx.post(f"{PROXY_BASE}/internal/docker/build").mock(
            return_value=httpx.Response(500, text="boom")
        )
        with pytest.raises(ProxyError):
            client.build_image(context_dir="/w", image_tag="localhost:5000/u/n:abc")

    @respx.mock
    def test_timeout_raises_proxy_error(self, client: DockerProxyClient) -> None:
        respx.post(f"{PROXY_BASE}/internal/docker/build").mock(
            side_effect=httpx.ConnectTimeout("slow")
        )
        with pytest.raises(ProxyError, match=r"timeout|timed out"):
            client.build_image(context_dir="/w", image_tag="localhost:5000/u/n:abc")
