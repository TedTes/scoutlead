from datetime import datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from business_index.eligibility import lead_eligible_business_conditions
from db.models import BusinessModel, LeadEvaluationModel, QueueJobModel
from leads.assessment import POLICY_VERSION
from shared.utils import utcnow


REVIEWABLE_VERDICTS = ("qualified", "insufficient_evidence")


def current_evaluation_conditions():
    return (
        LeadEvaluationModel.rubric_version == POLICY_VERSION,
        LeadEvaluationModel.expires_at > utcnow(),
        func.nullif(func.trim(BusinessModel.website_url), "").is_not_distinct_from(
            LeadEvaluationModel.website_url
        ),
    )


def current_evaluation_exists(workspace_id: str, *, verdicts: tuple[str, ...] = ()):
    statement = select(LeadEvaluationModel.business_id).where(
        LeadEvaluationModel.workspace_id == workspace_id,
        LeadEvaluationModel.business_id == BusinessModel.id,
        *current_evaluation_conditions(),
    )
    if verdicts:
        statement = statement.where(LeadEvaluationModel.verdict.in_(verdicts))
    return exists(statement.correlate(BusinessModel))


def reviewable_business_ids(workspace_id: str):
    return (
        select(BusinessModel.id)
        .join(LeadEvaluationModel, LeadEvaluationModel.business_id == BusinessModel.id)
        .where(
            LeadEvaluationModel.workspace_id == workspace_id,
            LeadEvaluationModel.verdict.in_(REVIEWABLE_VERDICTS),
            *current_evaluation_conditions(),
            *lead_eligible_business_conditions(),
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
    current.review = review
    now = utcnow()
    current.expires_at = now + timedelta(days=1 if review["verdict"] == "insufficient_evidence" else 30)
    if review["verdict"] == "qualified":
        required_keys = {"google_review_count"} if website_url else {"google_review_count", "website_status"}
        expirations = [
            datetime.fromisoformat(item["expires_at"])
            for item in review["evidence"]
            if item["key"] in required_keys and item.get("expires_at")
        ]
        current.expires_at = min([current.expires_at, *expirations])
