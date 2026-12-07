import importlib
from datetime import timedelta

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from db.base import Base
from db.models import BusinessModel, LeadEvaluationModel, QueueJobModel, WorkspaceModel
from shared.utils import utcnow


@pytest.mark.parametrize("table_exists", [False, True])
def test_lead_evaluation_migration_backfills_without_overwriting_existing_reviews(table_exists):
    engine = sa.create_engine("sqlite:///:memory:")
    evaluations = LeadEvaluationModel.__table__
    with engine.begin() as connection:
        Base.metadata.create_all(
            connection,
            tables=[WorkspaceModel.__table__, BusinessModel.__table__, QueueJobModel.__table__],
        )
        now = utcnow()
        connection.execute(WorkspaceModel.__table__.insert(), {"id": "workspace-a", "name": "Workspace A"})
        connection.execute(BusinessModel.__table__.insert(), [
            {"id": business_id, "display_name": business_id, "normalized_name": business_id,
             "first_seen_at": now, "last_seen_at": now}
            for business_id in ("business-a", "business-b")
        ])
        review = {"verdict": "qualified", "rubric_version": "v2", "model": "test"}
        connection.execute(QueueJobModel.__table__.insert(), [
            {"id": f"old-{business_id}", "type": "lead.evaluate", "status": "completed",
             "attempts": 1, "max_attempts": 1, "run_after": now, "completed_at": now,
             "payload": {"workspace_id": "workspace-a", "target": f"business:{business_id}",
                         "review": review}}
            for business_id in ("business-a", "business-b")
        ])
        if table_exists:
            evaluations.create(connection)
            connection.execute(evaluations.insert(), {
                "workspace_id": "workspace-a", "business_id": "business-a", "job_id": "new-evaluation",
                "verdict": "not_qualified", "rubric_version": "v2",
                "expires_at": now + timedelta(days=30), "review": {**review, "verdict": "not_qualified"},
            })

        migration = importlib.import_module("db.migrations.versions.20261207_0104_lead_evaluations")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()

        results = connection.execute(
            sa.select(evaluations.c.business_id, evaluations.c.job_id, evaluations.c.verdict)
            .order_by(evaluations.c.business_id)
        ).all()
        first = ("business-a", "new-evaluation", "not_qualified") if table_exists else (
            "business-a", "old-business-a", "qualified"
        )
        assert results == [first, ("business-b", "old-business-b", "qualified")]
        assert {index["name"] for index in sa.inspect(connection).get_indexes("lead_evaluations")} == {
            "ix_lead_evaluations_business_id", "ix_lead_evaluations_workspace_updated",
        }
