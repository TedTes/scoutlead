from typing import Literal

from sqlalchemy import String, and_, case, cast, func, literal, null, select, union_all
from sqlalchemy.orm import Session

from db.models import BusinessModel, LeadEvaluationModel, LeadModel, ProductModel, WorkspaceModel
from leads.evaluated import current_evaluation_conditions


RejectionState = Literal["not_qualified", "medium_fit", "insufficient_evidence", "dismissed", "closed"]


def list_rejected_businesses(
    session: Session, *, query: str | None, state: RejectionState | None, page: int, page_size: int,
) -> dict:
    evaluation = LeadEvaluationModel
    manual = LeadModel
    business = BusinessModel
    records = union_all(
        select(
            evaluation.job_id.label("id"), business.id.label("business_id"),
            business.display_name.label("business_name"), func.coalesce(business.geography, business.market_key).label("market"),
            WorkspaceModel.name.label("workspace"), evaluation.verdict.label("state"),
            evaluation.review["reason"].as_string().label("reason"),
            evaluation.review["assessment"]["review_count"].as_integer().label("review_count"),
            evaluation.review["assessment"]["minimum_reviews"].as_integer().label("minimum_reviews"),
            evaluation.updated_at.label("decided_at"),
            case((and_(*current_evaluation_conditions()), True), else_=False).label("current"),
        ).select_from(evaluation).join(business, business.id == evaluation.business_id)
        .join(WorkspaceModel, WorkspaceModel.id == evaluation.workspace_id)
        .where(evaluation.verdict.in_(("not_qualified", "medium_fit", "insufficient_evidence"))),
        select(
            manual.id, business.id, func.coalesce(business.display_name, manual.company_name),
            func.coalesce(business.geography, business.market_key, manual.geography), WorkspaceModel.name,
            literal("dismissed"), manual.review_note, null(), null(),
            func.coalesce(manual.reviewed_at, manual.updated_at), literal(True),
        ).select_from(manual).outerjoin(business, business.id == manual.business_id)
        .join(ProductModel, ProductModel.id == manual.product_id)
        .join(WorkspaceModel, WorkspaceModel.id == ProductModel.workspace_id)
        .where(manual.review_status == "not_fit"),
        select(
            business.id, business.id, business.display_name,
            func.coalesce(business.geography, business.market_key), cast(null(), String),
            literal("closed"), literal("The business record is marked closed."),
            null(), null(), business.updated_at, literal(True),
        ).where(business.status == "closed"),
    ).subquery()
    statement = select(records)
    if state:
        statement = statement.where(records.c.state == state)
    if query and (term := query.strip()):
        statement = statement.where(records.c.business_name.icontains(term, autoescape=True))
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = session.execute(
        statement.order_by(records.c.decided_at.desc(), records.c.state, records.c.id)
        .offset((page - 1) * page_size).limit(page_size)
    ).mappings()
    return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}
