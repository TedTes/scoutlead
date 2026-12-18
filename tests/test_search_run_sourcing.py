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


def _run_search(monkeypatch, session, product, adapter, providers, *, limit):
    read_spec(session, product, providers)
    spec = SearchSpec(country_code="CA", places=[resolve_place("Toronto", "CA")], limit=limit, audiences=[
        SpecAudience(id="dentists", label="Dentists", keywords="dentists")])
    save_spec(session, product, SearchSpecSave(base_version=0, spec=spec), providers)
    start_spec_search(session, product, SearchSpecRun(base_version=1, request_id=f"run-{product.id}"), providers)
    run = session.scalar(select(CampaignModel).where(CampaignModel.product_id == product.id))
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
