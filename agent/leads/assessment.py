from math import isfinite

from website_scoring.rubric import RUBRIC_VERSION

POLICY_VERSION = f"lead-score-v1:{RUBRIC_VERSION}"
MIN_GOOGLE_REVIEWS = 10
MIN_WEBSITE_COVERAGE = 50
MIN_WEBSITE_OPPORTUNITY = 35


def assess_lead(
    evidence: dict, scorecard: dict | None, *, has_recorded_url: bool, website_url: str | None,
) -> tuple[str, str, dict]:
    """Apply the outreach criteria to observed attributes and website findings."""
    website_status = evidence.get("website_status", {}).get("value")
    ownership = evidence.get("website_ownership", {}).get("value")
    summary = (scorecard or {}).get("summary", {})
    coverage = (
        sum(category["known_points"] for category in summary["categories"] if category["enough_data"])
        if summary and website_url else None
    )
    checks_sufficient = coverage is not None and coverage >= MIN_WEBSITE_COVERAGE
    website_score = None
    if not has_recorded_url:
        if website_status == "missing":
            website_score = 100
            website_detail = "No website found in the available evidence."
        elif website_status == "not_listed":
            website_detail = "The source listing has no website URL. Website status is unconfirmed."
        else:
            website_detail = "Website status is unconfirmed."
    elif not website_url or ownership == "failed":
        website_detail = "The recorded website could not be attributed to this business."
    elif not checks_sufficient or summary.get("opportunity") is None:
        website_detail = "Too few website checks could be assessed."
    else:
        website_score = summary["opportunity"]
        website_detail = "Based on the assessed website checks."

    review_count = evidence.get("google_review_count", {}).get("value")
    if type(review_count) not in {int, float} or not isfinite(review_count) or review_count < 0:
        review_count = None
    elif int(review_count) == review_count:
        review_count = int(review_count)
    else:
        review_count = None

    assessment = {
        "website_score": website_score,
        "website_detail": website_detail,
        "website_coverage": coverage,
        "minimum_website_coverage": MIN_WEBSITE_COVERAGE,
        "minimum_website_score": MIN_WEBSITE_OPPORTUNITY,
        "review_count": review_count,
        "review_points": min(review_count, MIN_GOOGLE_REVIEWS) if review_count is not None else None,
        "minimum_reviews": MIN_GOOGLE_REVIEWS,
    }
    if website_score is None:
        return "insufficient_evidence", website_detail, assessment
    if website_score < MIN_WEBSITE_OPPORTUNITY:
        return "not_qualified", "Website opportunity is below the outreach threshold.", assessment
    if review_count is None:
        return "insufficient_evidence", "A current Google review count is unavailable.", assessment
    if review_count < MIN_GOOGLE_REVIEWS:
        return "medium_fit", "Google review count is below the outreach threshold.", assessment
    return "qualified", "Website opportunity and Google review count meet the outreach thresholds.", assessment
