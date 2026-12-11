"""Store a versioned ordering key for saved evaluation findings."""

import sqlalchemy as sa
from alembic import op

from leads.opportunity import OPPORTUNITY_SORT_VERSION, make_opportunity_key


revision = "20261211_0112"
down_revision = "20261210_0111"
branch_labels = None
depends_on = None

BATCH_SIZE = 500


def upgrade() -> None:
    op.add_column("lead_evaluations", sa.Column("opportunity_key", sa.String(64), nullable=True))
    op.add_column("lead_evaluations", sa.Column("opportunity_sort_version", sa.Integer(), nullable=True))
    _backfill(op.get_bind())


def _backfill(bind) -> None:
    evaluations = sa.table(
        "lead_evaluations",
        sa.column("workspace_id", sa.String),
        sa.column("business_id", sa.String),
        sa.column("website_url", sa.Text),
        sa.column("review", sa.JSON),
        sa.column("opportunity_key", sa.String),
        sa.column("opportunity_sort_version", sa.Integer),
    )
    stale = sa.or_(
        evaluations.c.opportunity_sort_version.is_distinct_from(OPPORTUNITY_SORT_VERSION),
        evaluations.c.opportunity_key.is_(None),
    )
    update = (
        evaluations.update()
        .where(
            evaluations.c.workspace_id == sa.bindparam("target_workspace"),
            evaluations.c.business_id == sa.bindparam("target_business"),
            stale,
        )
        .values(opportunity_key=sa.bindparam("new_key"), opportunity_sort_version=OPPORTUNITY_SORT_VERSION)
    )
    while rows := bind.execute(
        sa.select(evaluations).where(stale)
        .order_by(evaluations.c.workspace_id, evaluations.c.business_id).limit(BATCH_SIZE)
    ).mappings().all():
        bind.execute(update, [
            {
                "target_workspace": row.workspace_id,
                "target_business": row.business_id,
                "new_key": make_opportunity_key(row.review, stored_url=row.website_url),
            }
            for row in rows
        ])


def downgrade() -> None:
    op.drop_column("lead_evaluations", "opportunity_sort_version")
    op.drop_column("lead_evaluations", "opportunity_key")
