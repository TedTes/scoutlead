"""Shared model configuration and spending controls for the three AI workflows."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from agents.llm import AnthropicStructuredLLMClient, LLMClient, OpenAIStructuredLLMClient
from app.config import Settings
from db.models import AISettingsModel, AIUsageModel, WorkspaceModel
from shared.errors import ConfigurationError, DemoBuildsPaused, NotFoundError, SoutleadError, ValidationError
from shared.utils import new_id, utcnow

Workflow = Literal["vetting", "demo", "outreach"]
# Vetting includes up to ~17 website rubric checks with evidence.
OUTPUT_LIMITS: dict[Workflow, int] = {"vetting": 3000, "demo": 7000, "outreach": 2400}
BUDGET_ZONE = ZoneInfo("America/Toronto")
SETTINGS_ID = "generation"


@dataclass(frozen=True)
class ModelRate:
    provider: str
    label: str
    input_rate: str
    output_rate: str
    cached_input_rate: str


# USD per million tokens, standard synchronous requests.
# https://platform.claude.com/docs/en/about-claude/pricing
# https://developers.openai.com/api/docs/models/gpt-4.1-mini
MODELS = {
    "claude-haiku-4-5-20251001": ModelRate("anthropic", "Claude Haiku 4.5", "1", "5", ".1"),
    "claude-sonnet-4-6": ModelRate("anthropic", "Claude Sonnet 4.6", "3", "15", ".3"),
    "claude-sonnet-5-5": ModelRate("anthropic", "Claude Sonnet 5.5", "2", "10", ".1"),
    "claude-opus-5-5": ModelRate("anthropic", "Claude Opus 5.5", "4", "20", ".2"),
    "gpt-4.1-mini": ModelRate("openai", "GPT-4.1 mini", ".4", "1.6", ".1"),
}


class AISettingsUpdate(BaseModel):
    models: dict[Workflow, str | None] | None = None
    daily_limit_micros: int | None = Field(default=None, ge=0, le=100_000_000_000)
    monthly_limit_micros: int | None = Field(default=None, ge=0, le=100_000_000_000)


class WorkspaceAIModelsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: dict[Workflow, str | None]


class AIBudgetError(SoutleadError):
    status_code = 429
    code = "ai_budget_exhausted"


class AIControl:
    def __init__(self, settings: Settings, sessions: sessionmaker[Session], default: LLMClient):
        self.settings = settings
        self.sessions = sessions
        self.default = default

    def available(self, rate: ModelRate) -> bool:
        return bool(self.settings.anthropic_api_key if rate.provider == "anthropic" else self.settings.openai_api_key)

    def selected(self, workflow: Workflow, *, workspace_id: str | None = None) -> str | None:
        with self.sessions() as session:
            workspace = session.get(WorkspaceModel, workspace_id) if workspace_id else None
            if workspace and (model := (workspace.ai_models or {}).get(workflow)):
                return model
            policy = session.get(AISettingsModel, SETTINGS_ID)
            model = policy.models.get(workflow) if policy else None
        return model or getattr(self.default, "model", None)

    def client(
        self, workflow: Workflow, *, model: str | None = None, workspace_id: str | None = None,
        max_attempts: int | None = None,
    ) -> LLMClient:
        model = model or self.selected(workflow, workspace_id=workspace_id)
        rate = MODELS.get(model or "")
        if rate is None:
            with self.sessions() as session:
                policy = session.get(AISettingsModel, SETTINGS_ID)
                if policy and _limited(policy):
                    raise ConfigurationError("Choose a model with listed pricing in Settings to run within the AI spending limits.")
            if model != getattr(self.default, "model", None):
                raise ConfigurationError("The queued AI model is no longer available.")
            return self.default
        if not self.available(rate):
            raise ConfigurationError(f"{rate.label} is missing its provider key on this service.")

        def meter(task, body, image_count, request):
            return self._meter(workflow, model, rate, task, body, image_count, request, workspace_id=workspace_id)

        options = dict(model=model, timeout_seconds=self.settings.llm_timeout_seconds,
                       max_attempts=max_attempts if max_attempts is not None else self.settings.llm_max_attempts,
                       token_limit=OUTPUT_LIMITS[workflow], meter=meter)
        if rate.provider == "anthropic":
            return AnthropicStructuredLLMClient(api_key=self.settings.anthropic_api_key, **options)
        return OpenAIStructuredLLMClient(api_key=self.settings.openai_api_key, **options)

    def estimate(
        self, workflow: Workflow, *, workspace_id: str | None = None, image_count: int | None = None,
    ) -> dict:
        model = self.selected(workflow, workspace_id=workspace_id)
        rate = MODELS.get(model or "")
        screenshot_tokens = (
            image_count * 4000 if image_count is not None else
            8000 if workflow == "vetting" and self.settings.demo_vetting_capture_enabled else 0
        )
        return {
            "model": model,
            "label": rate.label if rate else model,
            "estimated_micros": _price(rate, 6000 + screenshot_tokens, OUTPUT_LIMITS[workflow]) if rate else None,
        }

    def read(self) -> dict:
        with self.sessions() as session:
            row = session.get(AISettingsModel, SETTINGS_ID)
            daily, monthly = _spend(session, utcnow())
            return {
                "models": row.models if row else {},
                "default_model": getattr(self.default, "model", None),
                "daily_limit_micros": row.daily_limit_micros if row else None,
                "monthly_limit_micros": row.monthly_limit_micros if row else None,
                "daily_used_micros": daily,
                "monthly_used_micros": monthly,
                "options": self._options(),
            }

    def save(self, data: AISettingsUpdate) -> dict:
        if data.models is not None:
            self._validate_models(data.models)
        with self.sessions.begin() as session:
            row = _lock_policy(session)
            if data.models is not None:
                row.models = {key: value for key, value in data.models.items() if value is not None}
            row.daily_limit_micros = data.daily_limit_micros
            row.monthly_limit_micros = data.monthly_limit_micros
        return self.read()

    def read_workspace(self, workspace_id: str) -> dict:
        with self.sessions() as session:
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise NotFoundError("Workspace not found.")
            policy = session.get(AISettingsModel, SETTINGS_ID)
            default = getattr(self.default, "model", None)
            defaults = policy.models if policy else {}
            return {
                "models": workspace.ai_models or {},
                "default_models": {workflow: defaults.get(workflow) or default for workflow in OUTPUT_LIMITS},
                "options": self._options(),
            }

    def save_workspace(self, workspace_id: str, data: WorkspaceAIModelsUpdate) -> dict:
        self._validate_models(data.models)
        with self.sessions.begin() as session:
            workspace = session.get(WorkspaceModel, workspace_id)
            if workspace is None:
                raise NotFoundError("Workspace not found.")
            workspace.ai_models = {key: value for key, value in data.models.items() if value is not None}
        return self.read_workspace(workspace_id)

    def _validate_models(self, models: dict[Workflow, str | None]) -> None:
        for model in models.values():
            if model is not None and (model not in MODELS or not self.available(MODELS[model])):
                raise ValidationError("Choose an available AI model.")

    def _options(self) -> list[dict]:
        return [
            {"id": model, "provider": rate.provider, "label": rate.label,
             "input_usd_per_million": float(rate.input_rate),
             "output_usd_per_million": float(rate.output_rate),
             "available": self.available(rate)}
            for model, rate in MODELS.items()
        ]

    def _meter(self, workflow, model, rate, task, body, image_count, request, *, workspace_id):
        max_output = body.get("max_tokens") or body.get("max_output_tokens")
        held = _price(rate, _input_bound(body, image_count), max_output)
        with self.sessions.begin() as session:
            if workflow == "demo" and workspace_id and not session.scalar(
                select(WorkspaceModel.demo_builds_enabled)
                .where(WorkspaceModel.id == workspace_id)
                .with_for_update()
            ):
                raise DemoBuildsPaused()
            policy = _lock_policy(session)
            now = utcnow()
            if _limited(policy):
                daily, monthly = _spend(session, now)
                for limit, used, label in ((policy.daily_limit_micros, daily, "daily"),
                                           (policy.monthly_limit_micros, monthly, "monthly")):
                    if limit is not None and used + held > limit:
                        raise AIBudgetError(f"The {label} AI budget cannot cover this request.")
            call_id = new_id("ai_call")
            session.add(AIUsageModel(
                id=call_id, created_at=now, workflow=workflow, task=task, provider=rate.provider,
                model=model, status="reserved", cost_micros=held, usage={},
            ))

        try:
            response = request()
        except Exception:
            # A timeout can happen after the provider has processed the request.
            self._settle(call_id, "unknown", held, {})
            raise
        try:
            data = response.json()
            usage = data.get("usage", {}) if isinstance(data, dict) else {}
        except ValueError:
            usage = {}
        cost = _reported_price(rate, usage)
        if cost is not None:
            self._settle(call_id, "settled", cost, usage)
        elif response.status_code in {400, 401, 403, 404, 413, 422, 429}:
            self._settle(call_id, "rejected", 0, {})
        else:
            self._settle(call_id, "unknown", held, {})
        return response

    def _settle(self, call_id: str, status: str, cost: int, usage: dict) -> None:
        with self.sessions.begin() as session:
            _lock_policy(session)
            row = session.get(AIUsageModel, call_id)
            row.status, row.cost_micros, row.usage = status, cost, usage


def _lock_policy(session: Session) -> AISettingsModel:
    if session.get(AISettingsModel, SETTINGS_ID) is None:
        try:
            with session.begin_nested():
                session.add(AISettingsModel(id=SETTINGS_ID, models={}))
                session.flush()
        except IntegrityError:
            pass
    # The shared row serializes reservations across API requests and workers.
    session.execute(update(AISettingsModel).where(AISettingsModel.id == SETTINGS_ID)
                    .values(models=AISettingsModel.models, updated_at=AISettingsModel.updated_at))
    return session.get(AISettingsModel, SETTINGS_ID, populate_existing=True)


def _limited(policy: AISettingsModel) -> bool:
    return policy.daily_limit_micros is not None or policy.monthly_limit_micros is not None


def _spend(session: Session, now: datetime) -> tuple[int, int]:
    local = now.astimezone(BUDGET_ZONE)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    daily, monthly = session.execute(select(
        func.sum(case((AIUsageModel.created_at >= day.astimezone(timezone.utc), AIUsageModel.cost_micros), else_=0)),
        func.sum(AIUsageModel.cost_micros),
    ).where(AIUsageModel.created_at >= month.astimezone(timezone.utc))).one()
    return int(daily or 0), int(monthly or 0)


def _input_bound(body: dict, image_count: int) -> int:
    # Reserve for schema and framing overhead as well as the submitted text.
    text_only = dict(body)
    for key in ("messages", "input"):
        if key in body:
            text_only[key] = [
                {**message, "content": [
                    block for block in message["content"] if block["type"] not in {"image", "input_image"}
                ]} if isinstance(message.get("content"), list) else message
                for message in body[key]
            ]
    return len(json.dumps(text_only, ensure_ascii=False).encode()) * 2 + 4096 + image_count * 16000


def _price(rate: ModelRate, inputs: int, outputs: int) -> int:
    return int((Decimal(rate.input_rate) * inputs + Decimal(rate.output_rate) * outputs).to_integral_value(rounding=ROUND_CEILING))


def _reported_price(rate: ModelRate, usage: dict) -> int | None:
    if not isinstance(usage, dict):
        return None
    def tokens(value):
        return value if type(value) is int and value >= 0 else 0
    raw_input, raw_output = usage.get("input_tokens"), usage.get("output_tokens")
    if type(raw_input) is not int or type(raw_output) is not int or min(raw_input, raw_output) < 0:
        return None
    if rate.provider == "openai":
        details = usage.get("input_tokens_details")
        cached = min(raw_input, tokens(details.get("cached_tokens"))) if isinstance(details, dict) else 0
        cost = Decimal(rate.input_rate) * (raw_input - cached)
    else:
        cached = tokens(usage.get("cache_read_input_tokens"))
        created = tokens(usage.get("cache_creation_input_tokens"))
        # The app does not request cache writes. Account conservatively if reported.
        cost = Decimal(rate.input_rate) * (raw_input + 2 * created)
    cost += Decimal(rate.cached_input_rate) * cached + Decimal(rate.output_rate) * raw_output
    return int(cost.to_integral_value(rounding=ROUND_CEILING))
