"""Google OAuth2 flow (P2-T12).

``OAuthManager`` builds the consent URL and performs code exchange /
token refresh behind injectable HTTP callables (``exchange_fn`` /
``refresh_fn``) so tests never open sockets.  Tokens carry an
``expires_at`` unix timestamp; ``is_expired`` supports proactive
refresh.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DEFAULT_SCOPE = "https://www.googleapis.com/auth/calendar"


class OAuthError(Exception):
    """Raised when the OAuth endpoint fails or returns an invalid payload."""


@dataclass(frozen=True)
class OAuthTokens:
    access_token: str
    refresh_token: str | None
    expires_at: float  # unix seconds


class OAuthManager:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        scope: str = DEFAULT_SCOPE,
        exchange_fn: Callable[[dict[str, str]], dict[str, Any]] | None = None,
        refresh_fn: Callable[[dict[str, str]], dict[str, Any]] | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._scope = scope
        self._exchange_fn = exchange_fn
        self._refresh_fn = refresh_fn

    # ── consent ──────────────────────────────────────────────────────

    def authorization_url(self, *, state: str, redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob") -> str:
        from urllib.parse import urlencode

        params = {
            "client_id": self._client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": self._scope,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return f"{AUTH_ENDPOINT}?{urlencode(params)}"

    # ── token lifecycle ──────────────────────────────────────────────

    def exchange_code(self, *, code: str, redirect_uri: str) -> OAuthTokens:
        payload = {
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        fn = self._exchange_fn if self._exchange_fn is not None else self._http_post
        try:
            return self._tokens_from(fn(payload), require_refresh=True)
        except OAuthError:
            raise
        except OSError as exc:
            raise OAuthError(f"token endpoint unreachable: {exc}") from exc

    def refresh(self, tokens: OAuthTokens) -> OAuthTokens:
        if tokens.refresh_token is None:
            raise OAuthError("cannot refresh without a refresh token")
        payload = {
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "refresh_token": tokens.refresh_token,
            "grant_type": "refresh_token",
        }
        fn = self._refresh_fn if self._refresh_fn is not None else self._http_post
        try:
            return self._tokens_from(fn(payload), require_refresh=False,
                                     keep_refresh=tokens.refresh_token)
        except OAuthError:
            raise
        except OSError as exc:
            raise OAuthError(f"token endpoint unreachable: {exc}") from exc

    def is_expired(self, tokens: OAuthTokens) -> bool:
        import time as _time

        return tokens.expires_at <= _time.time()

    # ── helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _tokens_from(
        response: dict[str, Any],
        *,
        require_refresh: bool,
        keep_refresh: str | None = None,
    ) -> OAuthTokens:
        access = response.get("access_token")
        if not access:
            raise OAuthError("token endpoint returned no access_token")
        refresh = response.get("refresh_token") or keep_refresh
        if require_refresh and refresh is None:
            raise OAuthError("token endpoint returned no refresh_token")
        expires_in = response.get("expires_in", 3600)
        import time as _time

        return OAuthTokens(
            access_token=str(access),
            refresh_token=refresh,
            expires_at=float(expires_in) + _time.time(),
        )

    @staticmethod
    def _http_post(payload: dict[str, str]) -> dict[str, Any]:
        import httpx

        try:
            resp = httpx.post(TOKEN_ENDPOINT, data=payload, timeout=30.0)
        except OSError as exc:
            raise OAuthError(f"token endpoint unreachable: {exc}") from exc
        if resp.status_code != 200:
            raise OAuthError(f"token endpoint returned {resp.status_code}")
        try:
            body: dict[str, Any] = resp.json()
        except ValueError as exc:
            raise OAuthError("token endpoint returned non-JSON body") from exc
        return body


__all__ = ["AUTH_ENDPOINT", "OAuthError", "OAuthManager", "OAuthTokens"]
