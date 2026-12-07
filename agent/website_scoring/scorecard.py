"""Website scorecard: findings per rubric check, plus a computed summary.

The findings (result, evidence, what was inspected) are what the verdict step
reads.  The numeric summary is shown to people for orientation only; it plays no
part in deciding whether a lead qualifies.

Summary rules:
1. pass = full points, partial = half, fail = 0, unknown = left out (never a fail).
2. Category score = earned / known points x weight.  A category with less than half
   of its points known is "not enough data" and left out of the site score.
3. Site score = earned / known points in scored categories x 100, shown with coverage.
4. Average = mean of scored category percentages (weights ignored).
5. Opportunity = 100 - site score.
"""

from __future__ import annotations

from typing import Any

from website_scoring.rubric import (
    CATEGORIES,
    CHECK_VALUES,
    CHECKS,
    CHECKS_BY_ID,
    RUBRIC_VERSION,
)

VALUE_FACTOR = {"pass": 1.0, "partial": 0.5, "fail": 0.0}


def check_result(
    value: str,
    evidence: str | None,
    *,
    source: str,
    reason: str | None = None,
    inspected: str | None = None,
) -> dict[str, Any]:
    """Build one finding.  A known value without evidence becomes unknown."""
    normalized = value if value in CHECK_VALUES else "unknown"
    text = (evidence or "").strip()[:300] or None
    if normalized != "unknown" and not text:
        return unknown("No evidence given.", source=source, inspected=inspected)
    if normalized == "unknown":
        return unknown((reason or "").strip()[:200] or "Not determined.", source=source, inspected=inspected)
    return {"value": normalized, "evidence": text, "source": source, "reason": None, "inspected": inspected}


def unknown(reason: str, *, source: str = "code", inspected: str | None = None) -> dict[str, Any]:
    return {"value": "unknown", "evidence": None, "source": source, "reason": reason, "inspected": inspected}


def effective_value(row: dict[str, Any]) -> str:
    override = row.get("override")
    if isinstance(override, dict) and override.get("value") in CHECK_VALUES:
        return str(override["value"])
    value = row.get("value")
    return str(value) if value in CHECK_VALUES else "unknown"


def effective_evidence(row: dict[str, Any]) -> str | None:
    """A correction carries its own evidence; it never borrows the original finding's."""
    override = row.get("override")
    if isinstance(override, dict):
        return override.get("evidence") or None
    return row.get("evidence")


def build_scorecard(
    results: dict[str, dict[str, Any]],
    *,
    captured_at: str | None = None,
    page_urls: list[str] | None = None,
) -> dict[str, Any]:
    """Return the stored scorecard: one finding per rubric check plus the summary."""
    checks = []
    for check in CHECKS:
        row = dict(results.get(check.id) or unknown("Not checked."))
        checks.append({
            "id": check.id,
            "category": check.category,
            "label": check.label,
            "points": check.points,
            "rule": {"pass": check.pass_rule, "partial": check.partial_rule, "fail": check.fail_rule},
            "value": row.get("value", "unknown"),
            "evidence": row.get("evidence"),
            "source": row.get("source", "code"),
            "reason": row.get("reason"),
            "inspected": row.get("inspected"),
            **({"override": row["override"]} if isinstance(row.get("override"), dict) else {}),
        })
    scorecard = {
        "rubric_version": RUBRIC_VERSION,
        "captured_at": captured_at,
        "page_urls": list(page_urls or []),
        "checks": checks,
    }
    scorecard["summary"] = summarize(checks)
    return scorecard


def summarize(checks: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {row["id"]: row for row in checks}
    categories = []
    earned_total = known_total = 0.0
    known_points_all = 0
    for category in CATEGORIES:
        rows = [by_id[check.id] for check in CHECKS if check.category == category.key and check.id in by_id]
        known = [(row, effective_value(row)) for row in rows]
        known = [(row, value) for row, value in known if value != "unknown"]
        known_points = sum(CHECKS_BY_ID[row["id"]].points for row, _ in known)
        earned = sum(CHECKS_BY_ID[row["id"]].points * VALUE_FACTOR[value] for row, value in known)
        known_points_all += known_points
        enough = known_points * 2 >= category.weight
        percent = round(earned / known_points * 100) if enough and known_points else None
        categories.append({
            "key": category.key,
            "label": category.label,
            "weight": category.weight,
            "known_points": known_points,
            "earned_points": round(earned, 1),
            "score": round(earned / known_points * category.weight, 1) if percent is not None else None,
            "percent": percent,
            "enough_data": enough,
        })
        if enough:
            earned_total += earned
            known_total += known_points
    site_score = round(earned_total / known_total * 100) if known_total else None
    scored = [row["percent"] for row in categories if row["percent"] is not None]
    email_facts = []
    for row in checks:
        value = effective_value(row)
        evidence = effective_evidence(row)
        if value not in {"fail", "partial"} or not evidence:
            continue
        email_facts.append({
            "id": row["id"],
            "label": row["label"],
            "value": value,
            "points_lost": CHECKS_BY_ID[row["id"]].points * (1 - VALUE_FACTOR[value]),
            "evidence": evidence,
        })
    email_facts.sort(key=lambda fact: (-fact["points_lost"], fact["id"]))
    return {
        "site_score": site_score,
        "coverage": known_points_all,
        "average": round(sum(scored) / len(scored)) if scored else None,
        "opportunity": 100 - site_score if site_score is not None else None,
        "categories": categories,
        "email_facts": email_facts,
        "unknown_count": sum(1 for row in checks if effective_value(row) == "unknown"),
    }


def findings_for_judge(scorecard: dict[str, Any]) -> list[dict[str, Any]]:
    """The findings the verdict step reads: result, evidence and what was inspected.

    No scores or thresholds are included, so the verdict rests on the evidence.
    """
    findings = []
    for row in scorecard.get("checks") or []:
        value = effective_value(row)
        corrected = isinstance(row.get("override"), dict)
        item = {
            "id": row["id"],
            "check": row.get("label"),
            "category": row.get("category"),
            "result": value,
            "inspected": row.get("inspected") or ("Reviewer" if corrected else None),
            "source": "reviewer correction" if corrected else row.get("source"),
        }
        if value == "unknown":
            item["why_unknown"] = (row.get("override") or {}).get("evidence") or row.get("reason")
        else:
            item["evidence"] = effective_evidence(row)
        findings.append(item)
    return findings


def known_finding_ids(scorecard: dict[str, Any] | None) -> set[str]:
    if not isinstance(scorecard, dict):
        return set()
    return {row["id"] for row in scorecard.get("checks") or [] if effective_value(row) != "unknown"}


def apply_override(
    scorecard: dict[str, Any],
    check_id: str,
    *,
    value: str | None,
    evidence: str | None,
    actor: str | None,
    at: str,
) -> dict[str, Any]:
    """Set or clear a reviewer correction on one finding and recompute the summary.

    The original finding (value, evidence, source) is kept for reference.
    """
    if check_id not in CHECKS_BY_ID:
        raise KeyError(check_id)
    checks = []
    for row in scorecard.get("checks") or []:
        row = dict(row)
        if row.get("id") == check_id:
            if value is None:
                row.pop("override", None)
            else:
                row["override"] = {
                    "value": value,
                    "evidence": (evidence or "").strip()[:300] or None,
                    "by": actor,
                    "at": at,
                }
        checks.append(row)
    return {**scorecard, "checks": checks, "summary": summarize(checks)}
