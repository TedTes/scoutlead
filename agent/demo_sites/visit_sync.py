from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from db.models import LeadModel, LeadOutcomeModel, ProductModel
from demo_sites.attribution import TAG_CHANNELS, TOUCH_TAG
from demo_sites.cloudflare import DemoCloudflare
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from outcomes.follow_ups import REPLYABLE
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel, OutcomeSource
from outcomes.service import OutcomeService
from shared.utils import utcnow


VISIT_SYNC_INTERVAL = timedelta(minutes=15)


def enqueue_demo_visit_sync(session, settings) -> None:
    if not getattr(settings, "demo_workspace_id", None) or not DemoCloudflare(settings).can_read:
        return
    marker = LeadModel.demo["visit_sync_at"].as_string()
    cutoff = (utcnow() - VISIT_SYNC_INTERVAL).isoformat()
    leads = session.scalars(
        select(LeadModel.id).join(ProductModel, ProductModel.id == LeadModel.product_id)
        .where(ProductModel.workspace_id == settings.demo_workspace_id,
               LeadModel.demo["slug"].as_string().is_not(None),
               or_(LeadModel.last_contacted_at.is_not(None), LeadModel.shortlisted_at.is_not(None)),
               or_(marker.is_(None), marker < cutoff))
        .order_by(marker.asc().nullsfirst(), LeadModel.id).limit(20)
    ).all()
    queue = QueueRepository(session)
    for lead_id in leads:
        queue.enqueue_once(JobType.DEMO_VISIT_SYNC, {"lead_id": lead_id}, dedupe_key=lead_id, commit=False)
    session.commit()


def sync_demo_visits(session, settings, lead_id: str) -> None:
    lead = session.scalar(select(LeadModel).join(ProductModel, ProductModel.id == LeadModel.product_id)
                          .where(LeadModel.id == lead_id, ProductModel.workspace_id == settings.demo_workspace_id))
    if not lead or not (slug := (lead.demo or {}).get("slug")):
        return
    cursor = (lead.demo or {}).get("visit_cursor") or [int((utcnow() - timedelta(days=30)).timestamp() * 1000), ""]
    session.rollback()
    rows = DemoCloudflare(settings).visits(slug, after=tuple(cursor))
    lead = session.get(LeadModel, lead_id, with_for_update=True)
    if not lead or (lead.demo or {}).get("slug") != slug:
        return
    workspace = settings.demo_workspace_id
    outcomes = OutcomeService(session, workspace_id=workspace)
    event_keys = [f"demo-visit:{lead_id}:{row['id']}" for row in rows]
    existing = {
        row.event_key: row for row in session.scalars(select(LeadOutcomeModel).where(
            LeadOutcomeModel.workspace_id == workspace, LeadOutcomeModel.event_key.in_(event_keys),
        ))
    } if event_keys else {}
    tags = {row.get("src") for row in rows if TOUCH_TAG.fullmatch(row.get("src") or "")}
    owners = {}
    if tags:
        claims = session.execute(select(
            LeadOutcomeModel.lead_id, LeadOutcomeModel.details["touch_token"].as_string().label("token"),
        ).where(LeadOutcomeModel.workspace_id == workspace, LeadOutcomeModel.outcome.in_(REPLYABLE),
                LeadOutcomeModel.details["touch_token"].as_string().in_(tags)))
        for claim in claims:
            owners.setdefault(claim.token, set()).add(claim.lead_id)
    for row, event_key in zip(rows, event_keys):
        tag = row.get("src") or ""
        exact = TOUCH_TAG.fullmatch(tag)
        if exact and tag in owners and lead_id not in owners[tag]:
            if event_key in existing:
                session.delete(existing[event_key])
            continue
        channel = TAG_CHANNELS.get(tag[0]) if exact else TAG_CHANNELS.get(tag, tag)
        visit_class = "tagged" if channel in {"email", "text", "instagram"} else "visit"
        if (row.get("burst") or 0) >= 4:
            visit_class = "likely_automated"
        details = {
            "touch_token": tag if exact else None,
            "visit_class": visit_class,
            "duration_seconds": row.get("seconds") or 0,
        }
        if event_key in existing:
            existing[event_key].details = details
        else:
            outcomes.record(
                lead_id, LeadOutcomeCreate(
                    outcome=LeadOutcome.DEMO_VISIT, source=OutcomeSource.SYSTEM,
                    channel=channel if channel in set(OutcomeChannel) else OutcomeChannel.OTHER,
                    occurred_at=datetime.fromtimestamp(row["started_at"] / 1000, timezone.utc),
                    event_key=event_key, details=details,
                ), commit=False,
            )
    next_cursor = [rows[-1]["last_at"], rows[-1]["id"]] if rows else cursor
    lead.demo = {**lead.demo, "visit_cursor": next_cursor, "visit_sync_at": utcnow().isoformat()}
    session.commit()
