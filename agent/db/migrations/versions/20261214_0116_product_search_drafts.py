"""Persist reviewed product search drafts independently of saved searches."""

import sqlalchemy as sa
from alembic import op


revision = "20261214_0116"
down_revision = "20261214_0115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("search_draft", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "search_draft")
