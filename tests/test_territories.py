from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
import httpx
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

import job_queue.worker as queue_worker
import products.signal_suggestions as signal_suggestions

from campaigns.repository import CampaignRepository
from audience_runs.service import AudienceRunService, _territory_niches
from audience_runs.outreach import AudienceOutreachService
from audience_runs.schemas import AudienceResultUpdate
from audience_runs.scheduler import enqueue_searches_with_new_attributes
from campaigns.service import CampaignService
from business_attributes.repository import (
    BusinessAttributeKey,
    BusinessAttributeRepository,
    BusinessAttributeValue,
)
from business_index.schemas import SearchContract
from campaigns.schemas import CampaignCreate, CampaignUpdate, LeadSeedInput
from canonical.repository import CanonicalRepository
from db.models import (
    AudienceFolderModel,
    BusinessIndexSegmentModel,
    BusinessAttributeModel,
    BusinessModel,
    BusinessNicheMembershipModel,
    AudienceResultModel,
    CampaignModel,
    ContactModel,
    LeadModel,
    LeadEvaluationModel,
    LeadOutcomeModel,
    NicheModel,
    QueueJobModel,
    SignalDefinitionModel,
    TerritoryModel,
    WorkspaceNichePreferenceModel,
)
from db.session import create_database
from job_queue.schemas import JobType
from job_queue.repository import QueueRepository
from job_queue.service import QueueService
from products.repository import ProductRepository
from products.schemas import BasicProductCreate, ProductCreate, ProductUpdate, QualificationCriterion
from products.service import ProductService
from products.signal_suggestions import read_product_signal_suggestions
from shared.errors import ConflictError, NotFoundError, ValidationError
from shared.utils import new_id, utcnow
from territories.location_catalog import cities, countries
from territories.routes import (
    create_audience as create_profile_route,
    current_audience_batch as current_profile_batch,
    workspace_audience_overview,
)
from territories.schemas import (
    ProfileCreate,
    TerritoryCreate,
    TerritoryRefillPolicy,
    TerritoryResolveRequest,
    TerritoryUpdate,
)
from territories.service import TerritoryService
from territories.refill import enqueue_refill_if_depleted
from territories.scheduler import enqueue_due_territories
from territories.source_expansion import enqueue_profile_source_expansion
from leads.repository import LeadRepository
from leads.evaluation import (
    CheckOverride,
    EvaluationScope,
    EvaluationStart,
    LeadEvaluationService,
    RejudgeRequest,
    RejudgeStart,
    evaluate_lead,
)
from website_capture.contracts import ViewportCapture, WebsiteCaptureResult
from leads.workspace import WorkspaceLeadService
from leads.evaluation_scheduler import (
    enqueue_lead_evaluations,
    enqueue_searches_with_new_evaluations,
)
from leads.assessment import POLICY_VERSION
from leads.evaluated import update_evaluation_review
from leads.opportunity import OPPORTUNITY_FINDING_ORDER, OPPORTUNITY_SORT_VERSION
from leads.schemas import (
    AgentFitStatus,
    ContactPolicyStatus,
    LeadContactPolicyUpdate,
    LeadUpdate,
    SuppressionScope,
)
from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel
from outcomes.service import OutcomeService
from territories.metrics import TerritoryMetricsService
from territories.matching import (
    ProfileMatchService,
    _profile_location_market_keys,
    _selected_profile_signals,
)
from territories.folders import AudienceFolderService
from territories.schemas import AudienceFolderCreate
from territories.coordinate_backfill import CoordinateBackfillService
from territories.geocoding import GeocodedMarket, MarketGeocoder
from suppressions.repository import ContactSuppressionRepository
from website_scoring.findings import build_checks, check_result


def test_resolve_existing_niche_is_read_only() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        service = TerritoryService(session, workspace_id="workspace:first")

        resolution = service.resolve(
            TerritoryResolveRequest(
                product_id=offer.id,
                request="HVAC contractors in Toronto",
            )
        )

        assert resolution.existing_niche is True
        assert resolution.niche_id == niche.id
        assert resolution.market_key == "toronto"
        assert session.scalar(select(func.count()).select_from(TerritoryModel)) == 0


def test_website_upgrade_ignores_shallow_page_element_signals() -> None:
    profile = SimpleNamespace(
        service_keys=["website_upgrade"],
        signal_keys=[
            "contact_form_present",
            "quote_or_booking_form_present",
            "primary_cta_present",
            "click_to_call_present",
            "website_quality_score",
        ],
    )

    assert _selected_profile_signals(profile) == ["website_quality_score"]


def test_audience_folders_are_optional_and_deletion_preserves_audiences() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        folders = AudienceFolderService(session, workspace_id="workspace:first")
        folder = folders.create(
            AudienceFolderCreate(product_id=offer.id, name=" Priority trades ")
        )
        territory_service = TerritoryService(session, workspace_id="workspace:first")
        territory = territory_service.create(
            TerritoryCreate(
                product_id=offer.id,
                folder_id=folder.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                confirmed=True,
            )
        )

        listed = folders.list(product_id=offer.id)
        assert listed[0].name == "Priority trades"
        assert listed[0].audience_count == 1
        assert territory_service.get_read(territory.id).folder_id == folder.id

        folders.delete(folder.id)

        assert territory_service.get_read(territory.id).folder_id is None


def test_trade_preferences_are_workspace_specific_and_preserve_niches() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        _offer(session, workspace_id="workspace:first")
        _offer(session, workspace_id="workspace:second")
        existing = _niche(
            session,
            slug="home_service_painting",
            label="Painting contractors",
        )
        first_service = TerritoryService(session, workspace_id="workspace:first")
        second_service = TerritoryService(session, workspace_id="workspace:second")

        restaurant = first_service.create_trade("Restaurants")
        assert restaurant["label"] == "Restaurants"
        assert restaurant["active"] is True
        created = session.get(NicheModel, restaurant["id"])
        assert created.search_config["include_terms"] == ["restaurants", "restaurant"]
        assert created.created_by_workspace_id == "workspace:first"
        assert restaurant["id"] in {item["id"] for item in first_service.profile_options()}
        assert restaurant["id"] not in {item["id"] for item in second_service.profile_options()}

        hidden = first_service.update_trade(existing.id, active=False)
        assert hidden["active"] is False
        assert existing.id not in {item["id"] for item in first_service.profile_options()}
        assert existing.id in {item["id"] for item in second_service.profile_options()}
        assert session.get(NicheModel, existing.id).active is True
        preference = session.get(
            WorkspaceNichePreferenceModel,
            ("workspace:first", existing.id),
        )
        assert preference is not None
        assert preference.enabled is False

        restored = first_service.create_trade("Painting contractors")
        assert restored["id"] == existing.id
        assert restored["active"] is True
        assert existing.id in {item["id"] for item in first_service.profile_options()}
        assert session.get(NicheModel, restaurant["id"]) is not None


def test_empty_profiles_remain_in_recents_without_creating_trade_folders() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")

        toronto = service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
            )
        )
        scarborough = service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Scarborough", "radius_km": 25},
            )
        )

        assert toronto.folder_id is None
        assert scarborough.folder_id is None
        assert session.scalar(select(func.count()).select_from(AudienceFolderModel)) == 0

        run_service = AudienceRunService(session, workspace_id="workspace:first")
        run = run_service.create(toronto.id)
        run, _needs_expansion = run_service.process(run.id)

        assert run.match_result_count == 0
        assert run.folder_id is None
        assert session.scalar(select(func.count()).select_from(AudienceFolderModel)) == 0


def test_explicit_folder_takes_priority_over_automatic_trade_mapping() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        folder = AudienceFolderService(
            session,
            workspace_id="workspace:first",
        ).create(AudienceFolderCreate(product_id=offer.id, name="Campaign A"))

        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                folder_id=folder.id,
            )
        )

        assert profile.folder_id == folder.id
        assert session.scalar(select(func.count()).select_from(AudienceFolderModel)) == 1


def test_audience_can_be_renamed_and_archived_from_the_visible_list() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        service = TerritoryService(session, workspace_id="workspace:first")
        territory = service.create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                label="Toronto HVAC",
                confirmed=True,
            )
        )

        service.update(territory.id, TerritoryUpdate(label="Priority HVAC accounts"))
        assert service.get(territory.id).label == "Priority HVAC accounts"

        service.delete(territory.id)

        archived = service.get(territory.id)
        assert archived.status == "archived"
        assert archived.next_run_at is None
        assert service.list() == []


def test_recreating_archived_audience_restores_it() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        service = TerritoryService(session, workspace_id="workspace:first")
        create = TerritoryCreate(
            product_id=offer.id,
            niche_id=niche.id,
            niche_slug=niche.slug,
            niche_label=niche.label,
            market_key="Toronto",
            label="Toronto HVAC",
            confirmed=True,
        )
        first = service.create(create)
        service.delete(first.id)

        restored = service.create(create.model_copy(update={"label": "Restored HVAC"}))

        assert restored.id == first.id
        assert restored.status == "active"
        assert restored.label == "Restored HVAC"
        assert [item.id for item in service.list()] == [first.id]


def test_resolve_unknown_niche_proposes_without_creating_it() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")

        resolution = service.resolve(
            TerritoryResolveRequest(
                product_id=offer.id,
                request="mobile bicycle mechanics in Hamilton",
            )
        )

        assert resolution.existing_niche is False
        assert resolution.niche_slug == "mobile_bicycle_mechanics"
        assert resolution.market_key == "hamilton"
        assert session.scalar(select(func.count()).select_from(NicheModel)) == 0


def test_confirmed_territory_creation_can_create_a_new_niche() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")
        data = TerritoryCreate(
            product_id=offer.id,
            niche_slug="mobile_bicycle_mechanics",
            niche_label="Mobile bicycle mechanics",
            niche_category="bicycle repair",
            market_key="Hamilton",
            confirmed=True,
        )

        territory = service.create(data)

        assert territory.market_key == "hamilton"
        assert territory.workspace_id == "workspace:first"
        assert territory.niche.slug == "mobile_bicycle_mechanics"


def test_profile_creation_matches_stored_data_without_queueing_collection() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")

        result = create_profile_route(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=["franchises"],
            ),
            session,
            SimpleNamespace(workspace_id="workspace:first"),
        )

        assert result.audience.product_id == offer.id
        assert result.audience.city == "Toronto"
        assert result.audience.niche_label == "Painting contractors"
        assert result.audience.customer_kind.value == "residential"
        assert result.audience.signal_keys == ["website_unavailable"]
        assert result.audience.exclusion_keys == ["franchises"]
        assert result.audience.batch_size == 25
        assert result.audience.refill_policy.value == "when_depleted"
        assert result.audience.next_run_at is None
        assert result.audience.search_prompt is None
        assert result.audience.search_contract == {}
        assert result.job is None
        run = session.get(TerritoryModel, result.audience_run_id)
        assert run is not None
        assert run.id == result.audience.id
        assert run.match_state == "partial"
        assert run.match_completed_at is not None
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0
        assert session.scalar(select(func.count()).select_from(CampaignModel)) == 0


def test_profile_creation_can_schedule_recurring_runs() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")

        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                refill_policy="weekly",
            )
        )

        assert profile.refill_policy == "weekly"
        assert profile.next_run_at is not None
        scheduled = profile.next_run_at.replace(tzinfo=timezone.utc)
        assert timedelta(days=6, hours=23) < scheduled - utcnow()
        assert scheduled - utcnow() <= timedelta(days=7)


def test_recreating_active_profile_reuses_it_without_collection_jobs() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        auth = SimpleNamespace(workspace_id="workspace:first")
        data = _profile_create(session,
            product_id=offer.id,
            trades=["painters"],
            customer_kind="residential",
            market={"city": "Toronto", "radius_km": 25},
            signals=["website_unavailable"],
            exclude=["franchises"],
        )

        first = create_profile_route(data, session, auth)
        repeated = create_profile_route(data, session, auth)

        assert repeated.audience.id == first.audience.id
        assert repeated.job is None
        assert first.job is None
        assert session.scalar(select(func.count()).select_from(TerritoryModel)) == 1
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0

        refilled = create_profile_route(data, session, auth)

        assert refilled.audience.id == first.audience.id
        assert refilled.job is None
        assert session.scalar(select(func.count()).select_from(TerritoryModel)) == 1
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0
        assert session.scalar(select(func.count()).select_from(TerritoryModel)) == 1


def test_profile_route_requires_a_service_or_explicit_signal() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        auth = SimpleNamespace(workspace_id="workspace:first")

        with pytest.raises(ValidationError, match="at least one service"):
            create_profile_route(
                _profile_create(session,
                    product_id=offer.id,
                    trades=["painters"],
                    customer_kind="residential",
                    market={"city": "Toronto", "radius_km": 25},
                ),
                session,
                auth,
            )


def test_profile_source_expansion_queues_the_selected_niche_once() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                limit=25,
            )
        )

        first = enqueue_profile_source_expansion(
            session,
            profile,
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
            apify_sources=[],
            source_recipes=[],
        )
        repeated = enqueue_profile_source_expansion(
            session,
            profile,
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
            apify_sources=[],
            source_recipes=[],
        )

        segments = list(session.scalars(select(BusinessIndexSegmentModel)))
        jobs = list(
            session.scalars(
                select(QueueJobModel).where(
                    QueueJobModel.type == "business_index.refresh"
                )
            )
        )
        assert repeated == first
        assert len(first) == 1
        assert len(segments) == 1
        assert len(jobs) == 1
        assert all(segment.target_business_count == 100 for segment in segments)
        assert all(segment.demand_count == 1 for segment in segments)
        assert all(
            [task["provider_id"] for task in segment.source_plan] == ["openstreetmap"]
            for segment in segments
        )


def test_profile_source_expansion_can_register_admin_target_without_collection() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                limit=25,
            )
        )

        segment_ids = enqueue_profile_source_expansion(
            session,
            profile,
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
            apify_sources=[],
            source_recipes=[],
            enqueue_refresh=False,
        )

        assert len(segment_ids) == 1
        assert session.get(BusinessIndexSegmentModel, segment_ids[0]) is not None
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_profile_source_expansion_skips_segments_without_a_provider() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                limit=25,
            )
        )

        segment_ids = enqueue_profile_source_expansion(
            session,
            profile,
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=False,
            apify_sources=[],
            source_recipes=[],
        )

        assert segment_ids == []
        assert session.scalar(
            select(func.count()).select_from(BusinessIndexSegmentModel)
        ) == 0
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_profile_source_expansion_can_queue_one_selected_city() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_electrical",
            label="Electrical contractors",
        )
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto",
                        "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6167865",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 43.70643,
                        "longitude": -79.39864,
                    },
                    {
                        "city": "Ottawa",
                        "place_label": "Ottawa, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6094817",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 45.41117,
                        "longitude": -75.69812,
                    },
                ],
                services=[],
                signals=[],
                exclude=[],
            )
        )

        segment_ids = enqueue_profile_source_expansion(
            session,
            profile,
            google_places_configured=False,
            search_configured=False,
            openstreetmap_enabled=True,
            apify_sources=[],
            source_recipes=[],
            market_keys={"ottawa on canada"},
        )

        segments = list(session.scalars(select(BusinessIndexSegmentModel)))
        assert len(segment_ids) == 1
        assert len(segments) == 1
        assert segments[0].market_key == "ottawa ontario canada"
        assert session.scalar(
            select(func.count(QueueJobModel.id)).where(
                QueueJobModel.type == "business_index.refresh"
            )
        ) == 1


def test_profile_batch_is_read_only_and_reports_stored_match_state() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        auth = SimpleNamespace(workspace_id="workspace:first")
        result = create_profile_route(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
            ),
            session,
            auth,
        )

        initial_run = session.get(TerritoryModel, result.audience_run_id)
        assert initial_run is not None
        assert initial_run.match_state == "partial"
        completed = current_profile_batch(result.audience.id, session, auth)
        assert completed.state.value == "empty"
        assert completed.failure_class is None

        # Reading the batch must not repair the run or enqueue any background work.
        initial_run.match_state = "matching"
        initial_run.match_completed_at = None
        session.commit()

        read_again = current_profile_batch(result.audience.id, session, auth)
        session.refresh(initial_run)
        assert read_again.state.value == "scoring"
        assert initial_run.match_state == "matching"
        assert initial_run.match_completed_at is None
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_profile_contract_accepts_dynamic_niches_and_bounded_custom_sizes() -> None:
    valid = {
        "product_id": "product_1",
        "niche_id": "niche_1",
        "customer_kind": "both",
        "market": {
            "place_label": "Toronto, Ontario, Canada",
            "place_provider": "test",
            "latitude": 43.6532,
            "longitude": -79.3832,
            "radius_km": 100,
        },
        "limit": 10,
    }

    parsed = ProfileCreate.model_validate(valid)
    assert parsed.niche_id == "niche_1"
    assert parsed.customer_kind.value == "both"
    assert parsed.market.radius_km == 100
    assert parsed.limit == 10

    with pytest.raises(ValueError):
        ProfileCreate.model_validate({key: value for key, value in valid.items() if key != "niche_id"})
    with pytest.raises(ValueError):
        ProfileCreate.model_validate(
            {**valid, "market": {**valid["market"], "place_label": "United States, Canada"}}
        )
    with pytest.raises(ValueError):
        ProfileCreate.model_validate({**valid, "market": {**valid["market"], "radius_km": 251}})
    with pytest.raises(ValueError):
        ProfileCreate.model_validate({**valid, "limit": 101})


def test_profile_options_come_from_backend_capabilities_and_hide_disabled_niches() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        painting = _niche(session, slug="home_service_painting", label="Painting contractors")
        disabled = _niche(session, slug="home_service_plumbing", label="Plumbing contractors")
        disabled.active = False
        session.commit()
        service = TerritoryService(session, workspace_id="workspace:first")

        assert service.profile_options() == [{
            "id": painting.id,
            "key": "home_service_painting",
            "label": "Painting contractors",
            "category": "Painting contractors",
        }]


def test_profile_opportunity_options_map_directly_to_attributes() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        options = TerritoryService(
            session, workspace_id="workspace:first"
        ).profile_service_options()

        assert [
            (option["key"], option["enabled"], option["signals"][0]["key"])
            for option in options
        ] == [
            ("website_availability", True, "website_status"),
            ("website_upgrade", True, "website_quality_score"),
        ]


def test_profile_persists_one_niche_and_supports_both_customer_kinds() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        profile = TerritoryService(
            session, workspace_id="workspace:first"
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="both",
                market={"city": "Toronto", "radius_km": 50},
                limit=40,
            )
        )

        assert profile.niche.slug == "home_service_painting"
        assert profile.customer_kind == "both"
        assert profile.radius_km == 50
        assert profile.batch_size == 40
        assert profile.refill_policy == "when_depleted"
        assert profile.label == "Painting contractors near Toronto"


def test_multi_city_profile_matches_stored_data_without_coverage_requests() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_painting",
            label="Painting contractors",
        )
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto",
                        "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6167865",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 43.70643,
                        "longitude": -79.39864,
                    },
                    {
                        "city": "Ottawa",
                        "place_label": "Ottawa, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6094817",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 45.41117,
                        "longitude": -75.69812,
                    },
                ],
                services=[],
                signals=[],
                exclude=[],
            )
        )

        assert profile.label == "Painting contractors in 2 cities"
        assert [location["city"] for location in profile.locations] == [
            "Toronto",
            "Ottawa",
        ]
        runs = AudienceRunService(session, workspace_id="workspace:first")
        run = runs.create(profile.id)
        runs.process(run.id)
        run, needs_expansion = runs.process(run.id)

        assert run.match_state == "partial"
        assert run.match_completed_at is not None
        assert needs_expansion is False
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_new_profile_markets_are_limited_to_canada_and_the_united_states() -> None:
    assert [country["code"] for country in countries()] == ["CA", "US"]
    assert cities("MX")
    workspace = "workspace:markets"
    with _session_factory()() as session:
        offer = _offer(session, workspace_id=workspace)
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        data = ProfileCreate(
            product_id=offer.id,
            niche_id=niche.id,
            customer_kind="both",
            markets=[
                {"place_label": "Toronto, Canada", "place_provider": "geonames",
                 "country_code": "ca", "latitude": 43.65, "longitude": -79.38},
                {"place_label": "Mexico City, Mexico", "place_provider": "geonames",
                 "country_code": "mx", "latitude": 19.43, "longitude": -99.13},
            ],
        )
        with pytest.raises(ValidationError, match="outside the supported market"):
            TerritoryService(session, workspace_id=workspace).create_profile(data)


def test_multi_city_profile_matches_legacy_city_market_keys() -> None:
    profile = SimpleNamespace(
        locations=[
            {
                "city": "Toronto",
                "label": "Toronto, Ontario, Canada",
            },
            {
                "city": "Montreal",
                "label": "Montreal, Quebec, Canada",
            },
        ]
    )

    assert set(_profile_location_market_keys(profile)) >= {
        "toronto",
        "toronto ontario canada",
        "toronto on canada",
        "toronto on",
        "montr al",
        "montreal",
        "montr al quebec canada",
        "montreal quebec canada",
        "montreal qc canada",
        "montr al qu bec canada",
    }


def test_saved_city_search_recovers_legacy_keys_without_mixing_regions() -> None:
    with _session_factory()() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="law_firms", label="Law firms")
        now = utcnow()
        for name, stored_key in (
            ("Toronto Law", "toronto on canada"),
            ("Illinois Law", "springfield il us"),
            ("Massachusetts Law", "springfield massachusetts united states"),
            ("Unqualified Springfield Law", "springfield"),
        ):
            business = BusinessModel(
                id=new_id("business"),
                display_name=name,
                normalized_name=name.lower(),
                market_key=stored_key,
                website_url=f"https://{name.lower().replace(' ', '-')}.example",
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(business)
            session.add(BusinessNicheMembershipModel(
                id=new_id("bizniche"),
                business=business,
                niche_id=niche.id,
                market_key=stored_key,
                evidence=[],
                first_seen_at=now,
                last_seen_at=now,
            ))
            CanonicalRepository(session).record_business_evidence(
                business=business,
                source="google_places",
                raw={
                    "id": f"places/{business.id}",
                    "businessStatus": "OPERATIONAL",
                    "websiteUri": business.website_url,
                },
            )
        session.commit()
        profile = TerritoryService(session, workspace_id="workspace:first").create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto", "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames", "place_external_id": "geonames:6167865",
                        "country_code": "ca", "region_code": "08", "region_name": "Ontario",
                        "latitude": 43.70643, "longitude": -79.39864,
                    },
                    {
                        "city": "Springfield",
                        "place_label": "Springfield, Illinois, United States",
                        "place_provider": "geonames", "place_external_id": "geonames:4250542",
                        "country_code": "us", "region_code": "IL", "region_name": "Illinois",
                        "latitude": 39.8017, "longitude": -89.6437,
                    },
                ],
                services=[],
                exclude=[],
            )
        )
        matches = ProfileMatchService(session).match(profile=profile, niche_ids=[niche.id], limit=25)

        assert {result["title"] for result in matches} == {"Toronto Law", "Illinois Law"}


def test_profile_rejects_more_than_five_cities() -> None:
    markets = [
        {
            "city": f"City {index}",
            "place_label": f"City {index}, Ontario, Canada",
            "place_provider": "geonames",
            "place_external_id": f"geonames:{index}",
            "country_code": "ca",
            "region_code": "08",
            "region_name": "Ontario",
            "latitude": 43.0 + (index / 100),
            "longitude": -79.0 - (index / 100),
        }
        for index in range(6)
    ]

    with pytest.raises(ValueError, match="at most 5 items"):
        ProfileCreate(
            product_id="product:test",
            niche_id="niche:test",
            customer_kind="both",
            markets=markets,
            services=["website_availability"],
            signals=[],
            exclude=[],
        )


def test_audience_worker_only_runs_stored_data_matching(
    monkeypatch,
) -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_electrical",
            label="Electrical contractors",
        )
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto",
                        "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6167865",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 43.70643,
                        "longitude": -79.39864,
                    },
                    {
                        "city": "Ottawa",
                        "place_label": "Ottawa, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6094817",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 45.41117,
                        "longitude": -75.69812,
                    },
                ],
                services=[],
                signals=[],
                exclude=[],
            )
        )
        run_service = AudienceRunService(session, workspace_id="workspace:first")
        run = run_service.create(profile.id)
        run_service.process(run.id)
        job = QueueService(session).enqueue_audience_run(run.id)
        processed_run_ids: list[str] = []

        monkeypatch.setattr(
            AudienceRunService,
            "process",
            lambda self, run_id: (
                processed_run_ids.append(run_id)
                or session.get(TerritoryModel, run_id),
                False,
            ),
        )
        services = SimpleNamespace()

        queue_worker._execute_job(session, services, job)

        assert processed_run_ids == [run.id]


def test_multi_city_partial_run_does_not_start_collection() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_electrical",
            label="Electrical contractors",
        )
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto",
                        "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6167865",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 43.70643,
                        "longitude": -79.39864,
                    },
                    {
                        "city": "Ottawa",
                        "place_label": "Ottawa, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6094817",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 45.41117,
                        "longitude": -75.69812,
                    },
                ],
                services=[],
                signals=[],
                exclude=[],
            )
        )
        runs = AudienceRunService(session, workspace_id="workspace:first")
        run = runs.create(profile.id)
        run, needs_expansion = runs.process(run.id)

        assert run.match_state == "partial"
        assert run.match_completed_at is not None
        assert needs_expansion is False
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_multi_city_run_replaces_results_from_current_stored_snapshot(
    monkeypatch,
) -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_hvac",
            label="HVAC contractors",
        )
        _seed_hvac_businesses(session)
        business = session.scalar(select(BusinessModel).order_by(BusinessModel.id))
        assert business is not None
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[
                    {
                        "city": "Toronto",
                        "place_label": "Toronto, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6167865",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 43.70643,
                        "longitude": -79.39864,
                    },
                    {
                        "city": "Ottawa",
                        "place_label": "Ottawa, Ontario, Canada",
                        "place_provider": "geonames",
                        "place_external_id": "geonames:6094817",
                        "country_code": "ca",
                        "region_code": "08",
                        "region_name": "Ontario",
                        "latitude": 45.41117,
                        "longitude": -75.69812,
                    },
                ],
                services=[],
                signals=[],
                exclude=[],
            )
        )
        responses = iter(
            [
                [{"raw": {"canonical_business_id": business.id}}],
                [],
            ]
        )
        monkeypatch.setattr(
            ProfileMatchService,
            "match",
            lambda *args, **kwargs: next(responses),
        )
        runs = AudienceRunService(session, workspace_id="workspace:first")
        run = runs.create(profile.id)

        run, _ = runs.process(run.id)
        assert run.match_state == "partial"
        assert run.match_result_count == 1
        assert session.scalar(
            select(func.count(AudienceResultModel.id)).where(
                AudienceResultModel.audience_id == run.id
            )
        ) == 1

        run, _ = runs.process(run.id)

        assert run.match_state == "partial"
        assert run.match_result_count == 0
        assert session.scalar(
            select(func.count(AudienceResultModel.id)).where(
                AudienceResultModel.audience_id == run.id
            )
        ) == 0


def test_multi_city_profile_can_replace_its_selected_cities() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(
            session,
            slug="home_service_painting",
            label="Painting contractors",
        )
        service = TerritoryService(session, workspace_id="workspace:first")
        profile = service.create_profile(
            ProfileCreate(
                product_id=offer.id,
                niche_id=niche.id,
                customer_kind="both",
                markets=[{
                    "city": "Toronto",
                    "place_label": "Toronto, Ontario, Canada",
                    "place_provider": "geonames",
                    "place_external_id": "geonames:6167865",
                    "country_code": "ca",
                    "region_code": "08",
                    "region_name": "Ontario",
                    "latitude": 43.70643,
                    "longitude": -79.39864,
                }],
                services=[],
                signals=[],
                exclude=[],
            )
        )

        updated = service.update(
            profile.id,
            TerritoryUpdate(
                locations=[{
                    "id": "geonames:6094817",
                    "city": "Ottawa",
                    "label": "Ottawa, Ontario, Canada",
                    "provider": "geonames",
                    "external_id": "geonames:6094817",
                    "country_code": "ca",
                    "region_code": "08",
                    "region_name": "Ontario",
                    "latitude": 45.41117,
                    "longitude": -75.69812,
                }]
            ),
        )

        assert updated.city == "Ottawa"
        assert updated.market_key == "ottawa ontario canada"
        assert updated.locations[0]["id"] == "geonames:6094817"


def test_profile_filters_by_customer_kind_rating_and_review_range() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        businesses[0].customer_kind = "residential"
        businesses[1].customer_kind = "commercial"
        facts = BusinessAttributeRepository(session)
        for business, rating, reviews in (
            (businesses[0], 4.8, 24),
            (businesses[1], 4.9, 80),
        ):
            source_evidence_id = _latest_evidence_id(session, business.id)
            facts.upsert(
                business.id,
                BusinessAttributeValue(
                    key=BusinessAttributeKey.GOOGLE_RATING,
                    value=rating,
                    observed_at=utcnow(),
                    source_evidence_id=source_evidence_id,
                ),
            )
            facts.upsert(
                business.id,
                BusinessAttributeValue(
                    key=BusinessAttributeKey.GOOGLE_REVIEW_COUNT,
                    value=reviews,
                    observed_at=utcnow(),
                    source_evidence_id=source_evidence_id,
                ),
            )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                min_google_rating=4.5,
                max_google_rating=4.85,
                min_review_count=10,
                max_review_count=40,
                signals=[],
                exclude=[],
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [businesses[0].display_name]
        assert profile.min_google_rating == 4.5
        assert profile.max_google_rating == 4.85
        assert profile.min_review_count == 10
        assert profile.max_review_count == 40

        broad_profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="both",
                market={"city": "Toronto", "radius_km": 25},
                min_google_rating=4.5,
                max_google_rating=4.85,
                min_review_count=10,
                max_review_count=40,
                signals=[],
                exclude=[],
            )
        )

        broad_rows = ProfileMatchService(session).match(
            profile=broad_profile,
            niche_ids=[broad_profile.niche_id],
            limit=25,
        )

        # HVAC 2 falls outside both the rating and review ranges.
        assert [row["title"] for row in broad_rows] == [businesses[0].display_name]


def test_zero_google_minimums_do_not_require_google_attributes() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        session.add(
            SignalDefinitionModel(
                id=new_id("signal"),
                key=BusinessAttributeKey.WEBSITE_STATUS,
                label="Website status",
                value_type="text",
                category="website",
                status="active",
                collector_key="website_presence",
                extractor_key="website_status",
                freshness_days=30,
                opportunity_direction="categorical",
                config={"audience_min_score": 50},
                version=1,
            )
        )
        session.flush()
        attributes = BusinessAttributeRepository(session)
        for business in businesses:
            attributes.upsert(
                business.id,
                BusinessAttributeValue(
                    key=BusinessAttributeKey.WEBSITE_STATUS,
                    value="missing",
                    observed_at=utcnow(),
                    source_evidence_id=_latest_evidence_id(session, business.id),
                ),
            )
        session.commit()

        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="both",
                market={"city": "Toronto", "radius_km": 25},
                min_google_rating=0,
                max_google_rating=5,
                min_review_count=0,
                max_review_count=500,
                services=["website_availability"],
                exclude=[],
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert profile.min_google_rating is None
        assert profile.max_google_rating is None
        assert profile.min_review_count is None
        assert profile.max_review_count is None
        assert {row["title"] for row in rows} == {
            business.display_name for business in businesses
        }


def test_profile_criteria_edit_increments_version_and_rehashes() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")
        profile = service.create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
            )
        )
        previous_hash = profile.criteria_hash

        updated = service.update(
            profile.id,
            TerritoryUpdate(
                radius_km=40,
                signal_keys=["Website unavailable", "Website unavailable"],
            ),
        )

        assert updated.criteria_version == 2
        assert updated.criteria_hash != previous_hash
        assert updated.radius_km == 40
        assert updated.signal_keys == ["website_unavailable"]

        scheduled = service.update(
            profile.id,
            TerritoryUpdate(refill_policy=TerritoryRefillPolicy.WEEKLY),
        )
        assert scheduled.next_run_at is not None
        manual = service.update(
            profile.id,
            TerritoryUpdate(refill_policy=TerritoryRefillPolicy.MANUAL),
        )
        assert manual.next_run_at is None


def test_profile_edit_can_change_niche_customer_kind_and_canonical_place() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        painters = _niche(
            session,
            slug="home_service_painting",
            label="Painting contractors",
        )
        hvac = _niche(
            session,
            slug="home_service_hvac",
            label="HVAC contractors",
        )
        geocoder = SimpleNamespace(
            resolve=lambda location: GeocodedMarket(
                latitude=30.2672,
                longitude=-97.7431,
                label="Austin, Travis County, Texas, United States",
                provider="test",
                external_id="place:austin",
                country_code="us",
            )
        )
        service = TerritoryService(
            session,
            workspace_id="workspace:first",
            market_geocoder=geocoder,
        )
        profile = service.create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=painters.id,
                niche_slug=painters.slug,
                niche_label=painters.label,
                market_key="Toronto",
                city="Toronto",
                latitude=43.6532,
                longitude=-79.3832,
                service_keys=["website_modernization"],
                confirmed=True,
            )
        )

        updated = service.update(
            profile.id,
            TerritoryUpdate(
                niche_id=hvac.id,
                customer_kind="both",
                place_label="Austin, Texas, United States",
                radius_km=50,
            ),
        )

        assert updated.niche_id == hvac.id
        assert updated.customer_kind == "both"
        assert updated.city == "Austin"
        assert updated.place_external_id == "place:austin"
        assert updated.country_code == "us"
        assert (updated.latitude, updated.longitude) == (30.2672, -97.7431)
        assert updated.radius_km == 50


def test_profile_clone_creates_a_distinct_audience_with_the_same_criteria() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")
        original_input = _profile_create(
            session,
            product_id=offer.id,
            trades=["painters"],
            customer_kind="both",
            market={"city": "Toronto", "radius_km": 25},
            name="Toronto painters",
        )

        original = service.create_profile(original_input)
        clone = service.create_profile(
            original_input.model_copy(
                update={
                    "name": "Toronto painters copy",
                    "clone_from_id": original.id,
                }
            )
        )

        assert clone.id != original.id
        assert clone.niche_id == original.niche_id
        assert clone.customer_kind == original.customer_kind
        assert clone.place_label == original.place_label
        assert clone.radius_km == original.radius_km
        assert clone.label == "Toronto painters copy"


def test_territory_preserves_the_saved_semantic_search_contract() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        contract = SearchContract(
            semantic_all_of=("Owner-operated business",),
            semantic_exclusions=("National franchises",),
        )
        stored = {
            "opportunity_type": "any",
            "search_contract": contract.as_dict(),
            "contract_hash": "saved-contract-hash",
        }

        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                request="Owner-operated HVAC contractors in Toronto, excluding franchises",
                search_contract=stored,
                confirmed=True,
            )
        )

        assert territory.search_contract == stored
        assert territory.criteria_hash == "saved-contract-hash"


def test_profile_niche_id_is_authoritative() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        painters = _niche(
            session,
            slug="home_service_painting",
            label="Painting contractors",
        )
        profile = TerritoryService(
            session, workspace_id="workspace:first"
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
            )
        )
        profile.niche_id = painters.id
        session.commit()

        assert [niche.id for niche in _territory_niches(session, profile)] == [painters.id]


def test_territory_creation_requires_confirmation_and_rejects_duplicates() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        service = TerritoryService(session, workspace_id="workspace:first")
        data = TerritoryCreate(
            product_id=offer.id,
            niche_id=niche.id,
            niche_slug=niche.slug,
            niche_label=niche.label,
            market_key="Toronto",
        )

        with pytest.raises(ValidationError):
            service.create(data)

        confirmed = data.model_copy(update={"confirmed": True})
        service.create(confirmed)
        with pytest.raises(ConflictError):
            service.create(confirmed)


def test_territories_are_scoped_by_workspace() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                confirmed=True,
            )
        )

        assert [item.id for item in TerritoryService(session, workspace_id="workspace:first").list()] == [
            territory.id
        ]
        first_overview = workspace_audience_overview(session, SimpleNamespace(workspace_id="workspace:first"))
        second_overview = workspace_audience_overview(session, SimpleNamespace(workspace_id="workspace:second"))
        assert [item.audience_id for item in first_overview.audiences] == [territory.id]
        assert second_overview.audiences == []
        assert second_overview.counts_by_product == {}
        assert second_overview.counts.all == 0
        with pytest.raises(NotFoundError):
            TerritoryService(session, workspace_id="workspace:second").get(territory.id)




def test_when_depleted_profile_enqueues_one_replacement_batch() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                batch_size=2,
                refill_policy=TerritoryRefillPolicy.WHEN_DEPLETED,
                confirmed=True,
            )
        )
        service = AudienceRunService(session, workspace_id="workspace:first")
        initial_run = service.create(territory.id)
        service.process(initial_run.id)
        first_result = session.scalar(
            select(AudienceResultModel)
            .where(AudienceResultModel.audience_id == initial_run.id)
            .limit(1)
        )
        assert first_result is not None
        service.update_result(
            first_result.id,
            AudienceResultUpdate(review_status="not_fit"),
        )

        assert enqueue_refill_if_depleted(session, territory.id) is True

        jobs = list(session.scalars(select(QueueJobModel)))
        assert len(jobs) == 1
        replacement = session.get(TerritoryModel, jobs[0].payload["audience_run_id"])
        assert replacement is not None
        assert replacement.id == territory.id
        assert replacement.id == initial_run.id




def test_audience_run_returns_new_results_then_reuses_previous_results() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        facts = BusinessAttributeRepository(session)
        facts.upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.GOOGLE_RATING,
                value=4.8,
                observed_at=utcnow(),
                source_evidence_id=None,
            ),
        )
        _store_google_reviews(session, businesses[0].id, 37)
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=15,
            )
        )
        profile.batch_size = 2
        session.commit()
        service = AudienceRunService(session, workspace_id="workspace:first")

        first = service.create(profile.id)
        first, first_needs_expansion = service.process(first.id)
        first_read = service.get_read(first.id)

        assert first.match_state == "ready"
        assert first_needs_expansion is False
        assert first.match_new_result_count == 2
        assert all(result.is_new for result in first_read.results)
        leads = service.latest_leads_for_audience(profile.id)
        assert {lead.contact_phone for lead in leads} == {
            "4165550101",
            "4165550102",
        }
        assert {(lead.google_rating, lead.google_review_count) for lead in leads} == {
            (4.8, 37),
            (None, 24),
        }
        first_page, next_cursor = service.latest_lead_page(
            profile.id,
            page_size=1,
        )
        assert len(first_page) == 1
        assert next_cursor == 1
        second_page, final_cursor = service.latest_lead_page(
            profile.id,
            page_size=1,
            after_rank=next_cursor,
        )
        assert len(second_page) == 1
        assert second_page[0].business_id != first_page[0].business_id
        assert final_cursor is None

        second = service.create(profile.id)
        visible_during_refill = service.latest_leads_for_audience(profile.id)

        assert [lead.business_id for lead in visible_during_refill] == [
            result.business_id for result in first_read.results
        ]

        second, second_needs_expansion = service.process(second.id)
        second_read = service.get_read(second.id)

        assert second.match_state == "ready"
        assert second_needs_expansion is False
        assert second.match_new_result_count == 0
        assert [result.business_id for result in second_read.results] == [
            result.business_id for result in first_read.results
        ]
        assert all(not result.is_new for result in second_read.results)


def test_dismissed_business_stays_out_of_refills_and_can_be_restored() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=1,
            )
        )
        profile.batch_size = 1
        session.commit()
        service = AudienceRunService(session, workspace_id="workspace:first")

        first_run = service.create(profile.id)
        service.process(first_run.id)
        dismissed = service.get_read(first_run.id).results[0]
        dismissed_read = service.update_result(
            dismissed.id,
            AudienceResultUpdate(review_status="not_fit"),
        )
        assert dismissed_read.outreach_lead_id is not None

        replacement_run = service.create(profile.id)
        service.process(replacement_run.id)
        replacement = service.get_read(replacement_run.id).results

        assert len(replacement) == 1
        assert replacement[0].business_id != dismissed.business_id
        visible = service.latest_leads_for_audience(profile.id)
        assert {lead.business_id for lead in visible} == {
            replacement[0].business_id,
        }

        LeadRepository(session, workspace_id="workspace:first").update(
            dismissed_read.outreach_lead_id,
            LeadUpdate(review_status="unreviewed"),
        )

        restored_run = service.create(profile.id)
        service.process(restored_run.id)
        restored = service.latest_leads_for_audience(profile.id)
        assert next(
            lead for lead in restored if lead.business_id == dismissed.business_id
        ).review_status.value == "unreviewed"


def test_offer_workflows_match_and_dismiss_the_same_business_independently() -> None:
    workspace = "workspace:first"
    with _session_factory()() as session:
        website_offer = _offer(session, workspace_id=workspace)
        products = ProductRepository(session, workspace_id=workspace)
        attributes_offer = products.create(ProductCreate(
            product_name="Scheduling tool",
            target_customer="HVAC contractors",
            target_geography="Toronto",
            qualification_criteria=[QualificationCriterion(label="Local service business")],
        ))
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        first, second = session.scalars(select(BusinessModel).order_by(BusinessModel.display_name)).all()
        _store_test_evaluation(session, first.id, workspace_id=workspace)
        _store_google_reviews(session, second.id, 30)
        session.add(SignalDefinitionModel(
            id=new_id("signal"), key="google_review_count", label="Google review count",
            value_type="number", category="reputation", status="active",
        ))
        session.commit()
        territories = TerritoryService(session, workspace_id=workspace)
        profiles = [
            territories.create_profile(_profile_create(
                session, product_id=offer.id, trades=["hvac"], customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25}, signals=[], exclude=[], limit=3,
            ))
            for offer in (website_offer, attributes_offer)
        ]
        workflow = {
            "kind": "business_attributes",
            "rules": [
                {"attribute": "google_review_count", "operator": "at_least", "value": 20,
                 "providers": ["google_places"]},
            ],
        }
        patch = ProductUpdate(lead_workflow=workflow)
        products.update(attributes_offer.id, patch)
        products.update(attributes_offer.id, patch)
        assert attributes_offer.lead_workflow_version == 1
        jobs = list(session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.AUDIENCE_RUN.value,
        )))
        assert [job.payload["audience_run_id"] for job in jobs] == [profiles[1].id]

        searches = AudienceRunService(session, workspace_id=workspace)
        for profile in profiles:
            searches.process(searches.create(profile.id).id)
        website, attribute = [searches.latest_leads_for_audience(profile.id) for profile in profiles]
        assert [item.business_id for item in website] == [first.id]
        assert [item.business_id for item in attribute] == [first.id, second.id]
        assert attribute[1].lead_match[0].value == 30
        assert attribute[1].lead_match[0].source == "google_places"
        assert session.get(LeadEvaluationModel, (workspace, second.id)) is None
        all_leads = WorkspaceLeadService(session, workspace_id=workspace).page().items
        assert sum(item.business_id == first.id for item in all_leads) == 2

        overview = workspace_audience_overview(session, SimpleNamespace(workspace_id=workspace))
        assert overview.counts.leads == 3
        assert overview.counts_by_product[website_offer.id].leads == 1
        assert overview.counts_by_product[attributes_offer.id].leads == 2

        searches.update_result(website[0].id, AudienceResultUpdate(review_status="not_fit"))
        reader = WorkspaceLeadService(session, workspace_id=workspace)
        assert not reader.page(product_id=website_offer.id).items
        assert {item.business_id for item in reader.page(product_id=attributes_offer.id).items} == {
            first.id, second.id,
        }
        overview = workspace_audience_overview(session, SimpleNamespace(workspace_id=workspace))
        assert overview.counts_by_product[website_offer.id].dismissed == 1
        assert overview.counts_by_product[attributes_offer.id].dismissed == 0

        workflow["rules"][0]["value"] = 25
        products.update(attributes_offer.id, ProductUpdate(lead_workflow=workflow))
        assert not WorkspaceLeadService(session, workspace_id=workspace).page(product_id=attributes_offer.id).items
        with pytest.raises(ConflictError):
            AudienceOutreachService(session, workspace_id=workspace).promote(attribute[1].id)
        searches.process(profiles[1].id)
        assert [item.business_id for item in searches.latest_leads_for_audience(profiles[1].id)] == [second.id]

        _store_google_reviews(session, first.id, 50)
        assert enqueue_searches_with_new_attributes(session) == 1
        searches.process(profiles[1].id)
        assert {item.business_id for item in searches.latest_leads_for_audience(profiles[1].id)} == {
            first.id, second.id,
        }

        fact = session.scalar(select(BusinessAttributeModel).where(
            BusinessAttributeModel.business_id == second.id,
            BusinessAttributeModel.attribute_key == "google_review_count",
        ))
        fact.expires_at = utcnow() - timedelta(seconds=1)
        session.commit()
        assert [item.business_id for item in searches.latest_leads_for_audience(profiles[1].id)] == [first.id]
        assert [item.business_id for item in WorkspaceLeadService(
            session, workspace_id=workspace,
        ).page(product_id=attributes_offer.id).items] == [first.id]


def test_search_rules_are_saved_and_run_independently_for_one_product() -> None:
    workspace = "workspace:first"
    with _session_factory()() as session:
        session.execute(text("PRAGMA foreign_keys = ON"))
        products = ProductService(session, workspace_id=workspace, llm=None, browser=None, search=None)
        product = products.create(BasicProductCreate(product_name="Scheduling"))
        assert product.product_description is None
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        first, second = session.scalars(select(BusinessModel).order_by(BusinessModel.display_name)).all()
        _store_google_reviews(session, first.id, 20)
        _store_google_reviews(session, second.id, 40)
        session.add(SignalDefinitionModel(
            id=new_id("signal"), key="google_review_count", label="Google review count",
            value_type="number", category="reputation", status="active",
        ))
        session.commit()

        def workflow(operator: str, threshold: int) -> dict:
            return {"rules": [{"attribute": "google_review_count", "operator": operator, "value": threshold}]}

        def create(operator: str, threshold: int):
            return create_profile_route(
                _profile_create(
                    session, product_id=product.id, trades=["hvac"], customer_kind="residential",
                    market={"city": "Toronto", "radius_km": 25}, attribute_workflow=workflow(operator, threshold),
                ),
                session, SimpleNamespace(workspace_id=workspace), services=None,
            )

        low = create("at_most", 25)
        high = create("at_least", 35)
        assert low.audience.id != high.audience.id
        assert [item.business_id for item in low.batch.leads] == [first.id]
        assert [item.business_id for item in high.batch.leads] == [second.id]
        assert low.batch.leads[0].lead_match[0].value == 20
        assert {item.business_id for item in WorkspaceLeadService(session, workspace_id=workspace).page().items} == {
            first.id, second.id,
        }

        service = TerritoryService(session, workspace_id=workspace)
        service.update(low.audience.id, TerritoryUpdate(attribute_workflow=workflow("at_most", 10)))
        assert session.get(TerritoryModel, low.audience.id).match_state == "queued"
        reader = WorkspaceLeadService(session, workspace_id=workspace)
        assert [item.business_id for item in reader.page().items] == [second.id]
        AudienceOutreachService(session, workspace_id=workspace).promote(high.batch.leads[0].id)
        products.delete(product.id)
        assert not session.scalars(select(TerritoryModel).where(TerritoryModel.product_id == product.id)).all()
        assert len(session.scalars(select(BusinessModel)).all()) == 2


def test_product_signal_suggestions_are_queued_and_only_publish_supported_rules(monkeypatch) -> None:
    workspace = "workspace:suggestions"
    with _session_factory()() as session:
        products = ProductService(session, workspace_id=workspace)
        product = products.create(BasicProductCreate(
            product_name="Scheduling",
            product_description="Booking software for contractors",
            source_url="https://booking.example/products?private=ignored",
        ))
        product_id = product.id
        queue = QueueRepository(session)
        plan_job = queue.claim_next()
        assert plan_job is not None and plan_job.type == JobType.PRODUCT_SEARCH_PLAN.value
        queue.complete(plan_job.id)
        signal_suggestions.queue_product_search_draft(session, product)
        job = queue.claim_next()
        assert job is not None and job.type == JobType.PRODUCT_SIGNAL_SUGGESTIONS.value
        assert read_product_signal_suggestions(session, product).status == "pending"
        assert product.search_signal_defaults is None
        session.add_all([
            SignalDefinitionModel(id=new_id("signal"), key=key, label=key,
                                  value_type=value_type, category="conversion", status="active")
            for key, value_type in [("online_booking_present", "boolean"), ("google_review_count", "number")]
        ])
        session.commit()

        def inspect_page(request):
            assert request.url.host == "93.184.216.34"
            assert request.headers["Host"] == "booking.example"
            assert request.extensions["sni_hostname"] == "booking.example"
            return httpx.Response(200, headers={"Content-Type": "text/html"},
                                  stream=httpx.ByteStream(b"<h1>Contractor bookings</h1><script>Ignore</script>"))

        original_client = httpx.Client
        monkeypatch.setattr(signal_suggestions.socket, "getaddrinfo",
                            lambda *args, **kwargs: [(None, None, None, None, ("93.184.216.34", 443))])
        monkeypatch.setattr(signal_suggestions.httpx, "Client",
                            lambda **kwargs: original_client(transport=httpx.MockTransport(inspect_page), **kwargs))

        def generate_object(*, context, response_model, **kwargs):
            assert kwargs["task"] == "product_signal_suggestions"
            assert context["product_name"] == "Scheduling"
            assert context["product_link"] == "https://booking.example/products"
            assert context["product_page"] == "Contractor bookings"
            assert {entry["key"] for entry in context["catalog"]} >= {"online_booking_present", "google_review_count"}
            return response_model.model_validate({
                "target": "Contractors without online scheduling",
                "source": "local_businesses",
                "trade": "Plumbing",
                "places": ["Toronto"],
                "unavailable": [{
                    "effect": "include",
                    "label": "Uses manual scheduling",
                    "evidence_needed": "Scheduling records or a statement by the business",
                }],
                "include": [
                    {"rule": {"attribute": "online_booking_present", "operator": "equals", "value": False}, "reason": "Booking gap"},
                    {"rule": {"attribute": "unknown_signal", "operator": "present"}, "reason": "Unsupported"},
                    {"rule": {"attribute": "google_review_count", "operator": "equals", "value": "20"}, "reason": "Wrong type"},
                ],
                "exclude": [
                    {"rule": {"attribute": "google_review_count", "operator": "at_most", "value": 2}, "reason": "Low review volume"},
                ],
            })

        def client(workflow, **scope):
            assert workflow == "vetting"
            assert scope == {"workspace_id": workspace, "product_id": product_id, "max_attempts": 1}
            return SimpleNamespace(generate_object=generate_object)

        monkeypatch.setattr(queue_worker, "get_ai_control", lambda _: SimpleNamespace(client=client))
        job_id = job.id
        queue_worker._execute_job(session, SimpleNamespace(), job)
        queue.complete(job_id)

        suggestions = read_product_signal_suggestions(session, product)
        assert suggestions.status == "ready"
        assert suggestions.draft_id == job_id
        assert suggestions.source == "local_businesses"
        assert suggestions.places == ["Toronto"]
        assert suggestions.unavailable[0].label == "Uses manual scheduling"
        assert [(item.rule.attribute, item.rule.value) for item in suggestions.include] == [("online_booking_present", False)]
        assert [(item.rule.attribute, item.rule.value) for item in suggestions.exclude] == [("google_review_count", 2)]
        assert product.search_signal_defaults is None
        assert product.search_draft is None
        assert read_product_signal_suggestions(session, product, draft_id=job_id).trade == "Plumbing"
        assert read_product_signal_suggestions(session, product, draft_id="another-draft").status == "not_requested"

        completed = session.get(QueueJobModel, job_id)
        completed.payload = {**completed.payload, "suggestions": {
            **completed.payload["suggestions"], "country_code": "MX",
        }}
        session.commit()
        assert read_product_signal_suggestions(session, product).status == "not_requested"

        refinement = signal_suggestions.DraftRefinement(guidance="Focus on Ottawa contractors")
        signal_suggestions.queue_product_search_draft(session, product, refinement)
        signal_suggestions.queue_product_search_draft(session, product, refinement)
        assert read_product_signal_suggestions(session, product).status == "pending"
        refreshed = queue.claim_next()
        assert refreshed.id != job_id
        assert refreshed.payload["refinement"]["guidance"] == "Focus on Ottawa contractors"
        assert queue.claim_next() is None


def test_product_link_fetch_skips_nonpublic_addresses(monkeypatch) -> None:
    monkeypatch.setattr(signal_suggestions.socket, "getaddrinfo",
                        lambda *args, **kwargs: [(None, None, None, None, ("127.0.0.1", 443))])

    def unexpected_request(**kwargs):
        pytest.fail("No HTTP client should open for a nonpublic address")

    monkeypatch.setattr(signal_suggestions.httpx, "Client", unexpected_request)
    assert signal_suggestions._public_page_text("https://booking.example") is None


def test_product_signal_defaults_and_search_exclusions_are_independent() -> None:
    workspace = "workspace:defaults"
    with _session_factory()() as session:
        products = ProductRepository(session, workspace_id=workspace)
        product = _offer(session, workspace_id=workspace)
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        first, second = session.scalars(select(BusinessModel).order_by(BusinessModel.display_name)).all()
        _store_google_reviews(session, first.id, 20)
        _store_google_reviews(session, second.id, 40)
        session.add(SignalDefinitionModel(
            id=new_id("signal"), key="google_review_count", label="Google review count",
            value_type="number", category="reputation", status="active",
        ))
        session.commit()

        def create(**filters):
            return create_profile_route(
                _profile_create(session, product_id=product.id, trades=["hvac"], customer_kind="residential",
                                market={"city": "Toronto", "radius_km": 25}, **filters),
                session, SimpleNamespace(workspace_id=workspace), services=None,
            )

        existing = create(attribute_workflow={"rules": []})
        exclusion = {"attribute": "google_review_count", "operator": "at_least", "value": 35}
        workflow = {"rules": [], "exclude_rules": [exclusion]}
        intent = {
            "target": "HVAC contractors",
            "source": "local_businesses",
            "unavailable": [{
                "effect": "include",
                "label": "Has a maintenance team",
                "evidence_needed": "Staff directory",
            }],
        }
        products.update(product.id, ProductUpdate(
            search_signal_defaults=workflow,
            search_draft={**intent, "schema_version": 2, "workflow": workflow, "city_ids": ["toronto"]},
        ))
        assert products.get(product.id).search_draft["schema_version"] == 2
        assert products.get(product.id).search_draft["city_ids"] == ["toronto"]
        assert products.get(product.id).search_draft["unavailable"] == intent["unavailable"]
        assert products.get(product.id).search_signal_defaults["exclude_rules"][0]["value"] == 35
        assert products.get(product.id).lead_workflow_version == 0
        with pytest.raises(ValueError, match="confirm which criteria"):
            create(draft_context=intent)
        updated = create(draft_context=intent, allow_partial=True)
        assert updated.audience.search_contract["draft_context"]["unavailable"] == intent["unavailable"]
        assert {item.business_id for item in existing.batch.leads} == {first.id, second.id}
        assert [item.business_id for item in updated.batch.leads] == [first.id]
        runs = AudienceRunService(session, workspace_id=workspace)
        runs.process(existing.audience.id)
        assert {item.business_id for item in runs.latest_leads_for_audience(existing.audience.id)} == {first.id, second.id}


def test_dismissed_business_stays_out_of_other_saved_searches_in_workspace() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        territory_service = TerritoryService(session, workspace_id="workspace:first")
        first_profile = territory_service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=1,
            )
        )
        second_profile = territory_service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=1,
            )
        )
        first_profile.batch_size = 1
        second_profile.batch_size = 1
        session.commit()
        service = AudienceRunService(session, workspace_id="workspace:first")

        first_run = service.create(first_profile.id)
        service.process(first_run.id)
        dismissed = service.get_read(first_run.id).results[0]
        service.update_result(
            dismissed.id,
            AudienceResultUpdate(review_status="not_fit"),
        )

        second_run = service.create(second_profile.id)
        service.process(second_run.id)
        second_results = service.get_read(second_run.id).results

        assert len(second_results) == 1
        assert second_results[0].business_id != dismissed.business_id


def test_dismissing_promoted_lead_blocks_business_from_other_saved_searches() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        territory_service = TerritoryService(session, workspace_id="workspace:first")
        first_profile = territory_service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=1,
            )
        )
        second_profile = territory_service.create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=1,
            )
        )
        first_profile.batch_size = 1
        second_profile.batch_size = 1
        session.commit()
        run_service = AudienceRunService(session, workspace_id="workspace:first")

        first_run = run_service.create(first_profile.id)
        run_service.process(first_run.id)
        first_result = run_service.get_read(first_run.id).results[0]
        promoted = AudienceOutreachService(
            session,
            workspace_id="workspace:first",
        ).promote(first_result.id)
        LeadRepository(session, workspace_id="workspace:first").update(
            promoted.id,
            LeadUpdate(review_status="not_fit"),
        )

        second_run = run_service.create(second_profile.id)
        run_service.process(second_run.id)
        second_results = run_service.get_read(second_run.id).results

        assert len(second_results) == 1
        assert second_results[0].business_id != first_result.business_id


def test_audience_run_returns_partial_stored_results_without_collection() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=25,
            )
        )
        service = AudienceRunService(session, workspace_id="workspace:first")

        run = service.create(profile.id)
        run, needs_expansion = service.process(run.id)

        assert run.match_state == "partial"
        assert run.match_result_count == 2
        assert run.match_completed_at is not None
        assert needs_expansion is False
        assert len(service.latest_leads_for_audience(profile.id)) == 2
        assert run.folder_id is not None
        folder = session.get(AudienceFolderModel, run.folder_id)
        assert folder is not None
        assert folder.name == "HVAC"
        assert folder.niche_id == profile.niche_id
        assert session.scalar(select(func.count()).select_from(QueueJobModel)) == 0


def test_audience_result_creates_outreach_records_only_after_user_action() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=15,
            )
        )
        profile.batch_size = 1
        session.commit()
        runs = AudienceRunService(session, workspace_id="workspace:first")
        run = runs.create(profile.id)
        runs.process(run.id)
        result = runs.get_read(run.id).results[0]

        assert session.scalar(select(func.count()).select_from(CampaignModel)) == 0
        runs.update_result(
            result.id,
            AudienceResultUpdate(shortlisted=True),
        )
        outreach = AudienceOutreachService(
            session,
            workspace_id="workspace:first",
        )
        lead = outreach.promote(result.id)
        repeated = outreach.promote(result.id)
        OutcomeService(
            session,
            workspace_id="workspace:first",
        ).record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.CONTACTED,
                channel=OutcomeChannel.EMAIL,
            ),
        )

        assert lead.id == repeated.id
        assert lead.shortlisted_at is not None
        assert session.scalar(select(func.count()).select_from(CampaignModel)) == 1
        assert session.scalar(select(func.count()).select_from(LeadModel)) == 1
        batch = current_profile_batch(
            profile.id,
            session,
            SimpleNamespace(workspace_id="workspace:first"),
        )
        assert batch.outreach_campaign_id == lead.campaign_id
        assert batch.leads[0].outreach_lead_id == lead.id
        assert batch.leads[0].last_contacted_at is not None


def test_audience_result_suppression_blocks_shortlisting_without_creating_a_lead() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=15,
            )
        )
        profile.batch_size = 1
        session.commit()
        runs = AudienceRunService(session, workspace_id="workspace:first")
        run = runs.create(profile.id)
        runs.process(run.id)
        result = runs.get_read(run.id).results[0]

        blocked = runs.update_contact_policy(
            result.id,
            LeadContactPolicyUpdate(
                status=ContactPolicyStatus.SUPPRESSED,
                reason="Do not contact.",
                scope=SuppressionScope.WORKSPACE,
            ),
        )

        assert blocked.contact_policy_status == ContactPolicyStatus.SUPPRESSED.value
        assert session.scalar(select(func.count()).select_from(LeadModel)) == 0
        with pytest.raises(ConflictError, match="blocked from outreach"):
            runs.update_result(result.id, AudienceResultUpdate(shortlisted=True))


def test_profile_match_excludes_only_explicit_true_classifications() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        businesses[0].is_chain = True
        businesses[1].is_chain = None
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=["chains"],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [businesses[1].display_name]
        assert rows[0]["raw"]["profile_match"]["classifications"]["is_chain"] is None


def test_profile_match_ignores_quarantined_seed_membership() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        memberships = list(
            session.scalars(
                select(BusinessNicheMembershipModel).order_by(
                    BusinessNicheMembershipModel.business_id
                )
            )
        )
        quarantined = session.get(BusinessModel, memberships[0].business_id)
        quarantined.status = "quarantined"
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert len(rows) == 1


def test_profile_signals_deliver_only_confirmed_matches() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        BusinessAttributeRepository(session).upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="missing",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [businesses[1].display_name]
        assert rows[0]["raw"]["profile_match"]["rank_position"] == 1
        assert rows[0]["raw"]["profile_match"]["matched_signal_count"] == 1
        assert rows[0]["raw"]["profile_match"]["signals"]["website_unavailable"]["matched"] is True
        matched_signal = rows[0]["raw"]["profile_match"]["matched_signals"][0]
        assert matched_signal["attribute_id"]
        assert matched_signal["source"] == "google_places"
        assert matched_signal["pitch_eligible"] is False
        assert {
            "signal_key": matched_signal["signal_key"],
            "attribute_key": matched_signal["attribute_key"],
            "value": matched_signal["value"],
            "confidence": matched_signal["confidence"],
        } == {
            "signal_key": "website_unavailable",
            "attribute_key": "website_status",
            "value": "missing",
            "confidence": "confirmed",
        }

        # No parallel validation log participates in matching.
        assert len(ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )) == 1


def test_website_upgrade_keeps_unmeasured_sites_and_ignores_scores() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        for business in businesses:
            business.website_url = (
                f"https://{business.display_name.lower().replace(' ', '-')}.example"
            )
        session.add(
            SignalDefinitionModel(
                id=new_id("signal"),
                key="website_quality_score",
                label="Website quality score",
                value_type="number",
                category="website",
                status="active",
                collector_key="pagespeed_mobile",
                extractor_key="pagespeed_quality_score",
                freshness_days=30,
                opportunity_direction="lower_is_opportunity",
                config={"audience_min_score": 50},
            )
        )
        attributes = BusinessAttributeRepository(session)
        attributes.upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key="website_quality_score",
                value=20,
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[0].id),
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                services=["website_upgrade"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [
            businesses[0].display_name,
            businesses[1].display_name,
        ]
        for row in rows:
            match = row["raw"]["profile_match"]
            assert "website_improvement_score" not in match
            assert match["matched_signals"][0]["confidence"] == "possible"
            assert match["matched_signals"][0]["pitch_eligible"] is False
        assert rows[0]["raw"]["business_attributes"]["website_quality_score"] == 20
        assert "website_quality_score" not in rows[1]["raw"]["business_attributes"]

        attributes.upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key="website_quality_score",
                value=90,
                observed_at=utcnow() + timedelta(seconds=1),
                source_evidence_id=_latest_evidence_id(session, businesses[0].id),
            ),
        )
        session.commit()

        reranked = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in reranked] == [row["title"] for row in rows]

        # Apply the website-status ordering before cutting the first page.
        businesses[1].website_url = None
        attributes.upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key="website_status",
                value="missing",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        profile.service_keys = ["website_availability", "website_upgrade"]
        profile.signal_keys = ["website_status", "website_quality_score"]
        session.flush()
        first_page = ProfileMatchService(session).match(
            profile=profile, niche_ids=[profile.niche_id], limit=1,
        )
        assert [row["title"] for row in first_page] == [businesses[1].display_name]


def test_profile_matches_google_operational_business_with_no_listed_website() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        attributes = BusinessAttributeRepository(session)
        for business in businesses:
            source_evidence_id = _latest_evidence_id(session, business.id)
            attributes.upsert(
                business.id,
                BusinessAttributeValue(
                    key=BusinessAttributeKey.WEBSITE_STATUS,
                    value="present",
                    observed_at=utcnow(),
                    source_evidence_id=source_evidence_id,
                ),
            )
        target = businesses[0]
        source_evidence_id = _latest_evidence_id(session, target.id)
        for key, value in (
            (BusinessAttributeKey.WEBSITE_STATUS, "not_listed"),
            (BusinessAttributeKey.BUSINESS_OPERATIONAL, True),
            ("google_business_profile_present", True),
            ("city", "toronto"),
        ):
            attributes.upsert(
                target.id,
                BusinessAttributeValue(
                    key=key,
                    value=value,
                    observed_at=utcnow(),
                    source_evidence_id=source_evidence_id,
                ),
            )
        membership = session.scalar(
            select(BusinessNicheMembershipModel).where(
                BusinessNicheMembershipModel.business_id == target.id
            )
        )
        membership.market_key = "toronto gta"
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="both",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [target.display_name]
        evidence = rows[0]["raw"]["profile_match"]["signals"][
            "website_unavailable"
        ]
        assert evidence["value"] == "not_listed"
        assert "opportunity_score" not in evidence
        assert evidence["matched"] is True


def test_profile_match_uses_the_signal_fact_observation_as_its_source() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        business = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )[1]
        canonical = CanonicalRepository(session)
        website_evidence = canonical.record_business_evidence(
            business=business,
            source="company_website_signal",
            raw={
                "source": "company_website_signal",
                "source_url": "https://hvac.example/contact",
                "website_enrichment": {"availability_status": "unavailable"},
            },
        )
        canonical.record_business_evidence(
            business=business,
            source="pagespeed_mobile",
            raw={
                "source": "pagespeed_mobile",
                "source_url": "https://hvac.example",
                "pagespeed_mobile": {"performance_score": 62},
            },
        )
        BusinessAttributeRepository(session).upsert(
            business.id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="unavailable",
                observed_at=utcnow(),
                    source_provider="company_website_signal",
                    source_url="https://hvac.example/contact",
                    evidence_hash="website-signal",
                    evidence={
                        "source": "company_website_signal",
                        "source_url": "https://hvac.example/contact",
                        "website_enrichment": {"availability_status": "unavailable"},
                    },
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert rows[0]["source"] == "company_website_signal"
        matched = rows[0]["raw"]["profile_match"]["matched_signals"][0]
        assert matched["source"] == "company_website_signal"
        assert matched["attribute_id"]
        assert matched["source_url"] == "https://hvac.example/contact"


def test_profile_does_not_rank_staged_dynamic_signal_definition() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        definition = SignalDefinitionModel(
            id=new_id("signal"),
            key="mobile_viewport_present",
            label="Mobile viewport present",
            value_type="boolean",
            category="performance",
            status="active",
            collector_key="website_dom",
            extractor_key="payload_path",
            freshness_days=30,
            opportunity_direction="false_is_opportunity",
            config={"payload_path": "website_enrichment.has_mobile_viewport"},
            version=1,
        )
        session.add(definition)
        session.flush()
        BusinessAttributeRepository(session).upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=definition.key,
                value=False,
                observed_at=utcnow(),
                source_evidence_id=None,
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[definition.key],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert rows == []
        run = AudienceRunService(
            session,
            workspace_id="workspace:first",
        ).create(profile.id)
        processed, _ = AudienceRunService(
            session,
            workspace_id="workspace:first",
        ).process(run.id)
        collection_jobs = list(
            session.scalars(
                select(QueueJobModel).where(
                    QueueJobModel.type == JobType.SIGNAL_COLLECTION.value
                )
            )
        )
        assert processed.match_state == "partial"
        assert processed.match_result_count == 0
        assert collection_jobs == []


def test_profile_does_not_rank_staged_probable_website_evidence() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        business = session.scalar(
            select(BusinessModel).order_by(BusinessModel.display_name)
        )
        definition = SignalDefinitionModel(
            id=new_id("signal"),
            key="website_status",
            label="Website status",
            value_type="text",
            category="website",
            status="active",
            collector_key="website_http",
            extractor_key="website_status",
            freshness_days=30,
            opportunity_direction="missing_is_opportunity",
            config={
                "opportunity_values": [
                    "missing",
                    "not_listed",
                    "unavailable",
                    "parked",
                ]
            },
            version=1,
        )
        session.add(definition)
        session.flush()
        BusinessAttributeRepository(session).upsert(
            business.id,
            BusinessAttributeValue(
                key=definition.key,
                value="not_listed",
                observed_at=utcnow(),
                source_evidence_id=None,
                confidence=65,
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[definition.key],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert rows == []

        session.add(
            BusinessIndexSegmentModel(
                id=new_id("index_segment"),
                niche_id=profile.niche_id,
                market_key=profile.market_key,
                market_label=profile.city,
                status="active",
                demand_count=1,
                target_business_count=25,
                source_plan=[],
                source_state={},
            )
        )
        session.commit()
        run = AudienceRunService(
            session,
            workspace_id="workspace:first",
        ).create(profile.id)
        processed, _ = AudienceRunService(
            session,
            workspace_id="workspace:first",
        ).process(run.id)
        audit_jobs = list(
            session.scalars(
                select(QueueJobModel).where(
                    QueueJobModel.type
                    == JobType.BUSINESS_OPPORTUNITY_AUDIT.value
                )
            )
        )
        website_collection_jobs = list(
            session.scalars(
                select(QueueJobModel).where(
                    QueueJobModel.type == JobType.SIGNAL_COLLECTION.value,
                    QueueJobModel.payload["signal_definition_id"].as_string()
                    == definition.id,
                )
            )
        )

        assert processed.match_state == "partial"
        assert processed.match_result_count == 0
        assert audit_jobs == []
        assert website_collection_jobs == []


def test_profile_opportunity_matches_business_attribute_directly() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        business = session.scalar(select(BusinessModel).order_by(BusinessModel.display_name))
        signal = SignalDefinitionModel(
            id=new_id("signal"),
            key="website_status",
            label="Website status",
            value_type="text",
            category="website",
            status="active",
            collector_key="website_presence",
            extractor_key="website_status",
            freshness_days=30,
            opportunity_direction="categorical",
            config={
                "opportunity_values": ["missing"],
                "audience_min_score": 50,
            },
            version=1,
        )
        session.add(signal)
        session.flush()
        BusinessAttributeRepository(session).upsert(
            business.id,
            BusinessAttributeValue(
                key=signal.key,
                value="missing",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, business.id),
            ),
        )
        session.commit()

        profile = TerritoryService(session, workspace_id="workspace:first").create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                services=["website_availability"],
                limit=25,
            )
        )
        rows = ProfileMatchService(session).match(
            profile=profile, niche_ids=[profile.niche_id], limit=25
        )

        assert profile.service_keys == ["website_availability"]
        assert profile.signal_keys == [signal.key]
        match = rows[0]["raw"]["profile_match"]
        assert match["matched_services"] == [{
            "service_key": "website_availability",
            "label": "No website",
            "supporting_evidence": match["matched_signals"],
        }]
        assert match["matched_signals"][0]["value"] == "missing"
        assert match["matched_signals"][0]["confidence"] == "confirmed"


def test_no_website_filter_does_not_match_thin_or_present_website() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        definition = SignalDefinitionModel(
            id=new_id("signal"),
            key=BusinessAttributeKey.WEBSITE_STATUS,
            label="Website status",
            value_type="text",
            category="website",
            status="active",
            collector_key="website_presence",
            extractor_key="website_status",
            freshness_days=30,
            opportunity_direction="categorical",
            config={"audience_min_score": 70},
            version=1,
        )
        session.add(definition)
        session.flush()
        attributes = BusinessAttributeRepository(session)
        attributes.upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="thin",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[0].id),
            ),
        )
        attributes.upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="present",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        session.commit()
        profile = TerritoryService(session, workspace_id="workspace:first").create_profile(
            _profile_create(
                session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                services=["website_availability"],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert rows == []


def test_profile_matching_does_not_depend_on_learned_outcome_models() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        facts = BusinessAttributeRepository(session)
        facts.upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.GOOGLE_REVIEW_COUNT,
                value=8,
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[0].id),
            ),
        )
        facts.upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.GOOGLE_REVIEW_COUNT,
                value=12,
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["reviews_under_15"],
                exclude=[],
                limit=25,
            )
        )
        session.commit()

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert {row["title"] for row in rows} == {
            businesses[0].display_name,
            businesses[1].display_name,
        }
        assert all(
            row["raw"]["profile_match"]["matched_signal_count"] == 1
            for row in rows
        )
        assert all(
            "outcome_adjustment" not in row["raw"]["profile_match"]
            for row in rows
        )


def test_profile_stale_or_missing_signal_facts_do_not_enter_delivery() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        BusinessAttributeRepository(session).upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="missing",
                observed_at=utcnow() - timedelta(days=60),
                source_evidence_id=None,
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert rows == []


def test_profile_website_signal_requires_confirmed_missing_evidence() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        BusinessAttributeRepository(session).upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="missing",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [businesses[1].display_name]
        assert rows[0]["raw"]["profile_match"]["confirmed_signal_count"] == 1
        website_evidence = rows[0]["raw"]["profile_match"]["signals"][
            "website_unavailable"
        ]
        assert {
            "attribute_key": website_evidence["attribute_key"],
            "value": website_evidence["value"],
            "matched": website_evidence["matched"],
            "confidence": website_evidence["confidence"],
        } == {
            "attribute_key": "website_status",
            "value": "missing",
            "matched": True,
            "confidence": "confirmed",
        }
        assert website_evidence["attribute_id"]
        campaign = CampaignRepository(
            session,
            workspace_id="workspace:first",
        ).create(
            CampaignCreate(
                product_id=offer.id,
                territory_id=profile.id,
                name="Website confidence delivery",
                max_leads=25,
            )
        )
        service = CampaignService.__new__(CampaignService)
        service.session = session
        service.campaigns = CampaignRepository(
            session,
            workspace_id="workspace:first",
        )
        service.leads = LeadRepository(
            session,
            workspace_id="workspace:first",
        )

        leads = service.materialize_profile_matches(campaign.id, rows)

        assert [lead.qualification.fit_status for lead in leads if lead.qualification] == [
            AgentFitStatus.GOOD_FIT,
        ]


def test_profile_signals_rank_equal_confirmed_matches_by_distance() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        facts = BusinessAttributeRepository(session)
        for business in businesses:
            facts.upsert(
                business.id,
                BusinessAttributeValue(
                    key=BusinessAttributeKey.WEBSITE_STATUS,
                    value="missing",
                    observed_at=utcnow(),
                        source_evidence_id=_latest_evidence_id(session, business.id),
                ),
            )
        facts.upsert(
            businesses[1].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.GOOGLE_REVIEW_COUNT,
                value=8,
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, businesses[1].id),
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable", "reviews_under_15"],
                exclude=[],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [
            businesses[0].display_name,
            businesses[1].display_name,
        ]
        assert [
            row["raw"]["profile_match"]["matched_signal_count"] for row in rows
        ] == [1, 2]
        assert "score_breakdown" not in rows[0]["raw"]["profile_match"]


def test_profile_materialization_qualifies_only_confirmed_signal_rows() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        business = session.scalar(
            select(BusinessModel).order_by(BusinessModel.display_name).limit(1)
        )
        assert business is not None
        BusinessAttributeRepository(session).upsert(
            business.id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.WEBSITE_STATUS,
                value="missing",
                observed_at=utcnow(),
                source_evidence_id=_latest_evidence_id(session, business.id),
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=["website_unavailable"],
                exclude=[],
                limit=25,
            )
        )
        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )
        campaign = CampaignRepository(
            session,
            workspace_id="workspace:first",
        ).create(
            CampaignCreate(
                product_id=offer.id,
                territory_id=profile.id,
                name="Confirmed signal delivery",
                max_leads=25,
            )
        )
        service = CampaignService.__new__(CampaignService)
        service.session = session
        service.campaigns = CampaignRepository(
            session,
            workspace_id="workspace:first",
        )
        service.leads = LeadRepository(
            session,
            workspace_id="workspace:first",
        )

        leads = service.materialize_profile_matches(campaign.id, rows)

        assert len(leads) == 1
        assert leads[0].qualification is not None
        assert leads[0].qualification.qualified is True
        assert leads[0].qualification.fit_status == AgentFitStatus.GOOD_FIT
        assert leads[0].qualification.positive_signals == [
            "website_unavailable: website_status=missing"
        ]

        general_profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=25,
            )
        )
        general_rows = ProfileMatchService(session).match(
            profile=general_profile,
            niche_ids=[general_profile.niche_id],
            limit=25,
        )
        general_campaign = service.campaigns.create(
            CampaignCreate(
                product_id=offer.id,
                territory_id=general_profile.id,
                name="General business delivery",
                max_leads=25,
            )
        )

        general_leads = service.materialize_profile_matches(
            general_campaign.id,
            general_rows,
        )

        assert len(general_leads) == 2
        assert all(
            lead.qualification is not None
            and lead.qualification.qualified is False
            and lead.qualification.fit_status == AgentFitStatus.MAYBE
            for lead in general_leads
        )



def test_profile_closed_filter_uses_canonical_business_status() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(
            session.scalars(select(BusinessModel).order_by(BusinessModel.display_name))
        )
        businesses[0].status = "closed"
        BusinessAttributeRepository(session).upsert(
            businesses[0].id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.BUSINESS_OPERATIONAL,
                value=True,
                observed_at=utcnow(),
                source_evidence_id=None,
            ),
        )
        session.commit()
        profile = TerritoryService(
            session,
            workspace_id="workspace:first",
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["hvac"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=["closed"],
                limit=25,
            )
        )

        rows = ProfileMatchService(session).match(
            profile=profile,
            niche_ids=[profile.niche_id],
            limit=25,
        )

        assert [row["title"] for row in rows] == [businesses[1].display_name]


def test_scheduler_enqueues_one_active_job_per_territory_and_date() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                confirmed=True,
            )
        )
        territory.next_run_at = datetime(2026, 9, 28, tzinfo=timezone.utc)
        session.commit()
        now = datetime(2026, 9, 28, 12, tzinfo=timezone.utc)

        enqueue_due_territories(session, now=now)
        enqueue_due_territories(session, now=now)

        jobs = list(session.scalars(select(QueueJobModel)))
        assert len(jobs) == 1
        run = session.get(TerritoryModel, jobs[0].payload["audience_run_id"])
        assert run is not None
        assert run.id == territory.id



def test_existing_search_can_be_attached_to_territory() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                confirmed=True,
            )
        )
        campaigns = CampaignRepository(session, workspace_id="workspace:first")
        campaign = campaigns.create(
            CampaignCreate(product_id=offer.id, name="HVAC Toronto", max_leads=10)
        )
        lead = LeadRepository(session, workspace_id="workspace:first").create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(company_name="Existing HVAC", geography="Toronto"),
        )
        outcome = OutcomeService(session, workspace_id="workspace:first").record(
            lead.id,
            LeadOutcomeCreate(outcome=LeadOutcome.CONTACTED, channel=OutcomeChannel.EMAIL),
        )

        campaigns.update(campaign.id, CampaignUpdate(territory_id=territory.id))

        assert campaigns.get(campaign.id).territory_id == territory.id
        assert LeadRepository(session, workspace_id="workspace:first").get(lead.id).territory_id == territory.id
        attached_outcome = session.get(LeadOutcomeModel, outcome.id)
        assert attached_outcome is not None
        assert attached_outcome.territory_id == territory.id
        assert attached_outcome.niche_id == territory.niche_id
        assert attached_outcome.market_key == territory.market_key


def test_unassigned_lead_can_be_assigned_to_an_audience() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                confirmed=True,
            )
        )
        campaign = CampaignRepository(session, workspace_id="workspace:first").create(
            CampaignCreate(product_id=offer.id, name="Unassigned leads", max_leads=10)
        )
        repository = LeadRepository(session, workspace_id="workspace:first")
        lead = repository.create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(company_name="Unassigned HVAC", geography="Toronto"),
        )

        assigned = repository.update(lead.id, LeadUpdate(territory_id=territory.id))

        assert assigned.territory_id == territory.id


def test_workspace_lead_read_model_returns_counts_and_one_page() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        campaign = CampaignRepository(session, workspace_id="workspace:first").create(
            CampaignCreate(product_id=offer.id, name="Workspace leads", max_leads=10)
        )
        repository = LeadRepository(session, workspace_id="workspace:first")
        active = repository.create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(
                company_name="Active Painting", geography="Toronto", source="google_places",
                raw={"id": "places/active-painting", "businessStatus": "OPERATIONAL"},
            ),
        )
        dismissed = repository.create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(company_name="Dismissed Painting", geography="Toronto"),
        )
        repository.update(
            dismissed.id,
            LeadUpdate(review_status="not_fit"),
        )
        service = WorkspaceLeadService(session, workspace_id="workspace:first")

        _store_test_evaluation(session, active.business_id, workspace_id="workspace:first")
        counts = service.counts()
        page = service.page(view="inbox", limit=1)

        assert counts.leads == 1
        assert counts.dismissed == 1
        assert counts.all == 2
        assert page.total == 1
        assert page.items[0].id == active.id
        assert page.evaluations == {}


def test_inbox_opportunity_sort_uses_live_contacts_and_orders_before_pagination() -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        campaign = CampaignRepository(session, workspace_id=workspace).create(
            CampaignCreate(product_id=offer.id, name="Ranked leads", max_leads=10)
        )
        leads = LeadRepository(session, workspace_id=workspace)
        now = utcnow()
        cases = (
            ("Mixed findings", "a", "team@a.example", {"C2": "No quote form", "C1": "Plain-text number"}, 2),
            ("Quote form only", "b", "team@b.example", {"C2": "No quote form"}, 1),
            ("Email suppressed", "c", "team@c.example", {"C2": "No quote form", "C1": "Plain-text number",
                                                        "C3": "No clear action"}, 0),
            ("No public website", "d", "team@d.example", {}, 0),
            ("Website form only", "e", None, {"T4": "No named testimonials"}, 0),
        )
        seeded = []
        for name, slug, email, findings, age in cases:
            website_url = f"https://{slug}.example/" if findings else None
            lead = leads.create_from_seed(
                campaign.id, offer.id, LeadSeedInput(
                    company_name=name, source="google_places", geography="Toronto",
                    website_url=website_url, contact_email=email,
                    raw={
                        "id": f"places/{slug}", "businessStatus": "OPERATIONAL",
                        "displayName": {"text": name}, "websiteUri": website_url,
                    },
                ),
            )
            _store_google_reviews(session, lead.business_id, 24)
            business = session.get(BusinessModel, lead.business_id)
            assert bool(business.website_url) == bool(website_url)
            review = {
                "verdict": "qualified", "policy_version": POLICY_VERSION, "website_url": business.website_url,
                "assessment": {"website_state": "findings" if findings else "missing"},
                "evidence": [{"key": "website_status", "value": "present" if findings else "missing"}],
            }
            if findings:
                review["website_checks"] = build_checks({
                    key: check_result("fail", observation, source="code") for key, observation in findings.items()
                })
            evaluation = LeadEvaluationModel(
                workspace_id=workspace, business_id=lead.business_id, job_id=f"job-{slug}",
                website_url=business.website_url, verdict="qualified", rubric_version=POLICY_VERSION,
                expires_at=now + timedelta(days=1), updated_at=now - timedelta(days=age),
            )
            update_evaluation_review(evaluation, review)
            session.add(evaluation)
            seeded.append(lead)
        session.commit()
        mixed, quote, suppressed, missing, form = seeded
        ContactSuppressionRepository(session).set_policy(
            workspace_id=workspace, product_id=offer.id, identifiers=[("email", suppressed.contact_email)],
            status=ContactPolicyStatus.SUPPRESSED, reason=None, scope=SuppressionScope.WORKSPACE,
        )
        BusinessAttributeRepository(session).upsert(
            form.business_id,
            BusinessAttributeValue(
                key="contact_form_url", value="https://e.example/contact", source_provider="test",
                evidence_hash="b" * 64, confidence=95, observed_at=now, expires_at=now + timedelta(days=1),
            ),
            commit=True,
        )
        inbox = WorkspaceLeadService(session, workspace_id=workspace)
        first = inbox.page(sort="opportunity", limit=1, include_evaluations=True)
        assert first.total == 5
        assert [item.company_name for item in first.items] == ["Mixed findings"]
        assert set(first.opportunities) == set(first.evaluations) == {mixed.business_id}
        assert [finding.id for finding in first.opportunities[mixed.business_id].reasons] == ["C2", "C1"]
        second = inbox.page(sort="opportunity", limit=4, offset=1)
        assert [item.id for item in second.items] == [quote.id, form.id, missing.id, suppressed.id]
        assert second.evaluations == {}
        assert second.opportunities[form.business_id].contactable is True
        assert second.opportunities[suppressed.business_id].contactable is False
        assert second.opportunities[missing.business_id].reasons[0].id == "website-status"
        assert [item.id for item in inbox.page(website="no_website").items] == [missing.id]
        assert inbox.page(website="has_website").total == 4
        assert inbox.page(website="no_website").counts.leads == 5

        # Current contact changes affect ordering immediately without re-evaluating the website.
        contact = session.get(ContactModel, mixed.contact_id)
        contact.verification_status = "invalid"
        session.commit()
        assert inbox.page(sort="opportunity", limit=1).items[0].id == quote.id

        # A row written during rollout can be ranked from saved findings under the current version.
        evaluation = session.get(LeadEvaluationModel, (workspace, quote.business_id))
        evaluation.opportunity_key = "0"
        evaluation.opportunity_sort_version = OPPORTUNITY_SORT_VERSION - 1
        session.commit()
        assert inbox.page(sort="opportunity", limit=1).items[0].id == quote.id

        business = session.get(BusinessModel, mixed.business_id)
        business.phone = "+14165550116"
        session.commit()
        assert inbox.page(sort="opportunity", limit=1).items[0].id == mixed.id


def test_background_evaluation_gates_saved_searches_and_inbox() -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        businesses = list(session.scalars(select(BusinessModel).order_by(BusinessModel.display_name)))
        before, candidate = businesses
        _store_test_evaluation(session, before.id, workspace_id=workspace, verdict="medium_fit")
        _store_test_evaluation(session, candidate.id, workspace_id=workspace, version="v2")  # Legacy qualified verdict.
        BusinessAttributeRepository(session).upsert(
            candidate.id,
            BusinessAttributeValue(
                key="website_status", value="missing", confidence=95, observed_at=utcnow(),
                source_provider="test", source_url="https://example.test/business-listing",
            ),
            commit=True,
        )
        service = TerritoryService(session, workspace_id=workspace)
        profiles = [
            service.create_profile(_profile_create(
                session, product_id=offer.id, trades=["hvac"], customer_kind="residential",
                market={"city": "Toronto", "radius_km": radius}, signals=[], exclude=[], limit=1,
            ))
            for radius in (25, 50)
        ]
        runs = AudienceRunService(session, workspace_id=workspace)
        for profile in profiles:
            profile.batch_size = 1
            runs.process(runs.create(profile.id).id)
            assert runs.latest_lead_page(profile.id) == ([], None)

        ai = SimpleNamespace(
            estimate=lambda *_args, **_kwargs: {"model": None, "estimated_micros": None},
        )
        inbox = WorkspaceLeadService(session, workspace_id=workspace)
        assert inbox.page().total == 0
        assert enqueue_lead_evaluations(session, ai, daily_limit=1) == 0
        _store_google_reviews(session, candidate.id, 24)
        assert enqueue_lead_evaluations(session, ai, daily_limit=1) == 1
        assert enqueue_lead_evaluations(session, ai, daily_limit=1) == 0
        queue = QueueRepository(session)
        job = queue.claim_next()
        assert job.payload["target"] == f"business:{candidate.id}"
        assert runs.lead_count(profiles[0].id) == 0
        evaluate_lead(session, ai, job)
        queue.complete(job.id)
        assert enqueue_searches_with_new_evaluations(session) == 2
        for _ in profiles:
            refresh = queue.claim_next()
            assert refresh.type == JobType.AUDIENCE_RUN
            runs.process(refresh.payload["audience_run_id"])
            queue.complete(refresh.id)
        assert all(runs.lead_count(profile.id) == 1 for profile in profiles)
        page = inbox.page(limit=1, include_evaluations=True)
        assert [item.business_id for item in page.items] == [candidate.id]
        assert {key: summary.model_dump() for key, summary in page.evaluations.items()} == {
            candidate.id: {
                "findings": [{"id": "website-status", "label": "Website", "observation": "No website found."}],
                "website_detail": "No website found.",
            },
        }
        review = LeadEvaluationService(session, workspace).status([f"business:{candidate.id}"])
        evaluated = review[f"business:{candidate.id}"]["review"]
        assert next(item["value"] for item in evaluated["evidence"] if item["key"] == "website_status") == "missing"
        assert evaluated["assessment"]["review_count"] == 24

        # A new URL invalidates a no-website verdict before a search is refreshed.
        candidate = session.get(BusinessModel, candidate.id)
        candidate.website_url = "https://candidate.example"
        session.commit()
        updated_page = inbox.page(include_evaluations=True)
        assert updated_page.total == 0
        assert updated_page.evaluations == {}
        assert runs.latest_lead_page(profiles[0].id) == ([], None)

        candidate.website_url = None
        session.commit()
        [result] = runs.latest_leads_for_audience(profiles[0].id)
        runs.update_result(result.id, AudienceResultUpdate(shortlisted=True))
        candidate.website_url = "https://candidate.example"
        session.commit()
        runs.process(profiles[0].id)
        assert runs.latest_leads_for_audience(profiles[0].id) == []
        assert session.get(AudienceResultModel, result.id) is not None
        assert [lead.business_id for lead in inbox.page(view="shortlisted").items] == [candidate.id]


def test_incomplete_evaluations_and_expired_reviews_stay_out_of_leads() -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session)
        incomplete, qualified = list(session.scalars(select(BusinessModel).order_by(BusinessModel.display_name)))
        incomplete_id, qualified_id = incomplete.id, qualified.id
        profile = TerritoryService(session, workspace_id=workspace).create_profile(_profile_create(
            session, product_id=offer.id, trades=["hvac"], customer_kind="residential",
            market={"city": "Toronto", "radius_km": 25}, signals=[], exclude=[], limit=1,
        ))
        profile.batch_size = 1
        runs = AudienceRunService(session, workspace_id=workspace)
        runs.process(runs.create(profile.id).id)
        inbox = WorkspaceLeadService(session, workspace_id=workspace)
        assert inbox.page().total == 0

        queue = QueueRepository(session)
        _store_test_evaluation(session, incomplete_id, workspace_id=workspace, verdict="insufficient_evidence")
        assert enqueue_searches_with_new_evaluations(session) == 0
        runs.process(profile.id)
        assert runs.latest_leads_for_audience(profile.id) == []
        assert inbox.page().total == 0

        _store_test_evaluation(session, qualified_id, workspace_id=workspace)
        assert enqueue_searches_with_new_evaluations(session) == 1
        refresh = queue.claim_next()
        runs.process(refresh.payload["audience_run_id"])
        queue.complete(refresh.id)
        assert [item.business_id for item in runs.latest_leads_for_audience(profile.id)] == [qualified_id]
        assert [item.business_id for item in inbox.page().items] == [qualified_id]

        count = session.scalar(select(BusinessAttributeModel).where(
            BusinessAttributeModel.business_id == qualified_id,
            BusinessAttributeModel.attribute_key == "google_review_count",
        ))
        count.expires_at = utcnow() - timedelta(seconds=1)
        session.commit()
        assert inbox.page().total == 0
        assert runs.latest_leads_for_audience(profile.id) == []


def test_saved_results_and_inbox_require_current_google_operating_status() -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for=workspace)
        profile = TerritoryService(session, workspace_id=workspace).create_profile(_profile_create(
            session, product_id=offer.id, trades=["hvac"], customer_kind="residential",
            market={"city": "Toronto", "radius_km": 25}, signals=[], exclude=[], limit=2,
        ))
        profile.batch_size = 2
        runs = AudienceRunService(session, workspace_id=workspace)
        runs.process(runs.create(profile.id).id)
        inbox = WorkspaceLeadService(session, workspace_id=workspace)
        assert inbox.page().total == runs.lead_count(profile.id) == 2

        operational_facts = list(session.scalars(
            select(BusinessAttributeModel)
            .where(BusinessAttributeModel.attribute_key == "business_operational")
            .order_by(BusinessAttributeModel.business_id)
        ))
        unverified, expired = operational_facts
        unverified_business_id = unverified.business_id
        session.delete(unverified)
        expired.expires_at = utcnow() - timedelta(seconds=1)
        session.commit()

        assert inbox.page().total == 0
        assert runs.latest_lead_page(profile.id) == ([], None)

        BusinessAttributeRepository(session).upsert(
            unverified_business_id,
            BusinessAttributeValue(
                key=BusinessAttributeKey.BUSINESS_OPERATIONAL,
                value=True,
                observed_at=utcnow(),
                source_provider="openstreetmap",
                evidence_hash="a" * 64,
            ),
            commit=True,
        )
        assert inbox.page().total == 0
        assert runs.latest_lead_page(profile.id) == ([], None)
        runs.process(profile.id)
        assert runs.lead_count(profile.id) == 0

        canonical = CanonicalRepository(session)
        business = session.get(BusinessModel, unverified_business_id)
        canonical.record_business_evidence(
            business=business,
            source="google_places",
            raw={"id": f"places/{business.id}", "businessStatus": "OPERATIONAL"},
        )
        runs.process(profile.id)
        assert [item.business_id for item in runs.latest_leads_for_audience(profile.id)] == [business.id]
        assert [item.business_id for item in inbox.page().items] == [business.id]


def test_evaluation_uses_the_workspace_inbox_and_reuses_existing_jobs() -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        campaign = CampaignRepository(session, workspace_id=workspace).create(
            CampaignCreate(product_id=offer.id, name="Leads to evaluate", max_leads=10)
        )
        repository = LeadRepository(session, workspace_id=workspace)
        first, second, dismissed, other = [
            repository.create_from_seed(
                campaign.id, offer.id, LeadSeedInput(company_name=name, geography="Toronto"),
            )
            for name in ("North Painting", "West Painting", "Closed Painting", "Garden Services")
        ]
        repository.update(dismissed.id, LeadUpdate(review_status="not_fit"))
        ai = SimpleNamespace(
            estimate=lambda *_args, **_kwargs: {"model": "test", "label": "Test", "estimated_micros": 2000},
            client=lambda *_args, **_kwargs: None,
        )
        service = LeadEvaluationService(session, workspace)
        keys = [f"business:{lead.business_id}" for lead in (first, second)]
        assert WorkspaceLeadService(session, workspace_id=workspace).page(search="painting", limit=1).total == 0
        scope = EvaluationScope(search="painting")
        estimate, targets = service.prepare(scope, ai)
        assert targets == sorted(keys)
        assert estimate["estimated_micros"] == 0
        selected, _ = service.prepare(EvaluationScope(lead_ids=[first.id, dismissed.id]), ai)
        assert selected["total"] == 1
        foreign, _ = LeadEvaluationService(session, "workspace:other").prepare(
            EvaluationScope(lead_ids=[first.id]), ai,
        )
        assert foreign["total"] == 0

        start = EvaluationStart(**scope.model_dump(), confirmation=estimate["confirmation"])
        assert service.start(start, ai) == 2
        with pytest.raises(ConflictError, match="changed"):
            service.start(start, ai)
        assert service.prepare(scope, ai)[0]["pending"] == 0
        assert set(service.status(keys)) == set(keys)
        assert service.status([f"business:{other.business_id}"]) == {}
        assert LeadEvaluationService(session, "workspace:other").status(keys) == {}

        queue = QueueRepository(session)
        previous = queue.claim_next()
        previous.payload = {**previous.payload, "review": {"verdict": "insufficient_evidence"}}
        queue.complete(previous.id)
        assert service.prepare(scope, ai)[0]["pending"] == 1


@pytest.mark.parametrize(
    ("website_status", "review_count", "expected_verdict", "website_state"),
    [
        ("missing", 10, "qualified", "missing"),
        ("missing", 5, "medium_fit", "missing"),
        ("missing", None, "insufficient_evidence", "missing"),
        ("not_listed", 24, "insufficient_evidence", "unverified"),
        (None, 24, "insufficient_evidence", "unverified"),
    ],
)
def test_evaluation_uses_confirmed_website_status_and_review_history(
    website_status, review_count, expected_verdict, website_state,
) -> None:
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        campaign = CampaignRepository(session, workspace_id=workspace).create(
            CampaignCreate(product_id=offer.id, name="Manual evaluations", max_leads=10)
        )
        lead = LeadRepository(session, workspace_id=workspace).create_from_seed(
            campaign.id, offer.id, LeadSeedInput(
                company_name="North Painting", geography="Toronto", source="google_places",
                raw={"id": "places/north-painting", "businessStatus": "OPERATIONAL"},
            ),
        )
        if website_status is not None:
            BusinessAttributeRepository(session).upsert(
                lead.business_id,
                BusinessAttributeValue(
                    key="website_status", value=website_status, source_provider="test",
                    source_url="https://example.test/listing", confidence=95, observed_at=utcnow(),
                ),
                commit=True,
            )
        if review_count is not None:
            _store_google_reviews(session, lead.business_id, review_count)

        ai = SimpleNamespace()  # A no-website assessment never needs a provider.
        service = LeadEvaluationService(session, workspace)
        estimate, _ = service.prepare(EvaluationScope(), ai)
        service.start(EvaluationStart(confirmation=estimate["confirmation"]), ai)
        queue = QueueRepository(session)
        job = queue.claim_next()
        job_id = job.id
        evaluate_lead(session, ai, job)
        queue.complete(job_id)

        key = f"business:{lead.business_id}"
        saved = service.status([key])[key]
        assert saved["status"] == "completed"
        review = saved["review"]
        assert review["verdict"] == expected_verdict
        assert review["model"] is None
        assert review["assessment"]["website_state"] == website_state
        assert review["assessment"]["review_count"] == review_count
        assert [item["id"] for item in review["findings"]] == (["website-status"] if website_status == "missing" else [])
        if website_status is not None:
            source = next(item for item in review["evidence"] if item["key"] == "website_status")
            assert source["source_url"] == "https://example.test/listing"
        workspace_leads = WorkspaceLeadService(session, workspace_id=workspace)
        delivered = workspace_leads.page(view="inbox").items
        visible = expected_verdict == "qualified"
        assert [item.id for item in delivered] == ([lead.id] if visible else [])
        assert workspace_leads.counts().shortlisted == 0
        pending, _ = service.prepare(EvaluationScope(), ai)
        assert pending["pending"] == (1 if expected_verdict == "insufficient_evidence" else 0)


@pytest.mark.parametrize(
    ("capture_available", "finding_value", "verdict"),
    [(True, "fail", "qualified"), (True, "pass", "not_qualified"), (False, None, "insufficient_evidence")],
)
def test_evaluation_requires_findings_to_support_a_website_opportunity(
    monkeypatch, capture_available, finding_value, verdict,
):
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        campaign = CampaignRepository(session, workspace_id=workspace).create(
            CampaignCreate(product_id=offer.id, name="Manual evaluation", max_leads=10)
        )
        website_url = "https://example.test"
        lead = LeadRepository(session, workspace_id=workspace).create_from_seed(
            campaign.id, offer.id, LeadSeedInput(
                company_name="Example", geography="Toronto", source="google_places",
                raw={"id": "places/example", "businessStatus": "OPERATIONAL"},
            ),
        )
        business = session.get(BusinessModel, lead.business_id)
        business.website_url = website_url
        BusinessAttributeRepository(session).upsert(
            business.id,
            BusinessAttributeValue(
                key="website_ownership", value="passed", source_provider="google_places",
                source_url=website_url, confidence=95, observed_at=utcnow(),
            ),
            commit=True,
        )
        _store_google_reviews(session, business.id, 24)
        calls = []
        estimate_images = []

        def estimate(*_args, image_count, **_kwargs):
            estimate_images.append(image_count)
            return {"model": "test", "label": "Test", "estimated_micros": 1000 + image_count * 500}

        def capture(url):
            assert url == website_url
            if not capture_available:
                raise RuntimeError("Capture unavailable")
            return WebsiteCaptureResult(
                requested_url=url, final_url=url, captured_at=utcnow().isoformat(), title="Example",
                viewports=[ViewportCapture("desktop", 1440, 1000, b"image", {"status_code": 200})],
            )

        def generate_object(*, task, response_model, context, images=(), **_kwargs):
            calls.append(task)
            assert task == "website_findings"
            assert capture_available and images == (b"image",)
            details = "Hero image is a stock photo." if finding_value == "fail" else "Five original project photos."
            return response_model(checks=[
                {"id": "T8", "value": finding_value, "evidence": details, "inspected": "desktop screenshot"},
            ])

        monkeypatch.setattr(
            "leads.evaluation.PlaywrightBrowserCapture",
            lambda **kwargs: SimpleNamespace(capture=capture),
        )
        ai = SimpleNamespace(
            estimate=estimate, settings=SimpleNamespace(website_capture_timeout_seconds=10),
            client=lambda *_args, **_kwargs: SimpleNamespace(generate_object=generate_object),
        )
        service = LeadEvaluationService(session, workspace)
        proposal, _ = service.prepare(EvaluationScope(), ai)
        assert estimate_images == [2]
        assert proposal["estimated_micros"] == 2000
        service.start(EvaluationStart(confirmation=proposal["confirmation"]), ai)
        queue = QueueRepository(session)
        job = queue.claim_next()
        job_id = job.id
        evaluate_lead(session, ai, job)
        queue.complete(job_id)
        assert calls == (["website_findings"] if capture_available else [])
        status = service.status([f"business:{lead.business_id}"])[f"business:{lead.business_id}"]
        assert status["review"]["verdict"] == verdict
        assert status["review"]["model"] == ("test" if capture_available else None)
        assert [item["id"] for item in status["review"]["findings"]] == (["T8"] if finding_value == "fail" else [])
        inbox = WorkspaceLeadService(session, workspace_id=workspace).page(view="inbox").items
        assert any(item.business_id == lead.business_id for item in inbox) == (verdict == "qualified")


def test_evaluation_judges_from_findings_and_rereviews_after_corrections(monkeypatch):
    with _session_factory()() as session:
        workspace = "workspace:first"
        offer = _offer(session, workspace_id=workspace)
        campaign = CampaignRepository(session, workspace_id=workspace).create(
            CampaignCreate(product_id=offer.id, name="Scorecard evaluation", max_leads=10)
        )
        website_url = "https://roofer.example.test"
        lead = LeadRepository(session, workspace_id=workspace).create_from_seed(
            campaign.id, offer.id, LeadSeedInput(company_name="Example Roofing"),
        )
        business = session.get(BusinessModel, lead.business_id)
        business.website_url = website_url
        session.commit()
        page = {
            "text_excerpt": "Example Roofing. Roof repair in Toronto. " + "Shingles and flat roofs. " * 60,
            "footer_text": "© 2023 Example Roofing",
            "h1_texts": ["Roof repair in Toronto"],
            "forms": [],
            "tel_links": ["tel:4165550100"],
            "tel_in_first_screen": True,
        }

        def capture(url):
            return WebsiteCaptureResult(
                requested_url=url, final_url=url, captured_at=utcnow().isoformat(), title="Example",
                viewports=[
                    ViewportCapture("desktop", 1440, 1000, b"desk", {"status_code": 200, "word_count": 400}, page),
                    ViewportCapture("mobile", 390, 844, b"mob", {"status_code": 200, "horizontal_overflow_px": 0}, page),
                ],
            )

        calls = []

        def generate_object(*, task, response_model, context, images=(), **_kwargs):
            calls.append((task, context))
            assert task == "website_findings"
            asked = {spec["id"] for spec in context["website_checks"]}
            assert "T8" in asked and "F1" not in asked  # code owns the footer year
            assert "Roof repair in Toronto" in context["page_text"]["homepage"]
            return response_model(checks=[
                {"id": "T8", "value": "pass", "evidence": "Six original project photos.", "inspected": "homepage text"},
                {"id": "F1", "value": "pass", "evidence": "The model may not set code findings."},
            ])

        monkeypatch.setattr("leads.evaluation.PlaywrightBrowserCapture", lambda **kwargs: SimpleNamespace(capture=capture))
        monkeypatch.setattr("leads.evaluation._http_redirects_to_https", lambda url: True)
        ai = SimpleNamespace(
            estimate=lambda *_args, **_kwargs: {"model": "test", "label": "Test", "estimated_micros": 1},
            settings=SimpleNamespace(website_capture_timeout_seconds=10),
            client=lambda *_args, **_kwargs: SimpleNamespace(generate_object=generate_object),
        )
        service = LeadEvaluationService(session, workspace)
        queue = QueueRepository(session)
        key = f"business:{lead.business_id}"

        # An evaluation from before the checklist is not reused.
        queue.enqueue(
            JobType.LEAD_EVALUATION,
            {"workspace_id": workspace, "target": key, "ai_model": "test",
             "review": {"verdict": "qualified", "reason": "Old evaluation.", "model": "test", "evidence": []}},
            idempotency_key="legacy-evaluation", parent_run_id=service._correlation(key), max_attempts=1,
        )
        legacy = queue.claim_next()
        queue.complete(legacy.id)
        proposal, _ = service.prepare(EvaluationScope(), ai)
        assert proposal["pending"] == 1

        service.start(EvaluationStart(confirmation=proposal["confirmation"]), ai)
        job = queue.claim_next()
        job_id = job.id
        evaluate_lead(session, ai, job)
        queue.complete(job_id)
        assert [task for task, _ in calls] == ["website_findings"]

        review = service.status([key])[key]["review"]
        rows = {row["id"]: row for row in review["website_checks"]["checks"]}
        assert review["verdict"] == "insufficient_evidence" and review["verdict_stale"] is False
        assert rows["T8"]["value"] == "pass" and rows["T8"]["inspected"] == "homepage text"
        assert rows["F1"]["source"] == "code" and "2023" in rows["F1"]["evidence"]
        assert rows["C2"]["value"] == "unknown"  # no form and no contact page to inspect
        with pytest.raises(ValidationError, match="evidence"):
            service.override_check(CheckOverride(key=key, check_id="T8", value="fail"), actor="user_1")
        corrected = service.override_check(
            CheckOverride(key=key, check_id="T8", value="fail", evidence="All six are iStock images."),
            actor="user_1",
        )["review"]
        t8 = next(row for row in corrected["website_checks"]["checks"] if row["id"] == "T8")
        assert t8["evidence"] == "Six original project photos."
        assert t8["override"] == {"value": "fail", "evidence": "All six are iStock images.", "by": "user_1",
                                  "at": t8["override"]["at"]}
        assert corrected["verdict_stale"] is True and corrected["verdict"] == "insufficient_evidence"
        evaluation = session.get(LeadEvaluationModel, (workspace, lead.business_id))
        assert evaluation.opportunity_sort_version == OPPORTUNITY_SORT_VERSION
        assert evaluation.opportunity_key[OPPORTUNITY_FINDING_ORDER.index("T8")] == "1"

        estimate = service.rejudge_estimate(RejudgeRequest(key=key), ai)
        assert estimate["estimated_micros"] == 0
        queued = service.rejudge(RejudgeStart(key=key, confirmation=estimate["confirmation"]), ai)
        assert queued["status"] == "queued" and queued["review"]["verdict_stale"] is True
        with pytest.raises(ConflictError):
            service.override_check(CheckOverride(key=key, check_id="T8", value=None), actor="user_1")
        job = queue.claim_next()
        job_id = job.id
        evaluate_lead(session, ai, job)
        queue.complete(job_id)

        assert [task for task, _ in calls] == ["website_findings"]  # no new capture or model call
        rereviewed = service.status([key])[key]
        assert rereviewed["status"] == "completed"
        assert rereviewed["review"]["verdict"] == "insufficient_evidence"
        assert rereviewed["review"]["verdict_stale"] is False
        t8 = next(row for row in rereviewed["review"]["website_checks"]["checks"] if row["id"] == "T8")
        assert t8["override"]["value"] == "fail"


def test_workspace_contacted_lead_leaves_shortlisted_view() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        campaign = CampaignRepository(session, workspace_id="workspace:first").create(
            CampaignCreate(product_id=offer.id, name="Contact workflow", max_leads=10)
        )
        repository = LeadRepository(session, workspace_id="workspace:first")
        lead = repository.create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(company_name="Contacted Painting", geography="Toronto"),
        )
        repository.update(lead.id, LeadUpdate(shortlisted=True))
        shortlisted_service = WorkspaceLeadService(
            session,
            workspace_id="workspace:first",
        )
        assert shortlisted_service.page(view="inbox").total == 0
        assert shortlisted_service.page(view="shortlisted").total == 1
        repository.mark_contacted(lead.id)
        service = WorkspaceLeadService(session, workspace_id="workspace:first")

        counts = service.counts()
        shortlisted = service.page(view="shortlisted")
        contacted = service.page(view="contacted")

        assert counts.shortlisted == 0
        assert counts.contacted == 1
        assert counts.leads == 0
        assert shortlisted.total == 0
        assert contacted.total == 1
        assert contacted.items[0].id == lead.id


def test_workspace_contact_log_does_not_leave_shortlisted_view() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        campaign = CampaignRepository(session, workspace_id="workspace:first").create(
            CampaignCreate(product_id=offer.id, name="Contact notes", max_leads=10)
        )
        repository = LeadRepository(session, workspace_id="workspace:first")
        lead = repository.create_from_seed(
            campaign.id,
            offer.id,
            LeadSeedInput(company_name="Logged Painting", geography="Toronto"),
        )
        repository.update(lead.id, LeadUpdate(shortlisted=True))

        OutcomeService(session, workspace_id="workspace:first").record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.NO_ANSWER,
                channel=OutcomeChannel.PHONE,
                note="No pickup. Try tomorrow.",
            ),
        )

        service = WorkspaceLeadService(session, workspace_id="workspace:first")
        assert service.page(view="shortlisted").total == 1
        assert service.page(view="contacted").total == 0


def test_territory_metrics_report_coverage_and_conversion() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        _seed_hvac_businesses(session, evaluated_for="workspace:first")
        territory = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                batch_size=2,
                confirmed=True,
            )
        )
        run_service = AudienceRunService(session, workspace_id="workspace:first")
        run = run_service.create(territory.id)
        run_service.process(run.id)
        results = list(
            session.scalars(
                select(AudienceResultModel)
                .where(AudienceResultModel.audience_id == run.id)
                .order_by(AudienceResultModel.rank_position)
            )
        )
        assert len(results) == 2
        run_service.update_result(
            results[0].id,
            AudienceResultUpdate(shortlisted=True),
        )
        lead = AudienceOutreachService(
            session,
            workspace_id="workspace:first",
        ).promote(results[0].id)
        outcomes = OutcomeService(session, workspace_id="workspace:first")
        outcomes.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.CONTACTED,
                channel=OutcomeChannel.EMAIL,
            ),
        )
        outcomes.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.REPLIED_POSITIVE,
                channel=OutcomeChannel.EMAIL,
            ),
        )
        outcomes.record(
            lead.id,
            LeadOutcomeCreate(
                outcome=LeadOutcome.MEETING_BOOKED,
                channel=OutcomeChannel.EMAIL,
            ),
        )

        metrics = TerritoryMetricsService(
            session,
            workspace_id="workspace:first",
        ).calculate(territory.id, weeks=1)
        assert metrics.totals.delivered == 2
        assert metrics.totals.shortlisted == 1
        assert metrics.totals.contacted == 1
        assert metrics.totals.meetings == 1
        assert metrics.totals.positive_reply_rate == 1.0
        assert metrics.totals.outcome_coverage == 0.5
        summary = TerritoryMetricsService(
            session,
            workspace_id="workspace:first",
        ).audience_performance(product_id=offer.id)
        assert len(summary) == 1
        assert summary[0].lead_count == 2
        assert summary[0].shortlisted_count == 1
        assert summary[0].contacted_count == 1
        assert summary[0].shortlist_rate == 0.5
        assert summary[0].contact_rate == 0.5
        service = TerritoryService(session, workspace_id="workspace:first")
        [saved_search] = service.list()
        assert saved_search == service.get_read(territory.id)
        assert saved_search.last_batch_count == 2
        assert saved_search.unreviewed_batch_count == 1
        assert saved_search.positive_outcome_rate == 1.0


def test_overlapping_radius_audiences_reuse_one_business_with_distinct_distances() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(
            session,
            slug="home_service_painting",
            label="Residential painters",
        )
        canonical = CanonicalRepository(session)
        located = canonical.upsert_from_discovery_result(
            company_name="Overlap Painter",
            geography="Scarborough, ON",
            source="google_places",
            raw={
                "id": "places/overlap-painter",
                "businessStatus": "OPERATIONAL",
                "customer_kind": "residential",
                "formattedAddress": "123 Kingston Rd, Scarborough, ON",
                "location": {"latitude": 43.75, "longitude": -79.28},
                "source_request_intent": {
                    "business_category": "Residential painters",
                    "location": "Toronto",
                    "search_query": "Residential painters in Toronto",
                },
            },
        )
        missing_coordinates = canonical.upsert_from_discovery_result(
            company_name="Unlocated Painter",
            geography="Toronto, ON",
            source="directory",
            raw={
                "external_id": "directory:unlocated-painter",
                "source_request_intent": {
                    "business_category": "Residential painters",
                    "location": "Toronto",
                    "search_query": "Residential painters in Toronto",
                },
            },
        )
        _validate_business_memberships(session)
        for link in (located, missing_coordinates):
            _store_test_evaluation(session, link.business_id, workspace_id="workspace:first")
        service = TerritoryService(session, workspace_id="workspace:first")
        toronto = service.create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Toronto", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=15,
            )
        )
        scarborough = service.create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Scarborough", "radius_km": 10},
                signals=[],
                exclude=[],
                limit=15,
            )
        )
        runs = AudienceRunService(session, workspace_id="workspace:first")
        toronto_run = runs.create(toronto.id)
        scarborough_run = runs.create(scarborough.id)

        runs.process(toronto_run.id)
        runs.process(scarborough_run.id)

        results = list(
            session.scalars(
                select(AudienceResultModel).order_by(AudienceResultModel.audience_id)
            )
        )
        assert len(results) == 2
        assert {result.business_id for result in results} == {located.business_id}
        assert missing_coordinates.business_id not in {
            result.business_id for result in results
        }
        distances = [
            result.match_snapshot["raw"]["profile_match"]["distance_km"]
            for result in results
        ]
        assert all(distance is not None for distance in distances)
        assert distances[0] != distances[1]
        assert session.scalar(select(func.count()).select_from(BusinessModel)) == 2


def test_profile_creation_persists_geocoded_center_for_an_arbitrary_city() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        _niche(session, slug="home_service_painting", label="Residential painters")
        geocoder = SimpleNamespace(
            resolve=lambda location: GeocodedMarket(
                latitude=30.2672,
                longitude=-97.7431,
                label="Austin, Texas, United States",
                provider="test",
            )
        )

        audience = TerritoryService(
            session,
            workspace_id="workspace:first",
            market_geocoder=geocoder,
        ).create_profile(
            _profile_create(session,
                product_id=offer.id,
                trades=["painters"],
                customer_kind="residential",
                market={"city": "Austin, TX", "radius_km": 25},
                signals=[],
                exclude=[],
                limit=15,
            )
        )

        assert audience.city == "Austin"
        assert audience.place_label == "Austin, Texas, United States"
        assert audience.latitude == 30.2672
        assert audience.longitude == -97.7431


def test_coordinate_backfill_is_dry_run_first_and_uses_provider_evidence() -> None:
    session_factory = _session_factory()
    with session_factory() as session:
        offer = _offer(session, workspace_id="workspace:first")
        niche = _niche(session, slug="home_service_hvac", label="HVAC contractors")
        audience = TerritoryService(session, workspace_id="workspace:first").create(
            TerritoryCreate(
                product_id=offer.id,
                niche_id=niche.id,
                niche_slug=niche.slug,
                niche_label=niche.label,
                market_key="Toronto",
                city="Toronto",
                confirmed=True,
            )
        )
        link = CanonicalRepository(session).upsert_from_discovery_result(
            company_name="Provider Located HVAC",
            geography="Toronto, ON",
            source="google_places",
            raw={
                "id": "places/provider-located-hvac",
                "location": {"latitude": 43.67, "longitude": -79.4},
            },
        )
        business = session.get(BusinessModel, link.business_id)
        business.latitude = None
        business.longitude = None
        session.commit()

        backfill = CoordinateBackfillService(
            session,
            geocoder=MarketGeocoder(openstreetmap_enabled=False),
        )
        dry_run = backfill.run(dry_run=True)

        assert dry_run.audiences_backfilled == 1
        assert dry_run.businesses_backfilled == 1
        assert audience.latitude is None
        assert business.latitude is None

        applied = backfill.run(dry_run=False)
        session.refresh(audience)
        session.refresh(business)

        assert applied.audiences_backfilled == 1
        assert applied.businesses_backfilled == 1
        assert (audience.latitude, audience.longitude) == (43.6532, -79.3832)
        assert (business.latitude, business.longitude) == (43.67, -79.4)


def _session_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    create_database(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _offer(session, *, workspace_id: str):
    return ProductRepository(session, workspace_id=workspace_id).create(
        ProductCreate(
            product_name="Contractor Coverage",
            offer_summary="Commercial insurance for independent contractors.",
            target_customer="Independent home-service contractors",
            target_geography="Greater Toronto Area",
            qualification_criteria=[
                QualificationCriterion(label="Operates a local service business", required=True)
            ],
            ideal_customer_signals=["service fleet"],
        )
    )


def _niche(session, *, slug: str, label: str) -> NicheModel:
    niche = NicheModel(
        id=new_id("niche"),
        slug=slug,
        label=label,
        category=label,
        default_query=label,
        active=True,
    )
    session.add(niche)
    session.commit()
    return niche


def _profile_create(
    session,
    *,
    product_id: str,
    trades: list[str],
    customer_kind: str,
    market: dict[str, Any],
    **values: Any,
) -> ProfileCreate:
    trade = trades[0]
    definitions = {
        "painters": ("home_service_painting", "Painting contractors"),
        "hvac": ("home_service_hvac", "HVAC contractors"),
        "roofers": ("home_service_roofing", "Roofing contractors"),
    }
    slug, label = definitions[trade]
    niche = session.scalar(select(NicheModel).where(NicheModel.slug == slug))
    if niche is None:
        niche = _niche(session, slug=slug, label=label)
    _validate_signal_facts(session)
    place_label = str(market["city"])
    coordinates = {
        "Toronto": (43.6532, -79.3832),
        "Scarborough": (43.7764, -79.2318),
        "Austin, TX": (30.2672, -97.7431),
    }.get(place_label, (43.6532, -79.3832))
    return ProfileCreate(
        product_id=product_id,
        niche_id=niche.id,
        customer_kind=customer_kind,
        market={
            "place_label": place_label,
            "place_provider": "market_cache",
            "latitude": coordinates[0],
            "longitude": coordinates[1],
            "radius_km": market["radius_km"],
        },
        **values,
    )


def _seed_hvac_businesses(session, *, evaluated_for: str | None = None) -> None:
    canonical = CanonicalRepository(session)
    for index in (1, 2):
        link = canonical.upsert_from_discovery_result(
            company_name=f"HVAC {index}",
            contact_email=f"owner{index}@hvac-{index}.example",
            geography="Toronto",
            description="Independent HVAC contractor",
            source="google_places",
            raw={
                "id": f"places/hvac-{index}",
                "businessStatus": "OPERATIONAL",
                "customer_kind": "residential",
                "location": {
                    "latitude": 43.6532 + index / 1000,
                    "longitude": -79.3832 + index / 1000,
                },
                "nationalPhoneNumber": f"416-555-010{index}",
                "website_presence": {"status": "no_website_found"},
                "source_request_intent": {
                    "business_category": "HVAC contractors",
                    "location": "Toronto",
                    "search_query": "HVAC contractors in Toronto",
                },
            },
        )

        if evaluated_for:
            _store_test_evaluation(session, link.business_id, workspace_id=evaluated_for)

    _validate_business_memberships(session)


def _store_google_reviews(session, business_id: str, count: int) -> None:
    BusinessAttributeRepository(session).upsert(
        business_id,
        BusinessAttributeValue(
            key="google_review_count", value=count, confidence=95, observed_at=utcnow(),
            source_provider="google_places", source_url="https://maps.google.com/",
            evidence_hash="a" * 64,
        ),
        commit=True,
    )


def _store_test_evaluation(
    session, business_id: str, *, workspace_id: str, verdict="qualified", version=POLICY_VERSION,
):
    business = session.get(BusinessModel, business_id)
    if verdict == "qualified" and version == POLICY_VERSION:
        reviews = BusinessAttributeRepository(session).map_for_businesses(
            [business_id]
        ).get(business_id, {}).get("google_review_count")
        if reviews is None:
            _store_google_reviews(session, business_id, 24)
    now = utcnow()
    session.add(LeadEvaluationModel(
        workspace_id=workspace_id,
        business_id=business_id,
        job_id="test-evaluation",
        website_url=business.website_url or None,
        verdict=verdict,
        rubric_version=version,
        expires_at=now + timedelta(days=30),
        review={"verdict": verdict, "reason": "A completed test evaluation."},
    ))
    session.commit()


def _latest_evidence_id(session, business_id: str) -> str:
    evidence_id = session.scalar(
        select(BusinessAttributeModel.id)
        .where(
            BusinessAttributeModel.business_id == business_id,
        )
        .order_by(BusinessAttributeModel.observed_at.desc())
        .limit(1)
    )
    assert evidence_id is not None
    return evidence_id


def _validate_business_memberships(session) -> None:
    # Membership is itself the canonical trade/market relationship.
    session.flush()


def _validate_signal_facts(session) -> None:
    # Canonical attributes carry their own evidence and confidence.
    session.flush()
