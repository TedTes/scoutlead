"""Identifiers and policy shared by the Places pause and the cleanup preview."""

import re


GOOGLE_PLACES_SOURCES = frozenset({"google_places", "google_places_seed"})
GOOGLE_ONLY_FILTERS = frozenset({"google_rating", "google_review_count", "google_business_profile_present"})
GOOGLE_PAUSED_MESSAGE = "Google Places is paused."
GOOGLE_WRITE_ERROR = "Google Places content cannot be stored. Only a Place ID may be retained."
BUSINESS_DETAILS_UNAVAILABLE = "Business details unavailable"

_PLACES_PAYLOAD_KEYS = GOOGLE_ONLY_FILTERS | {
    "google_places", "googleMapsUri", "googleMapsUrl", "google_maps_uri", "google_maps_url",
    "google_website_listed", "userRatingCount",
}
_PROVENANCE_KEYS = ("source", "source_provider", "provider", "provider_id", "attribute_key")


def google_source(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower().removeprefix("__source_payload__:") in GOOGLE_PLACES_SOURCES


def contains_google_places_content(value: object) -> bool:
    """Reject explicitly marked Places payloads, including wrapped or mixed-source snapshots."""
    if isinstance(value, list | tuple):
        return any(contains_google_places_content(item) for item in value)
    if not isinstance(value, dict):
        return False
    if any(google_source(value.get(key)) for key in _PROVENANCE_KEYS):
        return True
    attribute = value.get("attribute_key", value.get("key"))
    if isinstance(attribute, str) and attribute in GOOGLE_ONLY_FILTERS and value.get("value") is not None:
        return True
    return any(
        (key in _PLACES_PAYLOAD_KEYS and item is not None) or contains_google_places_content(item)
        for key, item in value.items()
    )


def strip_google_places_content(value):
    """Drop Google records and keep independently sourced siblings in mixed payloads."""
    if isinstance(value, list):
        return [clean for item in value if (clean := strip_google_places_content(item)) is not None or item is None]
    if not isinstance(value, dict):
        return value
    if any(google_source(value.get(key)) for key in _PROVENANCE_KEYS):
        return None
    attribute = value.get("attribute_key", value.get("key"))
    if isinstance(attribute, str) and attribute in GOOGLE_ONLY_FILTERS and value.get("value") is not None:
        return None
    return {
        key: clean
        for key, item in value.items()
        if (key not in _PLACES_PAYLOAD_KEYS or item is None)
        and ((clean := strip_google_places_content(item)) is not None or item is None)
    }


def place_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.removeprefix("places/")
    return value if re.fullmatch(r"[A-Za-z0-9_-]{4,255}", value) else None


def existing_place_id(stored: object, payload: object, *, source: object = None) -> str | None:
    """Resolve a known ID for display without fetching or writing listing data."""
    if identifier := place_id(stored):
        return identifier
    identifiers = place_ids_from_payload(payload, google_source=google_source(source))
    return next(iter(identifiers)) if len(identifiers) == 1 else None


def place_ids_from_payload(payload: object, *, google_source: bool = False) -> set[str]:
    """Read explicit Place IDs, or Google response IDs when provenance is known."""
    if isinstance(payload, list):
        return {value for row in payload for value in place_ids_from_payload(row, google_source=google_source)}
    if not isinstance(payload, dict):
        return set()
    google_source = google_source or any(
        payload.get(key) in GOOGLE_PLACES_SOURCES
        for key in ("source", "source_provider", "provider", "provider_id")
        if isinstance(payload.get(key), str)
    )
    keys = ("google_place_id", "googlePlaceId", "place_id", "placeId")
    found = {value for key in keys if (value := place_id(payload.get(key)))}
    if google_source:
        for key in ("id", "external_id", "source_external_id"):
            if value := place_id(payload.get(key)):
                found.add(value)
    for key in ("raw", "result", "places", "raw_payload", "raw_sources", "source"):
        found.update(place_ids_from_payload(payload.get(key), google_source=google_source))
    found.update(place_ids_from_payload(payload.get("google_places"), google_source=True))
    return found
