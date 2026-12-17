from __future__ import annotations

import math
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class DatasetFilter(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    column: str
    kind: Literal["text", "number", "date", "boolean"] = "text"
    operator: Literal["equals", "minimum", "maximum", "contains"] = "equals"
    query_parameter: str | None = Field(default=None, pattern=r"^[\w.-]{1,80}$")

    def parse(self, value):
        if value is None or isinstance(value, (list, dict)):
            raise ValueError("Expected a scalar dataset value.")
        text = str(value).strip()
        if not text:
            raise ValueError("Dataset value is empty.")
        if self.kind == "number":
            result = float(text)
            if not math.isfinite(result):
                raise ValueError("Expected a finite number.")
            return result
        if self.kind == "date":
            return date.fromisoformat(text).isoformat()
        if self.kind == "boolean":
            if text.casefold() not in {"true", "false", "1", "0"}:
                raise ValueError("Expected a boolean.")
            return text.casefold() in {"true", "1"}
        return text.casefold()

    def matches(self, row: dict, expected: str) -> bool:
        try:
            value, wanted = self.parse(row.get(self.column)), self.parse(expected)
        except (TypeError, ValueError):
            return False
        if self.operator == "minimum":
            return value >= wanted
        if self.operator == "maximum":
            return value <= wanted
        if self.operator == "contains":
            return isinstance(value, str) and wanted in value
        return value == wanted


class DatasetSignal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    column: str
    label: str
    kind: Literal["text", "number", "boolean"]


class StructuredDataset(BaseModel):
    """An operator-configured dataset with permission to retain mapped records."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,63}$")
    label: str = Field(min_length=1, max_length=100)
    url: str
    format: Literal["csv", "json"]
    retain_records: Literal[True]
    enabled: bool = True
    priority: int = Field(default=30, ge=0)
    country_codes: list[Literal["CA", "US"]] = Field(default_factory=list)
    records_key: str | None = None
    max_download_bytes: int = Field(default=8 * 1024 * 1024, ge=1_024, le=64 * 1024 * 1024)
    request_parameters: dict[Literal["terms", "location", "country", "limit"], str] = Field(default_factory=dict)
    fields: dict[Literal["id", "name", "website", "source_url", "address", "city", "region",
                         "country", "description", "phone"], str]
    search_fields: list[str] = Field(min_length=1)
    filters: dict[str, DatasetFilter] = Field(default_factory=dict)
    signals: dict[str, DatasetSignal] = Field(default_factory=dict)
    evidence_max_age_days: int = Field(default=30, ge=1, le=365)

    @field_validator("url")
    @classmethod
    def public_https_endpoint(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("A dataset requires an HTTPS URL without embedded credentials.")
        return value

    @model_validator(mode="after")
    def required_mapping(self):
        if not self.fields.get("name"):
            raise ValueError("Map the business name column.")
        if self.format != "json" and self.records_key:
            raise ValueError("records_key is only valid for JSON feeds.")
        for key in self.signals:
            if not key.startswith(f"{self.id}_") or len(key) > 120:
                raise ValueError("Dataset signal keys must be namespaced with the dataset ID.")
        return self

    def validate_filters(self, filters: dict[str, str]) -> bool:
        try:
            for key, value in filters.items():
                self.filters[key].parse(value)
        except (KeyError, ValueError, TypeError):
            return False
        return True

    def request_parameters_for(self, scope: dict, filters: dict[str, str], limit: int) -> dict:
        values = {**scope, "limit": limit}
        params = {name: values[key] for key, name in self.request_parameters.items() if values.get(key)}
        for key, value in filters.items():
            if parameter := self.filters[key].query_parameter:
                params[parameter] = value
        return params
