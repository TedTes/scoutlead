"""Store product integration choices and workspace AI usage attribution."""

import sqlalchemy as sa
from alembic import op

revision = "20261212_account_settings"
down_revision = "20261212_anthropic_drafts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    additions = {
        "workspaces": [sa.Column("ai_spending_limits", sa.JSON(), nullable=True)],
        "products": [sa.Column("integration_preferences", sa.JSON(), nullable=True)],
        "ai_usage": [
            sa.Column("workspace_id", sa.String(255), nullable=True),
            sa.Column("product_id", sa.String(64), nullable=True),
        ],
    }
    inspector = sa.inspect(op.get_bind())
    for table, columns in additions.items():
        existing = {column["name"] for column in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)
    if "ix_ai_usage_workspace_created" not in {index["name"] for index in inspector.get_indexes("ai_usage")}:
        op.create_index("ix_ai_usage_workspace_created", "ai_usage", ["workspace_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ai_usage_workspace_created", table_name="ai_usage")
    op.drop_column("ai_usage", "product_id")
    op.drop_column("ai_usage", "workspace_id")
    op.drop_column("products", "integration_preferences")
    op.drop_column("workspaces", "ai_spending_limits")
