from __future__ import annotations

from collections import defaultdict
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, aliased, load_only
from pydantic import BaseModel, Field

from audience_runs.schemas import AudienceLeadRead
from audience_runs.service import AudienceRunService
from business_attributes.eligibility import DEFAULT_MINIMUM_FACT_CONFIDENCE, eligible_fact_condition
from db.models import (
    AudienceResultModel,
    BusinessAttributeModel,
    BusinessModel,
    CampaignModel,
    ContactModel,
    ContactSuppressionModel,
    LeadEvaluationModel,
    LeadModel,
    LeadOutcomeModel,
    ProductModel,
    TerritoryModel,
)
from leads.assessment import normalize_review
from leads.evaluated import current_evaluation_conditions, reviewable_business_ids
from leads.opportunity import (
    EMPTY_OPPORTUNITY_KEY,
    OPPORTUNITY_SORT_VERSION,
    make_opportunity_key,
    opportunity_findings,
)
from leads.schemas import ContactVerificationStatus, LeadRead, WorkspaceLeadCounts
from outcomes.follow_ups import OUTREACH_ZONE, REPLYABLE, display_stage
from outcomes.policy import CONTACT_ATTEMPT_OUTCOMES
from products.lead_workflow import saved_search_workflow
from shared.utils import utcnow
from suppressions.repository import SUPPRESSED_STATUSES, normalize_domain, normalize_email, normalize_phone
from tools.verify import EMAIL_RE


WorkspaceLeadView = Literal["inbox", "shortlisted", "contacted", "dismissed", "this_week", "all"]
WorkspaceLeadSort = Literal["recent", "opportunity"]
WorkspaceLeadWebsiteFilter = Literal["all", "has_website", "no_website"]


def _datetime_key(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class LeadWebsiteFinding(BaseModel):
    id: str
    label: str
    observation: str


class LeadWebsiteSummary(BaseModel):
    findings: list[LeadWebsiteFinding]
    website_detail: str


class LeadOpportunitySummary(BaseModel):
    contactable: bool
    website: Literal["has_website", "no_website"] | None
    reasons: list[LeadWebsiteFinding]


class WorkspaceLeadPage(BaseModel):
    items: list[LeadRead | AudienceLeadRead]
    total: int
    limit: int
    offset: int
    counts: WorkspaceLeadCounts
    follow_ups_due: int = 0
    evaluations: dict[str, LeadWebsiteSummary] = Field(default_factory=dict)
    opportunities: dict[str, LeadOpportunitySummary] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Candidate:
    kind: Literal["lead", "audience_result"]
    model_id: str
    key: str
    product_id: str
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
    contact_email: str | None = None
    email_status: str | None = None
    qualifying_match: bool = False
    attribute_search: bool = False
    maps_only: bool = False

    @property
    def business_id(self) -> str:
        return self.key.removeprefix("business:") if self.key.startswith("business:") else ""

    @property
    def dismissed(self) -> bool:
        return self.review_status == "not_fit" or self.contact_policy_status != "allowed"

    @property
    def priority(self) -> tuple[int, int, int, int, float]:
        return (
            int(self.shortlisted_at is not None),
            int(self.contacted_at is not None),
            int(self.qualifying_match),
            int(self.kind == "audience_result"),
            self.updated_at.timestamp(),
        )


@dataclass(frozen=True, slots=True)
class _Opportunity:
    key: str
    evaluated_at: datetime
    website: Literal["has_website", "no_website"] | None
    domain: str | None
    phone: str | None
    contact_form: str | None


class WorkspaceLeadService:
    """One read model for workspace counts and paginated lead lists."""

    def __init__(self, session: Session, *, workspace_id: str) -> None:
        self.session = session
        self.workspace_id = workspace_id
        self._touches: tuple[set[str], set[str]] | None = None
        self.attribute_products = set(session.scalars(select(ProductModel.id).where(
            ProductModel.workspace_id == workspace_id, ProductModel.lead_workflow.is_not(None),
        )))

    def _uses_attributes(self, item):
        return item.product_id in self.attribute_products or bool(
            getattr(item, "attribute_search", False) or getattr(item, "lead_match", None)
        )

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

    def overview_counts(self) -> tuple[WorkspaceLeadCounts, dict[str, WorkspaceLeadCounts]]:
        candidates = self._visible_candidates()
        by_product: dict[str, list[_Candidate]] = defaultdict(list)
        for candidate in candidates:
            by_product[candidate.product_id].append(candidate)
        return self._counts(candidates), {
            product_id: self._counts(rows) for product_id, rows in by_product.items()
        }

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
        sort: WorkspaceLeadSort = "recent",
        website: WorkspaceLeadWebsiteFilter = "all",
        product_id: str | None = None,
        created_after: datetime | None = None,
        run_id: str | None = None,
    ) -> WorkspaceLeadPage:
        canonical = self._visible_candidates(product_id=product_id)
        if run_id is not None:
            # One search's leads: the businesses its leads point at, with counts for just those.
            keys = self._run_keys(run_id)
            canonical = [item for item in canonical if item.key in keys]
        filtered = self._filter(canonical, view, search)
        if created_after is not None:
            filtered = [item for item in filtered if _datetime_key(item.created_at) > _datetime_key(created_after)]
        today = utcnow().astimezone(OUTREACH_ZONE).date()
        def is_due(item: _Candidate) -> bool:
            return bool(item.due_at and _datetime_key(item.due_at).astimezone(OUTREACH_ZONE).date() <= today)

        if view == "contacted":
            if follow_up:
                filtered = [item for item in filtered if is_due(item)]
            if outreach_stage:
                filtered = [item for item in filtered if (item.outreach_stage or "awaiting_reply") == outreach_stage]
        by_opportunity = view == "inbox" and sort == "opportunity"
        opportunity_rows = (
            self._opportunity_rows(filtered) if view == "inbox" and (by_opportunity or website != "all") else {}
        )
        if view == "inbox" and website != "all":
            filtered = [
                item for item in filtered
                if not self._uses_attributes(item)
                and (row := opportunity_rows.get(item.business_id)) and row.website == website
            ]
        contactable: set[str] = set()
        if by_opportunity:
            contactable = self._contactable_candidates(filtered, opportunity_rows)
            filtered.sort(key=lambda item: item.model_id)
            filtered.sort(
                key=lambda item: self._opportunity_order(item, opportunity_rows, contactable),
                reverse=True,
            )
        else:
            filtered.sort(key=lambda item: (item.updated_at, item.model_id), reverse=True)
        if view == "contacted" and (sort_due or follow_up):
            filtered.sort(key=lambda item: _datetime_key(item.due_at) if item.due_at else datetime.max.replace(tzinfo=timezone.utc))
        selected = filtered[offset : offset + limit]
        items = self._serialize(selected)
        reviews = self._page_reviews(items) if view == "inbox" and (include_evaluations or by_opportunity) else {}
        return WorkspaceLeadPage(
            items=items,
            total=len(filtered),
            limit=limit,
            offset=offset,
            counts=self._counts(canonical),
            follow_ups_due=sum(is_due(item) for item in canonical if self._matches_view(item, "contacted")),
            evaluations={
                business_id: LeadWebsiteSummary(
                    findings=review["findings"], website_detail=review["assessment"]["website_detail"],
                )
                for business_id, review in reviews.items()
            } if include_evaluations else {},
            opportunities={
                item.business_id: LeadOpportunitySummary(
                    contactable=item.model_id in contactable,
                    website=opportunity_rows[item.business_id].website,
                    reasons=(
                        reviews[item.business_id]["findings"]
                        if opportunity_rows[item.business_id].website == "no_website"
                        else opportunity_findings(reviews[item.business_id])[:2]
                    ),
                )
                for item in selected if not self._uses_attributes(item)
                and item.business_id in opportunity_rows and item.business_id in reviews
            } if by_opportunity else {},
        )

    def _page_reviews(self, items: list[LeadRead | AudienceLeadRead]) -> dict[str, dict]:
        business_ids = {
            item.business_id for item in items
            if item.business_id and not self._uses_attributes(item)
        }
        if not business_ids:
            return {}
        stored = self.session.execute(
            select(LeadEvaluationModel.business_id, LeadEvaluationModel.review, LeadEvaluationModel.website_url)
            .join(BusinessModel, BusinessModel.id == LeadEvaluationModel.business_id)
            .where(
                LeadEvaluationModel.workspace_id == self.workspace_id,
                LeadEvaluationModel.business_id.in_(business_ids),
                LeadEvaluationModel.verdict == "qualified",
                *current_evaluation_conditions(independent=bool(self.session.info.get("google_places_paused"))),
            )
        )
        return {
            row.business_id: normalize_review(row.review, stored_url=row.website_url)
            for row in stored if not row.review.get("verdict_stale")
        }

    def _opportunity_order(self, item: _Candidate, rows: dict[str, _Opportunity], contactable: set[str]):
        row = rows.get(item.business_id) if not self._uses_attributes(item) else None
        return (
            item.model_id in contactable,
            row.key if row else EMPTY_OPPORTUNITY_KEY,
            _datetime_key(row.evaluated_at) if row else datetime.min.replace(tzinfo=timezone.utc),
        )

    def _opportunity_rows(self, candidates: list[_Candidate]) -> dict[str, _Opportunity]:
        business_ids = {
            item.business_id for item in candidates
            if item.business_id and not self._uses_attributes(item)
        }
        if not business_ids:
            return {}
        evaluation = LeadEvaluationModel
        form = aliased(BusinessAttributeModel)
        stale_key = or_(
            evaluation.opportunity_sort_version.is_distinct_from(OPPORTUNITY_SORT_VERSION),
            evaluation.opportunity_key.is_(None),
        )
        rows = self.session.execute(
            select(
                evaluation.business_id, evaluation.website_url, evaluation.opportunity_key,
                evaluation.updated_at,
                evaluation.review["assessment"]["website_state"].as_string().label("website_state"),
                case((stale_key, evaluation.review)).label("review_to_rank"),
                BusinessModel.domain, BusinessModel.phone, form.value_text.label("contact_form"),
            )
            .join(BusinessModel, BusinessModel.id == evaluation.business_id)
            .outerjoin(form, and_(
                form.business_id == evaluation.business_id,
                form.attribute_key == "contact_form_url",
                eligible_fact_condition(form, minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE),
            ))
            .where(
                evaluation.workspace_id == self.workspace_id,
                evaluation.business_id.in_(business_ids),
                evaluation.verdict == "qualified",
                *current_evaluation_conditions(independent=bool(self.session.info.get("google_places_paused"))),
            )
        )
        return {
            row.business_id: _Opportunity(
                key=(
                    make_opportunity_key(row.review_to_rank, stored_url=row.website_url)
                    if row.review_to_rank is not None else row.opportunity_key
                ),
                evaluated_at=row.updated_at,
                website="has_website" if row.website_url else "no_website" if row.website_state == "missing" else None,
                domain=row.domain,
                phone=row.phone,
                contact_form=row.contact_form,
            )
            for row in rows
        }

    def _contactable_candidates(self, candidates: list[_Candidate], rows: dict[str, _Opportunity]) -> set[str]:
        if not rows or not candidates:
            return set()
        contacts = self.session.execute(
            select(ContactModel.business_id, ContactModel.email, ContactModel.phone, ContactModel.verification_status)
            .where(ContactModel.business_id.in_(rows))
        )
        channels: dict[str, set[tuple[str, str]]] = defaultdict(set)
        invalid_emails: dict[str, set[str]] = defaultdict(set)
        for contact in contacts:
            if phone := normalize_phone(contact.phone):
                channels[contact.business_id].add(("phone", phone))
            if (email := normalize_email(contact.email)) and EMAIL_RE.fullmatch(email):
                if contact.verification_status == ContactVerificationStatus.INVALID:
                    invalid_emails[contact.business_id].add(email)
                else:
                    channels[contact.business_id].add(("email", email))
        blocked: dict[str | None, set[tuple[str, str]]] = defaultdict(set)
        product_ids = {item.product_id for item in candidates}
        for suppression in self.session.execute(
            select(
                ContactSuppressionModel.scope, ContactSuppressionModel.product_id,
                ContactSuppressionModel.kind, ContactSuppressionModel.value,
            ).where(
                ContactSuppressionModel.status.in_(SUPPRESSED_STATUSES),
                or_(
                    ContactSuppressionModel.scope == "global",
                    and_(ContactSuppressionModel.scope == "workspace", ContactSuppressionModel.workspace_id == self.workspace_id),
                    and_(ContactSuppressionModel.scope == "product", ContactSuppressionModel.product_id.in_(product_ids)),
                ),
            )
        ):
            product_id = suppression.product_id if suppression.scope == "product" else None
            blocked[product_id].add((suppression.kind, suppression.value))

        ranked = set()
        for item in candidates:
            if (row := rows.get(item.business_id)) is None:
                continue
            suppressed = blocked[None] | blocked[item.product_id]
            if ("business_id", item.business_id) in suppressed or ("domain", row.domain) in suppressed:
                continue
            available = set(channels[item.business_id])
            bad_emails = set(invalid_emails[item.business_id])
            if (email := normalize_email(item.contact_email)) and EMAIL_RE.fullmatch(email):
                if item.email_status == ContactVerificationStatus.INVALID:
                    bad_emails.add(email)
                else:
                    available.add(("email", email))
            if phone := normalize_phone(row.phone):
                available.add(("phone", phone))
            if row.contact_form:
                try:
                    url = urlsplit(row.contact_form)
                except ValueError:
                    url = None
                if url and url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
                    available.add(("contact_form", row.contact_form))
            if any(
                (kind, value) not in suppressed
                and (kind != "email" or (
                    value not in bad_emails
                    and ("domain", value.rsplit("@", 1)[-1].removeprefix("www.")) not in suppressed
                ))
                and (kind != "contact_form" or ("domain", normalize_domain(value)) not in suppressed)
                for kind, value in available
            ):
                ranked.add(item.model_id)
        return ranked

    def _run_keys(self, run_id: str) -> set[str]:
        rows = self.session.execute(
            select(LeadModel.id, LeadModel.business_id)
            .join(ProductModel, ProductModel.id == LeadModel.product_id)
            .where(ProductModel.workspace_id == self.workspace_id, LeadModel.campaign_id == run_id)
        ).all()
        return {f"business:{row.business_id}" if row.business_id else f"lead:{row.id}" for row in rows}

    def _visible_candidates(self, *, product_id: str | None = None) -> list[_Candidate]:
        canonical = self._canonical_candidates(product_id=product_id)
        independent = bool(self.session.info.get("google_places_paused"))
        reviewable = set(self.session.scalars(reviewable_business_ids(self.workspace_id, independent=independent)))
        return [
            item for item in canonical
            if item.maps_only or (independent and item.kind == "lead") or not self._matches_view(item, "inbox") or (
                item.qualifying_match if self._uses_attributes(item)
                else item.business_id in reviewable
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
            keys = {(item.product_id, item.key) for item in candidates if item.model_id in requested}
            canonical = self._canonical_candidates(
                [item for item in candidates if (item.product_id, item.key) in keys]
            )
        return sorted({
            item.key for item in self._filter(canonical, "inbox", search)
            if not self._uses_attributes(item)
        })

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
        lead_phones = business_phones(
            self.session, {leads[lead_id].business_id for lead_id in legacy_lead_ids if lead_id in leads},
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
                lead = leads[candidate.model_id]
                item = LeadRead.model_validate(lead).model_dump()
                item["contact_phone"] = lead_phones.get(lead.business_id or "")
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

    def _canonical_candidates(
        self, candidates: list[_Candidate] | None = None, *, product_id: str | None = None,
    ) -> list[_Candidate]:
        if candidates is None:
            candidates = [*self._audience_candidates(product_id), *self._legacy_candidates(product_id)]
        canonical: dict[tuple[str, str], _Candidate] = {}
        for candidate in candidates:
            key = (candidate.product_id, candidate.key)
            current = canonical.get(key)
            if current is None:
                canonical[key] = candidate
                continue
            representative = candidate if candidate.priority > current.priority else current
            canonical[key] = replace(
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
                qualifying_match=current.qualifying_match or candidate.qualifying_match,
                maps_only=current.maps_only or candidate.maps_only,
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

    def _audience_candidates(self, product_id: str | None = None) -> list[_Candidate]:
        has_search_rules = (
            TerritoryModel.search_contract["attribute_workflow"]["kind"].as_string() == "business_attributes"
        )
        selected = self.session.execute(
            select(
                AudienceResultModel.id,
                AudienceResultModel.audience_id,
                AudienceResultModel.business_id,
                AudienceResultModel.outreach_lead_id,
                TerritoryModel.product_id,
                has_search_rules.label("attribute_search"),
                case(
                    (LeadModel.id.is_not(None), LeadModel.contact_email),
                    else_=AudienceResultModel.match_snapshot["contact_email"].as_string(),
                ).label("contact_email"),
                LeadModel.verification_status,
                AudienceResultModel.created_at,
                AudienceResultModel.updated_at,
                AudienceResultModel.match_snapshot["title"].as_string().label("title"),
                AudienceResultModel.match_snapshot["geography"].as_string().label("geography"),
                AudienceResultModel.match_snapshot["snippet"].as_string().label("snippet"),
                or_(AudienceResultModel.match_snapshot["business_details_unavailable"].as_boolean().is_(True),
                    AudienceResultModel.match_snapshot["places_history_retained"].as_boolean().is_(True)).label("maps_only"),
                LeadModel.review_status,
                LeadModel.shortlisted_at,
                LeadModel.last_contacted_at,
                LeadModel.contact_policy_status,
                LeadModel.outreach_stage,
                LeadModel.latest_outcome,
                LeadModel.next_follow_up_at,
            )
            .join(TerritoryModel, AudienceResultModel.audience_id == TerritoryModel.id)
            .join(ProductModel, ProductModel.id == TerritoryModel.product_id)
            .outerjoin(LeadModel, AudienceResultModel.outreach_lead_id == LeadModel.id)
            .where(
                TerritoryModel.workspace_id == self.workspace_id,
                TerritoryModel.status != "archived",
                TerritoryModel.product_id == product_id if product_id is not None else ProductModel.archived_at.is_(None),
                or_(
                    and_(
                        AudienceResultModel.rank_position >= 1,
                        func.coalesce(AudienceResultModel.match_snapshot["lead_workflow_version"].as_integer(), 0)
                        == case((has_search_rules, 0), else_=ProductModel.lead_workflow_version),
                        func.coalesce(
                            AudienceResultModel.match_snapshot["criteria_version"].as_integer(),
                            TerritoryModel.criteria_version,
                        ) == TerritoryModel.criteria_version,
                    ),
                    AudienceResultModel.outreach_lead_id.is_not(None),
                ),
            )
        ).all()
        attribute_audiences = {
            item.audience_id for item in selected if self._uses_attributes(item)
        }
        eligible = set()
        if attribute_audiences:
            groups: dict[tuple[str, int, int, str], list[TerritoryModel]] = defaultdict(list)
            for audience in self.session.scalars(
                select(TerritoryModel)
                .where(TerritoryModel.id.in_(attribute_audiences))
            ):
                key = (audience.product_id, audience.evidence_max_age_days, audience.criteria_version,
                       json.dumps(saved_search_workflow(audience), sort_keys=True))
                groups[key].append(audience)
            for group in groups.values():
                eligible.update(self.session.scalars(
                    select(AudienceResultModel.id).where(
                        *AudienceRunService(self.session, workspace_id=self.workspace_id)._visible_results(
                            group[0], [audience.id for audience in group],
                        )
                    )
                ))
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
                    product_id=item.product_id,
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
                    contact_email=item.contact_email,
                    email_status=item.verification_status,
                    qualifying_match=item.id in eligible,
                    attribute_search=bool(item.attribute_search),
                    maps_only=bool(item.maps_only),
                )
            )
        return candidates

    def _legacy_candidates(self, product_id: str | None = None) -> list[_Candidate]:
        leads = self.session.execute(
            select(
                LeadModel.id,
                LeadModel.business_id,
                LeadModel.product_id,
                LeadModel.contact_email,
                LeadModel.verification_status,
                LeadModel.company_name,
                LeadModel.geography,
                LeadModel.description,
                LeadModel.business_details_unavailable,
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
                CampaignModel.source_inputs["buyer_plan_version"].as_string().is_not(None).label("buyer_search"),
                CampaignModel.status.in_(("expanding", "completed", "failed")).label("visible_search"),
            )
            .join(ProductModel, ProductModel.id == LeadModel.product_id)
            .outerjoin(CampaignModel, CampaignModel.id == LeadModel.campaign_id)
            .where(
                ProductModel.workspace_id == self.workspace_id,
                LeadModel.product_id == product_id if product_id is not None else ProductModel.archived_at.is_(None),
            )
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
                product_id=lead.product_id,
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
                contact_email=lead.contact_email,
                email_status=lead.verification_status,
                qualifying_match=lead.buyer_search and lead.visible_search,
                attribute_search=lead.buyer_search,
                maps_only=lead.business_details_unavailable,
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


def business_phones(session: Session, business_ids: set[str | None]) -> dict[str, str]:
    """The stored phone of each business, for leads that point at one."""
    ids = {business_id for business_id in business_ids if business_id}
    if not ids:
        return {}
    rows = session.execute(
        select(BusinessModel.id, BusinessModel.phone).where(BusinessModel.id.in_(ids), BusinessModel.phone.is_not(None))
    )
    return {row.id: row.phone.strip() for row in rows if row.phone and row.phone.strip()}


def leads_with_phones(session: Session, leads: list) -> list[LeadRead]:
    """Leads as the app reads them, each with its business's stored phone. Every endpoint that returns
    a lead goes through here, so an update never comes back without the phone a read showed."""
    reads = [lead if isinstance(lead, LeadRead) else LeadRead.model_validate(lead) for lead in leads]
    phones = business_phones(session, {read.business_id for read in reads})
    return [
        read.model_copy(update={"contact_phone": phones.get(read.business_id or "") or read.contact_phone})
        for read in reads
    ]


def lead_with_phone(session: Session, lead) -> LeadRead:
    return leads_with_phones(session, [lead])[0]
