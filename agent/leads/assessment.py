from math import isfinite

from website_scoring.findings import effective_evidence, effective_value, normalize_checks, website_issues
from website_scoring.rubric import RUBRIC_VERSION

POLICY_VERSION = f"lead-findings-v1:{RUBRIC_VERSION}"
INDEPENDENT_POLICY_VERSION = f"lead-findings-independent-v1:{RUBRIC_VERSION}"
MIN_GOOGLE_REVIEWS = 10


def assess_lead(
    evidence: dict, website_checks: dict | None, *, has_recorded_url: bool, website_url: str | None,
    independent: bool = False,
) -> tuple[str, str, dict]:
    """Qualify a website opportunity from observed findings and current Google reviews."""
    website_status = evidence.get("website_status", {}).get("value")
    ownership = evidence.get("website_ownership", {}).get("value")
    if not has_recorded_url:
        if website_status == "missing":
            website_state, website_detail = "missing", "No website found."
        else:
            website_state, website_detail = "unverified", "Website status is unconfirmed."
    elif not website_url or ownership == "failed":
        website_state, website_detail = "unverified", "The recorded website could not be attributed to this business."
    elif website_issues(website_checks):
        website_state, website_detail = "findings", "Website checks found opportunities for improvement."
    elif any(
        effective_value(row) != "unknown" and effective_evidence(row)
        for row in (website_checks or {}).get("checks", [])
    ):
        website_state, website_detail = "no_findings", "Completed website checks found no issues."
    else:
        website_state, website_detail = "unchecked", "No completed website checks."

    review_count = evidence.get("google_review_count", {}).get("value")
    if type(review_count) not in {int, float} or not isfinite(review_count) or review_count < 0:
        review_count = None
    elif int(review_count) == review_count:
        review_count = int(review_count)
    else:
        review_count = None

    assessment = {
        "website_state": website_state,
        "website_detail": website_detail,
        "review_count": review_count,
        "minimum_reviews": None if independent else MIN_GOOGLE_REVIEWS,
    }
    if website_state == "no_findings":
        return "not_qualified", website_detail, assessment
    if website_state in {"unverified", "unchecked"}:
        return "insufficient_evidence", website_detail, assessment
    if independent:
        return "qualified", website_detail, assessment
    if review_count is None:
        return "insufficient_evidence", "A current Google review count is unavailable.", assessment
    if review_count < MIN_GOOGLE_REVIEWS:
        return "medium_fit", "Google review count is below the outreach minimum.", assessment
    return "qualified", "Website findings and the Google review count meet the outreach criteria.", assessment


def normalize_review(review: dict, *, stored_url: str | None = None) -> dict:
    website_checks = normalize_checks(review.get("website_checks") or review.get("scorecard"))
    evidence = [
        item for item in review.get("evidence") or []
        if isinstance(item, dict) and item.get("key") and not item["key"].endswith("_score")
    ]
    normalized = {
        key: value for key, value in review.items()
        if key not in {"scorecard", "website_checks", "assessment", "evidence", "findings"}
    }
    website_url = review.get("website_url")
    _, _, assessment = assess_lead(
        {item["key"]: item for item in evidence}, website_checks,
        has_recorded_url=bool(stored_url or website_url), website_url=website_url,
        independent=review.get("policy_version") == INDEPENDENT_POLICY_VERSION,
    )
    state = assessment["website_state"]
    if state == "missing":
        findings = [{"id": "website-status", "label": "Website", "observation": "No website found."}]
    elif state == "findings":
        findings = website_issues(website_checks)
    else:
        findings = []
    return {
        **normalized,
        **({"website_checks": website_checks} if website_checks else {}),
        "evidence": evidence,
        "assessment": assessment,
        "findings": findings,
    }
