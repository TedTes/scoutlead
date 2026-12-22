"""What a Find leads search is called, and which runs are re-runs of the same search.

Pure functions over a run's source inputs, so the data migration that renames
older runs uses exactly the same rules as new runs.
"""

from __future__ import annotations

import hashlib
import json
import re

NAME_LIMIT = 80
SHORT_LIMIT = 28
# Parts of a long buyer label that a short name can drop: "Facility Maintenance and Snow Removal Services"
# becomes "Facility Maintenance".
_SPLIT = re.compile(r"\s+(?:and|&|or)\s+|,\s*|\s+\(|\s+[-–—]\s+", re.IGNORECASE)
_TRAILING = re.compile(r"\s+(?:services?|providers?|companies|businesses|firms)$", re.IGNORECASE)


def short_label(label: str, short: str | None = None) -> str:
    """One to three words for a buyer type or list: the AI's short name, else the label's first part."""
    text = (short or "").strip()
    if not text:
        text = _SPLIT.split(label.strip(), maxsplit=1)[0]
        text = _TRAILING.sub("", text).strip() or label.strip()
    if len(text) > SHORT_LIMIT:
        text = text[:SHORT_LIMIT].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


def _on_items(spec: dict) -> list[tuple[int, str]]:
    """What the search looks for, strongest first: public lists before business types."""
    items = []
    for source in spec.get("sources") or []:
        if source.get("enabled"):
            items.append((0, -(source.get("strength") or 3), short_label(str(source.get("name") or "List"),
                                                                      source.get("short"))))
    for audience in spec.get("audiences") or []:
        if audience.get("selected", True) and audience.get("label"):
            items.append((1, -(audience.get("strength") or 3), short_label(str(audience["label"]),
                                                                        audience.get("short"))))
    return [(kind, label) for kind, _, label in sorted(items, key=lambda item: (item[0], item[1]))]


def search_name(spec: dict, places: list[str]) -> str:
    """'Snow removal, Trade contractors +1 · Toronto': what it looks for, then where."""
    labels = [label for _, label in _on_items(spec)] or ["Search"]
    what = ", ".join(labels[:2]) + (f" +{len(labels) - 2}" if len(labels) > 2 else "")
    cities = [str(place).split(",")[0].strip() for place in places if str(place).strip()]
    where = ", ".join(cities[:2]) + (f" +{len(cities) - 2}" if len(cities) > 2 else "")
    name = f"{what} · {where}" if where else what
    return name[:NAME_LIMIT]


def distinguishing_filter(spec: dict) -> str:
    """A filter that sets this search apart from another with the same name."""
    for signal in spec.get("signals") or []:
        if signal.get("enabled", True) and signal.get("attribute_key") and signal.get("mode") in {"required", "excluded"}:
            label = str(signal.get("label") or "").strip()
            return ("not " if signal.get("mode") == "excluded" else "") + label[:SHORT_LIMIT]
    return ""


def search_key(inputs: dict) -> str:
    """Runs with the same key searched for the same things in the same places: re-runs of one search."""
    spec = inputs.get("search_spec") or {}
    shape = {
        "audiences": sorted(
            (str(item.get("label", "")).casefold(), str(item.get("keywords", "")).casefold())
            for item in spec.get("audiences") or [] if item.get("selected", True)
        ),
        "lists": sorted(str(item.get("url", "")) for item in spec.get("sources") or [] if item.get("enabled")),
        "places": sorted(str(place).casefold() for place in inputs.get("search_places") or []),
        "filters": sorted(
            json.dumps([item.get("attribute_key"), item.get("operator"), item.get("value"), item.get("mode")],
                       sort_keys=True, default=str)
            for item in spec.get("signals") or [] if item.get("enabled", True) and item.get("attribute_key")
        ),
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:16]


def old_auto_name(inputs: dict) -> str:
    """The name runs got before short names: every selected buyer label joined together."""
    spec = inputs.get("search_spec") or {}
    return " · ".join(
        str(item["label"]) for item in spec.get("audiences") or [] if item.get("selected", True) and item.get("label")
    )
