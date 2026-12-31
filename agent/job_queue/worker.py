from datetime import date, datetime, timezone
from time import monotonic, sleep

from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.llm import ModelBillingError
from ai_controls.service import AIBudgetError
from audience_runs.scheduler import enqueue_searches_with_new_attributes
from audience_runs.service import AudienceRunService
from app.config import get_settings
from app.dependencies import AppServices, create_app_services, get_ai_control
from app.service_factory import (
    business_index_pipeline_service,
    business_index_refresh_service,
    campaign_service,
    source_provider_registry,
)
from business_index.scheduler import enqueue_due_business_index_refreshes
from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignRead, CampaignStatus
from campaigns.service import CampaignService
from db.session import create_database
from db.models import (
    CampaignModel,
    QueueJobModel,
    TerritoryModel,
)
from demo_sites.service import DemoGenerationError, generate_demo_draft
from demo_sites.vetting import vet_business
from demo_sites.visit_sync import enqueue_demo_visit_sync, sync_demo_visits
from email_connections.gmail_sync import enqueue_due_mailboxes, sync_mailbox
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from job_queue.service import QueueService
from leads.evaluation import evaluate_lead
from leads.evaluation_scheduler import (
    enqueue_lead_evaluations,
    enqueue_searches_with_new_evaluations,
)
from messages.service import MessageService
from signal_collection.service import SignalCollectionService
from signal_collection.scheduler import enqueue_due_signal_collections
from products.repository import ProductRepository
from products.search_planning import generate_search_plan, plan_sources
from products.signal_suggestions import generate_product_signal_suggestions
from business_index.fit_check import FitChecker, judge_from_ai, quote_reviewer_from_ai
from business_index.public_lists import PublicListReader, extractor_from_ai
from search_specs.assistant import generate_refine, generate_suggestions, mark_assistant_failed
from search_specs.check import list_lookup_source
from source_providers.catalog import TORONTO_LICENCES_PROVIDER_ID
from source_providers.places_retirement import GOOGLE_ONLY_FILTERS, GOOGLE_PAUSED_MESSAGE
from source_requests.service import SourceRequestService
from outcomes.follow_ups import OUTREACH_ZONE
from outcomes.maintenance import run_outcome_maintenance
from shared.logger import configure_logging, get_logger
from territories.scheduler import enqueue_due_territories
from tools.google_places_budget import GooglePlacesRequestLimitReached
from website_capture.playwright_provider import PlaywrightBrowserCapture
from website_capture.service import WebsiteCaptureService
from website_capture.storage import artifact_store_from_settings

logger = get_logger(__name__)
_last_territory_scheduler_tick = 0.0
_last_business_index_scheduler_tick = 0.0
_last_outcome_maintenance_date: date | None = None
_last_evidence_expiry_tick = 0.0
_last_signal_collection_tick = 0.0
_last_demo_vetting_tick = 0.0
_last_lead_evaluation_tick = 0.0
_last_outreach_sync_tick = 0.0


def run_once() -> bool:
    # Keep this entrypoint minimal for the Railway worker process.
    settings = get_settings()
    configure_logging(settings.log_level)
    services = create_app_services(settings)
    if settings.auto_create_tables:
        create_database(services.db.engine)

    generator = services.db.session()
    session = next(generator)
    try:
        _scheduler_tick(session, services)
        queue = QueueRepository(session)
        job = queue.claim_next()
        if job is None:
            return False
        logger.info(
            "job_started job_id=%s job_type=%s attempt=%s",
            job.id,
            job.type,
            job.attempts,
        )
        # Capture queue metadata before executing the job. A failed flush expires
        # ORM attributes and leaves the transaction aborted, so even reading
        # ``job.id`` in the exception handler can otherwise raise a second error
        # and terminate the worker process.
        job_id = job.id
        job_type = job.type
        job_payload = dict(job.payload or {})
        try:
            _execute_job(session, services, job)
        except GooglePlacesRequestLimitReached as exc:
            session.rollback()
            queue.defer(job_id, run_after=exc.reset_at, reason=exc.message)
            logger.info(
                "job_deferred job_id=%s job_type=%s reason=%s run_after=%s",
                job_id, job_type, exc.code, exc.reset_at.isoformat(),
            )
            return True
        except Exception as exc:
            logger.exception("job_failed job_id=%s", job_id)
            # A database error leaves PostgreSQL transactions aborted.  Reset
            # the failed unit of work before trying to persist the queue retry
            # or dead-letter state; otherwise queue.fail() raises
            # InFailedSqlTransaction and terminates the worker.
            session.rollback()
            if _deleted_product_suggestion(session, job_id, job_type):
                return True
            search_chat = (job_type == JobType.PRODUCT_SEARCH_PLAN.value and bool(job_payload.get("search_chat_id"))) or (
                job_type in {JobType.PRODUCT_SEARCH_SUGGEST.value, JobType.PRODUCT_SEARCH_REFINE.value}
            )
            chat_billing_error = search_chat and isinstance(exc, ModelBillingError)
            public_error = exc.message if isinstance(exc, DemoGenerationError) or chat_billing_error or (
                (job_type == JobType.LEAD_EVALUATION.value or search_chat) and isinstance(exc, AIBudgetError)
            ) else None
            failed_job = queue.fail(
                job_id,
                str(exc),
                retry_delay_seconds=None,
                retry=not chat_billing_error and not isinstance(exc, (AIBudgetError, DemoGenerationError)),
                public_error=public_error,
            )
            if failed_job.status in {
                JobStatus.FAILED.value,
                JobStatus.DEAD_LETTER.value,
            } and job_payload.get("source_item_id"):
                _record_source_item_failure(
                    session,
                    source_item_id=str(job_payload["source_item_id"]),
                    job_type=str(job_type),
                    reason=str(exc),
                )
            if (
                failed_job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value}
                and job_type == JobType.BUSINESS_INDEX_REFRESH.value
            ):
                _fail_expanding_campaigns(
                    session,
                    segment_id=str(job_payload["segment_id"]),
                    reason=str(exc),
                )
            if (
                failed_job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value}
                and job_type == JobType.AUDIENCE_RUN.value
            ):
                _fail_audience_run(
                    session,
                    run_id=str(job_payload["audience_run_id"]),
                    reason=str(exc),
                )
            if failed_job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value} and job_type == JobType.PRODUCT_SEARCH_RUN.value:
                _fail_product_search(session, str(job_payload["campaign_id"]))
            if failed_job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value} and job_type in {
                JobType.PRODUCT_SEARCH_SUGGEST.value, JobType.PRODUCT_SEARCH_REFINE.value,
            }:
                mark_assistant_failed(session, str(job_type), dict(job_payload), job_id, public_error)
            return True
        if _deleted_product_suggestion(session, job_id, job_type):
            return True
        queue.complete(job_id)
        logger.info("job_completed job_id=%s job_type=%s", job_id, job_type)
        return True
    finally:
        generator.close()


def _execute_job(
    session: Session,
    services: AppServices,
    job: QueueJobModel,
) -> None:
    if job.type == JobType.MESSAGE_SEND.value:
        MessageService(session=session, email=services.email).send(
            str(job.payload["message_id"])
        )
    elif job.type == JobType.PRODUCT_SIGNAL_SUGGESTIONS.value:
        generate_product_signal_suggestions(session, get_ai_control(services), job)
    elif job.type == JobType.PRODUCT_SEARCH_PLAN.value:
        generate_search_plan(session, get_ai_control(services), job, source_provider_registry(services))
    elif job.type == JobType.PRODUCT_SEARCH_SUGGEST.value:
        generate_suggestions(session, get_ai_control(services), job, source_provider_registry(services))
    elif job.type == JobType.PRODUCT_SEARCH_REFINE.value:
        generate_refine(session, get_ai_control(services), job, source_provider_registry(services))
    elif job.type == JobType.PRODUCT_SEARCH_RUN.value:
        run = session.get(CampaignModel, str(job.payload["campaign_id"]))
        if run is None or run.status != CampaignStatus.EXPANDING.value:
            return
        if run.product.archived_at:
            _fail_product_search(session, run.id)
            return
        provider_registry = source_provider_registry(services)
        inputs = run.source_inputs or {}
        if provider_registry.config("google_places").get("paused") and any(
            (criterion.get("predicate") or {}).get("key") in GOOGLE_ONLY_FILTERS
            for criterion in inputs.get("buyer_criteria", [])
        ):
            CampaignRepository(session).update_status(
                run.id, CampaignStatus.FAILED,
                failure_reason=f"{GOOGLE_PAUSED_MESSAGE} Turn off Google-based filters and run the search again.",
            )
            return
        configured_sources = {provider.id for provider in plan_sources(provider_registry)}
        licences = provider_registry.provider(TORONTO_LICENCES_PROVIDER_ID)
        if licences and licences.enabled:
            configured_sources.add(licences.id)
        listed = (run.source_inputs.get("search_spec") or {}).get("sources") or []
        # A search on public lists alone has no source tasks: its rows are searched for by name during the run,
        # which needs a source that can look a business up.
        country = (run.source_inputs.get("search_spec") or {}).get("country_code")
        lists_runnable = any(source.get("enabled") for source in listed) \
            and list_lookup_source(provider_registry, country) is not None
        if not any(task["provider_id"] in configured_sources for task in run.source_inputs["discovery_tasks"]) \
                and not lists_runnable:
            _fail_product_search(session, run.id)
            return
        refresh = business_index_refresh_service(session=session, services=services)
        if refresh.public_lists is None and any(source.get("enabled") for source in listed):
            refresh.public_lists = PublicListReader(
                extractor_from_ai(get_ai_control(services), workspace_id=run.product.workspace_id,
                                  product_id=run.product_id),
                search=services.search,
            )
        if refresh.fit_checker is None and getattr(services, "llm", None) is not None:
            ai = get_ai_control(services)
            scope = {"workspace_id": run.product.workspace_id, "product_id": run.product_id}
            refresh.fit_checker = FitChecker(
                judge_from_ai(ai, **scope), quote_reviewer=quote_reviewer_from_ai(ai, **scope),
            )
        refresh.refresh(
            run.source_inputs["business_index_segment_id"], job_id=job.id,
            prepared_run=CampaignRead.model_validate(run),
        )
    elif job.type == JobType.AUDIENCE_RUN.value:
        audience = session.get(
            TerritoryModel,
            str(job.payload["audience_run_id"]),
        )
        if audience is None:
            raise ValueError(
                f"saved search not found: {job.payload['audience_run_id']}"
            )
        if audience.product.archived_at:
            return
        AudienceRunService(
            session,
            workspace_id=audience.workspace_id,
        ).process(audience.id)
    elif job.type == JobType.BUSINESS_INDEX_REFRESH.value:
        business_index_pipeline_service(
            session=session,
            services=services,
        ).plan_refresh(
            str(job.payload["segment_id"]),
            processing_mode=str(job.payload.get("processing_mode", "automatic")),
            parent_job_id=job.id,
        )
    elif job.type == JobType.SOURCE_FETCH.value:
        business_index_pipeline_service(
            session=session,
            services=services,
        ).fetch_source(
            str(job.payload["segment_id"]),
            source_index=int(job.payload["source_index"]),
            task_data=dict(job.payload["task"]),
            job_id=job.id,
            processing_mode=str(job.payload.get("processing_mode", "automatic")),
        )
    elif job.type == JobType.BUSINESS_IDENTITY_RESOLVE.value:
        business_index_pipeline_service(
            session=session,
            services=services,
        ).resolve_identity(str(job.payload["source_item_id"]))
    elif job.type == JobType.BUSINESS_OPPORTUNITY_AUDIT.value:
        business_index_pipeline_service(
            session=session,
            services=services,
        ).audit_opportunity(
            (
                str(job.payload["source_item_id"])
                if job.payload.get("source_item_id")
                else None
            ),
            business_id=str(job.payload["business_id"]),
            segment_id=str(job.payload["segment_id"]),
            job_id=job.id,
        )
    elif job.type == JobType.SIGNAL_COLLECTION.value:
        SignalCollectionService(
            session,
            timeout_seconds=services.settings.request_timeout_seconds,
            browser_render_endpoint=services.settings.browser_render_endpoint,
            browser_render_api_key=services.settings.browser_render_api_key,
            pagespeed_api_key=services.settings.pagespeed_api_key,
            pagespeed_api_endpoint=services.settings.pagespeed_api_endpoint,
        ).collect(
            str(job.payload["signal_definition_id"]),
            expected_version=int(job.payload["signal_version"]),
            business_ids=_job_business_ids(job),
        )
    elif job.type == JobType.WEBSITE_CAPTURE.value:
        WebsiteCaptureService(
            session,
            browser=PlaywrightBrowserCapture(
                timeout_seconds=services.settings.website_capture_timeout_seconds,
                max_screenshot_height=services.settings.website_capture_max_height,
            ),
            artifacts=artifact_store_from_settings(services.settings),
            freshness_days=services.settings.website_capture_freshness_days,
        ).capture(str(job.payload["business_id"]))
    elif job.type == JobType.DEMO_GENERATE.value:
        generate_demo_draft(session, services.settings, job)
    elif job.type == JobType.LEGACY_DEMO_BUILD.value:
        return
    elif job.type == JobType.DEMO_VET.value:
        llm = get_ai_control(services).client(
            "vetting", model=job.payload.get("ai_model"), workspace_id=services.settings.demo_workspace_id,
        )
        vet_business(session, services.settings, llm, job)
    elif job.type == JobType.LEAD_EVALUATION.value:
        evaluate_lead(session, get_ai_control(services), job)
    elif job.type == JobType.DEMO_VISIT_SYNC.value:
        sync_demo_visits(session, services.settings, job.payload["lead_id"])
    elif job.type == JobType.GMAIL_SYNC.value:
        sync_mailbox(session, services.settings, job.payload["connection_id"])
    else:
        raise ValueError(f"unknown job type: {job.type}")


def _deleted_product_suggestion(session: Session, job_id: str, job_type: str) -> bool:
    return job_type in {JobType.PRODUCT_SIGNAL_SUGGESTIONS.value, JobType.PRODUCT_SEARCH_PLAN.value,
                        JobType.PRODUCT_SEARCH_RUN.value, JobType.PRODUCT_SEARCH_SUGGEST.value,
                        JobType.PRODUCT_SEARCH_REFINE.value} and session.scalar(
        select(QueueJobModel.id).where(QueueJobModel.id == job_id).with_for_update()
    ) is None


def _job_business_ids(job: QueueJobModel) -> list[str]:
    return [str(value) for value in job.payload.get("business_ids", [])]


def run() -> None:
    _recover_interrupted_jobs()
    while True:
        did_work = run_once()
        if not did_work:
            sleep(2)


def _source_request_service(
    session: Session,
    services: AppServices,
) -> SourceRequestService:
    return SourceRequestService(
        products=ProductRepository(session),
        campaigns=_campaign_service(session=session, services=services),
        llm=services.llm,
        google_places_configured=False,
        search_configured=services.search.is_configured,
        openstreetmap_enabled=services.settings.openstreetmap_enabled,
        apify_source_provider_id=services.settings.apify_source_provider_id,
        apify_source_label=services.settings.apify_source_label,
        apify_sources=services.settings.apify_source_configs,
        source_recipes=services.settings.source_template_configs,
    )


def _recover_interrupted_jobs() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    services = create_app_services(settings)
    if settings.auto_create_tables:
        create_database(services.db.engine)
    generator = services.db.session()
    session = next(generator)
    try:
        recovered = QueueRepository(session).recover_stale_running()
        for job in recovered:
            if job.status in {
                JobStatus.FAILED.value,
                JobStatus.DEAD_LETTER.value,
            } and job.payload.get("source_item_id"):
                _record_source_item_failure(
                    session,
                    source_item_id=str(job.payload["source_item_id"]),
                    job_type=str(job.type),
                    reason=job.last_error or "Background stage stopped before completion.",
                )
            if (
                job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value}
                and job.type == JobType.BUSINESS_INDEX_REFRESH.value
            ):
                _fail_expanding_campaigns(
                    session,
                    segment_id=str(job.payload["segment_id"]),
                    reason=job.last_error or "Background discovery stopped before completion.",
                )
            if (
                job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value}
                and job.type == JobType.AUDIENCE_RUN.value
                and job.payload.get("audience_run_id")
            ):
                _fail_audience_run(
                    session,
                    run_id=str(job.payload["audience_run_id"]),
                    reason=job.last_error
                    or "Audience matching stopped before completion.",
                )
            if job.status in {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value} and job.type == JobType.PRODUCT_SEARCH_RUN.value:
                _fail_product_search(session, str(job.payload["campaign_id"]))
        if recovered:
            logger.warning("recovered_stale_jobs count=%s", len(recovered))
    finally:
        generator.close()


def _fail_expanding_campaigns(session: Session, *, segment_id: str, reason: str) -> None:
    campaigns = CampaignRepository(session)
    rows = session.query(CampaignModel).filter(
        CampaignModel.status == CampaignStatus.EXPANDING.value
    )
    for row in rows:
        if (row.source_inputs or {}).get("business_index_segment_id") != segment_id:
            continue
        if (row.source_inputs or {}).get("buyer_plan_version"):
            continue
        campaigns.update_status(
            row.id,
            CampaignStatus.FAILED,
            failure_reason=reason,
            commit=False,
        )
    session.commit()


def _fail_product_search(session: Session, campaign_id: str) -> None:
    run = session.get(CampaignModel, campaign_id)
    if run is not None and run.status == CampaignStatus.EXPANDING.value:
        CampaignRepository(session).update_status(
            campaign_id, CampaignStatus.FAILED, failure_reason="ScoutLead could not finish this search.",
        )


def _fail_audience_run(session: Session, *, run_id: str, reason: str) -> None:
    audience = session.get(TerritoryModel, run_id)
    if audience is None:
        return
    audience.match_state = "failed"
    audience.match_failure_reason = reason[:2000]
    audience.match_completed_at = datetime.now(timezone.utc)
    session.commit()


def _record_source_item_failure(
    session: Session,
    *,
    source_item_id: str,
    job_type: str,
    reason: str,
) -> None:
    from source_items.repository import SourceItemRepository
    from source_items.schemas import (
        SourceItemDecisionCreate,
        SourceItemDecisionValue,
        SourceItemStage,
        SourceItemState,
    )

    SourceItemRepository(session).add_decision(
        source_item_id,
        SourceItemDecisionCreate(
            stage={
                JobType.BUSINESS_IDENTITY_RESOLVE.value: SourceItemStage.IDENTITY,
                JobType.BUSINESS_OPPORTUNITY_AUDIT.value: SourceItemStage.OPPORTUNITY,
            }.get(job_type, SourceItemStage.IDENTITY),
            decision=SourceItemDecisionValue.FAILED,
            reason=reason,
        ),
        next_state=SourceItemState.FAILED,
        error=reason,
    )


def _campaign_service(*, session: Session, services: AppServices) -> CampaignService:
    return campaign_service(
        session=session,
        services=services,
        workspace_id=None,
    )


def _scheduler_tick(session: Session, services: AppServices) -> None:
    global _last_outreach_sync_tick
    global _last_demo_vetting_tick
    global _last_lead_evaluation_tick
    global _last_business_index_scheduler_tick
    global _last_evidence_expiry_tick
    global _last_signal_collection_tick
    global _last_outcome_maintenance_date, _last_territory_scheduler_tick
    now = monotonic()
    if now - _last_outreach_sync_tick >= 60:
        if getattr(services.settings, "google_oauth_client_id", None):
            enqueue_due_mailboxes(session)
        enqueue_demo_visit_sync(session, services.settings)
        _last_outreach_sync_tick = now
    if now - _last_demo_vetting_tick >= 300:
        job_types = (
            JobType.AUDIENCE_RUN, JobType.LEAD_EVALUATION, JobType.GMAIL_SYNC, JobType.DEMO_VISIT_SYNC,
            JobType.DEMO_GENERATE, JobType.LEGACY_DEMO_BUILD, JobType.DEMO_VET,
            JobType.PRODUCT_SIGNAL_SUGGESTIONS, JobType.PRODUCT_SEARCH_PLAN, JobType.PRODUCT_SEARCH_RUN,
            JobType.PRODUCT_SEARCH_SUGGEST, JobType.PRODUCT_SEARCH_REFINE,
        )
        recovered = QueueRepository(session).recover_stale_running(
            stale_after_seconds=900, job_types=job_types,
        )
        for job in recovered:
            if job.type == JobType.PRODUCT_SEARCH_RUN.value and job.status == JobStatus.DEAD_LETTER.value:
                _fail_product_search(session, str(job.payload["campaign_id"]))
        _last_demo_vetting_tick = now
    if now - _last_lead_evaluation_tick >= 60:
        enqueue_searches_with_new_evaluations(session)
        enqueue_searches_with_new_attributes(session)
        enqueue_lead_evaluations(
            session, get_ai_control(services), daily_limit=services.settings.lead_evaluation_daily_limit,
        )
        _last_lead_evaluation_tick = now
    if (
        services.settings.business_index_scheduler_enabled
        and now - _last_business_index_scheduler_tick >= 60
    ):
        enqueue_due_business_index_refreshes(session)
        _last_business_index_scheduler_tick = now
    if now - _last_evidence_expiry_tick >= 3600:
        _last_evidence_expiry_tick = now
    if (
        services.settings.signal_collection_scheduler_enabled
        and now - _last_signal_collection_tick >= 3600
    ):
        enqueue_due_signal_collections(session, limit=50, batch_size=10)
        _last_signal_collection_tick = now
    today = datetime.now(OUTREACH_ZONE).date()
    if _last_outcome_maintenance_date != today:
        run_outcome_maintenance(
            session,
            no_response_days=services.settings.no_response_days,
        )
        _last_outcome_maintenance_date = today
    if not services.settings.territory_scheduler_enabled:
        return
    if now - _last_territory_scheduler_tick < 60:
        return
    enqueue_due_territories(session)
    _last_territory_scheduler_tick = now


if __name__ == "__main__":
    run()
