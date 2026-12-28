"""Read, save, suggest, refine and run a product's search spec."""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from business_index.contracts import search_contract_hash
from business_index.repository import BusinessIndexRepository
from business_index.schemas import OpportunityType, SearchContract
from campaigns.repository import CampaignRepository
from campaigns.schemas import CampaignCreate, CampaignStatus
from db.models import AudienceFolderModel, CampaignModel, ProductModel, ProductSearchSpecModel, QueueJobModel
from job_queue.repository import QueueRepository
from job_queue.schemas import JobStatus, JobType
from products.discovery_policy import validate_google_places_query
from products.schemas import ProductRead
from business_index.public_lists import source_criteria
from search_specs.check import (
    COUNTRY_NAMES, check_spec, is_long_keyword_list, place_query_label, same_check, signal_predicate,
)
from search_specs.naming import distinguishing_filter, search_key, search_name
from search_specs.schemas import (
    BuyerSuggestions, BuyerType, PlannedSearch, SearchSpec, SearchSpecRead, SearchSpecRun, SearchSpecSave, SearchUpdate,
    SpecAudience,
    SpecRunRead,
)
from shared.errors import ConflictError, NotFoundError, ValidationError
from source_providers.catalog import CONFIGURED_SEARCH_PROVIDER_ID, GOOGLE_PLACES_PROVIDER_ID, OPENSTREETMAP_PROVIDER_ID
from source_providers.registry import SourceProviderRegistry
from source_requests.compiler import SourceRequestCompiler
from source_requests.schemas import SourceRequestCreate, SourceRequestIntent, SourceTask

RUN_MARKER = "search_spec_version"


def product_inputs(product: ProductModel) -> dict:
    try:
        link = urlsplit(product.source_url or "")
    except ValueError:
        link = urlsplit("")
    url = (link._replace(query="", fragment="").geturl()
           if link.scheme in {"http", "https"} and link.hostname and link.username is None else None)
    return {"name": product.product_name, "description": product.product_description, "link": url}


def inputs_fingerprint(product: ProductModel) -> str:
    return hashlib.sha256(json.dumps(product_inputs(product), sort_keys=True).encode()).hexdigest()[:32]


def stable_id(text: str) -> str:
    return hashlib.sha256(" ".join(text.casefold().split()).encode()).hexdigest()[:12]


def get_spec_row(session: Session, product: ProductModel, *, lock: bool = False) -> ProductSearchSpecModel:
    query = select(ProductSearchSpecModel).where(ProductSearchSpecModel.product_id == product.id)
    if lock:
        query = query.with_for_update()
    row = session.scalar(query)
    if row is None:
        row = ProductSearchSpecModel(
            product_id=product.id, workspace_id=product.workspace_id, version=0,
            spec=SearchSpec().model_dump(mode="json"), suggestions_status="none", refine_status="none",
        )
        session.add(row)
        session.flush()
    return row


SUGGESTIONS_FAILED = "ScoutLead couldn't suggest buyers for this product. Try again."
REFINE_FAILED = "ScoutLead couldn't apply that change. Edit the search directly or try again."
FINISHED_JOB_STATUSES = {JobStatus.COMPLETED.value, JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value}


def ensure_suggestions(session: Session, product: ProductModel, row: ProductSearchSpecModel, *, force: bool = False) -> None:
    """Queue buyer suggestions when there are none for the product's current details.

    A failure is only retried when the user asks (force), so a persistent error
    can't turn every page load into another AI call.
    """
    fingerprint = inputs_fingerprint(product)
    if row.suggestions_status == "pending" and row.suggestions_fingerprint == fingerprint:
        return
    if not force and row.suggestions_fingerprint == fingerprint and row.suggestions_status in {"ready", "failed"}:
        return
    job = QueueRepository(session).enqueue(
        JobType.PRODUCT_SEARCH_SUGGEST, {"product_id": product.id, "input_fingerprint": fingerprint},
        parent_run_id=product.id, max_attempts=2, commit=False,
    )
    row.suggestions_status = "pending"
    row.suggestions_error = None
    row.suggestions_job_id = job.id
    row.suggestions_fingerprint = fingerprint


def _finished_job(session: Session, job_id: str | None) -> tuple[bool, str | None]:
    """Whether a job the spec is waiting on can no longer report back, and its public error."""
    job = session.get(QueueJobModel, job_id) if job_id else None
    if job is None:
        return True, None
    return job.status in FINISHED_JOB_STATUSES, (job.payload or {}).get("public_error")


def recover_stuck_jobs(session: Session, row: ProductSearchSpecModel) -> None:
    """Stop waiting on AI jobs that ended without updating the spec (e.g. an older worker failed them)."""
    if row.suggestions_status == "pending":
        finished, error = _finished_job(session, row.suggestions_job_id)
        if finished:
            row.suggestions_status = "failed"
            row.suggestions_error = error or SUGGESTIONS_FAILED
    if row.refine_status == "pending":
        finished, error = _finished_job(session, row.refine_job_id)
        if finished:
            row.refine_status = "failed"
            row.refine_reply = error or REFINE_FAILED


def _needs_term_rewrite(row: ProductSearchSpecModel) -> bool:
    """A business type still on one long phrase searches badly: ask the AI once to split it into terms."""
    if row.suggestions_status != "ready" or row.version == 0:
        return False
    asked = set((row.suggestions or {}).get("rewrite_requested") or [])
    return any(
        audience.get("id") and audience["id"] not in asked
        and is_long_keyword_list(str(audience.get("keywords") or ""))
        for audience in (row.spec or {}).get("audiences") or []
    )


def read_spec(
    session: Session, product: ProductModel, registry: SourceProviderRegistry, *, start_suggestions: bool = True,
) -> SearchSpecRead:
    row = get_spec_row(session, product)
    recover_stuck_jobs(session, row)
    if start_suggestions and not product.archived_at:
        ensure_suggestions(session, product, row, force=_needs_term_rewrite(row))
    session.commit()
    spec = SearchSpec.model_validate(row.spec)
    suggestions = BuyerSuggestions.model_validate(row.suggestions) if row.suggestions else None
    status = row.suggestions_status if row.suggestions_status in {"none", "pending", "ready", "failed"} else "none"
    return SearchSpecRead(
        product_id=product.id, version=row.version, spec=spec, check=check_spec(spec, registry),
        suggestions_status=status, suggestions=suggestions, suggestions_error=row.suggestions_error,
        refine_reply=row.refine_reply,
        refine_pending=row.refine_status == "pending",
        refine_error=row.refine_reply if row.refine_status == "failed" else None,
        runs=list_runs(session, product),
    )


def save_spec(
    session: Session, product: ProductModel, request: SearchSpecSave, registry: SourceProviderRegistry,
) -> SearchSpecRead:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot change their search.")
    row = get_spec_row(session, product, lock=True)
    if row.version != request.base_version:
        raise ConflictError("This search changed in another window. Reload it before saving.")
    recover_stuck_jobs(session, row)
    if row.refine_status == "pending":
        raise ConflictError("Wait for ScoutLead to finish the requested change.")
    row.spec = _normalized(request.spec).model_dump(mode="json")
    row.version += 1
    row.refine_reply = None
    session.commit()
    return read_spec(session, product, registry, start_suggestions=False)


def _normalized(spec: SearchSpec) -> SearchSpec:
    seen: set[str] = set()
    audiences = []
    for audience in spec.audiences:
        key = audience.label.casefold()
        if key in seen:
            continue
        seen.add(key)
        audiences.append(audience.model_copy(update={"keywords": " ".join(audience.keywords.split())}))
    places = list({place.id: place for place in spec.places}.values())
    # Two filters that check the same thing the same way (same mode) are one row. The one switched on stays,
    # since it is the one that applies; between two alike, the first. A "Nice to have" and an "Exclude" on
    # the same check are different rules, so both stay in view.
    signals: list = []
    position: dict[tuple, int] = {}
    for signal in spec.signals:
        check = same_check(signal)
        check = check and (*check, signal.mode)
        if check is None:
            signals.append(signal)
        elif check not in position:
            position[check] = len(signals)
            signals.append(signal)
        elif signal.enabled and not signals[position[check]].enabled:
            signals[position[check]] = signal
    return spec.model_copy(update={"audiences": audiences, "places": places, "signals": signals})


def request_suggestions(session: Session, product: ProductModel, registry: SourceProviderRegistry) -> SearchSpecRead:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot suggest buyers.")
    row = get_spec_row(session, product, lock=True)
    recover_stuck_jobs(session, row)
    if row.suggestions_status != "pending":
        ensure_suggestions(session, product, row, force=True)
    session.commit()
    return read_spec(session, product, registry, start_suggestions=False)


def request_refine(
    session: Session, product: ProductModel, base_version: int, message: str, registry: SourceProviderRegistry,
) -> SearchSpecRead:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot change their search.")
    row = get_spec_row(session, product, lock=True)
    recover_stuck_jobs(session, row)
    if row.version != base_version:
        raise ConflictError("This search changed in another window. Reload it first.")
    if row.refine_status == "pending":
        raise ConflictError("Wait for ScoutLead to finish the previous change.")
    job = QueueRepository(session).enqueue(
        JobType.PRODUCT_SEARCH_REFINE,
        {"product_id": product.id, "base_version": row.version, "message": message},
        parent_run_id=product.id, max_attempts=1, commit=False,
    )
    row.refine_status = "pending"
    row.refine_job_id = job.id
    row.refine_reply = None
    session.commit()
    return read_spec(session, product, registry, start_suggestions=False)


# Lists the AI rates at least this strong start switched on, at most this many.
AUTO_LIST_STRENGTH = 4
AUTO_LISTS = 2
AUTO_SIGNAL_STRENGTH = 4
# Results one map or web search returns for a single request.
FULL_PAGE = 20
AUTO_SIGNALS = 2


def _strength(item) -> int:
    return item.strength or 3


def _audience_from(buyer: BuyerType, *, selected: bool) -> SpecAudience:
    return SpecAudience(
        id=stable_id(buyer.label), label=buyer.label, keywords=buyer.keywords, channel=buyer.channel,
        selected=selected, why=buyer.why, strength=buyer.strength, short=buyer.short,
    )


def seed_from_suggestions(spec: SearchSpec, suggestions: BuyerSuggestions) -> SearchSpec:
    """First draft, most reliable first: the strongest findable buyer type and the strongest lists switched on."""
    buyers = sorted(suggestions.buyer_types, key=lambda buyer: (buyer.reach == "none", -_strength(buyer)))[:5]
    findable = [buyer for buyer in buyers if buyer.reach != "none"]
    best = min(findable, key=lambda buyer: (buyer.reach != "good", -_strength(buyer)), default=None)
    audiences = [_audience_from(buyer, selected=buyer is best) for buyer in buyers]
    # Strongest first; only the one or two that directly show the need start switched on.
    ranked = sorted(suggestions.signals, key=lambda signal: -_strength(signal))
    signals = [signal.model_copy(update={
        "mode": "preferred", "enabled": index < AUTO_SIGNALS and _strength(signal) >= AUTO_SIGNAL_STRENGTH,
    }) for index, signal in enumerate(ranked)]
    second = suggestions.evidence_second if suggestions.evidence_second != suggestions.evidence_main else None
    lists = sorted(suggestions.public_sources, key=lambda source: -_strength(source))
    sources = spec.sources or [
        source.model_copy(update={"enabled": index < AUTO_LISTS and _strength(source) >= AUTO_LIST_STRENGTH})
        for index, source in enumerate(lists)
    ]
    return spec.model_copy(update={
        "audiences": audiences, "signals": signals,
        "country_code": spec.country_code or suggestions.country_code,
        "evidence_main": spec.evidence_main or suggestions.evidence_main,
        "evidence_second": spec.evidence_second or second,
        "sources": sources,
    })


# Words that say nothing about which kind of business it is, so they don't make two buyer types alike.
_GENERIC_WORDS = {
    "and", "or", "of", "the", "for", "a", "an", "in", "service", "services", "provider", "providers",
    "company", "companies", "firm", "firms", "business", "businesses", "contractor", "contractors",
    "small", "local", "agency", "agencies",
}


def _stem(word: str) -> str:
    """'trainers' and 'training' both become 'train', so wording changes don't hide a repeat."""
    for ending in ("ing", "ers", "er", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _kind_words(label: str, keywords: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", f"{label} {keywords}".casefold())
    return {_stem(word) for word in words if word not in _GENERIC_WORDS}


def same_kind(label: str, keywords: str, other_label: str, other_keywords: str) -> bool:
    """Whether a suggested buyer type repeats one already in the search under other words.

    'Tradespeople and service contractors' (electrician, plumber, renovation contractor) repeats
    'Trade contractors and service providers' (plumber, electrician, HVAC contractor).
    """
    if label.casefold() == other_label.casefold():
        return True
    terms = {term.strip().casefold() for term in keywords.split(",") if term.strip()}
    if terms & {term.strip().casefold() for term in other_keywords.split(",") if term.strip()}:
        return True
    mine, theirs = _kind_words(label, keywords), _kind_words(other_label, other_keywords)
    return bool(mine) and len(mine & theirs) / len(mine) >= 0.6


def list_host(url: str) -> str:
    return (urlsplit(url).hostname or "").casefold().removeprefix("www.")


def merge_suggestions(spec: SearchSpec, suggestions: BuyerSuggestions, *, dead_urls: frozenset[str] = frozenset()) -> SearchSpec:
    """Suggest again on a search the user already shaped: keep their items, add new ones switched off.

    Items already in the search take the new rating and reason; nothing the user switched on or off changes.
    New buyer types that repeat one already there under other words are left out, and so are lists from a
    site already in the search. Lists that are switched off and whose site no longer answers are removed.
    When no list is switched on yet, the strongest new lists start on, as in a first draft.
    """
    by_label = {buyer.label.casefold(): buyer for buyer in suggestions.buyer_types}
    audiences = [
        audience.model_copy(update={"strength": buyer.strength, "why": audience.why or buyer.why,
                                    "short": audience.short or buyer.short})
        if (buyer := by_label.get(audience.label.casefold())) else audience
        for audience in spec.audiences
    ]
    for buyer in sorted(suggestions.buyer_types, key=lambda item: -_strength(item)):
        if len(audiences) >= 8:
            break
        if not any(same_kind(buyer.label, buyer.keywords, item.label, item.keywords) for item in audiences):
            audiences.append(_audience_from(buyer, selected=False))
    by_url = {source.url: source for source in suggestions.public_sources}
    sources = [
        source.model_copy(update={"strength": found.strength}) if (found := by_url.get(source.url)) else source
        for source in spec.sources
        if source.enabled or source.url not in dead_urls
    ]
    any_on = any(source.enabled for source in sources)
    hosts = {list_host(source.url) for source in sources}
    switched_on = 0
    for source in sorted(suggestions.public_sources, key=lambda item: -_strength(item)):
        if len(sources) >= 6:
            break
        if list_host(source.url) in hosts or source.url in dead_urls:
            continue
        enable = not any_on and switched_on < AUTO_LISTS and _strength(source) >= AUTO_LIST_STRENGTH
        switched_on += enable
        sources.append(source.model_copy(update={"enabled": enable}))
        hosts.add(list_host(source.url))
    return spec.model_copy(update={
        "audiences": audiences, "sources": sources,
        "evidence_main": spec.evidence_main or suggestions.evidence_main,
    })


# --- Runs -----------------------------------------------------------------------------------------


def _run_status(run: CampaignModel) -> str:
    progress = (run.source_inputs or {}).get("buyer_progress") or {}
    if run.status == CampaignStatus.COMPLETED.value:
        return "completed" if progress.get("matched") else "no_matches"
    if run.status == CampaignStatus.FAILED.value:
        return "failed"
    if run.status == CampaignStatus.PAUSED.value:
        return "stopped"
    return "running"


def list_runs(session: Session, product: ProductModel, limit: int = 30) -> list[SpecRunRead]:
    runs = session.scalars(select(CampaignModel).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs[RUN_MARKER].as_string().is_not(None),
    ).order_by(CampaignModel.created_at.desc(), CampaignModel.id.desc()).limit(limit))
    rows = []
    for run in runs:
        inputs = run.source_inputs or {}
        progress = inputs.get("buyer_progress") or {}
        rows.append(SpecRunRead(
            id=run.id, name=run.name, status=_run_status(run), created_at=run.created_at,
            found=int(progress.get("found") or 0), checked=int(progress.get("checked") or 0),
            matched=int(progress.get("matched") or 0), places=inputs.get("search_places") or [],
        ))
    return rows


def run_search_name(name: str | None, inputs: dict | None) -> str:
    """The search a run belongs to is named once; runs themselves keep unique names."""
    return str((inputs or {}).get("search_name") or name or "Search")


def _search_name(session: Session, product: ProductModel, spec: dict, places: list[str], key: str) -> str:
    """A re-run keeps its search's name, including one the user gave it; a new search gets a short name,
    told apart from another search's name by a filter, or a number."""
    runs = session.execute(select(CampaignModel.name, CampaignModel.source_inputs).where(
        CampaignModel.product_id == product.id, CampaignModel.source_inputs[RUN_MARKER].as_string().is_not(None),
    ).order_by(CampaignModel.created_at.desc())).all()
    others = set()
    for name, inputs in runs:
        if (inputs or {}).get("search_key") == key:
            return run_search_name(name, inputs)
        others.add(run_search_name(name, inputs).casefold())
    name = search_name(spec, places)
    if name.casefold() in others and (extra := distinguishing_filter(spec)):
        name = f"{name} · {extra}"[:230]
    base, number = name, 2
    while name.casefold() in others:
        name, number = f"{base} ({number})", number + 1
    return name


def update_search(session: Session, product: ProductModel, key: str, update: SearchUpdate) -> int:
    """Rename a search or file it in one of the user's folders: every run of it changes together."""
    folder_id = None
    if "folder_id" in update.model_fields_set and update.folder_id:
        from territories.folders import AudienceFolderService

        folder = AudienceFolderService(session, workspace_id=product.workspace_id).get(update.folder_id)
        if folder.product_id not in {None, product.id}:
            raise ValidationError("That folder belongs to another product.")
        folder_id = folder.id
    runs = [run for run in session.scalars(select(CampaignModel).where(
        CampaignModel.product_id == product.id, CampaignModel.source_inputs[RUN_MARKER].as_string().is_not(None),
    )) if ((run.source_inputs or {}).get("search_key") or search_key(run.source_inputs or {})) == key]
    if not runs:
        raise NotFoundError("Search not found.")
    for run in runs:
        inputs = {**(run.source_inputs or {}), "search_key": key}
        if update.name is not None:
            inputs["search_name"] = update.name.strip()
        if "folder_id" in update.model_fields_set:
            inputs.pop("folder_group", None)
            if folder_id:
                inputs["folder_id"] = folder_id
            else:
                inputs.pop("folder_id", None)
        run.source_inputs = inputs
    session.commit()
    return len(runs)


def restore_run_settings(
    session: Session, product: ProductModel, base_version: int, run_id: str, registry: SourceProviderRegistry,
) -> SearchSpecRead:
    """Load a past run's audiences, places and signals back into the search, ready to run again."""
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot change their search.")
    run = session.scalar(select(CampaignModel).where(
        CampaignModel.id == run_id, CampaignModel.product_id == product.id,
        CampaignModel.source_inputs[RUN_MARKER].as_string().is_not(None),
    ))
    saved = (run.source_inputs or {}).get("search_spec") if run is not None else None
    if not saved:
        raise ValidationError("This search's settings weren't saved, so they can't be reused.")
    row = get_spec_row(session, product, lock=True)
    recover_stuck_jobs(session, row)
    if row.version != base_version:
        raise ConflictError("This search changed in another window. Reload it first.")
    if row.refine_status == "pending":
        raise ConflictError("Wait for ScoutLead to finish the previous change.")
    row.spec = _normalized(SearchSpec.model_validate(saved)).model_dump(mode="json")
    row.version += 1
    session.commit()
    return read_spec(session, product, registry, start_suggestions=False)


def _compile_search(
    product: ProductModel, planned: PlannedSearch, audience: SpecAudience, spec: SearchSpec,
    registry: SourceProviderRegistry,
) -> list[SourceTask]:
    provider = registry.provider(planned.source_id)
    if provider is None:
        return []
    country = spec.country_code or ""
    keywords = planned.term or " ".join(audience.keywords.split())
    intent = SourceRequestIntent(
        business_category=keywords[:120], location=planned.place or COUNTRY_NAMES.get(country, ""),
        country=country, search_query=planned.query, rationale=audience.label,
    )
    limit = spec.limit
    # Map and web searches cost the same per request for a full page, so a search that filters reads one:
    # a filter can only put the right businesses first when it has more of them to choose from.
    # Filters read from each lead's website (a "nice to have" in words) count too.
    page = (max(limit, FULL_PAGE)
            if any(signal.enabled and (signal_predicate(signal, registry) or signal.mode == "preferred")
                   for signal in spec.signals) else limit)
    if planned.source_id == GOOGLE_PLACES_PROVIDER_ID:
        validate_google_places_query(planned.query)
        compiler = SourceRequestCompiler(registry)
        product_data = ProductRead.model_validate(product).model_copy(update={"target_geography": ""})
        request = SourceRequestCreate(product_id=product.id, prompt=planned.query, source=planned.source_id,
                                      max_results=page, apply_product_defaults=False)
        return compiler.compile_google_places(
            request=request, product=product_data, intent=intent, use_search_query=True,
        ).tasks
    if planned.source_id == OPENSTREETMAP_PROVIDER_ID:
        return [SourceTask(
            provider_id=provider.id, query=planned.query, max_results=min(page, 25),
            stage=provider.stage, priority=provider.priority,
            reason=f"Find {audience.label} on the map.",
            input={"business_category": keywords, "location": planned.place or ""},
        )]
    if provider.adapter_kind == "registry_index":
        return [SourceTask(
            provider_id=provider.id, query=planned.query, max_results=min(page, 50),
            stage=provider.stage, priority=provider.priority,
            reason=f"Find {audience.label} in Toronto's business licence records.",
            input={"business_category": keywords, "location": planned.place or ""},
        )]
    if planned.source_id == CONFIGURED_SEARCH_PROVIDER_ID or provider.adapter_kind == "configured_search":
        return [SourceTask(
            provider_id=provider.id, query=planned.query, max_results=min(page, 20),
            stage=provider.stage, priority=provider.priority,
            reason=f"Find {audience.label} on the public web.",
            input={"business_category": keywords, "location": planned.place or "", "country": country,
                   "filters": {}, "verified_businesses": True},
        )]
    if provider.adapter_kind == "apify_actor":
        compiler = SourceRequestCompiler(registry)
        product_data = ProductRead.model_validate(product).model_copy(update={"target_geography": ""})
        request = SourceRequestCreate(product_id=product.id, prompt=planned.query, source=planned.source_id,
                                      max_results=limit, apply_product_defaults=False)
        return compiler.compile_apify_source(
            request=request, product=product_data, source_config=registry.config(provider.id), intent=intent,
        ).tasks
    return []


def start_spec_search(
    session: Session, product: ProductModel, request: SearchSpecRun, registry: SourceProviderRegistry,
) -> SearchSpecRead:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot run searches.")
    existing = session.scalar(select(CampaignModel.id).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["spec_request_id"].as_string() == request.request_id,
    ))
    if existing is not None:
        return read_spec(session, product, registry, start_suggestions=False)
    active = session.scalar(select(CampaignModel.id).where(
        CampaignModel.product_id == product.id,
        CampaignModel.status == CampaignStatus.EXPANDING.value,
        CampaignModel.source_inputs["buyer_plan_version"].as_string().is_not(None),
    ).limit(1))
    if active is not None:
        raise ValidationError("A search is already running for this product. Wait for it to finish or stop it.")
    row = get_spec_row(session, product, lock=True)
    if row.version != request.base_version:
        raise ConflictError("This search changed in another window. Review it before running.")
    spec = SearchSpec.model_validate(row.spec)
    check = check_spec(spec, registry)
    if not check.runnable:
        raise ValidationError(check.issues[0].message)

    audiences = {audience.id: audience for audience in spec.audiences}
    tasks: list[SourceTask] = []
    for planned in check.searches:
        tasks.extend(_compile_search(product, planned, audiences[planned.audience_id], spec, registry))
    lists = [source for source in spec.sources if source.enabled]
    if not tasks and not lists:
        raise ValidationError("The connected sources couldn’t prepare this search.")

    all_of, none_of, criteria, website_criteria = [], [], [], []
    for signal in spec.signals:
        if not signal.enabled:
            continue
        predicate = signal_predicate(signal, registry)
        if predicate is None:
            # A "nice to have" written in words is read from each lead's website during the run;
            # must-haves like it block the run in check_spec.
            if signal.mode == "preferred":
                website_criteria.append({"id": signal.id, "label": signal.label,
                                         "evidence_needed": signal.evidence_needed})
            continue
        enforced = signal.mode in {"required", "excluded"}
        if enforced:
            (none_of if signal.mode == "excluded" else all_of).append(predicate)
        criteria.append({
            "id": signal.id, "label": signal.label, "evidence_needed": signal.evidence_needed,
            "effect": "excluded" if signal.mode == "excluded" else "required" if signal.mode == "required" else "alternative",
            "required": enforced, "predicate": predicate.as_dict() if predicate is not None else None,
        })
    criteria.extend(source_criteria(spec.model_dump(mode="json")))
    contract = SearchContract(all_of=tuple(all_of), none_of=tuple(none_of), any_of=(), prefer_website_gaps=False)

    selected = [audience for audience in spec.audiences if audience.selected]
    country = spec.country_code or ""
    places = [label for place in spec.places if (label := place_query_label(place, country))]
    market_label = " · ".join(places) or COUNTRY_NAMES.get(country, "")
    category_label = " · ".join(audience.label for audience in selected) or " · ".join(
        f"Listed in {source.name}" for source in lists)
    intent = SourceRequestIntent(
        business_category=category_label[:120], location=market_label, country=country,
        included_subcategories=[audience.label for audience in selected],
        search_query=check.searches[0].query if check.searches else category_label,
        rationale=category_label or product.product_name,
    )
    segment = BusinessIndexRepository(session).resolve_or_create_segment(
        business_category=category_label[:120], market_label=market_label[:240],
        source_plan=[], target_business_count=spec.limit,
        record_demand=False, schedule_refresh=False, commit=False,
    )
    contract_key = search_contract_hash(intent, contract)
    marker = f"spec:{product.id}:{row.version}"
    spec_data = spec.model_dump(mode="json")
    key = search_key({"search_spec": spec_data, "search_places": places})
    name = _search_name(session, product, spec_data, places, key)
    repository = CampaignRepository(session, workspace_id=product.workspace_id)
    run = repository.create(CampaignCreate(
        product_id=product.id, name=name,
        source_input=intent.search_query,
        source_inputs={
            RUN_MARKER: row.version, "spec_request_id": request.request_id,
            # Existing buyer-search handling (progress, leads, failure recovery) keys on this marker.
            "buyer_plan_version": marker, "buyer_search_request": request.request_id,
            "buyer_search_prompt": category_label,
            "buyer_progress": {"stage": "queued", "found": 0, "checked": 0, "matched": 0},
            "search_intent": intent.model_dump(mode="json"),
            "search_spec": spec_data,
            "search_places": places,
            "search_key": key, "search_name": name,
            "discovery_tasks": [task.model_dump(mode="json") for task in tasks],
            "search_contract_hash": contract_key,
            "business_index_segment_id": segment.id,
            "business_index_contract": {"opportunity_type": OpportunityType.ANY.value, "search_contract": contract.as_dict()},
            "buyer_criteria": criteria,
            "website_criteria": website_criteria,
        },
        max_leads=spec.limit, channels=["manual"],
    ), commit=False)
    repository.update_status(run.id, CampaignStatus.EXPANDING, commit=False)
    QueueRepository(session).enqueue(
        JobType.PRODUCT_SEARCH_RUN, {"campaign_id": run.id}, parent_run_id=run.id, max_attempts=1, commit=False,
    )
    session.commit()
    return read_spec(session, product, registry, start_suggestions=False)


def clean_keywords(value: str) -> str:
    return re.sub(r"https?://\S+|[{}\"]", " ", value).strip()[:180]
