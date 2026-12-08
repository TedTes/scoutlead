from collections.abc import Iterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends

from app.dependencies import AppServices, CurrentAuth, DbSession, get_services
from billing.service import BillingStatus, StripeBilling, WorkspaceBilling


router = APIRouter(prefix="/workspace/billing", tags=["billing"])


def get_billing(
    session: DbSession, auth: CurrentAuth, services: Annotated[AppServices, Depends(get_services)],
) -> Iterator[WorkspaceBilling]:
    with httpx.Client(timeout=min(services.settings.request_timeout_seconds, 10)) as client:
        yield WorkspaceBilling(session, auth, StripeBilling(services.settings, client))


Billing = Annotated[WorkspaceBilling, Depends(get_billing)]


@router.get("")
def status(billing: Billing) -> BillingStatus:
    return billing.status()


@router.post("/checkout")
def checkout(billing: Billing) -> dict[str, str]:
    return {"url": billing.checkout()}


@router.post("/portal")
def portal(billing: Billing) -> dict[str, str]:
    return {"url": billing.portal()}
