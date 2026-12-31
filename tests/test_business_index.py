from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from business_index.refresh import (
    BusinessIndexRefreshService,
    _audit_candidate_priority,
    _canonical_contact_email,
    _canonical_website_url,
    _indexed_row,
    _observation_has_website,
    _round_robin_unique,
)
from business_index.pipeline import BusinessIndexPipelineService
from business_index.repository import BusinessIndexRepository
from business_index.scheduler import (
    _segments_awaiting_admin_review,
    enqueue_due_business_index_refreshes,
)
from campaigns.service import CampaignService
from campaigns.schemas import CampaignRead
from db.models import (
    BusinessIndexSegmentModel,
    BusinessNicheMembershipModel,
    NicheModel,
    QueueJobModel,
    SourceItemModel,
)
from db.session import create_database
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from job_queue.service import QueueService
from products.repository import ProductRepository
from leads.repository import LeadRepository
from run_diagnostics.service import build_run_diagnostics
from seeding.service import BusinessSeedService
from shared.utils import utcnow
from source_requests.schemas import SourceRequestCreate, SourceTask
from source_requests.service import SourceRequestService
from territories.opportunity_audit import BusinessOpportunityAuditor
from tests.test_business_seeding import painting_seed
from tests.test_smoke_campaign import FakeWorkflowLLM
from tests.test_source_requests import FakeEmbeddingClient, _product
from tools.base import ToolResult, ToolSlot
from tools.browser import DirectHttpBrowserTool
from tools.search import SearchTool


class RecordingSourceRegistry:
    def __init__(self) -> None:
        self.calls = []

    def run(self, source, context):
        self.calls.append(source)
        suffix = len(self.calls)
        return ToolResult(
            provider=source.provider_id,
            slot=ToolSlot.DISCOVERY,
            confidence=80,
            data=[
                {
                    "title": f"Independent Painter {suffix}",
                    "url": None,
                    "snippet": "Independent residential painting contractor",
                    "geography": "Toronto, ON",
                    "contact_email": None,
                    "source": source.provider_id,
                    "raw": {
                        "id": f"{source.provider_id}-{suffix}",
                        "businessStatus": "OPERATIONAL",
                        "nationalPhoneNumber": f"41655500{suffix:02d}",
                        "googleMapsUri": f"https://maps.example/{suffix}",
                    },
                }
            ],
        )


class EmptySourceRegistry:
    def run(self, source, context):
        return ToolResult(
            provider=source.provider_id,
            slot=ToolSlot.DISCOVERY,
            confidence=80,
            data=[],
        )


def test_segment_reuses_legacy_abbreviation_and_uses_canonical_keys_for_new_rows() -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as session:
        repo = BusinessIndexRepository(session)
        created = repo.resolve_or_create_segment(
            business_category="Law firms",
            market_label="Toronto, ON, Canada",
            source_plan=[],
            target_business_count=25,
        )
        assert created.market_key == "toronto ontario canada"

        created.market_key = "toronto on canada"
        session.commit()
        reused = repo.resolve_or_create_segment(
            niche_id=created.niche_id,
            business_category="Law firms",
            market_label="Toronto, Ontario, Canada",
            source_plan=[],
            target_business_count=25,
        )
        assert reused.id == created.id
        assert list(session.scalars(select(BusinessIndexSegmentModel.id))) == [created.id]


def test_review_first_admin_job_blocks_scheduled_refresh_until_released() -> None:
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as session:
        job = QueueJobModel(
            id="job_admin_review",
            type=JobType.BUSINESS_INDEX_REFRESH.value,
            payload={
                "segment_id": "segment_review",
                "admin_requested": True,
                "processing_mode": "review_first",
            },
            status="completed",
            attempts=1,
            max_attempts=3,
            run_after=utcnow(),
            completed_at=utcnow(),
        )
        session.add(job)
        session.commit()

        assert _segments_awaiting_admin_review(session) == {"segment_review"}

        job.payload = {**job.payload, "review_state": "approved"}
        session.commit()

        assert _segments_awaiting_admin_review(session) == set()


def test_refresh_candidate_order_interleaves_providers_before_existing_inventory() -> None:
    assert _round_robin_unique(
        [["google-1", "google-2", "shared"], ["osm-1", "shared", "osm-2"]],
        ["existing-1", "google-1"],
    ) == [
        "google-1",
        "osm-1",
        "google-2",
        "shared",
        "osm-2",
        "existing-1",
    ]


def test_only_structured_business_sources_set_canonical_website() -> None:
    assert (
        _canonical_website_url(
            "https://official-painter.example",
            provider_id="google_places",
        )
        == "https://official-painter.example"
    )
    assert (
        _canonical_website_url(
            "https://search.example/unrelated-result",
            provider_id="configured_search",
        )
        is None
    )


def test_only_structured_business_sources_set_canonical_contact_email() -> None:
    assert (
        _canonical_contact_email(
            "owner@official-painter.example",
            provider_id="openstreetmap",
        )
        == "owner@official-painter.example"
    )
    assert (
        _canonical_contact_email(
            "directory@example.test",
            provider_id="configured_search",
        )
        is None
    )
    # The web search's site check read it from the business's own site.
    assert _canonical_contact_email(
        "hello@shop.example", provider_id="configured_search", raw={"business_proof": "site_contact"},
    ) == "hello@shop.example"


def test_web_search_index_only_records_discovery_after_site_screening() -> None:
    task = SourceTask(
        provider_id="configured_search",
        query="photography Toronto",
        max_results=5,
        reason="Discover photographers",
    )
    for proof in ("site_contact", None):
        row = _indexed_row(
            {"title": "Studio", "url": "https://studio.example", "raw": {"business_proof": proof}},
            task=task,
            segment_id="segment",
            niche_id="niche",
            market_label="Toronto",
            fetched_at=utcnow(),
        )
        assert row["raw"].get("discovery_provider_id") == ("configured_search" if proof else None)


def test_shared_segment_survives_product_deletion_and_keeps_first_source_plan() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as session:
        products = ProductRepository(session)
        first_product = products.create(_product())
        second_product = products.create(
            _product().model_copy(update={"product_name": "Second offer"})
        )
        niche = NicheModel(
            id="niche_shared_painters",
            slug="shared_painters",
            label="Shared painters",
            category="painting contractor",
            default_query="painters",
            active=True,
            signal_vocabulary=[],
        )
        session.add(niche)
        session.commit()
        segments = BusinessIndexRepository(session)

        first = segments.resolve_or_create_segment(
            niche_id=niche.id,
            business_category=niche.category,
            market_label="Toronto",
            source_plan=[{"provider_id": "google_places", "query": "painters Toronto"}],
            target_business_count=25,
        )
        second = segments.resolve_or_create_segment(
            niche_id=niche.id,
            business_category=niche.category,
            market_label="Toronto",
            source_plan=[{"provider_id": "openstreetmap", "query": "painters Toronto"}],
            target_business_count=40,
        )
        QueueService(session).enqueue_business_index_refresh(
            segment_id=first.id,
            requested_deficit=40,
        )

        assert first.id == second.id
        assert not hasattr(first, "product_id")
        assert first.source_plan == [
            {"provider_id": "google_places", "query": "painters Toronto"}
        ]
        assert first.target_business_count == 40

        products.delete(first_product.id)
        products.delete(second_product.id)

        assert session.get(type(first), first.id) is not None
        refresh_job = session.query(QueueJobModel).one()
        assert refresh_job.payload["segment_id"] == first.id
def test_google_observation_finds_website_in_nested_provider_payload() -> None:
    assert _observation_has_website(
        {
            "provider_id": "google_places",
            "provider_payload": {
                "raw": {
                    "websiteUri": "https://www.prestigepaintinggta.ca/",
                }
            },
        }
    )


def test_audit_prioritizes_google_website_conflicts_for_repair() -> None:
    context = {
        "google_missing_ids": {"conflict", "new-missing"},
        "conflicting_website_ids": {"conflict"},
        "audited_ids": {"conflict"},
    }

    conflict = _audit_candidate_priority(
        "conflict",
        **context,
        has_website=True,
        position=2,
    )
    new_missing = _audit_candidate_priority(
        "new-missing",
        **context,
        has_website=False,
        position=1,
    )
    ordinary = _audit_candidate_priority(
        "ordinary",
        **context,
        has_website=False,
        position=0,
    )

    assert conflict < new_missing < ordinary


def test_scheduled_refresh_runs_every_provider_and_populates_the_shared_index() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        product = ProductRepository(session).create(_product())
        campaigns = CampaignService(
            session=session,
            llm=FakeWorkflowLLM(),
            search_tool=SearchTool(),
            browser=DirectHttpBrowserTool(timeout_seconds=0.1),
            embedding=FakeEmbeddingClient(),
        )
        request_service = SourceRequestService(
            products=ProductRepository(session),
            campaigns=campaigns,
            llm=FakeWorkflowLLM(),
            google_places_configured=True,
            search_configured=True,
            openstreetmap_enabled=True,
        )
        created = request_service.create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent painters in Toronto without a website",
                max_results=5,
            )
        )
        segment_id = created.run.source_inputs["business_index_segment_id"]
        segment = BusinessIndexRepository(session).get(segment_id)
        assert segment is not None
        session.add(
            NicheModel(
                id="niche_ambiguous_painters",
                slug="ambiguous_painters",
                label=segment.niche.label,
                category=segment.niche.category,
                default_query=segment.niche.default_query,
                active=True,
                signal_vocabulary=[],
            )
        )
        session.commit()
        scheduled_before_refresh = enqueue_due_business_index_refreshes(session)
        jobs_before_refresh = session.query(QueueJobModel).count()
        registry = RecordingSourceRegistry()

        summary = BusinessIndexRefreshService(
            session=session,
            registry=registry,
            campaigns=campaigns,
            auditor=BusinessOpportunityAuditor(
                session=session,
                verifier=None,
                search=SearchTool(),
                timeout_seconds=0.1,
            ),
            embedding=FakeEmbeddingClient(),
        ).refresh(segment_id)

        next_search = request_service.create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent painters in Toronto without a website",
                max_results=5,
            )
        )

        refreshed_run = campaigns.get(created.run.id)
        leads = LeadRepository(session).list_by_campaign(next_search.run.id)
        segment = BusinessIndexRepository(session).get(segment_id)
        job = session.query(QueueJobModel).one()
        scheduled = enqueue_due_business_index_refreshes(session)
        queued_job_count = session.query(QueueJobModel).count()
        diagnostics = build_run_diagnostics(
            session,
            run=CampaignRead.model_validate(refreshed_run),
            final_results=[],
        )
        source_items = session.query(SourceItemModel).all()
        decided_source_items = [item for item in source_items if item.decision is not None]

    assert [call.provider_id for call in registry.calls] == [
        "google_places",
        "openstreetmap",
    ]
    assert all(call.config["limit"] == 25 for call in registry.calls)
    assert summary["successful_source_count"] == 2
    assert summary["filled_campaign_count"] == 0
    assert refreshed_run.status == "completed"
    assert len(leads) == 2
    assert all(
        lead.raw_sources[0]["raw"]["search_match"]["status"] == "unknown"
        for lead in leads
    )
    assert segment is not None
    assert len(segment.source_state) == 2
    assert job.type == "business_index.refresh"
    assert scheduled_before_refresh == 1
    assert jobs_before_refresh == 1
    assert scheduled == 0
    assert queued_job_count == 1
    assert diagnostics.retention == "exact"
    assert diagnostics.summary["final"] == 0
    assert len(source_items) == 2
    assert all(item.state == "audit_pending" for item in source_items)
    assert len(decided_source_items) == 2


def test_staged_refresh_processes_fetch_identity_and_audit_jobs() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        product = ProductRepository(session).create(_product())
        campaigns = CampaignService(
            session=session,
            llm=FakeWorkflowLLM(),
            search_tool=SearchTool(),
            browser=DirectHttpBrowserTool(timeout_seconds=0.1),
            embedding=FakeEmbeddingClient(),
        )
        created = SourceRequestService(
            products=ProductRepository(session),
            campaigns=campaigns,
            google_places_configured=True,
            search_configured=True,
            openstreetmap_enabled=True,
        ).create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent painters in Toronto without a website",
                max_results=5,
            )
        )
        segment_id = created.run.source_inputs["business_index_segment_id"]
        pipeline = BusinessIndexPipelineService(
            session=session,
            registry=RecordingSourceRegistry(),
            campaigns=campaigns,
            auditor=BusinessOpportunityAuditor(
                session=session,
                verifier=None,
                search=SearchTool(),
                timeout_seconds=0.1,
            ),
            embedding=FakeEmbeddingClient(),
        )

        planned = pipeline.plan_refresh(segment_id)
        processed_types = []
        queue = QueueRepository(session)
        for _ in range(30):
            job = queue.claim_next()
            if job is None:
                break
            processed_types.append(job.type)
            if job.type == JobType.SOURCE_FETCH.value:
                pipeline.fetch_source(
                    segment_id,
                    source_index=int(job.payload["source_index"]),
                    task_data=job.payload["task"],
                    job_id=job.id,
                )
            elif job.type == JobType.BUSINESS_IDENTITY_RESOLVE.value:
                pipeline.resolve_identity(job.payload["source_item_id"])
            elif job.type == JobType.BUSINESS_OPPORTUNITY_AUDIT.value:
                pipeline.audit_opportunity(
                    job.payload["source_item_id"],
                    business_id=job.payload["business_id"],
                    job_id=job.id,
                )
            queue.complete(job.id)

        items = session.query(SourceItemModel).all()
        memberships = session.query(BusinessNicheMembershipModel).all()
        segment = BusinessIndexRepository(session).get(segment_id)

    assert planned["source_job_count"] == 2
    assert set(processed_types) == {
        JobType.SOURCE_FETCH.value,
        JobType.BUSINESS_IDENTITY_RESOLVE.value,
        JobType.BUSINESS_OPPORTUNITY_AUDIT.value,
    }
    assert all(item.state == "eligible" for item in items)
    assert memberships
    assert all(
        any(item.get("source_evidence_id") for item in membership.evidence)
        for membership in memberships
    )
    assert segment is not None
    assert segment.next_refresh_at > segment.last_refresh_at


def test_review_first_refresh_stops_after_source_items_are_collected() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        product = ProductRepository(session).create(_product())
        campaigns = CampaignService(
            session=session,
            llm=FakeWorkflowLLM(),
            search_tool=SearchTool(),
            browser=DirectHttpBrowserTool(timeout_seconds=0.1),
            embedding=FakeEmbeddingClient(),
        )
        created = SourceRequestService(
            products=ProductRepository(session),
            campaigns=campaigns,
            google_places_configured=True,
            search_configured=True,
            openstreetmap_enabled=True,
        ).create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent painters in Toronto without a website",
                max_results=5,
            )
        )
        segment_id = created.run.source_inputs["business_index_segment_id"]
        pipeline = BusinessIndexPipelineService(
            session=session,
            registry=RecordingSourceRegistry(),
            campaigns=campaigns,
            auditor=BusinessOpportunityAuditor(
                session=session,
                verifier=None,
                search=SearchTool(),
                timeout_seconds=0.1,
            ),
            embedding=FakeEmbeddingClient(),
        )

        planned = pipeline.plan_refresh(
            segment_id,
            processing_mode="review_first",
            parent_job_id="admin_batch_1",
        )
        queue = QueueRepository(session)
        processed_types = []
        for _ in range(10):
            job = queue.claim_next()
            if job is None:
                break
            processed_types.append(job.type)
            pipeline.fetch_source(
                segment_id,
                source_index=int(job.payload["source_index"]),
                task_data=job.payload["task"],
                job_id=job.id,
                processing_mode=job.payload["processing_mode"],
            )
            queue.complete(job.id)

        items = session.query(SourceItemModel).all()
        jobs = session.query(QueueJobModel).all()

    assert planned["source_job_count"] == 2
    assert planned["fact_audit_job_count"] == 0
    assert set(processed_types) == {JobType.SOURCE_FETCH.value}
    assert {job.type for job in jobs} == {JobType.SOURCE_FETCH.value}
    assert all(job.parent_run_id == "admin_batch_1" for job in jobs)
    assert all(item.state == "fetched" for item in items)
    assert all(item.business_id is None for item in items)


def test_unconfirmed_missing_listing_is_returned_only_as_unresolved() -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    with session_factory() as session:
        BusinessSeedService(session).import_seeds(
            [painting_seed(website_url=None, contact_email=None)],
            batch_id="painting-toronto-v1",
        )
        product = ProductRepository(session).create(_product())
        campaigns = CampaignService(
            session=session,
            llm=FakeWorkflowLLM(),
            search_tool=SearchTool(),
            browser=DirectHttpBrowserTool(timeout_seconds=0.1),
            embedding=FakeEmbeddingClient(),
        )
        created = SourceRequestService(
            products=ProductRepository(session),
            campaigns=campaigns,
            llm=FakeWorkflowLLM(),
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
        ).create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent residential painters in Toronto without a website",
                max_results=5,
            )
        )

        assert created.current_result_count == 0
        segment_id = created.run.source_inputs["business_index_segment_id"]
        BusinessIndexRefreshService(
            session=session,
            registry=EmptySourceRegistry(),
            campaigns=campaigns,
            auditor=BusinessOpportunityAuditor(
                session=session,
                verifier=None,
                search=SearchTool(),
                timeout_seconds=0.1,
            ),
            embedding=FakeEmbeddingClient(),
        ).refresh(segment_id)

        next_search = SourceRequestService(
            products=ProductRepository(session),
            campaigns=campaigns,
            llm=FakeWorkflowLLM(),
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
        ).create(
            SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt="Independent residential painters in Toronto without a website",
                max_results=5,
            )
        )
        leads = LeadRepository(session).list_by_campaign(next_search.run.id)

    assert len(leads) == 1
    raw = leads[0].raw_sources[0]["raw"]
    assert raw["search_match"] == {
        "status": "unknown",
        "reason": "Website presence has not been verified.",
    }
    assert raw["business_attributes"]["website_status"]["value"] == "unknown"
    assert raw["business_attributes"]["website_status"]["confidence"] == 0
