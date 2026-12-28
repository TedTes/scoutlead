"""A product's lead search, owned by code.

The AI suggests audiences and signals; this spec is what the user confirms and
what ScoutLead checks, compiles into source requests and runs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from business_index.contracts import fact_label

# Most leads one run may ask for; keeps a run inside the daily source allowance.
MAX_LEADS_PER_RUN = 40

# How a buyer type can be found with the connected sources.
#   local: businesses listed on maps (Google Places, OpenStreetMap, local actors)
#   web:   companies found through public web search
#   other: needs a source ScoutLead doesn't have (company database, job board…)
Channel = Literal["local", "web", "other"]
SignalMode = Literal["required", "preferred", "excluded"]
Reach = Literal["good", "weak", "none"]
# How directly a criterion picks out buyers of this product, 1 (loosely) to 5 (directly), as the AI rated it.
Strength = int


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SpecAudience(SpecModel):
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    keywords: str = Field(default="", max_length=180)
    channel: Channel = "local"
    selected: bool = True
    why: str = Field(default="", max_length=240)
    strength: Strength | None = Field(default=None, ge=1, le=5)
    short: str = Field(default="", max_length=40)


class SpecPlace(SpecModel):
    kind: Literal["city", "region"]
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=160)


class SpecSignal(SpecModel):
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=240)
    mode: SignalMode = "preferred"
    # A supported fact makes the signal checkable; without one it is shown as a
    # note the user verifies by hand.
    attribute_key: str | None = Field(default=None, max_length=120)
    operator: str | None = Field(default=None, max_length=40)
    value: str | float | bool | list[str] | None = None
    evidence_needed: str = Field(default="Public business evidence", max_length=240)
    enabled: bool = True
    strength: Strength | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def _name_from_check(self) -> SpecSignal:
        """A checkable filter is named after what it checks, so the name can't promise more than it filters."""
        label = fact_label(self.attribute_key, self.operator, self.value)
        if label and label != self.label:
            object.__setattr__(self, "label", label)
        return self


EvidenceKind = Literal["need", "trigger", "fit_fact"]


class SpecPublicSource(SpecModel):
    """A public list where buyers appear, proposed by the AI and switched on by the user."""

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=8, max_length=1000)
    shows: str = Field(default="", max_length=240)
    filter: str = Field(default="", max_length=240)
    enabled: bool = False
    strength: Strength | None = Field(default=None, ge=1, le=5)
    short: str = Field(default="", max_length=40)


class SearchSpec(SpecModel):
    audiences: list[SpecAudience] = Field(default_factory=list, max_length=8)
    country_code: Literal["CA", "US"] | None = None
    places: list[SpecPlace] = Field(default_factory=list, max_length=5)
    signals: list[SpecSignal] = Field(default_factory=list, max_length=12)
    limit: int = Field(default=25, ge=1, le=100)
    # The kind of evidence this product's buyers show most; leads with it rank first.
    evidence_main: EvidenceKind | None = None
    evidence_second: EvidenceKind | None = None
    sources: list[SpecPublicSource] = Field(default_factory=list, max_length=6)

    @field_validator("limit")
    @classmethod
    def _cap_limit(cls, value: int) -> int:
        # Specs saved before the cap could ask for up to 100: read them as the cap.
        return min(value, MAX_LEADS_PER_RUN)


class SpecIssue(BaseModel):
    field: Literal["audiences", "country", "places", "signals", "limit", "sources"]
    code: str
    message: str
    target_id: str | None = None


class PlannedSearch(BaseModel):
    source_id: str
    source_label: str
    audience_id: str
    query: str
    place: str | None = None
    term: str = ""


class SignalCheck(BaseModel):
    unavailable_reason: str | None = None
    id: str
    verifiable: bool
    # A "nice to have" written in words: the run reads it from each lead's website.
    read_from_website: bool = False


class SpecCheck(BaseModel):
    runnable: bool
    issues: list[SpecIssue] = Field(default_factory=list)
    searches: list[PlannedSearch] = Field(default_factory=list)
    signals: list[SignalCheck] = Field(default_factory=list)


class BuyerType(BaseModel):
    label: str
    keywords: str
    channel: Channel
    why: str = ""
    reach: Reach = "none"
    sources: list[str] = Field(default_factory=list)
    strength: Strength | None = Field(default=None, ge=1, le=5)
    short: str = ""


class MissingSource(BaseModel):
    label: str
    why: str


class BuyerSuggestions(BaseModel):
    summary: str = ""
    buyer_types: list[BuyerType] = Field(default_factory=list)
    signals: list[SpecSignal] = Field(default_factory=list)
    missing_sources: list[MissingSource] = Field(default_factory=list)
    country_code: Literal["CA", "US"] | None = None
    evidence_main: EvidenceKind | None = None
    evidence_second: EvidenceKind | None = None
    public_sources: list[SpecPublicSource] = Field(default_factory=list)
    # Short search terms for business types still on one long phrase, by audience id.
    rewritten_terms: dict[str, str] = Field(default_factory=dict)
    # Audience ids a rewrite was asked for, so it's asked once rather than on every page load.
    rewrite_requested: list[str] = Field(default_factory=list)


class SpecRunRead(BaseModel):
    id: str
    name: str
    status: Literal["running", "completed", "no_matches", "failed", "stopped"]
    created_at: datetime
    found: int = 0
    checked: int = 0
    matched: int = 0
    places: list[str] = Field(default_factory=list)


class SearchSpecRead(BaseModel):
    product_id: str
    version: int
    spec: SearchSpec
    check: SpecCheck
    suggestions_status: Literal["none", "pending", "ready", "failed"]
    suggestions: BuyerSuggestions | None = None
    suggestions_error: str | None = None
    refine_reply: str | None = None
    refine_pending: bool = False
    refine_error: str | None = None
    runs: list[SpecRunRead] = Field(default_factory=list)
    source_notices: list[str] = Field(default_factory=list)
    paused_sources: list[str] = Field(default_factory=list)


class SearchSpecRestore(SpecModel):
    base_version: int = Field(ge=0)
    run_id: str = Field(min_length=1, max_length=64)


class SearchSpecSave(SpecModel):
    base_version: int = Field(ge=0)
    spec: SearchSpec


class SearchSpecRefine(SpecModel):
    base_version: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=1500)


class SearchUpdate(SpecModel):
    """Rename a search, or move it into a folder (folder_id null takes it out). Applies to all its runs."""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    folder_id: str | None = Field(default=None, max_length=64)


class SearchSpecRun(SpecModel):
    base_version: int = Field(ge=0)
    request_id: str = Field(min_length=8, max_length=64)
