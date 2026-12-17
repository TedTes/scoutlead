from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from itertools import product as combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from business_index.contracts import compile_fact_predicate, search_contract_hash
from business_index.repository import BusinessIndexRepository
from business_index.schemas import FactOperator, FactPredicate, OpportunityType, SearchContract
from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignCreate, CampaignStatus
from db.models import CampaignModel, LeadModel, ProductModel, QueueJobModel
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from products.discovery_policy import validate_google_places_query
from products.schemas import ProductRead
from products.search_planning import (
    BuyerSearchProposal, ProposedQuery, SearchScopeQuestion, SearchScopeRating, SearchScopeSelection, SuggestedSearchSource, discovery_queries,
    needs_geography, scope_audiences, scope_offers, search_chat_jobs, search_plan_content,
    search_plan_jobs, usable_geography,
)
from shared.errors import ValidationError
from shared.utils import utcnow
from source_providers.catalog import CONFIGURED_SEARCH_PROVIDER_ID, GOOGLE_PLACES_PROVIDER_ID, OPENSTREETMAP_PROVIDER_ID
from source_providers.registry import SourceProviderRegistry
from source_requests.compiler import SourceRequestCompiler
from source_requests.schemas import SearchCriterionMode, SourceRequestCreate, SourceRequestIntent, SourceTask
from territories.location_catalog import cities
from tools.google_places_budget import GooglePlacesRequestBudget


DISMISSAL_REFINEMENTS = {
    "Wrong business type": "Narrow the search to a different business type.",
    "Outside my market": "Narrow the geographic area.",
    "Weak buying signal": "Require clearer evidence of a buying need.",
}


class PreparedCriterionRead(BaseModel):
    id: str
    label: str
    effect: SearchCriterionMode
    evidence_needed: str
    verifiable: bool


class UnavailableRequirementRead(BaseModel):
    id: str
    label: str
    evidence_needed: str
    excluded: bool = False


class SearchScopeChoiceRead(BaseModel):
    id: str
    label: str
    evidence: str | None = None
    requires_market: bool = False
    offers_google_rating: bool = False
    has_source: bool = True


class SearchScopeRead(BaseModel):
    offers: list[SearchScopeChoiceRead]
    audiences: list[SearchScopeChoiceRead]
    show_market: bool
    requires_market: bool
    rating: SearchScopeRating | None = None
    questions: list[SearchScopeQuestion] = Field(default_factory=list)
    market_kind: Literal["city", "region"] = "city"
    selection: SearchScopeSelection


class PreparedSearchProgress(BaseModel):
    stage: Literal["queued", "finding", "checking", "finished"]
    found: int = 0
    checked: int = 0
    matched: int = 0
    already_seen: int = 0
    unverified: int = 0


class PreparedRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: CampaignStatus
    version_id: str | None = None
    geography: str | None = None
    result_limit: int | None = None
    enforced_criteria: list[str] = Field(default_factory=list)
    released_requirements: list[str] = Field(default_factory=list)
    scope: SearchScopeSelection | None = None
    progress: PreparedSearchProgress | None = None
    resume_at: str | None = None
    refinement: str | None = None
    source_failures: int = 0


class PreparedSearchRead(BaseModel):
    status: Literal["not_requested", "pending", "failed", "ready", "blocked", "clarifying"]
    version_id: str | None = None
    prompt: str | None = None
    target: str | None = None
    geography: str | None = None
    requires_geography: bool = False
    geography_assumed: bool = False
    result_limit: int = 25
    audience_options: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    google_requests_today: int | None = None
    google_requests_month: int | None = None
    provider_costs: list[str] = Field(default_factory=list)
    suggested_sources: list[SuggestedSearchSource] = Field(default_factory=list)
    unavailable_filters: list[str] = Field(default_factory=list)
    unavailable_requirements: list[UnavailableRequirementRead] = Field(default_factory=list)
    can_run_with_scope_changes: bool = False
    criteria: list[PreparedCriterionRead] = Field(default_factory=list)
    scope: SearchScopeRead | None = None
    latest_run: PreparedRunRead | None = None


class PrepareSearchPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    prompt: str = Field(min_length=3, max_length=1500)
    previous_version_id: str | None = Field(default=None, min_length=1, max_length=64)


class RunPreparedSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    version_id: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=1, max_length=64)
    geography: str | None = Field(default=None, min_length=1, max_length=120)
    result_limit: int = Field(default=25, ge=1, le=100)
    enforced_criteria: list[str] = Field(default_factory=list, max_length=12)
    released_requirements: list[str] = Field(default_factory=list, max_length=12)
    scope: SearchScopeSelection | None = None


def _criteria(proposal: BuyerSearchProposal, registry: SourceProviderRegistry):
    # IDs belong to the version, so repeated or missing semantic labels cannot
    # cause one checkbox to enforce a different criterion.
    for index, criterion in enumerate(proposal.criteria):
        yield str(index + 1), criterion, compile_fact_predicate(criterion, registry)


def _unavailable_requirements(
    proposal: BuyerSearchProposal, prompt: str | None, registry: SourceProviderRegistry, *, scoped: bool,
) -> list[UnavailableRequirementRead]:
    if not prompt and not scoped:
        return []
    return [UnavailableRequirementRead(
                id=key, label=criterion.description, evidence_needed=criterion.evidence_requirement,
                excluded=criterion.mode == SearchCriterionMode.EXCLUDED,
            ) for key, criterion, predicate in _criteria(proposal, registry)
            if predicate is None and criterion.mode != SearchCriterionMode.ALTERNATIVE]


def _search_proposal(version: QueueJobModel, content: QueueJobModel) -> BuyerSearchProposal:
    proposal = BuyerSearchProposal.model_validate(content.payload["proposal"])
    if "starter_location" in version.payload:
        proposal.geography = version.payload["starter_location"]
    return proposal


def _clarification_proposal(product: ProductModel, content: QueueJobModel) -> BuyerSearchProposal:
    if draft := content.payload.get("draft_proposal"):
        proposal = BuyerSearchProposal.model_validate(draft)
        if proposal.geography_assumed:
            proposal.geography = None
            proposal.geography_assumed = False
        if not proposal.scope_questions:
            proposal.scope_questions = [SearchScopeQuestion(field="market", question="Which market should we search?")]
        return proposal
    return BuyerSearchProposal(
        target=product.product_name, scope_questions=[
            SearchScopeQuestion(field="context", question=content.payload["assistant_reply"][:180]),
        ],
    )


def _is_scoped(version: QueueJobModel, proposal: BuyerSearchProposal) -> bool:
    return (
        "starter_scope" in version.payload or bool(
            proposal.scope_offers or proposal.scope_audiences or proposal.scope_rating or proposal.scope_questions
        )
    )


def _scope_rating(proposal: BuyerSearchProposal, queries: list[ProposedQuery]) -> SearchScopeRating | None:
    return proposal.scope_rating if any(query.provider_id == GOOGLE_PLACES_PROVIDER_ID for query in queries) else None


def _needs_text_answer(question: SearchScopeQuestion, proposal: BuyerSearchProposal, registry: SourceProviderRegistry) -> bool:
    return (
        question.field == "context"
        or (question.field == "audience" and not scope_audiences(proposal, registry, include_unavailable=True))
        or (question.field == "offer" and not scope_offers(proposal, registry))
    )


def _scope_read(
    version: QueueJobModel, proposal: BuyerSearchProposal, queries: list[ProposedQuery], registry: SourceProviderRegistry,
) -> SearchScopeRead | None:
    if not _is_scoped(version, proposal):
        return None
    offers = scope_offers(proposal, registry)
    audiences = scope_audiences(proposal, registry, include_unavailable=True)
    sourced_audiences = [key for key, audience in audiences.items() if audience.queries]
    saved = SearchScopeSelection.model_validate(version.payload.get("starter_scope") or {})
    questions = list({question.field: question for question in proposal.scope_questions}.values())
    asks_market = any(question.field == "market" for question in questions)
    rating = _scope_rating(proposal, queries)
    if rating is None or saved.rating_direction != rating.direction:
        saved.rating = None
        saved.rating_direction = None
    selection = saved.model_copy(update={
        "offer_ids": [key for key in saved.offer_ids if key in offers] or list(offers)[:1],
        "audience_ids": [key for key in saved.audience_ids if key in audiences]
        or (sourced_audiences or list(audiences))[:1],
        "country_code": saved.country_code or proposal.country_code,
        "city_ids": [] if proposal.scope_market_kind == "region" else saved.city_ids,
    })
    return SearchScopeRead(
        offers=[SearchScopeChoiceRead(id=key, label=offer.label, evidence=offer.condition.description)
                for key, offer in offers.items()],
        audiences=[SearchScopeChoiceRead(
            id=key, label=audience.label, requires_market=asks_market or needs_geography(audience.queries, registry),
            offers_google_rating=_scope_rating(proposal, audience.queries) is not None,
            has_source=bool(audience.queries),
        ) for key, audience in audiences.items()],
        show_market=bool(
            proposal.geography or selection.city_ids or asks_market or needs_geography(queries, registry)
        ),
        requires_market=asks_market or needs_geography(queries, registry), rating=rating, selection=selection,
        questions=questions, market_kind=proposal.scope_market_kind or "city",
    )


def _selected_cities(scope: SearchScopeSelection) -> list[dict]:
    if not scope.city_ids:
        return []
    available = {city["id"]: city for city in cities(scope.country_code)} if scope.country_code else {}
    if set(scope.city_ids) - available.keys():
        raise ValidationError("Choose cities from the selected country.")
    return [available[key] for key in dict.fromkeys(scope.city_ids)]


def _validate_scope(
    proposal: BuyerSearchProposal, scope: SearchScopeSelection, registry: SourceProviderRegistry, *, running: bool,
) -> dict:
    offers = scope_offers(proposal, registry)
    audiences = scope_audiences(proposal, registry, include_unavailable=not running)
    if set(scope.offer_ids) - offers.keys() or set(scope.audience_ids) - audiences.keys():
        raise ValidationError("A selected search option is unavailable. Review the current search scope.")
    if running and ((offers and not scope.offer_ids) or (audiences and not scope.audience_ids)):
        raise ValidationError("Select at least one option from each search group.")
    selected_audiences = [audiences[key] for key in dict.fromkeys(scope.audience_ids)]
    queries = [query for audience in selected_audiences for query in audience.queries] if selected_audiences else (
        discovery_queries(proposal, registry) + [query for audience in audiences.values() for query in audience.queries]
    )
    rating = _scope_rating(proposal, queries)
    if scope.rating is not None and (rating is None or scope.rating_direction != rating.direction):
        raise ValidationError("The selected sources cannot apply this Google rating filter.")
    return {
        "selection": scope.model_dump(mode="json"),
        "offers": [offers[key].label for key in dict.fromkeys(scope.offer_ids)],
        "audiences": [audience.label for audience in selected_audiences],
        "markets": [city["label"] for city in _selected_cities(scope)],
        "needs_discovery_plan": not queries and not proposal.suggested_sources and not _unavailable_requirements(
            proposal, None, registry, scoped=True,
        ),
        "needs_text_answers": any(
            _needs_text_answer(question, proposal, registry) for question in proposal.scope_questions
        ),
    }


def search_scope_context(
    session: Session, product: ProductModel, version_id: str, scope: SearchScopeSelection,
    registry: SourceProviderRegistry, *, chat_id: str | None = None,
) -> dict:
    jobs = search_plan_jobs(product).where(QueueJobModel.id == version_id)
    if chat_id:
        jobs = jobs.where(QueueJobModel.payload["search_chat_id"].as_string() == chat_id)
    version = session.scalar(jobs)
    content = search_plan_content(session, version) if version is not None else None
    if content is None or content.status != JobStatus.COMPLETED.value:
        raise ValidationError("This search scope is unavailable.")
    if "proposal" in content.payload:
        proposal = _search_proposal(version, content)
    elif chat_id and content.payload.get("assistant_reply"):
        proposal = _clarification_proposal(product, content)
    else:
        raise ValidationError("This search scope is unavailable.")
    return _validate_scope(proposal, scope, registry, running=False)


def read_prepared_search(
    session: Session, product: ProductModel, registry: SourceProviderRegistry,
    *, version_id: str | None = None, run_id: str | None = None, chat_id: str | None = None,
    google_budget: GooglePlacesRequestBudget | None = None,
) -> PreparedSearchRead:
    runs = select(CampaignModel).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["buyer_plan_version"].as_string().is_not(None),
    )
    if run_id:
        runs = runs.where(CampaignModel.id == run_id)
    if chat_id:
        runs = runs.where(CampaignModel.source_inputs["search_chat_id"].as_string() == chat_id)
    run = session.scalar(runs.order_by(CampaignModel.created_at.desc()).limit(1))
    latest_run = _read_run(session, run) if run is not None else None
    if run_id and latest_run is not None:
        version_id = latest_run.version_id
    jobs = search_plan_jobs(product)
    if chat_id:
        jobs = jobs.where(QueueJobModel.payload["search_chat_id"].as_string() == chat_id)
    elif not version_id:
        jobs = jobs.where(QueueJobModel.payload["search_chat_id"].as_string().is_(None))
    if version_id:
        jobs = jobs.where(QueueJobModel.id == version_id)
    latest = session.scalar(jobs.limit(1))
    if latest is None:
        prompt = (run.source_inputs or {}).get("buyer_search_prompt") if run_id and run is not None else None
        return PreparedSearchRead(status="not_requested", prompt=prompt, latest_run=latest_run)
    content = search_plan_content(session, latest)
    prompt = latest.payload.get("search_prompt")
    clarification = content.status == JobStatus.COMPLETED.value and (
        "proposal" not in content.payload and bool(content.payload.get("assistant_reply"))
    )
    if clarification and prompt and not content.payload.get("draft_proposal") and "?" not in content.payload["assistant_reply"]:
        return PreparedSearchRead(status="clarifying", version_id=latest.id, prompt=prompt, latest_run=latest_run)
    if not clarification and (content.status != JobStatus.COMPLETED.value or "proposal" not in content.payload):
        return PreparedSearchRead(
            status="pending" if content.status in {JobStatus.QUEUED.value, JobStatus.RUNNING.value} else "failed",
            version_id=latest.id, prompt=prompt, latest_run=latest_run,
        )
    proposal = _clarification_proposal(product, content) if clarification else _search_proposal(latest, content)
    audiences = scope_audiences(proposal, registry)
    queries = [query for audience in audiences.values() for query in audience.queries] if proposal.scope_audiences else (
        discovery_queries(proposal, registry)
    )
    queries = list({query.provider_id: query for query in queries}.values())
    scope = _scope_read(latest, proposal, queries, registry)
    requirements = _unavailable_requirements(proposal, prompt, registry, scoped=scope is not None)
    unavailable = []
    if proposal.scope_offers and not scope_offers(proposal, registry):
        unavailable.extend(offer.condition.description for offer in proposal.scope_offers)
    geography = usable_geography(proposal.geography, queries)
    google_today, google_month = (None, None)
    if (google_budget and (latest_run is None or latest_run.status != CampaignStatus.EXPANDING)
            and any(query.provider_id == GOOGLE_PLACES_PROVIDER_ID for query in queries)):
        google_today, google_month = google_budget.remaining()
    costs = []
    for query in queries:
        provider = registry.provider(query.provider_id)
        if provider and provider.adapter_kind == "apify_actor":
            cap = registry.config(provider.id).get("max_charge_usd")
            costs.append(f"{provider.label} · up to US${cap:g}" if isinstance(cap, (int, float))
                         else f"{provider.label} · usage-based pricing")
    needs_details = bool(scope and scope.questions and (
        not queries or any(_needs_text_answer(question, proposal, registry) for question in scope.questions)
    ))
    return PreparedSearchRead(
        status="clarifying" if clarification or needs_details else
        "ready" if queries and not unavailable and not requirements else "blocked",
        version_id=latest.id, target=proposal.target,
        prompt=prompt or proposal.target,
        geography=geography, requires_geography=needs_geography(queries, registry) and not geography,
        geography_assumed=bool(geography and proposal.geography_assumed),
        result_limit=proposal.result_limit, audience_options=proposal.audience_options,
        sources=[provider.label for query in queries if (provider := registry.provider(query.provider_id))],
        google_requests_today=google_today, google_requests_month=google_month, provider_costs=costs,
        suggested_sources=proposal.suggested_sources if not queries or requirements else [],
        unavailable_filters=[requirement.label for requirement in requirements] + unavailable,
        unavailable_requirements=requirements,
        can_run_with_scope_changes=bool(queries and not clarification and not needs_details and not unavailable and requirements),
        criteria=[PreparedCriterionRead(id=key, label=criterion.description, effect=criterion.mode,
                                      evidence_needed=criterion.evidence_requirement, verifiable=predicate is not None)
                  for key, criterion, predicate in _criteria(proposal, registry)],
        scope=scope,
        latest_run=latest_run,
    )


def _read_run(session: Session, run: CampaignModel) -> PreparedRunRead:
    report = PreparedRunRead.model_validate(run)
    inputs = run.source_inputs or {}
    report.source_failures = int(inputs.get("source_failures") or 0)
    report.version_id = inputs.get("buyer_plan_version")
    report.geography = (inputs.get("search_intent") or {}).get("location") or None
    report.result_limit = run.max_leads
    report.enforced_criteria = [item["id"] for item in inputs.get("buyer_criteria", []) if item.get("required")]
    report.released_requirements = inputs.get("released_requirements", [])
    if inputs.get("search_scope") is not None:
        report.scope = SearchScopeSelection.model_validate(inputs["search_scope"])
    if progress := inputs.get("buyer_progress"):
        report.progress = PreparedSearchProgress.model_validate(progress)
    if run.status == CampaignStatus.EXPANDING.value:
        job = session.scalar(select(QueueJobModel).where(
            QueueJobModel.parent_run_id == run.id,
            QueueJobModel.type == JobType.PRODUCT_SEARCH_RUN.value,
            QueueJobModel.status == JobStatus.QUEUED.value,
        ))
        if job and job.last_error and job.last_error.startswith("Google Places"):
            report.resume_at = job.run_after.isoformat()
    if report.progress and report.progress.matched >= 3:
        reason = session.scalar(select(LeadModel.review_note).where(
            LeadModel.campaign_id == run.id,
            LeadModel.review_status == "not_fit",
            LeadModel.review_note.in_(DISMISSAL_REFINEMENTS),
        ).group_by(LeadModel.review_note).having(func.count() >= 3)
            .order_by(func.count().desc(), LeadModel.review_note).limit(1))
        report.refinement = DISMISSAL_REFINEMENTS.get(reason)
    return report


def start_prepared_search(
    session: Session, product: ProductModel, request: RunPreparedSearch, registry: SourceProviderRegistry,
) -> PreparedRunRead:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot run searches.")
    existing = session.scalar(select(CampaignModel).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["buyer_search_request"].as_string() == request.request_id,
    ))
    if existing is not None:
        return _read_run(session, existing)
    active_run = session.scalar(select(CampaignModel.id).where(
        CampaignModel.product_id == product.id,
        CampaignModel.status == CampaignStatus.EXPANDING.value,
        CampaignModel.source_inputs["buyer_plan_version"].as_string().is_not(None),
    ).limit(1))
    if active_run is not None:
        raise ValidationError("A search is already running for this product.")

    version = session.scalar(search_plan_jobs(product).where(
        QueueJobModel.id == request.version_id, QueueJobModel.status == JobStatus.COMPLETED.value,
    ))
    content = search_plan_content(session, version) if version is not None else None
    if content is None or content.status != JobStatus.COMPLETED.value or "proposal" not in content.payload:
        raise ValidationError("This search plan is unavailable.")
    chat_id = version.payload.get("search_chat_id")
    if chat_id:
        latest = session.scalar(search_chat_jobs(product.id, chat_id).order_by(
            QueueJobModel.created_at.desc(), QueueJobModel.id.desc(),
        ).limit(1))
        if latest is None or latest.id != version.id:
            raise ValidationError("Review the latest chat reply before running this search.")
    proposal = _search_proposal(version, content)
    scoped = _is_scoped(version, proposal)
    if any(_needs_text_answer(question, proposal, registry) for question in proposal.scope_questions):
        raise ValidationError("Complete the missing search details before running.")
    unavailable = {
        requirement.id for requirement in _unavailable_requirements(
            proposal, version.payload.get("search_prompt"), registry, scoped=scoped,
        )
    }
    released = set(request.released_requirements)
    if released - unavailable:
        raise ValidationError("An unavailable requirement has changed. Review the current search scope.")
    if unavailable - released:
        raise ValidationError("The connected sources cannot verify all selected requirements.")
    proposed_queries = discovery_queries(proposal, registry)
    audiences = scope_audiences(proposal, registry)
    offers = scope_offers(proposal, registry)
    if (not proposed_queries and not audiences) or (proposal.scope_offers and not offers) or (
        proposal.scope_audiences and not audiences
    ):
        raise ValidationError("The proposed sources are unavailable.")
    if request.scope is not None and not scoped:
        raise ValidationError("This search version has no editable scope.")
    scope = request.scope
    if scoped and scope is None:
        available = [query for audience in audiences.values() for query in audience.queries] or proposed_queries
        scope = _scope_read(version, proposal, available, registry).selection
    scope_context = _validate_scope(proposal, scope, registry, running=True) if scope else {}
    selected_audiences = [audiences[key] for key in dict.fromkeys(scope.audience_ids)] if scope else []
    selected_offers = [offers[key] for key in dict.fromkeys(scope.offer_ids)] if scope else []
    searches = [(audience.category, audience.queries) for audience in selected_audiences] or [
        (proposal.category, proposed_queries),
    ]
    selected_queries = [query for _, queries in searches for query in queries]
    markets = scope_context.get("markets", [])
    if proposal.geography_assumed and not request.geography and not markets:
        raise ValidationError("Confirm the suggested location before running.")
    geography = usable_geography(request.geography or proposal.geography, selected_queries) or ""
    if not markets and not geography and (
        needs_geography(selected_queries, registry) or any(question.field == "market" for question in proposal.scope_questions)
    ):
        raise ValidationError("Choose a city or region for this search.")

    criteria = list(_criteria(proposal, registry))
    selected = set(request.enforced_criteria)
    enforceable = {key for key, _, predicate in criteria if predicate is not None}
    if selected - enforceable:
        raise ValidationError("A required criterion cannot be verified with the available evidence.")
    all_of: list[FactPredicate] = []
    none_of: list[FactPredicate] = []
    for key, criterion, predicate in criteria:
        if key in selected and predicate is not None:
            (none_of if criterion.mode == SearchCriterionMode.EXCLUDED else all_of).append(predicate)
    alternative_filters = [(offer, compile_fact_predicate(offer.condition, registry)) for offer in selected_offers]
    rating_predicate = None
    if scope and scope.rating is not None:
        rating_predicate = FactPredicate(
            "google_rating",
            FactOperator.GREATER_THAN_OR_EQUAL if scope.rating_direction == "minimum" else FactOperator.LESS_THAN_OR_EQUAL,
            scope.rating,
        )
        all_of.append(rating_predicate)
    contract = SearchContract(
        all_of=tuple(all_of), none_of=tuple(none_of),
        any_of=tuple(predicate for _, predicate in alternative_filters if predicate is not None),
        prefer_website_gaps=False,
    )
    places = markets or [geography]
    intents = []
    tasks = []
    for (category, queries), place in combinations(searches, places):
        intent, compiled = _compile_queries(
            product, proposal.model_copy(update={
                "category": category, "country_code": scope.country_code if scope and markets else proposal.country_code,
            }), queries, place, request.result_limit, registry,
        )
        intents.append(intent)
        tasks.extend(compiled)
    market_label = " · ".join(sorted(filter(None, places))) or {"CA": "Canada", "US": "United States"}.get(
        proposal.country_code, "",
    )
    intent = intents[0].model_copy(update={
        "location": market_label, "included_subcategories": [audience.category for audience in selected_audiences],
    })
    category_label = " · ".join(sorted(audience.category for audience in selected_audiences)) or intent.business_category
    segment = BusinessIndexRepository(session).resolve_or_create_segment(
        business_category=category_label[:120], market_label=market_label[:240],
        source_plan=[], target_business_count=request.result_limit,
        record_demand=False, schedule_refresh=False, commit=False,
    )

    findings = [{"id": key, "label": criterion.description, "evidence_needed": criterion.evidence_requirement,
                 "effect": criterion.mode.value, "required": key in selected,
                 "predicate": predicate.as_dict() if predicate is not None else None}
                for key, criterion, predicate in criteria if key not in released]
    findings.extend({
        "id": f"offer-{index}", "label": offer.condition.description,
        "evidence_needed": offer.condition.evidence_requirement, "effect": "alternative", "required": False,
        "predicate": predicate.as_dict(),
    } for index, (offer, predicate) in enumerate(alternative_filters) if predicate is not None)
    if rating_predicate is not None:
        findings.append({
            "id": "rating", "label": f"Google rating {scope.rating_direction} {scope.rating:g}",
            "evidence_needed": "Google business listing rating", "effect": "required", "required": False,
            "predicate": rating_predicate.as_dict(),
        })
    contract_key = search_contract_hash(intent, contract)
    route_inputs = [
        task.model_dump(mode="json", exclude={"max_results", "budget_limit"}) for task in tasks
    ]
    search_key = hashlib.sha256(json.dumps([contract_key, route_inputs], sort_keys=True).encode()).hexdigest()
    previous_run = session.scalar(select(CampaignModel).where(
        CampaignModel.product_id == product.id, CampaignModel.status == CampaignStatus.COMPLETED.value,
        CampaignModel.source_inputs["buyer_source_scope"].as_string() == search_key,
        CampaignModel.completed_at >= utcnow() - timedelta(days=1),
    ).order_by(CampaignModel.completed_at.desc(), CampaignModel.id.desc()).limit(1))
    overflow = (previous_run.source_inputs or {}).get("retained_overflow", []) if previous_run else []
    repository = CampaignRepository(session, workspace_id=product.workspace_id)
    run = repository.create(CampaignCreate(
        product_id=product.id, name=(category_label if selected_audiences else proposal.target)[:230],
        source_input=intent.search_query,
        source_inputs={
            "buyer_plan_version": version.id, "buyer_search_request": request.request_id,
            **({"search_chat_id": chat_id} if chat_id else {}),
            "buyer_search_prompt": version.payload.get("search_prompt") or proposal.target,
            "buyer_progress": {"stage": "queued", "found": 0, "checked": 0, "matched": 0},
            "search_intent": intent.model_dump(mode="json"),
            "released_requirements": sorted(released),
            **({"search_scope": scope.model_dump(mode="json")} if scope else {}),
            "discovery_tasks": [task.model_dump(mode="json") for task in tasks],
            "search_contract_hash": contract_key, "buyer_source_scope": search_key,
            **({"retained_overflow": overflow} if overflow else {}),
            "business_index_segment_id": segment.id,
            "business_index_contract": {"opportunity_type": OpportunityType.ANY.value, "search_contract": contract.as_dict()},
            "buyer_criteria": findings,
        },
        max_leads=request.result_limit, channels=["manual"],
    ), commit=False)
    repository.update_status(run.id, CampaignStatus.EXPANDING, commit=False)
    QueueRepository(session).enqueue(
        JobType.PRODUCT_SEARCH_RUN, {"campaign_id": run.id}, parent_run_id=run.id,
        max_attempts=1, commit=False,
    )
    session.commit()
    return _read_run(session, run)


def _compile_queries(
    product: ProductModel,
    proposal: BuyerSearchProposal,
    queries: list[ProposedQuery],
    geography: str,
    limit: int,
    registry: SourceProviderRegistry,
) -> tuple[SourceRequestIntent, list[SourceTask]]:
    compiler = SourceRequestCompiler(registry)
    product_data = ProductRead.model_validate(product).model_copy(update={"target_geography": ""})
    base_intent = None
    tasks: list[SourceTask] = []
    for proposed in queries:
        provider = registry.provider(proposed.provider_id)
        if not provider or not provider.enabled or (
            proposal.country_code and provider.country_codes and proposal.country_code not in provider.country_codes
        ):
            continue
        query = proposed.query
        if proposal.geography and proposal.geography.casefold() != geography.casefold():
            query = re.sub(re.escape(proposal.geography), lambda _: geography, query, flags=re.I)
        query = query.replace("{geography}", geography)
        if geography and geography.casefold() not in query.casefold():
            query = f"{query.strip()} {geography}"
        if "{" in query or "}" in query:
            raise ValidationError("A proposed source query contains an unresolved input.")
        intent = SourceRequestIntent(
            business_category=proposal.category or proposed.query.replace("{geography}", "").strip()[:120],
            location=geography, country=proposal.country_code or "", search_query=query.strip(),
            rationale=proposal.target,
        )
        base_intent = base_intent or intent
        inputs = SourceRequestCreate(product_id=product.id, prompt=query.strip(), source=proposed.provider_id,
                                     max_results=limit, apply_product_defaults=False)
        if proposed.provider_id == GOOGLE_PLACES_PROVIDER_ID:
            validate_google_places_query(intent.search_query)
            tasks.extend(compiler.compile_google_places(
                request=inputs, product=product_data, intent=intent, use_search_query=True,
            ).tasks)
        elif proposed.provider_id == OPENSTREETMAP_PROVIDER_ID:
            tasks.append(SourceTask(
                provider_id=proposed.provider_id, query=intent.search_query, max_results=min(limit, 25),
                reason="Find businesses for the proposed buyer profile.",
                input={"business_category": intent.business_category, "location": geography},
            ))
        elif proposed.provider_id == CONFIGURED_SEARCH_PROVIDER_ID or provider.adapter_kind == "structured_dataset":
            dataset = registry.config(provider.id).get("dataset")
            filters = proposed.filter_values()
            if dataset is not None and not dataset.validate_filters(filters):
                raise ValidationError("One or more filters do not match the configured dataset.")
            tasks.append(SourceTask(
                provider_id=provider.id, query=intent.search_query, max_results=min(limit, 20),
                stage=provider.stage, priority=provider.priority,
                reason="Find businesses for the proposed buyer profile.",
                input={
                    "business_category": intent.business_category, "location": geography,
                    "country": proposal.country_code or "", "filters": filters,
                    **({"verified_businesses": True} if dataset is None else {
                        "terms": proposed.terms or ("" if filters else proposed.query.replace("{geography}", "").strip()),
                    }),
                },
            ))
        elif provider.adapter_kind == "apify_actor":
            tasks.extend(compiler.compile_apify_source(
                request=inputs, product=product_data, source_config=registry.config(proposed.provider_id), intent=intent,
            ).tasks)
    if base_intent is None or not tasks:
        raise ValidationError("The proposed sources could not prepare a request.")
    return base_intent, tasks
