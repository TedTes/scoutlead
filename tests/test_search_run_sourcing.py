"""How a search run sources leads: index first, then sources, with a type check on map listings."""

from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_index.refresh import BusinessIndexRefreshService
from campaigns.service import CampaignService
from db.models import CampaignModel, LeadModel, SourceItemModel
from db.session import create_database
from job_queue import worker
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from products.schemas import BasicProductCreate
from products.service import ProductService
from search_specs.check import resolve_place
from search_specs.schemas import SearchSpec, SearchSpecRun, SearchSpecSave, SpecAudience
from search_specs.service import read_spec, save_spec, start_spec_search
from search_specs.type_fit import check_type_fit
from source_providers.registry import SourceProviderRegistry
from tests.test_smoke_campaign import FakeWorkflowLLM
from tests.test_source_requests import FakeEmbeddingClient
from tools.base import ToolResult, ToolSlot
from tools.browser import DirectHttpBrowserTool
from tools.search import SearchTool


# --- type check -------------------------------------------------------------------------------------


def google(name, *types):
    return {"name": name, "provider_id": "google_places", "raw": {"types": list(types)}}


def test_listing_of_the_searched_kind_fits():
    assert check_type_fit("dentists", **google("Bloor Smiles", "dentist", "health")).status == "fits"
    assert check_type_fit("law firms", **google("Smith LLP", "lawyer")).status == "fits"
    assert check_type_fit("event venues", **google("The Loft", "event_venue")).status == "fits"
    assert check_type_fit("auto repair shops", **google("Bob's Garage", "car_repair")).status == "fits"
    # The name can confirm what the types don't say.
    assert check_type_fit("yoga studios", **google("Moksha Yoga Annex", "gym")).status == "fits"


def test_listing_of_another_kind_conflicts():
    fit = check_type_fit("dentists", **google("Rexall", "pharmacy", "store", "health"))
    assert fit.status == "conflict" and fit.types == ("pharmacy",)
    assert "pharmacy" in fit.reason
    osm = {"name": "Ink Masters", "provider_id": "openstreetmap", "raw": {"tags": {"shop": "tattoo"}}}
    assert check_type_fit("electricians", **osm).status == "conflict"


def test_a_supplier_to_the_trade_is_not_the_trade():
    osm = {"name": "torbram electric supply", "provider_id": "openstreetmap", "raw": {"tags": {"office": "company"}}}
    assert check_type_fit("electrician", **osm).status == "conflict"
    assert check_type_fit("electrical supply stores", **osm).status == "fits"
    assert check_type_fit("plumbers", **google("Supreme Plumbing", "plumber")).status == "fits"


def test_vague_types_and_generic_searches_never_reject():
    # Google lists many real firms only as "consultant" or "supplier".
    assert check_type_fit("law firms", **google("Addelman Baum Gilbert", "consultant")).status == "unknown"
    assert check_type_fit("general contractors", **google("Nik Ltd", "roofing_contractor")).status == "unknown"
    assert check_type_fit("dentists", **google("Somewhere", "point_of_interest")).status == "unknown"
    assert check_type_fit("dentists", name="Somewhere", provider_id="configured_search", raw={}).status == "unknown"


# --- a run ------------------------------------------------------------------------------------------


class MapListings:
    """A Google Places stand-in that returns a dentist and a pharmacy for any query."""

    def __init__(self):
        self.calls = []

    def run(self, source, context):
        self.calls.append(source)
        listings = [("Bloor Smiles Dental", ["dentist", "health"], "4165550101"),
                    ("Rexall Bloor", ["pharmacy", "store"], "4165550102")]
        return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[{
            "title": name, "url": None, "snippet": None, "geography": "Toronto, ON", "contact_email": None,
            "source": source.provider_id,
            "raw": {"id": f"place-{phone}", "types": types, "businessStatus": "OPERATIONAL",
                    "nationalPhoneNumber": phone, "googleMapsUri": f"https://maps.example/{phone}"},
        } for name, types, phone in listings])


def _run_search(monkeypatch, session, product, adapter, providers, *, limit, signals=(), fact_collector=None,
                spec_extra=None, public_lists=None, request_id=None, fit_checker=None):
    view = read_spec(session, product, providers)
    extra = dict(spec_extra or {})
    audiences = extra.pop("audiences", [SpecAudience(id="dentists", label="Dentists", keywords="dentists")])
    spec = SearchSpec(country_code="CA", places=[resolve_place("Toronto", "CA")], limit=limit,
                      audiences=audiences, signals=list(signals), **extra)
    saved = save_spec(session, product, SearchSpecSave(base_version=view.version, spec=spec), providers)
    request_id = request_id or f"run-{product.id}"
    start_spec_search(session, product, SearchSpecRun(base_version=saved.version, request_id=request_id), providers)
    run = session.scalar(select(CampaignModel).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["spec_request_id"].as_string() == request_id,
    ))
    queue = QueueRepository(session)
    job = queue.claim_next()
    while job.type != JobType.PRODUCT_SEARCH_RUN.value:  # Suggestions aren't part of this test.
        queue.complete(job.id)
        job = queue.claim_next()
    refresh = BusinessIndexRefreshService(
        session=session, registry=adapter, embedding=FakeEmbeddingClient(), auditor=None,
        campaigns=CampaignService(session=session, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
                                  search_tool=SearchTool(), embedding=FakeEmbeddingClient()),
    )
    refresh.fact_collector = fact_collector
    refresh.public_lists = public_lists
    refresh.fit_checker = fit_checker
    monkeypatch.setattr(worker, "business_index_refresh_service", lambda **_: refresh)
    worker._execute_job(session, SimpleNamespace(), job)
    queue.complete(job.id)
    session.refresh(run)
    return run


def test_a_run_rejects_other_kinds_of_listing_and_the_next_run_reuses_what_was_found(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    monkeypatch.setattr(worker, "source_provider_registry", lambda _: providers)
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:sourcing")
        first = products.create(BasicProductCreate(product_name="Clinic booking app"))
        adapter = MapListings()
        run = _run_search(monkeypatch, session, first, adapter, providers, limit=10)

        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Bloor Smiles Dental"]
        pharmacy = session.scalar(select(SourceItemModel).where(SourceItemModel.title == "Rexall Bloor"))
        assert pharmacy.state == "rejected" and pharmacy.decision_stage == "relevance"
        assert "pharmacy" in pharmacy.decision_reason
        assert len(adapter.calls) == 1

        # Another product searching the same thing gets the dentist from the index, with no source call.
        second = products.create(BasicProductCreate(product_name="Dental supply subscription"))
        adapter.calls.clear()
        run = _run_search(monkeypatch, session, second, adapter, providers, limit=1)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Bloor Smiles Dental"]
        assert adapter.calls == []
        progress = run.source_inputs["buyer_progress"]
        assert progress["reused"] == 1 and progress["matched"] == 1


def test_paused_discovery_skips_cached_google_businesses_and_runs_openstreetmap(monkeypatch):
    class Listings(MapListings):
        def run(self, source, context):
            assert source.provider_id == "openstreetmap"
            self.calls.append(source)
            return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[{
                "title": "New Dental Studio", "source": source.provider_id, "geography": "Toronto, ON",
                "raw": {"id": "osm-100", "tags": {"amenity": "dentist", "phone": "4165550150"}},
            }])

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    google = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    paused = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=False, openstreetmap_enabled=True,
        google_places_config={"paused": True},
    )
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:paused")
        monkeypatch.setattr(worker, "source_provider_registry", lambda _: google)
        _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Seed")),
                    MapListings(), google, limit=1)
        google_rows = list(session.scalars(select(SourceItemModel.id).where(SourceItemModel.provider_id == "google_places")))

        session.info["google_places_paused"] = True
        monkeypatch.setattr(worker, "source_provider_registry", lambda _: paused)
        adapter = Listings()
        search = _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Dental supply")),
                             adapter, paused, limit=2)
        assert len(adapter.calls) == 1
        assert list(session.scalars(select(LeadModel.company_name).where(LeadModel.campaign_id == search.id))) == [
            "New Dental Studio",
        ]
        assert list(session.scalars(select(SourceItemModel.id).where(SourceItemModel.provider_id == "google_places"))) == google_rows


# --- website facts as filters ------------------------------------------------------------------------


class ClinicWebsites(MapListings):
    """Two dentists with websites: only the first takes bookings online."""

    def run(self, source, context):
        self.calls.append(source)
        listings = [("Bloor Smiles Dental", "https://bloorsmiles.example", "4165550101"),
                    ("Annex Family Dentistry", "https://annexdental.example", "4165550103")]
        return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[{
            "title": name, "url": url, "snippet": None, "geography": "Toronto, ON", "contact_email": None,
            "source": source.provider_id,
            "raw": {"id": f"place-{phone}", "types": ["dentist"], "businessStatus": "OPERATIONAL",
                    "nationalPhoneNumber": phone, "websiteUri": url, "googleMapsUri": f"https://maps.example/{phone}"},
        } for name, url, phone in listings])


class BookingChecker:
    """Stands in for the website crawl: records which sites were read and what they showed."""

    def __init__(self, session, takes_bookings, unreachable=()):
        self.session, self.takes_bookings, self.collected = session, takes_bookings, []
        self.unreachable = set(unreachable)  # Sites that time out: nothing is learned about them.

    def collect(self, definition_id, *, expected_version, business_ids):
        from datetime import timedelta

        from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue
        from db.models import BusinessModel
        from shared.utils import utcnow

        for business in self.session.scalars(select(BusinessModel).where(BusinessModel.id.in_(business_ids))):
            self.collected.append(business.display_name)
            if business.display_name in self.unreachable:
                continue
            BusinessAttributeRepository(self.session).upsert(business.id, BusinessAttributeValue(
                key="online_booking_present", value=business.display_name in self.takes_bookings,
                observed_at=utcnow(), expires_at=utcnow() + timedelta(days=30), evidence_hash=f"crawl:{business.id}",
            ))
        self.session.commit()
        return {"requested": len(business_ids), "claimed": len(business_ids)}


def _booking_definition(session):
    from db.models import SignalDefinitionModel

    session.add(SignalDefinitionModel(
        id="attribute_online_booking_present", key="online_booking_present", label="Online booking present",
        value_type="boolean", category="website", status="active", collector_key="website_dom",
        extractor_key="online_booking_present", freshness_days=30, version=1, config={},
    ))
    session.commit()


def test_website_facts_are_offered_as_filters():
    from business_index.contracts import fact_catalog_for_prompt, website_fact_keys

    catalog = fact_catalog_for_prompt()
    assert catalog["online_booking_present"]["collected_from"] == "website"
    assert catalog["domain_age_days"]["type"] == "number"
    criteria = {"buyer_criteria": [
        {"required": True, "predicate": {"key": "online_booking_present"}},
        {"required": False, "predicate": {"key": "public_email_present"}},  # nice to have: read too
        {"required": True, "predicate": {"key": "google_rating"}},  # not read from the website
    ]}
    assert website_fact_keys(criteria) == ["online_booking_present", "public_email_present"]


def test_a_run_checks_websites_for_a_required_fact_and_keeps_only_matches(monkeypatch):
    from search_specs.schemas import SpecSignal

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    monkeypatch.setattr(worker, "source_provider_registry", lambda _: providers)
    with Session(engine, expire_on_commit=False) as session:
        _booking_definition(session)
        checker = BookingChecker(session, takes_bookings={"Bloor Smiles Dental"})
        product = ProductService(session, workspace_id="workspace:facts").create(
            BasicProductCreate(product_name="Booking reminders"))
        signal = SpecSignal(id="books-online", label="Takes bookings online", mode="required",
                            attribute_key="online_booking_present", operator="equals", value=True)
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=10,
                          signals=[signal], fact_collector=checker)

        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Bloor Smiles Dental"]
        assert sorted(checker.collected) == ["Annex Family Dentistry", "Bloor Smiles Dental"]


class ManyClinics(MapListings):
    """Six dentists with websites, found in this order: the first five take bookings online."""

    NAMES = ["Bloor Smiles Dental", "Queen West Dental", "Yonge Dental Care", "Danforth Dentistry",
             "College Street Smiles", "Annex Family Dentistry"]

    def run(self, source, context):
        self.calls.append(source)
        return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[{
            "title": name, "url": f"https://clinic{index}.example", "snippet": None, "geography": "Toronto, ON",
            "contact_email": None, "source": source.provider_id,
            "raw": {"id": f"place-{index}", "types": ["dentist"], "businessStatus": "OPERATIONAL",
                    "nationalPhoneNumber": f"41655501{index:02d}", "websiteUri": f"https://clinic{index}.example",
                    "googleMapsUri": f"https://maps.example/{index}"},
        } for index, name in enumerate(self.NAMES)])


def test_a_nice_to_have_filter_is_checked_and_businesses_that_fail_it_wait_for_room(monkeypatch):
    from search_specs.schemas import SpecSignal

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    no_booking = SpecSignal(id="no-booking", label="No online booking", mode="preferred",
                            attribute_key="online_booking_present", operator="equals", value=False)
    with Session(engine, expire_on_commit=False) as session:
        _booking_definition(session)
        products = ProductService(session, workspace_id="workspace:preferred")
        checker = BookingChecker(session, takes_bookings=set(ManyClinics.NAMES[:5]))
        # The five found first already take bookings online: the one lead goes to the sixth. A search that
        # filters reads a full page of results, so it has them to choose from.
        product = products.create(BasicProductCreate(product_name="Clinic booking"))
        run = _run_search(monkeypatch, session, product, ManyClinics(), providers, limit=1,
                          signals=[no_booking], fact_collector=checker)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Annex Family Dentistry"]
        assert sorted(checker.collected) == sorted(ManyClinics.NAMES)
        assert run.source_inputs["discovery_tasks"][0]["max_results"] == 20

        # Nice to have, not must have: with room for all, the clinics that fail it still come.
        other = products.create(BasicProductCreate(product_name="Clinic scheduling"))
        run = _run_search(monkeypatch, session, other, ManyClinics(), providers, limit=10,
                          signals=[no_booking], fact_collector=checker)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert len(leads) == 6


def test_a_business_whose_site_couldnt_be_checked_waits_behind_one_shown_to_match(monkeypatch):
    from search_specs.schemas import SpecSignal

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    no_booking = SpecSignal(id="no-booking", label="No online booking", mode="preferred",
                            attribute_key="online_booking_present", operator="equals", value=False)
    with Session(engine, expire_on_commit=False) as session:
        _booking_definition(session)
        # The first clinic's site times out; the next four take bookings; the sixth is shown not to.
        checker = BookingChecker(session, takes_bookings=set(ManyClinics.NAMES[1:5]),
                                 unreachable={ManyClinics.NAMES[0]})
        product = ProductService(session, workspace_id="workspace:unchecked").create(
            BasicProductCreate(product_name="Clinic booking"))
        run = _run_search(monkeypatch, session, product, ManyClinics(), providers, limit=1,
                          signals=[no_booking], fact_collector=checker)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert [lead.company_name for lead in leads] == ["Annex Family Dentistry"]


def test_a_source_outage_doesnt_keep_out_a_lead_already_in_the_index(monkeypatch):
    from search_specs.schemas import SpecSignal

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    no_booking = SpecSignal(id="no-booking", label="No online booking", mode="preferred",
                            attribute_key="online_booking_present", operator="equals", value=False)
    with Session(engine, expire_on_commit=False) as session:
        _booking_definition(session)
        products = ProductService(session, workspace_id="workspace:outage")
        # Every site times out, so the filter stays unchecked and the clinics are held back.
        checker = BookingChecker(session, takes_bookings=set(), unreachable=set(ManyClinics.NAMES))
        _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Clinic booking")),
                    ManyClinics(), providers, limit=10, signals=[no_booking], fact_collector=checker)
        # The next search's source is down. It can finish with fewer leads than requested.
        run = _run_search(monkeypatch, session, products.create(BasicProductCreate(product_name="Clinic scheduling")),
                          FailingListings(), providers, limit=10, signals=[no_booking], fact_collector=checker)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert len(leads) == len(ManyClinics.NAMES)
        assert run.status == "completed"
        assert run.source_inputs["buyer_progress"]["matched"] == len(leads)
        assert run.source_inputs["source_failures"] == 1


# --- admin views of sources and searches --------------------------------------------------------------


def test_failures_are_named_by_what_to_do():
    from admin.sources import classify_failure

    assert classify_failure("Google Places daily request limit reached.")["status"] == "cap"
    assert classify_failure("Client error '432 ' for url 'https://api.tavily.com/search'")["status"] == "out_of_credits"
    assert classify_failure("Client error '429 Too Many Requests' for url 'https://overpass-api.de'")["status"] == "rate_limited"
    assert classify_failure("Server error '502 Bad Gateway' for url 'https://overpass-api.de'")["status"] == "provider_down"
    assert classify_failure("Client error '401 Unauthorized'")["status"] == "bad_key"
    assert classify_failure("something odd")["status"] == "failing"


class FailingListings:
    def run(self, source, context):
        raise RuntimeError("Client error '432 ' for url 'https://api.tavily.com/search'")


def test_admin_sees_each_source_and_each_search(monkeypatch):
    from admin.sources import list_searches, source_health

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    monkeypatch.setattr(worker, "source_provider_registry", lambda _: providers)
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:admin-sources")
        working = products.create(BasicProductCreate(product_name="Clinic booking app"))
        _run_search(monkeypatch, session, working, MapListings(), providers, limit=10)
        failing = products.create(BasicProductCreate(product_name="Payroll for clinics"))
        try:
            _run_search(monkeypatch, session, failing, FailingListings(), providers, limit=10)
        except RuntimeError:
            pass  # Every source failed: the worker marks the run failed.
        session.rollback()

        searches = list_searches(session)
        assert [search["product"] for search in searches] == ["Payroll for clinics", "Clinic booking app"]
        failed, found = searches
        assert found["matched"] == 1 and found["sources"] == [
            {"id": "google_places", "ok": 1, "failed": 0, "problem": None}]
        assert failed["sources"][0]["failed"] == 1 and failed["sources"][0]["problem"] == "Out of credits"
        assert failed["problem"].startswith("Every source failed")

        health = {row["id"]: row for row in source_health(
            session, providers, google_budget=None, search_provider="tavily")["sources"]}
        google = health["google_places"]
        assert google["label"] == "Google Places" and google["status_label"] == "Out of credits"
        assert google["status"] == "out_of_credits" and google["last_week"]["searches"] == {"ok": 1, "failed": 1}
        assert google["billing"]["url"].startswith("https://console.cloud.google.com")
        assert health["openstreetmap"]["status"] == "not_set_up"


# --- evidence labels, public lists ---------------------------------------------------------------------


def _facts_registry(monkeypatch):
    providers = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    monkeypatch.setattr(worker, "source_provider_registry", lambda _: providers)
    return providers


def test_a_lead_shows_what_it_matched_on_and_the_label_is_kept_when_contacted(monkeypatch):
    from leads.schemas import LeadRead
    from outcomes.schemas import LeadOutcome, LeadOutcomeCreate, OutcomeChannel, OutcomeSource
    from outcomes.service import OutcomeService
    from search_specs.schemas import SpecSignal

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    with Session(engine, expire_on_commit=False) as session:
        _booking_definition(session)
        checker = BookingChecker(session, takes_bookings={"Bloor Smiles Dental"})
        product = ProductService(session, workspace_id="workspace:labels").create(
            BasicProductCreate(product_name="Online booking for clinics"))
        no_booking = SpecSignal(id="no-booking", label="No online booking", mode="required",
                                attribute_key="online_booking_present", operator="equals", value=False)
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=10,
                          signals=[no_booking], fact_collector=checker)

        lead = session.scalar(select(LeadModel).where(LeadModel.campaign_id == run.id))
        assert lead.company_name == "Annex Family Dentistry"
        evidence = LeadRead.model_validate(lead).evidence
        assert evidence.label == "need" and evidence.why == "No online booking"

        outcome = OutcomeService(session, workspace_id="workspace:labels").record(lead.id, LeadOutcomeCreate(
            outcome=LeadOutcome.MESSAGE_SENT, channel=OutcomeChannel.EMAIL, source=OutcomeSource.MANUAL))
        assert outcome.details["evidence_label"] == "need"


def test_a_lead_found_by_type_alone_is_labelled_business_type_only(monkeypatch):
    from leads.schemas import LeadRead

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:category").create(
            BasicProductCreate(product_name="Dental supplies"))
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=10)
        leads = session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id)).all()
        assert leads and {LeadRead.model_validate(lead).evidence.label for lead in leads} == {"category"}


class FakeListReader:
    """Stands in for fetching and reading a public list: returns rows that passed the quote check."""

    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    def read(self, sources, context):
        from business_index.public_lists import SourceReport

        self.calls += 1
        reports = [SourceReport(source_id=source["id"], name=source["name"], url=source["url"], status="read",
                                rows=len(self.rows), pages=[source["url"]]) for source in sources]
        return list(self.rows), reports


def test_a_public_list_adds_evidence_only_for_firm_matches_and_is_reused(monkeypatch):
    from datetime import date, timedelta

    from business_index.public_lists import ListRow
    from db.models import BusinessAttributeModel, RunPipelineEventModel
    from leads.schemas import LeadRead
    from search_specs.schemas import SpecPublicSource

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    source = SpecPublicSource(id="awards", name="City contract awards", url="https://awards.example/list",
                              enabled=True)
    recent = (date.today() - timedelta(days=20)).isoformat()
    rows = [
        ListRow(name="Bloor Smiles Dentistry Inc.", quote="Awarded dental services contract",
                source_id="awards", source_name="City contract awards", source_url="https://awards.example/list",
                website="https://www.bloorsmiles.example/", event_date=recent),
        # Same name as a candidate but no address, website or phone: too weak to become a fact.
        ListRow(name="Annex Family Dentistry", quote="Annex Family Dentistry, bidder",
                source_id="awards", source_name="City contract awards", source_url="https://awards.example/list"),
    ]
    reader = FakeListReader(rows)
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:lists").create(
            BasicProductCreate(product_name="Bid writing help"))
        run = _run_search(monkeypatch, session, product, ClinicWebsites(), providers, limit=10,
                          spec_extra={"sources": [source], "evidence_main": "trigger"}, public_lists=reader)

        labels = {lead.company_name: LeadRead.model_validate(lead).evidence
                  for lead in session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id))}
        assert labels["Bloor Smiles Dental"].label == "trigger"
        assert labels["Bloor Smiles Dental"].why == "Listed in City contract awards"
        assert labels["Bloor Smiles Dental"].source_url == "https://awards.example/list"
        assert labels["Annex Family Dentistry"].label == "category"
        facts = session.scalars(select(BusinessAttributeModel).where(
            BusinessAttributeModel.attribute_key == "public_list.awards")).all()
        assert len(facts) == 1 and facts[0].raw_payload["quote"] == "Awarded dental services contract"
        uncertain = session.scalars(select(RunPipelineEventModel).where(
            RunPipelineEventModel.event_type == "list_match", RunPipelineEventModel.status == "uncertain")).all()
        assert len(uncertain) == 1

        from run_diagnostics.service import public_list_summary
        [summary] = public_list_summary(session, run_id=run.id)
        assert (summary.name, summary.status, summary.rows, summary.matched) == ("City contract awards", "read", 2, 1)
        assert [(check.business_name, check.listed_name) for check in summary.to_check] == [
            ("Annex Family Dentistry", "Annex Family Dentistry")]

        # Another product's run within a few days reuses the rows without reading the list again.
        other = ProductService(session, workspace_id="workspace:lists").create(
            BasicProductCreate(product_name="Tender alerts"))
        _run_search(monkeypatch, session, other, ClinicWebsites(), providers, limit=10,
                    spec_extra={"sources": [source]}, public_lists=reader)
        assert reader.calls == 1


class ListedBusinessLookups(MapListings):
    """Answers a name search with that business; the dentist search finds no one on the list."""

    def __init__(self, known):
        super().__init__()
        self.known = known

    def run(self, source, context):
        self.calls.append(source)
        query = (source.input.get("search_queries") or [source.input.get("query", "")])[0]
        name = next((name for name in self.known if query.startswith(name)), None)
        if name is None:
            return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[])
        phone, url = self.known[name]
        return ToolResult(provider=source.provider_id, slot=ToolSlot.DISCOVERY, confidence=90, data=[{
            "title": name, "url": url, "snippet": None, "geography": "Toronto, ON", "contact_email": None,
            "source": source.provider_id,
            "raw": {"id": f"place-{phone}", "types": ["general_contractor"], "businessStatus": "OPERATIONAL",
                    "nationalPhoneNumber": phone, "websiteUri": url, "googleMapsUri": f"https://maps.example/{phone}"},
        }])


def test_a_public_list_finds_leads_of_its_own_and_caps_its_name_searches(monkeypatch):
    from business_index.public_lists import ListRow
    from leads.schemas import LeadRead
    from search_specs.schemas import SpecPublicSource

    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    providers = _facts_registry(monkeypatch)
    source = SpecPublicSource(id="awards", name="City contract awards", url="https://awards.example/list",
                              enabled=True)
    rows = [ListRow(name=f"Listed Firm {index}", quote=f"Awarded contract {index}", source_id="awards",
                    source_name="City contract awards", source_url="https://awards.example/list")
            for index in range(10)]
    rows[0] = ListRow(name="Queen West Cleaning", quote="Awarded office cleaning, City Hall annex",
                      source_id="awards", source_name="City contract awards",
                      source_url="https://awards.example/list")
    adapter = ListedBusinessLookups({"Queen West Cleaning": ("4165550190", "https://queenwestclean.example")})
    adapter.provider_registry = providers  # As the real adapter registry carries it.
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:list-leads").create(
            BasicProductCreate(product_name="Bid writing help"))
        # No business types at all: the list alone defines who to find.
        run = _run_search(monkeypatch, session, product, adapter, providers, limit=2,
                          spec_extra={"sources": [source], "audiences": []}, public_lists=FakeListReader(rows))

        leads = {lead.company_name: LeadRead.model_validate(lead).evidence
                 for lead in session.scalars(select(LeadModel).where(LeadModel.campaign_id == run.id))}
        assert list(leads) == ["Queen West Cleaning"]
        assert leads["Queen West Cleaning"].why == "Listed in City contract awards"
        assert leads["Queen West Cleaning"].label != "category"
        # Two name searches per lead asked for, however long the list.
        assert len(adapter.calls) == 4
        assert run.name == "City contract awards · Toronto"
