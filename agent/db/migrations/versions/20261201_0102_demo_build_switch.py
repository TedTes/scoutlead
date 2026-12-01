"""Require a workspace to opt in to manual demo builds."""

from alembic import op
import sqlalchemy as sa


revision = "20261201_0102"
down_revision = "20261201_0101"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("workspaces")
    if not any(column["name"] == "demo_builds_enabled" for column in columns):
        op.add_column(
            "workspaces",
            sa.Column("demo_builds_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    op.drop_column("workspaces", "demo_builds_enabled")
