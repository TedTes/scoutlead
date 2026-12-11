"""Store website checks and extract their evidenced findings."""

from __future__ import annotations

from typing import Any

from website_scoring.rubric import (
    CHECK_VALUES,
    CHECKS,
    CHECKS_BY_ID,
    RUBRIC_VERSION,
)

def check_result(
    value: str,
    evidence: str | None,
    *,
    source: str,
    observation: str | None = None,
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
    return {
        "value": normalized, "evidence": text, "source": source, "reason": None,
        "inspected": inspected, "observation": (observation or "").strip()[:100] or None,
    }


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


def build_checks(
    results: dict[str, dict[str, Any]],
    *,
    captured_at: str | None = None,
    page_urls: list[str] | None = None,
) -> dict[str, Any]:
    """Store the evidence and outcome of each website check."""
    checks = []
    for check in CHECKS:
        row = dict(results.get(check.id) or unknown("Not checked."))
        checks.append({
            "id": check.id,
            "category": check.category,
            "label": check.label,
            "rule": {"pass": check.pass_rule, "partial": check.partial_rule, "fail": check.fail_rule},
            "value": row.get("value", "unknown"),
            "observation": row.get("observation"),
            "evidence": row.get("evidence"),
            "source": row.get("source", "code"),
            "reason": row.get("reason"),
            "inspected": row.get("inspected"),
            **({"override": row["override"]} if isinstance(row.get("override"), dict) else {}),
        })
    return {
        "rubric_version": RUBRIC_VERSION,
        "captured_at": captured_at,
        "page_urls": list(page_urls or []),
        "checks": checks,
    }


def apply_override(
    website_checks: dict[str, Any],
    check_id: str,
    *,
    value: str | None,
    evidence: str | None,
    actor: str | None,
    at: str,
) -> dict[str, Any]:
    """Set or clear a reviewer correction on one finding without changing the original evidence.

    The original finding (value, evidence, source) is kept for reference.
    """
    if check_id not in CHECKS_BY_ID:
        raise KeyError(check_id)
    checks = []
    for row in website_checks.get("checks") or []:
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
    return {**website_checks, "checks": checks}


def normalize_checks(checks: dict[str, Any] | None) -> dict[str, Any] | None:
    """Read older stored checks without their retired score fields."""
    if not isinstance(checks, dict):
        return None
    return {
        "rubric_version": checks.get("rubric_version"),
        "captured_at": checks.get("captured_at"),
        "page_urls": checks.get("page_urls") or [],
        "checks": [
            {key: value for key, value in row.items() if key != "points"}
            for row in checks.get("checks") or []
            if isinstance(row, dict) and row.get("id") in CHECKS_BY_ID
        ],
    }


def website_issues(checks: dict[str, Any] | None) -> list[dict[str, str]]:
    issues = []
    for row in (checks or {}).get("checks") or []:
        if effective_value(row) not in {"partial", "fail"}:
            continue
        evidence = (effective_evidence(row) or "").strip()
        if not evidence or evidence.casefold() in (*CHECK_VALUES, "weak"):
            continue
        observation = evidence if row.get("override") else (row.get("observation") or "").strip()
        if observation.casefold() in (*CHECK_VALUES, "weak"):
            observation = ""
        issues.append({
            "id": row["id"], "label": CHECKS_BY_ID[row["id"]].label, "observation": observation or evidence,
        })
    return issues
