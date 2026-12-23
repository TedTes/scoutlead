import json
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from agents.llm import OpenAIStructuredLLMClient
from business_index.refresh import BusinessIndexRefreshService
from campaigns.service import CampaignService
from db.models import BusinessIndexSegmentModel, CampaignModel, LeadModel, QueueJobModel, SourceItemModel
from db.session import create_database
from job_queue import worker
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from leads.repository import LeadRepository
from leads.schemas import LeadRead
from leads.workspace import WorkspaceLeadService
from products import search_planning
from products.prepared_search import RunPreparedSearch, read_prepared_search, search_scope_context, start_prepared_search
from products.search_chats import (
    SearchChatPreferences, list_search_chats, read_search_chat, save_search_chat_preferences,
)
from products.schemas import BasicProductCreate, ProductUpdate
from products.service import ProductService
from shared.errors import ConflictError, NotFoundError, ValidationError
from source_providers.registry import SourceProviderRegistry
from territories.location_catalog import cities
from tests.test_business_index import RecordingSourceRegistry
from tests.test_source_requests import FakeEmbeddingClient
from tests.test_smoke_campaign import FakeWorkflowLLM
from tools.browser import DirectHttpBrowserTool
from tools.search import SearchTool


def test_search_chat_reports_openai_billing_failure_without_a_queue_retry(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )

    def session_for_worker():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    services = SimpleNamespace(db=SimpleNamespace(session=session_for_worker))
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(log_level="INFO", auto_create_tables=False))
    monkeypatch.setattr(worker, "create_app_services", lambda settings: services)
    monkeypatch.setattr(worker, "source_provider_registry", lambda services: registry)
    monkeypatch.setattr(worker, "_scheduler_tick", lambda session, services: None)
    client = OpenAIStructuredLLMClient(api_key="test", model="gpt-4.1-mini", max_attempts=1)
    monkeypatch.setattr(worker, "get_ai_control", lambda services: SimpleNamespace(client=lambda *_, **__: client))

    def reject_request(url, **_):
        return httpx.Response(
            429, request=httpx.Request("POST", url),
            json={"error": {"message": "You have no credits remaining. Private billing details."}},
        )

    monkeypatch.setattr("agents.llm.httpx.post", reject_request)
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:chat-billing").create(
            BasicProductCreate(product_name="Dispatch tools"),
        )
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        job = search_planning.enqueue_chat_message(session, product, "first", "opening", None)

        assert worker.run_once() is True
        session.refresh(job)
        assert job.status == JobStatus.DEAD_LETTER.value
        assert job.attempts == 1
        turn, = read_search_chat(session, product, "first", registry).turns
        assert turn.status == "failed"
        assert turn.error == "The OpenAI API account is out of credits or has reached its spending limit."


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
        # A run's page lists only that run's leads, with counts for just those.
        service = WorkspaceLeadService(session, workspace_id=workspace_id)
        assert [item.id for item in service.page(product_id=product_id, run_id=run.id).items] == [lead.id]
        repeat_page = service.page(product_id=product_id, run_id=repeat.id)
        assert not repeat_page.items and repeat_page.counts.leads == 0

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


def test_product_search_chat_clarifies_scope_and_keeps_history_separate(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        products = ProductService(session, workspace_id="workspace:search-chat")
        queue = QueueRepository(session)
        product = products.create(BasicProductCreate(
            product_name="Dispatch tools", product_description="Scheduling for independent installers",
            source_url="https://example.com/dispatch",
        ))
        queue.complete(queue.claim_next().id)
        other = products.create(BasicProductCreate(product_name="Inventory tracker"))
        queue.complete(queue.claim_next().id)
        assert list_search_chats(session, product) == []
        monkeypatch.setattr(search_planning, "_public_page_text", lambda url: "Scheduling product")
        calls = []

        def generate(*, task, context, prompt, response_model, **_):
            assert task == "product_search_chat"
            calls.append(context)
            if prompt.startswith("Open the conversation"):
                assert context["product"] == {
                    "name": "Dispatch tools", "description": "Scheduling for independent installers",
                    "link": "https://example.com/dispatch",
                }
                assert context["website_excerpt"] == "Scheduling product"
                assert context["product_preferences"] == {}
                return response_model(
                    message="Independent installers could benefit from scheduling tools.",
                    proposal=search_planning.BuyerSearchProposal(
                        target="Independent installers", category="Installers", geography="Toronto",
                        queries=[search_planning.ProposedQuery(
                            provider_id="google_places", query="independent installers in {geography}",
                        )],
                    ),
                )
            if prompt == "What other businesses might be a fit?":
                return response_model(message="Independent repair shops could be a fit. Would you like to explore them?")
            if prompt == "Did you find anything?":
                return response_model(message="The location was too narrow.", report_run_status=True)
            return response_model(
                message="I can look for independent installers.",
                proposal=search_planning.BuyerSearchProposal(
                    target="Independent installers", category="Installers",
                    geography="Calgary" if prompt == "Calgary" else "Toronto",
                    geography_assumed=prompt != "Calgary",
                    queries=[search_planning.ProposedQuery(
                        provider_id="google_places", query="independent installers in {geography}",
                    )],
                ),
            )

        ai_calls = []

        def client(feature, *, workspace_id, product_id, max_attempts):
            ai_calls.append((feature, workspace_id, product_id))
            return SimpleNamespace(generate_object=generate)

        def answer(job_id):
            job = queue.claim_next()
            assert job.id == job_id
            search_planning.generate_search_plan(session, SimpleNamespace(client=client), job, registry)
            queue.complete(job.id)

        request = "Find independent installers"
        first = search_planning.enqueue_chat_message(session, product, "first", "first-message", request)
        assert search_planning.enqueue_chat_message(session, product, "first", "first-message", request).id == first.id
        with pytest.raises(ConflictError):
            search_planning.enqueue_chat_message(session, product, "first", "too-early", "Calgary")
        assert read_search_chat(session, product, "first", registry).plan.status == "pending"
        answer(first.id)
        chat = read_search_chat(session, product, "first", registry)
        assert chat.plan.status == "clarifying" and chat.plan.geography is None
        question = "What city or region should I search?"
        assert [(turn.message, turn.reply) for turn in chat.turns] == [(request, question)]

        second = search_planning.enqueue_chat_message(session, product, "first", "second-message", "Calgary")
        answer(second.id)
        chat = read_search_chat(session, product, "first", registry)
        assert chat.plan.status == "ready" and chat.plan.geography == "Calgary"
        assert calls[1]["conversation"] == [{"user": request, "assistant": question}]
        assert calls[1]["product"] == {
            "name": "Dispatch tools", "description": "Scheduling for independent installers",
            "link": "https://example.com/dispatch",
        }
        assert calls[1]["website_excerpt"] == "Scheduling product"
        assert all(call == ("vetting", product.workspace_id, product.id) for call in ai_calls)
        assert chat.runs == []
        status = search_planning.enqueue_chat_message(
            session, product, "first", "status-before-run", "Did you find anything?",
        )
        answer(status.id)
        chat = read_search_chat(session, product, "first", registry)
        assert calls[-1]["search_run"] is None
        assert chat.turns[-1].reply == "This chat hasn’t run a search yet."
        assert chat.plan.status == "ready" and chat.plan.version_id == second.id

        request = RunPreparedSearch(version_id=second.id, request_id="run", result_limit=5)
        run = start_prepared_search(session, product, request, registry)
        stored_run = session.get(CampaignModel, run.id)
        assert stored_run.source_inputs["search_chat_id"] == "first"
        assert stored_run.source_inputs["discovery_tasks"][0]["query"] == "independent installers in Calgary"
        stored_run.status = "completed"
        stored_run.source_inputs = {**stored_run.source_inputs, "buyer_progress": {"stage": "finished", "matched": 2}}
        session.commit()
        queue.complete(queue.claim_next().id)
        assert read_search_chat(session, product, "first", registry).default_location is None

        status = search_planning.enqueue_chat_message(
            session, product, "first", "status-after-run", "Did you find anything?", expected_version_id=second.id,
        )
        answer(status.id)
        chat = read_search_chat(session, product, "first", registry)
        assert chat.turns[-1].reply == "The last search finished. 2 leads matched."
        assert chat.plan.version_id == second.id

        followup = search_planning.enqueue_chat_message(
            session, product, "first", "followup", "What other businesses might be a fit?",
        )
        answer(followup.id)
        assert calls[-1]["last_run_settings"]["geography"] == "Calgary"
        with pytest.raises(ValidationError, match="latest chat reply"):
            start_prepared_search(session, product, request.model_copy(update={"request_id": "stale"}), registry)
        chat = read_search_chat(session, product, "first", registry)
        assert chat.plan.scope is None and chat.turns[-1].reply.endswith("Would you like to explore them?")
        assert [item.id for item in chat.runs] == [run.id]

        save_search_chat_preferences(session, product, SearchChatPreferences(location="Calgary"))
        separate = search_planning.enqueue_chat_message(
            session, product, "separate", "question", "What other businesses might be a fit?",
        )
        answer(separate.id)
        assert calls[-1]["conversation"] == [] and calls[-1]["last_run_settings"] is None
        assert calls[-1]["product_preferences"] == {"location": "Calgary"}
        assert read_search_chat(session, product, "separate", registry).plan.latest_run is None
        assert [item.title for item in list_search_chats(session, product)] == [
            "What other businesses might be a fit?", "Find independent installers",
        ]
        assert list_search_chats(session, other) == []
        with pytest.raises(NotFoundError):
            read_search_chat(session, other, "first", registry)

        save_search_chat_preferences(session, product, SearchChatPreferences())
        opening = search_planning.enqueue_chat_message(session, product, "starter", "opening", None)
        assert search_planning.enqueue_chat_message(session, product, "starter", "opening", None).id == opening.id
        assert read_search_chat(session, product, "starter", registry).plan.status == "pending"
        parallel = search_planning.enqueue_chat_message(session, product, "parallel", "opening", None)
        assert parallel.payload["starter_source_id"] == opening.id
        assert read_search_chat(session, product, "parallel", registry).plan.status == "pending"
        with pytest.raises(ConflictError):
            search_planning.enqueue_chat_message(session, product, "parallel", "too-early", "Calgary")
        answer(opening.id)
        starter = read_search_chat(session, product, "starter", registry)
        intro, = starter.turns
        assert intro.message is None and "Independent installers" in intro.reply
        assert starter.plan.status == "ready" and starter.plan.requires_geography
        assert starter.plan.geography is None
        assert read_search_chat(session, product, "parallel", registry).plan.version_id == parallel.id
        assert queue.claim_next() is None
        assert starter.runs == [] and calls[-1]["conversation"] == []
        assert "starter" not in [item.id for item in list_search_chats(session, product)]

        reply = search_planning.enqueue_chat_message(session, product, "starter", "city", "Calgary")
        answer(reply.id)
        assert calls[-1]["conversation"] == [{"user": None, "assistant": intro.reply}]
        assert read_search_chat(session, product, "starter", registry).plan.geography == "Calgary"
        assert list_search_chats(session, product)[0].title == "Calgary"

        save_search_chat_preferences(session, product, SearchChatPreferences(location="Calgary"))
        cached = search_planning.enqueue_chat_message(session, product, "run-starter", "opening", None)
        assert cached.payload["starter_source_id"] == opening.id
        assert queue.claim_next() is None
        assert read_search_chat(session, product, "run-starter", registry).plan.geography == "Calgary"
        assert read_search_chat(session, product, "parallel", registry).plan.geography is None
        assert "run-starter" not in [item.id for item in list_search_chats(session, product)]
        starter_run = start_prepared_search(
            session, product, RunPreparedSearch(version_id=cached.id, request_id="run-opening"), registry,
        )
        assert "run-starter" in [item.id for item in list_search_chats(session, product)]
        assert read_search_chat(session, product, "run-starter", registry).runs[0].id == starter_run.id
        product = products.update(product.id, ProductUpdate(product_description="New positioning"))
        revised = search_planning.enqueue_chat_message(session, product, "revised", "opening", None)
        assert revised.payload["starter_key"] != opening.payload["starter_key"]
        assert read_search_chat(session, product, "revised", registry).plan.status == "pending"


def test_search_scope_choices_drive_discovery_and_reopen_as_product_defaults():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=True,
    )
    with Session(engine, expire_on_commit=False) as session:
        queue = QueueRepository(session)
        business_offer = ProductService(session, workspace_id="workspace:scope").create(
            BasicProductCreate(product_name="Site studio", product_description="New websites and website upgrades"),
        )
        queue.complete(queue.claim_next().id)
        opening = search_planning.enqueue_chat_message(session, business_offer, "start", "open", None)

        def generate(*, response_model, **_):
            return response_model.model_validate({
                "message": "Suggested scope",
                "proposal": {
                    "target": "Local service businesses",
                    "scope_offers": [
                        {"label": "New website", "condition": {
                            "id": "missing", "description": "No verified website", "mode": "alternative",
                            "attribute_key": "website_status", "operator": "equals", "value": "missing",
                        }},
                        {"label": "Website upgrade", "condition": {
                            "id": "offline", "description": "Website unavailable or parked", "mode": "alternative",
                            "attribute_key": "website_status", "operator": "in", "value": ["unavailable", "parked"],
                        }},
                        {"label": "Fresh branding", "condition": {
                            "id": "brand", "description": "Looks dated", "mode": "alternative",
                        }},
                    ],
                    "scope_audiences": [
                        {"label": "Plumbers", "category": "Plumbing", "queries": [
                            {"provider_id": "google_places", "query": "plumbers in {geography}"},
                        ]},
                        {"label": "Electricians", "category": "Electrical", "queries": [
                            {"provider_id": "openstreetmap", "query": "electricians in {geography}"},
                        ]},
                    ],
                    "scope_rating": {"question": "Set a minimum Google rating?", "direction": "minimum"},
                },
            })

        search_planning.generate_search_plan(
            session, SimpleNamespace(client=lambda *_, **__: SimpleNamespace(generate_object=generate)),
            queue.claim_next(), registry,
        )
        queue.complete(opening.id)
        plan = read_search_chat(session, business_offer, "start", registry).plan
        assert plan.status == "ready" and plan.requires_geography and plan.scope.show_market
        assert plan.result_limit == 25
        assert [offer.label for offer in plan.scope.offers] == ["New website", "Website upgrade"]
        assert [audience.label for audience in plan.scope.audiences] == ["Plumbers", "Electricians"]
        assert plan.scope.selection.offer_ids == [plan.scope.offers[0].id]
        assert plan.scope.selection.audience_ids == [plan.scope.audiences[0].id]
        ca_cities = [city for city in cities("CA") if city["name"] in {"Ottawa", "Calgary"}]
        selection = search_planning.SearchScopeSelection(
            offer_ids=[offer.id for offer in plan.scope.offers],
            audience_ids=[audience.id for audience in plan.scope.audiences],
            city_ids=[city["id"] for city in ca_cities], country_code="CA",
            rating=4.2, rating_direction="minimum",
        )
        context = search_scope_context(session, business_offer, opening.id, selection, registry, chat_id="start")
        assert context["offers"] == ["New website", "Website upgrade"]
        assert context["markets"] == [city["label"] for city in ca_cities]
        assert queue.claim_next() is None
        with pytest.raises(ValidationError, match="selected country"):
            search_scope_context(
                session, business_offer, opening.id, selection.model_copy(update={"country_code": "US"}), registry,
            )
        with pytest.raises(ValidationError, match="cannot apply this Google rating"):
            search_scope_context(
                session, business_offer, opening.id,
                selection.model_copy(update={"audience_ids": [plan.scope.audiences[1].id]}), registry,
            )
        save_search_chat_preferences(session, business_offer, SearchChatPreferences(scope=selection))
        reopened = search_planning.enqueue_chat_message(session, business_offer, "reopened", "open", None)
        assert queue.claim_next() is None
        prepared = read_search_chat(session, business_offer, "reopened", registry).plan
        assert prepared.scope.selection == selection

        refinement = search_planning.enqueue_chat_message(
            session, business_offer, "start", "refine", "Only plumbers in Ottawa",
            selected_scope=context, expected_version_id=opening.id,
        )

        def refine(*, response_model, context, **_):
            assert context["selected_scope"]["markets"] == [city["label"] for city in ca_cities]
            reply = generate(response_model=response_model)
            return reply.model_copy(update={"scope_edit": search_planning.SearchScopeEdit(
                audience_labels=["Plumbers"], cities=["Ottawa"], country_code="CA",
            )})

        search_planning.generate_search_plan(
            session, SimpleNamespace(client=lambda *_, **__: SimpleNamespace(generate_object=refine)),
            queue.claim_next(), registry,
        )
        queue.complete(refinement.id)
        refined = read_search_chat(session, business_offer, "start", registry).plan.scope.selection
        assert refined.audience_ids == [plan.scope.audiences[0].id]
        assert refined.city_ids == [city["id"] for city in ca_cities if city["name"] == "Ottawa"]
        assert read_search_chat(session, business_offer, "reopened", registry).plan.scope.selection == selection
        run = start_prepared_search(
            session, business_offer,
            RunPreparedSearch(version_id=reopened.id, request_id="run", scope=selection), registry,
        )
        stored = session.get(CampaignModel, run.id)
        assert run.result_limit == 25 and run.scope == selection
        assert {(task["input"]["business_category"], task["input"]["location"])
                for task in stored.source_inputs["discovery_tasks"]} == {
            (category, city["label"]) for category in ("Plumbing", "Electrical") for city in ca_cities
        }
        contract = stored.source_inputs["business_index_contract"]["search_contract"]
        assert contract["all_of"] == [{"key": "google_rating", "operator": "greater_than_or_equal", "value": 4.2}]
        assert contract["any_of"] == [
            {"key": "website_status", "operator": "equals", "value": "missing"},
            {"key": "website_status", "operator": "in", "value": ["unavailable", "parked"]},
        ]


def test_partial_product_scope_keeps_audience_choices_and_source_limitations_in_the_form():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:clarifications").create(
            BasicProductCreate(product_name="Tender assistant", product_description=(
                "Helps suppliers prepare public bids. Only target suppliers that have bid on a public contract."
            )),
        )
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        opening = search_planning.enqueue_chat_message(session, product, "starter", "start", None)

        def generate(*, response_model, context, **_):
            first_turn = context["selected_scope"] is None
            return response_model.model_validate({
                "message": "Which province and trades should we search?" if first_turn else "Starting the search.",
                "proposal": {
                    "target": "Suppliers that bid on public contracts",
                    "country_code": "CA",
                    "scope_market_kind": "region",
                    "scope_questions": [
                        {"field": "market", "question": "Which province should we search?"},
                        {"field": "audience", "question": "Which suppliers should we look for?"},
                    ] if first_turn else [],
                    "scope_audiences": [
                        {"label": "Training providers", "category": "Training providers"},
                        {"label": "Snow removal", "category": "Snow removal"},
                    ],
                    "criteria": [{
                        "id": "bids", "description": "Has bid on a public contract", "mode": "required",
                        "evidence_requirement": "A public bid submission record",
                        "requirement_quote": "Only target suppliers that have bid on a public contract.",
                    }] + ([
                        {"id": "guess", "description": "Submits 2+ bids annually", "mode": "required",
                         "requirement_quote": "Only target suppliers that have bid on a public contract."},
                        {"id": "tools", "description": "Uses spreadsheets for bids", "mode": "required"},
                        {"id": "suggestion", "description": "At least 20 Google reviews", "mode": "required",
                         "attribute_key": "google_review_count", "operator": "greater_than_or_equal", "value": 20},
                    ] if first_turn else []),
                },
            })

        ai = SimpleNamespace(client=lambda *_, **__: SimpleNamespace(generate_object=generate))
        search_planning.generate_search_plan(session, ai, queue.claim_next(), registry)
        queue.complete(opening.id)
        plan = read_search_chat(session, product, "starter", registry).plan
        assert plan.status == "clarifying"
        assert plan.scope.selection.country_code == "CA" and plan.scope.market_kind == "region"
        assert plan.scope.requires_market
        assert [question.field for question in plan.scope.questions] == ["market", "audience"]
        assert [choice.label for choice in plan.scope.audiences] == ["Training providers", "Snow removal"]
        assert not any(choice.has_source for choice in plan.scope.audiences)
        assert plan.unavailable_filters == ["Has bid on a public contract"]
        assert [(criterion.label, criterion.effect.value) for criterion in plan.criteria] == [
            ("Has bid on a public contract", "required"), ("At least 20 Google reviews", "alternative"),
        ]

        selection = plan.scope.selection.model_copy(update={"audience_ids": [plan.scope.audiences[1].id]})
        context = search_scope_context(session, product, opening.id, selection, registry, chat_id="starter")
        assert context["audiences"] == ["Snow removal"]
        reply = search_planning.enqueue_chat_message(
            session, product, "starter", "refine", "Search market: Ontario, Canada",
            selected_scope={**context, "markets": ["Ontario, Canada"]}, expected_version_id=opening.id,
        )
        search_planning.generate_search_plan(session, ai, queue.claim_next(), registry)
        queue.complete(reply.id)
        refined_chat = read_search_chat(session, product, "starter", registry)
        refined = refined_chat.plan
        assert refined.status == "blocked" and refined.geography == "Ontario, Canada"
        assert refined_chat.turns[-1].reply == "Search scope updated."
        assert refined.scope.selection.audience_ids == selection.audience_ids
        with pytest.raises(ValidationError, match="cannot verify"):
            start_prepared_search(session, product, RunPreparedSearch(version_id=reply.id, request_id="run"), registry)

        cached = search_planning.enqueue_chat_message(session, product, "direct", "open", None)
        confirmed = search_planning.enqueue_chat_message(
            session, product, "direct", "confirm", "Search market: Saskatchewan, Canada",
            selected_scope={**context, "markets": ["Saskatchewan, Canada"]}, expected_version_id=cached.id,
            confirm_scope=True,
        )
        assert queue.claim_next() is None
        direct = read_search_chat(session, product, "direct", registry)
        assert direct.plan.version_id == confirmed.id and direct.plan.status == "blocked"
        assert direct.plan.geography == "Saskatchewan, Canada"
        assert direct.plan.scope.selection.audience_ids == selection.audience_ids
        assert direct.plan.scope.questions == []
        assert direct.plan.unavailable_filters == plan.unavailable_filters
        assert direct.turns[-1].reply == "Search scope updated."
        assert direct.runs == []


@pytest.mark.parametrize("source_available", [True, False])
def test_confirming_markets_completes_an_unfinished_discovery_plan(source_available):
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=True, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:markets").create(
            BasicProductCreate(product_name="Scheduling software"),
        )
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        opening = search_planning.enqueue_chat_message(session, product, "starter", "open", None)
        queue.claim_next()
        proposal = {
            "target": "Home service businesses", "country_code": "CA",
            "scope_questions": [{"field": "market", "question": "Which cities?"}],
            "scope_audiences": [{"label": "Plumbers", "category": "Plumbing"}],
        }
        opening.payload = {**opening.payload, "proposal": proposal, "assistant_reply": "Which cities?"}
        queue.complete(opening.id)
        plan = read_search_chat(session, product, "starter", registry).plan
        city_ids = [city["id"] for city in cities("CA") if city["name"] in {"Toronto", "Winnipeg"}]
        selection = plan.scope.selection.model_copy(update={"city_ids": city_ids})
        context = search_scope_context(session, product, opening.id, selection, registry, chat_id="starter")
        assert context["needs_discovery_plan"]
        confirmation = search_planning.enqueue_chat_message(
            session, product, "starter", "confirm", "Use the selected markets.",
            selected_scope=context, expected_version_id=opening.id, confirm_scope=True, registry=registry,
        )
        assert confirmation.status == JobStatus.QUEUED.value

        def generate(*, response_model, context, **_):
            assert context["complete_confirmed_scope"] is True
            assert set(context["selected_scope"]["markets"]) == {"Toronto, Ontario, Canada", "Winnipeg, Manitoba, Canada"}
            queries = [{"capability": "public_web", "query": "plumbers in {geography}"}] if source_available else []
            return response_model.model_validate({
                "message": "Search plan prepared." if source_available else "A suitable directory is needed.",
                "proposal": {**proposal, "scope_audiences": [
                    {"label": "Plumbers", "category": "Plumbing", "queries": queries},
                    {"label": "Other trades", "category": "Other trades", "queries": queries},
                ]},
                "scope_edit": {"audience_labels": ["Other trades"], "cities": ["Ottawa"], "country_code": "CA"},
            })

        ai = SimpleNamespace(client=lambda *_, **__: SimpleNamespace(generate_object=generate))
        search_planning.generate_search_plan(session, ai, queue.claim_next(), registry)
        queue.complete(confirmation.id)
        chat = read_search_chat(session, product, "starter", registry)
        assert chat.plan.status == ("ready" if source_available else "blocked")
        assert chat.plan.scope.show_market and chat.plan.scope.selection.city_ids == city_ids
        assert [choice.label for choice in chat.plan.scope.audiences] == ["Plumbers"]
        assert chat.plan.scope.questions == []
        if source_available:
            run = start_prepared_search(session, product, RunPreparedSearch(
                version_id=confirmation.id, request_id="run", scope=chat.plan.scope.selection,
            ), registry)
            assert run.scope.city_ids == city_ids
        else:
            assert chat.turns[-1].reply == "The connected sources couldn’t prepare a search for the selected scope."


def test_user_can_relax_unverifiable_requirement_before_searching_available_sources():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:evidence-controls").create(
            BasicProductCreate(product_name="Bid assistant"),
        )
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        turn = search_planning.enqueue_chat_message(
            session, product, "chat", "ask", "Find plumbers in Regina who have bid on a public contract.",
        )
        job = queue.claim_next()
        job.payload = {**job.payload, "assistant_reply": "Search scope prepared.", "proposal": {
            "target": "Plumbers", "category": "Plumbers", "geography": "Regina, Saskatchewan, Canada",
            "queries": [{"provider_id": "google_places", "query": "plumbers in {geography}"}],
            "criteria": [
                {"id": "bid", "description": "Has bid on a public contract", "mode": "required",
                 "evidence_requirement": "A public bid submission record"},
                {"id": "rating", "description": "At least four stars", "mode": "alternative",
                 "attribute_key": "google_rating", "operator": "greater_than_or_equal", "value": 4},
            ],
        }}
        queue.complete(job.id)
        plan = read_search_chat(session, product, "chat", registry).plan
        assert plan.status == "blocked" and plan.can_run_with_scope_changes
        required, = plan.unavailable_requirements
        assert required.evidence_needed == "A public bid submission record"
        request = RunPreparedSearch(version_id=turn.id, request_id="run", enforced_criteria=["2"])
        with pytest.raises(ValidationError, match="cannot verify"):
            start_prepared_search(session, product, request, registry)
        with pytest.raises(ValidationError, match="requirement has changed"):
            start_prepared_search(
                session, product, request.model_copy(update={"released_requirements": ["2"]}), registry,
            )
        assert queue.claim_next() is None
        run = start_prepared_search(
            session, product, request.model_copy(update={"released_requirements": [required.id]}), registry,
        )
        assert run.released_requirements == [required.id]
        stored = session.get(CampaignModel, run.id).source_inputs
        assert [criterion["label"] for criterion in stored["buyer_criteria"]] == ["At least four stars"]
        assert stored["business_index_contract"]["search_contract"]["all_of"] == [
            {"key": "google_rating", "operator": "greater_than_or_equal", "value": 4},
        ]


def test_saved_question_only_opener_can_accept_details_from_the_scope_card():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    registry = SourceProviderRegistry.configured(
        google_places_configured=True, search_configured=False, openstreetmap_enabled=False,
    )
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:legacy-clarification").create(
            BasicProductCreate(product_name="Example product"),
        )
        queue = QueueRepository(session)
        queue.complete(queue.claim_next().id)
        opening = search_planning.enqueue_chat_message(session, product, "old", "start", None)
        queue.claim_next()
        opening.payload = {**opening.payload, "assistant_reply": "Which businesses should we look for?"}
        queue.complete(opening.id)

        plan = read_search_chat(session, product, "old", registry).plan
        assert plan.status == "clarifying" and plan.scope.questions[0].field == "context"
        assert plan.scope.questions[0].question == "Which businesses should we look for?"
        scope = search_scope_context(session, product, opening.id, plan.scope.selection, registry, chat_id="old")
        assert scope["audiences"] == [] and scope["markets"] == []


def test_live_product_search_uses_an_operator_configured_dataset(monkeypatch):
    from business_attributes.repository import BusinessAttributeRepository, attribute_value
    from db.models import RunPipelineEventModel
    from tools.discovery import structured_dataset
    from tools.source_registry import SourceAdapterRegistry

    registry = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=False, openstreetmap_enabled=False,
        structured_sources=[{
            "id": "licenses", "label": "Public licenses", "url": "https://dataset.example/current.csv",
            "format": "csv", "retain_records": True, "country_codes": ["CA"],
            "fields": {"name": "Company", "id": "Number", "website": "Website", "region": "Province"},
            "search_fields": ["Activity"], "filters": {"activity": {"column": "Activity"}},
            "signals": {"licenses_active": {"column": "Active", "label": "Active license", "kind": "boolean"}},
        }, {
            "id": "directory", "label": "Industry Directory", "url": "https://dataset.example/directory.json",
            "format": "json", "records_key": "entries", "retain_records": True, "country_codes": ["CA"],
            "fields": {"name": "business"}, "search_fields": ["industry"],
        }],
    )
    lead_delivered = Event()
    directory_fetch_started = Event()

    def fetch_dataset(url, **_kwargs):
        if url.endswith(".json"):
            directory_fetch_started.set()
            assert lead_delivered.wait(5), "The first source should publish a qualified lead without waiting for this feed"
            return b'{"entries":[]}', url
        assert directory_fetch_started.wait(5), "Independent source requests should start in parallel"
        return (
            b"Company,Number,Website,Province,Activity,Active\n"
            b"Example Labs,AB-7,https://examplelabs.ca,Alberta,Testing,true\n"
            b"Former Labs,AB-8,https://formerlabs.ca,Alberta,Testing,false\n"
            b"Other Region,BC-3,https://otherregion.ca,British Columbia,Testing,true\n"
            b"Other Industry,AB-9,https://otherindustry.ca,Alberta,Painting,true\n",
            url,
        )

    monkeypatch.setattr(structured_dataset, "fetch_public_content", fetch_dataset)
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:dataset").create(
            BasicProductCreate(product_name="Lab inventory"),
        )
        queue = QueueRepository(session)
        plan_job = queue.claim_next()
        plan_job.payload = {
            **plan_job.payload,
            "proposal": {
                "target": "Licensed testing labs", "category": "Testing laboratories", "country_code": "CA",
                "queries": [{"capability": "licenses_active", "query": "testing labs",
                             "filters": [{"key": "activity", "value": "Testing"}]},
                            {"provider_id": "directory", "query": "testing"}],
                "criteria": [{"id": "active", "mode": "required", "description": "Active license",
                              "attribute_key": "licenses_active", "operator": "equals", "value": True}],
            },
        }
        queue.complete(plan_job.id)
        plan = read_prepared_search(session, product, registry)
        assert plan.sources == ["Industry Directory", "Public licenses"] and plan.criteria[0].verifiable
        run = start_prepared_search(
            session, product, RunPreparedSearch(
                version_id=plan.version_id, request_id="dataset", geography="Alberta", enforced_criteria=["1"],
            ), registry,
        )
        refresh = BusinessIndexRefreshService(
            session=session, registry=SourceAdapterRegistry(search_tool=SearchTool(), provider_registry=registry),
            embedding=FakeEmbeddingClient(), auditor=None,
            campaigns=CampaignService(
                session=session, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
                search_tool=SearchTool(), embedding=FakeEmbeddingClient(),
            ),
        )
        original_write = refresh.campaigns.materialize_existing_matches

        def materialize(*args, **kwargs):
            leads = original_write(*args, **kwargs)
            if leads:
                lead_delivered.set()
            return leads

        monkeypatch.setattr(refresh.campaigns, "materialize_existing_matches", materialize)
        monkeypatch.setattr(worker, "business_index_refresh_service", lambda **_: refresh)
        monkeypatch.setattr(worker, "source_provider_registry", lambda _: registry)
        job = queue.claim_next()
        worker._execute_job(session, SimpleNamespace(), job)
        queue.complete(job.id)
        lead, = LeadRepository(session).list_by_campaign(run.id)
        assessment, = LeadRead.model_validate(lead).buyer_match
        assert assessment.status == "verified" and assessment.source == "licenses"
        assert assessment.source_url == "https://dataset.example/current.csv"
        fact = BusinessAttributeRepository(session).map_for_businesses([lead.business_id])[lead.business_id]
        assert attribute_value(fact["licenses_active"]) is True
        assert lead_delivered.is_set()
        event_count = session.scalar(select(RunPipelineEventModel.id).where(
            RunPipelineEventModel.campaign_id == run.id,
            RunPipelineEventModel.provider_id == "directory",
            RunPipelineEventModel.stage == "source_fetch",
            RunPipelineEventModel.status == "completed",
        ))
        assert event_count


def test_configured_tavily_discovers_a_business_from_its_official_website(monkeypatch):
    from tools.discovery import public_web
    from tools.source_registry import SourceAdapterRegistry

    visited = []
    searches = []

    def fake_page(url, **_kwargs):
        visited.append(url)
        return (
            b'<script type="application/ld+json">{"@type":"Organization","name":"Example Laboratories",'
            b'"url":"https://examplelabs.ca/","address":{"addressLocality":"Ottawa"}}</script>',
            "https://examplelabs.ca/",
        )

    monkeypatch.setattr(public_web, "fetch_public_content", fake_page)

    def fake_tavily(url, *, json, **_kwargs):
        assert url == "https://api.tavily.com/search"
        assert json["search_depth"] == "basic"
        searches.append(json["query"])
        return httpx.Response(200, request=httpx.Request("POST", url), json={"results": [
            {"title": "The best 20 laboratories", "url": "https://www.yellowpages.ca/"},
            {"title": "Some laboratory hiring news", "url": "https://publisher.ca/news/labs"},
            {"title": "Open opportunities", "url": "https://examplelabs.ca/careers/analyst"},
        ]})

    monkeypatch.setattr(httpx, "post", fake_tavily)
    search_tool = SearchTool(provider="tavily", api_key="test-key")
    registry = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=search_tool.is_configured,
        openstreetmap_enabled=False,
    )
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    with Session(engine, expire_on_commit=False) as session:
        product = ProductService(session, workspace_id="workspace:tavily").create(
            BasicProductCreate(product_name="Hiring software"),
        )
        queue = QueueRepository(session)
        plan_job = queue.claim_next()
        plan_job.payload = {**plan_job.payload, "proposal": {
            "target": "Laboratories hiring analysts",
            "category": "Laboratories",
            "queries": [{"capability": "public_web", "query": "laboratories hiring analysts in {geography}"}],
        }}
        queue.complete(plan_job.id)
        plan = read_prepared_search(session, product, registry)
        assert plan.sources == ["Public web search"]
        run = start_prepared_search(session, product, RunPreparedSearch(
            version_id=plan.version_id, request_id="tavily-local-search", geography="Ottawa, Ontario, Canada",
        ), registry)
        campaigns = CampaignService(
            session=session, llm=FakeWorkflowLLM(), browser=DirectHttpBrowserTool(),
            search_tool=search_tool, embedding=FakeEmbeddingClient(),
        )
        refresh = BusinessIndexRefreshService(
            session=session, registry=SourceAdapterRegistry(search_tool=search_tool, provider_registry=registry),
            embedding=FakeEmbeddingClient(), auditor=None, campaigns=campaigns,
        )
        monkeypatch.setattr(worker, "business_index_refresh_service", lambda **_: refresh)
        monkeypatch.setattr(worker, "source_provider_registry", lambda _: registry)
        job = queue.claim_next()
        worker._execute_job(session, SimpleNamespace(), job)
        queue.complete(job.id)
        lead, = LeadRepository(session).list_by_campaign(run.id)
        assert lead.company_name == "Example Laboratories"
        assert lead.website_url == "https://examplelabs.ca/"
        source_item, = session.scalars(select(SourceItemModel).where(SourceItemModel.job_id == job.id))
        assert source_item.raw_payload["raw"]["source_url"] == "https://examplelabs.ca/careers/analyst"
    assert searches == ["laboratories hiring analysts in Ottawa, Ontario, Canada"]
    # The lab's own site only: its homepage, then the usual contact addresses since it shows none.
    assert visited[0] == "https://examplelabs.ca/"
    assert {httpx.URL(url).host for url in visited} == {"examplelabs.ca"}
