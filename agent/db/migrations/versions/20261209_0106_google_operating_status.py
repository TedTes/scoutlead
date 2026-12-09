"""Replace assumed OSM operating status with current cached Places evidence."""

from datetime import timedelta
from itertools import groupby

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from business_attributes.freshness import FACT_TTL_DAYS
from business_attributes.operational import OPERATIONAL_KEY, OSM_SOURCES, explicit_operating_fact
from business_attributes.repository import BusinessAttributeRepository
from business_attributes.source_payloads import source_payload_attribute_key
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from db.models import BusinessAttributeModel
from shared.utils import utcnow


revision = "20261209_0106"
down_revision = "20261208_0105"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    now = utcnow()
    attributes = BusinessAttributeModel.__table__
    # Preserve raw observations and independently corroborated positives.
    bind.execute(
        attributes.delete()
        .where(
            attributes.c.attribute_key == OPERATIONAL_KEY,
            attributes.c.source_provider.in_(OSM_SOURCES),
            attributes.c.value_boolean.is_(True),
            attributes.c.confidence >= 95,
        )
    )

    google_keys = [source_payload_attribute_key(source) for source in GOOGLE_PLACES_SOURCES]
    with Session(bind) as session:
        observations = session.scalars(
            sa.select(BusinessAttributeModel)
            .where(
                attributes.c.attribute_key.in_(google_keys),
                attributes.c.source_provider.in_(GOOGLE_PLACES_SOURCES),
                attributes.c.observed_at >= now - timedelta(days=FACT_TTL_DAYS[OPERATIONAL_KEY]),
            )
            .order_by(attributes.c.business_id, attributes.c.observed_at.desc())
            .execution_options(yield_per=500)
        )
        repository = BusinessAttributeRepository(session)
        for business_id, rows in groupby(observations, key=lambda row: row.business_id):
            fact = explicit_operating_fact(list(rows), now=now)
            if fact is not None:
                repository.upsert(business_id, fact, track_change=False)
        session.flush()


def downgrade() -> None:
    # Preserve the corrected facts and the original provider observations.
    pass
