"""Store outreach events, active reminders, and mailbox sync checkpoints."""

from alembic import op
import sqlalchemy as sa

revision = "20261205_0103"
down_revision = "20261201_0102"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("leads", sa.Column("outreach_stage", sa.String(24)))
    op.add_column("leads", sa.Column("next_follow_up_at", sa.DateTime(timezone=True)))
    op.create_index("ix_leads_next_follow_up_at", "leads", ["next_follow_up_at"])
    op.add_column("leads", sa.Column("follow_up", sa.JSON()))
    with op.batch_alter_table("lead_outcomes") as batch:
        batch.add_column(sa.Column("event_key", sa.String(255)))
        batch.add_column(sa.Column("details", sa.JSON()))
        batch.create_unique_constraint("uq_lead_outcomes_workspace_event", ["workspace_id", "event_key"])
    op.add_column("email_connections", sa.Column("sync_state", sa.JSON()))
    leads = sa.table(
        "leads", sa.column("id"), sa.column("last_contacted_at"),
        sa.column("contact_policy_status"), sa.column("latest_outcome"),
        sa.column("next_follow_up_at", sa.DateTime(timezone=True)),
        sa.column("outreach_stage"), sa.column("follow_up", sa.JSON()),
    )
    outcomes = sa.table(
        "lead_outcomes", sa.column("lead_id"), sa.column("channel"),
        sa.column("follow_up_at", sa.DateTime(timezone=True)),
        sa.column("occurred_at"), sa.column("created_at"), sa.column("id"),
    )
    bind = op.get_bind()
    last = sa.select(
        outcomes.c.lead_id, outcomes.c.channel, outcomes.c.follow_up_at,
        sa.func.row_number().over(
            partition_by=outcomes.c.lead_id,
            order_by=(outcomes.c.occurred_at.desc(), outcomes.c.created_at.desc(), outcomes.c.id.desc()),
        ).label("position"),
    ).subquery()
    pending = bind.execute(sa.select(last.c.lead_id, last.c.channel, last.c.follow_up_at)
        .join(leads, leads.c.id == last.c.lead_id)
        .where(last.c.position == 1, last.c.follow_up_at.is_not(None),
               last.c.channel != "other", leads.c.last_contacted_at.is_not(None),
               leads.c.contact_policy_status == "allowed",
               leads.c.latest_outcome.in_(["contacted", "message_sent", "reached", "voicemail", "no_answer"]))).all()
    for lead_id, channel, due_at in pending:
        bind.execute(leads.update().where(leads.c.id == lead_id).values(
            next_follow_up_at=due_at, outreach_stage="awaiting_reply",
            follow_up={"id": f"legacy:{lead_id}", "step": 0, "channel": channel, "status": "scheduled"},
        ))


def downgrade() -> None:
    op.drop_column("email_connections", "sync_state")
    with op.batch_alter_table("lead_outcomes") as batch:
        batch.drop_constraint("uq_lead_outcomes_workspace_event", type_="unique")
        batch.drop_column("details")
        batch.drop_column("event_key")
    op.drop_column("leads", "follow_up")
    op.drop_index("ix_leads_next_follow_up_at", table_name="leads")
    op.drop_column("leads", "next_follow_up_at")
    op.drop_column("leads", "outreach_stage")
