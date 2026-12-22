from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.exc import SQLAlchemyError

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from app.service_factory import source_provider_registry
from products.service import ProductService
from search_specs.schemas import SearchSpecRead, SearchSpecRefine, SearchSpecRestore, SearchSpecRun, SearchSpecSave, SearchUpdate
from source_providers.catalog import GOOGLE_PLACES_PROVIDER_ID
from search_specs.service import (
    read_spec, request_refine, request_suggestions, restore_run_settings, save_spec, start_spec_search, update_search,
)

router = APIRouter(prefix="/products", tags=["search-specs"])
Services = Annotated[AppServices, Depends(get_services)]


def _load(product_id: str, session, services: AppServices, auth):
    service = ProductService(
        session, llm=services.llm, browser=services.browser, search=services.search, workspace_id=auth.workspace_id,
    )
    return service.get(product_id)


def _with_notices(view: SearchSpecRead, services: AppServices) -> SearchSpecRead:
    """Say up front when a planned source can't run today, instead of a run that quietly skips it."""
    notices, paused = [], []
    if any(search.source_id == GOOGLE_PLACES_PROVIDER_ID for search in view.check.searches):
        try:
            today, month = services.google_places_budget.remaining()
        except SQLAlchemyError:  # The notice is advisory; never fail the page over it.
            today, month = 1, 1
        if not today:
            paused.append(GOOGLE_PLACES_PROVIDER_ID)
            notices.append(
                "Google Places has used this month’s request allowance and resumes next month."
                if not month else "Google Places has used today’s request allowance and resumes tomorrow."
            )
    return view.model_copy(update={"source_notices": notices, "paused_sources": paused})


@router.get("/{product_id}/search-spec", response_model=SearchSpecRead)
def get_search_spec(product_id: str, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(read_spec(session, product, source_provider_registry(services)), services)


@router.put("/{product_id}/search-spec", response_model=SearchSpecRead)
def put_search_spec(product_id: str, request: SearchSpecSave, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(save_spec(session, product, request, source_provider_registry(services)), services)


@router.post("/{product_id}/search-spec/suggestions", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def refresh_search_suggestions(product_id: str, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(request_suggestions(session, product, source_provider_registry(services)), services)


@router.post("/{product_id}/search-spec/refine", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def refine_search_spec(product_id: str, request: SearchSpecRefine, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(request_refine(session, product, request.base_version, request.message, source_provider_registry(services)), services)


@router.post("/{product_id}/search-spec/runs", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def run_search_spec(product_id: str, request: SearchSpecRun, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(start_spec_search(session, product, request, source_provider_registry(services)), services)


@router.post("/{product_id}/search-spec/restore", response_model=SearchSpecRead)
def restore_search_spec(product_id: str, request: SearchSpecRestore, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return _with_notices(restore_run_settings(
        session, product, request.base_version, request.run_id, source_provider_registry(services),
    ), services)


@router.patch("/{product_id}/searches/{search_key}", status_code=status.HTTP_204_NO_CONTENT)
def patch_search(product_id: str, search_key: str, request: SearchUpdate, session: DbSession, services: Services,
                 auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    update_search(session, product, search_key, request)
