from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from business_index.evidence import current_buyer_findings, lead_evidence
from leads.provenance import (
    discovery_source_label, evidence_source_label, is_public_list_fact, public_list_name,
)
from source_providers.places_retirement import existing_place_id


class LeadStatus(StrEnum):
    DISCOVERED = "discovered"
    RESEARCHING = "researching"
    RESEARCHED = "researched"
    QUALIFIED = "qualified"
    DISQUALIFIED = "disqualified"
    OUTREACH_DRAFTED = "outreach_drafted"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    SENT = "sent"
    RESPONDED = "responded"
    ARCHIVED = "archived"


class LeadReviewStatus(StrEnum):
    UNREVIEWED = "unreviewed"
    GOOD_FIT = "good_fit"
    MAYBE = "maybe"
    NOT_FIT = "not_fit"


class ContactVerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VALID = "valid"
    RISKY = "risky"
    INVALID = "invalid"
    UNKNOWN = "unknown"


class ContactPolicyStatus(StrEnum):
    ALLOWED = "allowed"
    SUPPRESSED = "suppressed"
    UNSUBSCRIBED = "unsubscribed"
    BOUNCED = "bounced"


class SuppressionScope(StrEnum):
    PRODUCT = "product"
    WORKSPACE = "workspace"
    GLOBAL = "global"


class AgentFitStatus(StrEnum):
    GOOD_FIT = "good_fit"
    MAYBE = "maybe"
    NOT_FIT = "not_fit"


class BestChannel(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    CONTACT_FORM = "contact_form"
    VISIT = "visit"
    NONE = "none"


class ApproachCopy(BaseModel):
    opener: str = Field(min_length=1, max_length=500)
    talk_track: list[str] = Field(default_factory=list, max_length=3)
    evidence_refs: list[str] = Field(default_factory=list, min_length=1, max_length=5)


class LeadApproach(ApproachCopy):
    best_channel: BestChannel
    channel_reason: str
    generated_at: datetime
    offer_updated_at: datetime


class LeadFitType(StrEnum):
    TARGET_CUSTOMER = "target_customer"
    COMPETITOR_OR_ALTERNATIVE = "competitor_or_alternative"
    VENDOR_TO_TARGET_CUSTOMER = "vendor_to_target_customer"
    CONTENT_OR_DIRECTORY = "content_or_directory"
    IRRELEVANT = "irrelevant"
    UNKNOWN = "unknown"


class LeadResearch(BaseModel):
    summary: str
    lead_type: LeadFitType = LeadFitType.UNKNOWN
    business_type: str | None = None
    geography: str | None = None
    website_url: str | None = None
    contact_email: str | None = None
    contact_name: str | None = None
    contact_candidates: list[str] = Field(default_factory=list)
    signals: list[str] = Field(default_factory=list)
    pain_indicators: list[str] = Field(default_factory=list)
    disqualifiers: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    confidence: int = Field(ge=0, le=100)


class CriterionScore(BaseModel):
    criterion_id: str
    label: str
    score: int = Field(ge=0, le=100)
    evidence: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


class QualificationScoreBreakdown(BaseModel):
    fit_score: int = Field(
        ge=0,
        le=100,
        description="ICP and problem fit only; does not include contactability.",
    )
    reachability_score: int = Field(
        ge=0,
        le=100,
        description="Contact channel quality only; does not include ICP fit.",
    )
    source_quality_score: int = Field(
        ge=0,
        le=100,
        description="Confidence that the source represents a real, relevant business entity.",
    )
    scoring_notes: list[str] = Field(default_factory=list)


class QualificationResult(BaseModel):
    qualified: bool
    fit_status: AgentFitStatus | None = None
    score: int = Field(ge=0, le=100)
    score_breakdown: QualificationScoreBreakdown | None = None
    rationale: str
    positive_signals: list[str] = Field(default_factory=list)
    signal_tags: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    criteria: list[CriterionScore] = Field(default_factory=list)
    recommended_next_step: str

    @model_validator(mode="before")
    @classmethod
    def restore_missing_explanation_fields(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value

        data = dict(value)
        qualified = data.get("qualified") is True
        score = data.get("score")
        if not isinstance(data.get("rationale"), str) or not data["rationale"].strip():
            outcome = "met" if qualified else "did not meet"
            score_detail = f" with a score of {score}" if isinstance(score, int) else ""
            evidence = _first_qualification_detail(data)
            data["rationale"] = (
                f"Lead {outcome} the configured qualification threshold{score_detail}."
                + (f" {evidence}" if evidence else "")
            )
        if not isinstance(data.get("recommended_next_step"), str) or not data["recommended_next_step"].strip():
            data["recommended_next_step"] = (
                "Review the evidence before approving outreach."
                if qualified
                else "Do not send outreach."
            )
        return data


def _first_qualification_detail(value: dict[str, Any]) -> str:
    for key, prefix in (
        ("positive_signals", "Positive evidence:"),
        ("risks", "Risk:"),
        ("missing_evidence", "Missing evidence:"),
    ):
        entries = value.get(key)
        if isinstance(entries, list):
            detail = next((entry.strip() for entry in entries if isinstance(entry, str) and entry.strip()), "")
            if detail:
                return f"{prefix} {detail}"
    return ""


class LeadCreate(BaseModel):
    campaign_id: str | None = None
    product_id: str
    company_name: str = Field(min_length=1)
    website_url: str | None = None
    contact_email: str | None = None
    geography: str | None = None
    description: str | None = None
    source: str = "manual"
    raw_sources: list[dict] = Field(default_factory=list)


class LeadUpdate(BaseModel):
    review_status: LeadReviewStatus | None = None
    review_note: str | None = None
    shortlisted: bool | None = None
    territory_id: str | None = None


class LeadContactPolicyUpdate(BaseModel):
    status: ContactPolicyStatus
    reason: str | None = None
    scope: SuppressionScope = SuppressionScope.PRODUCT


class LeadVerification(BaseModel):
    status: ContactVerificationStatus
    provider: str
    reason: str | None = None
    score: int = Field(ge=0, le=100)
    details: dict[str, Any] = Field(default_factory=dict)


class LeadEvidence(BaseModel):
    """What a lead matched on: need, trigger, fit fact, or business type only."""

    label: Literal["need", "trigger", "fit_fact", "category"]
    why: str = ""
    source_url: str | None = None
    observed_at: str | None = None
    event_date: str | None = None
    kinds: list[str] = Field(default_factory=list)


class BuyerMatchEvidence(BaseModel):
    label: str
    status: Literal["verified", "contradicted", "unknown"]
    value: str | float | bool | None = None
    source: str | None = None
    source_url: str | None = None
    evidence_needed: str
    key: str | None = None

    @computed_field
    @property
    def source_label(self) -> str | None:
        """What this finding was read from, in words: "Website", "Domain registration", a list's name."""
        return evidence_source_label(self.source, key=self.key, label=self.label)


class LeadListing(BaseModel):
    """A public list the business is on, with the list's page."""

    label: str
    url: str | None = None


class LeadRead(LeadCreate):
    model_config = ConfigDict(from_attributes=True)

    id: str
    google_place_id: str | None = None
    business_details_unavailable: bool = False
    # The business's own phone, from the business record: a lead row doesn't store one.
    contact_phone: str | None = None
    territory_id: str | None = None
    business_id: str | None = None
    audience_result_id: str | None = None
    contact_id: str | None = None
    status: LeadStatus
    review_status: LeadReviewStatus = LeadReviewStatus.UNREVIEWED
    review_note: str | None = None
    reviewed_at: datetime | None = None
    shortlisted_at: datetime | None = None
    contact_policy_status: ContactPolicyStatus = ContactPolicyStatus.ALLOWED
    contact_policy_reason: str | None = None
    contact_policy_checked_at: datetime | None = None
    last_contacted_at: datetime | None = None
    verification_status: ContactVerificationStatus = ContactVerificationStatus.UNVERIFIED
    verification_provider: str | None = None
    verification_checked_at: datetime | None = None
    verification_reason: str | None = None
    verification_score: int | None = None
    verification_details: dict[str, Any] | None = None
    research: LeadResearch | None = None
    qualification: QualificationResult | None = None
    latest_outcome: str | None = None
    latest_outcome_at: datetime | None = None
    outreach_stage: str | None = None
    next_follow_up_at: datetime | None = None
    last_touch_at: datetime | None = None
    last_touch_channel: str | None = None
    demo_visited: bool = False
    approach: LeadApproach | None = None
    outcome_adjustment: float = 0.0
    rank_score: float | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def use_existing_place_id(self) -> "LeadRead":
        self.google_place_id = existing_place_id(self.google_place_id, self.raw_sources, source=self.source)
        return self

    @computed_field
    @property
    def evidence(self) -> LeadEvidence | None:
        summary = lead_evidence(self.raw_sources)
        return LeadEvidence.model_validate(summary) if summary else None

    @computed_field
    @property
    def buyer_match(self) -> list[BuyerMatchEvidence] | None:
        for item in reversed(self.raw_sources):
            findings = item.get("buyer_match")
            if isinstance(findings, list):
                return [BuyerMatchEvidence.model_validate(finding) for finding in current_buyer_findings(findings)]
        return None

    @computed_field
    @property
    def found_in(self) -> str | None:
        """The source that discovered the business. None when the search matched a business ScoutLead
        already had, so the app says it came from the business index."""
        return discovery_source_label(self.raw_sources)

    @computed_field
    @property
    def also_listed_in(self) -> list[LeadListing]:
        """Public lists the business is on: evidence of fit, not where it was found."""
        return [
            LeadListing(label=public_list_name(finding.label), url=finding.source_url)
            for finding in self.buyer_match or []
            if finding.status == "verified" and is_public_list_fact(finding.key)
        ]


class WorkspaceLeadCounts(BaseModel):
    leads: int = 0
    shortlisted: int = 0
    contacted: int = 0
    dismissed: int = 0
    all: int = 0
