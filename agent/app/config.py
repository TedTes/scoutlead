from functools import lru_cache
import json
import os
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class ApifySourceSettings(BaseModel):
    id: str = Field(min_length=1)
    label: str | None = None
    enabled: bool = True
    actor_id: str | None = None
    api_token: str | None = None
    api_base_url: str | None = None
    input_kind: str | None = None
    search_url_template: str | None = None
    category_slug: str | None = None
    location_code: str | None = None
    input_template: str | dict[str, Any] | None = None
    result_mapping: str | dict[str, Any] | None = None
    capabilities: list[str] = Field(default_factory=list)
    country_codes: list[Literal["CA", "US"]] = Field(default_factory=list)
    max_charge_usd: float | None = Field(default=None, ge=0)
    detail: str | None = None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "ScoutLead"
    environment: Literal["local", "dev", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    database_url: str = ""
    port: int = 8000
    auto_create_tables: bool = True
    api_auth_token: str | None = None
    cors_origins: str | list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    require_user_auth: bool = False
    clerk_secret_key: str | None = None
    clerk_jwt_issuer: str | None = None
    clerk_jwks_url: str | None = None
    admin_emails: str | list[str] = []
    stripe_secret_key: str | None = None
    stripe_price_id: str | None = None
    billing_app_origin: str | None = None

    @property
    def admin_email_set(self) -> set[str]:
        values = self.admin_emails
        if isinstance(values, str):
            values = [value.strip() for value in values.split(",")]
        return {value.lower() for value in values if value}

    search_api_endpoint: str | None = None
    search_api_key: str | None = None
    # "generic" (a custom endpoint) or a provider registered in tools/web_search.py.
    search_provider: str = "generic"
    discovery_source_recipes: str | None = None
    structured_sources: str | None = None
    google_places_api_key: str | None = None
    google_places_api_endpoint: str | None = None
    google_places_monthly_request_limit: int = Field(default=1000, ge=0, le=1_000_000)
    google_places_budget_database_url: str | None = None
    pagespeed_api_key: str | None = None
    pagespeed_api_endpoint: str = (
        "https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed"
    )
    openstreetmap_enabled: bool = True
    apify_api_token: str | None = None
    apify_api_base_url: str = "https://api.apify.com/v2"
    apify_sources: str | None = None
    apify_source_provider_id: str = "apify_actor"
    apify_source_label: str = "Configured source"
    apify_actor_id: str | None = None
    apify_actor_input_template: str | None = None
    apify_actor_result_mapping: str | None = None
    apify_actor_max_charge_usd: float | None = Field(default=None, ge=0)

    allow_mock_providers: bool = False
    require_real_search: bool = False
    require_real_email: bool = False
    require_real_llm: bool = False

    llm_json_endpoint: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_provider: Literal["auto", "anthropic", "openai", "remote"] = "auto"
    anthropic_api_key: str | None = None
    anthropic_key_encryption_key: str | None = None
    anthropic_model: str | None = None
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    embedding_dimension: int = Field(default=1536, gt=0, le=4096)
    semantic_cache_min_score: float = Field(default=0.78, ge=0, le=1)
    semantic_cache_min_results: int = Field(default=5, ge=0, le=100)
    territories_enabled: bool = False
    territory_scheduler_enabled: bool = False
    # Provider collection is admin-triggered by default. Scheduled collection
    # must be an explicit deployment choice rather than a side effect of search.
    business_index_scheduler_enabled: bool = False
    signal_collection_scheduler_enabled: bool = False
    lead_evaluation_daily_limit: int = Field(default=10, ge=0, le=100)
    unsubscribe_signing_secret: str | None = None
    public_api_base: str | None = None
    daily_send_cap_per_connection: int = Field(default=50, ge=1, le=1000)
    no_response_days: int = Field(default=14, ge=1, le=90)

    email_provider: Literal["console", "http", "resend", "gmail"] = "console"
    email_provider_endpoint: str | None = None
    email_api_key: str | None = None
    resend_api_key: str | None = None
    email_from_address: str | None = None
    email_from_name: str = "ScoutLead"
    email_reply_to: str | None = None
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    google_oauth_redirect_uri: str | None = None
    google_gmail_drafts_client_id: str | None = None
    google_gmail_drafts_client_secret: str | None = None
    google_gmail_drafts_redirect_uri: str | None = None
    google_oauth_state_secret: str | None = None
    google_oauth_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_oauth_token_url: str = "https://oauth2.googleapis.com/token"
    google_userinfo_url: str = "https://openidconnect.googleapis.com/v1/userinfo"
    google_token_encryption_key: str | None = None
    gmail_api_base_url: str = "https://gmail.googleapis.com/gmail/v1"

    contact_verification_provider: Literal["syntax", "http", "bouncer", "zerobounce"] = "syntax"
    email_verification_endpoint: str | None = None
    email_verification_api_key: str | None = None
    bouncer_api_key: str | None = None
    bouncer_api_endpoint: str | None = None
    zerobounce_api_key: str | None = None
    zerobounce_api_endpoint: str | None = None

    request_timeout_seconds: float = Field(default=20.0, gt=0)
    browser_render_endpoint: str | None = None
    browser_render_api_key: str | None = None
    website_capture_storage_backend: Literal["local", "s3"] = "local"
    website_capture_artifact_root: str = "artifacts/website-captures"
    website_capture_s3_bucket: str | None = None
    website_capture_s3_prefix: str = "website-captures"
    website_capture_s3_endpoint_url: str | None = None
    website_capture_s3_region: str | None = None
    website_capture_s3_access_key_id: str | None = None
    website_capture_s3_secret_access_key: str | None = None
    website_capture_timeout_seconds: float = Field(default=25.0, gt=0, le=120)
    website_capture_max_height: int = Field(default=8000, ge=844, le=30000)
    website_capture_freshness_days: int = Field(default=7, ge=0, le=90)
    demo_preview_origin: str = "https://preview.tedtes.com"
    demo_workspace_id: str | None = None
    demo_cloudflare_account_id: str | None = None
    demo_cloudflare_d1_id: str | None = None
    demo_cloudflare_d1_read_token: str | None = None
    demo_vetting_audience_id: str | None = None
    demo_vetting_daily_limit: int = Field(default=5, ge=1, le=20)
    demo_vetting_capture_enabled: bool = False
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_max_attempts: int = Field(default=3, ge=1, le=6)

    @model_validator(mode="after")
    def validate_website_capture_storage(self) -> "Settings":
        if (
            self.website_capture_storage_backend == "s3"
            and not str(self.website_capture_s3_bucket or "").strip()
        ):
            raise ValueError(
                "WEBSITE_CAPTURE_S3_BUCKET is required when "
                "WEBSITE_CAPTURE_STORAGE_BACKEND=s3"
            )
        return self

    @property
    def strict_external_providers(self) -> bool:
        return self.environment in {"staging", "production"} and not self.allow_mock_providers

    @property
    def apify_source_configs(self) -> list[dict[str, Any]]:
        parsed_sources = self._parse_apify_source_envs() or self._parse_apify_sources()
        if parsed_sources:
            return [
                source
                for source in (self._normalize_apify_source(source) for source in parsed_sources)
                if source["enabled"]
            ]

        if not self.apify_source_provider_id:
            return []

        source = self._normalize_apify_source(
            {
                "id": self.apify_source_provider_id,
                "label": self.apify_source_label,
                "actor_id": self.apify_actor_id,
                "api_token": self.apify_api_token,
                "api_base_url": self.apify_api_base_url,
                "input_template": self.apify_actor_input_template,
                "result_mapping": self.apify_actor_result_mapping,
                "max_charge_usd": self.apify_actor_max_charge_usd,
                "detail": f"{self.apify_source_label} listings",
            }
        )
        return [source]

    @property
    def source_template_configs(self) -> list[dict[str, Any]]:
        if not self.discovery_source_recipes:
            return []
        parsed = json.loads(self.discovery_source_recipes)
        if not isinstance(parsed, list):
            raise ValueError("DISCOVERY_SOURCE_RECIPES must be a JSON array")
        recipes: list[dict[str, Any]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            recipe_id = str(item.get("id") or "").strip()
            query_template = str(item.get("query_template") or "").strip()
            if recipe_id and query_template:
                recipes.append({**item, "id": recipe_id, "query_template": query_template})
        return recipes

    @property
    def discovery_source_recipe_configs(self) -> list[dict[str, Any]]:
        """Backward-compatible alias for the centralized source-template config."""
        return self.source_template_configs

    def _parse_apify_sources(self) -> list[dict[str, Any]]:
        if not self.apify_sources:
            return []
        parsed = json.loads(self.apify_sources)
        if not isinstance(parsed, list):
            raise ValueError("APIFY_SOURCES must be a JSON array")
        return [dict(item) for item in parsed if isinstance(item, dict)]

    def _normalize_apify_source(self, source: dict[str, Any]) -> dict[str, Any]:
        data = dict(source)
        if "id" not in data:
            data["id"] = data.get("provider_id") or data.get("source_provider_id")
        parsed = ApifySourceSettings.model_validate(data)
        label = parsed.label or parsed.id
        return {
            "id": parsed.id,
            "label": label,
            "enabled": parsed.enabled,
            "actor_id": parsed.actor_id,
            "api_token": parsed.api_token or self.apify_api_token,
            "api_base_url": parsed.api_base_url or self.apify_api_base_url,
            "input_kind": parsed.input_kind,
            "search_url_template": parsed.search_url_template,
            "category_slug": parsed.category_slug,
            "location_code": parsed.location_code,
            "input_template": parsed.input_template,
            "result_mapping": parsed.result_mapping,
            "capabilities": parsed.capabilities,
            "country_codes": parsed.country_codes,
            "max_charge_usd": parsed.max_charge_usd,
            "detail": parsed.detail or f"{label} listings",
        }

    def _parse_apify_source_envs(self) -> list[dict[str, Any]]:
        sources: list[dict[str, Any]] = []
        for env_name, raw_value in sorted(_merged_env_values().items()):
            if not _is_apify_source_env(env_name):
                continue
            source_id = _source_id_from_env_name(env_name)
            parsed = _json_object_env(raw_value, env_name)
            configured_id = str(
                parsed.get("id")
                or parsed.get("provider_id")
                or parsed.get("source_provider_id")
                or source_id
            ).strip()
            if not _same_source_id(configured_id, source_id):
                raise ValueError(
                    f"{env_name} config id '{configured_id}' does not match source '{source_id}'"
                )
            parsed["id"] = configured_id or source_id
            sources.append(parsed)
        return sources

    @field_validator("search_provider", mode="after")
    @classmethod
    def _known_search_provider(cls, value: str) -> str:
        from tools.web_search import WEB_SEARCH_PROVIDERS

        value = value.strip().lower()
        if value != "generic" and value not in WEB_SEARCH_PROVIDERS:
            raise ValueError(f"search_provider must be generic or one of: {', '.join(sorted(WEB_SEARCH_PROVIDERS))}")
        return value

    @field_validator("cors_origins", mode="after")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            raw_value = value.strip()
            if raw_value.startswith("["):
                parsed = json.loads(raw_value)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list")
                return [str(origin).strip() for origin in parsed if str(origin).strip()]
            return [origin.strip() for origin in raw_value.split(",") if origin.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


_APIFY_SOURCE_ENV_PREFIX = "APIFY_SOURCE_"
_RESERVED_APIFY_SOURCE_ENV_NAMES = {
    "APIFY_SOURCE_PROVIDER_ID",
    "APIFY_SOURCE_LABEL",
}


def _is_apify_source_env(env_name: str) -> bool:
    return (
        env_name.startswith(_APIFY_SOURCE_ENV_PREFIX)
        and env_name not in _RESERVED_APIFY_SOURCE_ENV_NAMES
        and len(env_name) > len(_APIFY_SOURCE_ENV_PREFIX)
    )


def _source_id_from_env_name(env_name: str) -> str:
    suffix = env_name[len(_APIFY_SOURCE_ENV_PREFIX) :]
    normalized = re.sub(r"[^a-z0-9_]+", "_", suffix.lower()).strip("_")
    normalized = re.sub(r"_+", "_", normalized)
    if not normalized:
        raise ValueError(f"{env_name} is missing a source id suffix")
    return normalized


def _same_source_id(configured_id: str, env_source_id: str) -> bool:
    compact_configured = re.sub(r"[^a-z0-9]+", "", configured_id.lower())
    compact_env = re.sub(r"[^a-z0-9]+", "", env_source_id.lower())
    return compact_configured == compact_env


def _json_object_env(raw_value: str, env_name: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{env_name} must be a JSON object") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{env_name} must be a JSON object")
    return dict(parsed)


def _merged_env_values() -> dict[str, str]:
    values = _dotenv_values(Path(".env"))
    values.update(os.environ)
    return values


def _dotenv_values(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values
