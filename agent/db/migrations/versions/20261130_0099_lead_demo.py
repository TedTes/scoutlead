"""Store a demo on the durable lead."""

from alembic import op
import sqlalchemy as sa


revision = "20261130_0099"
down_revision = "20261116_0098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("leads")
    if not any(column["name"] == "demo" for column in columns):
        op.add_column("leads", sa.Column("demo", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("leads") as batch:
        batch.drop_column("demo")
