"""Search & Notification Service (P2-T09).

Connectivity-aware outbox, external fetchers (RSS / NewsAPI / Tavily /
Weather) and the interest-keyword relevance scorer.  Runs on
``search-net`` — the only network with whitelisted egress.
"""

from services.search_notification.fetchers import (
    FetchError,
    NewsAPIClient,
    RSSFetcher,
    TavilyClient,
    WeatherClient,
)
from services.search_notification.outbox import (
    OutboxMessage,
    OutboxQueue,
    Transport,
)
from services.search_notification.schemas import (
    NewsFeedParams,
    SearchQueryRequest,
    SearchResultResponse,
)
from services.search_notification.scorer import (
    InterestScorer,
    ScoringWeights,
)

__all__ = [
    "FetchError",
    "InterestScorer",
    "NewsAPIClient",
    "NewsFeedParams",
    "OutboxMessage",
    "OutboxQueue",
    "RSSFetcher",
    "ScoringWeights",
    "SearchQueryRequest",
    "SearchResultResponse",
    "TavilyClient",
    "Transport",
    "WeatherClient",
]
