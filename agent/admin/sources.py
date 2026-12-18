"""Admin views of lead sources and searches: is each source working, and what did searches find.

Both read what runs already record, so they cost nothing to show:
  - run_pipeline_events: every source call a search made (provider, ok or failed, reason);
  - queue_jobs of type source.fetch: background fetches (the index refresh, now off by default);
  - google_places_monthly_usage: ScoutLead's own Google Places allowance.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import CampaignModel, ProductModel, QueueJobModel, RunPipelineEventModel, WorkspaceModel
from job_queue.schemas import JobStatus, JobType
from shared.utils import utcnow
from source_providers.registry import SourceProviderRegistry
from tools.google_places_budget import GooglePlacesRequestBudget

# Where to add credits or check keys, by source.
BILLING_LINKS = {
    "google_places": ("Google Cloud billing", "https://console.cloud.google.com/billing"),
    "tavily": ("Tavily dashboard", "https://app.tavily.com/"),
    "brave": ("Brave Search API dashboard", "https://api-dashboard.search.brave.com/"),
    "apify": ("Apify billing", "https://console.apify.com/billing"),
}

# (status, label, what to do), matched against a failure's error text in order.
PROBLEMS: tuple[tuple[re.Pattern[str], str, str, str], ...] = (
    (re.compile(r"request limit reached", re.I), "cap", "ScoutLead's cap reached",
     "ScoutLead's own allowance is used up. Raise GOOGLE_PLACES_MONTHLY_REQUEST_LIMIT or wait for the reset."),
    (re.compile(r"\b(401|403)\b|unauthori[sz]ed|forbidden|invalid api key|api key not valid", re.I), "bad_key",
     "Key rejected", "The provider rejected the API key. Check the key in Railway."),
    (re.compile(r"\b(402|432)\b|quota|credit|insufficient|payment required|plan limit|usage limit", re.I),
     "out_of_credits", "Out of credits", "The provider's plan or credits ran out. Add credits or upgrade the plan."),
    (re.compile(r"\b429\b|too many requests|rate limit", re.I), "rate_limited", "Rate-limited",
     "The provider is refusing requests for now because too many were sent. It usually clears on its own."),
    (re.compile(r"\b5\d\d\b|bad gateway|gateway timeout|service unavailable|timed out|timeout|"
                r"network is unreachable|connection (?:refused|reset)", re.I), "provider_down",
     "Provider unavailable", "The provider didn't answer. Usually temporary."),
    (re.compile(r"\bis required\b|not configured|missing", re.I), "not_configured", "Not set up",
     "The source needs a key or setting that isn't configured."),
)


def classify_failure(error: str | None) -> dict[str, str]:
    text = error or ""
    for pattern, status, label, advice in PROBLEMS:
        if pattern.search(text):
            return {"status": status, "status_label": label, "advice": advice}
    return {"status": "failing", "status_label": "Failing", "advice": "See the last error."}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _short_error(text: str | None) -> str | None:
    if not text:
        return None
    # Drop the "For more information check: https://developer.mozilla..." tail httpx adds.
    return " ".join(text.split("For more information")[0].split())[:300] or None


def _billing(provider_id: str, search_provider: str | None) -> dict[str, str] | None:
    key = provider_id
    if provider_id == "configured_search":
        key = search_provider or ""
    elif provider_id.startswith("apify"):
        key = "apify"
    link = BILLING_LINKS.get(key)
    return {"label": link[0], "url": link[1]} if link else None


def source_health(
    session: Session,
    registry: SourceProviderRegistry,
    *,
    google_budget: GooglePlacesRequestBudget | None,
    search_provider: str | None,
) -> dict[str, Any]:
    now = utcnow()
    week_ago = now - timedelta(days=7)
    day_ago = now - timedelta(days=1)

    # (provider, origin, ok, at, error) for the last 7 days.
    outcomes: list[tuple[str, str, bool, datetime, str | None]] = []
    for provider_id, status, reason, created_at in session.execute(
        select(RunPipelineEventModel.provider_id, RunPipelineEventModel.status, RunPipelineEventModel.reason,
               RunPipelineEventModel.created_at)
        .where(RunPipelineEventModel.stage == "source_fetch", RunPipelineEventModel.created_at >= week_ago)
    ):
        if provider_id:
            outcomes.append((provider_id, "search", status == "completed", _aware(created_at), reason))
    for payload, status, error, updated_at in session.execute(
        select(QueueJobModel.payload, QueueJobModel.status, QueueJobModel.last_error, QueueJobModel.updated_at)
        .where(
            QueueJobModel.type == JobType.SOURCE_FETCH.value,
            QueueJobModel.status.in_((JobStatus.COMPLETED.value, JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value)),
            QueueJobModel.updated_at >= week_ago,
        )
    ):
        provider_id = ((payload or {}).get("task") or {}).get("provider_id")
        if provider_id:
            outcomes.append((provider_id, "background", status == JobStatus.COMPLETED.value, _aware(updated_at), error))

    by_provider: dict[str, list] = defaultdict(list)
    for outcome in outcomes:
        by_provider[outcome[0]].append(outcome)

    known = {provider.id: provider for provider in registry.providers()}
    provider_ids = [provider.id for provider in registry.providers() if provider.id not in {"seed", "auto"}]
    provider_ids += sorted(provider_id for provider_id in by_provider if provider_id not in known)

    rows = []
    for provider_id in provider_ids:
        provider = known.get(provider_id)
        events = sorted(by_provider.get(provider_id, []), key=lambda item: item[3])
        successes = [event for event in events if event[2]]
        failures = [event for event in events if not event[2]]
        latest = events[-1] if events else None
        enabled = bool(provider and provider.enabled)
        if not enabled:
            health = {"status": "not_set_up", "status_label": "Not set up",
                      "advice": "This source isn't connected, so searches don't use it."}
        elif latest is None:
            health = {"status": "idle", "status_label": "No recent use", "advice": "No searches used it in the last 7 days."}
        elif latest[2]:
            health = {"status": "working", "status_label": "Working", "advice": ""}
        else:
            health = classify_failure(latest[4])

        def counts(since: datetime, origin: str | None = None) -> dict[str, int]:
            chosen = [event for event in events if event[3] >= since and (origin is None or event[1] == origin)]
            return {"ok": sum(1 for event in chosen if event[2]), "failed": sum(1 for event in chosen if not event[2])}

        row: dict[str, Any] = {
            "id": provider_id,
            "label": provider.label if provider else provider_id.replace("_", " ").capitalize(),
            "detail": provider.detail if provider else "",
            "enabled": enabled,
            **health,
            "last_success_at": successes[-1][3] if successes else None,
            "last_failure_at": failures[-1][3] if failures else None,
            "last_error": _short_error(failures[-1][4]) if failures else None,
            "last_day": counts(day_ago),
            "last_week": {"searches": counts(week_ago, "search"), "background": counts(week_ago, "background")},
            "billing": _billing(provider_id, search_provider),
            "usage": None,
        }
        if provider_id == "google_places" and google_budget is not None:
            row["usage"] = google_budget.usage()
        rows.append(row)
    return {"sources": rows, "checked_at": now}


def _run_status(run: CampaignModel) -> str:
    progress = (run.source_inputs or {}).get("buyer_progress") or {}
    if run.status == "completed":
        return "completed" if progress.get("matched") else "no_matches"
    if run.status == "failed":
        return "failed"
    if run.status == "paused":
        return "stopped"
    return "running"


def list_searches(session: Session, *, limit: int = 50) -> list[dict[str, Any]]:
    """Recent lead searches across every workspace, newest first, with each source's outcome."""
    rows = session.execute(
        select(CampaignModel, ProductModel.product_name, WorkspaceModel.name)
        .join(ProductModel, ProductModel.id == CampaignModel.product_id)
        .outerjoin(WorkspaceModel, WorkspaceModel.id == ProductModel.workspace_id)
        .where(CampaignModel.source_inputs["buyer_plan_version"].as_string().is_not(None))
        .order_by(CampaignModel.created_at.desc(), CampaignModel.id.desc())
        .limit(limit)
    ).all()
    run_ids = [run.id for run, _, _ in rows]
    fetches: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    if run_ids:
        for campaign_id, provider_id, status, reason in session.execute(
            select(RunPipelineEventModel.campaign_id, RunPipelineEventModel.provider_id,
                   RunPipelineEventModel.status, RunPipelineEventModel.reason)
            .where(RunPipelineEventModel.campaign_id.in_(run_ids), RunPipelineEventModel.stage == "source_fetch")
            .order_by(RunPipelineEventModel.created_at)
        ):
            entry = fetches[campaign_id].setdefault(provider_id or "unknown", {"ok": 0, "failed": 0, "problem": None})
            if status == "completed":
                entry["ok"] += 1
            else:
                entry["failed"] += 1
                entry["problem"] = classify_failure(reason)["status_label"]
    searches = []
    for run, product_name, workspace_name in rows:
        inputs = run.source_inputs or {}
        progress = inputs.get("buyer_progress") or {}
        sources = [{"id": provider_id, **outcome} for provider_id, outcome in fetches.get(run.id, {}).items()]
        status = _run_status(run)
        problem = None
        if sources and not any(source["ok"] for source in sources):
            problem = "Every source failed: " + "; ".join(
                f"{source['id'].replace('_', ' ')}: {source['problem'] or 'failed'}" for source in sources)
        elif status == "failed":
            problem = "The search stopped with an error."
        searches.append({
            "id": run.id,
            "name": run.name,
            "product": product_name,
            "workspace": workspace_name,
            "status": status,
            "created_at": run.created_at,
            "completed_at": run.completed_at,
            "places": inputs.get("search_places") or [],
            "found": int(progress.get("found") or 0),
            "reused": int(progress.get("reused") or 0),
            "checked": int(progress.get("checked") or 0),
            "matched": int(progress.get("matched") or 0),
            "already_seen": int(progress.get("already_seen") or 0),
            "limit": run.max_leads,
            "sources": sources,
            "problem": problem,
        })
    return searches
