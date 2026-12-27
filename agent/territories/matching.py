from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, exists, func, literal, or_, select
from sqlalchemy.orm import Session, aliased

from business_attributes.eligibility import (
    DEFAULT_MINIMUM_FACT_CONFIDENCE,
    eligible_fact_condition,
    fact_is_eligible,
)
from business_attributes.repository import attribute_value
from business_attributes.source_payloads import SOURCE_PAYLOAD_PREFIX
from business_index.eligibility import lead_eligible_business_conditions, searchable_business_conditions, without_google_inventory
from business_index.evidence import FIT_FACT, NEED, summarize as summarize_evidence
from canonical.normalization import (
    email_from_raw,
    normalize_email,
    normalize_phone,
    phone_from_raw,
)
from db.models import (
    BusinessAttributeModel,
    BusinessModel,
    BusinessNicheMembershipModel,
    ContactModel,
    SignalDefinitionModel,
)
from products.lead_workflow import AttributeLeadWorkflow, rule_evidence
from shared.errors import ConflictError
from shared.geospatial import haversine_distance_km_expression
from shared.utils import utcnow
from signal_validation.pitch_scope import pitch_scope_decision
from seeding.batches import active_membership_condition, observation_is_quarantined
from territories.location_keys import market_key_aliases
from territories.opportunities import OPPORTUNITY_BY_KEY
from source_providers.places_retirement import GOOGLE_ONLY_FILTERS, GOOGLE_PLACES_SOURCES


WEBSITE_UPGRADE_SIGNAL_KEYS = frozenset({"website_quality_score"})
WEBSITE_PRESENT_STATES = ("present", "available", "thin", "unreachable", "parked")
LEGACY_UNBOUNDED_REVIEW_COUNT = 500


def profile_uses_google_filters(profile, workflow=None) -> bool:
    return bool(
        (profile.min_google_rating or 0) > 0
        or (profile.max_google_rating is not None and profile.max_google_rating < 5)
        or (profile.min_review_count or 0) > 0
        or (profile.max_review_count is not None and profile.max_review_count < LEGACY_UNBOUNDED_REVIEW_COUNT)
        or workflow and any(
            rule.attribute in GOOGLE_ONLY_FILTERS
            or (rule.providers and set(rule.providers) <= GOOGLE_PLACES_SOURCES)
            for rule in (*workflow.rules, *workflow.exclude_rules)
        )
    )
RETIRED_WEBSITE_UPGRADE_SIGNAL_KEYS = frozenset(
    {
        "mobile_viewport_present",
        "quote_or_booking_form_present",
        "contact_form_present",
        "primary_cta_present",
        "click_to_call_present",
        "no_quote_flow",
        "no_contact_form",
    }
)

@dataclass(frozen=True)
class SignalMatchSpec:
    key: str
    attribute_key: str
    opportunity_direction: str
    config: dict[str, Any]


EXCLUSION_FIELDS = {
    "chains": BusinessModel.is_chain,
    "franchises": BusinessModel.is_franchise,
    "directories": BusinessModel.is_directory,
    "agencies": BusinessModel.is_agency,
}


class ProfileMatchService:
    """Select profile leads from persisted business attributes and facts only."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def match(
        self,
        *,
        profile,
        niche_ids: list[str],
        limit: int,
        exclude_business_ids: set[str] | None = None,
        evaluation_condition=None,
        workflow: AttributeLeadWorkflow | None = None,
    ) -> list[dict[str, Any]]:
        if not niche_ids or limit <= 0:
            return []
        statement, cutoff, signal_specs = self._ranked_candidates(
            profile, niche_ids, limit, exclude_business_ids, evaluation_condition, workflow,
        )
        ranked = self.session.execute(statement).mappings().all()
        business_ids = [str(item["id"]) for item in ranked]
        businesses, facts_by_business, observations_by_business, contacts_by_business = (
            self._load_result_context(business_ids=business_ids, cutoff=cutoff)
        )
        return [
            self._result_row(
                business=businesses[business_id],
                facts=facts_by_business.get(business_id, {}),
                observations=observations_by_business.get(business_id, []),
                contacts=contacts_by_business.get(business_id, []),
                matched_keys={
                    spec.key for index, spec in enumerate(signal_specs) if item[f"signal_{index}"]
                },
                distance_km=float(item["distance_km"]) if item.get("distance_km") is not None else None,
                rank_position=rank_position,
                selected_services=profile.service_keys or [],
                signal_specs=signal_specs,
                workflow_evidence=[
                    rule_evidence(rule, facts_by_business[business_id][rule.attribute])
                    for index, rule in enumerate(workflow.rules)
                    if item[f"rule_{index}"] and rule.attribute in facts_by_business[business_id]
                ] if workflow else None,
            )
            for rank_position, (business_id, item) in enumerate(zip(business_ids, ranked), start=1)
        ]

    def candidate_ids(self, *, profile, niche_ids, limit, condition, exclude_business_ids=None, for_evaluation=False):
        statement, _, _ = self._ranked_candidates(
            profile, niche_ids, limit, exclude_business_ids, condition, for_evaluation=for_evaluation,
        )
        return list(self.session.scalars(statement))

    def _ranked_candidates(self, profile, niche_ids, limit, exclude_business_ids, condition, workflow=None, *, for_evaluation=False):
        cutoff = utcnow() - timedelta(days=profile.evidence_max_age_days)
        independent = bool(self.session.info.get("google_places_paused"))
        eligibility = (
            (*searchable_business_conditions(), without_google_inventory())
            if independent and for_evaluation else lead_eligible_business_conditions(independent=independent)
        )
        statement = (
            select(BusinessModel.id)
            .join(
                BusinessNicheMembershipModel,
                BusinessNicheMembershipModel.business_id == BusinessModel.id,
            )
            .where(BusinessNicheMembershipModel.niche_id.in_(niche_ids))
            .where(active_membership_condition())
            .where(*eligibility)
        )
        if condition is not None:
            statement = statement.where(condition)
        if workflow is not None:
            checks = workflow.conditions(profile)
            statement = statement.where(workflow.condition(profile, include_checks=checks)).add_columns(*(
                case((check, True), else_=False).label(f"rule_{index}")
                for index, check in enumerate(checks)
            ))
        if exclude_business_ids:
            statement = statement.where(BusinessModel.id.not_in(exclude_business_ids))
        location_market_keys = _profile_location_market_keys(profile)
        if location_market_keys:
            statement = statement.where(
                or_(
                    BusinessNicheMembershipModel.market_key.in_(location_market_keys),
                    BusinessModel.market_key.in_(location_market_keys),
                    _text_fact_exists(
                        business_id=BusinessModel.id,
                        attribute_key="city",
                        cutoff=cutoff,
                        values=location_market_keys,
                    ),
                )
            )
        if profile.customer_kind != "both":
            statement = statement.where(BusinessModel.customer_kind == profile.customer_kind)

        minimum_rating = (
            float(profile.min_google_rating)
            if profile.min_google_rating is not None
            and float(profile.min_google_rating) > 0
            else None
        )
        maximum_rating = (
            float(profile.max_google_rating)
            if profile.max_google_rating is not None
            and float(profile.max_google_rating) < 5
            else None
        )
        minimum_reviews = (
            float(profile.min_review_count)
            if profile.min_review_count is not None
            and float(profile.min_review_count) > 0
            else None
        )
        maximum_reviews = (
            float(profile.max_review_count)
            if profile.max_review_count is not None
            else None
        )
        if (
            minimum_reviews is None
            and maximum_reviews is not None
            and maximum_reviews >= LEGACY_UNBOUNDED_REVIEW_COUNT
        ):
            # Existing searches stored 0..500 as the UI's "Any" range.
            maximum_reviews = None
        rating_condition = (
            _numeric_fact_exists(
                business_id=BusinessModel.id,
                attribute_key="google_rating",
                cutoff=cutoff,
                minimum=minimum_rating,
                maximum=maximum_rating,
            )
            if minimum_rating is not None or maximum_rating is not None
            else None
        )
        review_condition = (
            _numeric_fact_exists(
                business_id=BusinessModel.id,
                attribute_key="google_review_count",
                cutoff=cutoff,
                minimum=minimum_reviews,
                maximum=maximum_reviews,
            )
            if minimum_reviews is not None
            or maximum_reviews is not None
            else None
        )
        # Rating and review range are alternative Google-profile qualification
        # routes. Requiring both excluded sound businesses whose profile only
        # satisfied one of the two user-selected criteria.
        if rating_condition is not None and review_condition is not None:
            statement = statement.where(or_(rating_condition, review_condition))
        elif rating_condition is not None:
            statement = statement.where(rating_condition)
        elif review_condition is not None:
            statement = statement.where(review_condition)

        exclusions = set(profile.exclusion_keys or [])
        if "closed" in exclusions:
            statement = statement.where(BusinessModel.status != "closed")
        for exclusion, field in EXCLUSION_FIELDS.items():
            if exclusion not in exclusions:
                continue
            statement = statement.where(or_(field.is_(False), field.is_(None)))

        selected_signals = [] if workflow is not None else _selected_profile_signals(profile)
        signal_specs = self._signal_specs(selected_signals)
        matches = {}
        missing_website = []
        for index, spec in enumerate(signal_specs):
            if spec.opportunity_direction == "website_present":
                condition = _website_exists_condition(
                    business_id=BusinessModel.id,
                    website_url=BusinessModel.website_url,
                    cutoff=cutoff,
                )
            else:
                fact = aliased(BusinessAttributeModel, name=f"profile_fact_{index}")
                statement = statement.outerjoin(
                    fact,
                    and_(
                        fact.business_id == BusinessModel.id,
                        fact.attribute_key == spec.attribute_key,
                        fact.observed_at >= cutoff,
                    ),
                )
                condition = and_(_usable_evidence_condition(spec, fact), _signal_value_condition(spec, fact))
                if spec.attribute_key == "website_status":
                    missing_website.append(and_(
                        condition,
                        func.lower(func.trim(fact.value_text)).in_(("missing", "not_listed")),
                    ))
            matches[spec.key] = condition
            statement = statement.add_columns(
                case((condition, True), else_=False).label(f"signal_{index}")
            )

        if selected_signals:
            statement = statement.where(or_(*matches.values()) if matches else literal(False))

        distance_km_expression = None
        if location_market_keys:
            distance_km_expression = None
        elif profile.latitude is not None and profile.longitude is not None:
            distance_km_expression = haversine_distance_km_expression(
                center_latitude=profile.latitude,
                center_longitude=profile.longitude,
                latitude=BusinessModel.latitude,
                longitude=BusinessModel.longitude,
            )
            statement = statement.where(
                BusinessModel.latitude.is_not(None),
                BusinessModel.longitude.is_not(None),
                distance_km_expression <= float(profile.radius_km),
            )
        elif profile.service_keys or profile.signal_keys:
            raise ConflictError(
                "profile market coordinates are unavailable",
                {"profile_id": profile.id, "city": profile.city},
            )
        else:
            statement = statement.where(BusinessModel.market_key == profile.market_key)

        order = []
        if missing_website:
            absent_first = case((or_(*missing_website), 0), else_=1)
            statement = statement.add_columns(absent_first.label("website_order"))
            order.append("website_order")
        if distance_km_expression is not None:
            statement = statement.add_columns(distance_km_expression.label("distance_km"))
            order.append("distance_km")
        statement = (
            statement.add_columns(BusinessModel.display_name)
            .distinct()
            .order_by(*order, BusinessModel.display_name, BusinessModel.id)
            .limit(limit)
        )
        return statement, cutoff, signal_specs

    def _load_result_context(
        self,
        *,
        business_ids: list[str],
        cutoff: datetime,
    ) -> tuple[
        dict[str, BusinessModel],
        dict[str, dict[str, BusinessAttributeModel]],
        dict[str, list[BusinessAttributeModel]],
        dict[str, list[ContactModel]],
    ]:
        """Bulk-load everything needed to serialize one result page."""

        if not business_ids:
            return {}, {}, {}, {}

        businesses = {
            business.id: business
            for business in self.session.scalars(
                select(BusinessModel).where(BusinessModel.id.in_(business_ids))
            )
        }
        facts_by_business: dict[str, dict[str, BusinessAttributeModel]] = {
            business_id: {} for business_id in business_ids
        }
        for fact in self.session.scalars(
            select(BusinessAttributeModel).where(
                BusinessAttributeModel.business_id.in_(business_ids),
                BusinessAttributeModel.observed_at >= cutoff,
                ~BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
                or_(
                    BusinessAttributeModel.expires_at.is_(None),
                    BusinessAttributeModel.expires_at >= utcnow(),
                ),
            )
        ):
            facts_by_business[fact.business_id][fact.attribute_key] = fact

        observations_by_business: dict[str, list[BusinessAttributeModel]] = {
            business_id: [] for business_id in business_ids
        }
        for observation in self.session.scalars(
            select(BusinessAttributeModel)
            .where(
                BusinessAttributeModel.business_id.in_(business_ids),
                BusinessAttributeModel.attribute_key.startswith(SOURCE_PAYLOAD_PREFIX),
            )
            .order_by(
                BusinessAttributeModel.business_id,
                BusinessAttributeModel.observed_at.desc(),
            )
        ):
            if not observation_is_quarantined(self.session, observation):
                observations_by_business[observation.business_id].append(observation)

        contacts_by_business: dict[str, list[ContactModel]] = {
            business_id: [] for business_id in business_ids
        }
        for contact in self.session.scalars(
            select(ContactModel)
            .where(ContactModel.business_id.in_(business_ids))
            .order_by(
                ContactModel.business_id,
                ContactModel.email.is_not(None).desc(),
                ContactModel.phone.is_not(None).desc(),
                ContactModel.last_seen_at.desc(),
            )
        ):
            contacts_by_business[contact.business_id].append(contact)

        return (
            businesses,
            facts_by_business,
            observations_by_business,
            contacts_by_business,
        )

    def _signal_specs(self, selected_signals: list[str]) -> list[SignalMatchSpec]:
        definitions = {
            definition.key: definition
            for definition in self.session.scalars(
                select(SignalDefinitionModel).where(
                    SignalDefinitionModel.key.in_(selected_signals),
                    SignalDefinitionModel.status.in_(("active", "derived")),
                )
            )
        }
        specs = []
        for key in selected_signals:
            definition = definitions.get(key)
            config = (definition.config or {}) if definition is not None else {}
            if key in {"website_status", "website_unavailable"}:
                specs.append(SignalMatchSpec(key, "website_status", "website_missing", config))
            elif key in WEBSITE_UPGRADE_SIGNAL_KEYS:
                specs.append(SignalMatchSpec(key, key, "website_present", config))
            elif key == "reviews_under_15":
                specs.append(SignalMatchSpec(
                    key, "google_review_count", "lower_is_opportunity",
                    {"opportunity_threshold": 15, "minimum_confidence": 90},
                ))
            elif definition is not None and definition.opportunity_direction != "none":
                specs.append(SignalMatchSpec(key, key, definition.opportunity_direction, config))
        return specs

    def _result_row(
        self,
        *,
        business: BusinessModel,
        facts: dict[str, BusinessAttributeModel],
        observations: list[BusinessAttributeModel],
        contacts: list[ContactModel],
        matched_keys: set[str],
        distance_km: float | None,
        rank_position: int,
        selected_services: list[str],
        signal_specs: list[SignalMatchSpec],
        workflow_evidence: list[dict] | None,
    ) -> dict[str, Any]:
        contact = next(
            (
                candidate
                for candidate in contacts
                if _contact_has_active_support(candidate, business, observations)
            ),
            None,
        )
        signal_evidence = {}
        matched_observation = None
        for spec in signal_specs:
            website_candidate = spec.opportunity_direction == "website_present"
            matched = spec.key in matched_keys
            if website_candidate:
                fact = facts.get("website_status")
                status = attribute_value(fact)
                if status in WEBSITE_PRESENT_STATES:
                    value = status
                else:
                    fact = facts.get("website_url")
                    value = "present" if matched else None
            else:
                fact = facts.get(spec.attribute_key)
                value = attribute_value(fact)
            evidence = {
                "attribute_key": "website_status" if website_candidate else spec.attribute_key,
                "value": value,
                "evaluated": fact_is_eligible(
                    fact,
                    minimum_confidence=int(spec.config.get("minimum_confidence", DEFAULT_MINIMUM_FACT_CONFIDENCE)),
                ),
                "matched": matched,
                "confidence": ("possible" if website_candidate else "confirmed") if matched else None,
                "evidence_confidence": fact.confidence if fact is not None else None,
                "candidate": website_candidate and matched,
                "pitch_eligible": False,
                "pitch_reason": (
                    "A website is recorded and its suitability still needs review."
                    if website_candidate else "Finding has no source observation."
                ),
            }
            if fact is not None:
                if matched and matched_observation is None:
                    matched_observation = fact
                if not website_candidate:
                    evidence["pitch_eligible"], evidence["pitch_reason"] = pitch_scope_decision(
                        spec.attribute_key, value, fact.raw_payload or {},
                    )
                evidence.update(
                    attribute_id=fact.id,
                    source=fact.source,
                    source_url=fact.source_url,
                    observed_at=fact.observed_at.isoformat(),
                )
            signal_evidence[spec.key] = evidence
        matched_signals = [
            {"signal_key": key, **evidence}
            for key, evidence in signal_evidence.items()
            if evidence["matched"]
        ]
        observation = matched_observation or (observations[0] if observations else None)
        matched_services = []
        for key in selected_services:
            criterion = OPPORTUNITY_BY_KEY.get(key)
            if criterion is None or criterion.attribute_key not in matched_keys:
                continue
            matched_services.append({
                "service_key": key,
                "label": criterion.label,
                "supporting_evidence": [
                    item for item in matched_signals
                    if item["signal_key"] == criterion.attribute_key
                ],
            })
        classifications = {
            "customer_kind": business.customer_kind,
            "is_chain": business.is_chain,
            "is_franchise": business.is_franchise,
            "is_directory": business.is_directory,
            "is_agency": business.is_agency,
        }
        confirmed_signal_count = sum(item["confidence"] == "confirmed" for item in matched_signals)
        raw = {
            **(observation.raw_payload if observation else {}),
            "match_origin": "profile_sql",
            "canonical_business_id": business.id,
            "source_attribute_id": observation.id if observation else None,
            "business_attributes": {
                key: attribute_value(value) for key, value in facts.items()
            },
            "profile_match": {
                "status": "matched",
                "selected_signal_count": len(signal_evidence),
                "matched_signal_count": len(matched_signals),
                "confirmed_signal_count": confirmed_signal_count,
                "possible_signal_count": len(matched_signals) - confirmed_signal_count,
                "matched_signals": matched_signals,
                "matched_services": matched_services,
                "rank_position": rank_position,
                "distance_km": round(distance_km, 2) if distance_km is not None else None,
                "location_evidence": (
                    "coordinates" if distance_km is not None else "market_key"
                ),
                "classifications": classifications,
                "signals": signal_evidence,
            },
            "search_match": {
                "status": "matched",
                "reason": (
                    "This business matches the offer's verified attribute rules."
                    if workflow_evidence is not None else "This business matches the saved-search filters."
                ),
            },
        }
        evidence = _saved_search_evidence(matched_signals, workflow_evidence)
        return {
            "evidence": evidence,
            "title": business.display_name,
            "url": business.website_url,
            "snippet": business.semantic_text,
            "geography": business.geography or business.address,
            "contact_email": contact.email if contact else None,
            "source": observation.source if observation else "business_index",
            **({"lead_match": workflow_evidence} if workflow_evidence is not None else {}),
            "raw": raw,
        }


def _saved_search_evidence(matched_signals: list[dict], workflow_evidence: list[dict] | None) -> dict:
    """Saved-search signals are opportunity gaps; offer rules are facts about the business."""
    findings = [
        {"status": "verified", "label": item.get("signal_key"), "key": item.get("attribute_key"),
         "value": item.get("value"), "source_url": item.get("source_url"), "observed_at": item.get("observed_at"),
         "kind": NEED}
        for item in matched_signals
    ]
    findings += [
        {"status": "verified", "label": str(item.get("label") or item.get("attribute") or ""),
         "source_url": item.get("source_url"), "observed_at": item.get("observed_at"), "kind": FIT_FACT}
        for item in workflow_evidence or [] if isinstance(item, dict)
    ]
    return summarize_evidence(findings)


def _profile_location_market_keys(profile) -> list[str]:
    return list(dict.fromkeys(
        key
        for location in profile.locations or []
        for key in market_key_aliases(
            location.get("label"),
            city=location.get("city"),
            country_code=location.get("country_code"),
            region_code=location.get("region_code"),
            region_name=location.get("region_name"),
            include_legacy_city=True,
        )
    ))


def _selected_profile_signals(profile) -> list[str]:
    selected = list(dict.fromkeys(profile.signal_keys or []))
    if "website_upgrade" not in set(profile.service_keys or []):
        return selected
    retained = [
        signal
        for signal in selected
        if signal
        not in RETIRED_WEBSITE_UPGRADE_SIGNAL_KEYS | WEBSITE_UPGRADE_SIGNAL_KEYS
    ]
    return [*retained, *WEBSITE_UPGRADE_SIGNAL_KEYS]


def _signal_value_condition(spec: SignalMatchSpec, fact) -> Any:
    direction = spec.opportunity_direction
    if direction == "website_missing":
        status = func.lower(func.trim(fact.value_text))
        missing_states = ("missing",)
        if spec.key == "website_unavailable":
            # Older saved searches explicitly requested unavailable websites.
            missing_states += ("unavailable", "unreachable", "parked", "thin")
        return and_(
            fact.value_type == "text",
            or_(
                status.in_(missing_states),
                and_(
                    status == "not_listed",
                    _boolean_fact_exists(business_id=fact.business_id, attribute_key="business_operational"),
                    _boolean_fact_exists(business_id=fact.business_id, attribute_key="google_business_profile_present"),
                ),
            ),
        )
    if direction in {"true_is_opportunity", "false_is_opportunity"}:
        return and_(fact.value_type == "boolean", fact.value_boolean.is_(direction == "true_is_opportunity"))
    if direction in {"lower_is_opportunity", "higher_is_opportunity"}:
        threshold = spec.config.get("opportunity_threshold")
        if not isinstance(threshold, (int, float)) or isinstance(threshold, bool):
            return literal(False)
        comparison = fact.value_number < threshold if direction == "lower_is_opportunity" else fact.value_number > threshold
        return and_(fact.value_type == "number", comparison)
    values = spec.config.get("opportunity_values")
    if isinstance(values, list) and values:
        return and_(fact.value_type == "text", func.lower(func.trim(fact.value_text)).in_(
            [value.strip().lower() for value in values if isinstance(value, str)],
        ))
    return literal(False)


def _usable_evidence_condition(
    spec: SignalMatchSpec,
    fact,
) -> Any:
    return eligible_fact_condition(
        fact,
        minimum_confidence=int(
            spec.config.get("minimum_confidence", DEFAULT_MINIMUM_FACT_CONFIDENCE)
        ),
        require_provenance=True,
        # Publication is the eligibility stamp. Requiring a second validation
        # row here duplicated that decision and hid otherwise publishable facts.
        require_validation=False,
    )


def _website_exists_condition(*, business_id, website_url, cutoff: datetime) -> Any:
    """Admit businesses with a recorded website to the improvement search."""

    website_attribute = aliased(
        BusinessAttributeModel,
        name="upgrade_candidate_website_url",
    )
    status_attribute = aliased(
        BusinessAttributeModel,
        name="upgrade_candidate_website_status",
    )
    canonical_url_present = and_(
        website_url.is_not(None),
        func.trim(website_url) != "",
    )
    attribute_url_present = exists(
        select(website_attribute.id).where(
            website_attribute.business_id == business_id,
            website_attribute.attribute_key == "website_url",
            website_attribute.observed_at >= cutoff,
            eligible_fact_condition(
                website_attribute,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                require_provenance=True,
                require_validation=False,
            ),
        )
    )
    status_present = exists(
        select(status_attribute.id).where(
            status_attribute.business_id == business_id,
            status_attribute.attribute_key == "website_status",
            status_attribute.value_type == "text",
            func.lower(func.trim(status_attribute.value_text)).in_(WEBSITE_PRESENT_STATES),
            status_attribute.observed_at >= cutoff,
            eligible_fact_condition(
                status_attribute,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                require_provenance=True,
                require_validation=False,
            ),
        )
    )
    return or_(canonical_url_present, attribute_url_present, status_present)


def _numeric_fact_exists(
    *,
    business_id,
    attribute_key: str,
    cutoff: datetime,
    minimum: float | None = None,
    maximum: float | None = None,
) -> Any:
    """Require current, publishable numeric evidence for an explicit search filter."""
    fact = aliased(BusinessAttributeModel, name=f"filter_fact_{attribute_key}")
    conditions: list[Any] = [
        fact.business_id == business_id,
        fact.attribute_key == attribute_key,
        fact.value_number.is_not(None),
        fact.observed_at >= cutoff,
        or_(fact.expires_at.is_(None), fact.expires_at >= utcnow()),
        eligible_fact_condition(
            fact,
            minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
            require_provenance=True,
            require_validation=False,
        ),
    ]
    if minimum is not None:
        conditions.append(fact.value_number >= minimum)
    if maximum is not None:
        conditions.append(fact.value_number <= maximum)
    return exists(select(fact.id).where(*conditions))


def _text_fact_exists(
    *,
    business_id,
    attribute_key: str,
    cutoff: datetime,
    values: list[str],
) -> Any:
    fact = aliased(BusinessAttributeModel, name=f"filter_fact_{attribute_key}")
    normalized = func.lower(func.trim(fact.value_text))
    return exists(
        select(fact.id).where(
            fact.business_id == business_id,
            fact.attribute_key == attribute_key,
            fact.value_type == "text",
            normalized.in_(values),
            fact.observed_at >= cutoff,
            eligible_fact_condition(
                fact,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                require_provenance=True,
                require_validation=False,
            ),
        )
    )


def _boolean_fact_exists(*, business_id, attribute_key: str) -> Any:
    fact = aliased(BusinessAttributeModel, name=f"support_fact_{attribute_key}")
    return exists(
        select(fact.id).where(
            fact.business_id == business_id,
            fact.attribute_key == attribute_key,
            fact.value_type == "boolean",
            fact.value_boolean.is_(True),
            eligible_fact_condition(
                fact,
                minimum_confidence=DEFAULT_MINIMUM_FACT_CONFIDENCE,
                require_provenance=True,
                require_validation=False,
            ),
        )
    )


def _contact_has_active_support(
    contact: ContactModel,
    business: BusinessModel,
    observations: list[BusinessAttributeModel],
) -> bool:
    supported_phones = {
        value
        for value in [normalize_phone(business.phone)]
        + [phone_from_raw(observation.raw_payload) for observation in observations]
        if value
    }
    supported_emails = {
        value
        for value in [email_from_raw(observation.raw_payload) for observation in observations]
        if value
    }
    phone = normalize_phone(contact.phone)
    email = normalize_email(contact.email)
    return bool(
        (phone and phone in supported_phones)
        or (email and email in supported_emails)
    )

