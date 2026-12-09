from __future__ import annotations

from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from business_attributes.eligibility import DEFAULT_MINIMUM_FACT_CONFIDENCE, eligible_fact_condition
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from db.models import (
    BusinessModel,
    BusinessAttributeModel,
)
from shared.utils import utcnow


def searchable_business_conditions(*, now: datetime | None = None) -> list:
    """Expose active businesses unless current evidence confirms closure.

    Niche and market fit are applied by the caller through memberships. A
    separate validation log is deliberately not part of lead eligibility.
    """
    current_time = now or utcnow()
    conditions = [BusinessModel.status == "active"]
    operational = aliased(BusinessAttributeModel, name="searchable_business_operational")
    conditions.append(
        ~exists(
            select(operational.id).where(
                operational.business_id == BusinessModel.id,
                operational.attribute_key == "business_operational",
                operational.value_type == "boolean",
                operational.value_boolean.is_(False),
                operational.confidence >= 85,
                operational.evidence_hash.is_not(None),
                operational.expires_at.is_not(None),
                operational.expires_at > current_time,
            )
        )
    )
    return conditions


def lead_eligible_business_conditions(*, now: datetime | None = None) -> tuple:
    """Require current Google Places confirmation before offering a business as a lead."""
    operational = aliased(BusinessAttributeModel, name="google_business_operational")
    verified = exists(
        select(operational.id).where(
            operational.business_id == BusinessModel.id,
            operational.attribute_key == "business_operational",
            operational.source_provider.in_(GOOGLE_PLACES_SOURCES),
            operational.value_type == "boolean",
            operational.value_boolean.is_(True),
            eligible_fact_condition(
                operational,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                now=now,
            ),
        ).correlate(BusinessModel)
    )
    return BusinessModel.status == "active", verified
