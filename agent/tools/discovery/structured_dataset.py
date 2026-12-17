from __future__ import annotations

import csv
import io
import json
import re
from urllib.parse import urlsplit

import httpx

from campaign_sources.schemas import CampaignSourceRead
from shared.errors import ConfigurationError
from shared.public_content import fetch_public_content
from source_providers.datasets import DatasetFilter, StructuredDataset
from tools.base import ToolResult, ToolSlot, measured_tool_result
from tools.search import SearchResult


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def _public_url(value: str | None) -> str | None:
    try:
        url = urlsplit(value or "")
        if url.scheme in {"https", "http"} and url.hostname and not url.username and not url.password:
            return url._replace(fragment="").geturl()[:1000]
    except ValueError:
        pass
    return None


class StructuredDatasetAdapter:
    def __init__(self, dataset: StructuredDataset, *, timeout_seconds: float) -> None:
        self.dataset = dataset
        self.provider_id = dataset.id
        self.timeout_seconds = timeout_seconds

    def run(self, source: CampaignSourceRead, context: dict) -> ToolResult:
        dataset = self.dataset
        filters = source.input.get("filters") or {}
        if not dataset.validate_filters(filters):
            raise ConfigurationError("Invalid structured-source filters.", {"provider_id": dataset.id})
        limit = int(source.config["limit"])
        return measured_tool_result(
            provider=dataset.id, slot=ToolSlot.DISCOVERY, confidence=100,
            raw={"campaign_source_id": source.id},
            action=lambda: self._discover(source.input, filters, limit),
        )

    def _discover(self, scope: dict, filters: dict, limit: int) -> list[dict]:
        dataset = self.dataset
        params = dataset.request_parameters_for(scope, filters, limit)
        url = str(httpx.URL(dataset.url).copy_merge_params(params)) if params else dataset.url
        response = fetch_public_content(url, max_bytes=dataset.max_download_bytes,
                                        timeout=self.timeout_seconds, https_only=True)
        if response is None:
            raise ConfigurationError("The structured feed could not be read within its size and time limits.",
                                     {"provider_id": dataset.id})
        content, feed_url = response
        text = content.decode("utf-8-sig")
        if dataset.format == "csv":
            rows = csv.DictReader(io.StringIO(text))
        else:
            payload = json.loads(text)
            rows = payload.get(dataset.records_key) if dataset.records_key and isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                raise ConfigurationError("The structured JSON feed must contain a list of records.",
                                         {"provider_id": dataset.id})

        terms = _words(str(scope.get("terms") or ""))
        location = [part.strip() for part in str(scope.get("location") or "").split(",") if part.strip()]
        country_aliases = {"CA": {"ca", "canada"}, "US": {"us", "usa", "united states", "united states of america"}}
        country = str(scope.get("country") or "")
        results = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if not all(dataset.filters[key].matches(row, value) for key, value in filters.items()):
                continue
            if terms and not terms <= _words(" ".join(str(row.get(column) or "") for column in dataset.search_fields)):
                continue
            fields = {
                key: str(row[column]).strip()
                for key, column in dataset.fields.items()
                if isinstance(row.get(column), (str, int, float))
            }
            geography = ", ".join(fields[key] for key in ("city", "region", "country") if fields.get(key))
            market = ", ".join(filter(None, [geography, fields.get("address")]))
            requested_parts = [part for part in location if part.casefold() not in country_aliases.get(country, set())]
            if any(not _words(part) <= _words(market) for part in requested_parts):
                continue
            if country and fields.get("country") and fields["country"].casefold() not in country_aliases.get(country, set()):
                continue
            if country and not fields.get("country") and dataset.country_codes != [country]:
                continue
            if not fields.get("name"):
                continue
            source_url = _public_url(fields.get("source_url")) or urlsplit(feed_url)._replace(query="", fragment="").geturl()
            evidence = {}
            for key, signal in dataset.signals.items():
                try:
                    value = DatasetFilter(column=signal.column, kind=signal.kind).parse(row.get(signal.column))
                except (TypeError, ValueError):
                    continue
                evidence[key] = {"value": value, "label": signal.label, "source_url": source_url}
            result = SearchResult(
                title=fields["name"][:255], url=_public_url(fields.get("website")),
                snippet=fields.get("description", "")[:500] or None, geography=geography or fields.get("address"),
                source=dataset.id,
                raw={"external_id": fields.get("id"), "source_url": source_url,
                     "address": fields.get("address"), "phone": fields.get("phone"), "dataset_signals": evidence},
            )
            results.append(result.model_dump(mode="json"))
            if len(results) >= limit:
                break
        return results
