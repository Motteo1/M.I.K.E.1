"""P3-T02 · Search & Notification integration tests.

Real RSS/NewsAPI/Tavily/Weather fetchers driven through respx-mocked HTTP
(the same seam production uses), wired into the real relevance scorer and
outbox queue: fetch → score against interests → breakthrough notification
queues via the outbox → flush on connectivity.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from services.search_notification.fetchers import (
    NewsAPIClient,
    RSSFetcher,
    TavilyClient,
    WeatherClient,
)
from services.search_notification.outbox import OutboxMessage, OutboxQueue
from services.search_notification.scorer import InterestKeyword, RelevanceScorer

# ── fakes ────────────────────────────────────────────────────────────────────


class RecordingTransport:
    """Outbox transport double.  Offline behaviour is controlled by the
    queue's connectivity flag; the transport itself is always willing."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def deliver(self, payload: str) -> bool:
        self.sent.append(payload)
        return True


@pytest.fixture()
def outbox() -> OutboxQueue:
    return OutboxQueue(transport=RecordingTransport(), connected=False)


def notifications_for(
    articles: list[tuple[str, str]], scorer: RelevanceScorer, outbox: OutboxQueue
) -> list[str]:
    """Search↔notification seam: score fetched items, queue breakthroughs."""
    queued: list[str] = []
    for title, url in articles:
        result = scorer.score_with_matches(title)
        if result.is_breakthrough:
            msg = OutboxMessage(message_id=f"news-{url}", payload=f"[news] {title}")
            outbox.enqueue(msg)
            queued.append(title)
    return queued


# ── RSS ↔ scorer ↔ outbox ────────────────────────────────────────────────────


class TestRSSPipeline:
    @respx.mock
    def test_fetch_score_queue_flush(self, outbox: OutboxQueue) -> None:
        respx.get("https://example.com/feed.xml").respond(
            200,
            text="""<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item>
    <title>Major release of kubernetes operator toolkit</title>
    <link>https://example.com/k8s-release</link>
    <description>kubernetes news for the team</description>
    <pubDate>Tue, 15 Sep 2026 10:00:00 GMT</pubDate>
  </item>
  <item>
    <title>Celebrity gossip roundup</title>
    <link>https://example.com/gossip</link>
  </item>
</channel></rss>""",
        )

        items = RSSFetcher().fetch("https://example.com/feed.xml")
        assert len(items) == 2

        scorer = RelevanceScorer(
            interests=[
                InterestKeyword(keyword="kubernetes", weight=0.8),
                InterestKeyword(keyword="toolkit", weight=0.6),
            ],
            breakthrough_threshold=0.95,
        )
        scored = scorer.score_with_matches(items[0].title)
        assert scored.score > 0.9
        assert set(scored.matched_keywords) == {"kubernetes", "toolkit"}

        # The irrelevant item scores 0 and is never queued.
        scored_gossip = scorer.score_with_matches(items[1].title)
        assert scored_gossip.score == 0.0

        queued = notifications_for(
            [(i.title, i.url) for i in items], scorer, outbox
        )
        assert queued == ["Major release of kubernetes operator toolkit"]
        assert outbox.pending_count == 1

        # Offline → nothing delivered; connect → flush delivers.
        assert outbox.flush() == 0
        outbox.set_connected(True)
        outbox.flush()

        transport = outbox._transport
        assert isinstance(transport, RecordingTransport)
        assert transport.sent == ["[news] Major release of kubernetes operator toolkit"]

    @respx.mock
    def test_fetch_timeout_maps_to_fetch_error(self) -> None:
        from services.search_notification.fetchers import FetchError

        respx.get("https://slow.example.com/feed.xml").mock(
            side_effect=httpx.TimeoutException("timeout")
        )
        with pytest.raises(FetchError, match="timed out"):
            RSSFetcher().fetch("https://slow.example.com/feed.xml")


# ── NewsAPI ↔ scorer ─────────────────────────────────────────────────────────


class TestNewsAPIPipeline:
    @respx.mock
    def test_headlines_scored_and_queued(self, outbox: OutboxQueue) -> None:
        respx.get("https://newsapi.example/v2/top-headlines").respond(
            200,
            json={
                "status": "ok",
                "articles": [
                    {
                        "title": "Breakthrough in quantum computing hardware",
                        "url": "https://news.example/quantum",
                        "description": "qubits galore",
                        "publishedAt": "2026-09-17T08:00:00Z",
                    },
                    {"title": "Sports finals recap", "url": "https://news.example/sports"},
                ],
            },
        )
        client = NewsAPIClient(
            base_url="https://newsapi.example", api_key="test-key"
        )
        articles = client.fetch_top_headlines()
        assert len(articles) == 2

        scorer = RelevanceScorer(
            interests=[InterestKeyword(keyword="quantum", weight=1.0)]
        )
        queued = notifications_for(
            [(a.title, a.url) for a in articles], scorer, outbox
        )
        assert queued == ["Breakthrough in quantum computing hardware"]

    @respx.mock
    def test_newsapi_error_status_raises(self) -> None:
        from services.search_notification.fetchers import FetchError

        respx.get("https://newsapi.example/v2/top-headlines").respond(
            200, json={"status": "error", "message": "bad key"}
        )
        client = NewsAPIClient(base_url="https://newsapi.example", api_key="nope")
        with pytest.raises(FetchError, match="bad key"):
            client.fetch_top_headlines()


# ── Tavily + Weather (search-net seam) ───────────────────────────────────────


class TestTavilyAndWeather:
    @respx.mock
    def test_tavily_search_results(self) -> None:
        respx.post("https://tavily.example/search").respond(
            200,
            json={
                "results": [
                    {
                        "title": "Rust async guide",
                        "url": "https://docs.example/rust-async",
                        "content": "tokio runtime deep dive",
                        "published_date": "2026-09-01",
                    }
                ]
            },
        )
        client = TavilyClient(base_url="https://tavily.example", api_key="k")
        results = client.search("rust async")
        assert results[0].title == "Rust async guide"
        assert results[0].snippet == "tokio runtime deep dive"

    @respx.mock
    def test_weather_fetch_params(self) -> None:
        route = respx.get("https://weather.example/data/2.5/weather").respond(
            200, json={"main": {"temp": 21.5}, "weather": [{"main": "Clear"}]}
        )
        client = WeatherClient(base_url="https://weather.example", api_key="k")
        data = client.fetch(lat=52.52, lon=13.405)
        assert data["main"]["temp"] == 21.5
        assert route.calls.last.request.url.params["lat"] == "52.52"
        assert route.calls.last.request.url.params["appid"] == "k"


# ── Outbox semantics with the notification pipeline ──────────────────────────


class TestOutboxNotificationSemantics:
    def test_batch_of_breakthroughs_delivered_in_order(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=False)
        for i in range(5):
            queue.enqueue(OutboxMessage(message_id=f"m{i}", payload=f"breakthrough-{i}"))
        queue.set_connected(True)
        assert queue.flush() == 5
        assert transport.sent == [f"breakthrough-{i}" for i in range(5)]

    def test_head_of_line_blocking_preserves_order(self) -> None:
        class FlakyTransport(RecordingTransport):
            def __init__(self) -> None:
                super().__init__()
                self.fails_first_n = 1

            def deliver(self, payload: str) -> bool:
                if self.fails_first_n > 0:
                    self.fails_first_n -= 1
                    return False
                return super().deliver(payload)

        transport = FlakyTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        queue.enqueue(OutboxMessage(message_id="a", payload="first"))
        queue.enqueue(OutboxMessage(message_id="b", payload="second"))
        # First pass: head fails → nothing delivered, nothing re-ordered.
        assert queue.flush() == 0
        assert transport.sent == []
        assert [m.message_id for m in queue.peek_order()] == ["a", "b"]
        # Second pass: head succeeds → both deliver, FIFO preserved.
        assert queue.flush() == 2
        assert transport.sent == ["first", "second"]
