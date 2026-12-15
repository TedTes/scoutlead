from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from products.lead_workflow import AttributeLeadWorkflow


class UnsupportedCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    effect: Literal["include", "exclude"] = "include"
    label: str = Field(min_length=1, max_length=240)
    evidence_needed: str = Field(min_length=1, max_length=240)


class SearchDraftIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: Literal[1] = 1
    target: str = Field(default="", max_length=500)
    source: Literal["local_businesses", "needs_source"] | None = None
    source_label: str | None = Field(default=None, max_length=120)
    trade: str | None = Field(default=None, max_length=120)
    places: list[str] = Field(default_factory=list, max_length=5)
    country_code: Literal["CA", "US", "MX"] | None = None
    unavailable: list[UnsupportedCriterion] = Field(default_factory=list, max_length=12)


class ProductSearchDraft(SearchDraftIntent):
    schema_version: Literal[1, 2] = 1
    generated_from: str | None = Field(default=None, max_length=64)
    niche_id: str | None = Field(default=None, max_length=64)
    region_code: str = Field(default="", max_length=30)
    city_ids: list[str] = Field(default_factory=list, max_length=5)
    website_services: list[str] = Field(default_factory=list, max_length=2)
    workflow: AttributeLeadWorkflow | None = None
    customer_kind: Literal["residential", "commercial", "both"] = "both"
    min_google_rating: float | None = Field(default=None, ge=0, le=5)
    max_google_rating: float | None = Field(default=None, ge=0, le=5)
    min_review_count: int | None = Field(default=None, ge=0)
    max_review_count: int | None = Field(default=None, ge=0)
    batch_size: int = Field(default=25, ge=1, le=100)
    refill_policy: Literal["manual", "when_depleted", "weekly", "biweekly", "monthly"] = "when_depleted"
