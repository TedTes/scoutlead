"""Store lead matching settings independently for each product."""

import sqlalchemy as sa
from alembic import op

revision = "20261211_0113"
down_revision = "20261212_account_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("lead_workflow", sa.JSON(), nullable=True))
    op.add_column(
        "products", sa.Column("lead_workflow_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("products", "lead_workflow_version")
    op.drop_column("products", "lead_workflow")
