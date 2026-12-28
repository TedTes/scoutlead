"""Is a map listing the kind of business the search asked for?

Map sources answer a text query with nearby listings that only loosely match it:
"dentists in Toronto" can return a dental lab, a pharmacy or a spa. Before a
listing becomes a lead, compare the search words with the listing's own type
labels and name. A listing is rejected only on a clear conflict: it has specific
type labels and neither they nor its name share a word with the search.
Generic words ("services", "companies", "near me") never decide either way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from source_providers.catalog import TORONTO_LICENCES_PROVIDER_ID

FitStatus = Literal["fits", "conflict", "unknown"]

# Words that say nothing about what a business does.
GENERIC_WORDS = frozenset({
    "a", "an", "and", "the", "of", "for", "in", "near", "me", "with", "to", "or", "by", "on", "at",
    "local", "small", "independent", "best", "top", "new", "owned", "family", "based",
    "business", "businesses", "company", "companies", "firm", "firms", "service", "services",
    "provider", "providers", "contractor", "contractors", "agency", "agencies", "shop", "shops",
    "store", "stores", "studio", "studios", "clinic", "clinics", "center", "centers", "centre",
    "centres", "office", "offices", "group", "groups", "professional", "professionals", "specialist",
    "specialists", "expert", "experts", "team", "teams", "co", "inc", "ltd", "llc", "corp",
    "commercial", "residential", "home", "house", "general", "place", "places", "location",
    "locations", "owner", "owners", "operator", "operators", "brand", "brands", "organization",
    "organizations", "establishment", "establishments", "point", "interest",
})

# Google Places types that every listing of a kind carries; they can't confirm or contradict.
GENERIC_TYPES = frozenset({
    "establishment", "point_of_interest", "store", "service", "health", "food", "finance",
    "general_contractor", "local_business", "premise", "business", "professional_services",
    "corporate_office", "home_goods_store", "shopping_mall", "geocode", "street_address",
    # Catch-all labels Google gives many unrelated businesses (a law firm listed as "consultant").
    "consultant", "supplier", "manufacturer", "wholesaler", "association_or_organization",
    "storage", "warehouse_store",
})

# Different words people and map sources use for the same kind of business.
ALIASES: tuple[frozenset[str], ...] = tuple(frozenset(group) for group in (
    {"auto", "car", "vehicle", "automotive", "motor"},
    {"lawyer", "attorney", "legal", "law", "solicitor", "barrister"},
    {"cafe", "coffee", "espresso"},
    {"doctor", "physician", "medical", "doctors"},
    {"vet", "veterinary", "veterinarian", "animal"},
    {"gym", "fitness", "crossfit"},
    {"salon", "hair", "barber", "beauty", "stylist"},
    {"realtor", "real", "estate", "realty", "brokerage"},
    {"accountant", "accounting", "cpa", "bookkeeping", "bookkeeper", "tax"},
    {"daycare", "childcare", "child", "preschool", "nursery"},
    {"dentist", "dental", "orthodontist", "orthodontic"},
    {"hotel", "motel", "inn", "lodging", "hostel"},
    {"restaurant", "eatery", "bistro", "diner", "grill", "meal"},
    {"bar", "pub", "brewery", "taproom", "tavern"},
    {"hvac", "heating", "cooling", "furnace", "air", "conditioning"},
    {"plumber", "plumbing"},
    {"electrician", "electrical", "electric"},
    {"roofer", "roofing", "roof"},
    {"painter", "painting"},
    {"mover", "moving", "relocation", "storage"},
    {"landscaper", "landscaping", "lawn", "garden", "gardening"},
    {"cleaner", "cleaning", "janitorial", "maid"},
    {"insurance", "insurer"},
    {"pharmacy", "drugstore", "chemist"},
    {"church", "parish", "ministry", "worship"},
    {"school", "academy", "tutoring", "tutor", "education"},
    {"venue", "hall", "banquet", "event", "events"},
    {"spa", "massage", "wellness"},
    {"physiotherapy", "physiotherapist", "physio", "physical", "therapy", "rehab"},
    {"chiropractor", "chiropractic"},
    {"florist", "flower", "flowers"},
    {"bakery", "baker", "pastry"},
    {"grocery", "supermarket", "market"},
    {"security", "alarm", "surveillance", "cctv", "access", "locksmith"},
    {"gutter", "eavestrough", "trough", "downspout", "roofing", "roofer"},
    {"renovation", "remodeling", "remodel", "construction", "builder", "contracting"},
))

WORD = re.compile(r"[a-z0-9]+")

# A name like "Torbram Electric Supply" is a supplier to the trade, not the trade itself,
# unless the search asks for suppliers.
SUPPLIER_WORDS = frozenset({
    "supply", "supplies", "supplier", "suppliers", "wholesale", "wholesaler", "wholesalers",
    "distributor", "distributors", "distribution", "distributing",
})


@dataclass(frozen=True)
class TypeFit:
    status: FitStatus
    reason: str
    matched: tuple[str, ...] = ()
    types: tuple[str, ...] = ()


def _words(text: str) -> list[str]:
    return [word for word in WORD.findall(text.casefold()) if word not in GENERIC_WORDS and len(word) >= 3]


def _singular(word: str) -> str:
    for suffix, replacement in (("ies", "y"), ("ses", "s"), ("es", "e"), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            return word[: len(word) - len(suffix)] + replacement
    return word


def _expanded(words: list[str]) -> set[str]:
    out = {_singular(word) for word in words} | set(words)
    for group in ALIASES:
        if out & group:
            out |= group
    return out


def _related(left: str, right: str) -> bool:
    if left == right:
        return True
    shorter, longer = sorted((left, right), key=len)
    # "law"/"lawyer", "dental"/"dentist" (shared 5-letter stem), "roof"/"roofing".
    return (len(shorter) >= 3 and longer.startswith(shorter)) or (
        len(shorter) >= 5 and longer[:5] == shorter[:5]
    )


def _shared(wanted: set[str], found: set[str]) -> list[str]:
    return sorted({word for word in found if any(_related(word, other) for other in wanted)})


def listing_types(provider_id: str, raw: dict[str, Any] | None) -> list[str]:
    """The listing's own type labels from a map source, specific ones only."""
    raw = raw or {}
    labels: list[str] = []
    if provider_id.startswith("google_places"):
        primary = raw.get("primaryType")
        if isinstance(primary, str):
            labels.append(primary)
        types = raw.get("types")
        if isinstance(types, list):
            labels.extend(value for value in types if isinstance(value, str))
        display = raw.get("primaryTypeDisplayName")
        if isinstance(display, dict) and isinstance(display.get("text"), str):
            labels.append(display["text"])
    elif provider_id.startswith("openstreetmap"):
        tags = raw.get("tags") if isinstance(raw.get("tags"), dict) else {}
        for key in ("shop", "amenity", "craft", "office", "healthcare", "tourism", "leisure", "club"):
            value = tags.get(key)
            if isinstance(value, str) and value not in {"yes", "company", "commercial", "retail", "general"}:
                labels.append(value)
    elif provider_id == TORONTO_LICENCES_PROVIDER_ID:
        labels.extend(value for value in raw.get("listing_types", []) if isinstance(value, str))
    return [label for label in dict.fromkeys(labels) if label.casefold() not in GENERIC_TYPES]


def check_type_fit(term: str, *, name: str, provider_id: str, raw: dict[str, Any] | None) -> TypeFit:
    """Compare the search words with a listing's type labels and name."""
    wanted_words = _words(term)
    types = listing_types(provider_id, raw)
    if not wanted_words:
        return TypeFit("unknown", "The search words don't name a kind of business.", types=tuple(types))
    wanted = _expanded(wanted_words)
    raw_name_words = set(WORD.findall(name.casefold()))
    if raw_name_words & SUPPLIER_WORDS and not set(WORD.findall(term.casefold())) & SUPPLIER_WORDS:
        return TypeFit("conflict", "The name says it's a supplier, not the kind of business the search asked for.",
                       types=tuple(types))
    type_words = set(_expanded(_words(" ".join(label.replace("_", " ") for label in types))))
    name_words = set(_expanded(_words(name)))
    matched = _shared(wanted, type_words | name_words)
    if matched:
        return TypeFit("fits", "The listing's type or name matches the search.", tuple(matched), tuple(types))
    if types:
        return TypeFit(
            "conflict",
            f"Listed as {', '.join(label.replace('_', ' ') for label in types[:3])}, not what the search asked for.",
            types=tuple(types),
        )
    return TypeFit("unknown", "The listing has no specific type to check.", types=tuple(types))
