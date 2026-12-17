"""Store each product's confirmed lead search and buyer suggestions."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_0117"
down_revision = "20261214_0116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    metadata = sa.MetaData()
    sa.Table("products", metadata, sa.Column("id", sa.String(255), primary_key=True))
    sa.Table("workspaces", metadata, sa.Column("id", sa.String(255), primary_key=True))
    specs = sa.Table(
        "product_search_specs",
        metadata,
        sa.Column("product_id", sa.String(255), sa.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("workspace_id", sa.String(255), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("spec", sa.JSON(), nullable=False),
        sa.Column("suggestions", sa.JSON(), nullable=True),
        sa.Column("suggestions_status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("suggestions_error", sa.Text(), nullable=True),
        sa.Column("suggestions_job_id", sa.String(64), nullable=True),
        sa.Column("suggestions_fingerprint", sa.String(64), nullable=True),
        sa.Column("refine_reply", sa.Text(), nullable=True),
        sa.Column("refine_status", sa.String(16), nullable=False, server_default="none"),
        sa.Column("refine_job_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(sa.schema.CreateTable(specs, if_not_exists=True))
    op.create_index("ix_product_search_specs_workspace_id", "product_search_specs", ["workspace_id"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_product_search_specs_workspace_id", table_name="product_search_specs", if_exists=True)
    op.drop_table("product_search_specs")
