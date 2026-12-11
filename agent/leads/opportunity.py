"""Ordering for documented website opportunities."""

from leads.assessment import normalize_review
from website_scoring.findings import effective_value


# Bump the version and backfill the keys when the priority or qualifying findings change.
OPPORTUNITY_SORT_VERSION = 1
OPPORTUNITY_FINDING_ORDER = (
    "C2", "C1", "C3",                    # Quote form, click-to-call, and main call to action.
    "M1", "M2", "M4", "M5",              # Mobile layout and usability.
    "S1", "S2",                          # HTTP only and phone mismatch.
    "K3", "K4",                          # Services and service areas.
    "T1", "T2",                          # Google rating and review count.
    "T8", "T4",                          # Project photos and named testimonials.
)
EMPTY_OPPORTUNITY_KEY = "0" * len(OPPORTUNITY_FINDING_ORDER)


def opportunity_findings(normalized_review: dict) -> list[dict[str, str]]:
    findings = {finding["id"]: finding for finding in normalized_review["findings"]}
    for check in (normalized_review.get("website_checks") or {}).get("checks", []):
        # The weaker redirect and address/name findings stay in Evaluation.
        if check["id"] in {"S1", "S2"} and effective_value(check) != "fail":
            findings.pop(check["id"], None)
    return [findings[key] for key in OPPORTUNITY_FINDING_ORDER if key in findings]


def make_opportunity_key(review: dict, *, stored_url: str | None) -> str:
    normalized = normalize_review(review, stored_url=stored_url)
    finding_ids = {finding["id"] for finding in opportunity_findings(normalized)}
    return "".join("1" if key in finding_ids else "0" for key in OPPORTUNITY_FINDING_ORDER)
