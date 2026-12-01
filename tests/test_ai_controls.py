from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from agents.llm import AnthropicStructuredLLMClient, OpenAIStructuredLLMClient
from ai_controls.service import AIBudgetError, AIControl, AISettingsUpdate
from app.config import Settings
from db.models import AISettingsModel, AIUsageModel
from shared.errors import ValidationError


class Result(BaseModel):
    value: str = Field(max_length=20)


@pytest.fixture
def control(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'ai.db'}")
    AISettingsModel.metadata.create_all(engine, tables=[AISettingsModel.__table__, AIUsageModel.__table__])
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
    control.save(AISettingsUpdate(models={"vetting": "gpt-4.1-mini", "demo": "claude-opus-5-5"}))
    assert isinstance(control.client("vetting"), OpenAIStructuredLLMClient)
    assert control.client("outreach").model == "claude-sonnet-4-6"
    queued = control.selected("demo")
    control.save(AISettingsUpdate(models={"demo": "claude-sonnet-5-5"}))
    assert control.client("demo", model=queued).model == "claude-opus-5-5"
    assert control.estimate("demo")["model"] == "claude-sonnet-5-5"

    with pytest.raises(ValidationError):
        control.save(AISettingsUpdate(models={"demo": "unknown-model"}))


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
        assert body["max_output_tokens"] == 2000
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
        first = pool.submit(generate, control.client("outreach"))
        try:
            assert called.wait(5)
            with pytest.raises(AIBudgetError, match="daily"):
                generate(control.client("outreach"))
        finally:
            release.set()
        with pytest.raises(AIBudgetError, match="daily"):
            first.result(timeout=5)

    with control.sessions() as session:
        call = session.scalars(select(AIUsageModel)).one()
        assert call.status == "unknown"
        assert call.cost_micros > 40_000
