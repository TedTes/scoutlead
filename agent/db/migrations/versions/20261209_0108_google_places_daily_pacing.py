"""Track the current Pacific day's Places requests on the monthly counter."""

from datetime import datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op


revision = "20261209_0108"
down_revision = "20261209_0107"
branch_labels = None
depends_on = None


def upgrade() -> None:
    name = "google_places_monthly_usage"
    existing = (
        set() if op.get_context().as_sql
        else {column["name"] for column in sa.inspect(op.get_bind()).get_columns(name)}
    )
    if "request_day" not in existing:
        op.add_column(name, sa.Column("request_day", sa.Date()))
    if "requests_used_today" not in existing:
        op.add_column(
            name, sa.Column("requests_used_today", sa.Integer(), nullable=False, server_default="0"),
        )

    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    usage = sa.table(
        name,
        sa.column("month_start", sa.Date()),
        sa.column("requests_used", sa.Integer()),
        sa.column("request_day", sa.Date()),
        sa.column("requests_used_today", sa.Integer()),
    )
    # The old schema cannot attribute requests to individual days. Treat this
    # month's existing usage as already spent today until the next daily reset.
    op.execute(
        usage.update()
        .where(usage.c.month_start == today.replace(day=1), usage.c.request_day.is_(None))
        .values(request_day=today, requests_used_today=usage.c.requests_used)
    )


def downgrade() -> None:
    op.drop_column("google_places_monthly_usage", "requests_used_today")
    op.drop_column("google_places_monthly_usage", "request_day")
