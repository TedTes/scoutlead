"""Apply findings-based qualification to saved website evaluations."""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

from leads.assessment import assess_lead, normalize_review

revision = "20261210_0111"
down_revision = "20261210_0110"
branch_labels = None
depends_on = None

OLD_POLICY = "lead-score-v1:v2"
NEW_POLICY = "lead-findings-v1:v2"

evaluations = sa.table(
    "lead_evaluations",
    sa.column("workspace_id", sa.String),
    sa.column("business_id", sa.String),
    sa.column("website_url", sa.Text),
    sa.column("verdict", sa.String),
    sa.column("rubric_version", sa.String),
    sa.column("expires_at", sa.DateTime(timezone=True)),
    sa.column("review", sa.JSON),
    sa.column("updated_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    while rows := bind.execute(
        sa.select(evaluations)
        .where(evaluations.c.rubric_version == OLD_POLICY)
        .order_by(evaluations.c.workspace_id, evaluations.c.business_id)
        .limit(500)
    ).mappings().all():
        for row in rows:
            review = normalize_review(row.review, stored_url=row.website_url)
            evidence = {item["key"]: item for item in review["evidence"]}
            verdict, reason, assessment = assess_lead(
                evidence, review.get("website_checks"),
                has_recorded_url=bool(row.website_url), website_url=review.get("website_url"),
            )
            if review.get("verdict_stale"):
                verdict, reason = row.verdict, "Corrected website findings are awaiting review."
            expires_at = row.expires_at.replace(tzinfo=row.expires_at.tzinfo or timezone.utc)
            if verdict == "qualified":
                required_keys = {"google_review_count"} if row.website_url else {"google_review_count", "website_status"}
                for key in required_keys:
                    if expiry := evidence.get(key, {}).get("expires_at"):
                        timestamp = datetime.fromisoformat(expiry)
                        expires_at = min(expires_at, timestamp.replace(tzinfo=timestamp.tzinfo or timezone.utc))
            review.update(verdict=verdict, reason=reason, assessment=assessment, policy_version=NEW_POLICY)
            bind.execute(
                evaluations.update()
                .where(
                    evaluations.c.workspace_id == row.workspace_id,
                    evaluations.c.business_id == row.business_id,
                    evaluations.c.rubric_version == OLD_POLICY,
                )
                .values(rubric_version=NEW_POLICY, verdict=verdict, review=review, expires_at=expires_at,
                        updated_at=now if verdict != row.verdict else row.updated_at)
            )


def downgrade() -> None:
    # Earlier code can rerun its own qualification policy using fresh evidence.
    op.execute(
        evaluations.update()
        .where(evaluations.c.rubric_version == NEW_POLICY)
        .values(rubric_version=OLD_POLICY, expires_at=sa.func.now())
    )
