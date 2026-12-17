from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, HttpUrl

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from app.service_factory import source_provider_registry
from products.lead_workflow import LeadMatchAttribute, rule_catalog
from products.prepared_search import (
    PrepareSearchPrompt, PreparedRunRead, PreparedSearchRead, RunPreparedSearch, read_prepared_search,
    search_scope_context, start_prepared_search,
)
from products.search_chats import (
    SearchChatMessageCreate, SearchChatPreferences, SearchChatRead, SearchChatSummary,
    list_search_chats, read_search_chat, save_search_chat_preferences,
)
from products.search_planning import enqueue_chat_message, enqueue_search_plan
from products.schemas import (
    BasicProductCreate,
    ProductCreate,
    ProductDescriptionCreate,
    ProductDuplicate,
    ProductProfileCreate,
    ProductRead,
    ProductUpdate,
)
from products.service import ProductService
from products.signal_suggestions import (
    DraftRefinement,
    ProductSignalSuggestionsRead,
    queue_product_search_draft,
    read_product_signal_suggestions,
    product_website_preview,
)
from shared.errors import ValidationError

router = APIRouter(prefix="/products", tags=["products"])


class ProductWebsitePreviewRequest(BaseModel):
    source_url: HttpUrl


@router.post("/website-preview")
def preview_product_website(request: ProductWebsitePreviewRequest, auth: CurrentAuth) -> dict[str, str]:
    preview = product_website_preview(str(request.source_url))
    if preview is None:
        raise ValidationError("Couldn’t read the product website. You can enter the details yourself.")
    return preview


def _service(
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
) -> ProductService:
    return ProductService(
        session,
        llm=services.llm,
        browser=services.browser,
        search=services.search,
        workspace_id=auth.workspace_id,
    )


@router.post("", response_model=ProductRead)
def create_product(
    product: ProductCreate | BasicProductCreate,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).create(product)


@router.post("/from-description", response_model=ProductRead)
def create_product_from_description(
    request: ProductDescriptionCreate,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).create_from_description(request)


@router.post("/from-profile", response_model=ProductRead)
def create_product_from_profile(
    request: ProductProfileCreate,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).create_from_profile(request)


@router.get("", response_model=list[ProductRead])
def list_products(
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).list()


@router.get("/lead-match-attributes", response_model=list[LeadMatchAttribute])
def lead_match_attributes(session: DbSession, auth: CurrentAuth):
    return [
        {"key": definition.key, "label": definition.label, "value_type": definition.value_type}
        for definition in rule_catalog(session)
    ]


@router.get("/{product_id}", response_model=ProductRead)
def get_product(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).get(product_id)


@router.get("/{product_id}/signal-suggestions", response_model=ProductSignalSuggestionsRead)
def product_signal_suggestions(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
    draft_id: str | None = None,
):
    product = _service(session, services, auth).get(product_id)
    return read_product_signal_suggestions(session, product, draft_id=draft_id)


@router.get("/{product_id}/search-plan", response_model=PreparedSearchRead)
def get_search_plan(
    product_id: str, session: DbSession, services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
    version_id: str | None = None,
    run_id: str | None = None,
):
    product = _service(session, services, auth).get(product_id)
    return read_prepared_search(
        session, product, source_provider_registry(services),
        version_id=version_id, run_id=run_id, google_budget=services.google_places_budget,
    )


@router.get("/{product_id}/search-chats", response_model=list[SearchChatSummary])
def product_search_chats(
    product_id: str, session: DbSession, services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    return list_search_chats(session, _service(session, services, auth).get(product_id))


@router.get("/{product_id}/search-chats/{chat_id}", response_model=SearchChatRead)
def get_product_search_chat(
    product_id: str, chat_id: UUID, session: DbSession,
    services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    product = _service(session, services, auth).get(product_id)
    return read_search_chat(session, product, str(chat_id), source_provider_registry(services),
                            services.google_places_budget)


@router.post("/{product_id}/search-chats/{chat_id}/messages", response_model=SearchChatRead,
             status_code=status.HTTP_202_ACCEPTED)
def add_product_search_chat_message(
    product_id: str, chat_id: UUID, request: SearchChatMessageCreate, session: DbSession,
    services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    product = _service(session, services, auth).get(product_id)
    registry = source_provider_registry(services)
    selected_scope = None
    if request.confirm_scope and request.scope is None:
        raise ValidationError("Choose a search scope before confirming it.")
    if request.scope is not None:
        if request.version_id is None or request.message is None:
            raise ValidationError("Open a search plan before changing its scope.")
        selected_scope = search_scope_context(
            session, product, request.version_id, request.scope, registry, chat_id=str(chat_id),
        )
        if request.geography and not selected_scope["markets"]:
            selected_scope["markets"] = [request.geography]
    enqueue_chat_message(
        session, product, str(chat_id), str(request.request_id), request.message, selected_scope=selected_scope,
        expected_version_id=request.version_id if selected_scope is not None else None,
        confirm_scope=request.confirm_scope, registry=registry,
    )
    return read_search_chat(session, product, str(chat_id), registry, services.google_places_budget)


@router.put("/{product_id}/search-chat-preferences", response_model=SearchChatPreferences)
def update_product_search_chat_preferences(
    product_id: str, request: SearchChatPreferences, session: DbSession,
    services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    product = _service(session, services, auth).get(product_id)
    if request.scope is not None:
        if request.version_id is None:
            raise ValidationError("Open a search plan before saving its scope.")
        search_scope_context(session, product, request.version_id, request.scope, source_provider_registry(services))
    return save_search_chat_preferences(session, product, request)


@router.post("/{product_id}/search-plan", response_model=PreparedSearchRead, status_code=status.HTTP_202_ACCEPTED)
def prepare_search_plan(
    product_id: str, session: DbSession, services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
    request: PrepareSearchPrompt | None = None,
):
    product = _service(session, services, auth).get(product_id)
    if product.archived_at:
        raise ValidationError("Archived products cannot prepare searches.")
    job = enqueue_search_plan(
        session, product, prompt=request.prompt if request else None,
        previous_version_id=request.previous_version_id if request else None,
    )
    return read_prepared_search(
        session, product, source_provider_registry(services),
        version_id=job.id, google_budget=services.google_places_budget,
    )


@router.post("/{product_id}/searches", response_model=PreparedRunRead, status_code=status.HTTP_202_ACCEPTED)
def run_product_search(
    product_id: str, request: RunPreparedSearch, session: DbSession,
    services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    product = _service(session, services, auth).get(product_id)
    if product.archived_at:
        raise ValidationError("Archived products cannot run searches.")
    return start_prepared_search(session, product, request, source_provider_registry(services))


@router.post("/{product_id}/signal-suggestions", response_model=ProductSignalSuggestionsRead)
def refine_product_search_draft(
    product_id: str,
    request: DraftRefinement,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    product = _service(session, services, auth).get(product_id)
    if product.archived_at:
        raise ValidationError("Archived products cannot generate a search draft.")
    queue_product_search_draft(session, product, request)
    return ProductSignalSuggestionsRead(status="pending")


@router.patch("/{product_id}", response_model=ProductRead)
def update_product(
    product_id: str,
    update: ProductUpdate,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    return _service(session, services, auth).update(product_id, update)


@router.post("/{product_id}/archive", response_model=ProductRead)
def archive_product(
    product_id: str, session: DbSession, services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    return _service(session, services, auth).archive(product_id)


@router.post("/{product_id}/duplicate", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
def duplicate_product(
    product_id: str, data: ProductDuplicate, session: DbSession,
    services: Annotated[AppServices, Depends(get_services)], auth: CurrentAuth,
):
    return _service(session, services, auth).duplicate(product_id, data.product_name)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_product(
    product_id: str,
    session: DbSession,
    services: Annotated[AppServices, Depends(get_services)],
    auth: CurrentAuth,
):
    _service(session, services, auth).delete(product_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
