from __future__ import annotations

import json
from base64 import b64encode
from time import sleep
from typing import Any, Callable, Protocol, TypeVar

import httpx
from pydantic import BaseModel
from shared.utils import safe_json_loads

from shared.errors import ConfigurationError
from shared.logger import get_logger

RequestMeter = Callable[[str, dict[str, Any], int, Callable[[], httpx.Response]], httpx.Response]

TModel = TypeVar("TModel", bound=BaseModel)

logger = get_logger(__name__)

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF_SECONDS = 0.5


class ModelBillingError(ConfigurationError):
    pass


class LLMClient(Protocol):
    provider: str
    model: str | None
    last_usage: dict[str, Any]

    def generate_object(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        response_model: type[TModel],
        context: dict[str, Any] | None = None,
    ) -> TModel:
        raise NotImplementedError


class MissingLLMClient:
    provider = "missing"
    model = None
    last_usage: dict[str, Any] = {}

    def generate_object(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        response_model: type[TModel],
        context: dict[str, Any] | None = None,
    ) -> TModel:
        raise ConfigurationError(
            "real LLM provider is required for this environment",
            {"task": task},
        )


class RemoteJsonLLMClient:
    provider = "remote"

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 20.0,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    ) -> None:
        self.endpoint = endpoint
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, max_attempts)
        self.retry_backoff_seconds = max(0, retry_backoff_seconds)
        self.last_usage: dict[str, Any] = {}

    def generate_object(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        response_model: type[TModel],
        context: dict[str, Any] | None = None,
    ) -> TModel:
        try:
            headers = {"content-type": "application/json"}
            if self.api_key:
                headers["authorization"] = f"Bearer {self.api_key}"
            response = _post_with_retry(
                provider="remote",
                task=task,
                max_attempts=self.max_attempts,
                backoff_seconds=self.retry_backoff_seconds,
                request=lambda: httpx.post(
                    self.endpoint,
                    headers=headers,
                    timeout=self.timeout_seconds,
                    json={
                        "task": task,
                        "system": system,
                        "prompt": prompt,
                        "context": context or {},
                        "schema": response_model.model_json_schema(),
                        "model": self.model,
                    },
                ),
            )
            payload = response.json()
            self.last_usage = (
                payload.get("usage")
                if isinstance(payload, dict) and isinstance(payload.get("usage"), dict)
                else {}
            )
            output = payload.get("output", payload) if isinstance(payload, dict) else payload
            return response_model.model_validate(output)
        except Exception as exc:
            logger.warning("remote_llm_failed task=%s error=%s", task, exc)
            raise


class OpenAIStructuredLLMClient:
    provider = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
        meter: RequestMeter | None = None,
        token_limit: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.meter = meter
        self.token_limit = token_limit
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, max_attempts)
        self.retry_backoff_seconds = max(0, retry_backoff_seconds)
        self.last_usage: dict[str, Any] = {}

    def generate_object(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        response_model: type[TModel],
        context: dict[str, Any] | None = None,
        images: tuple[bytes, ...] = (),
    ) -> TModel:
        user_text = "\n\n".join([prompt, f"Task: {task}", f"Context JSON: {context or {}}"])
        content = user_text
        if images:
            content = [
                {"type": "input_text", "text": user_text},
                *[
                    {"type": "input_image", "image_url": f"data:image/png;base64,{b64encode(image).decode('ascii')}"}
                    for image in images
                ],
            ]
        body = {
            "model": self.model,
            "input": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "text": {"format": {
                "type": "json_schema", "name": response_model.__name__,
                "schema": response_model.model_json_schema(), "strict": False,
            }},
        }
        if self.token_limit is not None:
            body["max_output_tokens"] = self.token_limit
        self.last_usage = {}
        try:
            def request():
                return httpx.post(
                    "https://api.openai.com/v1/responses",
                    headers={"authorization": f"Bearer {self.api_key}", "content-type": "application/json"},
                    timeout=self.timeout_seconds,
                    json=body,
                )
            response = _post_with_retry(
                provider="openai",
                task=task,
                max_attempts=self.max_attempts,
                backoff_seconds=self.retry_backoff_seconds,
                request=(lambda: self.meter(task, body, len(images), request)) if self.meter else request,
            )
            payload = response.json()
            self.last_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            output_text = self._extract_output_text(payload)
            parsed = safe_json_loads(output_text)
            if parsed is None:
                raise ValueError("OpenAI response did not contain parseable JSON output")
            return response_model.model_validate(parsed)
        except httpx.HTTPStatusError as exc:
            details = _provider_error_details(exc)
            logger.warning(
                "openai_structured_llm_failed task=%s model=%s status_code=%s request_id=%s error=%s",
                task,
                self.model,
                details["status_code"],
                details.get("request_id"),
                details.get("provider_message"),
            )
            if _openai_billing_exhausted(exc):
                raise ModelBillingError(
                    "The OpenAI API account is out of credits or has reached its spending limit."
                ) from exc
            raise ConfigurationError(
                "OpenAI generation failed",
                {
                    **details,
                    "provider": "openai",
                    "model": self.model,
                    "user_message": "Generation is temporarily unavailable. Check the OpenAI model and billing configuration.",
                },
            ) from exc
        except httpx.RequestError as exc:
            logger.warning(
                "openai_structured_llm_failed task=%s model=%s error=%s",
                task,
                self.model,
                exc.__class__.__name__,
            )
            raise ConfigurationError(
                "OpenAI request failed",
                {
                    "provider": "openai",
                    "model": self.model,
                    "error": exc.__class__.__name__,
                    "user_message": "OpenAI could not be reached. Try generating again.",
                },
            ) from exc
        except Exception as exc:
            logger.warning("openai_structured_llm_failed task=%s error=%s", task, exc)
            raise

    @staticmethod
    def _extract_output_text(payload: dict[str, Any]) -> str:
        if isinstance(payload.get("output_text"), str):
            return payload["output_text"]
        for item in payload.get("output", []):
            for content in item.get("content", []):
                text = content.get("text")
                if isinstance(text, str):
                    return text
        raise ValueError("missing output text")


class AnthropicStructuredLLMClient:
    provider = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
        meter: RequestMeter | None = None,
        token_limit: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.meter = meter
        self.token_limit = token_limit
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, max_attempts)
        self.retry_backoff_seconds = max(0, retry_backoff_seconds)
        self.last_usage: dict[str, Any] = {}

    def generate_object(
        self,
        *,
        task: str,
        system: str,
        prompt: str,
        response_model: type[TModel],
        context: dict[str, Any] | None = None,
        images: tuple[bytes, ...] = (),
        max_tokens: int = 2400,
    ) -> TModel:
        prompt_text = "\n\n".join(
            [prompt, f"Task: {task}", f"Context JSON: {json.dumps(context or {}, default=str)}"]
        )
        content = prompt_text
        if images:
            content = [
                {"type": "text", "text": prompt_text},
                *[
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/png",
                        "data": b64encode(image).decode("ascii"),
                    }}
                    for image in images
                ],
            ]
        schema = response_model.model_json_schema()
        native_json = self.model.startswith(("claude-sonnet-5-5", "claude-opus-5-5"))
        body = {
            "model": self.model,
            "max_tokens": min(max_tokens, self.token_limit) if self.token_limit else max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        if native_json:
            body["output_config"] = {
                "effort": "low",
                "format": {"type": "json_schema", "schema": _anthropic_json_schema(schema)},
            }
        else:
            body["tools"] = [{
                "name": "return_structured_output",
                "description": "Return the requested validated structured result.",
                "input_schema": schema,
            }]
            body["tool_choice"] = {"type": "tool", "name": "return_structured_output"}
        self.last_usage = {}
        try:
            def request():
                return httpx.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    timeout=self.timeout_seconds,
                    json=body,
                )
            response = _post_with_retry(
                provider="anthropic",
                task=task,
                max_attempts=self.max_attempts,
                backoff_seconds=self.retry_backoff_seconds,
                request=(lambda: self.meter(task, body, len(images), request)) if self.meter else request,
            )
            payload = response.json()
            self.last_usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
            for block in payload.get("content", []):
                if native_json and block.get("type") == "text":
                    return response_model.model_validate_json(block.get("text", ""))
                if block.get("type") == "tool_use" and block.get("name") == "return_structured_output":
                    return response_model.model_validate(block.get("input"))
            raise ValueError("Anthropic response did not contain structured tool output")
        except httpx.HTTPStatusError as exc:
            details = _provider_error_details(exc)
            logger.warning(
                "anthropic_structured_llm_failed task=%s model=%s status_code=%s request_id=%s error=%s",
                task,
                self.model,
                details["status_code"],
                details.get("request_id"),
                details.get("provider_message"),
            )
            raise ConfigurationError(
                "Anthropic generation failed",
                {
                    **details,
                    "provider": "anthropic",
                    "model": self.model,
                    "user_message": "Generation is temporarily unavailable. Check the Anthropic model and billing configuration.",
                },
            ) from exc
        except httpx.RequestError as exc:
            raise ConfigurationError(
                "Anthropic request failed",
                {
                    "provider": "anthropic",
                    "model": self.model,
                    "error": exc.__class__.__name__,
                    "user_message": "Anthropic could not be reached. Try generating again.",
                },
            ) from exc


def _anthropic_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    result = dict(schema)
    constraints = []
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "maxItems", "minProperties", "maxProperties", "pattern"):
        if key in result:
            constraints.append(f"{key}: {result.pop(key)}.")
    if result.get("minItems", 0) > 1:
        constraints.append(f"minItems: {result.pop('minItems')}.")
    if constraints:
        result["description"] = " ".join([result.get("description", ""), *constraints]).strip()
    if result.get("type") == "object" or "properties" in result:
        result["additionalProperties"] = False
    for key in ("properties", "$defs", "definitions"):
        if key in result:
            result[key] = {name: _anthropic_json_schema(item) for name, item in result[key].items()}
    for key in ("anyOf", "allOf"):
        if key in result:
            result[key] = [_anthropic_json_schema(item) for item in result[key]]
    if isinstance(result.get("items"), dict):
        result["items"] = _anthropic_json_schema(result["items"])
    return result


def _post_with_retry(
    *,
    provider: str,
    task: str,
    max_attempts: int,
    backoff_seconds: float,
    request: Callable[[], httpx.Response],
) -> httpx.Response:
    for attempt in range(1, max_attempts + 1):
        try:
            response = request()
            response.raise_for_status()
            return response
        except Exception as exc:
            if attempt >= max_attempts or not _retryable_request_error(exc):
                raise
            delay = _retry_delay_seconds(
                exc,
                fallback=backoff_seconds * (2 ** (attempt - 1)),
                attempt=attempt,
            )
            logger.warning(
                "%s_llm_retry task=%s attempt=%s max_attempts=%s delay_seconds=%s error=%s",
                provider,
                task,
                attempt,
                max_attempts,
                delay,
                exc,
            )
            if delay:
                sleep(delay)
    raise RuntimeError("LLM retry loop exited unexpectedly")


def _retryable_request_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        if _openai_billing_exhausted(exc):
            return False
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


def _retry_delay_seconds(exc: Exception, *, fallback: float, attempt: int) -> float:
    if not isinstance(exc, httpx.HTTPStatusError):
        return fallback
    if exc.response.status_code == 429:
        fallback = max(fallback, 5.0 * attempt)
    value = exc.response.headers.get("retry-after")
    try:
        return max(fallback, float(value)) if value else fallback
    except ValueError:
        return fallback


def _openai_error_code(exc: httpx.HTTPStatusError) -> str:
    try:
        payload = exc.response.json()
    except ValueError:
        return ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return ""
    return str(error.get("code") or error.get("type") or "")


def _openai_billing_exhausted(exc: httpx.HTTPStatusError) -> bool:
    if _openai_error_code(exc) in {"insufficient_quota", "billing_hard_limit_reached"}:
        return True
    return exc.response.status_code == 429 and str(
        _provider_error_details(exc).get("provider_message", "")
    ).casefold().startswith("you have no credits remaining")


def _provider_error_details(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    response = exc.response
    details: dict[str, Any] = {"status_code": response.status_code}
    request_id = response.headers.get("request-id") or response.headers.get("x-request-id")
    if request_id:
        details["request_id"] = request_id
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        if error.get("type"):
            details["provider_error_type"] = str(error["type"])
        if error.get("message"):
            details["provider_message"] = str(error["message"])[:1000]
    elif response.text:
        details["provider_message"] = response.text[:1000]
    return details
