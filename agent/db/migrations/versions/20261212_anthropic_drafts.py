"""Store user-owned Anthropic connections and retire queued demo publishing."""

import sqlalchemy as sa
from alembic import op

revision = "20261212_anthropic_drafts"
down_revision = "20261211_0112"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("anthropic_connections"):
        op.create_table(
            "anthropic_connections",
            sa.Column("user_id", sa.String(255), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("revision", sa.String(64), nullable=False),
            sa.Column("encrypted_api_key", sa.Text(), nullable=False),
            sa.Column("model", sa.String(100), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    op.execute(
        "UPDATE queue_jobs SET status = 'canceled', completed_at = CURRENT_TIMESTAMP, "
        "last_error = 'Automatic demo publishing was retired.' "
        "WHERE type = 'demo.build' AND status = 'queued'"
    )


def downgrade() -> None:
    op.drop_table("anthropic_connections")
