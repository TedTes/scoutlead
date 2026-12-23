"""Web search providers behind one small interface.

ScoutLead's search code only calls ``search(query, limit=..., page=...)`` and reads
``supports_paging``. To use another search API, add a class with those two members
and register it in ``WEB_SEARCH_PROVIDERS``; nothing else needs to change.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from tools.search_result import SearchResult


class WebSearchProvider(Protocol):
    name: str
    # Whether page 1, 2... return further results for the same query.
    supports_paging: bool

    def search(self, query: str, *, limit: int, page: int = 0) -> list[SearchResult]:
        """Up to ``limit`` results for ``query``. ``page`` is 0 for the first page."""
        ...


class BraveSearch:
    name = "brave"
    supports_paging = True
    MAX_COUNT = 20
    MAX_OFFSET = 9  # Brave's highest page offset.

    def __init__(self, *, api_key: str | None, endpoint: str | None = None, timeout_seconds: float = 20.0) -> None:
        self.api_key = api_key
        self.endpoint = endpoint or "https://api.search.brave.com/res/v1/web/search"
        self.timeout_seconds = timeout_seconds

    def search(self, query: str, *, limit: int, page: int = 0) -> list[SearchResult]:
        if page > self.MAX_OFFSET:
            return []
        params: dict[str, Any] = {"q": query, "count": max(1, min(limit, self.MAX_COUNT))}
        if page:
            params["offset"] = page
        separator = "&" if "?" in self.endpoint else "?"
        response = httpx.get(
            f"{self.endpoint}{separator}{urlencode(params)}",
            timeout=self.timeout_seconds,
            headers={"X-Subscription-Token": self.api_key or "", "Accept": "application/json"},
        )
        response.raise_for_status()
        rows = response.json().get("web", {}).get("results", [])
        return [
            SearchResult(
                title=row.get("title") or row.get("url") or query,
                url=row.get("url"),
                snippet=row.get("description"),
                source=self.name,
                raw={**row, "query": query},
            )
            for row in rows[:limit]
        ]


class TavilySearch:
    name = "tavily"
    supports_paging = False

    def __init__(self, *, api_key: str | None, endpoint: str | None = None, timeout_seconds: float = 20.0) -> None:
        self.api_key = api_key
        self.endpoint = endpoint or "https://api.tavily.com/search"
        self.timeout_seconds = timeout_seconds

    def search(self, query: str, *, limit: int, page: int = 0) -> list[SearchResult]:
        if page:
            return []
        response = httpx.post(
            self.endpoint,
            timeout=self.timeout_seconds,
            json={"api_key": self.api_key, "query": query, "max_results": limit, "search_depth": "basic"},
        )
        response.raise_for_status()
        rows = response.json().get("results", [])
        return [
            SearchResult(
                title=row.get("title") or row.get("url") or query,
                url=row.get("url"),
                snippet=row.get("content"),
                source=self.name,
                raw={**row, "query": query},
            )
            for row in rows[:limit]
        ]


ProviderFactory = Callable[..., WebSearchProvider]

# Provider name (the SEARCH_PROVIDER setting) -> class. Each takes api_key, endpoint and timeout_seconds.
WEB_SEARCH_PROVIDERS: dict[str, ProviderFactory] = {
    BraveSearch.name: BraveSearch,
    TavilySearch.name: TavilySearch,
}


def web_search_provider(
    name: str, *, api_key: str | None, endpoint: str | None = None, timeout_seconds: float = 20.0,
) -> WebSearchProvider | None:
    """The registered provider for ``name``, or None when it isn't a registered API provider."""
    factory = WEB_SEARCH_PROVIDERS.get(name)
    if factory is None:
        return None
    return factory(api_key=api_key, endpoint=endpoint, timeout_seconds=timeout_seconds)
