from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, load_only
from pydantic import BaseModel, Field

from audience_runs.schemas import AudienceLeadRead
from audience_runs.service import AudienceRunService
from db.models import (
    AudienceResultModel,
    BusinessModel,
    ContactSuppressionModel,
    LeadEvaluationModel,
    LeadModel,
    LeadOutcomeModel,
    ProductModel,
    TerritoryModel,
)
from leads.assessment import normalize_review
from leads.schemas import LeadRead, WorkspaceLeadCounts
from leads.evaluated import current_evaluation_conditions, reviewable_business_ids
from outcomes.follow_ups import OUTREACH_ZONE, REPLYABLE, display_stage
from outcomes.policy import CONTACT_ATTEMPT_OUTCOMES
from shared.utils import utcnow


WorkspaceLeadView = Literal["inbox", "shortlisted", "contacted", "dismissed", "this_week", "all"]


def _datetime_key(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class LeadWebsiteFinding(BaseModel):
    id: str
    label: str
    observation: str


class LeadWebsiteSummary(BaseModel):
    findings: list[LeadWebsiteFinding]
    website_detail: str


class WorkspaceLeadPage(BaseModel):
    items: list[LeadRead | AudienceLeadRead]
    total: int
    limit: int
    offset: int
    counts: WorkspaceLeadCounts
    follow_ups_due: int = 0
    evaluations: dict[str, LeadWebsiteSummary] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Candidate:
    kind: Literal["lead", "audience_result"]
    model_id: str
    key: str
    audience_result_id: str | None
    review_status: str
    shortlisted_at: datetime | None
    contacted_at: datetime | None
    contact_policy_status: str
    created_at: datetime
    updated_at: datetime
    searchable: str
    outreach_stage: str | None = None
    due_at: datetime | None = None

    @property
    def dismissed(self) -> bool:
        return self.review_status == "not_fit" or self.contact_policy_status != "allowed"

    @property
    def priority(self) -> tuple[int, int, int, float]:
        return (
            int(self.shortlisted_at is not None),
            int(self.contacted_at is not None),
            int(self.kind == "audience_result"),
            self.updated_at.timestamp(),
        )


class WorkspaceLeadService:
    """One read model for workspace counts and paginated lead lists."""

    def __init__(self, session: Session, *, workspace_id: str) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self._touches: tuple[set[str], set[str]] | None = None

    def _logged_touches(self) -> tuple[set[str], set[str]]:
        """Lead IDs with a logged reply-worthy touch, and with any logged attempt."""
        if self._touches is None:
            rows = self.session.execute(
                select(LeadOutcomeModel.lead_id, LeadOutcomeModel.outcome).where(
                    LeadOutcomeModel.workspace_id == self.workspace_id,
                    LeadOutcomeModel.outcome.in_(CONTACT_ATTEMPT_OUTCOMES),
                    LeadOutcomeModel.channel != "other",
                ).distinct()
            ).all()
            replyable = {value.value for value in REPLYABLE}
            self._touches = (
                {row.lead_id for row in rows if row.outcome in replyable},
                {row.lead_id for row in rows},
            )
        return self._touches

    def _stage(self, lead_id: str | None, stored: str | None, latest_outcome: str | None,
               contacted_at: datetime | None) -> str | None:
        replied, attempted = self._logged_touches() if contacted_at else (set(), set())
        return display_stage(
            stored, latest_outcome, contacted=contacted_at is not None,
            has_reply_touch=lead_id in replied, has_attempt=lead_id in attempted,
        )

    def counts(self) -> WorkspaceLeadCounts:
        return self._counts(self._visible_candidates())

    def page(
        self,
        *,
        view: WorkspaceLeadView = "inbox",
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
        follow_up: bool = False,
        outreach_stage: str | None = None,
        sort_due: bool = False,
        include_evaluations: bool = False,
    ) -> WorkspaceLeadPage:
        canonical = self._visible_candidates()
        filtered = self._filter(canonical, view, search)
        today = utcnow().astimezone(OUTREACH_ZONE).date()
        def is_due(item: _Candidate) -> bool:
            return bool(item.due_at and _datetime_key(item.due_at).astimezone(OUTREACH_ZONE).date() <= today)

        if view == "contacted":
            if follow_up:
                filtered = [item for item in filtered if is_due(item)]
            if outreach_stage:
                filtered = [item for item in filtered if (item.outreach_stage or "awaiting_reply") == outreach_stage]
        filtered.sort(key=lambda item: (item.updated_at, item.model_id), reverse=True)
        if view == "contacted" and (sort_due or follow_up):
            filtered.sort(key=lambda item: _datetime_key(item.due_at) if item.due_at else datetime.max.replace(tzinfo=timezone.utc))
        selected = filtered[offset : offset + limit]
        items = self._serialize(selected)
        return WorkspaceLeadPage(
            items=items,
            total=len(filtered),
            limit=limit,
            offset=offset,
            counts=self._counts(canonical),
            follow_ups_due=sum(is_due(item) for item in canonical if self._matches_view(item, "contacted")),
            evaluations=self._page_evaluations(items) if include_evaluations and view == "inbox" else {},
        )

    def _page_evaluations(self, items: list[LeadRead | AudienceLeadRead]) -> dict[str, LeadWebsiteSummary]:
        business_ids = {item.business_id for item in items if item.business_id}
        if not business_ids:
            return {}
        stored = self.session.execute(
            select(LeadEvaluationModel.business_id, LeadEvaluationModel.review, LeadEvaluationModel.website_url)
            .join(BusinessModel, BusinessModel.id == LeadEvaluationModel.business_id)
            .where(
                LeadEvaluationModel.workspace_id == self.workspace_id,
                LeadEvaluationModel.business_id.in_(business_ids),
                LeadEvaluationModel.verdict == "qualified",
                *current_evaluation_conditions(),
            )
        )
        summaries = {}
        for row in stored:
            if row.review.get("verdict_stale"):
                continue
            review = normalize_review(row.review, stored_url=row.website_url)
            summaries[row.business_id] = LeadWebsiteSummary(
                findings=review["findings"], website_detail=review["assessment"]["website_detail"],
            )
        return summaries

    def _visible_candidates(self) -> list[_Candidate]:
        canonical = self._canonical_candidates()
        reviewable = set(self.session.scalars(reviewable_business_ids(self.workspace_id)))
        return [
            item for item in canonical
            if not self._matches_view(item, "inbox") or (
                item.key.startswith("business:") and item.key.removeprefix("business:") in reviewable
            )
        ]

    def evaluation_targets(
        self, *, search: str | None = None, lead_ids: list[str] | None = None,
    ) -> list[str]:
        if lead_ids is None:
            canonical = self._canonical_candidates()
        else:
            requested = set(lead_ids)
            candidates = [*self._audience_candidates(), *self._legacy_candidates()]
            keys = {item.key for item in candidates if item.model_id in requested}
            canonical = self._canonical_candidates(
                [item for item in candidates if item.key in keys]
            )
        return sorted(item.key for item in self._filter(canonical, "inbox", search))

    def _filter(
        self, candidates: list[_Candidate], view: WorkspaceLeadView, search: str | None,
    ) -> list[_Candidate]:
        needle = (search or "").strip().casefold()
        return [
            item for item in candidates
            if self._matches_view(item, view) and (not needle or needle in item.searchable)
        ]

    def _serialize(self, selected: list[_Candidate]) -> list[LeadRead | AudienceLeadRead]:
        if not selected:
            return []
        audience_result_ids = [
            candidate.model_id
            for candidate in selected
            if candidate.kind == "audience_result"
        ]
        legacy_lead_ids = {
            candidate.model_id for candidate in selected if candidate.kind == "lead"
        }
        audience_results = {
            result.id: (result, audience, business, lead)
            for result, audience, business, lead in (
                self.session.execute(
                    select(AudienceResultModel, TerritoryModel, BusinessModel, LeadModel)
                    .join(TerritoryModel, AudienceResultModel.audience_id == TerritoryModel.id)
                    .outerjoin(BusinessModel, AudienceResultModel.business_id == BusinessModel.id)
                    .outerjoin(LeadModel, AudienceResultModel.outreach_lead_id == LeadModel.id)
                    .options(
                        load_only(TerritoryModel.id, TerritoryModel.workspace_id, TerritoryModel.product_id),
                        load_only(BusinessModel.id, BusinessModel.display_name, BusinessModel.website_url, BusinessModel.phone),
                    )
                    .where(AudienceResultModel.id.in_(audience_result_ids))
                )
                if audience_result_ids
                else []
            )
        }
        leads = {
            lead.id: lead
            for _, _, _, lead in audience_results.values() if lead is not None
        }
        if remaining_lead_ids := legacy_lead_ids - leads.keys():
            leads.update(
                (lead.id, lead) for lead in
                self.session.scalars(
                    select(LeadModel).where(LeadModel.id.in_(remaining_lead_ids))
                )
            )
        contacted_ids = [lead.id for lead in leads.values() if lead.last_contacted_at]
        last_touches = {}
        visited = set()
        if contacted_ids:
            touches = select(
                LeadOutcomeModel.lead_id, LeadOutcomeModel.channel, LeadOutcomeModel.occurred_at,
                func.row_number().over(
                    partition_by=LeadOutcomeModel.lead_id,
                    order_by=(LeadOutcomeModel.occurred_at.desc(), LeadOutcomeModel.created_at.desc(), LeadOutcomeModel.id.desc()),
                ).label("position"),
            ).where(
                LeadOutcomeModel.lead_id.in_(contacted_ids),
                LeadOutcomeModel.outcome.in_(CONTACT_ATTEMPT_OUTCOMES),
                LeadOutcomeModel.channel != "other",
            ).subquery()
            last_touches = {
                row.lead_id: row for row in self.session.execute(select(touches).where(touches.c.position == 1))
            }
            visited = set(self.session.scalars(select(LeadOutcomeModel.lead_id).where(
                LeadOutcomeModel.lead_id.in_(contacted_ids),
                LeadOutcomeModel.outcome == "demo_visit",
                LeadOutcomeModel.details["visit_class"].as_string() == "tagged",
            ).distinct()))
        product_ids = {audience.product_id for _, audience, _, _ in audience_results.values()}
        suppressions = (
            list(
                self.session.scalars(
                    select(ContactSuppressionModel).where(
                        or_(
                            ContactSuppressionModel.scope == "global",
                            ContactSuppressionModel.workspace_id == self.workspace_id,
                            ContactSuppressionModel.product_id.in_(product_ids),
                        )
                    )
                )
            )
            if audience_results
            else []
        )
        audience_service = AudienceRunService(self.session, workspace_id=self.workspace_id)
        items: list[LeadRead | AudienceLeadRead] = []
        for candidate in selected:
            if candidate.kind == "audience_result":
                result, audience, business, lead = audience_results[candidate.model_id]
                applicable_suppressions = [
                    suppression
                    for suppression in suppressions
                    if suppression.scope == "global"
                    or (
                        suppression.scope == "workspace"
                        and suppression.workspace_id == self.workspace_id
                    )
                    or suppression.product_id == audience.product_id
                ]
                item = audience_service._lead_read(
                    result,
                    audience=audience,
                    business=business,
                    lead=lead,
                    suppressions=applicable_suppressions,
                    preloaded=True,
                ).model_dump()
            else:
                item = LeadRead.model_validate(leads[candidate.model_id]).model_dump()
            item["shortlisted_at"] = candidate.shortlisted_at
            item["last_contacted_at"] = candidate.contacted_at
            item["audience_result_id"] = candidate.audience_result_id
            if candidate.key.startswith("business:"):
                item["business_id"] = candidate.key.removeprefix("business:")
            item["review_status"] = candidate.review_status
            item["contact_policy_status"] = candidate.contact_policy_status
            item["outreach_stage"] = candidate.outreach_stage
            item["next_follow_up_at"] = candidate.due_at
            lead_id = item.get("outreach_lead_id") or candidate.model_id
            if touch := last_touches.get(lead_id):
                item["last_touch_at"] = touch.occurred_at
                item["last_touch_channel"] = touch.channel
            item["demo_visited"] = lead_id in visited
            items.append(
                AudienceLeadRead.model_validate(item)
                if candidate.kind == "audience_result"
                else LeadRead.model_validate(item)
            )
        return items

    def _canonical_candidates(self, candidates: list[_Candidate] | None = None) -> list[_Candidate]:
        if candidates is None:
            candidates = [*self._audience_candidates(), *self._legacy_candidates()]
        canonical: dict[str, _Candidate] = {}
        for candidate in candidates:
            current = canonical.get(candidate.key)
            if current is None:
                canonical[candidate.key] = candidate
                continue
            representative = candidate if candidate.priority > current.priority else current
            canonical[candidate.key] = replace(
                representative,
                review_status=(
                    "not_fit" if current.dismissed or candidate.dismissed
                    else representative.review_status
                ),
                shortlisted_at=current.shortlisted_at or candidate.shortlisted_at,
                contacted_at=current.contacted_at or candidate.contacted_at,
                audience_result_id=(
                    representative.audience_result_id
                    or current.audience_result_id
                    or candidate.audience_result_id
                ),
                contact_policy_status=(
                    current.contact_policy_status
                    if current.contact_policy_status != "allowed"
                    else candidate.contact_policy_status
                ),
                due_at=representative.due_at,
                outreach_stage=representative.outreach_stage,
                created_at=min(
                    current.created_at,
                    candidate.created_at,
                    key=_datetime_key,
                ),
                updated_at=max(
                    current.updated_at,
                    candidate.updated_at,
                    key=_datetime_key,
                ),
                searchable=f"{current.searchable} {candidate.searchable}",
            )
        return list(canonical.values())

    def _audience_candidates(self) -> list[_Candidate]:
        selected = self.session.execute(
            select(
                AudienceResultModel.id,
                AudienceResultModel.business_id,
                AudienceResultModel.outreach_lead_id,
                AudienceResultModel.created_at,
                AudienceResultModel.updated_at,
                AudienceResultModel.match_snapshot["title"].as_string().label("title"),
                AudienceResultModel.match_snapshot["geography"].as_string().label("geography"),
                AudienceResultModel.match_snapshot["snippet"].as_string().label("snippet"),
                LeadModel.review_status,
                LeadModel.shortlisted_at,
                LeadModel.last_contacted_at,
                LeadModel.contact_policy_status,
                LeadModel.outreach_stage,
                LeadModel.latest_outcome,
                LeadModel.next_follow_up_at,
            )
            .join(TerritoryModel, AudienceResultModel.audience_id == TerritoryModel.id)
            .outerjoin(LeadModel, AudienceResultModel.outreach_lead_id == LeadModel.id)
            .where(
                TerritoryModel.workspace_id == self.workspace_id,
                TerritoryModel.status != "archived",
                or_(AudienceResultModel.rank_position >= 1, AudienceResultModel.outreach_lead_id.is_not(None)),
            )
        ).all()
        candidates: list[_Candidate] = []
        for item in selected:
            policy = item.contact_policy_status or "allowed"
            contacted_at = item.last_contacted_at
            searchable = " ".join(
                str(value or "")
                for value in (
                    item.title,
                    item.geography,
                    item.snippet,
                )
            ).casefold()
            candidates.append(
                _Candidate(
                    kind="audience_result",
                    model_id=item.id,
                    key=f"business:{item.business_id}",
                    audience_result_id=item.id,
                    review_status=item.review_status or "unreviewed",
                    shortlisted_at=item.shortlisted_at,
                    contacted_at=contacted_at,
                    contact_policy_status=policy,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                    searchable=searchable,
                    outreach_stage=self._stage(
                        item.outreach_lead_id, item.outreach_stage, item.latest_outcome, contacted_at,
                    ),
                    due_at=item.next_follow_up_at,
                )
            )
        return candidates

    def _legacy_candidates(self) -> list[_Candidate]:
        leads = self.session.execute(
            select(
                LeadModel.id,
                LeadModel.business_id,
                LeadModel.company_name,
                LeadModel.geography,
                LeadModel.description,
                LeadModel.review_status,
                LeadModel.shortlisted_at,
                LeadModel.last_contacted_at,
                LeadModel.latest_outcome_at,
                LeadModel.outreach_stage,
                LeadModel.latest_outcome,
                LeadModel.next_follow_up_at,
                LeadModel.contact_policy_status,
                LeadModel.created_at,
                LeadModel.updated_at,
            )
            .join(ProductModel, ProductModel.id == LeadModel.product_id)
            .where(ProductModel.workspace_id == self.workspace_id)
        ).all()
        linked_results = {}
        lead_ids = [lead.id for lead in leads]
        if lead_ids:
            rows = self.session.execute(
                select(
                    AudienceResultModel.outreach_lead_id,
                    AudienceResultModel.business_id,
                    AudienceResultModel.id,
                    AudienceResultModel.updated_at,
                )
                .join(TerritoryModel, TerritoryModel.id == AudienceResultModel.audience_id)
                .where(
                    TerritoryModel.workspace_id == self.workspace_id,
                    AudienceResultModel.outreach_lead_id.in_(lead_ids),
                )
                .order_by(AudienceResultModel.updated_at.desc())
            ).all()
            for result in rows:
                if result.outreach_lead_id:
                    linked_results.setdefault(result.outreach_lead_id, result)
        return [
            _Candidate(
                kind="lead",
                model_id=lead.id,
                key=(
                    f"business:{lead.business_id or linked_results[lead.id].business_id}"
                    if lead.business_id or lead.id in linked_results
                    else f"lead:{lead.id}"
                ),
                audience_result_id=(
                    linked_results[lead.id].id if lead.id in linked_results else None
                ),
                review_status=lead.review_status,
                shortlisted_at=lead.shortlisted_at,
                contacted_at=lead.last_contacted_at,
                contact_policy_status=lead.contact_policy_status,
                created_at=lead.created_at,
                updated_at=lead.updated_at,
                outreach_stage=self._stage(
                    lead.id, lead.outreach_stage, lead.latest_outcome, lead.last_contacted_at,
                ),
                due_at=lead.next_follow_up_at,
                searchable=" ".join(
                    value or "" for value in (lead.company_name, lead.geography, lead.description)
                ).casefold(),
            )
            for lead in leads
        ]

    @staticmethod
    def _matches_view(candidate: _Candidate, view: WorkspaceLeadView) -> bool:
        if view == "contacted":
            return candidate.contacted_at is not None and (not candidate.dismissed or candidate.outreach_stage == "lost")
        if view == "dismissed":
            return candidate.dismissed
        if candidate.dismissed:
            return False
        if view == "shortlisted":
            return (
                candidate.shortlisted_at is not None
                and candidate.contacted_at is None
            )
        if view == "inbox":
            return (
                candidate.shortlisted_at is None
                and candidate.contacted_at is None
            )
        if view == "this_week":
            created_at = candidate.created_at
            cutoff = datetime.now(timezone.utc) - timedelta(days=7)
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            return created_at >= cutoff
        return True

    @staticmethod
    def _counts(candidates: list[_Candidate]) -> WorkspaceLeadCounts:
        active = [item for item in candidates if not item.dismissed]
        inbox = [
            item
            for item in active
            if item.shortlisted_at is None and item.contacted_at is None
        ]
        return WorkspaceLeadCounts(
            leads=len(inbox),
            shortlisted=sum(
                item.shortlisted_at is not None and item.contacted_at is None
                for item in active
            ),
            contacted=sum(WorkspaceLeadService._matches_view(item, "contacted") for item in candidates),
            dismissed=sum(item.dismissed for item in candidates),
            all=len(candidates),
        )
