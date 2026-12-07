from datetime import timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from business_index.eligibility import searchable_business_conditions
from db.models import BusinessModel, LeadEvaluationModel, QueueJobModel
from shared.utils import utcnow
from website_scoring.rubric import RUBRIC_VERSION


def current_evaluation_conditions():
    return (
        LeadEvaluationModel.rubric_version == RUBRIC_VERSION,
        LeadEvaluationModel.expires_at > utcnow(),
        func.nullif(func.trim(BusinessModel.website_url), "").is_not_distinct_from(
            LeadEvaluationModel.website_url
        ),
    )


def current_evaluation_exists(workspace_id: str, *, qualified_only: bool = False):
    statement = select(LeadEvaluationModel.business_id).where(
        LeadEvaluationModel.workspace_id == workspace_id,
        LeadEvaluationModel.business_id == BusinessModel.id,
        *current_evaluation_conditions(),
    )
    if qualified_only:
        statement = statement.where(LeadEvaluationModel.verdict == "qualified")
    return exists(statement.correlate(BusinessModel))


def qualified_business_ids(workspace_id: str):
    return (
        select(BusinessModel.id)
        .join(LeadEvaluationModel, LeadEvaluationModel.business_id == BusinessModel.id)
        .where(
            LeadEvaluationModel.workspace_id == workspace_id,
            LeadEvaluationModel.verdict == "qualified",
            *current_evaluation_conditions(),
            *searchable_business_conditions(),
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
    current.rubric_version = review["rubric_version"]
    current.review = review
    current.expires_at = utcnow() + timedelta(
        days=1 if review["verdict"] == "insufficient_evidence" else 30
    )
