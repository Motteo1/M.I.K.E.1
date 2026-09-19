"""External content fetchers (search-net egress only).

Whitelisted domains per ARCHITECTURE.md §4.1: newsapi.org,
openweathermap.org, tavily.com, plus user-defined RSS feeds.  All
clients share a small HTTP layer that converts transport failures into
``FetchError`` so callers cannot leak httpx exceptions.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import httpx


class FetchError(Exception):
    """Any failure talking to (or parsing from) an external source."""


_TIMEOUT_S = 15.0


def _get_json(url: str, *, headers: dict[str, str] | None = None,
              params: dict[str, str] | None = None) -> dict[str, Any]:
    try:
        resp = httpx.get(url, headers=headers, params=params, timeout=_TIMEOUT_S)
    except httpx.TimeoutException as exc:
        raise FetchError(f"request timed out: {url}") from exc
    except httpx.HTTPError as exc:
        raise FetchError(f"request failed: {exc}") from exc
    if resp.status_code >= 400:
        raise FetchError(f"HTTP {resp.status_code} from {url}")
    try:
        return dict(resp.json())
    except ValueError as exc:
        raise FetchError(f"non-JSON response from {url}") from exc


@dataclass(frozen=True)
class FeedItem:
    title: str
    url: str
    summary: str | None = None
    published_at: str | None = None  # ISO-8601 or raw RFC822 string


@dataclass(frozen=True)
class Article:
    title: str
    url: str
    summary: str | None = None
    published_at: str | None = None


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str | None = None
    published_at: str | None = None


class RSSFetcher:
    """Parses RSS 2.0 feeds (user-defined, whitelisted sources)."""

    def fetch(self, feed_url: str) -> list[FeedItem]:
        try:
            resp = httpx.get(feed_url, timeout=_TIMEOUT_S)
        except httpx.TimeoutException as exc:
            raise FetchError(f"request timed out: {feed_url}") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise FetchError(f"HTTP {resp.status_code} from {feed_url}")

        try:
            import defusedxml.ElementTree  # type: ignore[import-untyped]

            root = defusedxml.ElementTree.fromstring(resp.text)  # nosec B405 - defusedxml, never stdlib ET
        except ET.ParseError as exc:
            raise FetchError(f"failed to parse feed XML: {feed_url}") from exc

        items: list[FeedItem] = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            pub = item.findtext("pubDate")
            published: str | None = None
            if pub:
                try:
                    published = parsedate_to_datetime(pub.strip()).isoformat()
                except (TypeError, ValueError):
                    published = pub.strip()
            items.append(
                FeedItem(
                    title=title,
                    url=link,
                    summary=(item.findtext("description") or "").strip() or None,
                    published_at=published,
                )
            )
        return items


class NewsAPIClient:
    """newsapi.org top-headlines client (x-api-key header)."""

    def __init__(self, *, base_url: str, api_key: str) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key

    def fetch_top_headlines(self) -> list[Article]:
        payload = _get_json(
            f"{self._base}/v2/top-headlines",
            headers={"x-api-key": self._key},
        )
        if payload.get("status") == "error":
            raise FetchError(str(payload.get("message", "newsapi error")))
        articles: list[Article] = []
        for entry in payload.get("articles", []):
            url = entry.get("url")
            title = entry.get("title")
            if not url or not title:
                continue
            articles.append(
                Article(
                    title=str(title),
                    url=str(url),
                    summary=entry.get("description"),
                    published_at=entry.get("publishedAt"),
                )
            )
        return articles


class TavilyClient:
    """tavily.com search client (Bearer auth, POST /search)."""

    def __init__(self, *, base_url: str, api_key: str) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key

    def search(self, query: str) -> list[SearchResult]:
        try:
            resp = httpx.post(
                f"{self._base}/search",
                json={"query": query},
                headers={"Authorization": f"Bearer {self._key}"},
                timeout=_TIMEOUT_S,
            )
        except httpx.TimeoutException as exc:
            raise FetchError("request timed out: tavily") from exc
        except httpx.HTTPError as exc:
            raise FetchError(f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            raise FetchError(f"HTTP {resp.status_code} from tavily")

        payload = resp.json()
        return [
            SearchResult(
                title=str(r.get("title", "")),
                url=str(r.get("url", "")),
                snippet=r.get("content"),
                published_at=r.get("published_date"),
            )
            for r in payload.get("results", [])
        ]


class WeatherClient:
    """openweathermap.org current-conditions client."""

    def __init__(self, *, base_url: str, api_key: str) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key

    def fetch(self, *, lat: float, lon: float) -> dict[str, Any]:
        return _get_json(
            f"{self._base}/data/2.5/weather",
            params={"lat": str(lat), "lon": str(lon), "appid": self._key},
        )
