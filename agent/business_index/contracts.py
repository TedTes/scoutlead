from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from business_attributes.repository import BusinessAttributeKey
from business_index.schemas import FactOperator, FactPredicate, SearchContract
from source_providers.registry import SourceProviderRegistry
from source_providers.places_retirement import GOOGLE_ONLY_FILTERS
from source_requests.schemas import (
    SearchCriterionMode,
    SearchIntentCriterion,
    SourceRequestIntent,
)


SUPPORTED_FACTS: dict[str, dict[str, Any]] = {
    BusinessAttributeKey.WEBSITE_STATUS.value: {
        "type": "enum",
        "values": ["present", "missing", "not_listed", "unavailable", "parked", "unknown"],
        "operators": ["equals", "in"],
    },
    BusinessAttributeKey.GOOGLE_RATING.value: {
        "type": "number",
        "operators": ["less_than", "less_than_or_equal", "greater_than", "greater_than_or_equal"],
    },
    BusinessAttributeKey.GOOGLE_REVIEW_COUNT.value: {
        "type": "number",
        "operators": ["less_than", "less_than_or_equal", "greater_than", "greater_than_or_equal"],
    },
    BusinessAttributeKey.BUSINESS_OPERATIONAL.value: {
        "type": "boolean",
        "operators": ["equals"],
    },
    "website_branch_page": {
        "type": "boolean", "operators": ["equals"],
        "label": "Its listed website is one branch's page on a larger company's site (a chain, franchise or "
                 "national firm), not a site of its own",
    },
}

# Facts ScoutLead reads from a business's own website. A run collects them for
# its candidates when a filter needs them, so they can be required or excluded.
WEBSITE_FACTS: dict[str, dict[str, Any]] = {
    "online_booking_present": {
        "type": "boolean", "operators": ["equals"], "label": "Takes bookings or appointments online",
    },
    "online_payment_or_financing_present": {
        "type": "boolean", "operators": ["equals"], "label": "Takes payment or offers financing online",
    },
    "public_email_present": {
        "type": "boolean", "operators": ["equals"], "label": "Shows an email address on its website",
    },
    "public_phone_present": {
        "type": "boolean", "operators": ["equals"], "label": "Shows a phone number on its website",
    },
    "testimonials_present": {
        "type": "boolean", "operators": ["equals"], "label": "Shows customer testimonials on its website",
    },
    "privacy_policy_present": {
        "type": "boolean", "operators": ["equals"], "label": "Has a privacy policy on its website",
    },
    "domain_age_days": {
        "type": "number",
        "operators": ["less_than", "less_than_or_equal", "greater_than", "greater_than_or_equal"],
        "label": "Age of its website domain, in days (a young domain suggests a new business)",
    },
}
for _key, _fact in WEBSITE_FACTS.items():
    SUPPORTED_FACTS[_key] = {**_fact, "collected_from": "website"}

SUPPORTED_CONTACT_REQUIREMENTS = {"email", "phone", "any_contact"}

# How a filter on each fact reads to a person. The name comes from what is checked, never from the AI's
# wording, so a filter can't promise more than it filters ("no booking link" when only a phone is checked).
_YES_NO_LABELS = {
    BusinessAttributeKey.BUSINESS_OPERATIONAL.value: ("Open for business", "Closed"),
    "website_branch_page": ("Branch of a larger company", "Has its own website, not a branch page"),
    "online_booking_present": ("Takes bookings online", "No online booking"),
    "online_payment_or_financing_present": ("Takes payment or offers financing online", "No online payment or financing"),
    "public_email_present": ("Email address on its website", "No email address on its website"),
    "public_phone_present": ("Phone number on its website", "No phone number on its website"),
    "testimonials_present": ("Customer testimonials on its website", "No customer testimonials on its website"),
    "privacy_policy_present": ("Privacy policy on its website", "No privacy policy on its website"),
}
_WEBSITE_STATUS_LABELS = {
    "present": "a working website", "missing": "no website", "not_listed": "no website listed",
    "unavailable": "a website that doesn't load", "parked": "a parked website", "unknown": "an unchecked website",
}
_COUNT_WORDS = {"less_than": "Fewer than", "less_than_or_equal": "At most",
                "greater_than": "More than", "greater_than_or_equal": "At least"}
_LEVEL_WORDS = {"less_than": "under", "less_than_or_equal": "at most",
                "greater_than": "over", "greater_than_or_equal": "at least"}


def _number(value: float) -> str:
    return f"{value:g}"


def _age(days: float) -> str:
    for size, unit in ((365, "year"), (30, "month")):
        if days >= size and days % size == 0:
            count = int(days // size)
            return f"{count} {unit}{'' if count == 1 else 's'}"
    return f"{_number(days)} days"


def fact_label(key: str | None, operator: str | None, value: Any) -> str | None:
    """A filter's name, written from the fact, operator and value it checks; None for a fact with no wording."""
    if key in _YES_NO_LABELS and operator == "equals" and isinstance(value, bool):
        yes, no = _YES_NO_LABELS[key]
        return yes if value else no
    if key == BusinessAttributeKey.WEBSITE_STATUS.value and operator in {"equals", "in"}:
        values = value if isinstance(value, list) else [value]
        names = [_WEBSITE_STATUS_LABELS[item] for item in values if item in _WEBSITE_STATUS_LABELS]
        if not names or len(names) != len(values):
            return None
        if set(values) <= {"missing", "not_listed", "unavailable", "parked"} and len(values) > 1:
            return "No working website"
        return "Has " + " or ".join(names)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if key == BusinessAttributeKey.GOOGLE_REVIEW_COUNT.value and operator in _COUNT_WORDS:
        return f"{_COUNT_WORDS[operator]} {_number(value)} Google reviews"
    if key == BusinessAttributeKey.GOOGLE_RATING.value and operator in _LEVEL_WORDS:
        return f"Google rating {_LEVEL_WORDS[operator]} {_number(value)}"
    if key == "domain_age_days" and operator in _LEVEL_WORDS:
        return f"Website domain {_LEVEL_WORDS[operator]} {_age(value)} old"
    return None


def website_fact_keys(source_inputs: dict[str, Any] | None) -> list[str]:
    """Website facts a run's switched-on filters depend on, in the order they appear.

    "Nice to have" filters count too: a filter that is never read can't put the businesses that meet it first.
    """
    keys = [
        (criterion.get("predicate") or {}).get("key")
        for criterion in (source_inputs or {}).get("buyer_criteria", [])
    ]
    return list(dict.fromkeys(key for key in keys if key in WEBSITE_FACTS))


def compile_search_contract(intent: SourceRequestIntent) -> SearchContract:
    all_of: list[FactPredicate] = []
    any_of: list[FactPredicate] = []
    semantic_all_of: list[str] = []
    semantic_any_of: list[str] = []
    semantic_exclusions: list[str] = []
    unsupported: list[str] = []

    for criterion in intent.criteria:
        predicate = compile_fact_predicate(criterion)
        if predicate is not None:
            if criterion.mode == SearchCriterionMode.ALTERNATIVE:
                any_of.append(predicate)
            elif criterion.mode == SearchCriterionMode.REQUIRED:
                all_of.append(predicate)
            else:
                semantic_exclusions.append(criterion.description)
            continue
        if criterion.attribute_key:
            unsupported.append(f"{criterion.description} ({criterion.attribute_key})")
        if criterion.mode == SearchCriterionMode.REQUIRED:
            semantic_all_of.append(criterion.description)
        elif criterion.mode == SearchCriterionMode.ALTERNATIVE:
            semantic_any_of.append(criterion.description)
        else:
            semantic_exclusions.append(criterion.description)

    contacts = []
    for requirement in intent.contact_requirements:
        normalized = requirement.strip().lower()
        if normalized in SUPPORTED_CONTACT_REQUIREMENTS:
            contacts.append(normalized)
        else:
            unsupported.append(f"contact requirement: {requirement}")

    return SearchContract(
        all_of=tuple(_unique_predicates(all_of)),
        any_of=tuple(_unique_predicates(any_of)),
        semantic_all_of=tuple(dict.fromkeys(semantic_all_of)),
        semantic_any_of=tuple(dict.fromkeys(semantic_any_of)),
        semantic_exclusions=tuple(dict.fromkeys(semantic_exclusions)),
        contact_requirements=tuple(dict.fromkeys(contacts)),
        unsupported=tuple(dict.fromkeys(unsupported)),
    )


def search_contract_hash(
    intent: SourceRequestIntent,
    contract: SearchContract,
    *,
    evidence_max_age_days: int = 30,
) -> str:
    payload = {
        "intent_schema_version": intent.schema_version,
        "business_category": intent.business_category.strip().casefold(),
        "location": intent.location.strip().casefold(),
        "included_subcategories": sorted(
            value.strip().casefold() for value in intent.included_subcategories if value.strip()
        ),
        "evidence_max_age_days": evidence_max_age_days,
        "contract": contract.as_dict(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fact_catalog_for_prompt(registry: SourceProviderRegistry | None = None) -> dict[str, dict[str, Any]]:
    facts = dict(SUPPORTED_FACTS)
    if registry:
        for provider in registry.providers(enabled_only=True):
            dataset = registry.config(provider.id).get("dataset")
            if dataset is None:
                continue
            for key, signal in dataset.signals.items():
                operators = ["equals"]
                if signal.kind == "number":
                    operators += ["less_than", "less_than_or_equal", "greater_than", "greater_than_or_equal"]
                facts[key] = {"type": signal.kind, "operators": operators, "label": signal.label,
                              "provider": provider.id}
    if registry and registry.config("google_places").get("paused"):
        for key in GOOGLE_ONLY_FILTERS:
            facts.pop(key, None)
    return facts


def compile_fact_predicate(
    criterion: SearchIntentCriterion, registry: SourceProviderRegistry | None = None,
) -> FactPredicate | None:
    definition = fact_catalog_for_prompt(registry).get(criterion.attribute_key)
    if definition is None:
        return None
    operator_value = (criterion.operator or "").strip().lower()
    if operator_value not in definition["operators"]:
        return None
    try:
        operator = FactOperator(operator_value)
    except ValueError:
        return None
    value = criterion.value
    if operator == FactOperator.IN:
        if not isinstance(value, list) or not value:
            return None
        normalized_value: str | float | bool | tuple[str, ...] = tuple(str(item) for item in value)
    elif definition["type"] == "boolean":
        if not isinstance(value, bool):
            return None
        normalized_value = value
    elif definition["type"] == "number":
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            return None
        normalized_value = float(value)
    else:
        if not isinstance(value, str):
            return None
        normalized_value = value.strip().casefold() if definition.get("provider") else value
    if definition["type"] == "enum":
        allowed = set(definition.get("values") or [])
        values = normalized_value if isinstance(normalized_value, tuple) else (normalized_value,)
        if any(item not in allowed for item in values):
            return None
    return FactPredicate(criterion.attribute_key, operator, normalized_value)


def _unique_predicates(values: list[FactPredicate]) -> list[FactPredicate]:
    unique: dict[tuple, FactPredicate] = {}
    for value in values:
        raw_value = value.value if isinstance(value.value, tuple) else (value.value,)
        unique[(value.key, value.operator.value, *raw_value)] = value
    return list(unique.values())
