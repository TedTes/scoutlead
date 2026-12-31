"""What kind of evidence a lead matched on.

Every lead gets one label, so a buyer sees what the match rests on:

- need:     a visible problem (no online booking, no website, few reviews)
- trigger:  a recent, dated event (a new website domain, a listed award or tender)
- fit_fact: something specific about the business beyond its type
- category: business type and location only; a plain list, never a match

A product can set which kind it relies on most (its main and second evidence
type). The label is the first kind, in that order, that the lead has evidence for.
"""

from __future__ import annotations

from typing import Any, Iterable

NEED = "need"
TRIGGER = "trigger"
FIT_FACT = "fit_fact"
CATEGORY = "category"
EVIDENCE_KINDS = (NEED, TRIGGER, FIT_FACT)
DEFAULT_ORDER = (NEED, TRIGGER, FIT_FACT)
WEBSITE_CHECK_SOURCE = "website"
WEBSITE_QUOTE_REVIEW = "quote_review"

_GAP_WEBSITE_STATES = {"missing", "not_listed", "unavailable", "parked"}
_LOW = {"less_than", "less_than_or_equal"}
_LOW_IS_A_GAP = {"google_review_count", "google_rating"}
_LOW_IS_RECENT = {"domain_age_days"}


def evidence_kind(key: str | None, operator: str | None, value: Any, *, event_date: str | None = None) -> str:
    """Classify one verified finding. Code decides; the AI never sets this."""
    if event_date:
        return TRIGGER
    if key in _LOW_IS_RECENT and operator in _LOW:
        return TRIGGER
    if key == "website_status" and value in _GAP_WEBSITE_STATES:
        return NEED
    if key in _LOW_IS_A_GAP and operator in _LOW:
        return NEED
    if isinstance(value, bool) and value is False and key and key.endswith("_present"):
        return NEED
    return FIT_FACT


def evidence_order(main: str | None = None, second: str | None = None) -> tuple[str, ...]:
    """The product's main type, then its second, then the default order."""
    chosen = [kind for kind in (main, second) if kind in EVIDENCE_KINDS]
    return tuple(dict.fromkeys([*chosen, *DEFAULT_ORDER]))


def order_from_inputs(source_inputs: dict | None) -> tuple[str, ...]:
    spec = (source_inputs or {}).get("search_spec") or {}
    return evidence_order(spec.get("evidence_main"), spec.get("evidence_second"))


def summarize(findings: Iterable[dict], order: Iterable[str] = DEFAULT_ORDER) -> dict:
    """The lead's label and the one finding that explains it.

    Only verified findings count. A verified "excluded" criterion means the
    business lacks something the buyer ruled out: that is not evidence of fit.
    """
    by_kind: dict[str, dict] = {}
    for finding in findings:
        if finding.get("status") != "verified" or finding.get("effect") == "excluded":
            continue
        predicate = finding.get("predicate") or {}
        kind = finding.get("kind") if finding.get("kind") in EVIDENCE_KINDS else evidence_kind(
            finding.get("key") or predicate.get("key"),
            finding.get("operator") or predicate.get("operator"),
            finding.get("value"),
            event_date=finding.get("event_date"),
        )
        by_kind.setdefault(kind, finding)
    for kind in order:
        finding = by_kind.get(kind)
        if finding is not None:
            return {
                "label": kind,
                "why": str(finding.get("label") or ""),
                "source_url": finding.get("source_url"),
                "observed_at": finding.get("observed_at"),
                "event_date": finding.get("event_date"),
                "kinds": [k for k in order if k in by_kind],
            }
    return {"label": CATEGORY, "why": "", "source_url": None, "observed_at": None, "event_date": None, "kinds": []}


def rank_key(evidence: dict | None, order: Iterable[str] = DEFAULT_ORDER) -> int:
    """Lower ranks first: the product's main type, then the rest, category last."""
    kinds = list(order)
    label = (evidence or {}).get("label")
    return kinds.index(label) if label in kinds else len(kinds)


def current_buyer_findings(findings: list[dict]) -> list[dict]:
    """Older website checks established quote presence only. Keep those filters unconfirmed."""
    return [
        {**finding, "status": "unknown", "value": None, "source": None, "source_url": None}
        if finding.get("source") == WEBSITE_CHECK_SOURCE and not finding.get(WEBSITE_QUOTE_REVIEW)
        else finding
        for finding in findings
    ]


def lead_evidence(raw_sources: list[dict] | None) -> dict | None:
    """The evidence summary stored with a lead's latest match."""
    for item in reversed(raw_sources or []):
        evidence = item.get("evidence") if isinstance(item, dict) else None
        if isinstance(evidence, dict) and evidence.get("label"):
            findings = item.get("buyer_match")
            if isinstance(findings, list):
                current = current_buyer_findings(findings)
                if current != findings:
                    order = tuple(dict.fromkeys([*(evidence.get("kinds") or []), *DEFAULT_ORDER]))
                    return summarize(current, order)
            return evidence
    return None
