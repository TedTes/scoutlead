"""Store a current, workspace-scoped lead evaluation separately from queue state."""

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

revision = "20261207_0104"
down_revision = "20261205_0103"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    businesses = sa.Table(
        "businesses", metadata, sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("website_url", sa.Text()),
    )
    workspaces = sa.Table(
        "workspaces", metadata, sa.Column("id", sa.String(255), primary_key=True),
    )
    evaluations = sa.Table(
        "lead_evaluations",
        metadata,
        sa.Column("workspace_id", sa.String(255), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("business_id", sa.String(64), sa.ForeignKey("businesses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("website_url", sa.Text()),
        sa.Column("verdict", sa.String(32), nullable=False),
        sa.Column("rubric_version", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Earlier workers could create the ORM table before Alembic ran.
    bind.execute(sa.schema.CreateTable(evaluations, if_not_exists=True))
    indexes = (
        sa.Index("ix_lead_evaluations_business_id", evaluations.c.business_id),
        sa.Index("ix_lead_evaluations_workspace_updated", evaluations.c.workspace_id,
                 evaluations.c.updated_at),
    )
    for index in indexes:
        bind.execute(sa.schema.CreateIndex(index, if_not_exists=True))
    jobs = sa.table(
        "queue_jobs", sa.column("id"), sa.column("type"), sa.column("status"),
        sa.column("payload", sa.JSON()), sa.column("completed_at", sa.DateTime(timezone=True)),
    )
    workspace_id = jobs.c.payload["workspace_id"].as_string()
    target = jobs.c.payload["target"].as_string()
    now = datetime.now(timezone.utc)
    rows = bind.execute(
        sa.select(jobs.c.id, jobs.c.payload, jobs.c.completed_at, businesses.c.id.label("business_id"),
                  businesses.c.website_url, workspaces.c.id.label("workspace_id"))
        .join(businesses, target == sa.literal("business:") + businesses.c.id)
        .join(workspaces, workspace_id == workspaces.c.id)
        .where(jobs.c.type == "lead.evaluate", jobs.c.status == "completed",
               jobs.c.completed_at >= now - timedelta(days=30))
        .order_by(jobs.c.completed_at.desc(), jobs.c.id.desc())
    ).mappings()
    seen = set()
    restored = []
    for row in rows:
        review = (row.payload or {}).get("review")
        if not isinstance(review, dict):
            continue
        key = (row.workspace_id, row.business_id)
        if key in seen:
            continue
        seen.add(key)
        if not review.get("model") or review.get("rubric_version") != "v2" or review.get("verdict_stale"):
            continue
        verdict = review.get("verdict")
        if verdict not in {"qualified", "medium_fit", "not_qualified", "insufficient_evidence"}:
            continue
        website_url = (row.website_url or "").strip() or None
        page_urls = (review.get("scorecard") or {}).get("page_urls") or []
        if website_url and website_url.rstrip("/") not in {url.rstrip("/") for url in page_urls if isinstance(url, str)}:
            continue
        if not website_url and review.get("scorecard"):
            continue
        expires_at = row.completed_at + timedelta(days=1 if verdict == "insufficient_evidence" else 30)
        if expires_at.replace(tzinfo=expires_at.tzinfo or timezone.utc) <= now:
            continue
        restored.append(dict(
            workspace_id=row.workspace_id, business_id=row.business_id, job_id=row.id,
            website_url=website_url, verdict=verdict, rubric_version="v2", review=review,
            expires_at=expires_at, created_at=now, updated_at=now,
        ))
    if restored:
        insert = sqlite_insert if bind.dialect.name == "sqlite" else postgresql_insert
        # Never overwrite an evaluation already written by the worker.
        bind.execute(
            insert(evaluations).on_conflict_do_nothing(index_elements=["workspace_id", "business_id"]),
            restored,
        )


def downgrade() -> None:
    op.drop_table("lead_evaluations")
