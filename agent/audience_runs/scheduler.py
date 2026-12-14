from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from db.models import BusinessAttributeModel, BusinessNicheMembershipModel, ProductModel, TerritoryModel
from job_queue.service import QueueService


def enqueue_waiting_audience_runs(session: Session, *, limit: int = 50) -> int:
    """Queue saved searches that are waiting for database-only matching."""
    audiences = list(
        session.scalars(
            select(TerritoryModel)
            .where(TerritoryModel.match_state == "queued")
            .order_by(TerritoryModel.updated_at)
            .limit(limit)
        )
    )
    queue = QueueService(session)
    for audience in audiences:
        queue.enqueue_audience_run(audience.id, commit=False)
    if audiences:
        session.commit()
    return len(audiences)


def enqueue_searches_with_new_attributes(session: Session) -> int:
    """Refresh attribute searches when evidence relevant to their offer changes."""
    searches = session.execute(
        select(TerritoryModel.id, TerritoryModel.search_contract, ProductModel.lead_workflow)
        .join(ProductModel, ProductModel.id == TerritoryModel.product_id)
        .where(
            TerritoryModel.status == "active", ProductModel.archived_at.is_(None),
            TerritoryModel.match_started_at.is_not(None),
            or_(
                ProductModel.lead_workflow.is_not(None),
                TerritoryModel.search_contract["attribute_workflow"]["kind"].as_string()
                == "business_attributes",
            ),
        )
    ).all()
    if not searches:
        return 0
    relevant = or_(*(
        and_(
            TerritoryModel.id == search_id,
            BusinessAttributeModel.attribute_key.in_({
                "business_operational", "google_rating", "google_review_count",
                *(rule["attribute"] for rule in _workflow_rules(contract.get("attribute_workflow") or workflow)),
            }),
        )
        for search_id, contract, workflow in searches
    ))
    new_evidence = exists(
        select(BusinessAttributeModel.id)
        .join(
            BusinessNicheMembershipModel,
            BusinessNicheMembershipModel.business_id == BusinessAttributeModel.business_id,
        )
        .where(
            BusinessNicheMembershipModel.niche_id == TerritoryModel.niche_id,
            BusinessAttributeModel.updated_at > TerritoryModel.match_started_at,
            relevant,
        )
        .correlate(TerritoryModel)
    )
    profiles = session.scalars(
        select(TerritoryModel.id)
        .where(TerritoryModel.status == "active", new_evidence)
        .order_by(TerritoryModel.match_started_at, TerritoryModel.id)
        .limit(20)
    ).all()
    queue = QueueService(session)
    for profile_id in profiles:
        queue.enqueue_audience_run(profile_id, commit=False)
    if profiles:
        session.commit()
    return len(profiles)


def _workflow_rules(workflow: dict):
    return [*workflow["rules"], *workflow.get("exclude_rules", [])]
