"""Add an operator-controlled pause for outbound SMS."""

import sqlalchemy as sa
from alembic import op


revision = "20261210_0110"
down_revision = "20261209_0109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    settings = op.create_table(
        "sms_settings",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("sending_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(settings.insert().values(id="outbound", created_at=sa.func.now(), updated_at=sa.func.now()))


def downgrade() -> None:
    op.drop_table("sms_settings")
