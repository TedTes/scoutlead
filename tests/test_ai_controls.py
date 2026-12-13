import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from agents.llm import AnthropicStructuredLLMClient, OpenAIStructuredLLMClient
from ai_controls.service import AIBudgetError, AIControl, AISettingsUpdate, WorkspaceAIModelsUpdate, WorkspaceSpendingLimits
from app.config import Settings
from app.dependencies import get_ai_control, get_auth_context
from auth.context import AuthContext
from db.models import AISettingsModel, AIUsageModel, ProductModel, UserModel, WorkspaceModel
from shared.errors import NotFoundError, ValidationError
from workspaces.routes import router as workspace_router


class Result(BaseModel):
    value: str = Field(max_length=20)


@pytest.fixture
def control(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'ai.db'}")
    tables = [AISettingsModel, AIUsageModel, UserModel, WorkspaceModel, ProductModel]
    AISettingsModel.metadata.create_all(engine, tables=[model.__table__ for model in tables])
    yield AIControl(
        Settings(_env_file=None, anthropic_api_key="test", openai_api_key="test", llm_max_attempts=2),
        sessionmaker(engine),
        AnthropicStructuredLLMClient(api_key="test", model="claude-sonnet-4-6"),
    )
    engine.dispose()


def generate(client):
    return client.generate_object(task="test", system="Return data.", prompt="Test", response_model=Result)


def response(status=200, **payload):
    return httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"), json=payload)


def test_select_models_independently_and_keep_queued_model(control):
    assert control.client("outreach").model == "claude-sonnet-4-6"
    control.save(AISettingsUpdate(models={"vetting": "gpt-4.1-mini", "outreach": "claude-opus-5-5"}))
    assert isinstance(control.client("vetting"), OpenAIStructuredLLMClient)
    queued = control.selected("outreach")
    control.save(AISettingsUpdate(models={"outreach": "claude-sonnet-5-5"}))
    assert control.client("outreach", model=queued).model == "claude-opus-5-5"
    assert control.estimate("outreach")["model"] == "claude-sonnet-5-5"

    with pytest.raises(ValidationError):
        control.save(AISettingsUpdate(models={"outreach": "unknown-model"}))


def test_signed_in_workspace_can_change_its_models_only(control):
    with control.sessions.begin() as session:
        session.add_all([WorkspaceModel(id="first", name="First"), WorkspaceModel(id="second", name="Second")])
    control.save(AISettingsUpdate(models={"outreach": "claude-sonnet-5-5"}, monthly_limit_micros=1_000_000))
    app = FastAPI()
    app.include_router(workspace_router)
    app.dependency_overrides[get_ai_control] = lambda: control
    app.dependency_overrides[get_auth_context] = lambda: AuthContext(user_id="member", workspace_id="first")
    async def check_routes():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            result = await client.get("/workspace/ai-models")
            assert result.json()["models"] == {}
            assert result.json()["default_models"]["outreach"] == "claude-sonnet-5-5"
            result = await client.put("/workspace/ai-models", json={"models": {"outreach": "gpt-4.1-mini"}})
            assert result.status_code == 200
            assert result.json()["models"] == {"outreach": "gpt-4.1-mini"}
            result = await client.put("/workspace/ai-models", json={"models": {}, "monthly_limit_micros": None})
            assert result.status_code == 422
            result = await client.put("/workspace/ai-models", json={"models": {}, "workspace_id": "second"})
            assert result.status_code == 422

    asyncio.run(check_routes())

    assert control.client("outreach", workspace_id="first").model == "gpt-4.1-mini"
    assert control.estimate("outreach", workspace_id="first")["model"] == "gpt-4.1-mini"
    assert control.client("outreach", workspace_id="second").model == "claude-sonnet-5-5"
    assert control.read()["monthly_limit_micros"] == 1_000_000
    control.save(AISettingsUpdate(monthly_limit_micros=2_000_000))
    assert control.client("outreach", workspace_id="second").model == "claude-sonnet-5-5"
    control.save_workspace("first", WorkspaceAIModelsUpdate(models={"outreach": None}))
    assert control.client("outreach", workspace_id="first").model == "claude-sonnet-5-5"



def test_workspace_usage_records_product_and_enforces_owner_limit(control, monkeypatch):
    with control.sessions.begin() as session:
        session.add_all([
            UserModel(id="owner", clerk_user_id="owner"),
            UserModel(id="other", clerk_user_id="other"),
            WorkspaceModel(id="first", name="First", owner_user_id="owner"),
            WorkspaceModel(id="second", name="Second", owner_user_id="other"),
        ])
    monkeypatch.setattr("agents.llm.httpx.post", lambda *args, **kwargs: response(
        content=[{"type": "tool_use", "name": "return_structured_output", "input": {"value": "ok"}}],
        usage={"input_tokens": 10, "output_tokens": 2},
    ))
    client = control.client("outreach", workspace_id="first", product_id="product-1")
    assert generate(client).value == "ok"
    assert generate(control.client("vetting", workspace_id="second")).value == "ok"
    usage = control.workspace_usage("first", "owner")
    assert usage["daily_used_micros"] == usage["monthly_used_micros"] == 60
    assert usage["products"][0]["product_id"] == "product-1"
    assert usage["products"][0]["calls"] == 1
    with pytest.raises(NotFoundError):
        control.workspace_usage("first", "other")
    control.save_workspace_limits("first", "owner", WorkspaceSpendingLimits(daily_limit_micros=0))
    with pytest.raises(AIBudgetError, match="workspace's daily"):
        generate(client)
    assert generate(control.client("outreach", workspace_id="second")).value == "ok"



def test_anthropic_native_output_and_spend_settlement(control, monkeypatch):
    control.save(AISettingsUpdate(models={"outreach": "claude-sonnet-5-5"}, daily_limit_micros=500_000))

    def post(*args, **kwargs):
        body = kwargs["json"]
        assert "tool_choice" not in body
        schema = body["output_config"]["format"]["schema"]
        assert schema["additionalProperties"] is False
        assert "maxLength" not in schema["properties"]["value"]
        return response(
            content=[{"type": "text", "text": '{"value":"ok"}'}],
            usage={"input_tokens": 12, "output_tokens": 4},
        )

    monkeypatch.setattr("agents.llm.httpx.post", post)
    assert generate(control.client("outreach")).value == "ok"
    assert control.read()["daily_used_micros"] == 64
    assert control.read()["monthly_used_micros"] == 64


def test_openai_vetting_sends_images_and_meters_cached_usage(control, monkeypatch):
    control.save(AISettingsUpdate(models={"vetting": "gpt-4.1-mini"}, monthly_limit_micros=500_000))

    def post(*args, **kwargs):
        body = kwargs["json"]
        assert body["max_output_tokens"] == 3000
        assert body["input"][1]["content"][1]["image_url"].startswith("data:image/png;base64,")
        return response(
            output_text='{"value":"ok"}',
            usage={"input_tokens": 20, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 10}},
        )

    monkeypatch.setattr("agents.llm.httpx.post", post)
    result = control.client("vetting").generate_object(
        task="test", system="Return data.", prompt="Test", response_model=Result, images=(b"test screenshot",),
    )
    assert result.value == "ok"
    assert control.read()["monthly_used_micros"] == 13


def test_zero_monthly_limit_blocks_provider_call(control, monkeypatch):
    control.save(AISettingsUpdate(monthly_limit_micros=0))
    monkeypatch.setattr("agents.llm.httpx.post", lambda *_args, **_kwargs: pytest.fail("Unexpected provider call"))
    with pytest.raises(AIBudgetError, match="monthly"):
        generate(control.client("outreach"))
    assert control.read()["monthly_used_micros"] == 0


def test_provider_rejection_releases_reservation_and_retry_is_metered(control, monkeypatch):
    responses = iter([
        response(429),
        response(
            content=[{"type": "tool_use", "name": "return_structured_output", "input": {"value": "ok"}}],
            usage={"input_tokens": 10, "output_tokens": 2},
        ),
    ])
    monkeypatch.setattr("agents.llm.httpx.post", lambda *_args, **_kwargs: next(responses))
    monkeypatch.setattr("agents.llm.sleep", lambda _delay: None)
    assert generate(control.client("outreach")).value == "ok"
    with control.sessions() as session:
        calls = session.scalars(select(AIUsageModel).order_by(AIUsageModel.created_at)).all()
        assert [(call.status, call.cost_micros) for call in calls] == [("rejected", 0), ("settled", 60)]


def test_concurrent_reservation_and_unknown_cost_block_second_request(control, monkeypatch):
    with control.sessions.begin() as session:
        session.add_all([WorkspaceModel(id="first", name="First"), WorkspaceModel(id="second", name="Second")])
    control.save_workspace("second", WorkspaceAIModelsUpdate(models={"outreach": "claude-sonnet-5-5"}))
    control.save(AISettingsUpdate(daily_limit_micros=80_000))
    called = Event()
    release = Event()

    def post(*args, **kwargs):
        assert not called.is_set()
        called.set()
        assert release.wait(5)
        return response(500)

    monkeypatch.setattr("agents.llm.httpx.post", post)
    monkeypatch.setattr("agents.llm.sleep", lambda _delay: None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(generate, control.client("outreach", workspace_id="first"))
        try:
            assert called.wait(5)
            with pytest.raises(AIBudgetError, match="daily"):
                generate(control.client("outreach", workspace_id="second"))
        finally:
            release.set()
        with pytest.raises(AIBudgetError, match="daily"):
            first.result(timeout=5)

    with control.sessions() as session:
        call = session.scalars(select(AIUsageModel)).one()
        assert call.status == "unknown"
        assert call.cost_micros > 40_000
