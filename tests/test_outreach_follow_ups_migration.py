from datetime import datetime, timezone
from importlib import import_module

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_upgrade_preserves_existing_follow_up_and_leaves_unlogged_leads_alone():
    engine = sa.create_engine("sqlite:///:memory:")
    now = datetime(2026, 12, 5, 15, tzinfo=timezone.utc)
    migration = import_module("db.migrations.versions.20261205_0103_outreach_follow_ups")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE leads (id VARCHAR PRIMARY KEY, last_contacted_at DATETIME, "
            "contact_policy_status VARCHAR, latest_outcome VARCHAR)"
        )
        connection.exec_driver_sql(
            "CREATE TABLE lead_outcomes (id VARCHAR PRIMARY KEY, workspace_id VARCHAR, lead_id VARCHAR, "
            "channel VARCHAR, follow_up_at DATETIME, occurred_at DATETIME, created_at DATETIME)"
        )
        connection.exec_driver_sql("CREATE TABLE email_connections (id VARCHAR PRIMARY KEY)")
        for lead_id in ("scheduled", "unlogged", "replied"):
            connection.execute(sa.text(
                "INSERT INTO leads VALUES (:id, :now, 'allowed', :outcome)"
            ), {"id": lead_id, "now": now, "outcome": "replied_positive" if lead_id == "replied" else "contacted"})
        for lead_id in ("scheduled", "replied"):
            connection.execute(sa.text(
                "INSERT INTO lead_outcomes VALUES (:id, 'workspace', :id, 'phone', :now, :now, :now)"
            ), {"id": lead_id, "now": now})

        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            rows = connection.execute(sa.text(
                "SELECT id, outreach_stage, next_follow_up_at FROM leads ORDER BY id"
            )).all()
            assert rows[0] == ("replied", None, None)
            assert rows[1].id == "scheduled" and rows[1].outreach_stage == "awaiting_reply" and rows[1].next_follow_up_at
            assert rows[2] == ("unlogged", None, None)
            migration.downgrade()
            assert {column["name"] for column in sa.inspect(connection).get_columns("leads")} == {
                "id", "last_contacted_at", "contact_policy_status", "latest_outcome",
            }
