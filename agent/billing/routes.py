from collections.abc import Iterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends

from ai_controls.service import WorkspaceSpendingLimits
from app.dependencies import AIControls, AppServices, CurrentAuth, CurrentWorkspaceId, DbSession, get_services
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


@router.get("/usage")
def workspace_usage(workspace_id: CurrentWorkspaceId, auth: CurrentAuth, control: AIControls):
    return control.workspace_usage(workspace_id, auth.user_id)


@router.put("/usage")
def workspace_limits(
    data: WorkspaceSpendingLimits, workspace_id: CurrentWorkspaceId, auth: CurrentAuth, control: AIControls,
):
    return control.save_workspace_limits(workspace_id, auth.user_id, data)
