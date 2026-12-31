from __future__ import annotations

import logging
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from agents.embeddings import EmbeddingClient
from business_attributes.repository import BusinessAttributeRepository, BusinessAttributeValue
from business_attributes.source_payloads import SOURCE_PAYLOAD_PREFIX
from business_evidence.families import DISCOVERY_PROVIDER_KEY, web_search_has_business_proof
from business_index.evidence import order_from_inputs
from business_index.public_lists import (
    LOOKUPS_PER_LEAD, MAX_SOURCES_PER_RUN, REUSE_DAYS, fact_for as list_fact_for, is_recent_event, list_row_key,
    match_row, rows_from_payload, rows_to_payload,
)
from business_index.contracts import website_fact_keys
from business_index.eligibility import without_google_inventory
from business_index.fit_check import SOURCE as FIT_SOURCE, FitChecker, KnownKind, unverified_website_findings, website_key
from business_index.repository import BusinessIndexRepository
from business_index.schemas import BusinessIndexSearch, OpportunityType, SearchContract
from business_index.search import BusinessIndexSearchService, preference_shortfall
from business_index.toronto_licences import indexed_licence_ids
from campaign_sources.schemas import (
    CampaignSourceMode,
    CampaignSourceRead,
    CampaignSourceSlot,
)
from campaigns.schemas import CampaignRead, CampaignStage, CampaignStatus
from source_providers.places_retirement import GOOGLE_PLACES_SOURCES
from source_providers.catalog import TORONTO_LICENCES_PROVIDER_ID
from campaigns.service import CampaignService
from canonical.repository import CanonicalRepository
from canonical.normalization import normalize_business_name, normalize_domain, phone_from_raw
from canonical.website_enrichment import SOURCE_NAME as WEBSITE_AUDIT_SOURCE
from db.models import (
    SignalDefinitionModel,
    BusinessAttributeModel, BusinessModel, CampaignModel, LeadModel, ProductModel, RunPipelineEventModel,
    SourceItemModel,
)
from products.schemas import ProductRead, QualificationCriterion
from run_diagnostics.repository import RunPipelineEventRepository
from search_specs.check import list_lookup_source
from search_specs.type_fit import check_type_fit
from products.discovery_policy import normalize_places_region_code
from shared.utils import new_id, utcnow
from source_items.repository import SourceItemRepository
from source_items.schemas import (
    SourceItemCreate,
    SourceItemDecisionCreate,
    SourceItemDecisionValue,
    SourceItemStage,
    SourceItemState,
)
from source_requests.schemas import SourceTask
from source_requests.compiler import SourceRequestCompiler
from source_providers.catalog import CONFIGURED_SEARCH_PROVIDER_ID
from source_providers.registry import SourceProviderRegistry
from source_requests.schemas import SourceRequestCreate, SourceRequestIntent
from territories.opportunity_audit import (
    WEBSITE_PRESENCE_SOURCE,
    BusinessOpportunityAuditor,
)
from tools.search import SearchResult
from tools.source_registry import SourceAdapterRegistry
from tools.google_places_budget import GooglePlacesRequestLimitReached

logger = logging.getLogger(__name__)

# A search run first reuses businesses that the same source search found this recently.
INDEX_REUSE_DAYS = 30
WEBSITE_FACT_LIMIT = 40
# Websites a run reads to check the businesses it finds: the lead cap plus room for the ones it drops.
FIT_CHECK_LIMIT = 60
# Further batches a run reads from the licence records when checks leave room.
MORE_LICENCE_BATCHES = 3
# What a website read found a business to be; shared by every product's search.
BUSINESS_KIND_FACT = "website_business_kind"
BUSINESS_KIND_DAYS = 60
FIT_PAGE_URL_LIMIT = 1000  # Business attribute source URL and pipeline event item key.
# Source results that resolved to a business and weren't excluded later.
REUSABLE_SOURCE_STATES = (
    SourceItemState.AUDIT_PENDING.value, SourceItemState.AUDITED.value,
    SourceItemState.ELIGIBLE.value, SourceItemState.RELEVANT.value,
)


class BusinessIndexRefreshService:
    """Expand durable business coverage outside the API request path."""

    def __init__(
        self,
        *,
        session: Session,
        registry: SourceAdapterRegistry,
        campaigns: CampaignService,
        auditor: BusinessOpportunityAuditor,
        embedding: EmbeddingClient,
        discovery_config: dict[str, Any] | None = None,
    ) -> None:
        self.session = session
        self.registry = registry
        self.campaigns = campaigns
        self.auditor = auditor
        self.embedding = embedding
        self.discovery_config = discovery_config
        self.segments = BusinessIndexRepository(session)
        self.fact_collector = None
        self._fact_checked: dict[str, set[str]] = {}
        # Per run: businesses not shown to meet every "nice to have" filter, with (filters failed, filters
        # unchecked). While the run searches, only businesses shown to meet them all become leads; the rest
        # wait for the room left at the end, unchecked before failing.
        self._held_back: dict[str, dict[str, tuple[int, int]]] = {}
        # Reads the public lists a search switched on; the worker supplies it with the workspace's AI.
        self.public_lists = None
        # Reads each found business's website against the search; the worker supplies it with the workspace's AI.
        self.fit_checker: FitChecker | None = None
        self._fit_findings: dict[str, dict[str, list[dict]]] = {}
        self._fit_rejected: dict[str, set[str]] = {}  # Per run: businesses shown not to be the kind searched for.
        self._list_rows: dict[str, list] = {}
        self._list_applied: dict[str, set[tuple[str, str]]] = {}
        # Businesses found by looking up a list row by name: campaign id -> business id -> row key.
        self._list_lookups: dict[str, dict[str, str]] = {}

    def refresh(self, segment_id: str, *, job_id: str | None = None,
                prepared_run: CampaignRead | None = None) -> dict[str, Any]:
        if prepared_run is not None:
            with ThreadPoolExecutor(max_workers=2) as executor:
                return self._refresh(segment_id, job_id=job_id, prepared_run=prepared_run, executor=executor)
        return self._refresh(segment_id, job_id=job_id)

    def _refresh(self, segment_id: str, *, job_id: str | None,
                 prepared_run: CampaignRead | None = None, executor: ThreadPoolExecutor | None = None) -> dict[str, Any]:
        segment = self.segments.get(segment_id)
        if segment is None:
            raise ValueError(f"business index segment not found: {segment_id}")
        product = shared_index_product(segment)
        if prepared_run is None:
            self.rebuild_source_plan(segment, product)
        campaigns = [prepared_run] if prepared_run is not None else self._expanding_campaigns(segment.id)
        prepared_inputs = (prepared_run.source_inputs or {}) if prepared_run is not None else {}
        tasks = prepared_inputs.get("discovery_tasks", []) if prepared_run is not None else (segment.source_plan or [])
        if self.session.info.get("google_places_paused"):
            tasks = [task for task in tasks if task.get("provider_id") not in GOOGLE_PLACES_SOURCES]
        pipeline_events = RunPipelineEventRepository(self.session)
        source_items = SourceItemRepository(self.session)
        attributes = BusinessAttributeRepository(self.session)
        context_campaign = campaigns[0] if campaigns else self._scheduled_campaign(segment, product)
        canonical = CanonicalRepository(self.session, embedding=self.embedding)
        existing_business_ids = self.segments.business_ids(segment) if prepared_run is None else []
        retained_overflow = list(prepared_inputs.get("retained_overflow") or [])
        provider_business_ids: list[list[str]] = [retained_overflow] if retained_overflow else []
        successful_sources = 0
        quota_failure = None
        quota_failures = 0
        failed_sources = 0
        checked: set[str] = set()
        already_seen: set[str] = set()
        audited: set[str] = set()
        matched = 0
        progress_active = True
        if prepared_run is not None:
            progress_active = self._prepared_run_active(prepared_run.id)
            self._set_search_progress(prepared_run.id, stage="finding", found=len(retained_overflow))
            if progress_active:
                self._read_public_lists(prepared_run, segment, pipeline_events, job_id)
            if retained_overflow and progress_active:
                matched = self._match_prepared_batch(
                    prepared_run, segment, retained_overflow, tasks, pipeline_events, job_id,
                    checked=checked, already_seen=already_seen, audited=audited,
                )
                progress_active = matched < prepared_run.max_leads
            # Index first: businesses the same searches found recently need no new source calls.
            reused = self._indexed_candidates(segment, tasks, product_id=prepared_run.product_id) if progress_active else []
            successful_sources += sum(task.get("provider_id") == TORONTO_LICENCES_PROVIDER_ID for task in tasks)
            reused = [business_id for business_id in reused if business_id not in set(retained_overflow)]
            if reused:
                provider_business_ids.append(reused)
                self._set_search_progress(
                    prepared_run.id, found=len(_round_robin_unique(provider_business_ids, [])), reused=len(reused),
                )
                matched = self._match_prepared_batch(
                    prepared_run, segment, reused, tasks, pipeline_events, job_id,
                    checked=checked, already_seen=already_seen, audited=audited,
                )
                progress_active = matched < prepared_run.max_leads and self._prepared_run_active(prepared_run.id)
            # Licence records are read locally: when checks rejected or held back the first batch, read the next
            # one instead of stopping, so businesses rejected on an earlier run can't fill every run's batch.
            for _ in range(MORE_LICENCE_BATCHES):
                if not progress_active:
                    break
                more = self._indexed_candidates(
                    segment, [task for task in tasks if task.get("provider_id") == TORONTO_LICENCES_PROVIDER_ID],
                    product_id=prepared_run.product_id, exclude=set(checked) | set(retained_overflow),
                )
                if not more:
                    break
                provider_business_ids.append(more)
                self._set_search_progress(prepared_run.id, found=len(_round_robin_unique(provider_business_ids, [])))
                matched = self._match_prepared_batch(
                    prepared_run, segment, more, tasks, pipeline_events, job_id,
                    checked=checked, already_seen=already_seen, audited=audited,
                )
                progress_active = matched < prepared_run.max_leads and self._prepared_run_active(prepared_run.id)

        # Rows read from public lists are searched for by name first: being listed is the strongest evidence.
        lookup_tasks = self._list_lookup_tasks(prepared_run) if prepared_run is not None else []
        sources = self._fetch_sources(
            lookup_tasks + [task for task in tasks if task.get("provider_id") != TORONTO_LICENCES_PROVIDER_ID],
            segment.source_state or {} if prepared_run is None else {},
            product, context_campaign, executor=executor, can_fetch=lambda: progress_active,
        )
        for task, state_key, attempted_at, fetch in sources:
            try:
                result = fetch()
                rows = list(result.data or [])[: task.max_results]
                provider_registry = getattr(self.registry, "provider_registry", None)
                provider = provider_registry.provider(task.provider_id) if provider_registry else None
                dataset = provider_registry.config(task.provider_id).get("dataset") if provider_registry else None
                cost = result.cost_usd
                if provider and provider.cost == "metered" and not cost:
                    cost = None
                self._record_pipeline_events(
                    pipeline_events,
                    campaigns,
                    segment_id=segment.id,
                    job_id=job_id,
                    stage="source_fetch",
                    event_type="provider_fetch",
                    status="completed",
                    provider_id=task.provider_id,
                    request_payload=_safe_task_request(task),
                    response_payload={
                        "fetched_count": len(rows),
                        "cost_usd": cost,
                        "latency_ms": result.latency_ms,
                        "has_next_cursor": bool((result.raw or {}).get("next_page_token")),
                        # Web search: how many results were dropped at each site check, and why.
                        **({"screening": result.raw["screening"]} if (result.raw or {}).get("screening") else {}),
                    },
                    commit=False,
                )
                persisted_rows = []
                mapped_official_website = dataset is not None or bool(task.input.get("verified_businesses"))
                for row in rows:
                    normalized = _indexed_row(
                        row,
                        task=task,
                        segment_id=segment.id,
                        niche_id=segment.niche_id,
                        market_label=segment.market_label,
                        fetched_at=attempted_at,
                    )
                    search_result = SearchResult.model_validate(normalized)
                    source_item = source_items.ingest(
                        SourceItemCreate(
                            segment_id=segment.id,
                            job_id=job_id,
                            provider_id=task.provider_id,
                            external_id=_source_external_id(search_result),
                            query=task.query,
                            source_url=search_result.url,
                            title=search_result.title,
                            raw_payload=search_result.model_dump(mode="json"),
                            fetched_at=attempted_at,
                        ),
                        commit=False,
                    )
                    normalized["raw"]["source_item_id"] = source_item.id
                    persisted_rows.append((source_item, normalized, search_result))
                # Preserve provider output even when a later judgment stage fails.
                self.session.commit()

                written = 0
                source_business_ids: list[str] = []
                if prepared_run is not None:
                    self._lock_batch_identities(task.provider_id, [result for _, _, result in persisted_rows])
                search_term = str(task.input.get("business_category") or "") if prepared_run is not None else ""
                for source_item, normalized, search_result in persisted_rows:
                    if search_term:
                        fit = check_type_fit(
                            search_term, name=search_result.title, provider_id=task.provider_id,
                            raw=search_result.raw,
                        )
                        if fit.status == "conflict":
                            source_items.add_decision(
                                source_item.id,
                                SourceItemDecisionCreate(
                                    stage=SourceItemStage.RELEVANCE,
                                    decision=SourceItemDecisionValue.REJECTED,
                                    reason=fit.reason,
                                    details={"search_term": search_term, "listing_types": list(fit.types)},
                                ),
                                next_state=SourceItemState.REJECTED,
                                commit=False,
                            )
                            self._record_pipeline_events(
                                pipeline_events, campaigns, segment_id=segment.id, job_id=job_id,
                                stage="type_check", event_type="type_conflict", status="rejected",
                                provider_id=task.provider_id, item_key=search_result.url or search_result.title,
                                request_payload={"search_term": search_term},
                                response_payload={"title": search_result.title, "listing_types": list(fit.types)},
                                reason=fit.reason, commit=False,
                            )
                            continue
                    link = canonical.upsert_from_discovery_result(
                        company_name=search_result.title,
                        website_url=_canonical_website_url(
                            search_result.url,
                            provider_id=task.provider_id,
                            source_owns_website=mapped_official_website,
                        ),
                        contact_email=_canonical_contact_email(
                            search_result.contact_email,
                            provider_id=task.provider_id,
                            raw=search_result.raw,
                        ),
                        geography=search_result.geography,
                        description=search_result.snippet,
                        source=task.provider_id,
                        raw=normalized["raw"],
                        allow_raw_contact_email=False,
                        mapped_official_website=mapped_official_website,
                        review_location_conflicts=prepared_run is not None,
                    )
                    if not link.business_id:
                        source_items.add_decision(
                            source_item.id,
                            SourceItemDecisionCreate(
                                stage=SourceItemStage.IDENTITY,
                                decision=SourceItemDecisionValue.NEEDS_REVIEW,
                                reason=link.identity_conflict_reason or "Source item did not resolve to a canonical business.",
                                details={"candidate_business_ids": list(link.identity_candidate_ids)},
                            ),
                            next_state=SourceItemState.NEEDS_REVIEW,
                            commit=False,
                        )
                        continue
                    if link.identity_conflict:
                        source_items.add_decision(
                            source_item.id,
                            SourceItemDecisionCreate(
                                stage=SourceItemStage.IDENTITY,
                                decision=SourceItemDecisionValue.NEEDS_REVIEW,
                                reason=link.identity_conflict_reason,
                                details={
                                    "business_id": link.business_id,
                                    "resolution": link.identity_resolution,
                                    "candidate_business_ids": list(
                                        link.identity_candidate_ids
                                    ),
                                },
                            ),
                            next_state=SourceItemState.NEEDS_REVIEW,
                            business_id=link.business_id,
                            commit=False,
                        )
                        continue
                    if dataset:
                        for key, evidence in (search_result.raw or {}).get("dataset_signals", {}).items():
                            if key in dataset.signals:
                                attributes.upsert(link.business_id, BusinessAttributeValue(
                                    key=key, value=evidence["value"], observed_at=attempted_at,
                                    source_provider=dataset.id, source_external_id=source_item.external_id,
                                    source_url=evidence["source_url"],
                                evidence_hash=source_item.content_hash,
                                    evidence={"source_item_id": source_item.id, "label": evidence["label"]},
                                    expires_at=attempted_at + timedelta(days=dataset.evidence_max_age_days),
                                ))
                    self.segments.assign_business(
                        segment,
                        business_id=link.business_id,
                        source_evidence_id=link.source_evidence_id,
                    )
                    if prepared_run is not None and (row_key := task.input.get("list_row_key")):
                        self._list_lookups.setdefault(prepared_run.id, {})[link.business_id] = row_key
                    source_items.add_decision(
                        source_item.id,
                        SourceItemDecisionCreate(
                            stage=SourceItemStage.IDENTITY,
                            decision=SourceItemDecisionValue.RESOLVED,
                            reason="Resolved to a searchable canonical business.",
                            details={"business_id": link.business_id},
                        ),
                        next_state=SourceItemState.AUDIT_PENDING,
                        business_id=link.business_id,
                        commit=False,
                    )
                    source_business_ids.append(link.business_id)
                    written += 1
                    self._record_pipeline_events(
                        pipeline_events,
                        campaigns,
                        segment_id=segment.id,
                        job_id=job_id,
                        stage="identity_resolution",
                        event_type="identity_resolved",
                        status="accepted",
                        provider_id=task.provider_id,
                        business_id=link.business_id,
                        item_key=search_result.url or search_result.title,
                        request_payload={"query": task.query},
                        response_payload=search_result.model_dump(mode="json"),
                        reason="Resolved and assigned to the business index segment.",
                        commit=False,
                    )
                self.session.commit()
                provider_business_ids.append(source_business_ids)
                if provider and provider.retention == "mapped_records":
                    retained_overflow.extend(source_business_ids)
                successful_sources += 1
                if prepared_run is not None:
                    self._set_search_progress(
                        prepared_run.id, found=len(_round_robin_unique(provider_business_ids, [])),
                    )
                    if self._prepared_run_active(prepared_run.id) and matched < prepared_run.max_leads:
                        matched = self._match_prepared_batch(
                            prepared_run, segment, source_business_ids, tasks, pipeline_events, job_id,
                            checked=checked, already_seen=already_seen, audited=audited,
                        )
                    progress_active = matched < prepared_run.max_leads and self._prepared_run_active(prepared_run.id)
                if prepared_run is None:
                    self.segments.record_source_result(
                        segment,
                        provider_id=state_key,
                        state={
                            "provider_id": task.provider_id,
                            "query": task.query,
                            "quota": task.max_results,
                            "fetched_count": len(rows),
                            "written_count": written,
                            "cost_usd": result.cost_usd,
                            "cursor": (result.raw or {}).get("next_page_token"),
                            "last_attempt_at": attempted_at.isoformat(),
                            "last_success_at": utcnow().isoformat(),
                            "failure": None,
                        },
                    )
            except Exception as exc:
                self.session.rollback()
                failed_sources += 1
                if isinstance(exc, GooglePlacesRequestLimitReached):
                    quota_failure = exc
                    quota_failures += 1
                self._record_pipeline_events(
                    pipeline_events,
                    campaigns,
                    segment_id=segment.id,
                    job_id=job_id,
                    stage="source_fetch",
                    event_type="provider_fetch",
                    status="failed",
                    provider_id=task.provider_id,
                    request_payload=_safe_task_request(task),
                    reason=str(exc),
                )
                if prepared_run is None:
                    self.segments.record_source_result(
                        segment,
                        provider_id=state_key,
                        state={
                            "provider_id": task.provider_id,
                            "query": task.query,
                            "quota": task.max_results,
                            "fetched_count": 0,
                            "written_count": 0,
                            "last_attempt_at": attempted_at.isoformat(),
                            "failure": str(exc),
                        },
                    )

        if prepared_run is not None and self._prepared_run_active(prepared_run.id):
            # Every source has answered or failed: room left goes to held-back businesses before the run is
            # judged, so a source outage can't keep out leads already found or indexed.
            matched = self._fill_held_back(prepared_run, segment, pipeline_events, job_id, matched)

        if tasks and successful_sources == 0 and (prepared_run is None or (progress_active and matched == 0)):
            if prepared_run is None:
                self.segments.complete_refresh(segment, succeeded=False)
            if prepared_run is not None and quota_failure and quota_failures == len(tasks):
                raise quota_failure
            raise RuntimeError(f"all business index sources failed for segment {segment.id}")

        business_ids = _round_robin_unique(provider_business_ids, existing_business_ids)
        if prepared_run is not None:
            stored = self.campaigns.campaigns.get(prepared_run.id)
            stored.source_inputs = {
                **stored.source_inputs,
                "source_failures": failed_sources,
                "retained_overflow": [
                    identifier for identifier in dict.fromkeys(retained_overflow)
                    if identifier not in checked and identifier not in already_seen
                ],
            }
            self.session.commit()
            return self._finish_prepared_run(
                prepared_run, segment, tasks, pipeline_events, job_id, successful_sources,
                checked=checked, already_seen=already_seen, audited=audited, matched=matched,
            )
        # Existing audited matches should become visible while fresh candidates are
        # inspected. The final pass below re-scores the same leads idempotently.
        self._fill_expanding_campaigns(segment.id, complete=False)
        audit_business_ids = self._audit_batch(segment, business_ids)
        if audit_business_ids:
            self.auditor.audit_businesses(
                audit_business_ids,
                category=segment.niche.category if segment.niche else None,
                market=segment.market_label,
                opportunity_policy=_opportunity_policy(tasks),
            )
        self._record_pipeline_events(
            pipeline_events,
            campaigns,
            segment_id=segment.id,
            job_id=job_id,
            stage="opportunity_audit",
            event_type="audit_batch",
            status="completed",
            response_payload={
                "candidate_count": len(business_ids),
                "audited_count": len(audit_business_ids),
                "business_ids": audit_business_ids,
            },
        )
        filled = self._fill_expanding_campaigns(
            segment.id,
            complete=True,
            pipeline_events=pipeline_events,
            job_id=job_id,
        )
        for campaign in campaigns:
            results = self.campaigns.results(campaign.id)
            pipeline_events.create(
                campaign_id=campaign.id,
                segment_id=segment.id,
                job_id=job_id,
                stage="final_output",
                event_type="output_snapshot",
                status="completed",
                response_payload={
                    "result_count": len(results),
                    "lead_ids": [result.id for result in results],
                },
            )
        self.segments.complete_refresh(segment, succeeded=successful_sources > 0)
        return {
            "segment_id": segment.id,
            "source_count": len(tasks),
            "successful_source_count": successful_sources,
            "business_count": len(business_ids),
            "audited_business_count": len(audit_business_ids),
            "filled_campaign_count": filled,
        }

    def _indexed_candidates(
        self, segment, tasks: list[dict[str, Any]], *, product_id: str | None = None, exclude: set[str] = frozenset(),
    ) -> list[str]:
        """Businesses the run's own source searches found within the reuse window.

        Only results of the same provider and the same query count, so a reused
        business was found for this kind of business in this place. Each still
        goes through the type check and the run's matching like a fresh result.
        """
        cutoff = utcnow() - timedelta(days=INDEX_REUSE_DAYS)
        business_ids: list[str] = []
        for task_data in tasks:
            task = SourceTask.model_validate(task_data)
            term = str(task.input.get("business_category") or "")
            if task.provider_id == TORONTO_LICENCES_PROVIDER_ID:
                business_ids.extend(indexed_licence_ids(
                    self.session, term=term, place=str(task.input.get("location") or ""), limit=task.max_results,
                    exclude_product_id=product_id, exclude_ids=exclude,
                ))
                continue
            rows = self.session.execute(
                select(SourceItemModel.business_id, SourceItemModel.title, SourceItemModel.raw_payload)
                .where(
                    SourceItemModel.provider_id == task.provider_id,
                    SourceItemModel.query == task.query,
                    SourceItemModel.fetched_at >= cutoff,
                    SourceItemModel.business_id.is_not(None),
                    SourceItemModel.state.in_(REUSABLE_SOURCE_STATES),
                )
                .order_by(SourceItemModel.fetched_at.desc())
                .limit(max(task.max_results, 1) * 2)
            )
            for business_id, title, payload in rows:
                raw = (payload or {}).get("raw") if isinstance(payload, dict) else None
                if term and check_type_fit(
                    term, name=title or "", provider_id=task.provider_id, raw=raw,
                ).status == "conflict":
                    continue
                business_ids.append(business_id)
        business_ids = list(dict.fromkeys(business_ids))
        for business_id in business_ids:
            self.segments.assign_business(segment, business_id=business_id, source_evidence_id=None)
        self.session.commit()
        return business_ids

    def _set_search_progress(self, campaign_id: str, **changes: int | str) -> None:
        campaign = self.campaigns.campaigns.get(campaign_id)
        inputs = campaign.source_inputs or {}
        campaign.source_inputs = {
            **inputs, "buyer_progress": {**inputs.get("buyer_progress", {}), **changes},
        }
        self.session.commit()

    def _prepared_run_active(self, campaign_id: str) -> bool:
        status = self.session.scalar(select(CampaignModel.status).where(CampaignModel.id == campaign_id))
        self.session.commit()
        return status == CampaignStatus.EXPANDING.value

    def _lock_batch_identities(self, provider_id: str, results: list[SearchResult]) -> None:
        if self.session.get_bind().dialect.name != "postgresql":
            return
        keys = set()
        for result in results:
            for kind, value in (
                ("name", normalize_business_name(result.title)), ("domain", normalize_domain(result.url)),
                ("phone", phone_from_raw(result.raw)), (provider_id, _source_external_id(result)),
            ):
                if value:
                    keys.add(f"discovery:{kind}:{value}")
        for key in sorted(keys):
            self.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))

    def _fetch_sources(self, tasks, source_state, product, campaign, *, executor, can_fetch):
        context = {"product": product.model_dump(mode="json"), "campaign": campaign.model_dump(mode="json")}

        def sources():
            for index, task_data in enumerate(tasks):
                task = SourceTask.model_validate(task_data)
                key = _source_state_key(task, index)
                attempted_at = utcnow()
                previous = source_state.get(key) or {}
                source = _campaign_source(task, campaign.id, attempted_at, continuation_cursor=previous.get("cursor"))
                yield task, key, attempted_at, source

        if executor is None:
            for task, key, attempted_at, source in sources():
                yield task, key, attempted_at, lambda source=source: self.registry.run(source, context)
            return

        remaining = iter(sources())
        pending = {}
        discover = getattr(self.registry, "discover", self.registry.run)

        while True:
            while len(pending) < 2 and can_fetch() and self._prepared_run_active(campaign.id):
                entry = next(remaining, None)
                if entry is None:
                    break
                task, key, attempted_at, source = entry
                pending[executor.submit(discover, source, context)] = (task, key, attempted_at)
            if not pending:
                return
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for outcome in completed:
                task, key, attempted_at = pending.pop(outcome)
                yield task, key, attempted_at, outcome.result

    def _match_prepared_batch(
        self, campaign, segment, business_ids, tasks, pipeline_events, job_id, *, checked, already_seen, audited,
    ) -> int:
        seen = set(self.session.scalars(select(LeadModel.business_id).where(
            LeadModel.product_id == campaign.product_id,
            LeadModel.business_id.in_(business_ids),
        ))) if business_ids else set()
        previous = set(self.session.scalars(select(LeadModel.business_id).where(
            LeadModel.campaign_id == campaign.id,
        )))
        already_seen.update(seen - previous)
        candidates = list(dict.fromkeys(business_id for business_id in business_ids if business_id not in seen))
        if candidates and self.session.info.get("google_places_paused"):
            eligible = set(self.session.scalars(select(BusinessModel.id).where(
                BusinessModel.id.in_(candidates), without_google_inventory(),
            )))
            candidates = [business_id for business_id in candidates if business_id in eligible]
        verify_website = any(
            (criterion.get("predicate") or {}).get("key") == "website_status"
            for criterion in (campaign.source_inputs or {}).get("buyer_criteria", [])
        )
        audit_ids = set(self._audit_batch(segment, candidates)) - audited if verify_website else set()
        fact_keys = website_fact_keys(campaign.source_inputs)
        count_matches = select(func.count()).select_from(LeadModel).where(LeadModel.campaign_id == campaign.id)
        matched = len(previous)
        if candidates:
            self._set_search_progress(campaign.id, stage="checking", already_seen=len(already_seen))
        for offset in range(0, len(candidates), 5):
            remaining = campaign.max_leads - matched
            if remaining <= 0 or not self._prepared_run_active(campaign.id):
                break
            batch = candidates[offset:offset + 5]
            audit_batch = [business_id for business_id in batch if business_id in audit_ids]
            if audit_batch:
                self.auditor.audit_businesses(
                    audit_batch,
                    category=segment.niche.category if segment.niche else None,
                    market=segment.market_label,
                    opportunity_policy=_opportunity_policy(tasks),
                )
                audited.update(audit_batch)
            if fact_keys:
                self._collect_website_facts(campaign.id, batch, fact_keys, pipeline_events, segment.id, job_id)
            if self._list_rows.get(campaign.id):
                self._apply_list_rows(campaign.id, batch, pipeline_events, segment.id, job_id)
            rejected = self._check_fit(campaign, segment, batch, pipeline_events, job_id)
            if not self._prepared_run_active(campaign.id):
                break
            kept = [business_id for business_id in batch if business_id not in rejected]
            shortfall = self._preference_shortfall(campaign, kept)
            self._held_back.setdefault(campaign.id, {}).update(shortfall)
            admitted = [business_id for business_id in kept if business_id not in shortfall]
            if admitted:
                self._fill_expanding_campaigns(
                    segment.id, complete=False, pipeline_events=pipeline_events, job_id=job_id,
                    prepared_run=campaign, candidate_business_ids=frozenset(admitted), result_limit=remaining,
                )
            checked.update(batch)
            matched = self.session.scalar(count_matches) or 0
            self._set_search_progress(campaign.id, checked=len(checked), matched=matched)
        return matched

    def _check_fit(self, campaign, segment, business_ids, pipeline_events, job_id) -> set[str]:
        """Read each business's website against the search. Returns the businesses shown not to be the kind
        searched for; the answers to the run's word filters are kept for its leads."""
        if self.fit_checker is None or not business_ids:
            return set()
        findings = self._fit_findings.setdefault(campaign.id, {})
        rejected = self._fit_rejected.setdefault(campaign.id, set())
        room = FIT_CHECK_LIMIT - len(findings)
        candidates = [business_id for business_id in business_ids if business_id not in findings]
        if room <= 0 or not candidates:
            return rejected & set(business_ids)
        websites = dict(self.session.execute(select(BusinessModel.id, BusinessModel.website_url).where(
            BusinessModel.id.in_(candidates), BusinessModel.website_url.is_not(None))).all())
        targets = [business_id for business_id in candidates if (websites.get(business_id) or "").strip()][:room]
        if not targets:
            return rejected & set(business_ids)
        websites = {business_id: websites[business_id] for business_id in targets}
        inputs = campaign.source_inputs or {}
        criteria = list(inputs.get("website_criteria") or [])
        results = self.fit_checker.check(
            list(websites.items()),
            context=self._fit_context(campaign, segment), criteria=criteria, known=self._known_kinds(websites),
        )
        facts = BusinessAttributeRepository(self.session)
        now = utcnow()
        for business_id, result in results.items():
            findings[business_id] = result.findings
            if result.rejected_reason:
                rejected.add(business_id)
            page_url = result.page_url
            long_page_url = page_url is not None and len(page_url) > FIT_PAGE_URL_LIMIT
            if result.kind and result.kind_quote:
                # What the business is doesn't depend on the product: every product's search can reuse it.
                evidence = {"quote": result.kind_quote, "website": website_key(websites[business_id])}
                if long_page_url:
                    # Preserve the exact destination and use the requested URL in the bounded column.
                    evidence["page_url"] = page_url
                facts.upsert(business_id, BusinessAttributeValue(
                    key=BUSINESS_KIND_FACT, value=result.kind, observed_at=now,
                    expires_at=now + timedelta(days=BUSINESS_KIND_DAYS), source_provider=FIT_SOURCE,
                    source_url=websites[business_id] if long_page_url else page_url,
                    evidence=evidence,
                    evidence_hash=sha256(f"{FIT_SOURCE}:{business_id}:{result.kind}".encode()).hexdigest(),
                ))
            if result.checked:
                pipeline_events.create(
                    campaign_id=campaign.id, segment_id=segment.id, job_id=job_id,
                    stage="fit_check", event_type="website_read",
                    status="rejected" if result.rejected_reason else "kept", business_id=business_id,
                    item_key=business_id if long_page_url else page_url or business_id,
                    reason=result.rejected_reason or "",
                    response_payload={"page_url": page_url, "findings": [
                        {"label": item["label"], "status": item["status"]} for item in result.findings
                    ]},
                    commit=False,
                )
        self.session.commit()
        return rejected & set(business_ids)

    def _known_kinds(self, websites: dict[str, str | None]) -> dict[str, KnownKind]:
        """Saved answers to "what is this business", for businesses whose website is still the one read."""
        rows = self.session.scalars(select(BusinessAttributeModel).where(
            BusinessAttributeModel.business_id.in_(list(websites)),
            BusinessAttributeModel.attribute_key == BUSINESS_KIND_FACT,
            BusinessAttributeModel.expires_at > utcnow(),
        ))
        known = {}
        for row in rows:
            evidence = row.evidence if isinstance(row.evidence, dict) else {}
            current = website_key(websites.get(row.business_id))
            if row.value_text and evidence.get("quote") and current and evidence.get("website") == current:
                known[row.business_id] = KnownKind(row.value_text, evidence["quote"],
                                                  evidence.get("page_url") or row.source_url)
        return known

    def _fit_context(self, campaign, segment) -> dict:
        inputs = campaign.source_inputs or {}
        product = self.session.get(ProductModel, campaign.product_id)
        intent = inputs.get("search_intent") or {}
        # Each kind of business the search asked for, with the words it was searched by: a label alone
        # ("Travel and experience operators") reads narrower than what the search meant ("travel agencies").
        audiences = [
            {"kind": audience.get("label") or "", "searched_as": audience.get("keywords") or ""}
            for audience in (inputs.get("search_spec") or {}).get("audiences") or []
            if audience.get("selected") and audience.get("label")
        ] or [{"kind": label, "searched_as": ""}
              for label in intent.get("included_subcategories") or [intent.get("business_category") or ""]]
        return {
            "searched_for": audiences,
            "location": intent.get("location") or segment.market_label,
            # Only the filters are about the product; what kind of business this is doesn't depend on it.
            "product_sold_to_these_businesses": {
                "name": product.product_name if product else "",
                "description": (product.product_description or product.offer_summary or "") if product else "",
            },
        }

    def _preference_shortfall(self, campaign, business_ids) -> dict[str, tuple[int, int]]:
        inputs = campaign.source_inputs or {}
        max_age_days = int((inputs.get("business_index_contract") or {}).get("evidence_max_age_days") or 30)
        shortfall = preference_shortfall(
            self.session, business_ids, inputs.get("buyer_criteria", []),
            evidence_fresh_after=utcnow() - timedelta(days=max_age_days),
        )
        # Filters read from the website count the same way: a business not shown to meet them all waits.
        # One the run had no room to read counts every website filter as unchecked.
        read = self._fit_findings.get(campaign.id) or {}
        website_filters = len(inputs.get("website_criteria") or []) if self.fit_checker is not None else 0
        for business_id in business_ids:
            statuses = ([finding["status"] for finding in read[business_id]] if business_id in read
                        else ["unknown"] * website_filters)
            failed, unchecked = statuses.count("contradicted"), statuses.count("unknown")
            if failed or unchecked:
                before = shortfall.get(business_id, (0, 0))
                shortfall[business_id] = (before[0] + failed, before[1] + unchecked)
        return shortfall

    def _fill_held_back(self, campaign, segment, pipeline_events, job_id, matched: int) -> int:
        """Room left once every candidate was checked goes to held-back businesses: fewest failed filters
        first, then fewest unchecked."""
        held = self._held_back.pop(campaign.id, {})
        count_matches = select(func.count()).select_from(LeadModel).where(LeadModel.campaign_id == campaign.id)
        for standing in sorted(set(held.values())):
            remaining = campaign.max_leads - matched
            if remaining <= 0 or not self._prepared_run_active(campaign.id):
                break
            group = frozenset(business_id for business_id, value in held.items() if value == standing)
            self._fill_expanding_campaigns(
                segment.id, complete=False, pipeline_events=pipeline_events, job_id=job_id,
                prepared_run=campaign, candidate_business_ids=group, result_limit=remaining,
            )
            matched = self.session.scalar(count_matches) or 0
        return matched

    def _collect_website_facts(self, campaign_id, business_ids, keys, pipeline_events, segment_id, job_id) -> None:
        """Read the website facts a run filters on, for candidates that have a website and no fresh value.

        One crawl serves every fact: the collector keeps the page evidence and the
        next fact reads it back. A run checks at most WEBSITE_FACT_LIMIT websites.
        """
        checked = self._fact_checked.setdefault(campaign_id, set())
        room = WEBSITE_FACT_LIMIT - len(checked)
        if room <= 0:
            return
        definitions = list(self.session.scalars(select(SignalDefinitionModel).where(
            SignalDefinitionModel.key.in_(keys), SignalDefinitionModel.status == "active",
        )))
        if not definitions:
            return
        now = utcnow()
        fresh = set(self.session.execute(select(
            BusinessAttributeModel.business_id, BusinessAttributeModel.attribute_key,
        ).where(
            BusinessAttributeModel.business_id.in_(business_ids),
            BusinessAttributeModel.attribute_key.in_([definition.key for definition in definitions]),
            BusinessAttributeModel.expires_at > now,
        )).all())
        with_website = set(self.session.scalars(select(BusinessModel.id).where(
            BusinessModel.id.in_(business_ids), BusinessModel.website_url.is_not(None),
        )))
        targets = [
            business_id for business_id in business_ids
            if business_id in with_website and business_id not in checked
            and any((business_id, definition.key) not in fresh for definition in definitions)
        ][:room]
        if not targets:
            return
        checked.update(targets)
        collector = self.fact_collector or self._default_fact_collector()
        for definition in definitions:
            missing = [business_id for business_id in targets if (business_id, definition.key) not in fresh]
            if not missing:
                continue
            try:
                summary = collector.collect(definition.id, expected_version=definition.version, business_ids=missing)
            except Exception as error:  # A failed fact check leaves the fact unknown; the run goes on.
                self.session.rollback()
                logger.warning("website_fact_collection_failed key=%s error=%s", definition.key, error)
                summary = {"requested": len(missing), "claimed": 0, "error": str(error)[:300]}
            pipeline_events.create(
                campaign_id=campaign_id, segment_id=segment_id, job_id=job_id,
                stage="website_facts", event_type="fact_collection",
                status="failed" if summary.get("error") else "completed",
                reason=definition.key, response_payload=summary,
            )

    def _read_public_lists(self, campaign, segment, pipeline_events, job_id) -> None:
        """Read the lists the search switched on, reusing any read in the last few days."""
        inputs = campaign.source_inputs or {}
        spec = inputs.get("search_spec") or {}
        sources = [source for source in spec.get("sources") or [] if source.get("enabled")][:MAX_SOURCES_PER_RUN]
        if not sources:
            return
        since = utcnow() - timedelta(days=REUSE_DAYS)
        rows, to_read = [], []
        for source in sources:
            earlier = self.session.scalar(select(RunPipelineEventModel).where(
                RunPipelineEventModel.stage == "public_list", RunPipelineEventModel.event_type == "source_read",
                RunPipelineEventModel.status == "read", RunPipelineEventModel.item_key == source["url"],
                RunPipelineEventModel.created_at >= since,
            ).order_by(RunPipelineEventModel.created_at.desc()).limit(1))
            if earlier is not None:
                reused = rows_from_payload((earlier.response_payload or {}).get("rows"))
                reused = [replace(row, source_id=source["id"], source_name=source["name"]) for row in reused]
                rows.extend(reused)
                pipeline_events.create(
                    campaign_id=campaign.id, segment_id=segment.id, job_id=job_id, stage="public_list",
                    event_type="source_read", status="reused", item_key=source["url"], reason=source["name"],
                    response_payload={"rows": len(reused)},
                )
            else:
                to_read.append(source)
        if to_read and self.public_lists is not None:
            context = {
                "buyers": [audience.get("label") for audience in spec.get("audiences") or [] if audience.get("selected")],
                "place": segment.market_label, "search": inputs.get("buyer_search_prompt"),
            }
            try:
                found, reports = self.public_lists.read(to_read, context)
            except Exception as exc:  # The run goes on with its other sources.
                self.session.rollback()
                logger.warning("public list read failed for run %s: %s", campaign.id, exc)
                found, reports = [], []
            rows.extend(found)
            for report in reports:
                pipeline_events.create(
                    campaign_id=campaign.id, segment_id=segment.id, job_id=job_id, stage="public_list",
                    event_type="source_read", status=report.status, item_key=report.url, reason=report.name,
                    response_payload={
                        "pages": report.pages, "rejected": report.rejected, "error": report.error,
                        "rows": rows_to_payload([row for row in found if row.source_id == report.source_id]),
                    },
                )
        self._list_rows[campaign.id] = rows

    def _list_lookup_tasks(self, campaign) -> list[dict]:
        """One name search per list row, so listed businesses become leads, not only confirmations.

        At most LOOKUPS_PER_LEAD searches per lead asked for; rows with a recent dated event go first.
        """
        rows = self._list_rows.get(campaign.id) or []
        registry = getattr(self.registry, "provider_registry", None)
        if not rows or registry is None:
            return []
        inputs = campaign.source_inputs or {}
        spec = inputs.get("search_spec") or {}
        country = spec.get("country_code") or ""
        places = inputs.get("search_places") or []
        source = list_lookup_source(registry, country)
        if source is None:
            return []
        provider = source if source.adapter_kind == "google_places" else None
        web = None if provider else source
        now = utcnow()
        ordered = sorted(rows, key=lambda row: not is_recent_event(row.event_date, now))
        tasks, seen = [], set()
        for row in ordered:
            key = list_row_key(row)
            if key in seen:
                continue
            seen.add(key)
            where = row.address or (places[0] if places else "")
            query = f"{row.name} {where}".strip()
            if provider is not None:
                tasks.append(SourceTask(
                    provider_id=provider.id, query=query, max_results=1, stage=provider.stage,
                    priority=provider.priority, reason=f"Find {row.name}, listed in {row.source_name}.",
                    input={"search_queries": [query], "business_category": "", "location": where,
                           "website_policy": "any", "list_row_key": key},
                    config={"search_queries": [query], "website_policy": "any",
                            "region_code": normalize_places_region_code(country)},
                ).model_dump(mode="json"))
            else:
                tasks.append(SourceTask(
                    provider_id=web.id, query=query, max_results=1, stage=web.stage, priority=web.priority,
                    reason=f"Find {row.name}, listed in {row.source_name}.",
                    input={"business_category": "", "location": where, "country": country, "filters": {},
                           "verified_businesses": True, "list_row_key": key},
                ).model_dump(mode="json"))
            if len(tasks) >= campaign.max_leads * LOOKUPS_PER_LEAD:
                break
        return tasks

    def _apply_list_rows(self, campaign_id, business_ids, pipeline_events, segment_id, job_id) -> None:
        """Store a fact for each business a list row matches by website, phone, or name plus address."""
        applied = self._list_applied.setdefault(campaign_id, set())
        businesses = list(self.session.scalars(select(BusinessModel).where(BusinessModel.id.in_(business_ids))))
        attributes = BusinessAttributeRepository(self.session)
        now = utcnow()
        for business in businesses:
            for row in self._list_rows.get(campaign_id, []):
                if (business.id, row.source_id) in applied:
                    continue
                looked_up = self._list_lookups.get(campaign_id, {}).get(business.id) == list_row_key(row)
                strength = match_row(row, business, looked_up=looked_up)
                if strength is None:
                    continue
                applied.add((business.id, row.source_id))
                if strength == "strong":
                    attributes.upsert(business.id, BusinessAttributeValue(
                        **list_fact_for(row, now), expires_at=now + timedelta(days=30),
                    ))
                pipeline_events.create(
                    campaign_id=campaign_id, segment_id=segment_id, job_id=job_id, stage="public_list",
                    event_type="list_match", status=strength, business_id=business.id, reason=row.source_name,
                    response_payload={"listed_name": row.name, "source_url": row.source_url}, commit=False,
                )
        self.session.commit()

    def _default_fact_collector(self):
        from signal_collection.service import SignalCollectionService

        self.fact_collector = SignalCollectionService(
            self.session,
            timeout_seconds=min(float(getattr(self.auditor, "timeout_seconds", 12.0) or 12.0), 12.0),
            browser_render_endpoint=getattr(self.auditor, "browser_render_endpoint", None),
            browser_render_api_key=getattr(self.auditor, "browser_render_api_key", None),
        )
        return self.fact_collector

    def _finish_prepared_run(
        self, campaign, segment, tasks, pipeline_events, job_id, successful_sources,
        *, checked, already_seen, audited, matched,
    ) -> dict[str, Any]:
        active = self._prepared_run_active(campaign.id)
        unknown = set(self.session.scalars(select(RunPipelineEventModel.business_id).where(
            RunPipelineEventModel.campaign_id == campaign.id, RunPipelineEventModel.job_id == job_id,
            RunPipelineEventModel.stage == "index_match", RunPipelineEventModel.status == "unknown",
        )))
        lead_ids = list(self.session.scalars(select(LeadModel.id).where(LeadModel.campaign_id == campaign.id)))
        qualified = set(self.session.scalars(select(LeadModel.business_id).where(LeadModel.campaign_id == campaign.id)))
        self._set_search_progress(
            campaign.id, stage="finished", checked=len(checked), matched=matched,
            already_seen=len(already_seen), unverified=len(unknown - qualified),
        )
        pipeline_events.create(
            campaign_id=campaign.id, segment_id=segment.id, job_id=job_id,
            stage="final_output", event_type="output_snapshot", status="completed" if active else "paused",
            response_payload={"result_count": matched, "lead_ids": lead_ids},
        )
        self.session.execute(update(CampaignModel).where(
            CampaignModel.id == campaign.id, CampaignModel.status == CampaignStatus.EXPANDING.value,
        ).values(status=CampaignStatus.COMPLETED.value, completed_at=utcnow(), stage=CampaignStage.COMPLETE.value))
        self.session.commit()
        return {
            "segment_id": segment.id, "source_count": len(tasks), "successful_source_count": successful_sources,
            "business_count": len(checked | already_seen), "audited_business_count": len(audited),
            "filled_campaign_count": int(active),
        }

    @staticmethod
    def _record_pipeline_events(
        repository: RunPipelineEventRepository,
        campaigns: list[CampaignRead],
        *,
        commit: bool = True,
        **values: Any,
    ) -> None:
        for campaign in campaigns:
            repository.create(campaign_id=campaign.id, commit=False, **values)
        if campaigns and commit:
            repository.session.commit()

    def rebuild_source_plan(self, segment, product: ProductRead) -> None:
        provider_registry = getattr(self.registry, "provider_registry", None)
        if provider_registry is None:
            if self.discovery_config is None:
                return
            apify_sources = [
                source
                for source in self.discovery_config.get("apify_sources", [])
                if source.get("api_token")
                and source.get("actor_id")
                and (
                    source.get("input_template")
                    or source.get("search_url_template")
                    or source.get("input_kind")
                )
            ]
            provider_registry = SourceProviderRegistry.configured(
                google_places_configured=bool(
                    self.discovery_config.get("google_places_configured")
                ),
                search_configured=bool(self.discovery_config.get("search_configured")),
                openstreetmap_enabled=bool(
                    self.discovery_config.get("openstreetmap_enabled", True)
                ),
                apify_sources=apify_sources,
                source_templates=list(self.discovery_config.get("source_recipes", [])),
            )
        plan = SourceRequestCompiler(provider_registry).compile_auto(
            request=SourceRequestCreate(
                product_id=product.id,
                source="auto",
                prompt=f"{segment.niche.category} in {segment.market_label}",
                business_category=segment.niche.category or segment.niche.label,
                geography=segment.market_label,
                max_results=segment.target_business_count,
                run_immediately=False,
            ),
            product=product,
            intent=SourceRequestIntent(
                business_category=segment.niche.category or segment.niche.label,
                location=segment.market_label,
                search_query=(
                    f"{segment.niche.category or segment.niche.label} "
                    f"in {segment.market_label}"
                ),
                confidence=100,
                rationale="Reused the stored business-index segment scope.",
            ),
            website_policy="any",
        )
        segment.source_plan = [task.model_dump(mode="json") for task in plan.tasks]
        self.session.commit()

    def _expanding_campaigns(self, segment_id: str) -> list[CampaignRead]:
        rows = self.session.scalars(
            select(CampaignModel).where(CampaignModel.status == CampaignStatus.EXPANDING.value)
        )
        return [
            CampaignRead.model_validate(row)
            for row in rows
            if (row.source_inputs or {}).get("business_index_segment_id") == segment_id
            and not (row.source_inputs or {}).get("buyer_plan_version")
        ]

    def _audit_batch(self, segment, business_ids: list[str]) -> list[str]:
        if not business_ids:
            return []
        businesses = {
            business.id: business
            for business in self.session.scalars(
                select(BusinessModel).where(BusinessModel.id.in_(business_ids))
            )
        }
        observations = list(
            self.session.scalars(
                select(BusinessAttributeModel).where(
                    BusinessAttributeModel.business_id.in_(business_ids),
                    BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
                    BusinessAttributeModel.source.in_(
                        [
                            WEBSITE_AUDIT_SOURCE,
                            WEBSITE_PRESENCE_SOURCE,
                            "google_places",
                            "google_places_seed",
                        ]
                    ),
                )
                .order_by(BusinessAttributeModel.observed_at.desc())
            )
        )
        audited_ids = {
            observation.business_id
            for observation in observations
            if observation.source in {WEBSITE_AUDIT_SOURCE, WEBSITE_PRESENCE_SOURCE}
        }
        google_website_state: dict[str, bool] = {}
        for observation in observations:
            if observation.source not in {"google_places", "google_places_seed"}:
                continue
            google_website_state.setdefault(
                observation.business_id,
                _observation_has_website(observation.raw_payload),
            )
        google_missing_ids = {
            business_id
            for business_id, has_website in google_website_state.items()
            if not has_website
        }
        conflicting_website_ids = {
            business_id
            for business_id in google_missing_ids
            if businesses.get(business_id) is not None
            and bool(businesses[business_id].website_url)
        }
        positions = {business_id: index for index, business_id in enumerate(business_ids)}
        candidates = [
            business_id for business_id in business_ids if business_id in businesses
        ]
        candidates.sort(
            key=lambda business_id: _audit_candidate_priority(
                business_id,
                google_missing_ids=google_missing_ids,
                conflicting_website_ids=conflicting_website_ids,
                audited_ids=audited_ids,
                has_website=bool(businesses[business_id].website_url),
                position=positions[business_id],
            )
        )
        limit = min(max(int(segment.target_business_count or 25), 1), 25)
        return candidates[:limit]

    def _fill_expanding_campaigns(
        self,
        segment_id: str,
        *,
        complete: bool,
        pipeline_events: RunPipelineEventRepository | None = None,
        job_id: str | None = None,
        prepared_run: CampaignRead | None = None,
        candidate_business_ids: frozenset[str] | None = None,
        result_limit: int | None = None,
    ) -> int:
        segment = self.segments.get(segment_id)
        if segment is None:
            return 0
        filled = 0
        for campaign in [prepared_run] if prepared_run is not None else self._expanding_campaigns(segment_id):
            contract = (campaign.source_inputs or {}).get("business_index_contract") or {}
            try:
                opportunity_type = OpportunityType(
                    contract.get("opportunity_type") or OpportunityType.ANY.value
                )
            except ValueError:
                opportunity_type = OpportunityType.ANY
            max_age_days = int(contract.get("evidence_max_age_days") or 30)
            extra_findings = self._fit_findings.get(campaign.id) or {}
            website_criteria = (campaign.source_inputs or {}).get("website_criteria")
            if candidate_business_ids and website_criteria and self.fit_checker is not None:
                unverified = unverified_website_findings(website_criteria)
                extra_findings = {
                    business_id: extra_findings.get(business_id, unverified) for business_id in candidate_business_ids
                }
            rows, decisions = BusinessIndexSearchService(
                self.session
            ).search_with_diagnostics(
                BusinessIndexSearch(
                    niche_id=segment.niche_id,
                    market_key=segment.market_key,
                    opportunity_type=opportunity_type,
                    evidence_fresh_after=utcnow() - timedelta(days=max_age_days),
                    result_count=result_limit if result_limit is not None else campaign.max_leads,
                    contract=SearchContract.from_dict(contract.get("search_contract")),
                    contract_hash=str(
                        (campaign.source_inputs or {}).get("search_contract_hash") or ""
                    ),
                    candidate_business_ids=candidate_business_ids,
                    buyer_criteria=tuple((campaign.source_inputs or {}).get("buyer_criteria", [])),
                    evidence_order=order_from_inputs(campaign.source_inputs),
                    extra_findings=extra_findings,
                )
            )
            if pipeline_events is not None:
                for decision in decisions:
                    pipeline_events.create(
                        campaign_id=campaign.id,
                        segment_id=segment.id,
                        job_id=job_id,
                        stage="index_match",
                        event_type="index_decision",
                        status=str(decision["status"]),
                        business_id=str(decision["business_id"]),
                        item_key=str(
                            decision.get("company_name") or decision["business_id"]
                        ),
                        request_payload={
                            "opportunity_type": opportunity_type.value,
                            "evidence_max_age_days": max_age_days,
                        },
                        response_payload=decision,
                        reason=str(decision["reason"]),
                        commit=False,
                    )
                self.session.commit()
            self.campaigns.materialize_existing_matches(campaign.id, rows)
            if complete:
                self.campaigns.campaigns.update_status(
                    campaign.id, CampaignStatus.COMPLETED
                )
            filled += 1
        return filled

    @staticmethod
    def _scheduled_campaign(segment, product: ProductRead) -> CampaignRead:
        now = utcnow()
        return CampaignRead(
            id=f"scheduled:{segment.id}",
            product_id=product.id,
            name=f"Refresh {segment.market_label}",
            goal_type="learn",
            source_input=f"{segment.niche.category} in {segment.market_label}",
            source_inputs={"requested_result_count": segment.target_business_count},
            max_leads=max(25, segment.target_business_count),
            channels=["manual"],
            status=CampaignStatus.DRAFT,
            stage=CampaignStage.DISCOVERY,
            created_at=now,
            updated_at=now,
        )


def shared_index_product(segment) -> ProductRead:
    """Provide product-shaped provider context without assigning segment ownership."""
    now = utcnow()
    niche_label = segment.niche.label if segment.niche else "Local businesses"
    niche_category = (
        segment.niche.category if segment.niche and segment.niche.category else niche_label
    )
    return ProductRead(
        id=f"shared-index:{segment.id}",
        workspace_id=None,
        product_name=f"Shared {niche_label} index",
        target_customer=niche_category,
        target_geography=segment.market_label,
        qualification_criteria=[
            QualificationCriterion(
                label=f"Matches the {niche_label} index",
                required=True,
            )
        ],
        created_at=segment.created_at or now,
        updated_at=segment.updated_at or now,
    )


def _campaign_source(
    task: SourceTask,
    campaign_id: str,
    now: datetime,
    *,
    continuation_cursor: str | None = None,
) -> CampaignSourceRead:
    cursor_input = {"continuation_cursor": continuation_cursor} if continuation_cursor else {}
    return CampaignSourceRead(
        id=new_id("index_source"),
        campaign_id=campaign_id,
        slot=CampaignSourceSlot.DISCOVERY,
        provider_id=task.provider_id,
        mode=CampaignSourceMode.ACCUMULATE,
        input={"query": task.query, **task.input, **cursor_input},
        config={"limit": task.max_results, "stage": task.stage, **task.config, **cursor_input},
        priority=task.priority,
        enabled=True,
        budget_limit=task.budget_limit,
        created_at=now,
        updated_at=now,
    )


def _safe_task_request(task: SourceTask) -> dict[str, Any]:
    return {
        "query": task.query,
        "provider_id": task.provider_id,
        "quota": task.max_results,
        "stage": task.stage,
        "priority": task.priority,
        "input": _redact_secrets(task.input),
        "config": _redact_secrets(task.config),
        "reason": task.reason,
    }


def _redact_secrets(value: Any) -> Any:
    if isinstance(value, list):
        return [_redact_secrets(item) for item in value]
    if not isinstance(value, dict):
        return value
    redacted: dict[str, Any] = {}
    for key, item in value.items():
        normalized = str(key).lower().replace("-", "_")
        is_secret = any(
            part in normalized
            for part in ("api_key", "token", "secret", "password", "authorization")
        )
        redacted[str(key)] = "[redacted]" if is_secret else _redact_secrets(item)
    return redacted


def _round_robin_unique(
    provider_business_ids: list[list[str]],
    remaining_business_ids: list[str],
) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    longest = max((len(items) for items in provider_business_ids), default=0)
    for index in range(longest):
        for items in provider_business_ids:
            if index >= len(items):
                continue
            business_id = items[index]
            if business_id not in seen:
                ordered.append(business_id)
                seen.add(business_id)
    for business_id in remaining_business_ids:
        if business_id not in seen:
            ordered.append(business_id)
            seen.add(business_id)
    return ordered


def _canonical_website_url(
    value: str | None, *, provider_id: str, source_owns_website: bool = False,
) -> str | None:
    if not source_owns_website and provider_id not in {"google_places", "openstreetmap"}:
        return None
    return value


def _canonical_contact_email(value: str | None, *, provider_id: str, raw: dict | None = None) -> str | None:
    """An email the business itself published: its map listing, or its own website as read by the web
    search's site check (which keeps only emails on the site's domain or a personal mailbox). A plain
    search result's email may be a directory's, so it never counts."""
    if provider_id == "openstreetmap":
        return value
    if provider_id == CONFIGURED_SEARCH_PROVIDER_ID and (raw or {}).get("business_proof"):
        return value
    return None


def _audit_candidate_priority(
    business_id: str,
    *,
    google_missing_ids: set[str],
    conflicting_website_ids: set[str],
    audited_ids: set[str],
    has_website: bool,
    position: int,
) -> tuple[bool, bool, bool, bool, int]:
    return (
        business_id not in conflicting_website_ids,
        business_id not in google_missing_ids,
        business_id in audited_ids,
        has_website,
        position,
    )


def _observation_has_website(raw: dict[str, Any]) -> bool:
    stack: list[object] = [raw]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"website_url", "websiteUri"} and isinstance(item, str):
                    if item.strip():
                        return True
                stack.append(item)
        elif isinstance(value, list):
            stack.extend(value)
    return False


def _indexed_row(
    row: dict[str, Any],
    *,
    task: SourceTask,
    segment_id: str,
    niche_id: str,
    market_label: str,
    fetched_at: datetime,
) -> dict[str, Any]:
    result = SearchResult.model_validate(row)
    raw = {
        **(result.raw or {}),
        "provider_id": task.provider_id,
        "query": task.query,
        "source_query": task.query,
        "source_url": (result.raw or {}).get("source_url") or result.url,
        "fetched_at": fetched_at.isoformat(),
        "provider_payload": result.model_dump(mode="json"),
        "business_index_segment_id": segment_id,
        "source_input": {
            "niche_id": niche_id,
            "business_category": task.input.get("business_category") or task.query,
            "location": task.input.get("location") or market_label,
            "query": task.query,
            "source_request_intent": {
                "niche_id": niche_id,
                "business_category": task.input.get("business_category") or task.query,
                "location": task.input.get("location") or market_label,
            },
        },
        "niche_id": niche_id,
    }
    if task.provider_id == CONFIGURED_SEARCH_PROVIDER_ID:
        raw.pop(DISCOVERY_PROVIDER_KEY, None)
        if web_search_has_business_proof(raw):
            raw[DISCOVERY_PROVIDER_KEY] = task.provider_id
    return {**result.model_dump(mode="json"), "source": task.provider_id, "raw": raw}


def _source_state_key(task: SourceTask, index: int) -> str:
    recipe = str(task.input.get("source_recipe_id") or "").strip()
    return f"{task.provider_id}:{recipe or index}"


def _opportunity_policy(source_plan: list[dict[str, Any]]) -> str:
    for task in source_plan or []:
        config = task.get("config") if isinstance(task, dict) else None
        if isinstance(config, dict) and config.get("website_policy"):
            return str(config["website_policy"])
    return "any"


def _source_external_id(result: SearchResult) -> str | None:
    raw = result.raw or {}
    provider_payload = raw.get("provider_payload")
    payload_raw = provider_payload.get("raw") if isinstance(provider_payload, dict) else None
    candidates = (
        raw.get("external_id"),
        raw.get("place_id"),
        raw.get("placeId"),
        raw.get("id"),
        payload_raw.get("id") if isinstance(payload_raw, dict) else None,
        payload_raw.get("placeId") if isinstance(payload_raw, dict) else None,
        result.url,
    )
    for value in candidates:
        if value is not None and str(value).strip():
            return str(value).strip()[:500]
    return None
