from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from business_validation.policy import business_is_publishable
from canonical.semantics import market_is_compatible, semantic_key
from db.models import (
    BusinessModel,
    BusinessIndexSegmentModel,
    BusinessNicheMembershipModel,
    NicheModel,
)
from niches.resolver import resolve_niche
from seeding.batches import active_membership_condition
from shared.utils import new_id, normalize_text, utcnow
from territories.location_keys import market_key as canonical_market_key, market_key_aliases


class BusinessIndexRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def resolve_or_create_segment(
        self,
        *,
        business_category: str,
        market_label: str,
        source_plan: list[dict],
        target_business_count: int,
        niche_id: str | None = None,
        record_demand: bool = True,
        schedule_refresh: bool = True,
        commit: bool = True,
    ) -> BusinessIndexSegmentModel:
        if niche_id is None:
            source_inputs = {
                "business_category": business_category,
                "location": market_label,
                "source_request_intent": {
                    "business_category": business_category,
                    "location": market_label,
                },
            }
            resolution = resolve_niche(
                self.session,
                source_inputs=source_inputs,
                source_input=f"{business_category} in {market_label}",
            )
            if resolution is None:
                niche = self._create_niche(business_category, market_label)
                niche_id = niche.id
            else:
                niche_id = resolution.niche_id
        elif self.session.get(NicheModel, niche_id) is None:
            raise ValueError(f"niche not found: {niche_id}")
        market_key = canonical_market_key(market_label) or "unknown"
        segment = self.session.scalar(
            select(BusinessIndexSegmentModel)
            .where(
                BusinessIndexSegmentModel.niche_id == niche_id,
                BusinessIndexSegmentModel.market_key.in_(
                    market_key_aliases(market_label) or (market_key,)
                ),
            )
            .order_by(
                (BusinessIndexSegmentModel.market_key == market_key).desc(),
                BusinessIndexSegmentModel.id,
            )
            .limit(1)
        )
        now = utcnow()
        if segment is None:
            segment = BusinessIndexSegmentModel(
                id=new_id("index_segment"),
                niche_id=niche_id,
                market_key=market_key,
                market_label=normalize_text(market_label) or market_key,
                status="active",
                demand_count=1,
                target_business_count=target_business_count,
                source_plan=source_plan,
                source_state={},
                next_refresh_at=now if schedule_refresh else None,
            )
            self.session.add(segment)
        else:
            segment.market_label = normalize_text(market_label) or segment.market_label
            segment.status = "active"
            if record_demand:
                segment.demand_count += 1
            segment.target_business_count = max(
                segment.target_business_count,
                target_business_count,
            )
            # A shared segment must not inherit a different product's plan each
            # time demand arrives. Rebuilds use the neutral segment context.
            segment.source_plan = segment.source_plan or source_plan
            if schedule_refresh:
                segment.next_refresh_at = segment.next_refresh_at or now
        if commit:
            self.session.commit()
            self.session.refresh(segment)
        else:
            self.session.flush()
        return segment

    def get(self, segment_id: str) -> BusinessIndexSegmentModel | None:
        return self.session.get(BusinessIndexSegmentModel, segment_id)

    def business_ids(self, segment: BusinessIndexSegmentModel) -> list[str]:
        memberships = self.session.scalars(
            select(BusinessNicheMembershipModel).where(
                BusinessNicheMembershipModel.niche_id == segment.niche_id
            ).where(active_membership_condition())
        )
        candidate_ids = list(
            dict.fromkeys(
                membership.business_id
                for membership in memberships
                if market_is_compatible(segment.market_key, membership.market_key)
            )
        )
        if not candidate_ids:
            return []
        active_ids = set(
            self.session.scalars(
                select(BusinessModel.id).where(
                    BusinessModel.id.in_(candidate_ids),
                    BusinessModel.status == "active",
                )
            )
        )
        eligible: list[str] = []
        for business_id in candidate_ids:
            if business_id not in active_ids:
                continue
            if not business_is_publishable(
                self.session,
                business_id=business_id,
                niche_id=segment.niche_id,
                market_key=segment.market_key,
            ):
                continue
            eligible.append(business_id)
        return eligible

    def assign_business(
        self,
        segment: BusinessIndexSegmentModel,
        *,
        business_id: str,
        source_evidence_id: str | None,
    ) -> BusinessNicheMembershipModel:
        market_key = canonical_market_key(segment.market_label or segment.market_key) or "unknown"
        equivalent_keys = market_key_aliases(segment.market_label) or (market_key,)
        membership = self.session.scalar(
            select(BusinessNicheMembershipModel)
            .where(
                BusinessNicheMembershipModel.business_id == business_id,
                BusinessNicheMembershipModel.niche_id == segment.niche_id,
                BusinessNicheMembershipModel.market_key.in_((*equivalent_keys, segment.market_key)),
            )
            .order_by(
                (BusinessNicheMembershipModel.market_key == market_key).desc(),
                BusinessNicheMembershipModel.id,
            )
            .limit(1)
        )
        now = utcnow()
        evidence = {
            "type": "business_index_segment",
            "segment_id": segment.id,
            "source_evidence_id": source_evidence_id,
        }
        if membership is None:
            membership = BusinessNicheMembershipModel(
                id=new_id("bizniche"),
                business_id=business_id,
                niche_id=segment.niche_id,
                market_key=market_key,
                confidence=1.0,
                evidence=[evidence],
                first_seen_at=now,
                last_seen_at=now,
            )
            self.session.add(membership)
        else:
            current_evidence = list(membership.evidence or [])
            if evidence not in current_evidence:
                membership.evidence = [*current_evidence, evidence]
            membership.confidence = max(membership.confidence, 1.0)
            membership.last_seen_at = now
        self.session.flush()
        return membership

    def due(self, *, limit: int = 25) -> list[BusinessIndexSegmentModel]:
        now = utcnow()
        candidates = list(
            self.session.scalars(
                select(BusinessIndexSegmentModel)
                .where(
                    BusinessIndexSegmentModel.status == "active",
                    BusinessIndexSegmentModel.next_refresh_at.is_not(None),
                    BusinessIndexSegmentModel.next_refresh_at <= now,
                )
                .limit(max(limit * 8, 100))
            )
        )
        coverage = {
            (niche_id, market_key): count
            for niche_id, market_key, count in self.session.execute(
                select(
                    BusinessNicheMembershipModel.niche_id,
                    BusinessNicheMembershipModel.market_key,
                    func.count(BusinessNicheMembershipModel.id),
                ).group_by(
                    BusinessNicheMembershipModel.niche_id,
                    BusinessNicheMembershipModel.market_key,
                )
            )
        }
        candidates.sort(
            key=lambda segment: _refresh_priority(
                segment,
                available_count=coverage.get((segment.niche_id, segment.market_key), 0),
                now=now,
            ),
            reverse=True,
        )
        return candidates[:limit]

    def record_source_result(
        self,
        segment: BusinessIndexSegmentModel,
        *,
        provider_id: str,
        state: dict,
    ) -> None:
        segment.source_state = {**(segment.source_state or {}), provider_id: state}
        segment.last_refresh_at = utcnow()
        self.session.commit()

    def complete_refresh(self, segment: BusinessIndexSegmentModel, *, succeeded: bool) -> None:
        now = utcnow()
        segment.last_refresh_at = now
        if succeeded:
            segment.last_success_at = now
        segment.next_refresh_at = now + timedelta(days=7 if succeeded else 1)
        self.session.commit()

    def _create_niche(self, business_category: str, market_label: str) -> NicheModel:
        category = normalize_text(business_category) or "local businesses"
        base_slug = (semantic_key(category) or "local_businesses").replace(" ", "_")[:220]
        slug = base_slug
        suffix = 1
        while self.session.scalar(select(NicheModel.id).where(NicheModel.slug == slug)):
            suffix += 1
            slug = f"{base_slug[: 220 - len(str(suffix))]}_{suffix}"
        niche = NicheModel(
            id=new_id("niche"),
            slug=slug,
            label=" ".join(word.capitalize() for word in category.split()),
            category=category,
            default_query=f"{category} in {normalize_text(market_label)}",
            active=True,
            signal_vocabulary=[],
            search_config={
                "include_terms": sorted(
                    token
                    for token in category.lower().replace("-", " ").split()
                    if len(token) >= 4
                ),
                "exclude_terms": [],
            },
        )
        self.session.add(niche)
        self.session.flush()
        return niche


def _refresh_priority(
    segment: BusinessIndexSegmentModel,
    *,
    available_count: int,
    now: datetime,
) -> tuple[int, int, float, int]:
    successful_sources = sum(
        1
        for state in (segment.source_state or {}).values()
        if isinstance(state, dict) and state.get("last_success_at")
    )
    source_diversity_gap = max(0, len(segment.source_plan or []) - successful_sources)
    coverage_gap = max(0, segment.target_business_count - available_count)
    reference = segment.last_success_at or segment.created_at
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    evidence_age_seconds = max(0.0, (now - reference).total_seconds())
    return (
        segment.demand_count,
        coverage_gap,
        evidence_age_seconds,
        source_diversity_gap,
    )
