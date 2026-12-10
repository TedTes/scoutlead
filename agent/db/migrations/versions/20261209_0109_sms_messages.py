"""Persist outbound SMS requests and delivery state."""

import sqlalchemy as sa
from alembic import op


revision = "20261209_0109"
down_revision = "20261209_0108"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sms_messages",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("lead_id", sa.String(64), sa.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_message_id", sa.String(255)),
        sa.Column("sender", sa.String(16), nullable=False),
        sa.Column("recipient", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_by", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "request_id", name="uq_sms_workspace_request"),
        sa.UniqueConstraint("workspace_id", "provider", "provider_message_id", name="uq_sms_provider_message"),
    )
    op.create_index("ix_sms_conversation", "sms_messages", ["workspace_id", "provider", "sender", "recipient"])
    op.create_index("ix_sms_messages_lead_id", "sms_messages", ["lead_id"])


def downgrade() -> None:
    op.drop_table("sms_messages")
