import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from business_index.refresh import BusinessIndexRefreshService
from campaigns.service import CampaignService
from db.models import BusinessIndexSegmentModel, CampaignModel, LeadModel, QueueJobModel, SourceItemModel
from db.session import create_database
from job_queue import worker
from job_queue.repository import QueueRepository
from job_queue.schemas import JobType
from leads.repository import LeadRepository
from leads.schemas import LeadRead
from leads.workspace import WorkspaceLeadService
from products import search_planning
from products.prepared_search import RunPreparedSearch, read_prepared_search, start_prepared_search
from products.schemas import BasicProductCreate, ProductUpdate
from products.service import ProductService
from shared.errors import ValidationError
from source_providers.registry import SourceProviderRegistry
from tests.test_business_index import RecordingSourceRegistry
from tests.test_source_requests import FakeEmbeddingClient
from tests.test_smoke_campaign import FakeWorkflowLLM
from tools.browser import DirectHttpBrowserTool
from tools.search import SearchTool


def test_product_research_runs_registered_queries_and_persists_lead_evidence(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    workspace_id = "workspace:product-search"
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id=workspace_id)
        product = products.create(BasicProductCreate(
            product_name="Fleet Scheduler", product_description="Dispatch tools for independent contractors",
            source_url="https://example.com/fleet",
        ))
        product_id = product.id
        assert read_prepared_search(session, product, registry).status == "pending"
        research = {"buyer_segments": [{"audience": "Independent painters"}], "discovery_notes": ["Local listings"]}
        calls = []

        def generate_object(*, task, context, response_model, **kwargs):
            calls.append(task)
            if task == "product_buyer_research":
                assert context == {"name": "Fleet Scheduler", "description": "Dispatch tools for independent contractors",
                                   "link": "https://example.com/fleet", "public_page_text": "Dispatch independent crews"}
                return response_model(research_json=json.dumps(research))
            assert context["buyer_research"] == research
            assert [item["id"] for item in context["sources"]] == ["google_places"]
            return response_model.model_validate({
                "target": "Independent painters", "category": "Painting", "country_code": "CA",
                "queries": [{"provider_id": "google_places", "query": "independent painting contractors in {geography}"}],
                "criteria": [
                    {"id": "active", "mode": "required", "description": "Currently operating",
                     "attribute_key": "business_operational", "operator": "equals", "value": True},
                    {"id": "fleet", "mode": "required", "description": "Operates a fleet",
                     "evidence_requirement": "A public fleet inventory"},
                ],
            })

        monkeypatch.setattr(search_planning, "_public_page_text", lambda _: "Dispatch independent crews")
        monkeypatch.setattr(worker, "source_provider_registry", lambda _: registry)
        monkeypatch.setattr(worker, "get_ai_control", lambda _: SimpleNamespace(
            client=lambda *args, **kwargs: SimpleNamespace(generate_object=generate_object),
        ))
        queue = QueueRepository(session)
        plan_job = queue.claim_next()
        assert plan_job.type == JobType.PRODUCT_SEARCH_PLAN.value
        worker._execute_job(session, SimpleNamespace(), plan_job)
        queue.complete(plan_job.id)
        assert session.get(QueueJobModel, plan_job.id).payload["research"] == research
        assert calls == ["product_buyer_research", "product_search_compile"]
        plan = read_prepared_search(session, product, registry)
        assert plan.status == "ready" and plan.requires_geography and plan.geography is None
        assert [item.verifiable for item in plan.criteria] == [True, False]

        request = RunPreparedSearch(version_id=plan.version_id, request_id="request-1", result_limit=10)
        with pytest.raises(ValidationError, match="Choose a city"):
            start_prepared_search(session, product, request, registry)
        request = request.model_copy(update={"geography": "Toronto, ON", "enforced_criteria": ["2"]})
        with pytest.raises(ValidationError, match="cannot be verified"):
            start_prepared_search(session, product, request, registry)
        request = request.model_copy(update={"enforced_criteria": ["1"]})
        run = start_prepared_search(session, product, request, registry)
        assert start_prepared_search(session, product, request, registry).id == run.id
        stored_run = session.get(CampaignModel, run.id)
        assert stored_run.source_inputs["buyer_plan_version"] == plan_job.id
        assert stored_run.source_inputs["discovery_tasks"][0]["query"] == "independent painting contractors in Toronto, ON"
        assert session.get(BusinessIndexSegmentModel, stored_run.source_inputs["business_index_segment_id"]).next_refresh_at is None

        adapter = RecordingSourceRegistry()
        refresh = BusinessIndexRefreshService(
            session=session, registry=adapter, embedding=FakeEmbeddingClient(),
            auditor=None, campaigns=CampaignService(
                session=session, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
                search_tool=SearchTool(), embedding=FakeEmbeddingClient(),
            ),
        )
        monkeypatch.setattr(worker, "business_index_refresh_service", lambda **_: refresh)
        run_job = queue.claim_next()
        assert run_job.type == JobType.PRODUCT_SEARCH_RUN.value
        worker._execute_job(session, SimpleNamespace(), run_job)
        queue.complete(run_job.id)
        finished = read_prepared_search(session, product, registry).latest_run
        assert finished.status == "completed"
        assert finished.progress.model_dump() == {
            "stage": "finished", "found": 1, "checked": 1, "matched": 1, "already_seen": 0, "unverified": 0,
        }
        assert len(adapter.calls) == 1
        assert session.scalar(select(SourceItemModel).where(SourceItemModel.job_id == run_job.id)) is not None
        lead, = LeadRepository(session).list_by_campaign(run.id)
        assert lead.product_id == product_id
        assert [result.id for result in refresh.campaigns.results(run.id)] == [lead.id]
        findings = LeadRead.model_validate(lead).buyer_match
        assert [(item.label, item.status) for item in findings] == [
            ("Currently operating", "verified"), ("Operates a fleet", "unknown"),
        ]
        assert [item.id for item in WorkspaceLeadService(session, workspace_id=workspace_id).page(product_id=product_id).items] == [lead.id]
        assert not WorkspaceLeadService(session, workspace_id=workspace_id).page(
            product_id=product_id, created_after=lead.created_at,
        ).items

        adapter.calls.clear()
        repeat = start_prepared_search(session, product, request.model_copy(update={"request_id": "repeat"}), registry)
        repeat_job = queue.claim_next()
        worker._execute_job(session, SimpleNamespace(), repeat_job)
        queue.complete(repeat_job.id)
        assert len(adapter.calls) == 1
        assert not refresh.campaigns.results(repeat.id)
        assert read_prepared_search(session, product, registry).latest_run.progress.already_seen == 1

        other = products.create(BasicProductCreate(product_name="Contract Inventory"))
        with pytest.raises(ValidationError, match="unavailable"):
            start_prepared_search(session, other, request, registry)
        assert not WorkspaceLeadService(session, workspace_id=workspace_id).page(product_id=other.id).items
        product = products.update(product_id, ProductUpdate(product_description="Changed target"))
        assert read_prepared_search(session, product, registry).status == "not_requested"
        with pytest.raises(ValidationError, match="unavailable"):
            start_prepared_search(session, product, request.model_copy(update={"request_id": "request-2"}), registry)


def test_prompt_plan_validates_assumptions_and_persists_the_search():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:prompt")
        product = products.create(BasicProductCreate(product_name="Dispatch tools"))
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        prompt = "Find 8 installers in my region"
        created = search_planning.enqueue_search_plan(session, product, prompt=prompt)
        assert read_prepared_search(session, product, registry, version_id=created.id).prompt == prompt
        job = queue.claim_next()
        compiled = search_planning.BuyerSearchProposal.model_validate({
            "target": "Installers",
            "category": "Installers",
            "queries": [{"provider_id": "google_places", "query": "installers in Toronto"}],
            "geography": "Toronto",
            "geography_assumed": True,
            "result_limit": 8,
        })
        calls = []

        def generate(*, task, context, **_):
            calls.append(task)
            assert context["search_prompt"] == prompt
            assert context["product"]["name"] == "Dispatch tools"
            return compiled

        client = SimpleNamespace(generate_object=generate)
        search_planning.generate_search_plan(session, SimpleNamespace(client=lambda *_, **__: client), job, registry)
        queue.complete(job.id)
        prepared = read_prepared_search(session, product, registry, version_id=created.id)
        assert calls == ["product_search_compile"]
        assert prepared.status == "ready" and prepared.geography_assumed and prepared.result_limit == 8
        request = RunPreparedSearch(version_id=job.id, request_id="prompt-run", result_limit=8)
        with pytest.raises(ValidationError, match="Confirm the suggested location"):
            start_prepared_search(session, product, request, registry)
        run = start_prepared_search(session, product, request.model_copy(update={"geography": "Ottawa"}), registry)
        stored = session.get(CampaignModel, run.id)
        assert stored.source_inputs["buyer_search_prompt"] == prompt
        assert stored.source_inputs["discovery_tasks"][0]["query"] == "installers in Ottawa"
        saved = read_prepared_search(session, product, registry, run_id=run.id)
        assert saved.latest_run.geography == "Ottawa" and saved.latest_run.result_limit == 8

        stored.source_inputs = {
            **stored.source_inputs, "buyer_progress": {"stage": "finished", "matched": 3},
        }
        stored.status = "completed"
        for index in range(3):
            session.add(LeadModel(
                id=f"lead_prompt_{index}", campaign_id=run.id, product_id=product.id,
                company_name=f"Business {index}", status="discovered", source="google_places",
                review_status="not_fit", review_note="Wrong business type", raw_sources=[],
            ))
            session.commit()
            feedback = read_prepared_search(session, product, registry, run_id=run.id).latest_run.refinement
            assert feedback == ("Narrow the search to a different business type." if index == 2 else None)
