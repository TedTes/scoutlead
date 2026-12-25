"""Search specs: code checks and runs the search; the AI only suggests.

Three deliberately different products keep the design honest:
  - a website agency, whose buyers are local businesses on maps;
  - BidDesk, bid software for contractors searched in Toronto;
  - a payroll SaaS, whose buyers are not local listings at all.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from db.models import CampaignModel, ProductSearchSpecModel, QueueJobModel
from db.session import create_database
from job_queue.schemas import JobType
from products.schemas import BasicProductCreate
from products.service import ProductService
from search_specs.assistant import (
    AIBuyerType, AIRefine, AISignal, AISuggestions, apply_refine, generate_refine, generate_suggestions,
    refresh_audience_keywords, validate_suggestions,
)
from search_specs.check import check_spec, resolve_place, search_terms
from search_specs.schemas import BuyerSuggestions, BuyerType, SearchSpec, SearchSpecRun, SearchSpecSave, SpecAudience, SpecSignal
from search_specs.schemas import SearchUpdate
from search_specs.service import (
    read_spec, seed_from_suggestions, update_search, request_refine, save_spec, start_spec_search,
)
from shared.errors import ConflictError, ValidationError
from source_providers.registry import SourceProviderRegistry


def registry(*, places=True, web=False):
    return SourceProviderRegistry.configured(
        google_places_configured=places, search_configured=web, openstreetmap_enabled=False,
    )


def toronto():
    place = resolve_place("Toronto", "CA")
    assert place is not None and place.kind == "city"
    return place


def codes(check):
    return {(issue.field, issue.code) for issue in check.issues}


# --- check_spec ---------------------------------------------------------------------------------------


def test_web_agency_local_audience_needs_a_place_then_runs():
    spec = SearchSpec(country_code="CA", audiences=[
        SpecAudience(id="a", label="Roofing contractors", keywords="roofing contractor", channel="local"),
    ])
    check = check_spec(spec, registry())
    assert not check.runnable and ("places", "needs_place") in codes(check)
    assert "Google Places" in next(issue.message for issue in check.issues if issue.code == "needs_place")

    check = check_spec(spec.model_copy(update={"places": [toronto()]}), registry())
    assert check.runnable and check.issues == []
    assert [(search.source_id, search.query) for search in check.searches] == [
        ("google_places", "roofing contractor in Toronto, Ontario"),
    ]


def test_biddesk_toronto_scope_always_produces_a_query_or_a_named_gap():
    """The saved BidDesk case: Toronto was accepted but no discovery query existed."""
    base = SearchSpec(country_code="CA", places=[toronto()], audiences=[
        SpecAudience(id="gc", label="General contractors", keywords="general contractor", channel="local"),
    ])
    check = check_spec(base, registry())
    assert check.runnable
    assert check.searches[0].query == "general contractor in Toronto, Ontario"

    # Same scope with no search words: blocked, and the issue names the audience.
    blank = base.model_copy(update={"audiences": [base.audiences[0].model_copy(update={"keywords": ""})]})
    check = check_spec(blank, registry())
    assert not check.runnable
    issue = check.issues[0]
    assert (issue.field, issue.code, issue.target_id) == ("audiences", "missing_keywords", "gc")
    assert "General contractors" in issue.message

    # Without local listings connected the gap is named instead of silently dropped.
    check = check_spec(base, registry(places=False))
    assert ("audiences", "no_source_for_channel") in codes(check)


def test_payroll_saas_buyers_outside_local_listings_are_explained():
    spec = SearchSpec(country_code="US", audiences=[
        SpecAudience(id="smb", label="Companies hiring their first HR lead", keywords="hiring HR manager",
                     channel="other"),
        SpecAudience(id="web", label="Software startups", keywords="seed stage software startup", channel="web"),
    ])
    check = check_spec(spec, registry())
    assert not check.runnable
    assert ("audiences", "no_source_for_channel") in codes(check)
    messages = " ".join(issue.message for issue in check.issues)
    assert "Companies hiring their first HR lead" in messages and "public web search" in messages

    # With web search connected the web audience runs nationwide; the other stays explained.
    spec = spec.model_copy(update={"audiences": [spec.audiences[0].model_copy(update={"selected": False}),
                                                 spec.audiences[1]]})
    check = check_spec(spec, registry(web=True))
    assert check.runnable
    assert check.searches[0].source_id == "configured_search"
    assert check.searches[0].query == "seed stage software startup United States"


def test_each_search_term_is_its_own_query():
    assert search_terms("plumber, electrician; roofing contractor, plumber") == [
        "plumber", "electrician", "roofing contractor",
    ]
    assert search_terms("snow removal or landscaping") == ["snow removal", "landscaping"]
    spec = SearchSpec(country_code="CA", places=[toronto()], audiences=[
        SpecAudience(id="t", label="Trades", keywords="plumber, electrician"),
    ])
    check = check_spec(spec, registry())
    assert [(search.term, search.query) for search in check.searches] == [
        ("plumber", "plumber in Toronto, Ontario"), ("electrician", "electrician in Toronto, Ontario"),
    ]


def test_seed_selects_the_most_findable_buyer_type():
    def buyer(label, reach):
        return BuyerType(label=label, keywords="word", channel="local" if reach == "good" else "web", reach=reach)
    suggestions = BuyerSuggestions(buyer_types=[
        buyer("Trainers", "weak"), buyer("Nobody", "none"), buyer("Contractors", "good"),
    ])
    spec = seed_from_suggestions(SearchSpec(), suggestions)
    assert [(audience.label, audience.selected) for audience in spec.audiences] == [
        ("Trainers", False), ("Contractors", True), ("Nobody", False),
    ]


def test_suggest_again_replaces_only_old_long_keyword_lists():
    spec = SearchSpec(audiences=[
        SpecAudience(id="a", label="Skilled trades", keywords="construction contractors plumbing electrical HVAC"),
        SpecAudience(id="b", label="Cleaners", keywords="office cleaning commercial janitorial building services"),
        SpecAudience(id="c", label="Roofers", keywords="roofer, roofing contractor"),
    ])
    suggestions = BuyerSuggestions(buyer_types=[
        BuyerType(label="Skilled Trades", keywords="plumber, electrician", channel="local"),
        BuyerType(label="Roofers", keywords="roofing company", channel="local"),
    ])
    refreshed = refresh_audience_keywords(spec, suggestions)
    assert [audience.keywords for audience in refreshed.audiences] == [
        "plumber, electrician",  # old format, same label: replaced
        "office cleaning commercial janitorial building services",  # no matching suggestion: kept
        "roofer, roofing contractor",  # already separate terms: the user's words are kept
    ]


def test_an_unchecked_nice_to_have_is_ignored_but_an_unchecked_must_have_blocks_the_run():
    spec = SearchSpec(country_code="CA", places=[toronto()], audiences=[
        SpecAudience(id="a", label="Dentists", keywords="dentist"),
    ], signals=[
        SpecSignal(id="s1", label="Unhappy with current booking tool", mode="required"),
        SpecSignal(id="s2", label="Has a website", mode="required", attribute_key="website_status",
                   operator="equals", value="present"),
    ])
    check = check_spec(spec, registry())
    assert [issue.target_id for issue in check.issues if issue.code == "unverifiable_required"] == ["s1"]
    assert {signal.id: signal.verifiable for signal in check.signals} == {"s1": False, "s2": True}

    relaxed = spec.model_copy(update={"signals": [spec.signals[0].model_copy(update={"mode": "preferred"}),
                                                  spec.signals[1]]})
    assert check_spec(relaxed, registry()).runnable


def test_a_search_on_lists_alone_needs_a_source_that_can_look_businesses_up():
    from search_specs.schemas import SpecPublicSource

    spec = SearchSpec(country_code="CA", places=[toronto()], sources=[
        SpecPublicSource(id="awards", name="Awards", url="https://awards.example/list", enabled=True)])
    assert check_spec(spec, registry()).runnable
    none_connected = SourceProviderRegistry.configured(
        google_places_configured=False, search_configured=False, openstreetmap_enabled=True)
    blocked = check_spec(spec, none_connected)
    assert [issue.code for issue in blocked.issues] == ["no_list_lookup"]


def test_unknown_place_and_missing_country_are_field_issues():
    spec = SearchSpec(audiences=[SpecAudience(id="a", label="Dentists", keywords="dentist")])
    assert ("country", "missing_country") in codes(check_spec(spec, registry()))
    bad = SearchSpec(country_code="CA", audiences=spec.audiences,
                     places=[toronto().model_copy(update={"id": "geonames:0"})])
    assert ("places", "unknown_place") in codes(check_spec(bad, registry()))


def test_resolve_place_handles_regions_and_qualified_cities():
    ontario = resolve_place("Ontario", "CA")
    assert ontario is not None and ontario.kind == "region"
    london = resolve_place("London, Ontario", "CA")
    assert london is not None and london.kind == "city" and "Ontario" in london.label
    assert resolve_place("Atlantis", "CA") is None


# --- Suggestions --------------------------------------------------------------------------------------


def test_suggestions_report_reach_from_connected_sources_and_drop_unknown_facts():
    raw = AISuggestions(
        summary="Growing companies that run payroll.",
        buyer_types=[
            AIBuyerType(label="Restaurants with several locations", keywords="restaurant group", channel="local"),
            AIBuyerType(label="Software startups", keywords="software startup", channel="web"),
            AIBuyerType(label="Companies hiring fast", keywords="hiring", channel="other"),
        ],
        signals=[
            AISignal(label="Lists open job postings", evidence_needed="Careers page"),
            AISignal(label="Made-up fact", attribute_key="employee_count_magic", operator="equals", value="5"),
        ],
    )
    result = validate_suggestions(raw, registry())
    assert [(buyer.label, buyer.reach) for buyer in result.buyer_types] == [
        ("Restaurants with several locations", "good"), ("Software startups", "none"), ("Companies hiring fast", "none"),
    ]
    assert all(signal.attribute_key is None and signal.mode == "preferred" for signal in result.signals)


def _product(session, name="BidDesk", description="Bid management software for general contractors"):
    return ProductService(session, workspace_id="workspace:specs").create(
        BasicProductCreate(product_name=name, product_description=description),
    )


class FakeAI:
    def __init__(self, result):
        self.result = result
        self.tasks = []

    def client(self, *_, **__):
        return SimpleNamespace(generate_object=self.generate_object)

    def generate_object(self, *, task, response_model, **_):
        self.tasks.append(task)
        assert isinstance(self.result, response_model)
        return self.result


@pytest.fixture
def engine():
    engine = create_engine("sqlite:///:memory:")
    create_database(engine)
    return engine


def test_first_read_queues_suggestions_and_seeds_the_draft(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        view = read_spec(session, product, reg)
        assert view.suggestions_status == "pending" and view.version == 0
        assert not view.check.runnable
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value))
        assert job is not None
        # A second read doesn't queue another job.
        read_spec(session, product, reg)
        assert len(session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value)).all()) == 1

        ai = FakeAI(AISuggestions(country_code="CA", buyer_types=[
            AIBuyerType(label="General contractors", keywords="general contractor", channel="local"),
            AIBuyerType(label="Electrical subcontractors", keywords="electrical contractor", channel="local"),
        ]))
        generate_suggestions(session, ai, job, reg)
        view = read_spec(session, product, reg)
        assert ai.tasks == ["product_buyer_suggestions"]
        assert view.suggestions_status == "ready" and view.version == 1
        assert [(a.label, a.selected) for a in view.spec.audiences] == [
            ("General contractors", True), ("Electrical subcontractors", False),
        ]
        assert view.spec.country_code == "CA"
        # Only the place is missing, and the issue says so.
        assert [issue.code for issue in view.check.issues] == ["needs_place"]


# --- Saving, refining and running ---------------------------------------------------------------------


def test_save_rejects_stale_versions(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        spec = SearchSpec(country_code="CA", places=[toronto()],
                          audiences=[SpecAudience(id="gc", label="General contractors", keywords="general contractor")])
        view = save_spec(session, product, SearchSpecSave(base_version=0, spec=spec), reg)
        assert view.version == 1 and view.check.runnable
        with pytest.raises(ConflictError):
            save_spec(session, product, SearchSpecSave(base_version=0, spec=spec), reg)


def test_refine_applies_structured_edits_and_resolves_places():
    reg = registry()
    spec = SearchSpec(country_code="CA", audiences=[
        SpecAudience(id="gc", label="General contractors", keywords="general contractor"),
    ], signals=[SpecSignal(id="w", label="Has a website", attribute_key="website_status", operator="equals",
                           value="present")])
    edit = AIRefine(
        reply="Added Ottawa and Narnia, and electricians.",
        add_audiences=[AIBuyerType(label="Electricians", keywords="electrician", channel="local")],
        places=["Ottawa", "Narnia"], required_signals=["Has a working website"], limit=40,
    )
    updated, notes = apply_refine(spec, edit, reg)
    assert [a.label for a in updated.audiences] == ["General contractors", "Electricians"]
    assert [p.label.split(",")[0] for p in updated.places] == ["Ottawa"]
    assert updated.signals[0].mode == "required" and updated.limit == 40
    assert notes == ["I couldn't find Narnia. Choose it from the places list."]


def test_refine_job_updates_the_spec_or_reports_a_conflict(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(country_code="CA", audiences=[
            SpecAudience(id="gc", label="General contractors", keywords="general contractor")])), reg)
        view = request_refine(session, product, 1, "Search Toronto", reg)
        assert view.refine_pending
        with pytest.raises(ConflictError):
            save_spec(session, product, SearchSpecSave(base_version=1, spec=view.spec), reg)
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_REFINE.value))
        generate_refine(session, FakeAI(AIRefine(reply="Searching Toronto now.", places=["Toronto"])), job, reg)
        view = read_spec(session, product, reg, start_suggestions=False)
        assert not view.refine_pending and view.version == 2
        assert view.refine_reply == "Searching Toronto now."
        assert view.check.runnable


def test_run_requires_a_runnable_spec_and_keeps_choices(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        incomplete = SearchSpec(country_code="CA", audiences=[
            SpecAudience(id="gc", label="General contractors", keywords="general contractor")])
        save_spec(session, product, SearchSpecSave(base_version=0, spec=incomplete), reg)
        with pytest.raises(ValidationError, match="Choose at least one city or province"):
            start_spec_search(session, product, SearchSpecRun(base_version=1, request_id="request-0001"), reg)
        row = session.get(ProductSearchSpecModel, product.id)
        assert row.spec["audiences"][0]["label"] == "General contractors"  # Blocked runs keep the choices.

        save_spec(session, product, SearchSpecSave(base_version=1, spec=incomplete.model_copy(update={
            "places": [toronto()],
            "signals": [SpecSignal(id="w", label="Has a website", mode="required", attribute_key="website_status",
                                   operator="equals", value="present"),
                        SpecSignal(id="n", label="Bids on public tenders")],
        })), reg)
        view = start_spec_search(session, product, SearchSpecRun(base_version=2, request_id="request-0002"), reg)
        assert [run.status for run in view.runs] == ["running"]
        run = session.scalar(select(CampaignModel).where(CampaignModel.product_id == product.id))
        inputs = run.source_inputs
        assert inputs["search_spec_version"] == 2 and inputs["buyer_plan_version"] == f"spec:{product.id}:2"
        assert [task["provider_id"] for task in inputs["discovery_tasks"]] == ["google_places"]
        assert inputs["discovery_tasks"][0]["query"] == "general contractor in Toronto, Ontario"
        # "Bids on public tenders" can't be checked, so it takes no part in the run.
        assert [(c["label"], c["required"]) for c in inputs["buyer_criteria"]] == [("Has a working website", True)]
        assert inputs["business_index_contract"]["search_contract"]["all_of"]
        assert session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_RUN.value))

        # Same request id is idempotent; a new one is refused while the first runs.
        start_spec_search(session, product, SearchSpecRun(base_version=2, request_id="request-0002"), reg)
        with pytest.raises(ValidationError, match="already running"):
            start_spec_search(session, product, SearchSpecRun(base_version=2, request_id="request-0003"), reg)


def test_spec_stops_waiting_on_a_dead_ai_job_and_retries_only_when_asked(engine):
    """An older worker failing the job must not leave the screen waiting forever."""
    from job_queue.schemas import JobStatus
    from search_specs.service import request_suggestions

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        assert read_spec(session, product, reg).suggestions_status == "pending"
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value))
        job.status = JobStatus.DEAD_LETTER.value
        job.last_error = "unknown job type: product.search_suggest"
        session.commit()

        view = read_spec(session, product, reg)
        assert view.suggestions_status == "failed"
        assert view.suggestions_error == "ScoutLead couldn't suggest buyers for this product. Try again."
        # Loading again doesn't queue another AI call by itself.
        read_spec(session, product, reg)
        jobs = select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value)
        assert len(session.scalars(jobs).all()) == 1
        # "Suggest again" does.
        assert request_suggestions(session, product, reg).suggestions_status == "pending"
        assert len(session.scalars(jobs).all()) == 2


def test_refine_stops_waiting_on_a_dead_job(engine):
    from job_queue.schemas import JobStatus

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        view = request_refine(session, product, 0, "Search Toronto", reg)
        assert view.refine_pending
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_REFINE.value))
        job.status = JobStatus.FAILED.value
        session.commit()
        view = read_spec(session, product, reg, start_suggestions=False)
        assert not view.refine_pending and view.refine_error
        # The user can edit again straight away.
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(country_code="CA")), reg)


def test_a_past_run_settings_can_be_reused(engine):
    from search_specs.service import restore_run_settings

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        ran = SearchSpec(country_code="CA", places=[toronto()], audiences=[
            SpecAudience(id="gc", label="General contractors", keywords="general contractor")])
        save_spec(session, product, SearchSpecSave(base_version=0, spec=ran), reg)
        view = start_spec_search(session, product, SearchSpecRun(base_version=1, request_id="request-0003"), reg)
        run_id = view.runs[0].id
        save_spec(session, product, SearchSpecSave(base_version=1, spec=ran.model_copy(update={"places": []})), reg)

        with pytest.raises(ConflictError):
            restore_run_settings(session, product, 1, run_id, reg)
        with pytest.raises(ValidationError):
            restore_run_settings(session, product, 2, "missing-run", reg)
        view = restore_run_settings(session, product, 2, run_id, reg)
        assert view.version == 3
        assert [place.label for place in view.spec.places] == [toronto().label]
        assert view.check.runnable


def test_overview_reports_find_leads_runs(engine):
    from territories.metrics import run_performance

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(
            country_code="CA", places=[toronto()],
            audiences=[SpecAudience(id="gc", label="General contractors", keywords="general contractor")],
        )), reg)
        start_spec_search(session, product, SearchSpecRun(base_version=1, request_id="request-0004"), reg)
        rows = run_performance(session, workspace_id=product.workspace_id)
        assert [(row.group_label, row.state, row.lead_count) for row in rows] == [
            ("General contractors", "running", 0),
        ]
        assert rows[0].places == ["Toronto, Ontario"]
        assert run_performance(session, workspace_id="another-workspace") == []


def _finish(session, run, matched):
    run.status = "completed"
    run.source_inputs = {**run.source_inputs, "buyer_progress": {"stage": "finished", "matched": matched}}
    session.flush()


def test_reruns_keep_their_search_name_and_a_different_search_gets_its_own(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        contractors = SearchSpec(country_code="CA", places=[toronto()], audiences=[
            SpecAudience(id="gc", label="General contractors and builders", keywords="general contractor")])
        save_spec(session, product, SearchSpecSave(base_version=0, spec=contractors), reg)

        def run(request_id, version):
            start_spec_search(session, product, SearchSpecRun(base_version=version, request_id=request_id), reg)
            created = session.scalar(select(CampaignModel).where(
                CampaignModel.source_inputs["spec_request_id"].as_string() == request_id))
            _finish(session, created, 1)
            return created

        first = run("request-0101", 1)
        assert first.source_inputs["search_name"] == "General contractors · Toronto"
        assert "folder_id" not in first.source_inputs  # Folders are the user's own; runs aren't filed.
        update_search(session, product, first.source_inputs["search_key"], SearchUpdate(name="GCs"))
        again = run("request-0102", 1)
        assert again.source_inputs["search_key"] == first.source_inputs["search_key"]
        assert again.source_inputs["search_name"] == "GCs"  # A re-run keeps the name the user gave the search.

        # Same buyers and place but a filter: another search, named apart from the first.
        save_spec(session, product, SearchSpecSave(base_version=1, spec=contractors.model_copy(update={"signals": [
            SpecSignal(id="w", label="Has a website", mode="required", attribute_key="website_status",
                       operator="equals", value="present")]})), reg)
        filtered = run("request-0103", 2)
        assert filtered.source_inputs["search_key"] != first.source_inputs["search_key"]
        assert filtered.source_inputs["search_name"] == "General contractors · Toronto"
        save_spec(session, product, SearchSpecSave(base_version=2, spec=contractors.model_copy(update={"signals": [
            SpecSignal(id="b", label="Has a phone", mode="required", attribute_key="website_status",
                       operator="equals", value="missing")]})), reg)
        assert run("request-0104", 3).source_inputs["search_name"] == "General contractors · Toronto · Has no website"


def test_migration_files_existing_runs_into_folders(engine, monkeypatch):
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from db.models import AudienceFolderModel
    from territories.folders import AudienceFolderService
    from territories.schemas import AudienceFolderCreate

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(
            country_code="CA", places=[toronto()],
            audiences=[SpecAudience(id="gc", label="General contractors", keywords="general contractor")],
        )), reg)
        start_spec_search(session, product, SearchSpecRun(base_version=1, request_id="request-0201"), reg)
        run = session.scalar(select(CampaignModel).where(CampaignModel.product_id == product.id))
        _finish(session, run, 4)
        existing = AudienceFolderService(session, workspace_id=product.workspace_id).create(
            AudienceFolderCreate(product_id=product.id, name="general contractors"))
        session.commit()

        migration = import_module("db.migrations.versions.20261218_0118_file_search_runs_in_folders")
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(session.connection())))
        migration.upgrade()
        session.commit()
        session.expire_all()

        run = session.get(CampaignModel, run.id)
        assert run.source_inputs["folder_id"] == existing.id
        assert run.source_inputs["folder_group"] == "general contractors"
        assert session.scalar(select(func.count()).select_from(AudienceFolderModel)) == 1


def test_spec_limit_is_capped_at_forty():
    from search_specs.schemas import MAX_LEADS_PER_RUN, SearchSpec

    assert MAX_LEADS_PER_RUN == 40
    assert SearchSpec(limit=100).limit == 40
    assert SearchSpec(limit=12).limit == 12


def test_refine_cannot_raise_limit_past_the_cap():
    updated, _ = apply_refine(SearchSpec(), AIRefine(reply="More leads.", limit=90), registry())
    assert updated.limit == 40


def test_seed_ranks_by_strength_and_switches_on_only_strong_lists():
    from search_specs.schemas import SpecPublicSource

    def source(name, strength):
        return SpecPublicSource(id=name, name=name, url=f"https://{name}.example/list", strength=strength)
    suggestions = BuyerSuggestions(
        buyer_types=[BuyerType(label="Loose fit", keywords="a", channel="local", reach="good", strength=2),
                     BuyerType(label="Close fit", keywords="b", channel="local", reach="good", strength=5)],
        public_sources=[source("weak", 2), source("award", 5), source("licence", 4), source("tender", 4)],
    )
    spec = seed_from_suggestions(SearchSpec(), suggestions)
    assert [(audience.label, audience.selected) for audience in spec.audiences] == [
        ("Close fit", True), ("Loose fit", False)]
    # The two strongest lists rated 4 or more start on; the rest wait for the user.
    assert [(item.name, item.enabled) for item in spec.sources] == [
        ("award", True), ("licence", True), ("tender", False), ("weak", False)]


def test_suggest_again_adds_new_items_switched_off_and_keeps_the_users_choices():
    from search_specs.schemas import SpecPublicSource
    from search_specs.service import merge_suggestions

    spec = SearchSpec(
        audiences=[SpecAudience(id="mine", label="Mine", keywords="x", selected=False)],
        sources=[SpecPublicSource(id="old", name="Old list", url="https://old.example", enabled=True)],
    )
    suggestions = BuyerSuggestions(
        buyer_types=[BuyerType(label="Mine", keywords="x", channel="local", reach="good", strength=5, why="Fits"),
                     BuyerType(label="New type", keywords="y", channel="local", reach="good", strength=4)],
        public_sources=[SpecPublicSource(id="new", name="New list", url="https://new.example", strength=5)],
    )
    merged = merge_suggestions(spec, suggestions)
    assert [(item.label, item.selected, item.strength) for item in merged.audiences] == [
        ("Mine", False, 5), ("New type", False, 4)]
    assert [(item.name, item.enabled) for item in merged.sources] == [("Old list", True), ("New list", False)]


def test_migration_names_searches_briefly_and_removes_folders_scoutlead_made(engine, monkeypatch):
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from db.models import AudienceFolderModel
    from territories.folders import AudienceFolderService
    from territories.schemas import AudienceFolderCreate

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(
            country_code="CA", places=[toronto()], audiences=[
                SpecAudience(id="fm", label="Facility Maintenance and Snow Removal Services", keywords="snow removal"),
                SpecAudience(id="tc", label="Trade contractors and service providers", keywords="plumber")],
        )), reg)
        from datetime import timedelta

        folders = AudienceFolderService(session, workspace_id=product.workspace_id)
        long_name = "Facility Maintenance and Snow Removal Services + Trade contractors and service providers"
        # Made by the user before any run, and later reused for its name: it must survive.
        reused = folders.create(AudienceFolderCreate(product_id=product.id, name=long_name))
        mine = folders.create(AudienceFolderCreate(product_id=product.id, name="Q1 outreach"))
        group = long_name.casefold()
        runs = []
        for index in range(4):
            start_spec_search(session, product, SearchSpecRun(base_version=1, request_id=f"request-03{index:02d}"), reg)
            runs.append(session.scalar(select(CampaignModel).where(
                CampaignModel.source_inputs["spec_request_id"].as_string() == f"request-03{index:02d}")))
            _finish(session, runs[-1], 1)
        # Made by ScoutLead when it filed the second product's runs: after them, same kind of name.
        other = ProductService(session, workspace_id=product.workspace_id).create(
            BasicProductCreate(product_name="Second product"))
        made = AudienceFolderModel(id="audience_folder_made", workspace_id=product.workspace_id,
                                   product_id=other.id, name=long_name)
        session.add(made)
        session.flush()
        made.created_at = max(run.created_at for run in runs) + timedelta(seconds=1)
        reused.created_at = min(run.created_at for run in runs) - timedelta(days=1)
        for run in runs[2:]:
            run.product_id = other.id
        session.flush()
        for index, (run, folder_id) in enumerate(zip(runs, [reused.id, mine.id, made.id, made.id])):
            # As runs looked before this change: the long name, no key, filed in a folder.
            inputs = {key: value for key, value in run.source_inputs.items() if key not in {"search_key", "search_name"}}
            run.name = "Facility Maintenance and Snow Removal Services · Trade contractors and service providers" + (
                f" {index}" if index else "")
            run.source_inputs = {**inputs, "folder_id": folder_id, "folder_group": group}
        session.commit()

        migration = import_module("db.migrations.versions.20261222_0119_search_names_and_own_folders")
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(session.connection())))
        migration.upgrade()
        session.commit()
        session.expire_all()

        migrated = [session.get(CampaignModel, run.id).source_inputs for run in runs]
        assert {inputs["search_name"] for inputs in migrated} == {"Facility Maintenance, Trade contractors · Toronto"}
        assert len({inputs["search_key"] for inputs in migrated[:2]}) == 1  # Re-runs of one search.
        assert [inputs.get("folder_id") for inputs in migrated] == [reused.id, mine.id, None, None]
        # Only the folder ScoutLead made is gone; the user's folders stay, even the one with ScoutLead's name.
        assert sorted(folder.id for folder in session.scalars(select(AudienceFolderModel))) == sorted([reused.id, mine.id])


def test_suggest_again_skips_repeats_drops_dead_lists_and_switches_on_strong_lists_when_none_are_on():
    from search_specs.schemas import SpecPublicSource
    from search_specs.service import merge_suggestions

    spec = SearchSpec(
        audiences=[
            SpecAudience(id="trades", label="Trade contractors and service providers",
                         keywords="plumber, electrician, HVAC contractor"),
            SpecAudience(id="aid", label="First aid and CPR training providers",
                         keywords="first aid trainer, CPR instructor, safety training company"),
        ],
        sources=[SpecPublicSource(id="dead", name="Old tenders", url="https://retired.example/tenders", enabled=False),
                 SpecPublicSource(id="kept", name="Kept list", url="https://kept.example", enabled=False)],
    )
    suggestions = BuyerSuggestions(
        buyer_types=[
            BuyerType(label="Tradespeople and service contractors", keywords="electrician, plumber, renovation contractor",
                      channel="local", reach="good", strength=4),
            BuyerType(label="Training and education contractors",
                      keywords="first aid training, instructor services, vocational training",
                      channel="local", reach="good", strength=4),
            BuyerType(label="Security guard companies", keywords="security guard service", channel="local",
                      reach="good", strength=3),
        ],
        public_sources=[
            SpecPublicSource(id="awards", name="Contract awards", url="https://awards.example/list", strength=5),
            SpecPublicSource(id="same-site", name="Kept again", url="https://www.kept.example/other", strength=5),
            SpecPublicSource(id="weak", name="Weak list", url="https://weak.example", strength=2),
        ],
    )
    merged = merge_suggestions(spec, suggestions, dead_urls=frozenset({"https://retired.example/tenders"}))
    # Same kinds under other words stay out; a new kind comes in switched off.
    assert [(item.label, item.selected) for item in merged.audiences] == [
        ("Trade contractors and service providers", True), ("First aid and CPR training providers", True),
        ("Security guard companies", False)]
    # The dead list goes, a second list from a site already there stays out, and with no list on,
    # the strong new list starts on.
    assert [(item.name, item.enabled) for item in merged.sources] == [
        ("Kept list", False), ("Contract awards", True), ("Weak list", False)]


def test_suggestions_keep_only_lists_whose_site_answers(engine):
    from search_specs.assistant import AIPublicSource

    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value))
        ai = FakeAI(AISuggestions(country_code="CA", buyer_types=[
            AIBuyerType(label="General contractors", keywords="general contractor", channel="local"),
        ], public_sources=[
            AIPublicSource(name="Real awards", url="https://real.example/awards", strength=5),
            AIPublicSource(name="Made-up list", url="https://made-up.example/list", strength=5),
        ]))
        checked = []

        def answers(url):
            checked.append(url)
            return "real" in url
        generate_suggestions(session, ai, job, reg, url_answers=answers)
        view = read_spec(session, product, reg)
        assert sorted(checked) == ["https://made-up.example/list", "https://real.example/awards"]
        assert [item.name for item in view.suggestions.public_sources] == ["Real awards"]
        assert [item.name for item in view.spec.sources] == ["Real awards"]


def test_a_long_phrase_is_split_into_search_terms_once_by_the_ai(engine):
    from search_specs.assistant import AITermRewrite

    reg = registry(web=True)
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value))
        generate_suggestions(session, FakeAI(AISuggestions(country_code="CA", buyer_types=[
            AIBuyerType(label="General contractors", keywords="general contractor", channel="local")])), job, reg)
        view = read_spec(session, product, reg)
        long_phrase = SpecAudience(id="shops", label="E-commerce retailers", channel="web",
                                   keywords="online shops boutiques fashion home decor product sellers")
        save_spec(session, product, SearchSpecSave(base_version=view.version, spec=view.spec.model_copy(
            update={"audiences": [*view.spec.audiences, long_phrase]})), reg)

        # Opening the search asks once for terms; the AI sees which item to split.
        read_spec(session, product, reg)
        jobs = session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value).order_by(QueueJobModel.created_at)).all()
        assert len(jobs) == 2
        contexts = []

        class Capturing(FakeAI):
            def generate_object(self, *, context, **kwargs):
                contexts.append(context)
                return super().generate_object(**kwargs)
        ai = Capturing(AISuggestions(country_code="CA", rewrite_terms=[
            AITermRewrite(id="shops", keywords="online boutique, home decor store, clothing store")]))
        generate_suggestions(session, ai, jobs[-1], reg)
        assert contexts[0]["long_search_terms"] == [{
            "id": "shops", "label": "E-commerce retailers",
            "keywords": "online shops boutiques fashion home decor product sellers"}]
        view = read_spec(session, product, reg)
        shops = next(audience for audience in view.spec.audiences if audience.id == "shops")
        assert shops.keywords == "online boutique, home decor store, clothing store"
        assert len(session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value)).all()) == 2


def test_a_lone_industry_word_is_not_used_as_a_search_term():
    raw = AISuggestions(buyer_types=[
        AIBuyerType(label="Online shops", keywords="online clothing store, fashion, boutique", channel="web"),
        AIBuyerType(label="Fashion", keywords="fashion, retail", channel="web"),
    ])
    suggestions = validate_suggestions(raw, registry(web=True))
    assert [(item.label, item.keywords) for item in suggestions.buyer_types] == [
        ("Online shops", "online clothing store, boutique")]


def test_an_ai_rewrite_never_replaces_keywords_the_user_changed_meanwhile():
    suggestions = BuyerSuggestions(rewritten_terms={"shops": "online boutique, gift shop"})
    sent = {"shops": "online shops boutiques fashion home decor product sellers"}
    unchanged = SearchSpec(audiences=[SpecAudience(id="shops", label="Shops", keywords=sent["shops"])])
    edited = SearchSpec(audiences=[SpecAudience(
        id="shops", label="Shops", keywords="handmade jewellery makers and small craft studios")])
    assert refresh_audience_keywords(unchanged, suggestions, sent=sent).audiences[0].keywords == \
        "online boutique, gift shop"
    assert refresh_audience_keywords(edited, suggestions, sent=sent).audiences[0].keywords == \
        "handmade jewellery makers and small craft studios"
    # Nor by a suggestion with the same name from that same answer.
    same_name = BuyerSuggestions(buyer_types=[BuyerType(label="Shops", keywords="gift shop", channel="web")])
    assert refresh_audience_keywords(edited, same_name, sent=sent).audiences[0].keywords == \
        "handmade jewellery makers and small craft studios"
    assert refresh_audience_keywords(edited, same_name, sent={}).audiences[0].keywords == \
        "handmade jewellery makers and small craft studios"
    assert refresh_audience_keywords(unchanged, same_name, sent=sent).audiences[0].keywords == "gift shop"


def test_the_ai_is_asked_only_once_even_when_it_leaves_a_phrase_as_it_was(engine):
    reg = registry(web=True)
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value))
        generate_suggestions(session, FakeAI(AISuggestions(country_code="CA")), job, reg)
        save_spec(session, product, SearchSpecSave(base_version=read_spec(session, product, reg).version,
                                                   spec=SearchSpec(country_code="CA", audiences=[SpecAudience(
            id="shops", label="Shops", channel="web",
            keywords="online shops boutiques fashion home decor product sellers")])), reg)
        read_spec(session, product, reg)
        jobs = session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value).order_by(QueueJobModel.created_at)).all()
        generate_suggestions(session, FakeAI(AISuggestions(country_code="CA")), jobs[-1], reg)
        read_spec(session, product, reg)
        assert len(session.scalars(select(QueueJobModel).where(
            QueueJobModel.type == JobType.PRODUCT_SEARCH_SUGGEST.value)).all()) == 2


def test_refine_reply_says_what_changed_when_part_of_the_request_was_dropped(engine):
    reg = registry()
    with Session(engine, expire_on_commit=False) as session:
        product = _product(session)
        read_spec(session, product, reg)
        save_spec(session, product, SearchSpecSave(base_version=0, spec=SearchSpec(country_code="CA", audiences=[
            SpecAudience(id="gc", label="General contractors", keywords="general contractor")])), reg)
        request_refine(session, product, 1, "Only businesses that won government contracts", reg)
        job = session.scalar(select(QueueJobModel).where(QueueJobModel.type == JobType.PRODUCT_SEARCH_REFINE.value))
        edit = AIRefine(reply="Added a required signal: businesses must have won government contracts.",
                        add_signals=[AISignal(label="Won government contracts")],
                        required_signals=["Won government contracts"])
        generate_refine(session, FakeAI(edit), job, reg)
        view = read_spec(session, product, reg, start_suggestions=False)
        assert view.refine_reply == ("I didn't change the search. ScoutLead can't check “Won government contracts” "
                                     "with the connected sources, so I didn't add it.")


def test_list_url_check_refuses_private_addresses():
    from shared.public_content import public_url_answers

    assert not public_url_answers("http://127.0.0.1/list")
    assert not public_url_answers("ftp://example.com/list")


def test_change_summary_names_what_was_switched_off_or_removed():
    from search_specs.assistant import describe_changes

    before = SearchSpec(
        audiences=[SpecAudience(id="gc", label="General contractors", keywords="general contractor"),
                   SpecAudience(id="el", label="Electricians", keywords="electrician")],
        signals=[SpecSignal(id="w", label="Has a website", attribute_key="website_status", operator="equals",
                            value="present")],
    )
    after = before.model_copy(update={
        "audiences": [before.audiences[0], before.audiences[1].model_copy(update={"selected": False})],
        "signals": [],
    })
    assert describe_changes(before, after) == "I switched off Electricians; removed the filter Has a working website."
    keywords_only = before.model_copy(update={
        "audiences": [before.audiences[0].model_copy(update={"keywords": "builder"}), before.audiences[1]]})
    assert describe_changes(before, keywords_only) == "I updated the search."
    assert describe_changes(before, before) == "I didn't change the search."


def test_an_ai_answer_with_one_item_too_many_or_a_plain_true_still_parses():
    # Production failed whole suggestion jobs on six buyer types and on value: true.
    buyer = {"label": "General contractors", "keywords": "general contractor", "channel": "local"}
    raw = AISuggestions.model_validate({
        "buyer_types": [buyer] * 6,
        "signals": [{"label": "Has a website", "value": True}, {"label": "Rating", "value": 4.5}],
    })
    assert len(raw.buyer_types) == 5
    assert [signal.value for signal in raw.signals] == ["true", "4.5"]
    assert AISuggestions.model_json_schema()["properties"]["buyer_types"]["maxItems"] == 5
    assert len(AIRefine.model_validate({"reply": "Done.", "places": ["Toronto"] * 7}).places) == 5


def test_filters_are_named_after_what_they_check_and_only_the_strongest_start_on():
    raw = AISuggestions(signals=[
        AISignal(label="Business shows contact info but no booking link", attribute_key="public_phone_present",
                 operator="equals", value="true", strength=2),
        AISignal(label="Business lacks online booking system", attribute_key="online_booking_present",
                 operator="equals", value="false", strength=5),
        AISignal(label="Has no way to book online", attribute_key="online_booking_present",
                 operator="equals", value="false", strength=5),
        AISignal(label="Business has high online engagement", attribute_key="google_review_count",
                 operator="greater_than", value="50", strength=2),
        AISignal(label="Business is newly opened", attribute_key="domain_age_days",
                 operator="less_than", value="365", strength=4),
        AISignal(label="Has no working site", attribute_key="website_status", operator="in",
                 value=None, strength=1),
    ])
    suggestions = validate_suggestions(raw, registry())
    # The name says what is checked; two suggestions that check the same thing are one filter.
    assert [signal.label for signal in suggestions.signals] == [
        "Phone number on its website", "No online booking", "More than 50 Google reviews",
        "Website domain under 1 year old",
    ]
    seeded = seed_from_suggestions(SearchSpec(), suggestions)
    assert [(signal.label, signal.enabled) for signal in seeded.signals] == [
        ("No online booking", True), ("Website domain under 1 year old", True),
        ("Phone number on its website", False), ("More than 50 Google reviews", False),
    ]


def test_saved_filters_get_their_checked_name_and_keep_their_id():
    signal = SpecSignal(id="kept", label="Business shows contact info but no booking link",
                        attribute_key="public_phone_present", operator="equals", value=True)
    assert (signal.id, signal.label) == ("kept", "Phone number on its website")
    status = SpecSignal(id="s", label="x", attribute_key="website_status", operator="in",
                        value=["missing", "not_listed", "unavailable", "parked"])
    assert status.label == "No working website"
    note = SpecSignal(id="n", label="Lists open job postings")
    assert note.label == "Lists open job postings"


def test_a_filter_that_checks_the_same_thing_is_never_added_twice():
    reg = registry()
    saved = SpecSignal(id="old-id", label="No scheduling widget", attribute_key="online_booking_present",
                       operator="equals", value=False)
    assert saved.label == "No online booking" and saved.id == "old-id"
    spec = SearchSpec(country_code="CA", audiences=[SpecAudience(id="gc", label="Salons", keywords="hair salon")],
                      signals=[saved])
    edit = AIRefine(reply="Added it.", add_signals=[AISignal(
        label="Has no way to book online", attribute_key="online_booking_present", operator="equals", value="false")])
    updated, _ = apply_refine(spec, edit, reg)
    assert [signal.id for signal in updated.signals] == ["old-id"]


def test_saving_merges_filters_that_check_the_same_thing_and_keeps_the_one_switched_on():
    from search_specs.service import _normalized

    off = SpecSignal(id="a", label="x", attribute_key="online_booking_present", operator="equals", value=False,
                     enabled=False)
    on = SpecSignal(id="b", label="y", attribute_key="online_booking_present", operator="equals", value=False)
    note = SpecSignal(id="c", label="Lists open job postings")
    spec = _normalized(SearchSpec(signals=[off, on, note]))
    assert [(signal.id, signal.enabled) for signal in spec.signals] == [("b", True), ("c", True)]


def test_saving_keeps_an_exclude_and_a_nice_to_have_on_the_same_check_apart():
    from search_specs.service import _normalized

    prefer = SpecSignal(id="p", label="x", attribute_key="website_branch_page", operator="equals", value=True)
    exclude = SpecSignal(id="e", label="y", mode="excluded", attribute_key="website_branch_page",
                         operator="equals", value=True)
    spec = _normalized(SearchSpec(signals=[prefer, exclude]))
    assert [(signal.id, signal.mode) for signal in spec.signals] == [("p", "preferred"), ("e", "excluded")]
