"""Persist a shared monthly Google Places request count."""

import sqlalchemy as sa
from alembic import op


revision = "20261209_0107"
down_revision = "20261209_0106"
branch_labels = None
depends_on = None


def upgrade() -> None:
    usage = sa.Table(
        "google_places_monthly_usage",
        sa.MetaData(),
        sa.Column("month_start", sa.Date(), primary_key=True),
        sa.Column("requests_used", sa.Integer(), nullable=False),
    )
    op.execute(sa.schema.CreateTable(usage, if_not_exists=True))


def downgrade() -> None:
    op.drop_table("google_places_monthly_usage")
