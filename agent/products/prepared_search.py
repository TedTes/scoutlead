from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from business_index.contracts import compile_fact_predicate, search_contract_hash
from business_index.repository import BusinessIndexRepository
from business_index.schemas import FactPredicate, OpportunityType, SearchContract
from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignCreate, CampaignStatus
from db.models import CampaignModel, LeadModel, ProductModel, QueueJobModel
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from products.discovery_policy import validate_google_places_query
from products.schemas import ProductRead
from products.search_planning import (
    BuyerSearchProposal, ProposedQuery, discovery_queries, needs_geography, search_chat_jobs, search_plan_content,
    search_plan_jobs, usable_geography,
)
from shared.errors import ValidationError
from source_providers.catalog import GOOGLE_PLACES_PROVIDER_ID, OPENSTREETMAP_PROVIDER_ID
from source_providers.registry import SourceProviderRegistry
from source_requests.compiler import SourceRequestCompiler
from source_requests.schemas import SearchCriterionMode, SourceRequestCreate, SourceRequestIntent, SourceTask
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
    progress: PreparedSearchProgress | None = None
    resume_at: str | None = None
    refinement: str | None = None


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
    unavailable_filters: list[str] = Field(default_factory=list)
    criteria: list[PreparedCriterionRead] = Field(default_factory=list)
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


def _criteria(proposal: BuyerSearchProposal):
    # IDs belong to the version, so repeated or missing semantic labels cannot
    # cause one checkbox to enforce a different criterion.
    for index, criterion in enumerate(proposal.criteria):
        yield str(index + 1), criterion, compile_fact_predicate(criterion)


def _unavailable_filters(proposal: BuyerSearchProposal, prompt: str | None) -> list[str]:
    if not prompt:
        return []
    return [criterion.description for _, criterion, predicate in _criteria(proposal)
            if predicate is None and criterion.mode != SearchCriterionMode.ALTERNATIVE]


def _search_proposal(version: QueueJobModel, content: QueueJobModel) -> BuyerSearchProposal:
    proposal = BuyerSearchProposal.model_validate(content.payload["proposal"])
    if "starter_location" in version.payload:
        proposal.geography = version.payload["starter_location"]
    return proposal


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
    if content.status == JobStatus.COMPLETED.value and "proposal" not in content.payload and content.payload.get("assistant_reply"):
        return PreparedSearchRead(status="clarifying", version_id=latest.id, prompt=prompt, latest_run=latest_run)
    if content.status != JobStatus.COMPLETED.value or "proposal" not in content.payload:
        return PreparedSearchRead(
            status="pending" if content.status in {JobStatus.QUEUED.value, JobStatus.RUNNING.value} else "failed",
            version_id=latest.id, prompt=prompt, latest_run=latest_run,
        )
    proposal = _search_proposal(latest, content)
    queries = discovery_queries(proposal, registry)
    unavailable = _unavailable_filters(proposal, prompt)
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
    return PreparedSearchRead(
        status="ready" if queries and not unavailable else "blocked", version_id=latest.id, target=proposal.target,
        prompt=prompt or proposal.target,
        geography=geography, requires_geography=needs_geography(queries, registry) and not geography,
        geography_assumed=bool(geography and proposal.geography_assumed),
        result_limit=proposal.result_limit, audience_options=proposal.audience_options,
        sources=[provider.label for query in queries if (provider := registry.provider(query.provider_id))],
        google_requests_today=google_today, google_requests_month=google_month, provider_costs=costs,
        unavailable_filters=unavailable,
        criteria=[PreparedCriterionRead(id=key, label=criterion.description, effect=criterion.mode,
                                      evidence_needed=criterion.evidence_requirement, verifiable=predicate is not None)
                  for key, criterion, predicate in _criteria(proposal)],
        latest_run=latest_run,
    )


def _read_run(session: Session, run: CampaignModel) -> PreparedRunRead:
    report = PreparedRunRead.model_validate(run)
    inputs = run.source_inputs or {}
    report.version_id = inputs.get("buyer_plan_version")
    report.geography = (inputs.get("search_intent") or {}).get("location") or None
    report.result_limit = run.max_leads
    report.enforced_criteria = [item["id"] for item in inputs.get("buyer_criteria", []) if item.get("required")]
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
    if _unavailable_filters(proposal, version.payload.get("search_prompt")):
        raise ValidationError("Revise the search prompt to remove filters the connected sources cannot verify.")
    proposed_queries = discovery_queries(proposal, registry)
    if not proposed_queries:
        raise ValidationError("The proposed sources are unavailable.")
    if proposal.geography_assumed and not request.geography:
        raise ValidationError("Confirm the suggested location before running.")
    geography = request.geography or usable_geography(proposal.geography, proposed_queries)
    geography = usable_geography(geography, proposed_queries) or ""
    if not geography and needs_geography(proposed_queries, registry):
        raise ValidationError("Choose a city or region for this search.")

    criteria = list(_criteria(proposal))
    selected = set(request.enforced_criteria)
    enforceable = {key for key, criterion, predicate in criteria
                   if predicate is not None and criterion.mode != SearchCriterionMode.ALTERNATIVE}
    if selected - enforceable:
        raise ValidationError("A required criterion cannot be verified with the available evidence.")
    all_of: list[FactPredicate] = []
    none_of: list[FactPredicate] = []
    for key, criterion, predicate in criteria:
        if key in selected and predicate is not None:
            (none_of if criterion.mode == SearchCriterionMode.EXCLUDED else all_of).append(predicate)
    contract = SearchContract(all_of=tuple(all_of), none_of=tuple(none_of), prefer_website_gaps=False)
    intent, tasks = _compile_queries(product, proposal, proposed_queries, geography, request.result_limit, registry)
    scope = geography or {"CA": "Canada", "US": "United States"}.get(proposal.country_code, "")
    segment = BusinessIndexRepository(session).resolve_or_create_segment(
        business_category=intent.business_category, market_label=scope,
        source_plan=[], target_business_count=request.result_limit,
        record_demand=False, schedule_refresh=False, commit=False,
    )

    repository = CampaignRepository(session, workspace_id=product.workspace_id)
    run = repository.create(CampaignCreate(
        product_id=product.id, name=proposal.target[:230], source_input=intent.search_query,
        source_inputs={
            "buyer_plan_version": version.id, "buyer_search_request": request.request_id,
            **({"search_chat_id": chat_id} if chat_id else {}),
            "buyer_search_prompt": version.payload.get("search_prompt") or proposal.target,
            "buyer_progress": {"stage": "queued", "found": 0, "checked": 0, "matched": 0},
            "search_intent": intent.model_dump(mode="json"),
            "discovery_tasks": [task.model_dump(mode="json") for task in tasks],
            "search_contract_hash": search_contract_hash(intent, contract),
            "business_index_segment_id": segment.id,
            "business_index_contract": {"opportunity_type": OpportunityType.ANY.value, "search_contract": contract.as_dict()},
            "buyer_criteria": [{"id": key, "label": criterion.description, "evidence_needed": criterion.evidence_requirement,
                                "effect": criterion.mode.value, "required": key in selected,
                                "predicate": predicate.as_dict() if predicate is not None else None}
                               for key, criterion, predicate in criteria],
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
        else:
            tasks.extend(compiler.compile_apify_source(
                request=inputs, product=product_data, source_config=registry.config(proposed.provider_id), intent=intent,
            ).tasks)
    if base_intent is None or not tasks:
        raise ValidationError("The proposed sources could not prepare a request.")
    return base_intent, tasks
