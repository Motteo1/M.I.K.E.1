"""Tests for external fetchers (RSS / NewsAPI / Tavily / Weather).

All HTTP boundaries are mocked with respx — no real network access in
unit tests (search-net egress is production-only).
"""

from __future__ import annotations

import httpx
import pytest
import respx

from services.search_notification.fetchers import (
    FetchError,
    NewsAPIClient,
    RSSFetcher,
    TavilyClient,
    WeatherClient,
)

# ── Fixtures / helpers ────────────────────────────────────────────────────────

RSS_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item><title>Rust 1.80 out</title><link>https://blog.rust.example/1</link>
    <description>The latest Rust release.</description>
    <pubDate>Tue, 10 Sep 2026 08:00:00 GMT</pubDate></item>
  <item><title>Go 1.24 released</title><link>https://go.example/2</link>
    <description>Go news here.</description></item>
</channel></rss>"""

NEWSAPI_JSON = {
    "status": "ok",
    "articles": [
        {"title": "AI breakthrough", "url": "https://news.example/ai-1",
         "description": "Something about AI.", "publishedAt": "2026-09-10T12:00:00Z"},
        {"title": "No url here", "url": None,
         "description": "Skipped.", "publishedAt": None},
    ],
}

TAVILY_JSON = {
    "results": [
        {"title": "Result A", "url": "https://tav.example/a", "content": "snippet A",
         "published_date": "2026-09-09T00:00:00Z"},
        {"title": "Result B", "url": "https://tav.example/b", "content": "snippet B"},
    ]
}

WEATHER_JSON = {
    "current": {"temp_c": 21.5, "condition": "Sunny"},
    "forecast": [{"date": "2026-09-17", "max_c": 24.0, "min_c": 14.0}],
}


class TestRSSFetcher:
    @respx.mock
    def test_parses_items(self) -> None:
        respx.get("https://rss.example/feed").mock(
            return_value=httpx.Response(200, text=RSS_XML)
        )
        fetcher = RSSFetcher()
        items = fetcher.fetch("https://rss.example/feed")
        assert len(items) == 2
        assert items[0].title == "Rust 1.80 out"
        assert items[0].url == "https://blog.rust.example/1"
        assert items[1].published_at is None

    @respx.mock
    def test_http_error_raises(self) -> None:
        respx.get("https://rss.example/broken").mock(
            return_value=httpx.Response(500, text="boom")
        )
        with pytest.raises(FetchError, match="500"):
            RSSFetcher().fetch("https://rss.example/broken")

    @respx.mock
    def test_malformed_xml_raises(self) -> None:
        respx.get("https://rss.example/bad").mock(
            return_value=httpx.Response(200, text="this is not xml <<<")
        )
        with pytest.raises(FetchError, match="parse"):
            RSSFetcher().fetch("https://rss.example/bad")

    @respx.mock
    def test_timeout_raises(self) -> None:
        respx.get("https://rss.example/slow").mock(side_effect=httpx.ConnectTimeout("slow"))
        with pytest.raises(FetchError, match="timed out"):
            RSSFetcher().fetch("https://rss.example/slow")


class TestNewsAPIClient:
    @respx.mock
    def test_parses_articles(self) -> None:
        respx.get("https://newsapi.example/v2/top-headlines").mock(
            return_value=httpx.Response(200, json=NEWSAPI_JSON)
        )
        client = NewsAPIClient(base_url="https://newsapi.example", api_key="k")
        articles = client.fetch_top_headlines()
        assert len(articles) == 1  # url-less article skipped
        assert articles[0].title == "AI breakthrough"

    @respx.mock
    def test_api_key_sent(self) -> None:
        route = respx.get("https://newsapi.example/v2/top-headlines").mock(
            return_value=httpx.Response(200, json={"status": "ok", "articles": []})
        )
        NewsAPIClient(base_url="https://newsapi.example", api_key="sekrit").fetch_top_headlines()
        assert route.calls.last.request.headers["x-api-key"] == "sekrit"

    @respx.mock
    def test_error_status_raises(self) -> None:
        respx.get("https://newsapi.example/v2/top-headlines").mock(
            return_value=httpx.Response(200, json={"status": "error", "message": "key invalid"})
        )
        client = NewsAPIClient(base_url="https://newsapi.example", api_key="k")
        with pytest.raises(FetchError, match="key invalid"):
            client.fetch_top_headlines()


class TestTavilyClient:
    @respx.mock
    def test_search_parses_results(self) -> None:
        respx.post("https://tavily.example/search").mock(
            return_value=httpx.Response(200, json=TAVILY_JSON)
        )
        client = TavilyClient(base_url="https://tavily.example", api_key="k")
        results = client.search("rust compiler")
        assert len(results) == 2
        assert results[0].snippet == "snippet A"

    @respx.mock
    def test_search_sends_query_and_key(self) -> None:
        route = respx.post("https://tavily.example/search").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        TavilyClient(base_url="https://tavily.example", api_key="k").search("weather")
        body = route.calls.last.request.read().decode()
        assert '"query"' in body
        assert route.calls.last.request.headers["Authorization"] == "Bearer k"


class TestWeatherClient:
    @respx.mock
    def test_fetch_weather(self) -> None:
        respx.get("https://weather.example/data/2.5/weather").mock(
            return_value=httpx.Response(200, json=WEATHER_JSON)
        )
        client = WeatherClient(base_url="https://weather.example", api_key="k")
        data = client.fetch(lat=40.7, lon=-74.0)
        assert data["current"]["temp_c"] == 21.5

    @respx.mock
    def test_weather_error_raises(self) -> None:
        respx.get("https://weather.example/data/2.5/weather").mock(
            return_value=httpx.Response(503, text="unavailable")
        )
        client = WeatherClient(base_url="https://weather.example", api_key="k")
        with pytest.raises(FetchError):
            client.fetch(lat=0.0, lon=0.0)
