from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from db.models import CampaignModel, ProductModel, QueueJobModel
from job_queue.schemas import JobStatus
from products.prepared_search import PreparedSearchRead, read_prepared_search
from products.search_planning import SearchScopeSelection, search_chat_jobs, search_plan_content
from shared.errors import NotFoundError, ValidationError
from source_providers.registry import SourceProviderRegistry
from tools.google_places_budget import GooglePlacesRequestBudget


class SearchChatMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    message: str | None = Field(default=None, min_length=1, max_length=1500)
    version_id: str | None = Field(default=None, min_length=1, max_length=64)
    scope: SearchScopeSelection | None = None
    geography: str | None = Field(default=None, min_length=1, max_length=120)
    confirm_scope: bool = False


class SearchChatPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    location: str | None = Field(default=None, min_length=1, max_length=120)
    version_id: str | None = Field(default=None, min_length=1, max_length=64)
    scope: SearchScopeSelection | None = None


class SearchChatSummary(BaseModel):
    id: str
    title: str
    updated_at: datetime


class SearchChatTurn(BaseModel):
    id: str
    message: str | None
    reply: str | None = None
    status: Literal["pending", "answered", "failed"]
    error: str | None = None


class SearchChatRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    status: str
    created_at: datetime


class SearchChatRead(BaseModel):
    id: str
    turns: list[SearchChatTurn]
    plan: PreparedSearchRead
    runs: list[SearchChatRun]
    default_location: str | None = None


def list_search_chats(session: Session, product: ProductModel) -> list[SearchChatSummary]:
    chat_id = QueueJobModel.payload["search_chat_id"].as_string()
    message = QueueJobModel.payload["search_prompt"].as_string()
    chat_title = QueueJobModel.payload["chat_title"].as_string()
    title = func.coalesce(func.max(case((message.is_not(None), chat_title))), func.max(chat_title))
    updated = func.max(QueueJobModel.created_at)
    run_chats = select(CampaignModel.source_inputs["search_chat_id"].as_string()).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["search_chat_id"].as_string().is_not(None),
    )
    rows = session.execute(search_chat_jobs(product.id).with_only_columns(chat_id, title, updated)
                           .group_by(chat_id).having((func.count(message) > 0) | chat_id.in_(run_chats))
                           .order_by(updated.desc(), chat_id)).all()
    return [SearchChatSummary(id=id, title=label, updated_at=at) for id, label, at in rows]


def read_search_chat(
    session: Session, product: ProductModel, chat_id: str, registry: SourceProviderRegistry,
    google_budget: GooglePlacesRequestBudget | None = None,
) -> SearchChatRead:
    jobs = list(session.scalars(search_chat_jobs(product.id, chat_id).order_by(
        QueueJobModel.created_at, QueueJobModel.id,
    )))
    if not jobs:
        raise NotFoundError("Search chat not found.")
    turns = []
    scope_job = None
    for job in jobs:
        content = search_plan_content(session, job)
        reply = content.payload.get("assistant_reply")
        pending = content.status in {JobStatus.RUNNING.value, JobStatus.QUEUED.value}
        if pending or not job.payload.get("status_only"):
            scope_job = job
        turns.append(SearchChatTurn(
            id=job.id, message=job.payload["search_prompt"], reply=reply,
            status="pending" if pending else "answered" if reply else "failed",
            error=content.payload.get("public_error") if not pending and not reply else None,
        ))
    plan = read_prepared_search(
        session, product, registry, version_id=(scope_job or jobs[-1]).id, chat_id=chat_id, google_budget=google_budget,
    )
    runs = session.scalars(select(CampaignModel).where(
        CampaignModel.product_id == product.id,
        CampaignModel.source_inputs["search_chat_id"].as_string() == chat_id,
    ).order_by(CampaignModel.created_at.desc(), CampaignModel.id.desc()))
    return SearchChatRead(
        id=chat_id, turns=turns, plan=plan,
        runs=[SearchChatRun.model_validate(run) for run in runs],
        default_location=(product.source_evidence or {}).get("search_chat_preferences", {}).get("location"),
    )


def save_search_chat_preferences(
    session: Session, product: ProductModel, preferences: SearchChatPreferences,
) -> SearchChatPreferences:
    session.refresh(product, with_for_update=True)
    if product.archived_at:
        raise ValidationError("Archived products cannot update chat preferences.")
    evidence = dict(product.source_evidence or {})
    saved = dict(evidence.get("search_chat_preferences") or {})
    if "location" in preferences.model_fields_set or "scope" not in preferences.model_fields_set:
        if preferences.location:
            saved["location"] = preferences.location
        else:
            saved.pop("location", None)
    if "scope" in preferences.model_fields_set:
        if preferences.scope is not None:
            saved["scope"] = preferences.scope.model_dump(mode="json")
        else:
            saved.pop("scope", None)
    if saved:
        evidence["search_chat_preferences"] = saved
    else:
        evidence.pop("search_chat_preferences", None)
    product.source_evidence = evidence
    session.commit()
    return preferences
