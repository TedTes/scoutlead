"""Deterministic checks for a search spec: what can run, and what is missing."""

from __future__ import annotations

import re
from functools import lru_cache

from business_index.contracts import compile_fact_predicate
from business_index.schemas import FactPredicate
from search_specs.schemas import (
    Channel, PlannedSearch, SearchSpec, SignalCheck, SpecCheck, SpecIssue, SpecPlace, SpecSignal,
)
from source_providers.catalog import SourceProviderSpec
from business_index.toronto_licences import supports_place as toronto_licences_cover
from source_providers.places_retirement import GOOGLE_ONLY_FILTERS
from source_providers.registry import SourceProviderRegistry
from source_requests.schemas import SearchCriterionMode, SearchIntentCriterion
from territories.location_catalog import cities, regions

COUNTRY_NAMES = {"CA": "Canada", "US": "United States"}
MAX_PLANNED_SEARCHES = 24
MAX_TERMS_PER_AUDIENCE = 3
CHANNEL_CAPABILITY = {"local": "local_business", "web": "public_web"}
CHANNEL_ADAPTERS = {
    "local": {"google_places", "openstreetmap", "apify_actor", "registry_index"},
    "web": {"configured_search", "apify_actor"},
}


def channel_sources(
    registry: SourceProviderRegistry, channel: Channel, country: str | None,
) -> list[SourceProviderSpec]:
    """Connected discovery sources that can search this channel in this country."""
    capability = CHANNEL_CAPABILITY.get(channel)
    if capability is None:
        return []
    return [
        provider for provider in registry.providers(enabled_only=True)
        if "discover" in provider.roles
        and provider.adapter_kind in CHANNEL_ADAPTERS[channel]
        and capability in provider.capabilities
        and (not country or not provider.country_codes or country in provider.country_codes)
    ]


def list_lookup_source(registry: SourceProviderRegistry, country: str | None) -> SourceProviderSpec | None:
    """The source that finds a listed business by name: Google Places first, else web search."""
    local = next((item for item in channel_sources(registry, "local", country) if item.adapter_kind == "google_places"), None)
    return local or next(iter(channel_sources(registry, "web", country)), None)


@lru_cache(maxsize=4)
def _city_index(country: str) -> dict[str, dict]:
    return {city["id"]: city for city in cities(country)}


@lru_cache(maxsize=4)
def _region_index(country: str) -> dict[str, str]:
    return {region["code"]: region["name"] for region in regions(country)}


def place_query_label(place: SpecPlace, country: str) -> str | None:
    """The location text sent to sources, or None when the place isn't in the catalog."""
    if place.kind == "city":
        city = _city_index(country).get(place.id)
        if city is None:
            return None
        return ", ".join(part for part in (city["name"], city.get("region_name")) if part)
    name = _region_index(country).get(place.id)
    return name


def resolve_place(name: str, country: str) -> SpecPlace | None:
    """Match a typed city or province/state name to the catalog."""
    text = " ".join(name.replace(",", " , ").split()).strip(" ,").casefold()
    if not text:
        return None
    for code, region_name in _region_index(country).items():
        if text in {region_name.casefold(), code.casefold()}:
            return SpecPlace(kind="region", id=code, label=region_name)
    head, _, rest = text.partition(" , ")
    matches = [city for city in _city_index(country).values() if city["name"].casefold() == head.strip()]
    if rest:
        region = rest.split(" , ")[0].strip()
        matches = [city for city in matches
                   if region in {str(city.get("region_name") or "").casefold(), str(city.get("region_code") or "").casefold()}]
    if not matches:
        return None
    city = max(matches, key=lambda item: item.get("population") or 0)
    return SpecPlace(kind="city", id=city["id"], label=city["label"])


def signal_predicate(signal: SpecSignal, registry: SourceProviderRegistry) -> FactPredicate | None:
    if not signal.attribute_key:
        return None
    criterion = SearchIntentCriterion(
        id=signal.id, description=signal.label,
        mode=SearchCriterionMode.EXCLUDED if signal.mode == "excluded" else SearchCriterionMode.REQUIRED,
        attribute_key=signal.attribute_key, operator=signal.operator, value=signal.value,
        evidence_requirement=signal.evidence_needed or "Public business evidence",
    )
    return compile_fact_predicate(criterion, registry)


def same_check(signal: SpecSignal) -> tuple | None:
    """What a filter checks (fact, operator, value), so two filters that check the same thing count as one.

    None for a note with no fact: those are told apart by their wording.
    """
    if not signal.attribute_key:
        return None
    value = tuple(signal.value) if isinstance(signal.value, list) else signal.value
    return signal.attribute_key, signal.operator, value


def search_terms(keywords: str) -> list[str]:
    """Separate search terms: "plumbers, electricians" runs two searches, not one long query."""
    terms: list[str] = []
    for part in re.split(r"[,;\n]|\s+/\s+|\s+or\s+", keywords, flags=re.IGNORECASE):
        term = " ".join(part.split()).strip(" .")
        if len(term) >= 3 and term.casefold() not in {item.casefold() for item in terms}:
            terms.append(term)
    return terms[:MAX_TERMS_PER_AUDIENCE]


# One word naming an industry or a topic, not a kind of business: searched alone it finds magazines,
# guides and brands rather than businesses ("fashion" instead of "clothing boutique").
INDUSTRY_WORDS = frozenset({
    "agriculture", "apparel", "automotive", "beauty", "business", "businesses", "commerce", "construction",
    "design", "e-commerce", "ecommerce", "education", "energy", "entertainment", "fashion", "finance", "fitness",
    "food", "health", "healthcare", "hospitality", "industry", "lifestyle", "logistics", "manufacturing",
    "marketing", "media", "online", "real estate", "retail", "services", "shopping", "software", "sports",
    "technology", "tech", "tourism", "travel", "wellness",
})


def business_type_terms(keywords: str) -> list[str]:
    """The search terms that name a kind of business; lone industry words are left out."""
    return [term for term in search_terms(keywords) if term.casefold() not in INDUSTRY_WORDS]


def is_long_keyword_list(keywords: str) -> bool:
    """The old format: one long run of words instead of separate search terms."""
    terms = search_terms(keywords)
    return len(terms) == 1 and len(terms[0].split()) > 4


def audience_query(keywords: str, channel: Channel, place: str | None, country: str | None) -> str:
    where = place or COUNTRY_NAMES.get(country or "", "")
    if channel == "local":
        return f"{keywords} in {where}".strip() if where else keywords
    return f"{keywords} {where}".strip()


def check_spec(spec: SearchSpec, registry: SourceProviderRegistry) -> SpecCheck:
    issues: list[SpecIssue] = []
    country = spec.country_code
    selected = [audience for audience in spec.audiences if audience.selected]
    lists_on = any(source.enabled for source in spec.sources)

    if not selected and not lists_on:
        issues.append(SpecIssue(field="audiences", code="no_audience",
                                message="Choose at least one business type or public list to search."))
    if not country:
        issues.append(SpecIssue(field="country", code="missing_country", message="Choose the country to search."))

    place_labels: list[tuple[SpecPlace, str]] = []
    if country:
        for place in spec.places:
            label = place_query_label(place, country)
            if label is None:
                issues.append(SpecIssue(
                    field="places", code="unknown_place", target_id=place.id,
                    message=f"{place.label} isn't a known {'city' if place.kind == 'city' else 'province or state'} "
                            f"in {COUNTRY_NAMES[country]}. Choose it again from the list.",
                ))
            else:
                place_labels.append((place, label))
    elif spec.places:
        issues.append(SpecIssue(field="places", code="country_required",
                                message="Choose a country before choosing places."))

    searches: list[PlannedSearch] = []
    needs_place_sources: set[str] = set()
    for audience in selected:
        terms = search_terms(audience.keywords)
        if not terms:
            issues.append(SpecIssue(
                field="audiences", code="missing_keywords", target_id=audience.id,
                message=f"Add search words for “{audience.label}”, such as the type of business to look for.",
            ))
            continue
        if audience.channel == "other":
            issues.append(SpecIssue(
                field="audiences", code="no_source_for_channel", target_id=audience.id,
                message=f"No connected source can find “{audience.label}”. Turn it off, or connect a source "
                        "that lists these companies.",
            ))
            continue
        if not country:
            continue
        sources = channel_sources(registry, audience.channel, country)
        if not sources:
            kind = "local business listings" if audience.channel == "local" else "public web search"
            issues.append(SpecIssue(
                field="audiences", code="no_source_for_channel", target_id=audience.id,
                message=f"“{audience.label}” needs {kind}, which isn't connected for {COUNTRY_NAMES[country]}.",
            ))
            continue
        if audience.channel == "local" and not place_labels:
            needs_place_sources.update(source.label for source in sources)
            continue
        places: list[str | None] = [label for _, label in place_labels] or [None]
        start = len(searches)
        for source in sources:
            for term in terms:
                for place in places:
                    if source.adapter_kind == "registry_index" and not toronto_licences_cover(place):
                        continue
                    searches.append(PlannedSearch(
                        source_id=source.id, source_label=source.label, audience_id=audience.id,
                        query=audience_query(term, audience.channel, place, country), place=place, term=term,
                    ))
        if len(searches) == start:
            issues.append(SpecIssue(
                field="audiences", code="no_source_for_channel", target_id=audience.id,
                message=f"No connected source covers the places selected for “{audience.label}”.",
            ))
    if needs_place_sources:
        issues.append(SpecIssue(
            field="places", code="needs_place",
            message=f"Choose at least one city or province. {', '.join(sorted(needs_place_sources))} "
                    "search by location.",
        ))
    if len(searches) > MAX_PLANNED_SEARCHES:
        issues.append(SpecIssue(
            field="limit", code="too_many_searches",
            message=f"This would run {len(searches)} source searches. Choose fewer audiences or places "
                    f"(at most {MAX_PLANNED_SEARCHES}).",
        ))

    signal_checks = []
    for signal in spec.signals:
        verifiable = signal_predicate(signal, registry) is not None
        if registry.config("google_places").get("paused") and signal.attribute_key in GOOGLE_ONLY_FILTERS:
            unavailable = "Google Places is paused."
            signal_checks.append(SignalCheck(id=signal.id, verifiable=False, unavailable_reason=unavailable))
            if signal.enabled:
                issues.append(SpecIssue(
                    field="signals", code="google_places_paused", target_id=signal.id,
                    message=f"{unavailable} Turn off “{signal.label}” to run this search.",
                ))
            continue
        signal_checks.append(SignalCheck(id=signal.id, verifiable=verifiable,
                                         read_from_website=not verifiable and signal.mode == "preferred"))
        # A "nice to have" no source can check is read from each lead's website by the AI. A must-have or
        # exclude that can't be checked blocks the run: quietly dropping it would return leads that don't meet it.
        if signal.enabled and signal.mode in {"required", "excluded"} and not verifiable:
            issues.append(SpecIssue(
                field="signals", code="unverifiable_required", target_id=signal.id,
                message=f"ScoutLead can't check “{signal.label}” with the connected sources. "
                        "Turn it off to run this search.",
            ))

    if lists_on and not searches and list_lookup_source(registry, country) is None:
        issues.append(SpecIssue(
            field="sources", code="no_list_lookup",
            message="Public lists need Google Places or web search connected to find the businesses they name.",
        ))
    if not issues and not searches and not lists_on:
        issues.append(SpecIssue(field="sources", code="nothing_to_run",
                                message="The selected audiences don't produce a search. Review them."))
    return SpecCheck(runnable=not issues, issues=issues, searches=searches, signals=signal_checks)
