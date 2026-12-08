"""Associate workspaces with Stripe customers and their latest Checkout Session."""

import sqlalchemy as sa
from alembic import op

revision = "20261208_0105"
down_revision = "20261207_0104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata = sa.MetaData()
    sa.Table("workspaces", metadata, sa.Column("id", sa.String(255), primary_key=True))
    billing = sa.Table(
        "workspace_billing",
        metadata,
        sa.Column("workspace_id", sa.String(255), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("test_mode", sa.Boolean(), primary_key=True),
        sa.Column("stripe_customer_id", sa.String(255), nullable=False, unique=True),
        sa.Column("stripe_checkout_session_id", sa.String(255)),
    )
    op.execute(sa.schema.CreateTable(billing, if_not_exists=True))


def downgrade() -> None:
    op.drop_table("workspace_billing")
