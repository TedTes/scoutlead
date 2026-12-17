from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from app.service_factory import source_provider_registry
from products.service import ProductService
from search_specs.schemas import SearchSpecRead, SearchSpecRefine, SearchSpecRun, SearchSpecSave
from search_specs.service import read_spec, request_refine, request_suggestions, save_spec, start_spec_search

router = APIRouter(prefix="/products", tags=["search-specs"])
Services = Annotated[AppServices, Depends(get_services)]


def _load(product_id: str, session, services: AppServices, auth):
    service = ProductService(
        session, llm=services.llm, browser=services.browser, search=services.search, workspace_id=auth.workspace_id,
    )
    return service.get(product_id)


@router.get("/{product_id}/search-spec", response_model=SearchSpecRead)
def get_search_spec(product_id: str, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return read_spec(session, product, source_provider_registry(services))


@router.put("/{product_id}/search-spec", response_model=SearchSpecRead)
def put_search_spec(product_id: str, request: SearchSpecSave, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return save_spec(session, product, request, source_provider_registry(services))


@router.post("/{product_id}/search-spec/suggestions", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def refresh_search_suggestions(product_id: str, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return request_suggestions(session, product, source_provider_registry(services))


@router.post("/{product_id}/search-spec/refine", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def refine_search_spec(product_id: str, request: SearchSpecRefine, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return request_refine(session, product, request.base_version, request.message, source_provider_registry(services))


@router.post("/{product_id}/search-spec/runs", response_model=SearchSpecRead, status_code=status.HTTP_202_ACCEPTED)
def run_search_spec(product_id: str, request: SearchSpecRun, session: DbSession, services: Services, auth: CurrentAuth):
    product = _load(product_id, session, services, auth)
    return start_spec_search(session, product, request, source_provider_registry(services))
