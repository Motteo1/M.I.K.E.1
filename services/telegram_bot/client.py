"""Gateway client for the Telegram bot (§3.6, §4.2).

The bot container holds only the bot token, so it reaches the gateway over
the backend network with a short-lived HMAC service token
(sender=telegram-bot, audience=api-gateway). No database access, no direct
approval writes.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class GatewayError(Exception):
    """A gateway refusal with a stable detail code (``pin_required``, ...)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


class GatewayClient:
    def __init__(
        self,
        *,
        base_url: str,
        minter: Any,
        timeout: float = 10.0,
    ) -> None:
        scheme = urllib.parse.urlsplit(base_url).scheme
        if scheme not in {"http", "https"}:
            # B310: pin the scheme so urlopen can never see file:/ftp:.
            raise ValueError(f"gateway base_url must be http or https, got {scheme!r}")
        self._base = base_url.rstrip("/")
        self._minter = minter
        self._timeout = timeout

    def _open(self, request: urllib.request.Request) -> Any:
        """Open a gateway request. The scheme is http(s) per ``__init__``."""
        return urllib.request.urlopen(  # nosec B310 - scheme pinned in __init__
            request, timeout=self._timeout
        )

    def _token(self) -> str:
        token: str = self._minter.mint("telegram-bot", "api-gateway")
        return token

    async def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self._base}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        token = self._token()

        def call() -> Any:
            request = urllib.request.Request(url, data=data, method=method)
            request.add_header("Authorization", f"Bearer {token}")
            if data is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with self._open(request) as response:
                    payload = response.read()
                    return json.loads(payload) if payload else {}
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    parsed = json.loads(exc.read())
                    detail = str(parsed.get("detail", ""))
                except (ValueError, OSError):
                    detail = exc.reason or ""
                raise GatewayError(exc.code, detail or "request_failed") from exc
            except urllib.error.URLError as exc:
                raise GatewayError(0, f"gateway_unreachable: {exc.reason}") from exc
            except TimeoutError as exc:
                raise GatewayError(0, "gateway_timeout") from exc

        return await asyncio.to_thread(call)

    # ── reads ────────────────────────────────────────────────────────────

    async def context(self, chat_id: int) -> dict[str, Any]:
        result: dict[str, Any] = await self._request(
            "GET", "/internal/telegram/context", params={"chat_id": chat_id}
        )
        return result

    async def approvals(self, chat_id: int) -> list[dict[str, Any]]:
        result: dict[str, Any] = await self._request(
            "GET", "/internal/telegram/approvals", params={"chat_id": chat_id}
        )
        items: list[dict[str, Any]] = result.get("items", [])
        return items

    async def reminders(self, chat_id: int) -> list[dict[str, Any]]:
        result: dict[str, Any] = await self._request(
            "GET", "/internal/telegram/reminders", params={"chat_id": chat_id}
        )
        items: list[dict[str, Any]] = result.get("items", [])
        return items

    async def ack_reminder(self, row_id: str) -> None:
        await self._request("POST", f"/internal/telegram/reminders/{row_id}/sent")

    # ── writes ───────────────────────────────────────────────────────────

    async def decide(
        self,
        *,
        chat_id: int,
        request_id: str,
        action: str,
        pin: str | None = None,
        password: str | None = None,
        comment: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "chat_id": chat_id,
            "request_id": request_id,
            "action": action,
        }
        if pin:
            body["pin"] = pin
        if password:
            body["password"] = password
        if comment:
            body["comment"] = comment
        result: dict[str, Any] = await self._request(
            "POST", "/internal/approvals/decide", body
        )
        return result

    async def set_pin(self, chat_id: int, pin: str) -> None:
        await self._request("POST", "/internal/telegram/pin", {"chat_id": chat_id, "pin": pin})

    async def set_quiet(self, chat_id: int, start: str | None, end: str | None) -> None:
        await self._request(
            "POST",
            "/internal/telegram/quiet",
            {"chat_id": chat_id, "start": start, "end": end},
        )

    async def unlink(self, chat_id: int) -> None:
        await self._request("POST", "/internal/telegram/unlink", {"chat_id": chat_id})

    async def link(self, chat_id: int, code: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._request(
            "POST", "/internal/telegram/link", {"chat_id": chat_id, "code": code}
        )
        return result


__all__ = ["GatewayClient", "GatewayError"]
