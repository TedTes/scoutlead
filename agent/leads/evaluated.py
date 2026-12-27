from datetime import datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, aliased

from business_attributes.eligibility import DEFAULT_MINIMUM_FACT_CONFIDENCE, eligible_fact_condition
from business_index.eligibility import lead_eligible_business_conditions
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from db.models import BusinessAttributeModel, BusinessModel, LeadEvaluationModel, QueueJobModel
from leads.assessment import INDEPENDENT_POLICY_VERSION, MIN_GOOGLE_REVIEWS, POLICY_VERSION
from leads.opportunity import OPPORTUNITY_SORT_VERSION, make_opportunity_key
from shared.utils import utcnow


def current_evaluation_conditions(*, independent: bool = False):
    return (
        LeadEvaluationModel.rubric_version == (INDEPENDENT_POLICY_VERSION if independent else POLICY_VERSION),
        LeadEvaluationModel.expires_at > utcnow(),
        func.nullif(func.trim(BusinessModel.website_url), "").is_not_distinct_from(
            LeadEvaluationModel.website_url
        ),
    )


def current_google_reviews_meet_minimum(*, now: datetime | None = None):
    reviews = aliased(BusinessAttributeModel, name="current_google_reviews")
    return exists(
        select(reviews.id).where(
            reviews.business_id == BusinessModel.id,
            reviews.attribute_key == "google_review_count",
            reviews.source_provider.in_(GOOGLE_PLACES_SOURCES),
            reviews.value_type == "number",
            reviews.value_number >= MIN_GOOGLE_REVIEWS,
            eligible_fact_condition(
                reviews,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                now=now,
            ),
        ).correlate(BusinessModel)
    )


def current_evaluation_exists(workspace_id: str, *, qualified_only: bool = False, independent: bool = False):
    statement = select(LeadEvaluationModel.business_id).where(
        LeadEvaluationModel.workspace_id == workspace_id,
        LeadEvaluationModel.business_id == BusinessModel.id,
        *current_evaluation_conditions(independent=independent),
    )
    if qualified_only:
        statement = statement.where(LeadEvaluationModel.verdict == "qualified")
        if not independent:
            statement = statement.where(current_google_reviews_meet_minimum())
    return exists(statement.correlate(BusinessModel))


def reviewable_business_ids(workspace_id: str, *, independent: bool = False):
    return (
        select(BusinessModel.id)
        .where(
            current_evaluation_exists(workspace_id, qualified_only=True, independent=independent),
            *lead_eligible_business_conditions(independent=independent),
        )
        .correlate(None)
    )


def save_evaluation(
    session: Session, job: QueueJobModel, *, business_id: str, website_url: str | None,
    review: dict,
) -> None:
    workspace_id = job.payload["workspace_id"]
    current = session.get(LeadEvaluationModel, (workspace_id, business_id))
    if current is None:
        current = LeadEvaluationModel(workspace_id=workspace_id, business_id=business_id)
        session.add(current)
    current.job_id = job.id
    current.website_url = website_url
    current.verdict = review["verdict"]
    current.rubric_version = review["policy_version"]
    update_evaluation_review(current, review)
    now = utcnow()
    current.expires_at = now + timedelta(days=1 if review["verdict"] == "insufficient_evidence" else 30)
    if review["verdict"] == "qualified":
        required_keys = set() if website_url else {"website_status"}
        if review["policy_version"] != INDEPENDENT_POLICY_VERSION:
            required_keys.add("google_review_count")
        expirations = [
            datetime.fromisoformat(item["expires_at"])
            for item in review["evidence"]
            if item["key"] in required_keys and item.get("expires_at")
        ]
        current.expires_at = min([current.expires_at, *expirations])


def update_evaluation_review(current: LeadEvaluationModel, review: dict) -> None:
    current.review = review
    current.opportunity_key = make_opportunity_key(review, stored_url=current.website_url)
    current.opportunity_sort_version = OPPORTUNITY_SORT_VERSION
