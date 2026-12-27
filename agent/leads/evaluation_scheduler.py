from datetime import timedelta

from sqlalchemy import and_, exists, func, literal, or_, select

from db.models import (
    AudienceResultModel, BusinessAttributeModel, BusinessModel, BusinessNicheMembershipModel,
    LeadEvaluationModel, LeadModel, NicheModel, ProductModel, QueueJobModel, TerritoryModel,
)
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from job_queue.service import QueueService
from leads.evaluated import current_evaluation_exists, current_google_reviews_meet_minimum
from leads.evaluation import LeadEvaluationService
from outcomes.follow_ups import OUTREACH_ZONE
from shared.errors import ConfigurationError, ConflictError
from shared.utils import utcnow
from territories.matching import ProfileMatchService, profile_uses_google_filters
from website_capture.playwright_provider import VIEWPORTS

HAS_WEBSITE = func.nullif(func.trim(BusinessModel.website_url), "").is_not(None)


def enqueue_lead_evaluations(session, ai, *, daily_limit: int) -> int:
    if not daily_limit:
        return 0
    independent = bool(session.info.get("google_places_paused"))
    # Serialize counting and enqueueing across worker replicas. The transaction
    # contains only database work. Model calls happen when a job is claimed.
    if session.get_bind().dialect.name == "postgresql" and not session.scalar(
        select(func.pg_try_advisory_xact_lock(819_204_017))
    ):
        session.rollback()
        return 0

    now = utcnow()
    day_start = now.astimezone(OUTREACH_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    active = QueueJobModel.status.in_((JobStatus.QUEUED, JobStatus.RUNNING))
    used = session.scalar(select(func.count()).select_from(QueueJobModel).where(
        QueueJobModel.type == JobType.LEAD_EVALUATION,
        QueueJobModel.payload["automatic"].as_boolean().is_(True),
        or_(QueueJobModel.created_at >= day_start, active),
    ))
    remaining = daily_limit - used
    if remaining <= 0:
        session.rollback()
        return 0

    profiles = list(session.scalars(
        select(TerritoryModel).join(NicheModel, NicheModel.id == TerritoryModel.niche_id)
        .join(ProductModel, ProductModel.id == TerritoryModel.product_id)
        .where(TerritoryModel.status == "active", NicheModel.active.is_(True),
               ProductModel.lead_workflow.is_(None),
               TerritoryModel.search_contract["attribute_workflow"]["kind"].as_string().is_(None), ProductModel.archived_at.is_(None),
               TerritoryModel.match_started_at.is_not(None))
        .order_by(TerritoryModel.updated_at.desc(), TerritoryModel.id)
    ))
    queue = QueueRepository(session)
    matcher = ProfileMatchService(session)
    models = {}
    queued = 0
    for profile in profiles:
        if independent and profile_uses_google_filters(profile):
            continue
        workspace = profile.workspace_id
        if workspace not in models:
            estimate = ai.estimate("vetting", workspace_id=workspace, image_count=len(VIEWPORTS))
            models[workspace] = None
            if estimate["model"] and estimate["estimated_micros"] is not None:
                try:
                    ai.client("vetting", model=estimate["model"], workspace_id=workspace, max_attempts=1)
                except ConfigurationError:
                    pass
                else:
                    models[workspace] = estimate["model"]
        model = models[workspace]
        try:
            candidates = matcher.candidate_ids(
                profile=profile, niche_ids=[profile.niche_id], limit=1,
                for_evaluation=True,
                condition=_evaluation_candidate(
                    workspace, profile.product_id, now, include_websites=model is not None, independent=independent,
                ),
            )
        except ConflictError:
            # A legacy saved search without usable geography cannot be matched.
            continue
        for business_id in candidates:
            LeadEvaluationService(session, workspace).enqueue_automatic(business_id, model, queue)
            queued += 1
        if queued >= remaining:
            break
    session.commit()
    return queued


def _evaluation_candidate(workspace: str, product_id: str, now, *, include_websites: bool, independent: bool = False):
    recent_attempt = exists(select(QueueJobModel.id).where(
        QueueJobModel.type == JobType.LEAD_EVALUATION,
        QueueJobModel.payload["workspace_id"].as_string() == workspace,
        QueueJobModel.payload["target"].as_string() == literal("business:") + BusinessModel.id,
        or_(
            QueueJobModel.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
            and_(QueueJobModel.status.in_((JobStatus.FAILED, JobStatus.DEAD_LETTER)),
                 QueueJobModel.updated_at > now - timedelta(days=1)),
        ),
    ).correlate(BusinessModel))
    worked = exists(select(LeadModel.id).where(
        LeadModel.product_id == product_id, LeadModel.business_id == BusinessModel.id,
        or_(LeadModel.shortlisted_at.is_not(None), LeadModel.last_contacted_at.is_not(None),
            LeadModel.review_status == "not_fit"),
    ).correlate(BusinessModel))
    missing_website = exists(select(BusinessAttributeModel.id).where(
        BusinessAttributeModel.business_id == BusinessModel.id,
        BusinessAttributeModel.attribute_key == "website_status",
        BusinessAttributeModel.value_text == "missing",
        or_(BusinessAttributeModel.expires_at.is_(None), BusinessAttributeModel.expires_at > now),
    ).correlate(BusinessModel))
    return and_(
        ~current_evaluation_exists(workspace, independent=independent), ~worked, ~recent_attempt,
        *([] if independent else [current_google_reviews_meet_minimum(now=now)]),
        or_(HAS_WEBSITE, missing_website) if include_websites else and_(~HAS_WEBSITE, missing_website),
    )


def enqueue_searches_with_new_evaluations(session) -> int:
    """Refresh relevant saved searches after a verdict becomes available."""
    new_review = exists(
        select(LeadEvaluationModel.business_id)
        .join(BusinessNicheMembershipModel,
              BusinessNicheMembershipModel.business_id == LeadEvaluationModel.business_id)
        .where(
            LeadEvaluationModel.workspace_id == TerritoryModel.workspace_id,
            LeadEvaluationModel.updated_at > TerritoryModel.match_started_at,
            BusinessNicheMembershipModel.niche_id == TerritoryModel.niche_id,
            or_(
                LeadEvaluationModel.verdict == "qualified",
                exists(select(AudienceResultModel.id).where(
                    AudienceResultModel.audience_id == TerritoryModel.id,
                    AudienceResultModel.business_id == LeadEvaluationModel.business_id,
                    AudienceResultModel.rank_position > 0,
                ).correlate(TerritoryModel, LeadEvaluationModel)),
            ),
        ).correlate(TerritoryModel)
    )
    profiles = list(session.scalars(select(TerritoryModel)
        .join(ProductModel, ProductModel.id == TerritoryModel.product_id).where(
        TerritoryModel.status == "active", ProductModel.lead_workflow.is_(None),
               TerritoryModel.search_contract["attribute_workflow"]["kind"].as_string().is_(None),
        ProductModel.archived_at.is_(None), new_review,
    ).order_by(TerritoryModel.match_started_at, TerritoryModel.id).limit(20)))
    queue = QueueService(session)
    if session.info.get("google_places_paused"):
        profiles = [profile for profile in profiles if not profile_uses_google_filters(profile)]
    for profile in profiles:
        queue.enqueue_audience_run(profile.id, commit=False)
    session.commit()
    return len(profiles)
