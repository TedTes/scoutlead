from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_index.refresh import BusinessIndexRefreshService
from business_index.toronto_licences import Licence, apply_import, import_plan
from campaigns.schemas import CampaignRead
from campaigns.service import CampaignService
from db.models import CampaignModel, LeadModel
from db.session import create_database
from products.schemas import BasicProductCreate
from products.service import ProductService
from search_specs.check import check_spec, resolve_place
from search_specs.schemas import SearchSpec, SearchSpecRun, SearchSpecSave, SpecAudience
from search_specs.service import save_spec, start_spec_search
from source_providers.registry import SourceProviderRegistry
from tests.test_smoke_campaign import FakeWorkflowLLM
from tests.test_source_requests import FakeEmbeddingClient
from tools.browser import DirectHttpBrowserTool
from tools.search import SearchTool


def test_toronto_registry_import_cap_and_find_leads_across_products():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=False, openstreetmap_enabled=False,
        toronto_business_licences_enabled=True,
    )
    spec = SearchSpec(
        country_code="CA", places=[resolve_place("Toronto", "CA")],
        audiences=[SpecAudience(id="salons", label="Hair salons", keywords="hair salon", channel="local")],
    )
    assert check_spec(spec, registry).runnable
    assert not check_spec(spec.model_copy(update={"places":[resolve_place("Ottawa", "CA")]}), registry).runnable
    licences = {
        "salon": [Licence("B56-1","Independent Studio","12 Queen St","M5H 2M9","Personal services",
                          ("hair salon",),"+14165550131","2025-01-01","2026-12-27")],
        "garage": [Licence("B68-2","Salon Auto Repair","20 King St","M5H 2M9","Public garage",
                           ("auto repair",),None,"2025-01-01","2026-12-27")],
    }

    def unexpected_fetch(*args, **kwargs):
        raise AssertionError("A registry index search must read locally.")

    with Session(engine, expire_on_commit=False, info={"google_places_paused": True}) as session:
        plan, preview = import_plan(session, licences, 2)
        assert preview["new_businesses"] == 2
        apply_import(session, plan)
        session.commit()
        remaining, next_preview = import_plan(session, licences, 2)
        assert next_preview["already_imported"] == 2 and not remaining
        service = CampaignService(
            session=session, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
            search_tool=SearchTool(), embedding=FakeEmbeddingClient(),
        )
        refresh = BusinessIndexRefreshService(
            session=session, registry=SimpleNamespace(run=unexpected_fetch, provider_registry=registry),
            campaigns=service, auditor=None, embedding=FakeEmbeddingClient(),
        )
        for title in ("Call answering", "Booking management"):
            product = ProductService(session, workspace_id="test").create(BasicProductCreate(product_name=title))
            data = save_spec(session, product, SearchSpecSave(base_version=0, spec=spec), registry)
            start_spec_search(session, product, SearchSpecRun(base_version=data.version, request_id="registry-1000"), registry)
            run = session.scalar(select(CampaignModel).where(CampaignModel.product_id==product.id))
            campaign = CampaignRead.model_validate(run)
            refresh.refresh(campaign.source_inputs["business_index_segment_id"], prepared_run=campaign)
            lead = session.scalar(select(LeadModel).where(LeadModel.campaign_id == run.id))
            assert lead.company_name == "Independent Studio"
            assert lead.website_url is None
