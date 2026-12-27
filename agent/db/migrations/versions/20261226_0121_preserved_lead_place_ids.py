"""Add fields for retained leads whose business details are unavailable."""

from alembic import op
import sqlalchemy as sa

revision = "20261226_0121"
down_revision = "20261224_0120"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("leads", sa.Column("google_place_id", sa.String(255), nullable=True))
    op.add_column("leads", sa.Column("business_details_unavailable", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("leads", "business_details_unavailable")
    op.drop_column("leads", "google_place_id")
