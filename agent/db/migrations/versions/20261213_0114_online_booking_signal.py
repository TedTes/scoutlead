"""Add a boolean online booking signal to the attribute catalog."""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "20261213_0114"
down_revision = "20261211_0113"
branch_labels = None
depends_on = None

SIGNAL_ID = "attribute_online_booking_present"


def upgrade() -> None:
    table = sa.Table("signal_definitions", sa.MetaData(), autoload_with=op.get_bind())
    now = datetime.now(timezone.utc)
    op.get_bind().execute(table.insert().values(
        id=SIGNAL_ID,
        key="online_booking_present",
        label="Online booking present",
        description="Booking links, widgets, or forms found on inspected website pages.",
        value_type="boolean",
        category="conversion",
        status="active",
        collector_key="website_dom",
        extractor_key="online_booking_present",
        freshness_days=30,
        opportunity_direction="none",
        config={
            "payload_path": "website_enrichment.online_booking_present",
            "auto_publish": True,
            "requires_validation": False,
            "confidence": 95,
        },
        version=1,
        created_at=now,
        updated_at=now,
    ))


def downgrade() -> None:
    bind = op.get_bind()
    definitions = sa.Table("signal_definitions", sa.MetaData(), autoload_with=bind)
    attributes = sa.Table("business_attributes", sa.MetaData(), autoload_with=bind)
    bind.execute(attributes.delete().where(attributes.c.signal_definition_id == SIGNAL_ID))
    bind.execute(definitions.delete().where(definitions.c.id == SIGNAL_ID))
