"""Where a lead's business was found, and what each piece of evidence was read from, in words people read.

Every name comes from the registry that defines the source: the provider catalog for discovery sources,
the inspection checks for facts ScoutLead reads later, the website check, and the public list a finding
names. Nothing is guessed from the wording of a source code; an unknown source has no label.
"""

from __future__ import annotations

from business_evidence.families import DERIVED_INSPECTION_LABELS, lead_discovery_provider
from business_index.fit_check import SOURCE as WEBSITE_CHECK_SOURCE
from business_index.public_lists import FACT_PREFIX as PUBLIC_LIST_FACT_PREFIX
from source_providers.catalog import SOURCE_PROVIDERS


def is_public_list_fact(key: str | None) -> bool:
    return bool(key) and str(key).startswith(PUBLIC_LIST_FACT_PREFIX)


def public_list_name(label: str) -> str:
    """The list a "Listed in …" finding names: the label is built from the list's name."""
    return label.removeprefix("Listed in ").strip() or label


def evidence_source_label(source: str | None, *, key: str | None = None, label: str = "") -> str | None:
    """What one finding was read from: a public list, the business's website, its domain registration, or
    the provider that listed it."""
    if is_public_list_fact(key):
        return public_list_name(label)
    if source == WEBSITE_CHECK_SOURCE:
        return "Website"
    if source in DERIVED_INSPECTION_LABELS:
        return DERIVED_INSPECTION_LABELS[source]
    spec = SOURCE_PROVIDERS.get(source or "")
    return spec.label if spec else None


def discovery_source_label(raw_sources: list[dict] | None) -> str | None:
    """The first source that discovered the business, as its provider names itself. Later checks (website,
    domain) are skipped: they read a business ScoutLead already had."""
    provider = lead_discovery_provider(raw_sources)
    return SOURCE_PROVIDERS[provider].label if provider else None
