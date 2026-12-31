from __future__ import annotations

from source_providers.catalog import CONFIGURED_SEARCH_PROVIDER_ID, SOURCE_PROVIDERS


# Checks ScoutLead runs on a business it already knows, with what each one reads. They add facts about a
# business; they never discover one.
DERIVED_INSPECTION_LABELS = {
    "company_website_seed": "Website",
    "company_website_signal": "Website",
    "domain_rdap": "Domain registration",
    "pagespeed_mobile": "PageSpeed test",
    "website_presence_check": "Website",
}
DERIVED_INSPECTION_SOURCES = frozenset(DERIVED_INSPECTION_LABELS)
VERIFICATION_SOURCES = frozenset({"configured_search"})
DISCOVERY_PROVIDER_KEY = "discovery_provider_id"


def source_family(source: str | None) -> str:
    normalized = str(source or "").strip().lower()
    if normalized in DERIVED_INSPECTION_SOURCES:
        return "derived_inspection"
    if normalized in VERIFICATION_SOURCES:
        return "verification"
    if normalized:
        return "independent_discovery"
    return "unknown"


def independent_source_count(sources: set[str]) -> int:
    return sum(source_family(source) == "independent_discovery" for source in sources)


def web_search_has_business_proof(payload: dict) -> bool:
    """The website screening step confirmed a business in this search result."""
    raw = payload.get("raw")
    nested_proof = raw.get("business_proof") if isinstance(raw, dict) else None
    accepted_proof = ("structured_data", "site_contact")
    return payload.get("business_proof") in accepted_proof or nested_proof in accepted_proof


def discovery_provider_id(source: str | None, payload: dict) -> str | None:
    raw = payload.get("raw")
    raw = raw if isinstance(raw, dict) else {}
    provider = payload.get(DISCOVERY_PROVIDER_KEY) or raw.get(DISCOVERY_PROVIDER_KEY)
    if not isinstance(provider, str) or not provider:
        if source_family(source) == "independent_discovery" or (
            source == CONFIGURED_SEARCH_PROVIDER_ID
            and web_search_has_business_proof(payload)
        ):
            provider = source
        else:
            return None
    spec = SOURCE_PROVIDERS.get(provider or "")
    return provider if spec and "discover" in spec.roles else None


def lead_discovery_provider(raw_sources: list[dict] | None) -> str | None:
    for item in raw_sources or []:
        if not isinstance(item, dict):
            continue
        raw = item.get("raw")
        provider = discovery_provider_id(item.get("source"), raw if isinstance(raw, dict) else item)
        if provider:
            return provider
    return None
