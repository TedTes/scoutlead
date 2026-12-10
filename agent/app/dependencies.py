from dataclasses import dataclass, field, replace
import logging
import time
from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
import httpx
from sqlalchemy.orm import Session

from app.config import Settings
from agents.embeddings import EmbeddingClient, MissingEmbeddingClient, OpenAIEmbeddingClient
from agents.llm import (
    AnthropicStructuredLLMClient,
    LLMClient,
    MissingLLMClient,
    OpenAIStructuredLLMClient,
    RemoteJsonLLMClient,
)
from ai_controls.service import AIControl
from auth.context import AuthContext
from auth.repository import AuthRepository
from db.session import Database
from products.repository import DEFAULT_WORKSPACE_ID
from sms.adapter import SmsAdapter
from tools.browser import DirectHttpBrowserTool
from tools.email import EmailTool
from tools.google_places_budget import GooglePlacesRequestBudget
from tools.search import SearchTool
from territories.geocoding import MarketGeocoder


logger = logging.getLogger(__name__)
CLERK_API_BASE_URL = "https://api.clerk.com/v1"
ADMIN_EMAIL_CACHE_TTL_SECONDS = 300
_admin_email_cache: dict[str, tuple[float, str | None]] = {}


@dataclass(slots=True)
class AppServices:
    settings: Settings
    db: Database
    llm: LLMClient
    embedding: EmbeddingClient
    search: SearchTool
    browser: DirectHttpBrowserTool
    email: EmailTool
    market_geocoder: MarketGeocoder
    google_places_budget: GooglePlacesRequestBudget
    sms_adapters: dict[str, SmsAdapter] = field(default_factory=dict)


def create_app_services(settings: Settings) -> AppServices:
    llm: LLMClient
    selected_provider = settings.llm_provider
    if selected_provider == "anthropic" or (
        selected_provider == "auto" and settings.anthropic_api_key
    ):
        if not settings.anthropic_api_key or not settings.anthropic_model:
            raise ValueError("ANTHROPIC_API_KEY and ANTHROPIC_MODEL are required for the Anthropic LLM provider")
        llm = AnthropicStructuredLLMClient(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_attempts=settings.llm_max_attempts,
        )
    elif selected_provider == "openai" or (
        selected_provider == "auto" and settings.openai_api_key
    ):
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is required for the OpenAI LLM provider")
        llm = OpenAIStructuredLLMClient(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_attempts=settings.llm_max_attempts,
        )
    elif selected_provider == "remote" or settings.llm_json_endpoint:
        if not settings.llm_json_endpoint:
            raise ValueError("LLM_JSON_ENDPOINT is required for the remote LLM provider")
        llm = RemoteJsonLLMClient(
            endpoint=settings.llm_json_endpoint,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_attempts=settings.llm_max_attempts,
        )
    else:
        llm = MissingLLMClient()

    embedding: EmbeddingClient
    if settings.openai_api_key:
        embedding = OpenAIEmbeddingClient(
            api_key=settings.openai_api_key,
            model=settings.openai_embedding_model,
            dimension=settings.embedding_dimension,
            timeout_seconds=settings.request_timeout_seconds,
        )
    else:
        embedding = MissingEmbeddingClient(
            model=settings.openai_embedding_model,
            dimension=settings.embedding_dimension,
        )

    db = Database(settings.database_url)
    budget_db = (
        Database(settings.google_places_budget_database_url)
        if settings.google_places_budget_database_url else db
    )
    google_places_budget = GooglePlacesRequestBudget(
        budget_db.engine, limit=settings.google_places_monthly_request_limit,
    )
    return AppServices(
        settings=settings,
        db=db,
        llm=llm,
        embedding=embedding,
        search=SearchTool(
            endpoint=settings.search_api_endpoint,
            api_key=settings.search_api_key,
            provider=settings.search_provider,
            timeout_seconds=settings.request_timeout_seconds,
            require_config=settings.require_real_search or settings.strict_external_providers,
        ),
        browser=DirectHttpBrowserTool(timeout_seconds=settings.request_timeout_seconds),
        email=EmailTool(
            provider=settings.email_provider,
            endpoint=settings.email_provider_endpoint,
            api_key=settings.email_api_key,
            resend_api_key=settings.resend_api_key,
            from_address=settings.email_from_address,
            from_name=settings.email_from_name,
            reply_to=settings.email_reply_to,
            google_oauth_client_id=settings.google_oauth_client_id,
            google_oauth_client_secret=settings.google_oauth_client_secret,
            google_oauth_token_url=settings.google_oauth_token_url,
            google_token_encryption_key=settings.google_token_encryption_key,
            gmail_api_base_url=settings.gmail_api_base_url,
            timeout_seconds=settings.request_timeout_seconds,
            allow_console=not (settings.require_real_email or settings.strict_external_providers),
            compliance_enabled=settings.territories_enabled,
            unsubscribe_signing_secret=settings.unsubscribe_signing_secret,
            public_api_base=settings.public_api_base,
            daily_send_cap=settings.daily_send_cap_per_connection,
        ),
        market_geocoder=MarketGeocoder(
            google_places_api_key=settings.google_places_api_key,
            google_places_endpoint=settings.google_places_api_endpoint,
            google_places_budget=google_places_budget,
            openstreetmap_enabled=settings.openstreetmap_enabled,
            timeout_seconds=settings.request_timeout_seconds,
        ),
        google_places_budget=google_places_budget,
    )


def get_services(request: Request) -> AppServices:
    return request.app.state.services


def get_ai_control(services: Annotated[AppServices, Depends(get_services)]) -> AIControl:
    return AIControl(services.settings, services.db.session_factory, services.llm)


AIControls = Annotated[AIControl, Depends(get_ai_control)]


def get_session(services: Annotated[AppServices, Depends(get_services)]) -> Session:
    generator = services.db.session()
    session = next(generator)
    try:
        yield session
    finally:
        generator.close()


DbSession = Annotated[Session, Depends(get_session)]


def get_auth_context(request: Request, session: DbSession) -> AuthContext:
    context = getattr(request.state, "auth_context", AuthContext())
    return AuthRepository(session).sync_user_workspace(context)


CurrentAuth = Annotated[AuthContext, Depends(get_auth_context)]


def current_workspace_id(auth: CurrentAuth) -> str:
    return auth.workspace_id or DEFAULT_WORKSPACE_ID


CurrentWorkspaceId = Annotated[str, Depends(current_workspace_id)]


async def require_admin(
    auth: CurrentAuth,
    services: Annotated[AppServices, Depends(get_services)],
) -> AuthContext:
    email = (auth.email or "").strip().lower()
    local_admin = (
        services.settings.environment in {"local", "test"}
        and not services.settings.require_user_auth
    )
    if not local_admin and not email and auth.user_id and services.settings.clerk_secret_key:
        email = await _clerk_primary_email(
            auth.user_id,
            services.settings.clerk_secret_key,
            timeout_seconds=services.settings.request_timeout_seconds,
        ) or ""
    if not local_admin and email not in services.settings.admin_email_set:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return replace(auth, email=email) if email and not auth.email else auth


async def _clerk_primary_email(
    user_id: str,
    secret_key: str,
    *,
    timeout_seconds: float = 10,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str | None:
    cached = _admin_email_cache.get(user_id)
    now = time.monotonic()
    if cached and cached[0] > now:
        return cached[1]

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            response = await client.get(
                f"{CLERK_API_BASE_URL}/users/{quote(user_id, safe='')}",
                headers={"Authorization": f"Bearer {secret_key}"},
            )
            response.raise_for_status()
            email = _primary_email_from_clerk_user(response.json())
    except (httpx.HTTPError, ValueError, TypeError):
        logger.warning("Could not resolve Clerk email for verified user %s", user_id)
        email = None

    _admin_email_cache[user_id] = (now + ADMIN_EMAIL_CACHE_TTL_SECONDS, email)
    return email


def _primary_email_from_clerk_user(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    primary_id = payload.get("primary_email_address_id")
    addresses = payload.get("email_addresses")
    if not isinstance(addresses, list):
        return None
    records = [item for item in addresses if isinstance(item, dict)]
    primary = next((item for item in records if item.get("id") == primary_id), None)
    selected = primary or (records[0] if records else None)
    if not selected:
        return None
    value = selected.get("email_address")
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


AdminAuth = Annotated[AuthContext, Depends(require_admin)]
