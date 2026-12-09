"""Combine code and model check values.

* ``code`` checks: the code value always wins; the model is never asked.
* ``llm`` checks: the model value, which must include evidence.
* ``code_llm`` checks: the code value when known, otherwise the model value.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from website_scoring.rubric import CHECKS
from website_scoring.scorecard import check_result, unknown


class ModelCheck(BaseModel):
    id: str
    value: Literal["pass", "partial", "fail", "unknown"]
    observation: str = ""
    evidence: str = ""
    # What the model looked at: "desktop screenshot", "homepage text", "contact page text"...
    inspected: str = ""

    @field_validator("id", mode="before")
    @classmethod
    def _normalize_id(cls, value: Any) -> str:
        return str(value or "").strip().upper()[:4]

    @field_validator("observation", mode="before")
    @classmethod
    def _trim_observation(cls, value: Any) -> str:
        observation = " ".join(str(value or "").split())[:100]
        if observation.casefold() in {"pass", "partial", "fail", "unknown", "weak"}:
            return ""
        return observation

    @field_validator("evidence", mode="before")
    @classmethod
    def _trim_evidence(cls, value: Any) -> str:
        # Long evidence is trimmed rather than failing the whole evaluation.
        return str(value or "").strip()[:240]

    @field_validator("inspected", mode="before")
    @classmethod
    def _trim_inspected(cls, value: Any) -> str:
        return str(value or "").strip()[:120]


class WebsiteFindings(BaseModel):
    """Step 1 response: the judgment checks the code could not settle."""

    checks: list[ModelCheck] = Field(default_factory=list, max_length=40)


def checks_for_model(code_results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The checks the model must fill, with their exact rules."""
    specs = []
    for check in CHECKS:
        if check.owner == "code":
            continue
        if check.owner == "code_llm" and (code_results.get(check.id) or {}).get("value", "unknown") != "unknown":
            continue
        specs.append({
            "id": check.id,
            "check": check.label,
            "points": check.points,
            "pass": check.pass_rule,
            **({"partial": check.partial_rule} if check.partial_rule else {}),
            "fail": check.fail_rule,
        })
    return specs


def merge_results(
    code_results: dict[str, dict[str, Any]],
    model_checks: list[ModelCheck],
    *,
    requested_ids: set[str],
    model_available: bool,
) -> dict[str, dict[str, Any]]:
    by_id: dict[str, ModelCheck] = {}
    for item in model_checks:
        if item.id in requested_ids and item.id not in by_id:
            by_id[item.id] = item
    results: dict[str, dict[str, Any]] = {}
    for check in CHECKS:
        code = code_results.get(check.id)
        if check.owner == "code" or (code and code.get("value") != "unknown"):
            results[check.id] = code or unknown("Not checked.")
            continue
        answer = by_id.get(check.id)
        if answer is not None:
            results[check.id] = check_result(
                answer.value, answer.evidence, source="llm",
                observation=answer.observation,
                reason=answer.evidence or "The model could not tell from the screenshots and page text.",
                inspected=answer.inspected or "First-screen screenshots and page text",
            )
        elif code is not None:
            results[check.id] = code
        else:
            results[check.id] = unknown(
                "Not answered by the model." if model_available else "Website could not be captured.",
                source="llm",
                inspected=None,
            )
    return results
