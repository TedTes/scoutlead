"""Replace assumed OSM operating status with current cached Places evidence."""

from datetime import timedelta
from itertools import groupby

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from business_attributes.attribute_scoring import score_attribute
from business_attributes.freshness import FACT_TTL_DAYS
from business_attributes.operational import OPERATIONAL_KEY, OSM_SOURCES, explicit_operating_fact
from business_attributes.source_payloads import source_payload_attribute_key
from canonical.business_entity import GOOGLE_PLACES_SOURCES
from db.models import BusinessAttributeDefinitionModel, BusinessAttributeModel
from shared.utils import new_id, utcnow


revision = "20261209_0106"
down_revision = "20261208_0105"
branch_labels = None
depends_on = None

BATCH_SIZE = 200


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
    definitions = BusinessAttributeDefinitionModel.__table__
    definition = bind.execute(
        sa.select(definitions.c.id, definitions.c.opportunity_direction, definitions.c.config)
        .where(definitions.c.key == OPERATIONAL_KEY)
        .limit(1)
    ).one_or_none()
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
        pending = []
        for business_id, rows in groupby(observations, key=lambda row: row.business_id):
            sources = list(rows)
            fact = explicit_operating_fact(sources, now=now)
            if fact is None:
                continue
            source = next(row for row in sources if row.id == fact.source_evidence_id)
            score = score_attribute(
                OPERATIONAL_KEY,
                fact.value,
                opportunity_direction=definition.opportunity_direction if definition else None,
                config=definition.config if definition else None,
            )
            pending.append({
                "id": new_id("business_attribute"),
                "business_id": business_id,
                "attribute_key": OPERATIONAL_KEY,
                "signal_definition_id": definition.id if definition else None,
                "value_type": "boolean",
                "value_text": None,
                "value_number": None,
                "value_boolean": fact.value,
                "value_json": sa.null(),
                "confidence": fact.confidence,
                "opportunity_score": score.score,
                "score_version": score.version,
                "score_reason": score.reason,
                "observed_at": fact.observed_at,
                "expires_at": fact.expires_at,
                "source_provider": source.source_provider,
                "source_external_id": source.source_external_id,
                "source_query_signature": source.source_query_signature,
                "evidence_hash": source.evidence_hash,
                "source_url": source.source_url,
                "evidence": {},
                "created_at": now,
                "updated_at": now,
            })
            if len(pending) == BATCH_SIZE:
                _upsert_batch(bind, attributes, pending)
                pending.clear()
        if pending:
            _upsert_batch(bind, attributes, pending)


def _upsert_batch(bind, attributes, rows) -> None:
    insert = sqlite_insert if bind.dialect.name == "sqlite" else postgresql_insert
    statement = insert(attributes).values(rows)
    incoming = statement.excluded
    updates = {
        key: incoming[key]
        for key in rows[0]
        if key not in {"id", "business_id", "attribute_key", "created_at"}
    }
    updates["signal_definition_id"] = sa.func.coalesce(
        attributes.c.signal_definition_id, incoming.signal_definition_id
    )
    bind.execute(statement.on_conflict_do_update(
        index_elements=[attributes.c.business_id, attributes.c.attribute_key],
        set_=updates,
        where=sa.or_(
            attributes.c.source_provider.is_(None),
            attributes.c.source_provider.not_in(GOOGLE_PLACES_SOURCES),
            attributes.c.observed_at <= incoming.observed_at,
        ),
    ))


def downgrade() -> None:
    # Preserve the corrected facts and the original provider observations.
    pass
