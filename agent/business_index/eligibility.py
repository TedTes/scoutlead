from __future__ import annotations

from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from business_attributes.eligibility import DEFAULT_MINIMUM_FACT_CONFIDENCE, eligible_fact_condition
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from db.models import (
    BusinessModel,
    BusinessAttributeModel,
    SourceItemModel,
)
from shared.utils import utcnow


def without_google_inventory():
    """Quarantine mixed canonical fields until cleanup rebuilds them from independent observations."""
    facts = exists(select(BusinessAttributeModel.id).where(
        BusinessAttributeModel.business_id == BusinessModel.id,
        BusinessAttributeModel.source_provider.in_(GOOGLE_PLACES_SOURCES),
    )).correlate(BusinessModel)
    items = exists(select(SourceItemModel.id).where(
        SourceItemModel.business_id == BusinessModel.id,
        SourceItemModel.provider_id.in_(GOOGLE_PLACES_SOURCES),
    )).correlate(BusinessModel)
    return ~facts & ~items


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


def lead_eligible_business_conditions(*, now: datetime | None = None, independent: bool = False) -> tuple:
    """Require current operating evidence from a source allowed for this run."""
    operational = aliased(BusinessAttributeModel, name="lead_business_operational")
    verified = exists(
        select(operational.id).where(
            operational.business_id == BusinessModel.id,
            operational.attribute_key == "business_operational",
            (operational.source_provider.not_in(GOOGLE_PLACES_SOURCES) if independent
             else operational.source_provider.in_(GOOGLE_PLACES_SOURCES)),
            operational.value_type == "boolean",
            operational.value_boolean.is_(True),
            eligible_fact_condition(
                operational,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                now=now,
            ),
        ).correlate(BusinessModel)
    )
    if independent:
        return (*searchable_business_conditions(now=now), without_google_inventory(), verified)
    return BusinessModel.status == "active", verified
