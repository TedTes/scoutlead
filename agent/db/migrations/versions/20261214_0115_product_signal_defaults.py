"""Save editable signal defaults for future searches for a product."""

import sqlalchemy as sa
from alembic import op


revision = "20261214_0115"
down_revision = "20261213_0114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("search_signal_defaults", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "search_signal_defaults")
