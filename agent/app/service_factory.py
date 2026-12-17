import json

from sqlalchemy.orm import Session

from app.dependencies import AppServices
from business_index.refresh import BusinessIndexRefreshService
from business_index.pipeline import BusinessIndexPipelineService
from campaigns.service import CampaignService
from source_providers.registry import SourceProviderRegistry
from territories.opportunity_audit import BusinessOpportunityAuditor
from tools.discovery.google_places import GooglePlacesDiscoveryAdapter
from tools.verify import EmailVerificationTool
from tools.source_registry import SourceAdapterRegistry


def campaign_service(
    *,
    session: Session,
    services: AppServices,
    workspace_id: str | None,
) -> CampaignService:
    settings = services.settings
    return CampaignService(
        session=session,
        llm=services.llm,
        search_tool=services.search,
        browser=services.browser,
        email=services.email,
        google_places_api_key=settings.google_places_api_key,
        google_places_api_endpoint=settings.google_places_api_endpoint,
        apify_api_token=settings.apify_api_token,
        apify_api_base_url=settings.apify_api_base_url,
        apify_source_provider_id=settings.apify_source_provider_id,
        apify_actor_id=settings.apify_actor_id,
        apify_actor_input_template=settings.apify_actor_input_template,
        apify_actor_result_mapping=settings.apify_actor_result_mapping,
        apify_actor_max_charge_usd=settings.apify_actor_max_charge_usd,
        apify_sources=settings.apify_source_configs,
        contact_verification_provider=settings.contact_verification_provider,
        email_verification_endpoint=settings.email_verification_endpoint,
        email_verification_api_key=settings.email_verification_api_key,
        bouncer_api_key=settings.bouncer_api_key,
        bouncer_api_endpoint=settings.bouncer_api_endpoint,
        zerobounce_api_key=settings.zerobounce_api_key,
        zerobounce_api_endpoint=settings.zerobounce_api_endpoint,
        embedding=services.embedding,
        semantic_cache_min_score=settings.semantic_cache_min_score,
        semantic_cache_min_results=settings.semantic_cache_min_results,
        timeout_seconds=settings.request_timeout_seconds,
        workspace_id=workspace_id,
        opportunity_auditor=BusinessOpportunityAuditor(
            session=session,
            verifier=_verification_tool(services),
            search=services.search,
            google_places=_google_places_verifier(services),
            timeout_seconds=settings.request_timeout_seconds,
            browser_render_endpoint=settings.browser_render_endpoint,
            browser_render_api_key=settings.browser_render_api_key,
        ),
    )


def business_index_refresh_service(
    *,
    session: Session,
    services: AppServices,
) -> BusinessIndexRefreshService:
    settings = services.settings
    provider_registry = source_provider_registry(services)
    return BusinessIndexRefreshService(
        session=session,
        registry=SourceAdapterRegistry(
            search_tool=services.search,
            timeout_seconds=settings.request_timeout_seconds,
            provider_registry=provider_registry,
            google_places_budget=services.google_places_budget,
        ),
        campaigns=campaign_service(session=session, services=services, workspace_id=None),
        auditor=BusinessOpportunityAuditor(
            session=session,
            verifier=_verification_tool(services),
            search=services.search,
            google_places=_google_places_verifier(services),
            timeout_seconds=settings.request_timeout_seconds,
            browser_render_endpoint=settings.browser_render_endpoint,
            browser_render_api_key=settings.browser_render_api_key,
        ),
        embedding=services.embedding,
    )


def source_provider_registry(services: AppServices) -> SourceProviderRegistry:
    settings = services.settings
    structured_sources = json.loads(settings.structured_sources or "[]")
    if not isinstance(structured_sources, list):
        raise ValueError("STRUCTURED_SOURCES must be a JSON array")
    return SourceProviderRegistry.configured(
        google_places_configured=bool(settings.google_places_api_key),
        search_configured=services.search.is_configured,
        openstreetmap_enabled=settings.openstreetmap_enabled,
        apify_sources=settings.apify_source_configs,
        structured_sources=structured_sources,
        source_templates=settings.source_template_configs,
        google_places_config={
            "api_key": settings.google_places_api_key,
            "endpoint": settings.google_places_api_endpoint,
        },
    )


def business_index_pipeline_service(
    *,
    session: Session,
    services: AppServices,
) -> BusinessIndexPipelineService:
    refresh = business_index_refresh_service(session=session, services=services)
    return BusinessIndexPipelineService(
        session=session,
        registry=refresh.registry,
        campaigns=refresh.campaigns,
        auditor=refresh.auditor,
        embedding=refresh.embedding,
        discovery_config=refresh.discovery_config,
    )


def _verification_tool(services: AppServices) -> EmailVerificationTool:
    settings = services.settings
    return EmailVerificationTool(
        provider=settings.contact_verification_provider,
        endpoint=settings.email_verification_endpoint,
        api_key=settings.email_verification_api_key,
        bouncer_api_key=settings.bouncer_api_key,
        bouncer_api_endpoint=settings.bouncer_api_endpoint,
        zerobounce_api_key=settings.zerobounce_api_key,
        zerobounce_api_endpoint=settings.zerobounce_api_endpoint,
        timeout_seconds=settings.request_timeout_seconds,
    )


def _google_places_verifier(services: AppServices) -> GooglePlacesDiscoveryAdapter | None:
    settings = services.settings
    if not settings.google_places_api_key:
        return None
    return GooglePlacesDiscoveryAdapter(
        api_key=settings.google_places_api_key,
        request_budget=services.google_places_budget,
        endpoint=settings.google_places_api_endpoint,
        timeout_seconds=settings.request_timeout_seconds,
    )
