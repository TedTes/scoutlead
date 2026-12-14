from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import LeadModel, ProductModel


DISMISSED_REVIEW_STATUS = "not_fit"


def dismissed_business_ids(
    session: Session,
    *,
    workspace_id: str,
    product_id: str,
) -> set[str]:
    """Return dismissed businesses for this offer across its saved searches."""
    lead_business_ids = session.scalars(
        select(LeadModel.business_id)
        .join(ProductModel, ProductModel.id == LeadModel.product_id)
        .where(
            ProductModel.workspace_id == workspace_id,
            LeadModel.product_id == product_id,
            LeadModel.business_id.is_not(None),
            LeadModel.review_status == DISMISSED_REVIEW_STATUS,
        )
    )
    return {
        business_id
        for business_id in lead_business_ids
        if business_id
    }


def apply_business_review_status(
    session: Session,
    *,
    workspace_id: str,
    product_id: str,
    business_id: str,
    review_status: str,
    reviewed_at: datetime,
) -> None:
    """Apply a review decision to this offer's leads for one business."""
    leads = session.scalars(
        select(LeadModel)
        .join(ProductModel, ProductModel.id == LeadModel.product_id)
        .where(
            ProductModel.workspace_id == workspace_id,
            LeadModel.product_id == product_id,
            LeadModel.business_id == business_id,
        )
    )
    for lead in leads:
        lead.review_status = review_status
        lead.reviewed_at = reviewed_at
        if review_status == DISMISSED_REVIEW_STATUS:
            lead.shortlisted_at = None
