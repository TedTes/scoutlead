"""Store model choices on the workspace."""

from alembic import op
import sqlalchemy as sa


revision = "20261201_0101"
down_revision = "20261130_0100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("workspaces")
    if not any(column["name"] == "ai_models" for column in columns):
        op.add_column("workspaces", sa.Column("ai_models", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("workspaces", "ai_models")
