from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class SearchResult(BaseModel):
    title: str
    url: str | None = None
    snippet: str | None = None
    geography: str | None = None
    contact_email: str | None = None
    source: str = "search"
    raw: dict[str, Any] = {}
