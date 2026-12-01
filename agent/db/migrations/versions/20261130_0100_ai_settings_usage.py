"""Add shared AI settings and per-attempt usage."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0100"
down_revision = "20261130_0099"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "ai_settings" not in tables:
        op.create_table(
            "ai_settings",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("models", sa.JSON(), nullable=False),
            sa.Column("daily_limit_micros", sa.BigInteger(), nullable=True),
            sa.Column("monthly_limit_micros", sa.BigInteger(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "ai_usage" not in tables:
        op.create_table(
            "ai_usage",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("workflow", sa.String(32), nullable=False),
            sa.Column("task", sa.String(80), nullable=False),
            sa.Column("provider", sa.String(32), nullable=False),
            sa.Column("model", sa.String(100), nullable=False),
            sa.Column("status", sa.String(16), nullable=False),
            sa.Column("cost_micros", sa.BigInteger(), nullable=False),
            sa.Column("usage", sa.JSON(), nullable=False),
        )
        op.create_index("ix_ai_usage_created_at", "ai_usage", ["created_at"])


def downgrade() -> None:
    op.drop_table("ai_usage")
    op.drop_table("ai_settings")
